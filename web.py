"""The pages: chat lists, pull requests and one chat's history, and the HTTP handler that serves them."""
import html
import json
import re
import shlex
import os
import zlib
from datetime import datetime
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, quote, unquote, urlparse

from common import HARNESSES, HOME, PORT, _epoch, _read_json
from harness import _title
from repos import commits_today, github_repos, main_repo, repo_state, worktrees
import state
from state import PHONE_KINDS, archive, chat_version, find, find_agent, health_problems, mark_reviewed, open_in_app, open_in_terminal, recent, mac_alert, resume_command, save_mac_settings, save_phone_settings, send_phone, set_hidden, snapshot, version


# --- Pages ----------------------------------------------------------------
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


with open(os.path.join(STATIC, "style.css")) as _f:
    CSS = _f.read()


with open(os.path.join(STATIC, "page.js")) as _f:
    JS = _f.read()


with open(os.path.join(STATIC, "notify.js")) as _f:
    NOTIFY_JS = f"<script>{_f.read()}</script>"
with open(os.path.join(STATIC, "settings.js")) as _f:
    SETTINGS_JS = f"<script>{_f.read()}</script>"
with open(os.path.join(STATIC, "chat.js")) as _f:
    CHAT_JS = f"<script>{_f.read()}</script>"


with open(os.path.join(STATIC, "collapse.js")) as _f:
    COLLAPSE = "<button id=collapse type=button class=alt></button>", f"<script>{_f.read()}</script>"  # button, script


def page(title, body):
    return f"<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>{html.escape(title)}</title><style>{CSS}</style></head><body><main>{body}</main>{NOTIFY_JS}</body></html>"


ARCHIVE_HINT = {"codex": "Archive in Codex (codex archive)", "claude": "Hide on this page (Claude Code has no archive command)",
                "agy": "Hide on this page (Antigravity has no archive command)"}


APP_NAMES = {"claude": "Claude", "codex": "Codex", "agy": "Antigravity"}


def open_form(s):
    hidden = (f"<input type=hidden name=tool value={html.escape(s['tool'])}>"
              f"<input type=hidden name=id value='{html.escape(s['id'])}'>")
    return (f"<form method=post action=/open class=open>{hidden}"
            f"<button name=where value=app>Open in {APP_NAMES[s['tool']]}</button>"
            f"<button name=where value=terminal class=alt title='Resume in Terminal'>Terminal</button>"
            + (f"<button formaction=/reviewed class=alt title='Clear it from Ready for review until the agent does more"
               f" (opening it does this too)'>Reviewed</button>" if s.get("review") else "")
            + (f"<button formaction=/unarchive class=alt>Unarchive</button>" if s.get("archived") else
               f"<button formaction=/archive class=alt title='{ARCHIVE_HINT[s['tool']]}'>Archive</button>")
            + "</form>")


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


def _agents_html(s, shown=5):
    """A chat's sub-agents, newest first, the running ones marked; each links
    to its transcript where the harness keeps one (not Antigravity)."""
    agents = s["agents"]
    name = lambda a: (f"<a href='{agent_url(s, a)}'><b>{html.escape(a['name'])}</b></a>" if a.get("log") or a.get("session")
                      else f"<b>{html.escape(a['name'])}</b>")
    lines = "".join(f"<div class=agent><span class='adot{' run' if a['running'] else ''}' title='{'Running' if a['running'] else 'Finished'}'></span>"
                    f"{name(a)} {html.escape(a['task'])} <span class=muted>{datetime.fromtimestamp(a['at']):%H:%M}</span></div>"
                    for a in agents[:shown])
    if len(agents) > shown:
        lines += f"<div class='agent muted'>+{len(agents) - shown} earlier</div>"
    return f"<div class=agents>{lines}</div>" if lines else ""


def _count(n):
    return f"{n / 1e9:.1f}B" if n >= 1e9 else f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}K" if n >= 1e3 else str(n)


