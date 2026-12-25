"""The pages: chat lists, pull requests and one chat's history, and the HTTP handler that serves them."""
import html
import json
import secrets
import memc
import re
import shlex
import os
import zlib
from datetime import datetime
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, quote, unquote, urlparse

from common import HARNESSES, HOME, PORT, _epoch
from harness import _title
import state
from alerts import (PHONE_KINDS, mac_alert, mac_app_status, note_mac_app, read_mac_settings, read_phone_settings, recent, save_mac_settings,
                    save_phone_settings, send_phone)
from startup import read_startup, save_startup_settings
from state import (archive, chat_version, chats_today, filter_prs, find, find_agent, health_problems, list_worktrees,
                   open_in_app, open_in_terminal, project_of, projects_of_chat, recent_projects, resume_command,
                   set_hidden, snapshot, summarize_status, summarize_today, transcript_version, version, work_projects)


# --- Pages ----------------------------------------------------------------
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


with open(os.path.join(STATIC, "style.css")) as _f:
    CSS = _f.read()




with open(os.path.join(STATIC, "page.js")) as _f:
    JS = _f.read()


with open(os.path.join(STATIC, "stored.js")) as _f:
    STORED_JS = f"<script>{_f.read()}</script>"
with open(os.path.join(STATIC, "companion.js")) as _f:
    COMPANION_JS = f"<script>{_f.read()}</script>"
with open(os.path.join(STATIC, "notify.js")) as _f:
    NOTIFY_JS = f"<script>{_f.read()}</script>"
with open(os.path.join(STATIC, "settings.js")) as _f:
    SETTINGS_JS = f"<script>{_f.read()}</script>"
with open(os.path.join(STATIC, "chat.js")) as _f:
    CHAT_JS = f"<script>{_f.read()}</script>"


with open(os.path.join(STATIC, "collapse.js")) as _f:
    COLLAPSE = "<button id=collapse type=button class=alt></button>", f"<script>{_f.read()}</script>"  # button, script


def page(title, body):
    return f"<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>{html.escape(title)}</title>{STORED_JS}<script>document.documentElement.dataset.theme=stored(localStorage,'theme','system')</script><style>{CSS}</style></head><body><main>{body}</main>{NOTIFY_JS}{COMPANION_JS}{CHAT_JS}</body></html>"


ARCHIVE_HINT = {"codex": "Archive in Codex (codex archive)", "claude": "Hide on this page (Claude Code has no archive command)",
                "agy": "Hide on this page (Antigravity has no archive command)"}


APP_NAMES = {"claude": "Claude", "codex": "Codex", "agy": "Antigravity"}


def open_form(s, direct=False):
    hidden = (f"<input type=hidden name=tool value={html.escape(s['tool'])}>"
              f"<input type=hidden name=id value='{html.escape(s['id'])}'>")
    archive_label = "Archive in Codex" if s["tool"] == "codex" else "Hide locally"
    review = ""
    if s["status"] == "review":
        review = '<button formaction=/reviewed class=alt>Mark reviewed</button><button formaction=/later class=alt>Review later</button>'
    elif s.get("review_choice"):
        review = '<button formaction=/reopen class=alt>Reopen review</button>'
        if s["review_choice"] == "later":
            review += '<button formaction=/reviewed class=alt>Mark reviewed</button>'
    hidden += f"<input type=hidden name=stamp value='{s.get('ts',0)}'>"
    return (f"<form method=post action=/open class=open>{hidden}"
            f"<button name=where value=app>Open in {APP_NAMES[s['tool']]}</button>"
            "<details class=more><summary aria-label='More actions'>•••</summary><div>"
            f"<button name=where value=terminal class=alt title='Resume in Terminal'>Terminal</button>"
            + ("" if direct or s.get("archived") else review)
            + (f"<button formaction=/unarchive class=alt>Unarchive</button>" if s.get("archived") else
               f"<button formaction=/archive class=alt title='{ARCHIVE_HINT[s['tool']]}'>{archive_label}</button>")
            + "</div></details></form>")


def _work_badge(w):
    """A label for one repository's uncommitted and unpushed files, listing them on hover."""
    parts = []
    if w["dirty"]:
        parts.append(f"{len(w['dirty'])} uncommitted")
    if w["unpushed"]:
        parts.append(f"{len(w['unpushed'])} not pushed")
    files = "\n".join([*(f"uncommitted: {f}" for f in w["dirty"]), *(f"not pushed: {f}" for f in w["unpushed"])])
    where = f"{os.path.basename(w['root'])}{' @ ' + w['branch'] if w['branch'] else ''}"
    return f"<span class=work title='{html.escape(files, quote=True)}'>{html.escape(where)}: {', '.join(parts)}</span>"


def agent_url(s, a):
    return f"/agent?tool={s['tool']}&id={quote(s['id'])}&agent={quote(a['id'])}"


def _agents_html(s):
    """A chat's sub-agents, newest first, the running ones marked; each links
    to its transcript where the harness keeps one (not Antigravity)."""
    agents = s["agents"]
    name = lambda a: (f"<a href='{agent_url(s, a)}'><b>{html.escape(a['name'])}</b></a>" if a["log"] or a["session"]
                      else f"<b>{html.escape(a['name'])}</b>")
    lines = "".join(f"<div class=agent><span class='adot{' run' if a['running'] else ''}' title='{'Running' if a['running'] else 'Finished'}'></span>"
                    f"{name(a)} {html.escape(a['task'])} <span class=muted>{datetime.fromtimestamp(a['at']):%H:%M}</span></div>"
                    for a in agents)
    return f"<div class=agents>{lines}</div>" if lines else ""


def _count(n):
    return f"{n / 1e9:.1f}B" if n >= 1e9 else f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}K" if n >= 1e3 else str(n)


def _tokens_html(s):
    """Tokens the chat and its sub-agents used today; how much was cached input on hover."""
    total, cached = s["tokens_today"]
    if not total:
        return ""
    return f"<div class=tokens title='{_count(cached)} of them cached input ({cached * 100 // total}%), with sub-agents'>{_count(total)} tokens today</div>"


def _decision(s):
    """Prefer a specific request from the desktop app over a fallback paragraph."""
    generic = {"", "Asked you a question", "Asks you to confirm", "Needs you to act",
               "Waiting for your approval", "Waiting for you", "Blocked on you"}
    return s["detail"] if s["detail"] not in generic else s["question"] or s["detail"]


CARD_TITLE_LIMIT = 94
CONTEXT_LIMIT = 2400


def _short_title(text):
    plain = " ".join(text.replace("**", "").replace("`", "").split())
    if len(plain) <= CARD_TITLE_LIMIT:
        return plain
    return plain[:CARD_TITLE_LIMIT].rsplit(" ", 1)[0].rstrip(".,:") + "…"


def _prompt_context(s):
    """Expand a shortened prompt without showing the attachment preamble."""
    prompt = s["prompt"]
    for role, message, _ in reversed(s["messages"]):
        if role != "user" or not _title(message):
            continue
        request = re.split(r"^## My request[^\n]*:\s*$", message, maxsplit=1, flags=re.M)[-1].strip()
        if prompt and request.startswith(prompt):
            return request
        break
    return prompt


def review_title(s, prompt):
    def specific(text):
        return text.strip().lower().rstrip(".!?") not in {
            "", "do it", "do all", "do all of these", "yes", "ok", "continue", "go ahead", "fix it", "proceed"
        }

    if specific(prompt):
        return prompt
    for role, message, _ in reversed(s["messages"]):
        if role == "user" and specific(_title(message)):
            return _title(message)
    if specific(s["title"]):
        return s["title"]
    edits = state.recent_edits(s)
    return "Changes to " + os.path.basename(edits[0]) if edits else prompt


def _card_text(s):
    waiting = s["status"] == "waiting"
    prompt = s["prompt"] or s["title"]
    focus = _decision(s) if waiting else prompt
    if s["status"] == "review":
        focus = review_title(s, prompt)
    title = _short_title(focus) or "Open conversation"
    context = []
    if waiting:
        if title.endswith("…") or "\n" in focus or s["detail"] == "Waiting for your approval":
            context.append(focus)
        if s["question"] and s["question"] != focus:
            context.append(s["question"])
    full = _prompt_context(s)
    if full and (waiting or focus != prompt or title.endswith("…") or full != prompt):
        context.append(full)
    if s["title"] and focus != s["title"] and not prompt.startswith(s["title"].rstrip("…")):
        context.append("Started with · " + s["title"])
    if not context:
        return html.escape(title), ""
    label = "Show conversation context" if waiting else "Conversation context" if s["status"] == "review" else "Show more"
    content = "".join(f"<div class=md>{markdown(text[:CONTEXT_LIMIT])}</div>" for text in dict.fromkeys(context))
    if any(len(text) > CONTEXT_LIMIT for text in context):
        content += "<small>Open the transcript to read the full text.</small>"
    return html.escape(title), f"<details class=card-context><summary>{label}</summary>{content}</details>"


def _card_status(s, when):
    status = s["status"]
    if status == "waiting":
        label = "Waiting for approval" if s["detail"] == "Waiting for your approval" else "Waiting for your decision"
        return f"<span class=wait>{label}<span class=since data-t={int(s['ts'])}></span></span>"
    if status == "review":
        label = "<span class=review>Ready for review</span>"
    elif status == "active":
        label = "<span class=working><span class=live></span>Working</span>"
    elif status == "stalled":
        label = "<span class=stall>Stalled · No activity for</span>"
    else:
        label = {"later": "Review later", "reviewed": "Reviewed"}.get(s.get("review_choice"), "Idle")
    stamp = s.get("mtime", s["ts"]) if status == "stalled" else s["ts"]
    if status != "stalled":
        label += " · Last active"
    else:
        when = datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M")
    return f"{label} <time title='{when}' data-time='{int(stamp)}'>{when}</time>"