def _tokens_html(s):
    """Tokens the chat and its sub-agents used today; how much was cached input on hover."""
    total, cached = s.get("tokens_today") or [0, 0]
    if not total:
        return ""
    return f"<div class=tokens title='{_count(cached)} of them cached input ({cached * 100 // total}%), with sub-agents'>{_count(total)} tokens today</div>"


def _rows(sessions, in_project=False, group=""):
    """Table rows. Under a project heading the folder is not repeated, and a
    group's own state (such as Ready for review) is not repeated on each row."""
    rows = []
    for s in sessions:
        project = s["cwd"].replace(HOME, "~") if s["cwd"] else ""
        when = _local_time(s["updated"], "%Y-%m-%d %H:%M")
        search = html.escape(" ".join([s["prompt"], s["title"], project, s["tool"], *s["models"]]).lower(), quote=True)
        first = f"<div class=first>{html.escape(s['title'])}</div>" if s["title"] and s["title"] != s["prompt"] else ""
        dot = "<span class=live title='Active now'></span>" if s["active"] else ""
        # How long it has waited: the page's script counts from its last activity and keeps it current.
        wait = f"<span class=wait>{html.escape(s['waiting'])}<span class=since data-t={int(s['ts'])}></span></span>" if s["waiting"] else ""
        if s["children"]:
            wait += f"<span class=kids>{s['children']} side session{'s' if s['children'] != 1 else ''} working</span>"
        if s["stalled"] and group != "stalled":
            wait += "<span class=stall title='The turn never finished and nothing has been written for 10 minutes'>Stalled</span>"
        if s["review"] and group != "review":
            wait += f"<span class=review title='{html.escape(s['review'], quote=True)}'>Ready for review</span>"
        question = (f"<div class=question title='{html.escape(s['question'], quote=True)}'>{html.escape(s['question'])}</div>"
                    if s["waiting"] and s["question"] else "")
        labels = "".join(_work_badge(w) for w in s["work"])
        if s["overlap"]:
            files = {f for o in s["overlap"].values() for f in o["files"]}
            names = ", ".join(o["title"][:40] for o in s["overlap"].values())
            hover = "\n".join(f"{o['title']}: {f}" for o in s["overlap"].values() for f in o["files"])
            labels += (f"<span class=overlap title='{html.escape(hover, quote=True)}'>"
                       f"{len(files)} file{'s' if len(files) != 1 else ''} also edited by {html.escape(names)}</span>")
        if s.get("shared"):
            names = ", ".join(c["prompt"][:40] for c in s["shared"])
            labels += (f"<span class=shared title='Agents in one folder can overwrite each other&#39;s changes. Give one its own git worktree.'>"
                       f"Same folder as: {html.escape(names)}</span>")
        labels = f"<div class=labels>{labels}</div>" if labels else ""
        labels += _agents_html(s)
        rows.append(
            f"<tr data-search='{search}'>"
            f"<td class=title>{dot}<a class=latest href='/s?tool={s['tool']}&id={html.escape(s['id'])}'>{html.escape(s['prompt'] or '(no prompt)')}</a>{first}"
            f"<div class=muted>{wait}{'' if in_project else f"<span class=pchip title='{html.escape(project, quote=True)}'>{project_html(project_of(s), parent=False)}</span>"}</div>{question}{labels}</td>"
            f"<td><span class='tag {s['tool']}'>{s['tool']}</span><div class=muted>{html.escape(', '.join(s['models']))}</div>{_tokens_html(s)}</td>"
            f"<td class=muted>{when[:10]}<br>{when[11:]}</td><td>{open_form(s)}</td></tr>")
    return "".join(rows)


TABLE_HEAD = "<thead><tr><th>Prompt</th><th>Harness · model</th><th>Last active</th><th></th></tr></thead>"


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