def _overlap_details(s, paths):
    peers = []
    for key, peer in s["overlap"].items():
        tool, _, sid = key.partition(":")
        files = "".join(f"<li><code>{html.escape(path)}</code></li>" for path in peer["files"])
        link = f"/s?tool={quote(tool)}&amp;id={quote(sid)}"
        peers.append(f"<a href='{link}'>{html.escape(peer['title'])}</a><ul>{files}</ul>")
    count = len(paths)
    return (f"<details class=overlap-details><summary><span class=overlap>{count} overlapping "
            f"file{'s' if count != 1 else ''}</span> · View details</summary>{''.join(peers)}</details>")


def review_actions(changes):
    label = "View changed files" if changes else "View session"
    return (f"<div class=review-actions><button data-review=preview>{label}</button>"
            "<button class=alt data-review=reviewed aria-keyshortcuts='Shift+R'>Mark reviewed</button>"
            "<button class=alt data-review=later aria-keyshortcuts='Shift+L'>Review later</button></div>")


def _rows(sessions, in_project=False, group=""):
    rows = []
    for s in sessions:
        project = s["cwd"].replace(HOME, "~") if s["cwd"] else ""
        when = _local_time(s["updated"], "%Y-%m-%d %H:%M")
        paths = sorted({path for item in s["overlap"].values() for path in item["files"]})
        queue = group == "review"
        edits = state.recent_edits(s) if queue else []
        work_terms = [*edits, review_title(s, s["prompt"])] if queue else []
        for work in s["work"]:
            work_terms.extend([work["root"], work["branch"] or "", *work["dirty"], *work["unpushed"]])
        search = html.escape(" ".join([s["prompt"], s["title"], project, s["tool"], s["detail"], s["question"], *s["models"], *paths, *work_terms]).lower(), quote=True)
        models = html.escape(json.dumps(s["models"]), quote=True)
        title, context = _card_text(s)
        status_line = _card_status(s, when)
        if queue:
            status_line = f"Last active <time title='{when}' data-time='{int(s['ts'])}'>{when}</time>"
        if group == "favorites" and s["archived"]:
            status_line += " · Archived"
        if s["children"]:
            status_line += f" · {s['children']} side session{'s' if s['children'] != 1 else ''} working"
        note = ""
        if s["status"] == "review" and s["detail"] and s["detail"] != "Ready for review":
            note = f"<div class=card-note>{_inline(s['detail'])}</div>"
        elif s["status"] == "stalled":
            note = "<div class=card-note>The last turn did not finish. Open the session to check progress or resume it.</div>"
        labels = "".join(_work_badge(w) for w in s["work"])
        if s["overlap"] and group != "overlap":
            labels += _overlap_details(s, paths)
        if s["shared"]:
            names = ", ".join(c["prompt"][:40] for c in s["shared"])
            labels += (f"<span class=shared title='Agents in one folder can overwrite each other&#39;s changes. Give one its own git worktree.'>"
                       f"Same folder as: {html.escape(names)}</span>")
        if edits:
            names = ", ".join(f"<code title='{html.escape(path)}'>{html.escape(os.path.basename(path))}</code>"
                              for path in edits[:3])
            more = f" and {len(edits)-3} more" if len(edits) > 3 else ""
            if re.fullmatch(r"Finished: \d+ files? changed( since your last message)?", s["detail"] or ""):
                note = ""
            note += f"<div class=card-note>Edited since your last message · {names}{more}</div>"
        elif group in ("work", "review", "later"):
            files = [f"<div class=files>{label} · <code>{html.escape(path)}</code></div>"
                     for w in s["work"] for key, label in (("dirty", "Uncommitted"), ("unpushed", "Not pushed"))
                     for path in w[key]]
            labels += "".join(files[:3])
            if len(files) > 3:
                labels += f"<details class=extra-files><summary>Show more ({len(files)-3})</summary>{''.join(files[3:])}</details>"
        labels = f"<div class=labels>{labels}</div>" if labels else ""
        agents = s["agents"]
        if len(agents) > 1:
            running = sum(bool(a["running"]) for a in agents)
            status = f"{running} running" if running else "all finished"
            labels += (f"<details class=agent-list><summary>{len(agents)} subagents · {status}</summary>"
                       f"{_agents_html(s)}</details>")
        else:
            labels += _agents_html(s)
        project_tag = "" if in_project else project_html(project_of(s), parent=False)
        actions = review_actions(edits or s["work"] or s["overlap"]) if queue else ""
        rows.append(
            f"<article class=session-card data-search='{search}' data-agent='{s['tool']}' data-models='{models}' data-state='{s['status']}' data-overlap='{int(bool(s['overlap']))}' data-session='{s['tool']}:{html.escape(s['id'])}' data-tokens='{s['tokens_today'][0]}' data-ts='{int(s['ts'])}'>"
            f"<div class=card-meta>{project_tag}<span class='tag {s['tool']}'>{APP_NAMES[s['tool']]}</span>"
            f"<span>{html.escape(', '.join(s['models']))}</span>{_tokens_html(s)}</div>"
            f"<div class=card-actions><button class='favorite alt' aria-label='Favorite session' aria-pressed=false>☆</button>{open_form(s, queue)}</div>"
            f"<div class=card-body><div class=card-state>{status_line}</div>"
            f"<div class=card-heading><button class=inspect aria-label=Preview aria-expanded=false>›</button>"
            f"<a class=latest href='/s?tool={s['tool']}&id={quote(s['id'])}'>{title}</a></div>"
            f"{note}{context}{labels}<span class=memory-summary data-memory='{s['tool']}:{html.escape(s['id'])}' hidden></span></div>{actions}</article>")
    return "".join(rows)




_labels = {}  # project -> its short name, set from every project on the page


def project_labels(projects):
    """Each project's folder name; when two share one, the parent folder
    tells them apart: "api (work)"."""
    names = {}
    for p in projects:
        names.setdefault(os.path.basename(p) or p, []).append(p)
    return {p: name if len(same) == 1 else f"{name} ({os.path.basename(os.path.dirname(p))})"
            for name, same in names.items() for p in same}


def project_html(p, parent=True):
    """A project's coloured dot and name, its parent folder after it in grey."""
    hue = zlib.crc32(p.encode()) % 360
    folder = f" <span class=muted>{html.escape(os.path.dirname(p))}</span>" if parent and "/" in p else ""
    return (f"<span class=pdot style='--c:hsl({hue} 65% 62%)'></span>"
            f"<b class=pname>{html.escape(_labels.get(p) or os.path.basename(p) or p)}</b>{folder}")


def _project_section(key, name, count, table):
    """A project's collapsible heading over its table."""
    return (f"<details class=proj data-key='{key}:{html.escape(name, quote=True)}' open>"
            f"<summary><h3>{project_html(name)} <span class=count>{count}</span></h3></summary>{table}</details>")


def work_groups(sessions, project, prs):
    branches = {}
    for chat in sorted(sessions, key=lambda s: -s["ts"]):
        for work in chat["work"]:
            repo = state.main_repo(work["root"])
            if project and repo != project:
                continue
            key = (repo, work["branch"] or "", work["root"])
            paths = {os.path.join(work["root"], name).replace(HOME, "~")
                     for name in (*work["dirty"], *work["unpushed"])}
            peers = {}
            for peer, item in chat["overlap"].items():
                shared = [path for path in item["files"] if path in paths]
                if shared:
                    peers[peer] = dict(item, files=shared)
            branches.setdefault(key, []).append(dict(chat, work=[work], overlap=peers))
    sections = []
    for (repo, branch, root), chats in branches.items():
        links = []
        for pr, _ in prs or []:
            if not branch or pr["branch"] != branch or pr["repo"].lower() not in state.github_repos(repo):
                continue
            checks = pr["checks"] or "unknown"
            review = PR_REVIEW.get(pr["review"], "")
            links.append(f"<a href='{html.escape(pr['url'])}' target=_blank rel=noopener>#{pr['number']} "
                         f"{html.escape(pr['title'])}</a> <span class='tag c-{html.escape(checks)}'>checks {html.escape(checks)}</span> {review}")
        key = html.escape(json.dumps([repo, branch, root]))
        location = f" · {html.escape(root.replace(HOME, '~'))}" if root.replace(HOME, "~") != repo else ""
        sections.append(f"<details class=proj data-key='work:{key}' open><summary><h3>{project_html(repo)} · "
                        f"<code>{html.escape(branch or 'Detached HEAD')}</code>{location} <span class=count>{len(chats)}</span></h3></summary>"
                        + "".join(f"<p>{link}</p>" for link in links)
                        + f"<div class=session-list>{_rows(chats, True, 'work')}</div></details>")
    return "".join(sections)


def overlap_groups(sessions):
    files = {}
    for chat in sessions:
        for path in sorted({p for other in chat["overlap"].values() for p in other["files"]}):
            files.setdefault(path, []).append(chat)
    sections = []
    for path, chats in sorted(files.items()):
        chats.sort(key=lambda s: -s["ts"])
        root = next((work["root"].replace(HOME, "~") for chat in chats for work in chat["work"]
                     if path.startswith(work["root"].replace(HOME, "~") + "/")), "")
        relative = path[len(root)+1:] if root else path
        rows = []
        for chat in chats:
            peers = {key: dict(item, files=[path]) for key, item in chat["overlap"].items() if path in item["files"]}
            rows.append(dict(chat, overlap=peers))
        outside = {item["title"] for chat in rows for key, item in chat["overlap"].items()
                   if not any(key == f"{c['tool']}:{c['id']}" for c in rows)}
        note = " · Also edited by " + html.escape(", ".join(sorted(outside))) if outside else ""
        label = html.escape(relative)
        sections.append(f"""<details class="file-group" open data-key="file:{html.escape(path)}">
<summary><strong>{label}</strong> · {len(chats)} linked session{"s" if len(chats)!=1 else ""}{note}</summary>
<div class=command><code>{html.escape(path)}</code><button class=alt>Copy path</button></div>
<div class=session-list>{_rows(rows, group="overlap")}</div>
<button type=button class="alt compare">Compare sessions</button><div class=comparison hidden></div></details>""")
    return "".join(sections)