def project_of(s):
    """The chat's project: its folder's git repository, else the folder itself."""
    if not s["cwd"]:
        return "(no folder)"
    state = repo_state(s["cwd"])
    return main_repo(state["root"]) if state else s["cwd"].replace(HOME, "~")


def _project_section(key, name, count, table):
    """A project's collapsible heading over its table."""
    return (f"<details class=proj data-key='{key}:{html.escape(name, quote=True)}' open>"
            f"<summary><h3>{project_html(name)} <span class=count>{count}</span></h3></summary>{table}</details>")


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
        body = "".join(_project_section(key, name, len(items), f"<table>{TABLE_HEAD}<tbody>{_rows(items, True, key)}</tbody></table>")
                       for name, items in projects.items())
    else:
        body = f"<table>{TABLE_HEAD}<tbody>{_rows(sessions, group=key)}</tbody></table>"
    if not heading:  # a tab of its own already names the group
        return body
    return f"<details data-key={key} open><summary><h2>{title} <span class=muted>{len(sessions)}</span></h2></summary>{body}</details>"


PR_REVIEW = {"APPROVED": "approved", "CHANGES_REQUESTED": "changes requested", "REVIEW_REQUIRED": "review required"}


def _pr_table(prs):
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
        state = f"<span class='tag c-{pr['checks']}'>checks {pr['checks']}</span> " if pr["checks"] else ""
        state += f"<span class='tag r-{pr['review']}'>{PR_REVIEW[pr['review']]}</span> " if pr["review"] in PR_REVIEW else ""
        row = (f"<tr data-search='{search}'><td class=title><a href='{html.escape(pr['url'])}' target=_blank>{html.escape(pr['title'])}</a>{draft}"
               f"<div class=muted>{state}#{pr['number']} · {html.escape(pr['branch'])} · {html.escape(pr['author'])}</div></td>"
               f"<td>{links}</td><td class='muted times'>{chat_time}"
               f"<div><span>PR</span> {_local_time(pr['updated'], '%m-%d %H:%M')}</div></td></tr>")
        groups.setdefault(pr["repo"], []).append(row)
    head = "<thead><tr><th>Pull request</th><th>Chats</th><th>Last chat · PR updated</th></tr></thead>"
    return "".join(_project_section("prs", p, len(rows), f"<table class=prs>{head}<tbody>{''.join(rows)}</tbody></table>")
                   for p, rows in groups.items())


def projects_of_chat(s):
    """Every project a chat belongs to: its folder's, and any it left unpushed work in."""
    return {project_of(s), *(main_repo(w["root"]) for w in s["work"])}


def by_project(s):
    return [project_of(s)]


# Tabs that list the chats one test picks: label, the test, project headings (or a flat list), text when empty.
LISTS = {
    "all": ("All", lambda s: True, None, "No chats in the last 24 hours."),
    "waiting": ("Waiting", lambda s: s["waiting"], by_project, "No chat is waiting for you."),
    "review": ("Ready for review", lambda s: s["review"], by_project,
               "No chat is ready for review. Claude chats from the desktop app land here when their latest turn finishes with work to look at."),
    "work": ("Not pushed", lambda s: s["work"], lambda s: list(dict.fromkeys(main_repo(w["root"]) for w in s["work"])),
             "No chat has uncommitted or unpushed work."),
}


EMPTY_FILTERED = {"today": "activity today", "worktrees": "extra git worktrees", "active": "waiting or active chats", "all": "chats in the last 24 hours", "waiting": "chats waiting for you",
                  "review": "chats ready for review", "work": "unpushed work", "prs": "open pull requests", "archived": "archived chats"}


def _worktree_list(projects, sessions):
    """(project, worktree) for each extra worktree of the projects' repositories,
    marked "busy" when a chat works in it and "safe" to remove when idle, clean and pushed."""
    busy = {repo_state(s["cwd"])["root"] for s in sessions if s["cwd"] and (s["active"] or s["waiting"] or s.get("turn_open")) and repo_state(s["cwd"])}
    found = []
    for name in projects:
        main = os.path.expanduser(name)
        if name.startswith("~") or name.startswith("/"):
            for tree in worktrees(main):
                tree = {**tree, "main": main, "busy": tree["path"] in busy}
                tree["safe"] = not (tree["missing"] or tree["busy"] or tree["dirty"] or tree["unpushed"])
                found.append((name, tree))
    return found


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
            if t["missing"]:
                state_html, command = "<span class=stall>folder gone</span>", f"git -C {shlex.quote(t['main'])} worktree prune"
            elif t["safe"]:
                state_html, command = "<span class=review>safe to remove</span>", f"git -C {shlex.quote(t['main'])} worktree remove {shlex.quote(t['path'])}"
            else:
                why = [w for w in ("chat working in it" if t["busy"] else "", f"{t['dirty']} uncommitted" if t["dirty"] else "",
                                    f"{t['unpushed']} not pushed" if t["unpushed"] else "") if w]
                state_html, command = f"<span class=work>{', '.join(why)}</span>", ""
            idle = f"last commit {datetime.fromtimestamp(t['at']):%b %-d, %H:%M}" if t["at"] else ""
            rows.append(f"<div class=tree><div><b>{html.escape(t['branch'])}</b> <span class=muted>{html.escape(t['path'].replace(HOME, '~'))}</span></div>"
                        f"<div class=muted>{state_html} {idle}</div>{f'<code>{html.escape(command)}</code>' if command else ''}</div>")
        sections.append(_project_section("worktrees", name, len(items), "<div class=day>" + "".join(rows) + "</div>"))
    return ("<p class=muted>Safe to remove: no chat working in it, nothing uncommitted, nothing unpushed. "
            "The page only shows the command; its branch stays.</p>" + "".join(sections))


def _today_html(chats, project):
    """What happened today, per project: the chats, your commits (marked
    when not pushed), your pull requests opened or merged, and tokens."""
    days = {}
    for s in chats:
        days.setdefault(project_of(s), {"chats": [], "prs": []})["chats"].append(s)
    for pr in state._prs_today:  # read live: the pull request thread replaces it
        home = next((p for p in days if pr["repo"].lower() in github_repos(p)), None) or (None if project else pr["repo"])
        if home:
            days.setdefault(home, {"chats": [], "prs": []})["prs"].append(pr)
    sections, totals = [], {"chats": 0, "commits": 0, "local": 0, "opened": 0, "merged": 0, "tokens": 0}
    for name, day in days.items():
        folder = os.path.expanduser(name)
        day["commits"] = commits_today(folder) if folder.startswith("/") else []
        day["tokens"] = sum((s.get("tokens_today") or [0])[0] for s in day["chats"])
        day["latest"] = max([s["ts"] for s in day["chats"]] + [c["at"] for c in day["commits"]], default=0)
    for name, day in sorted(days.items(), key=lambda item: item[1]["latest"], reverse=True):
        commits, prs = day["commits"], day["prs"]
        local = sum(not c["pushed"] for c in commits)
        counts = {"chats": len(day["chats"]), "commits": len(commits), "local": local, "opened": sum(p["opened"] for p in prs),
                  "merged": sum(p["merged"] for p in prs), "tokens": day["tokens"]}
        for k, n in counts.items():
            totals[k] += n
        chats_html = "".join(f"<div class=day-item><span class='tag {s['tool']}'>{s['tool']}</span> <a href='/s?tool={s['tool']}&id={quote(s['id'])}'>"
                             f"{html.escape(s['prompt'] or s['title'] or '(no prompt)')}</a> <span class=muted>{datetime.fromtimestamp(s['ts']):%H:%M}</span></div>"
                             for s in sorted(day["chats"], key=lambda s: s["ts"], reverse=True))
        commits_html = "".join(f"<div class=day-item><code>{c['hash']}</code> {html.escape(c['subject'])} <span class=muted>{datetime.fromtimestamp(c['at']):%H:%M}"
                               f"{'' if c['pushed'] else ' · not pushed'}</span></div>" for c in commits)
        prs_html = "".join(f"<div class=day-item><a href='{html.escape(p['url'], quote=True)}' target=_blank>#{p['number']} {html.escape(p['title'])}</a>"
                           f"{' <span class=tag>opened</span>' if p['opened'] else ''}{' <span class=tag>merged</span>' if p['merged'] else ''}</div>" for p in prs)
        body = "".join(f"<div class=day-list><h4>{label}</h4>{items}</div>" for label, items in
                       (("Chats", chats_html), ("Your commits", commits_html), ("Your pull requests", prs_html)) if items)
        sections.append(_project_section("today", name, len(day["chats"]), f"<div class=day>{_day_summary(counts)}{body}</div>"))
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