def _group(title, sessions, key, projects_of=None, heading=True):
    """A collapsible group. With projects_of, rows are split under project
    headings; a chat listed under several projects appears under each."""
    if not sessions:
        return ""
    # Newest activity first; chats waiting for you longest-waiting first, since their last activity.
    oldest_first = key == "waiting"
    sessions = sorted(sessions, key=lambda c: c["ts"], reverse=not oldest_first)
    if projects_of:
        projects = {}
        for s in sessions:
            for name in projects_of(s):
                projects.setdefault(name, []).append(s)
        projects = dict(sorted(projects.items(), key=lambda item: item[1][0]["ts"], reverse=not oldest_first))
        body = "".join(_project_section(key, name, len(items), f"<div class=session-list>{_rows(items, True, key)}</div>")
                       for name, items in projects.items())
    else:
        body = f"<div class=session-list>{_rows(sessions, group=key)}</div>"
    if not heading:  # a tab of its own already names the group
        return body
    return f"<details data-key={key} open><summary><h2>{title} <span class=muted>{len(sessions)}</span></h2></summary>{body}</details>"


PR_REVIEW = {"APPROVED": "approved", "CHANGES_REQUESTED": "changes requested", "REVIEW_REQUIRED": "review required"}


def _pr_refresh():
    stamp = state.prs_refreshed_at
    status = ""
    if stamp is not None:
        when = datetime.fromtimestamp(stamp)
        status = f"<time class=muted data-time='{stamp}' title='{when:%Y-%m-%d %H:%M:%S}'>Updated at {when:%H:%M:%S}</time>"
    if state.github_retry.is_set():
        button = "<button class=alt id=refresh-prs aria-disabled=true>Refreshing…</button>"
    else:
        button = "<button class=alt id=refresh-prs>Refresh</button>"
    return f"<div id=pr-refresh>{status}{button}</div>"


def _pr_table(prs):
    if not prs and state.prs_refresh_failed:
        return "<p class=muted>The pull request list is incomplete.</p>"
    if prs is None:
        return "<p class=muted>Looking up pull requests on GitHub… this page refreshes on its own.</p>"
    if not prs:
        return "<p class=muted>You have no open pull requests.</p>"
    # Latest activity first, a chat's or the pull request's own, for repositories, rows and chats.
    latest = lambda item: max([_epoch(item[0]["updated"]) or 0, *(c["ts"] for c in item[1])])
    groups = {}  # "owner/repo" -> its rows
    for pr, chats in sorted(prs, key=latest, reverse=True):
        chats = sorted(chats, key=lambda c: c["ts"], reverse=True)
        links = "".join(f"<div class=title><span class='tag {c['tool']}'>{c['tool']}</span> "
                        f"<a href='/s?tool={c['tool']}&id={html.escape(c['id'])}'>{html.escape(c['prompt'] or '(no prompt)')}</a></div>" for c in chats)
        links = links or "<span class=muted>No chat in the last 24 hours</span>"
        chat_time = f"<div><span>chat</span> {_local_time(chats[0]['updated'], '%m-%d %H:%M')}</div>" if chats else ""
        search = html.escape(" ".join([pr["title"], pr["repo"], pr["branch"], *(c["prompt"] for c in chats)]).lower(), quote=True)
        draft = " <span class=tag>draft</span>" if pr["draft"] else ""
        badges = f"<span class='tag c-{pr['checks']}'>checks {pr['checks']}</span> " if pr["checks"] else ""
        badges += f"<span class='tag r-{pr['review']}'>{PR_REVIEW[pr['review']]}</span> " if pr["review"] in PR_REVIEW else ""
        facets = " ".join(key for key, match in (("draft", pr["draft"]), ("failing", pr["checks"] == "failing"),
                          ("changes", pr["review"] == "CHANGES_REQUESTED"), ("approved", pr["review"] == "APPROVED")) if match)
        row = (f"<tr data-search='{search}' data-facets='{facets}'><td class=title><a href='{html.escape(pr['url'])}' target=_blank>{html.escape(pr['title'])}</a>{draft}"
               f"<div class=muted>{badges}#{pr['number']} · {html.escape(pr['branch'])} · {html.escape(pr['author'])}</div></td>"
               f"<td>{links}</td><td class='muted times'>{chat_time}"
               f"<div><span>PR</span> {_local_time(pr['updated'], '%m-%d %H:%M')}</div></td></tr>")
        groups.setdefault(pr["repo"], []).append(row)
    head = "<thead><tr><th>Pull request</th><th>Chats</th><th>Last chat · PR updated</th></tr></thead>"
    warning = "<p class=muted role=status>Refresh incomplete. Some pull requests may be missing or out of date.</p>" if state.prs_refresh_failed else ""
    return warning + "".join(_project_section("prs", p, len(rows), f"<table class=prs>{head}<tbody>{''.join(rows)}</tbody></table>")
                   for p, rows in groups.items())


def by_project(s):
    return [project_of(s)]


# Tabs that list the chats one test picks: label, the test, project headings (or a flat list), text when empty.
LISTS = {
    "stalled": ("Stalled", lambda s: s["status"] == "stalled", by_project, "No stalled sessions."),
    "working": ("Working", lambda s: s["status"] == "active", by_project, "No agents are working."),
    "overlap": ("File overlaps", lambda s: s["overlap"], by_project, "No sessions edited the same files with outstanding changes."),
    "favorites": ("Favorites", lambda s: True, None, ""),
    "all": ("All", lambda s: True, None, "No chats in the last 24 hours."),
    "waiting": ("Waiting", lambda s: s["status"] == "waiting", by_project, "No chat is waiting for you."),
    "later": ("Review later", lambda s: s.get("review_choice") == "later", by_project, "No deferred reviews."),
    "review": ("Ready for review", lambda s: s["status"] == "review", by_project,
               "No chat is ready for review. Claude chats from the desktop app land here when their latest turn finishes with work to look at."),
    "work": ("Not pushed", lambda s: s["work"], work_projects,
             "No chat has uncommitted or unpushed work."),
}


EMPTY_FILTERED = {"favorites": "starred sessions in the last 24 hours", "later": "deferred reviews", "activity": "session activity", "usage": "reported tokens today", "stalled": "stalled sessions", "working": "working sessions", "overlap": "file overlaps", "failed": "failed checks", "today": "activity today", "worktrees": "extra git worktrees", "active": "waiting or active chats", "all": "chats in the last 24 hours", "waiting": "chats waiting for you",
                  "review": "chats ready for review", "work": "unpushed work", "prs": "open pull requests", "archived": "archived chats"}


def _worktrees_html(trees):
    """Each project's extra worktrees: what keeps one, or the command that removes it (never run here)."""
    if not trees:
        return "<p class=muted>None of these projects has an extra git worktree.</p>"
    by_project = {}
    for name, tree in trees:
        by_project.setdefault(name, []).append(tree)
    sections = []
    for name, items in by_project.items():
        rows = []
        for t in sorted(items, key=lambda t: t["at"]):
            if t["status"] == "gone":
                state_html, command = "<span class=stall>folder gone</span>", f"git -C {shlex.quote(t['main'])} worktree prune"
            elif t["status"] == "safe":
                state_html, command = "<span class=review>safe to remove</span>", f"git -C {shlex.quote(t['main'])} worktree remove {shlex.quote(t['path'])}"
            else:
                state_html, command = f"<span class=work>Keep · {', '.join(t['reasons'])}</span>", ""
            idle = f"last commit {datetime.fromtimestamp(t['at']):%b %-d, %H:%M}" if t["at"] else ""
            copy = f"<div class=command><code>{html.escape(command)}</code><button class=alt>Copy command</button></div>" if command else ""
            search = html.escape(f"{t['branch']} {t['path']} {name}".lower(), quote=True)
            rows.append(f"<div class=tree data-search='{search}' data-facets='{t['status']}'><div><b>{html.escape(t['branch'])}</b> <span class=muted>{html.escape(t['path'].replace(HOME, '~'))}</span></div>"
                        f"<div class=muted>{state_html} {idle}</div>{copy}</div>")
        sections.append(_project_section("worktrees", name, len(items), "<div class=day>" + "".join(rows) + "</div>"))
    return ("<p class=muted>No active chat uses a worktree marked safe. It has no uncommitted or unpushed changes. "
            "Copy a command to inspect it. This page never runs it. Prune can remove other stale entries in the repository.</p>" + "".join(sections))


def _today_html(chats, project):
    """Today per project: the chats, your commits, your pull requests, tokens (state.summarize_today)."""
    days, totals = summarize_today(chats, project)
    sections = []
    for name, day in days:
        chats_html = "".join(f"<div class=day-item><span class='tag {s['tool']}'>{s['tool']}</span> <a href='/s?tool={s['tool']}&id={quote(s['id'])}'>"
                             f"{html.escape(s['prompt'] or s['title'] or '(no prompt)')}</a> <span class=muted>{datetime.fromtimestamp(s['ts']):%H:%M}</span></div>"
                             for s in sorted(day["chats"], key=lambda s: s["ts"], reverse=True))
        commits_html = "".join(f"<div class=day-item><code>{c['hash']}</code> {html.escape(c['subject'])} <span class=muted>{datetime.fromtimestamp(c['at']):%H:%M}"
                               f"{'' if c['pushed'] else ' · not pushed'}</span></div>" for c in day["commits"])
        prs_html = "".join(f"<div class=day-item><a href='{html.escape(p['url'], quote=True)}' target=_blank>#{p['number']} {html.escape(p['title'])}</a>"
                           f"{' <span class=tag>opened</span>' if p['opened'] else ''}{' <span class=tag>merged</span>' if p['merged'] else ''}</div>" for p in day["prs"])
        body = "".join(f"<div class=day-list><h4>{label}</h4>{items}</div>" for label, items in
                       (("Chats", chats_html), ("Your commits", commits_html), ("Your pull requests", prs_html)) if items)
        sections.append(_project_section("today", name, len(day["chats"]), f"<div class=day>{_day_summary(day['counts'])}{body}</div>"))
    return f"<p class=day-total>{_day_summary(totals)}</p>{''.join(sections)}" if sections else ""


def _day_summary(n):
    parts = [f"{n['chats']} chat{'s' if n['chats'] != 1 else ''}"]
    if n["commits"]:
        parts.append(f"{n['commits']} commit{'s' if n['commits'] != 1 else ''}" + (f" ({n['local']} not pushed)" if n["local"] else ""))
    if n["opened"] or n["merged"]:
        parts.append(f"{n['opened']} PR{'s' if n['opened'] != 1 else ''} opened, {n['merged']} merged")
    if n["tokens"]:
        parts.append(f"{_count(n['tokens'])} tokens")
    return f"<div class=day-summary>{' · '.join(parts)}</div>"


KIND_LABELS = {"wait": ("Waiting for you", "A question or an approval"), "review": ("Ready for review", "A turn finished with work to look at"),
               "stalled": ("Stalled", "A turn stopped updating for 10 minutes"), "overlap": ("Same files", "Two chats edited the same unpushed files"),
               "shared": ("Same folder", "Two active chats work in one folder"), "pr": ("Pull request problems", "Checks fail, or changes requested"),
               "health": ("Cannot read data", "A harness's files stopped making sense")}
SETTINGS_NOTES = {"saved": ("ok", "Saved."), "mac_tested": ("ok", "Saved, and a test shown on this Mac."),
                  "mac_off": ("warn", "Saved. No test: notifications on this Mac are off."),
                  "phone_tested": ("ok", "Saved, and a test sent. It should be on your phone now."),
                  "phone_off": ("warn", "Saved. No test: set a topic first.")}


NOTIFICATION_SETTINGS = "x-apple.systempreferences:com.apple.Notifications-Settings.extension"
MAC_SHOWN_BY = {
    "app": "Shown by Agent Sessions: a click opens the chat.",
    "not_allowed": f"Agent Sessions may not notify, so Script Editor shows them and a click opens nothing. "
                   f"<a href='{NOTIFICATION_SETTINGS}'>Allow it in System Settings</a> (Notifications → Agent Sessions).",
    "not_running": "Shown by Script Editor: a click opens nothing. Turn on the menu bar icon below so Agent Sessions shows them.",
}


def settings_page(qs, project=""):
    return index_page("settings", project, qs)


def _segments(title, name, options, selected):
    """A small fixed choice: radio inputs drawn as one row of buttons. options: (value, id, text)."""
    labels = "".join(f"<label><input type=radio name={name} value='{v}'{f' id={id_}' if id_ else ''}{' checked' if v == selected else ''}>"
                     f"<span>{text}</span></label>" for v, id_, text in options)
    return f"<fieldset class=segments><legend class=visually-hidden>{title}</legend>{labels}</fieldset>"


def _switch_segments(title, name, flag):
    """On or Off. Off has an empty value: common.read_switch reads it as off."""
    return _segments(title, name, (("1", "", "On"), ("", "", "Off")), "1" if flag else "")


def _setting_row(title, text, control, kind=""):
    """One setting: its name and what it does on the left, its control on the right."""
    return f"<div class='choice-row {kind}'><div><strong>{title}</strong><p class=muted>{text}</p></div>{control}</div>"


def settings_html(qs):
    """Settings: where each kind of alert goes (this Mac, this browser, your phone), and each channel's own options."""
    mac, phone, startup = read_mac_settings(), read_phone_settings(), read_startup()
    listed = lambda config: config["kinds"] if isinstance(config.get("kinds"), list) else list(PHONE_KINDS)
    mac_kinds, phone_kinds = listed(mac), listed(phone)
    quiet = phone.get("quiet") if isinstance(phone.get("quiet"), list) and len(phone["quiet"]) == 2 else None
    value = lambda v: html.escape(str(v), quote=True)
    on = lambda flag: " checked" if flag else ""
    topic, server = phone.get("topic", ""), phone.get("server", "https://ntfy.sh")
    tone, text = (("warn", qs["error"]) if qs.get("error") else next((SETTINGS_NOTES[k] for k in SETTINGS_NOTES if qs.get(k)), ("", "")))
    note = f"<p class='toast {tone}' role=status>{html.escape(text)}</p>" if text else ""
    alert_rows = "".join(_setting_row(label, help_, (
        f"<fieldset class='segments many'><legend class=visually-hidden>{label}: send to</legend>"
        f"<label><input type=checkbox name=mac_kinds value={k}{on(k in mac_kinds)}><span>Mac</span></label>"
        f"<label><input type=checkbox class=bn-kind value={k}><span>Browser</span></label>"
        f"<label class=to-phone><input type=checkbox name=phone_kinds value={k}{on(k in phone_kinds)}><span>Phone</span></label></fieldset>"))
        for k, (label, help_) in KIND_LABELS.items())
    # The browser and theme choices are kept in this browser, so their sections are outside the form.
    theme = _segments("Color theme", "theme", (("system", "theme-system", "System"), ("light", "theme-light", "Light"),
                                               ("dark", "theme-dark", "Dark")), "system")
    browser = _segments("Notifications in this browser", "bn", (("on", "bn-on", "On"), ("off", "bn-off", "Off")), "off")
    remove_token = _setting_row("Saved token", "Remove removes the saved token when you save.", _segments(
        "Saved token", "clear_token", (("", "", "Keep"), ("1", "", "Remove")), "")) if phone.get("token") else ""
    token_hint = "Saved: leave empty to keep" if phone.get("token") else "Only for a server with access control"
    return f"""<p class=muted>Choose which events need your attention and where to receive alerts.</p>
<nav class=settings-nav aria-label="Settings sections"><a href=#alerts>Alerts</a><a href=#mac>This Mac</a>
<a href=#startup>Startup</a><a href=#browser>Browser</a><a href=#phone>Phone</a><a href=#appearance>Appearance</a></nav>{note}
<div class=settings>
<section class='card choices' id=browser><h2>This browser <span class='chip off' id=bn-chip>Off</span></h2>
{_setting_row("Notifications", "Keep a tab open to receive alerts. Select an alert to open its session or pull request.", browser)}
<p id=bn-state class=state>Off in this browser.</p>
{_setting_row("Test", "Show a test notification in this browser.", "<button type=button id=bn-test class=alt>Show a test</button>")}</section>
<section class='card choices' id=appearance><h2 class=visually-hidden>Appearance</h2>
{_setting_row("Theme", "The colors of every page in this browser. System follows the setting of this device.", theme)}</section>
</div>
<form method=post action=/settings class=settings id=settings>
<section class='card choices' id=alerts><h2>Where alerts go</h2>
{alert_rows}
<p class='muted small'>This browser saves its choices immediately. Select Save changes for Mac and phone settings.
<a href=#phone class=phone-hint>Set a topic to turn on phone alerts.</a></p></section>
<section class='card choices' id=mac><h2 class=visually-hidden>This Mac</h2>
{_setting_row("Notifications", MAC_SHOWN_BY[mac_app_status()], _switch_segments("Notifications on this Mac", "mac_on", mac.get("off") is not True))}
{_setting_row("Sound", "Play a sound with each notification.", _switch_segments("Sound", "mac_sound", mac.get("sound") is not False))}
{_setting_row("Test", "Save the settings and show a test notification on this Mac.", "<button formaction=/settings/test/mac class=alt>Save and show a test</button>")}</section>
<section class='card choices' id=startup><h2 class=visually-hidden>Startup</h2>
{_setting_row("Start at login", "Start this page when you log in. macOS restarts the server after a crash. Use sessions-stop to stop it.",
              _switch_segments("Start at login", "login_start", startup["login"]))}
{_setting_row("Menu bar icon", "The icon shows waiting sessions and review requests. The first build can take a minute.",
              _switch_segments("Menu bar icon", "menu_bar", startup["tray"]))}</section>
<section class='card choices' id=phone><h2>Your phone <span class=muted>through <a href=https://ntfy.sh target=_blank rel=noopener>ntfy</a></span>
<span class='chip {"on" if topic else "off"}'>{"On" if topic else "Not set up"}</span></h2>
<h3>Connection</h3>
{_setting_row("Topic", "Subscribe to this topic in the ntfy app. Anyone who knows the topic can read alerts on a public server. Use a long, random topic.",
              f"<div class=topic><input name=topic id=topic aria-label=Topic value='{value(topic)}' placeholder='Empty: phone alerts off'"
              " pattern='[A-Za-z0-9_\\-]{1,64}' autocomplete=off spellcheck=false>"
              "<button type=button class=alt id=new-topic>New random topic</button><button type=button class=alt id=copy-topic>Copy</button></div>", "field-row")}
{_setting_row("Server", "The ntfy server that receives the alerts.",
              f"<input name=server aria-label=Server value='{value(server)}' inputmode=url spellcheck=false>", "field-row")}
{_setting_row("Access token", "Only a server with access control needs a token. The page never shows a saved token.",
              f"<input type=password name=token aria-label='Access token' autocomplete=off placeholder='{token_hint}'>", "field-row")}
{remove_token}
<h3>Content</h3>
{_setting_row("Detail", "Brief gives the kind and project: “Waiting for you · project”. Full adds the prompt or pull request title, which pass through the ntfy server.",
              _segments("Detail", "detail", (("brief", "", "Brief"), ("full", "", "Full")), "full" if phone.get("full") else "brief"))}
<h3>Quiet hours</h3>
{_setting_row("Hold alerts", "Hold the alerts during the quiet hours, then send one summary.", _switch_segments("Hold alerts", "quiet_on", quiet))}
{_setting_row("Hours", "The start and the end of the quiet hours.",
              f"<div class=hours><input type=time name=quiet_start value='{value(quiet[0] if quiet else "22:00")}' aria-label='Quiet from'> to "
              f"<input type=time name=quiet_end value='{value(quiet[1] if quiet else "08:00")}' aria-label='Quiet until'></div>")}
{_setting_row("Test", "Save the settings and send a test alert to your phone.", "<button formaction=/settings/test/phone class=alt>Save and send a test</button>")}</section>
<div class=savebar id=savebar hidden><span>Unsaved changes</span><button type=button class=alt id=discard>Discard</button><button>Save changes</button></div>
</form>{SETTINGS_JS}"""