def settings_page(qs):
    """Settings: where each kind of alert goes (this Mac, this browser, your phone), and each channel's own options."""
    mac, phone = _read_json(state.MAC_FILE) or {}, _read_json(state.PHONE_FILE) or {}
    listed = lambda config: config["kinds"] if isinstance(config.get("kinds"), list) else list(PHONE_KINDS)
    mac_kinds, phone_kinds = listed(mac), listed(phone)
    quiet = phone.get("quiet") if isinstance(phone.get("quiet"), list) and len(phone["quiet"]) == 2 else None
    value = lambda v: html.escape(str(v), quote=True)
    on = lambda flag: " checked" if flag else ""
    topic, server = phone.get("topic", ""), phone.get("server", "https://ntfy.sh")
    tone, text = (("warn", qs["error"]) if qs.get("error") else next((SETTINGS_NOTES[k] for k in SETTINGS_NOTES if qs.get(k)), ("", "")))
    note = f"<p class='toast {tone}' role=status>{html.escape(text)}</p>" if text else ""
    chip = lambda ok, yes, no: f"<span class='chip {'on' if ok else 'off'}'>{yes if ok else no}</span>"
    rows = "".join(
        f"<tr><th scope=row><b>{label}</b><span class=muted>{help_}</span></th>"
        f"<td><input type=checkbox switch name=mac_kinds value={k}{on(k in mac_kinds)} aria-label='{label}: on this Mac'></td>"
        f"<td><input type=checkbox switch class=bn-kind value={k} aria-label='{label}: in this browser'></td>"
        f"<td><input type=checkbox switch name=phone_kinds value={k}{on(k in phone_kinds)} aria-label='{label}: on your phone'></td></tr>"
        for k, (label, help_) in KIND_LABELS.items())
    body = f"""<p><a href=/>← All sessions</a></p>
<header class=set-head><h1>Settings</h1><p class=muted>Where alerts about your chats go. Mac and phone settings are kept on this Mac; browser settings in this browser.</p></header>{note}
<form method=post action=/settings class=settings id=settings>
<section class=card>
<h2>Where alerts go</h2>
<table class=matrix><thead><tr><th scope=col>Alert</th>
<th scope=col>Mac {chip(mac.get("off") is not True, "On", "Off")}</th>
<th scope=col>Browser <span class='chip off' id=bn-chip>Off</span></th>
<th scope=col>Phone {chip(bool(topic), "On", "Not set up")}</th></tr></thead>
<tbody>{rows}</tbody></table>
<p class='muted small'>Browser switches save at once. The others save with the button below.</p>
</section>
<div class=cards>
<section class=card><h2>This Mac</h2>
<label class=line><input type=checkbox switch name=mac_on value=1{on(mac.get("off") is not True)}> Show notifications</label>
<label class=line><input type=checkbox switch name=mac_sound value=1{on(mac.get("sound") is not False)}> Play a sound</label>
<div class=actions><button formaction=/settings/test/mac class=alt>Save and show a test</button></div></section>
<section class=card><h2>This browser</h2>
<p class=muted>Shows alerts while a tab of this page is open; a click opens the chat or pull request.</p>
<p id=bn-state class=state>Off in this browser.</p>
<div class=actions><button type=button id=bn-on>Turn on</button><button type=button id=bn-off class=alt>Turn off</button>
<button type=button id=bn-test class=alt>Show a test</button></div></section>
<section class='card wide'><h2>Your phone <span class=muted>through <a href=https://ntfy.sh target=_blank rel=noopener>ntfy</a></span></h2>
<label class=field>Topic <span class=row><input name=topic id=topic value='{value(topic)}' placeholder='Empty: phone alerts off' pattern='[A-Za-z0-9_-]{{1,64}}' autocomplete=off spellcheck=false>
<button type=button class=alt id=new-topic>New random topic</button><button type=button class=alt id=copy-topic>Copy</button></span></label>
<p class='muted small'>Subscribe to this topic in the ntfy app. Anyone who knows it can read it on a public server: keep it long and random.</p>
<div class=two>
<label class=field>Server <input name=server value='{value(server)}' inputmode=url spellcheck=false></label>
<label class=field>Access token <input type=password name=token autocomplete=off placeholder='{"Saved: leave empty to keep" if phone.get("token") else "Only for a server with access control"}'></label>
</div>
{"<label class=line><input type=checkbox switch name=clear_token value=1> Remove the saved token</label>" if phone.get("token") else ""}
<fieldset><legend>Each alert says</legend>
<label class=line><input type=radio name=detail value=brief{on(not phone.get("full"))}> The kind and project: “Waiting for you · solution-dashcare”</label>
<label class=line><input type=radio name=detail value=full{on(phone.get("full"))}> Also the prompt or pull request title <span class=muted>(they pass through the ntfy server)</span></label></fieldset>
<fieldset><legend>Quiet hours</legend>
<label class=line><input type=checkbox switch name=quiet_on value=1{on(quiet)}> Hold alerts from
<input type=time name=quiet_start value='{value(quiet[0] if quiet else "22:00")}' aria-label='Quiet from'> to
<input type=time name=quiet_end value='{value(quiet[1] if quiet else "08:00")}' aria-label='Quiet until'>, then send one summary</label></fieldset>
<div class=actions><button formaction=/settings/test/phone class=alt>Save and send a test</button></div></section>
</div>
<div class=savebar id=savebar hidden><span>Unsaved changes</span><button type=button class=alt id=discard>Discard</button><button>Save changes</button></div>
</form>{SETTINGS_JS}"""
    return page("Settings", body)


def index_page(group, project=""):
    everything = snapshot()
    latest = {}  # project -> its newest chat activity
    for s in everything:
        for name in projects_of_chat(s):
            latest[name] = max(latest.get(name, 0), s["ts"])
    all_projects = sorted(latest, key=latest.get, reverse=True)
    _labels.update(project_labels(all_projects))
    if project not in all_projects:
        project = ""
    if project:  # the header's project filter applies to every tab
        everything = [s for s in everything if project in projects_of_chat(s)]
    sessions = [s for s in everything if not s["archived"]]
    archived = [s for s in everything if s["archived"]]
    prs = state._open_prs  # read live: the pull request thread replaces it
    prs = prs if prs is None or not project else \
        [(pr, chats) for pr, chats in prs if pr["repo"].lower() in github_repos(project)
         or any(project in projects_of_chat(c) for c in chats)]
    if group not in ("active", "prs", "today", "worktrees", "archived", *LISTS):
        group = "active"
    day = datetime.now().strftime("%Y-%m-%d")
    day_chats = [s for s in everything if datetime.fromtimestamp(s["ts"]).strftime("%Y-%m-%d") == day]
    tabs = [("active", "Active", sum(bool(s["active"] or s["waiting"] or s["stalled"]) for s in sessions))]
    tabs += [(k, label, sum(bool(pick(s)) for s in sessions)) for k, (label, pick, *_) in LISTS.items()]
    tabs.append(("prs", "Pull requests", "…" if prs is None else len(prs)))
    tabs.append(("today", "Today", len(day_chats)))
    trees = _worktree_list(all_projects if not project else [project], sessions)
    if trees or group == "worktrees":
        tabs.append(("worktrees", "Worktrees", sum(t["safe"] for _, t in trees)))
    if archived or group == "archived":
        tabs.append(("archived", "Archived", len(archived)))
    # Waiting and Ready for review stand out with a coloured badge while they hold chats.
    count = lambda k, n: f"<span class='badge b-{k}'>{n}</span>" if k in ("waiting", "review") and n else f"<span class=muted>{n}</span>"
    nav = "".join(f"<a class='tab{' on' if k == group else ''}' href='/?g={k}'>{label} {count(k, n)}</a>" for k, label, n in tabs)
    if group == "active":
        groups = (_group("Waiting for you", [s for s in sessions if s["waiting"]], "waiting")
                  + _group("Stalled", [s for s in sessions if s["stalled"]], "stalled")
                  + _group("Active", [s for s in sessions if s["active"] and not s["waiting"]], "active", projects_of=by_project, heading=False)
                  or "<p class=muted>Nothing waiting or active. Every chat from the last 24 hours is under All.</p>")
    elif group == "prs":
        groups = _pr_table(prs)
    elif group == "archived":
        groups = _group("Archived", archived, "archived", heading=False)
    elif group == "today":
        groups = _today_html(day_chats, project)
    elif group == "worktrees":
        groups = _worktrees_html(trees)
    else:
        label, pick, projects_of, empty = LISTS[group]
        groups = _group(label, [s for s in sessions if pick(s)], group, projects_of, heading=False) or f"<p class=muted>{empty}</p>"
    # Nothing here under a project filter: say so, with a way back to every project.
    if project and (not groups or groups.startswith("<p class=muted>")) and not (group == "prs" and prs is None):
        groups = (f"<p class=empty>No {EMPTY_FILTERED[group]} for {project_html(project, parent=False)}."
                  f" <a href=# data-reset>Show all projects</a></p>")
    # The 5 most recent projects (and the chosen one); "More projects…" reveals the rest.
    shown_projects = [n for i, n in enumerate(all_projects) if i < 5 or n == project]
    option = lambda name: f"<option value='{html.escape(name, quote=True)}'{' selected' if name == project else ''}>{html.escape(_labels[name])}</option>"
    options = "".join(option(n) for n in shown_projects)
    more = [(n, _labels[n]) for n in all_projects if n not in shown_projects]
    if more:
        options += f"<option value=__more>More projects… ({len(more)})</option>"
    picker = (f"<select id=proj title='Show only this project, on every tab' data-more='{html.escape(json.dumps(more), quote=True)}'>"
              f"<option value=''>All projects</option>{options}</select>")
    # Tokens used today per harness, by the chats on the page (archived ones too): their cost is spent either way.
    today = {name: sum((s.get("tokens_today") or [0])[0] for s in everything if s["tool"] == tool) for tool, name in HARNESSES.items()}
    usage = " · ".join(f"{name} {_count(n)}" for name, n in today.items() if n)
    usage = f"<span class=usage title='Tokens used today, sub-agents included'>{usage} tokens today</span>" if usage else ""
    # A source the page cannot read: say so, rather than silently showing less.
    health = "".join(f"<div class=health title='{html.escape(text, quote=True)}'>⚠ Cannot read {html.escape(source)} since "
                     f"{datetime.fromtimestamp(since):%H:%M}: {html.escape(text[:140])}</div>" for source, (text, since) in health_problems().items())
    body = f"""<header class=top><h1>Agent sessions <span class=muted>last 24 hours</span></h1>{usage}{picker}<a class=gear href=/settings title=Settings>⚙</a></header>{health}
<nav class=tabs data-version='{version()}'>{nav}</nav>
<div class=bar><input id=q placeholder="Search prompts, projects, models" autofocus>{COLLAPSE[0]}</div>
{groups}
<script>{JS}</script>{COLLAPSE[1]}"""
    return page("Agent sessions", body)