ICONS = {
    "activity": "M4 5h2m4 0h10M4 12h2m4 0h10M4 19h2m4 0h10",
    "usage": "M4 20V9M12 20V4M20 20v-7",
    "favorites": "M12 2l3 6.5 7 1-5 5 1.2 7L12 18l-6.2 3.5 1.2-7-5-5 7-1z",
    "overview": "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
    "stalled": "M4 4h16v16H4zM10 9v6M14 9v6",
    "overlap": "M3 3h12v12H3zM15 9h6v12H9v-6",
    "working": "M8 5v14l11-7z",
    "active": "M2 12h5l3-9 4 18 3-9h5",
    "all": "M3 4h18v13H9l-6 4z M7 9h10M7 13h6",
    "waiting": "M12 7v5l4 2 M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0",
    "later": "M12 7v5l4 2 M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0",
    "review": "M5 3h14v18H5z M8 12l3 3 5-6",
    "work": "M12 16V3L6 9m6-6 6 6 M4 15v6h16v-6",
    "prs": "M5 7v10M19 17v-6q0-6-6-6h-2l3-3m-3 3 3 3 M7 5a2 2 0 1 1-4 0 2 2 0 1 1 4 0 M7 19a2 2 0 1 1-4 0 2 2 0 1 1 4 0 M21 19a2 2 0 1 1-4 0 2 2 0 1 1 4 0",
    "worktrees": "M3 5h7l2 3h9v12H3z",
    "today": "M3 5h18v16H3zM3 10h18M8 3v4M16 3v4",
    "archived": "M3 4h18v5H3zM5 9v11h14V9M10 13h4",
    "settings": "M3 6h4m4 0h10M3 18h10m4 0h4M7 4h4v4H7zM13 16h4v4h-4z",
    "menu": "M3 4h18v16H3zM9 4v16",
}
SECTIONS = {"Workspace": ("overview", "active", "working", "all", "favorites", "archived"), "Needs attention": ("waiting", "review", "later", "stalled"),
            "Development": ("work", "overlap", "prs", "worktrees"), "Insights": ("today", "activity", "usage")}


def icon(key):
    return f"<svg viewBox='0 0 24 24' aria-hidden=true><path d='{ICONS[key]}'></path></svg>"


PAGE_DESCRIPTIONS = {
    "active": "This page shows sessions that are running, waiting for your input, or stalled.",
    "working": "This page shows only sessions where an agent is currently working.",
}


def navigation(tabs, group):
    entries = {key: (label, n) for key, label, n in tabs}
    links = []
    for section, keys in SECTIONS.items():
        links.append(f"<strong>{section}</strong>")
        for key in keys:
            if key not in entries:
                continue
            label, n = entries[key]
            url = f"/?g={key}"
            current = " aria-current=page" if key == group else ""
            style = f"'badge b-{key}'" if key in ("waiting", "review", "stalled") and n else "muted"
            count = f" <span class={style}>{n}</span>" if n is not None else ""
            if key == "favorites":
                count = " <span id=favorite-count class=muted></span>"
            tooltip = html.escape(PAGE_DESCRIPTIONS.get(key, label))
            links.append(f"<a class=tab title='{tooltip}' href='{url}'{current}>{icon(key)}<span>{label}{count}</span></a>")
    return "".join(links)


def activity_html(sessions):
    events = []
    since = datetime.now().timestamp() - 86400
    for s in sessions:
        url = f"/s?tool={s['tool']}&id={quote(s['id'])}"
        project = project_of(s)
        source = f"{HARNESSES[s['tool']]} · {_labels.get(project, project)}"
        dated = False
        for role, text, stamp in s["messages"]:
            at = _epoch(stamp)
            if role in ("user", "assistant") and at and at >= since:
                events.append((at, source, url, "Prompt" if role == "user" else "Reply", _title(text)))
                dated = True
        if not dated:
            events.append((s["ts"], source, url, "Session", s["prompt"] or s["title"]))
    if not events:
        return "<p class=muted>No session activity in the last 24 hours.</p>"
    rows = []
    for at, source, url, label, title in sorted(events, key=lambda e: -e[0])[:200]:
        search = html.escape(f"{source} {label} {title}".lower(), quote=True)
        rows.append(f"<li data-search='{search}'><time>{datetime.fromtimestamp(at):%b %d, %H:%M}</time><span>{label}</span>"
                    f"<a href='{url}'>{html.escape(title or 'Open session')}<small>{html.escape(source)}</small></a></li>")
    return ("<p class='muted small'>Latest 200 prompts and replies in the last 24 hours. Sessions without dated messages show their latest activity.</p>"
            f"<ol class=timeline>{''.join(rows)}</ol>")


def usage_history(project, total):
    today = datetime.now().date()
    try:
        history = state.read_usage()
    except ValueError:
        return "<p class=health>Cannot read usage history.</p>"
    key = state.usage_key(project)
    days = state.usage_days(today)
    values = [total] + [history.get(day, {}).get(key) for day in days[1:]]
    def chart(rows):
        peak = max([1] + [n for _, n in rows if n is not None])
        items = []
        for label, n in rows:
            value = "No data" if n is None else f"{n:,}"
            bar = "" if n is None else f"<progress aria-label='{label} tokens' value={n} max={peak}></progress>"
            items.append(f"<li><span>{label}</span><b>{value}</b>{bar}</li>")
        return "<ul class=breakdown>" + "".join(items) + "</ul>"
    weeks = []
    for start in range(0, 28, 7):
        known = [n for n in values[start:start+7] if n is not None]
        label = f"{days[start+6]} – {days[start]} · {len(known)}/7 days"
        weeks.append((label, sum(known) if known else None))
    return ("<h2>Token history</h2><p class=muted>Each day shows the last total the app observed. "
            "Missing days do not contribute to weekly totals.</p><div class=overview>"
            "<section><h3>Last seven days</h3>" + chart(list(zip(days[:7], values[:7]))) +
            "</section><section><h3>Rolling weeks</h3>" + chart(weeks) + "</section></div>")


def usage_html(sessions, project=""):
    total = sum(s["tokens_today"][0] for s in sessions)
    history = usage_history(project, total)
    current = [s for s in sessions if not s["archived"]]
    waiting = [s["ts"] for s in current if s["status"] == "waiting"]
    finished = sum(not s["turn_open"] and s["status"] in ("review", "idle") for s in current)
    summary = f"<p>{finished} sessions with a finished turn · {len(waiting)} waiting"
    if waiting:
        summary += f" · Longest wait <span data-time={int(min(waiting))}></span>"
    summary += " · Last 24 hours, excluding archived sessions</p>"
    if not total:
        return summary + "<p class=muted>No session has reported token usage today.</p>" + history
    def breakdown(title, key):
        buckets = {}
        for s in sessions:
            tokens, cached = s["tokens_today"]
            if tokens:
                bucket = buckets.setdefault(key(s), [0, 0])
                bucket[0] += tokens
                bucket[1] += cached
        items = []
        for name, (tokens, cached) in sorted(buckets.items(), key=lambda entry: -entry[1][0]):
            items.append(f"<li><span>{html.escape(name)}</span><b>{tokens:,}</b>"
                         f"<small>{cached:,} cached · {cached / tokens:.1%} cached share</small><progress aria-label='Share of tokens' value={tokens} max={total}></progress></li>")
        return f"<section><h2>{title}</h2><ul class=breakdown>{''.join(items)}</ul></section>"
    return (summary + f"<h2>{total:,} tokens today</h2><p class=muted>Reported totals include subagents and archived sessions. Cached input counts toward the total.</p>"
            "<div class=overview>" + breakdown("By agent", lambda s: HARNESSES[s["tool"]]) +
            breakdown("By project", lambda s: _labels[project_of(s)]) +
            breakdown("By session model", lambda s: ", ".join(sorted(set(s["models"]))) or "Unknown") +
            "</div><p class=muted>Sessions with multiple models appear under their combined names. "
            "Subagent tokens count toward the parent session.</p>" + history)


def overview_html(sessions, tabs, day_chats, project):
    counts = {key: n for key, _, n in tabs}
    attention = [("waiting", "Waiting for your answer"), ("review", "Ready for review"),
                 ("stalled", "Stalled sessions"), ("overlap", "Sessions editing the same files"),
                 ("work", "Sessions with local changes"), ("failed", "Pull requests with failed checks")]
    items = "".join(f"<a href='/?g={key}' class='queue queue-{key}'><b>{counts[key]}</b>{label}</a>"
                    for key, label in attention if counts[key])
    waiting = min((s for s in sessions if s["status"] == "waiting"), key=lambda s: s["ts"], default=None)
    if waiting:
        question = html.escape(_short_title(_decision(waiting) or waiting["prompt"]))
        url = f"/s?tool={waiting['tool']}&id={quote(waiting['id'])}"
        items = f"<a class=oldest href='{url}'><strong>Longest wait</strong> {question}</a>" + items
    if not items:
        items = "<p class=muted>No sessions need your attention.</p>"
    _, totals = summarize_today(day_chats, project)
    today = [("Sessions", totals["chats"]), ("Commits", totals["commits"]), ("PRs opened", totals["opened"]),
             ("PRs merged", totals["merged"]), ("Tokens", _count(totals["tokens"]))]
    usage = "".join(f"<a href='/?g={'usage' if label == 'Tokens' else 'today'}'>{label}<b>{value}</b></a>" for label, value in today)
    working = sorted((s for s in sessions if s["status"] == "active"), key=lambda s: -s["ts"])
    concurrent = {}
    for chat in working:
        folder = project_of(chat)
        if folder:
            concurrent[folder] = concurrent.get(folder, 0) + 1
    teams = "".join(f"<p>{project_html(folder)} · {count} active sessions</p>"
                    for folder, count in concurrent.items() if count > 1)
    finished = sorted((s for s in sessions if s["status"] == "review"), key=lambda s: -s["ts"])
    completed = _group("Recently finished", finished[:3], "finished") if finished else ""
    recent = _group("Working", working[:5], "working", heading=False) or "<p class=muted>No agents are working right now.</p>"
    return f"""<div class=overview><section><h2>Needs attention</h2><div class=attention>{items}</div></section>
<section><h2>Today</h2><div class=totals>{usage}</div></section></div>
<section class=memory-slot data-memory=overview hidden></section>
<div class=section-title><h2>Working now</h2><a href='/?g=working'>View all ({len(working)})</a></div>{teams}{recent}{completed}"""