LIST_ITEM = re.compile(r"(\s*)([-*+]|\d+[.)])\s+(.*)")


def _inline(text):
    """Escaped text with Markdown `code`, **bold**, *italic* and links."""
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
        top = "<p><a href=/>← All sessions</a></p>"
        actions = f"<div class=actions>{open_form(s)}<code>{html.escape(resume_command(s))}</code></div>"
    body = f"""{top}<h1>{html.escape(title)}</h1>
<p><span class='tag {s['tool']}'>{s['tool']}</span> <span class=muted>{html.escape(', '.join(s['models']) or '')} · {html.escape(s['cwd'].replace(HOME, '~'))}</span></p>
{actions}{note}
<div class=bar data-version='{chat_version(s)}'><span class=muted>{len(turns)} turn{'s' if len(turns) != 1 else ''}, newest first</span>{COLLAPSE[0]}</div>{''.join(blocks)}{CHAT_JS}{COLLAPSE[1]}"""
    return page(title, body)


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, body, ctype="text/html; charset=utf-8", headers=()):
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the browser moved on (a reload, or an app opening) before the answer arrived

    def do_GET(self):
        url = urlparse(self.path)
        qs = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/":
            cookies = dict(part.strip().split("=", 1) for part in self.headers.get("Cookie", "").split(";") if "=" in part)
            return self._send(200, index_page(qs.get("g", "active"), unquote(cookies.get("project", ""))))
        if url.path == "/settings":
            return self._send(200, settings_page(qs))
        if url.path == "/notices":  # for browser notifications: what came after the id the page saw last
            after = int(qs["after"]) if qs.get("after", "").isdigit() else None
            return self._send(200, json.dumps(recent(after)), "application/json", [("Cache-Control", "no-store")])
        if url.path == "/version":  # with tool and id: one chat's page
            s = (find_agent(qs.get("tool"), qs.get("id"), qs["agent"])[1] if "agent" in qs else find(qs.get("tool"), qs.get("id"))) if "id" in qs else None
            digest = chat_version(s) if s else "gone" if "id" in qs else version()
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
        # Only this page may open sessions or change settings: refuse requests from other sites.
        origin = self.headers.get("Origin", "")
        if origin not in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"):
            return self._send(403, "forbidden", "text/plain")
        length = int(self.headers.get("Content-Length", 0))
        fields = parse_qs(self.rfile.read(min(length, 8192)).decode())
        if self.path in ("/settings", "/settings/test/mac", "/settings/test/phone"):  # one form: this Mac and the phone
            save_mac_settings(fields)
            error = save_phone_settings(fields)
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
        s = find(form.get("tool"), form.get("id"))
        if not s:
            return self._send(404, "no such session", "text/plain")
        back = [("Location", self.headers.get("Referer") or "/")]
        if self.path == "/archive":
            archive(s)
            snapshot(refresh=True)
            return self._send(303, "", headers=back)
        if self.path == "/unarchive":
            set_hidden(f"{s['tool']}:{s['id']}", False)
            snapshot(refresh=True)
            return self._send(303, "", headers=back)
        if self.path not in ("/open", "/reviewed"):
            return self._send(404, "not found", "text/plain")
        # Opening a chat means you look at it: it counts as reviewed too.
        mark_reviewed(s)
        if self.path == "/open":
            # Prefer the harness's own app; use Terminal when asked, or when the app cannot show this chat.
            if form.get("where") == "terminal" or not open_in_app(s):
                open_in_terminal(resume_command(s))
        snapshot(refresh=True)
        self._send(303, "", headers=back)

    def log_message(self, *args):
        pass