SEARCH = """<dialog id=search-dialog aria-label="Quick search"><div class=section-title><h2>Quick search</h2>
<button class=alt id=cancel-search>Close</button></div><input type=search id=quick aria-label="Find sessions, pages or projects"
placeholder="Find sessions, pages or projects"><p class=muted role=status id=quick-info></p><div id=matches></div></dialog>"""

OVERLAP_HELP = """Two or more sessions edited a file that still has uncommitted or unpushed changes.
They may have edited different lines, so an overlap does not confirm a Git conflict."""


def session_filters(group: str) -> str:
    status = " hidden" if group in ("waiting", "stalled", "working", "review", "later") else ""
    overlap = " hidden" if group in ("archived", "overlap") else ""
    return f"""<div id=filters>
<input type=search aria-label="Search this view" id=q placeholder="Search sessions, projects or files">
<select id=agent aria-label=Agent><option value="">All agents</option></select>
<select id=model aria-label=Model><option value="">All models</option></select>
<select id=hours aria-label="Last activity"><option value="">Last 24 hours</option>
<option value=1>Last hour</option><option value=6>Last 6 hours</option><option value=12>Last 12 hours</option></select>
<div class=filter-picker{" hidden" if status and overlap else ""}>
<button id=more-filters class=alt aria-expanded=false aria-controls=extra-filters>Filters</button>
<section id=extra-filters hidden aria-label="More filters">
<select id=status aria-label=Status{status}><option value="">All statuses</option></select>
<div class=overlap-filter{overlap}>
<label><input id=overlap type=checkbox aria-describedby=overlap-text> File overlaps</label>
<button id=explain type=button aria-label="What are file overlaps?" aria-expanded=false aria-controls=overlap-help>
<svg viewBox="0 0 20 20" aria-hidden=true><circle cx="10" cy="10" r="8"></circle><path d="M10 9v5m0-8v.3"></path></svg></button></div>
</section></div>
<div class=view-picker>
<button id=presets aria-expanded=false aria-controls=preset-panel>
<svg viewBox="0 0 20 20" aria-hidden=true><path d="M5 3h10v14l-5-3-5 3z"></path></svg>
Saved views<span id=preset-count></span></button>
<section id=preset-panel hidden aria-label="Saved views">
<strong>Saved views</strong><small class=muted id=view-scope></small>
<div id=saved></div></section></div>
</div>
<div class=queue-tools><span id=chips></span>
<button id=new-view class=alt hidden>＋ Save view</button>
<button id=reset-filters class=alt hidden>Reset</button></div>
<details id=overlap-help class=filter-panel{"" if group == "overlap" else " hidden"}>
<summary>What counts as a file overlap?</summary><p id=overlap-text>{OVERLAP_HELP}</p>
<p>{"Each file lists its sessions. Select Compare sessions to see them together." if group == "overlap" else "Select a session to see which files and sessions overlap."} Only edits that agents report appear here. A shared folder alone does not count.</p></details>
<div class=view-notice><span id=save-info role=status></span><button id=undo-view class=alt hidden>Undo</button></div>
<dialog id=view-dialog aria-labelledby=view-title>
<form id=save-form>
<h2 id=view-title>Save view</h2>
<label for=name>Name</label>
<input id=name type=text placeholder="Waiting for Codex approval" maxlength=50 autocomplete=off required>
<strong>Included settings</strong><div id=view-summary></div>
<span id=view-location class=muted></span>
<span id=view-error role=alert></span>
<div class=view-actions><button id=cancel-view type=button class=alt>Cancel</button><button id=save>Save</button></div>
</form></dialog>"""


def git_filter(group):
    if group == "prs":
        options = [("", "All pull requests"), ("failing", "Checks failing"), ("changes", "Changes requested"),
                   ("approved", "Approved"), ("draft", "Drafts")]
    elif group == "worktrees":
        options = [("", "All worktrees"), ("safe", "Safe to remove"), ("kept", "Keep"), ("gone", "Missing folder")]
    else:
        return ""
    return ("<select id=git-filter aria-label='Filter by Git status'>" +
            "".join(f"<option value='{key}'>{label}</option>" for key, label in options) + "</select>")


def index_page(group, project="", qs=None):
    page_version = version()
    everything = snapshot()
    all_projects = recent_projects(everything)
    _labels.update(project_labels(all_projects))
    if project not in all_projects:
        project = ""
    if project:  # the header's project filter applies to every tab
        everything = [s for s in everything if project in projects_of_chat(s)]
    sessions = [s for s in everything if not s["archived"]]
    archived = [s for s in everything if s["archived"]]
    prs = state._open_prs  # read live: the pull request thread replaces it
    prs = prs if prs is None or not project else filter_prs(prs, project)
    if group not in ("activity", "usage", "overview", "failed", "active", "prs", "today", "worktrees", "archived", "settings", *LISTS):
        group = "active"
    day_chats = chats_today(everything)
    tabs = [("active", "In progress", sum(s["status"] in ("waiting", "stalled", "active") for s in sessions))]
    tabs += [(k, label, sum(bool(pick(s)) for s in sessions)) for k, (label, pick, *_) in LISTS.items()]
    if project:
        tabs = [(k, label, sum(project in work_projects(s) for s in sessions) if k == "work" else n)
                for k, label, n in tabs]
    tabs.append(("prs", "Pull requests", "…" if prs is None else len(prs)))
    tabs.extend([("today", "Today", len(day_chats)), ("activity", "Activity", None), ("usage", "Usage", None)])
    trees = list_worktrees(all_projects if not project else [project], sessions)
    if all_projects or group == "worktrees":
        tabs.append(("worktrees", "Worktrees", sum(t["status"] == "safe" for _, t in trees)))
    if archived or group == "archived":
        tabs.append(("archived", "Archived", len(archived)))
    failed = None if prs is None else [(pr, chats) for pr, chats in prs if pr["checks"] == "failing"]
    tabs += [("overview", "Overview", None), ("failed", "Failed checks", "…" if failed is None else len(failed)), ("settings", "Settings", None)]
    available = html.escape(json.dumps([f"{s['tool']}:{s['id']}" for s in everything]))
    nav = navigation(tabs, group)
    heading = next(label for key, label, _ in tabs if key == group)
    description = PAGE_DESCRIPTIONS.get(group)
    if group == "overview":
        groups = overview_html(sessions, tabs, day_chats, project)
    elif group == "favorites":
        reset = " <a href=# data-reset>Show all projects</a>" if project else ""
        groups = (f"<div class=session-list id=favorite-list hidden>{_rows(everything, group=group)}</div>"
                  f"<p id=no-favorites class=empty hidden>No {EMPTY_FILTERED['favorites']} for this selection. "
                  f"Select the star beside a session in <a href='/?g=all'>All</a> to add it here.{reset}</p>")
    elif group == "usage":
        groups = usage_html(everything, project) + "<section class=memory-slot data-memory=usage hidden></section>"
    elif group == "activity":
        groups = activity_html(sessions)
    elif group == "failed":
        groups = _pr_table(failed) if failed != [] or state.prs_refresh_failed else "<p class=muted>No open pull requests have failed checks.</p>"
    elif group == "work":
        groups = work_groups(sessions, project, prs) or f"<p class=muted>{LISTS[group][-1]}</p>"
    elif group == "overlap":
        groups = overlap_groups(sessions) or f"<p class=muted>{LISTS[group][-1]}</p>"
    elif group == "active":
        groups = (_group("Waiting for you", [s for s in sessions if s["status"] == "waiting"], "waiting")
                  + _group("Stalled", [s for s in sessions if s["status"] == "stalled"], "stalled")
                  + _group("Active", [s for s in sessions if s["status"] == "active"], "active", projects_of=by_project, heading=False)
                  or "<p class=muted>Nothing waiting or active. Every chat from the last 24 hours is under All.</p>")
    elif group == "prs":
        groups = _pr_table(prs)
    elif group == "archived":
        groups = _group("Archived", archived, "archived", heading=False)
    elif group == "today":
        groups = _today_html(day_chats, project)
    elif group == "worktrees":
        groups = _worktrees_html(trees)
    elif group == "settings":
        groups = ""
    else:
        label, pick, projects_of, empty = LISTS[group]
        groups = _group(label, [s for s in sessions if pick(s)], group, projects_of, heading=False) or f"<p class=muted>{empty}</p>"
    # An empty tab shows one centred message, and the CSS hides its filters (#results>.empty).
    bare = group != "settings" and (not groups or (groups.startswith("<p class=muted>") and "<details" not in groups))
    # Nothing here under a project filter: say so, with a way back to every project.
    if bare and project and not (group in ("prs", "failed") and (prs is None or state.prs_refresh_failed)):
        groups = (f"<p class=empty>No {EMPTY_FILTERED[group]} for {project_html(project, parent=False)}."
                  f" <a href=# data-reset>Show all projects</a></p>")
    elif bare:
        groups = "<p class=empty>" + (groups.removeprefix("<p class=muted>") or f"No {EMPTY_FILTERED[group]}.</p>")
    # Every project by last activity. The page script builds the rows when the list opens.
    listed = [(n, _labels[n], int(ts)) for n, ts in all_projects.items()]
    picker = (f"<button id=proj type=button class=alt popovertarget=proj-list value='{html.escape(project, quote=True)}'"
              f" title='Show only this project, on every tab'><span class=visually-hidden>Project: </span>"
              f"<span id=proj-name>{html.escape(_labels[project]) if project else 'All projects'}</span></button>"
              f"<div id=proj-list popover=auto data-projects='{html.escape(json.dumps(listed), quote=True)}'>"
              "<input id=proj-search type=search aria-label='Find a project' placeholder='Find a project' autocomplete=off>"
              "<nav id=proj-links aria-label=Projects></nav></div>")
    # Tokens used today per harness, by the chats on the page (archived ones too): their cost is spent either way.
    today = {name: sum(s["tokens_today"][0] for s in everything if s["tool"] == tool) for tool, name in HARNESSES.items()}
    usage = " · ".join(f"{name} {_count(n)}" for name, n in today.items() if n)
    usage = f"<span class=usage title='Tokens used today, sub-agents included'>{usage} tokens today</span>" if usage else ""
    # A source the page cannot read: say so, rather than silently showing less.
    retry = ('<button class=alt id=retry-github aria-disabled=true>Retrying…</button>' if state.github_retry.is_set() else
             '<button class=alt id=retry-github>Retry now</button>')
    health = "".join(f"<div class=health title='{html.escape(text, quote=True)}'>⚠ Cannot read {html.escape(source)} since "
                     f"{datetime.fromtimestamp(since):%H:%M}: {html.escape(text[:140])}"
                     f"{' ' + retry if source == 'GitHub' else ''}</div>" for source, (text, since) in health_problems().items())
    placeholder = {"activity": "Search activity", "prs": "Search repositories, branches or titles", "failed": "Search pull requests",
                   "worktrees": "Search branches and paths"}.get(group, "Search prompts, projects, models")
    queue = group in (*LISTS, "active", "archived")
    order = "Longest waiting" if group == "waiting" else "Newest first"
    sort = f"""<select id=sort-order aria-label="Sort sessions within groups"><option value=default>{order}</option>
<option value=active>Working first</option><option value=wait>Waiting first</option><option value=tokens>Most tokens today</option>
<option value=favorite>Favorites first</option></select>""" if queue else ""
    tools = (session_filters(group) if queue else
             f'<div class=bar><input type=search aria-label="Search this view" id=q placeholder="{placeholder}">{git_filter(group)}</div>')
    if group in ("overview", "today", "usage", "settings"):
        tools = "<input type=search id=q hidden>"
    review_tools = """<div id=review-tools>
<progress id=review-progress aria-label="Review progress"></progress><span id=review-count></span>
<span role=status id=review-status></span><button class=alt id=undo-review hidden>Undo</button>
<details><summary>Shortcuts</summary><p>Use J and K to select a session. Press Enter to preview it.
Press Shift+R to mark it reviewed. Press Shift+L to review it later.</p></details>
<button class=alt id=mark-all>Mark all reviewed</button></div>""" if group == "review" else ""
    n = next(n for key, _, n in tabs if key == group)
    tally = (f"<span class=tally> ({n}{' safe to remove' if group == 'worktrees' else ''})</span>"
             if group in ("prs", "worktrees", "today") and isinstance(n, int) else "")
    body = f"""<header class=top><a class=brand href=/>Agent Sessions</a><span id=usage>{usage}</span>
<button id=search-button class=alt aria-keyshortcuts="Meta+k Control+k">Search <kbd>⌘K</kbd></button><span id=live role=status>Live</span>{picker}
<a id=settings-link href=/settings title=Settings{" aria-current=page" if group == "settings" else ""}>{icon("settings")}<span>Settings</span></a></header>
<div class=workspace><nav class=tabs aria-label="Navigation" data-version='{page_version}'>
<button id=menu aria-controls=links aria-label="Toggle navigation">{icon("menu")}</button><div id=links data-available='{available}'>{nav}</div></nav>
<div id=nav-width class=divider role=separator tabindex=0 aria-orientation=vertical aria-label="Sidebar width"
 aria-controls=links aria-valuemin=190 aria-valuemax=320 aria-valuenow=222></div>
<section id=workspace data-group="{group}"><div id=health aria-live=polite>{health}</div>
<div class=page-heading><h1>{"All sessions" if group == "all" else heading}{'<span id=matches-count role=status></span>' if queue else tally}</h1>
{_pr_refresh() if group == "prs" else ""}
{'<button class=alt id=toggle-filters aria-controls=filters hidden>Search and filters</button>' if review_tools else ""}
{sort}{COLLAPSE[0]}
{f'<p class=muted>{html.escape(description)}</p>' if description else ""}
</div>
{tools}{review_tools}
<div class=split><div class=list>{settings_html(qs or {}) if group == "settings" else ""}<div id=results>{groups}</div><p id=no-results class=empty hidden>No matches. <button class=alt id=clear>Clear filters</button></p></div>
<div id=pane-width class=divider role=separator tabindex=0 aria-orientation=vertical aria-label="Preview width"
 aria-controls=preview aria-valuemin=36 aria-valuemax=60 aria-valuenow=46></div>
<aside id=preview hidden aria-label="Session details"><div class=preview-head><a id=full>Full transcript ↗</a>
<button id=previous class=alt>Previous</button><button id=next class=alt>Next</button><button id=close-preview class=alt>Close</button></div><div id=conversation></div></aside></div></section></div>
{SEARCH}<script>{JS}</script>{COLLAPSE[1]}"""
    return page("Settings" if group == "settings" else "Agent sessions", body)


LIST_ITEM = re.compile(r"(\s*)([-*+]|\d+[.)])\s+(.*)")


def _inline(text):
    """Escaped text with Markdown `code`, **bold**, *italic* and links."""
    text = text.replace("\\0", "�")
    codes = []

    def keep(m):  # code is set aside so nothing else changes it
        codes.append(f"<code>{html.escape(m[1])}</code>")
        return f"\0{len(codes) - 1}\0"

    text = html.escape(re.sub(r"`([^`\n]+)`", keep, text))  # quotes too: URLs below land in href='...'
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])", r"<i>\1</i>", text)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"<a href='\2' target=_blank>\1</a>", text)
    text = re.sub(r"\[([^\]]+)\]\([^)\s]+\)", r"<u>\1</u>", text)  # a link to a local file: its name
    text = re.sub(r"(?<!['>])\bhttps?://[^\s<]+[^\s<.,:;)\]]", lambda m: f"<a href='{m[0]}' target=_blank>{m[0]}</a>", text)
    return re.sub(r"\0(\d+)\0", lambda m: codes[int(m[1])], text)


def markdown(text):
    """The Markdown agents write, as HTML: code blocks, headings, tables,
    lists, quotes and paragraphs. Line breaks inside a paragraph are kept."""
    lines, out, para, i = text.split("\n"), [], [], 0

    def flush():
        if para:
            out.append("<p>" + "<br>".join(_inline(line) for line in para) + "</p>")
            para.clear()

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        heading = re.match(r"(#{1,6})\s+(.*)", stripped)
        item = LIST_ITEM.match(line)
        if stripped.startswith("```"):
            flush()
            end = next((j for j in range(i + 1, len(lines)) if lines[j].strip().startswith("```")), len(lines))
            out.append(f"<pre><code>{html.escape(chr(10).join(lines[i + 1:end]))}</code></pre>")
            i = end + 1
        elif not stripped:
            flush()
            i += 1
        elif heading:
            flush()
            out.append(f"<h4>{_inline(heading[2])}</h4>")
            i += 1
        elif stripped.startswith("|") and i + 1 < len(lines) and re.fullmatch(r"\|?[\s:|-]*-{3,}[\s:|-]*", lines[i + 1].strip()):
            flush()
            end = next((j for j in range(i, len(lines)) if not lines[j].strip().startswith("|")), len(lines))
            cells = lambda row: [c.strip() for c in row.strip().strip("|").split("|")]
            head = "".join(f"<th>{_inline(c)}</th>" for c in cells(line))
            body = "".join("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in cells(row)) + "</tr>" for row in lines[i + 2:end])
            out.append(f"<table class=md><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>")
            i = end
        elif item:
            flush()
            # Keep the author's own numbering; nested items by their indent.
            marker = "•" if item[2] in "-*+" else item[2]
            out.append(f"<div class=li style='margin-left:{len(item[1]) * 7}px'><span class=mk>{html.escape(marker)}</span><span>{_inline(item[3])}</span></div>")
            i += 1
        elif stripped.startswith(">"):
            flush()
            out.append(f"<blockquote>{_inline(stripped.lstrip('> '))}</blockquote>")
            i += 1
        else:
            para.append(line)
            i += 1
    flush()
    return "".join(out)


def _local_time(stamp, form="%b %-d, %H:%M"):
    """An ISO timestamp in this Mac's time zone, or "" when there is none."""
    at = _epoch(stamp)
    return datetime.fromtimestamp(at).strftime(form) if at else ""


def _messages_html(turn, you="You"):
    """A turn's messages; a sub-agent's tool calls run together in one block."""
    parts, calls = [], []

    def flush():
        if calls:
            parts.append(f"<div class='msg tool'><div class=role>{len(calls)} tool call{'s' if len(calls) != 1 else ''}</div>{''.join(calls)}</div>")
            calls.clear()

    for r, t, ts in turn:
        if r == "tool":
            calls.append(f"<div class=call>{html.escape(t)}</div>")
            continue
        flush()
        parts.append(f"<div class='msg {r}'><div class=role>{ {'user': you, 'note': 'Note'}.get(r, 'Agent')} · {_local_time(ts)}</div>"
                     f"<div class=md>{markdown(t)}</div></div>")
    flush()
    return "".join(parts)


def session_context(s):
    parts = []
    edits = state.recent_edits(s) if s["status"] == "review" or s.get("review_choice") else []
    if edits:
        files = "".join(f"<li><code>{html.escape(path)}</code></li>" for path in edits)
        parts.append(f"<details open><summary>Files edited since your last message ({len(edits)})</summary><ul>{files}</ul></details>")
    if s["status"] == "waiting" and s["question"] and s["question"] != _decision(s):
        parts.append(f"<div class='md decision'>{markdown(s['question'])}</div>")
    if s["agents"]:
        parts.append(f"<details class=subagents open><summary>Subagents ({len(s['agents'])})</summary>{_agents_html(s)}</details>")
    for work in s["work"]:
        files = "".join(f"<li>{label} · <code>{html.escape(path)}</code></li>"
                        for key, label in (("dirty", "Uncommitted"), ("unpushed", "Not pushed")) for path in work[key])
        parts.append(f"<details open><summary>{_work_badge(work)}</summary><ul>{files}</ul></details>")
    if s["overlap"]:
        conflicts = "".join(f"<li>{html.escape(other['title'])} · {html.escape(', '.join(other['files']))}</li>"
                            for other in s["overlap"].values())
        parts.append(f"<details open><summary>File overlaps</summary><ul>{conflicts}</ul></details>")
    return "".join(parts)


def session_page(s, open_turns=3, parent=None, agent=None):
    """The chat as turns, newest first: your message, then the agent's
    replies in order. The newest few are open; the rest show the prompt.
    With parent and agent: that chat's sub-agent, its task first."""
    turns = []
    for role, text, stamp in s["messages"]:
        if role == "user" or not turns:
            turns.append([])
        turns[-1].append((role, text, stamp))
    blocks = []
    for n, turn in enumerate(reversed(turns)):
        role, text, stamp = turn[0]
        summary = _title(text) if role == "user" else "(the agent, before your first message)"
        replies = sum(r == "assistant" for r, _, _ in turn)
        msgs = _messages_html(turn, "Task" if parent else "You")
        blocks.append(f"<details class=turn data-key={len(turns) - n}{' open' if n < open_turns else ''}><summary><span class=when>{_local_time(stamp)}</span>"
                      f"<span class=prompt>{html.escape(summary)}</span><span class=muted>{replies} repl{'ies' if replies != 1 else 'y'}</span></summary>{msgs}</details>")
    note = "<p class=muted>Antigravity keeps full transcripts in a binary format; this shows its summary. Open it to see everything.</p>" if s["tool"] == "agy" else ""
    if parent:
        title = f"{agent['name']}: {agent['task']}" if agent["task"] else agent["name"]
        top = f"<p><a href='/s?tool={parent['tool']}&id={quote(parent['id'])}'>← {html.escape(parent['prompt'] or parent['title'] or 'Chat')}</a></p>"
        actions = "<p class=muted>A sub-agent of that chat: its task, then what it did.</p>"
    else:
        title = s["title"] or "(no prompt)"
        top = "<p><a href='/?g=all'>← All sessions</a></p>"
        actions = f'<div class=actions>{open_form(s)}<button class="alt resume" data-command="{html.escape(resume_command(s), quote=True)}">Copy resume command</button></div>'
        title = _decision(s) if s["status"] == "waiting" else s["prompt"] or title
        if s["status"] == "review":
            title = review_title(s, title)
        actions += session_context(s)
    key = html.escape(s["tool"] + ":" + (agent["id"] if parent else s["id"]))
    review = " data-review" if not parent and s["status"] == "review" and not s["archived"] else ""
    actions += f"<section class=memory-slot data-memory='{key}' data-stamp='{s.get('ts',0)}'{review} hidden></section>"
    body = f"""{top}<article id=transcript><h1>{_inline(title)}</h1>
<p><span class='tag {s['tool']}'>{APP_NAMES[s['tool']]}</span> <span class=muted>{html.escape(', '.join(s['models']) or '')} · {html.escape(s['cwd'].replace(HOME, '~'))}</span></p>
{actions}{note}
<input type=search autocomplete=off class=turn-search aria-label="Search transcript" placeholder="Search transcript"><span class=hits role=status></span>
<div class=bar data-version='{transcript_version(s) if parent else chat_version(s)}'><span class=muted>{len(turns)} turn{'s' if len(turns) != 1 else ''}, newest first</span>{COLLAPSE[0]}</div>{''.join(blocks)}</article>{COLLAPSE[1]}"""
    return page(title, body)


MEMORY_ACCESS = secrets.token_hex(32)


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, body, ctype="text/html; charset=utf-8", headers=()):
        data = body.encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            for k, v in headers:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass  # best effort: the browser moved on (a reload, or an app opening) before the answer arrived

    def _refuse_foreign_host(self):
        """Refuse a request addressed to another name: a site that points its own name at this Mac (DNS rebinding) could read chats."""
        if self.headers.get("Host", "") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
            return False
        self._send(403, "forbidden", "text/plain")
        return True

    def do_GET(self):
        if self._refuse_foreign_host():
            return
        url = urlparse(self.path)
        qs = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path in ("/", "/settings"):
            cookies = dict(part.strip().split("=", 1) for part in self.headers.get("Cookie", "").split(";") if "=" in part)
            project = unquote(cookies.get("project", ""))
            return self._send(200, settings_page(qs, project) if url.path == "/settings" else index_page(qs.get("g", "overview"), project))
        if url.path == "/summary":  # for the menu bar icon
            return self._send(200, json.dumps(summarize_status()), "application/json", [("Cache-Control", "no-store")])
        if url.path == "/notices":  # for browser notifications and the menu bar app: what came after the id it saw last
            if qs.get("mac") in ("0", "1"):  # the menu bar app; 1: allowed to notify, so it shows this Mac's notifications
                note_mac_app(qs["mac"] == "1")
            after = int(qs["after"]) if qs.get("after", "").isdigit() else None
            return self._send(200, json.dumps(recent(after)), "application/json", [("Cache-Control", "no-store")])
        if url.path == "/version":  # with tool and id: one chat's page
            if "agent" in qs:  # a sub-agent's page
                sub = find_agent(qs.get("tool"), qs.get("id"), qs["agent"])[1]
                digest = transcript_version(sub) if sub else "gone"
            elif "id" in qs:  # a chat's page
                s = find(qs.get("tool"), qs.get("id"))
                digest = chat_version(s) if s else "gone"
            else:
                digest = version()
            return self._send(200, digest, "text/plain", [("Cache-Control", "no-store")])
        if url.path == "/agent":
            agent, sub = find_agent(qs.get("tool"), qs.get("id"), qs.get("agent"))
            if not sub:
                return self._send(404, page("Not found", "<p>No transcript for that sub-agent. <a href=/>Back</a></p>"))
            return self._send(200, session_page(sub, parent=find(qs.get("tool"), qs.get("id")), agent=agent))
        if url.path == "/s":
            s = find(qs.get("tool"), qs.get("id"))
            return self._send(200, session_page(s)) if s else self._send(404, page("Not found", "<p>No such session. <a href=/>Back</a></p>"))
        self._send(404, "not found", "text/plain")

    def do_POST(self):
        if self._refuse_foreign_host():
            return
        # Only this page may open sessions or change settings: refuse requests from other sites.
        origin = self.headers.get("Origin", "")
        if origin not in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"):
            return self._send(403, "forbidden", "text/plain")
        length = int(self.headers.get("Content-Length", 0))
        if self.path in ("/retry-github", "/refresh-prs"):
            state.github_retry.set()
            return self._send(202, "", "text/plain")
        if self.path == "/review-batch":
            if not 0 < length <= 262144:
                return self._send(400, "Invalid review size.", "text/plain")
            try:
                payload = json.loads(self.rfile.read(length))
            except (ValueError, RecursionError):
                return self._send(400, "Invalid review.", "text/plain")
            targets = payload.get("targets") if isinstance(payload, dict) else None
            if not isinstance(targets, dict) or not targets or payload.get("decision") not in (
                    "reviewed", "later", "undo-reviewed", "undo-later"):
                return self._send(400, "Invalid review.", "text/plain")
            if not state.review_batch(snapshot(refresh=True), targets, payload["decision"]):
                return self._send(409, "The queue changed. Check the sessions and try again.", "text/plain")
            snapshot(refresh=True)
            return self._send(200, "OK", "text/plain")
        fields = parse_qs(self.rfile.read(min(length, 8192)).decode())
        if self.path in ("/integration", "/memory/open", "/memory/connect"):
            if origin != "http://" + self.headers.get("Host", "") or self.headers.get("X-Agent-Sessions") != "1":
                return self._send(403, "forbidden", "text/plain")
            private = [("Cache-Control", "no-store")]
            if self.path == "/memory/connect":
                if not memc.redeem(fields.get("ticket", [""])[0]):
                    return self._send(403, "forbidden", "text/plain", private)
                return self._send(200, json.dumps({"access": MEMORY_ACCESS}), "application/json", private)
            access = self.headers.get("X-Memory-Access", "")
            if not secrets.compare_digest(access.encode(), MEMORY_ACCESS.encode()):
                return self._send(403, "locked", "text/plain", private)
            data = (memc.projects() if self.path == "/integration" else
                    {"opened": memc.open_target(fields.get("key", [""])[0])})
            return self._send(200, json.dumps(data), "application/json", private)
        if self.path in ("/settings", "/settings/test/mac", "/settings/test/phone"):  # one form: this Mac and the phone
            save_mac_settings(fields)
            error = save_phone_settings(fields) or save_startup_settings(fields)
            if error:
                note = f"error={quote(error)}"
            elif self.path.endswith("/mac"):
                note = "mac_tested=1" if mac_alert("Agent sessions", "Test: notifications on this Mac work") else "mac_off=1"
            elif self.path.endswith("/phone"):
                note = "phone_tested=1" if send_phone("Agent sessions", "Test", "Test from Agent sessions settings") else "phone_off=1"
            else:
                note = "saved=1"
            return self._send(303, "", headers=[("Location", f"/settings?{note}")])
        form = {k: v[0] for k, v in fields.items()}
        back = [("Location", self.headers.get("Referer") or "/")]
        if self.path in ("/reviewed", "/later", "/reopen"):
            key = form.get("tool", "") + ":" + form.get("id", "")
            if not state.review_batch(snapshot(refresh=True), {key: form.get("stamp")}, self.path[1:], single=True):
                return self._send(409, "The session changed. Refresh before reviewing.", "text/plain")
            snapshot(refresh=True)
            return self._send(303, "", headers=back)
        s = find(form.get("tool"), form.get("id"))
        if not s:
            return self._send(404, "no such session", "text/plain")
        if self.path == "/archive":
            archive(s)
            snapshot(refresh=True)
            return self._send(303, "", headers=back)
        if self.path == "/unarchive":
            set_hidden(f"{s['tool']}:{s['id']}", False)
            snapshot(refresh=True)
            return self._send(303, "", headers=back)
        if self.path != "/open":
            return self._send(404, "not found", "text/plain")
        if form.get("where") == "terminal" or not open_in_app(s):
            open_in_terminal(resume_command(s))
        snapshot(refresh=True)
        self._send(303, "", headers=back)

    def log_message(self, *args):
        pass
