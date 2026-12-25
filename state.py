"""What each chat is doing (waiting, ready for review, stalled, archived), the shared snapshot, notifications and the watcher loops."""
import functools
import glob
import hashlib
import json
import re
import os
import shlex
import sqlite3
import subprocess
import time
import threading
from datetime import datetime, timedelta
import tempfile
from urllib.parse import quote

from common import FAILED, PROBLEMS, READ, HARNESSES, HOME, _cache, _cached, _epoch, _iso, _read_json
from harness import QUESTION_TOOLS, _last_paragraph, _title, antigravity_sessions, claude_agents, claude_desktop_id, desktop_records, parse_claude, parse_codex
from repos import GIT_FAILURES, GIT_TTL, commits_today, github_repos, main_repo, repo_state, worktrees
from github import my_logins, my_open_prs, prs_today, pull_requests, reset_github_cache
from alerts import flush_phone, notify


# --- Archive --------------------------------------------------------------
HIDDEN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "archived.json")


def hidden():
    """Chats archived on this page, "tool:id" -> when: Claude Code and
    Antigravity have no archive command. An older file is a plain list with
    no times: its chats count as archived long ago."""
    keys = _read_json(HIDDEN_FILE) or {}
    return keys if isinstance(keys, dict) else dict.fromkeys(keys, 0)


def _save_hidden(keys):
    with open(HIDDEN_FILE, "w") as f:
        json.dump(dict(sorted(keys.items())), f, indent=0)


def set_hidden(key, hide):
    keys = hidden()
    if hide:
        keys[key] = time.time()
    else:
        keys.pop(key, None)
    _save_hidden(keys)


_mark_lock = threading.RLock()


def prune_marks(sessions, now):
    with _mark_lock:
        _prune_marks(sessions, now)


def _prune_marks(sessions, now):
    """Forget archive and Reviewed marks older than a day whose chats no
    longer show up: they have left the page anyway. The watcher runs this
    after each scan, so building the snapshot never writes files."""
    present = {f"{s['tool']}:{s['id']}" for s in sessions}
    for read, save in ((hidden, _save_hidden), (reviewed, _save_reviewed)):
        marks = read()
        kept = {k: at for k, at in marks.items() if k.removeprefix("later:") in present or now - at <= RECENT}
        if kept != marks:
            save(kept)


REVIEWED_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reviewed.json")


def reviewed():
    """Chats you marked reviewed or deferred, "tool:id" -> the chat's last
    activity then. Ready for review stays cleared until it has newer activity."""
    with _mark_lock:
        return _read_json(REVIEWED_FILE) or {}


def _save_reviewed(marks):
    with open(REVIEWED_FILE, "w") as f:
        json.dump(dict(sorted(marks.items())), f, indent=0)


def _set_mark(marks, key, stamp, decision):
    marks.pop(key, None)
    marks.pop("later:" + key, None)
    if decision == "reviewed":
        marks[key] = stamp
    elif decision == "later":
        marks["later:" + key] = stamp


def review_batch(chats, targets, decision, *, single=False):
    """Check every displayed revision before saving any review decisions."""
    with _mark_lock:
        marks = reviewed()
        current = {f"{s['tool']}:{s['id']}": s for s in chats if not s.get("archived")}
        for key, stamp in targets.items():
            chat = current.get(key)
            # The menu bar sends no stamp. It acts on the latest ready session.
            if not chat or (str(chat["ts"]) != stamp and not (single and stamp is None and decision == "reviewed")):
                return False
            choice = chat.get("review_choice")
            if single and (decision == "reopen" or (choice == "later" and decision == "reviewed")):
                prefix = "later:" if choice == "later" else ""
                if not choice or marks.get(prefix + key) != chat["ts"]:
                    return False
                continue
            if decision in ("undo-reviewed", "undo-later"):
                prefix = "later:" if decision == "undo-later" else ""
                if marks.get(prefix + key) != chat["ts"]:
                    return False
            elif (decision not in ("reviewed", "later") or chat["status"] != "review"
                  or max(marks.get(key, -1), marks.get("later:" + key, -1)) >= chat["ts"]):
                return False
        for key in targets:
            _set_mark(marks, key, current[key]["ts"], decision)
        _save_reviewed(marks)
        return True


def apply_reviewed(sessions, now):
    """Clear Ready for review on chats with nothing new since you marked them."""
    marks = reviewed()
    for s in sessions:
        key = f"{s['tool']}:{s['id']}"
        s.pop("review_choice", None)
        if s["status"] != "review":
            continue
        for prefix, choice in (("", "reviewed"), ("later:", "later")):
            if marks.get(prefix + key, -1) >= s["ts"]:
                s["review_choice"] = choice
                s["status"], s["detail"] = "idle", ""
                break


def archive(s):
    """Archive a chat: with `codex archive` for Codex, on this page for the rest."""
    if s["tool"] == "codex":
        if subprocess.run(["codex", "archive", s["id"]], capture_output=True).returncode == 0:
            _cache.clear()  # its file moved to ~/.codex/archived_sessions
            return
    set_hidden(f"{s['tool']}:{s['id']}", True)


def all_sessions():
    """Chats with activity in the last day, archived ones marked, newest first. Machinist jobs are left out."""
    now = time.time()
    READ.clear()  # this scan's reads decide which failures the health notice counts
    sessions = []
    files = [(p, parse_claude) for p in glob.glob(os.path.join(HOME, ".claude/projects/*/*.jsonl"))]
    files += [(p, parse_codex) for p in glob.glob(os.path.join(HOME, ".codex/sessions/**/*.jsonl"), recursive=True)]
    for path, parse in files:
        mtime = os.path.getmtime(path)
        # The file's time is only a first cut: apps append bookkeeping to old chats.
        if now - mtime <= RECENT and (session := _cached(path, parse, "Claude Code" if parse is parse_claude else "Codex")):
            ts = _epoch(session.get("last")) or mtime
            sessions.append({**session, "ts": ts, "updated": _iso(ts), "mtime": mtime, "path": path})
    try:
        sessions += [s for s in antigravity_sessions() if now - s["ts"] <= RECENT]
        PROBLEMS.pop("Antigravity", None)
    except (OSError, sqlite3.Error, ValueError) as error:  # a schema change, or the database is busy
        PROBLEMS["Antigravity"] = f"summaries unreadable: {type(error).__name__}: {error}"
    check_health(now)
    # Sub-agents are listed under the chat that started them, not as chats of their own.
    children = [s for s in sessions if s["parent"]]
    runs = [s for s in sessions if s["review_run"] and not s["parent"]]
    sessions = [s for s in sessions if not s["parent"] and not s["review_run"]]
    records = desktop_records()
    archived = hidden()
    for s in sessions:
        s["archived"] = f"{s['tool']}:{s['id']}" in archived
    sessions = [s for s in sessions if s["messages"] and now - s["ts"] <= RECENT and "/.machinist/runner/" not in s["cwd"]
                and not (records.get(s["id"]) or {}).get("isArchived")]
    for s in sessions:
        prompts = [t for t in (_title(m) for r, m, _ in s["messages"] if r == "user") if t]
        s.setdefault("title", prompts[0] if prompts else "")
        # Lists show your latest prompt: what the chat is doing now. Antigravity's own title already says that.
        s["prompt"] = prompts[-1] if prompts and s["tool"] != "agy" else s["title"]
        s["work"] = unpushed_work(s)
        record = records.get(s["id"]) if s["tool"] == "claude" else None
        s["status"], s["detail"] = chat_status(s, now, record)
        s["question"] = waiting_question(s)
    attach_agents(sessions, children, now)
    link_review_runs(sessions, runs, now)
    count_tokens_today(sessions)
    mark_shared_folders(sessions)
    mark_overlaps(sessions)
    claimed = {}
    for s in sessions:
        for w in s["work"]:
            claimed.setdefault(w["root"], set()).update(w["dirty"] + w["unpushed"])
    assign_unclaimed(sessions, claimed, now)
    for s in sessions:
        # Antigravity's edits cannot be read: an idle chat that changes were given to is ready to look at.
        if s["tool"] == "agy" and not s["turn_open"] and s["work"] and now - s["ts"] >= IDLE:
            files = sum(len(w["dirty"]) + len(w["unpushed"]) for w in s["work"])
            if s["status"] == "idle":
                s["status"], s["detail"] = "review", f"Idle with {files} changed file{'s' if files != 1 else ''} in its project"
    hold_for_side_sessions(sessions, records, now)
    apply_reviewed(sessions, now)
    return sorted(sessions, key=lambda s: s["ts"], reverse=True)


RECENT = 24 * 3600  # show chats with activity in the last day


STALE = 10 * 60  # an open turn with no writes for this long was interrupted, not running


APP_APPROVAL = 15  # Codex opens an app within 10 s; a call that takes longer waits for you to allow the app


BACKGROUND_LIMIT = 30 * 60  # a background command with no task notification by then died with its chat, or is a server
IDLE = 60  # seconds without activity before a finished turn counts as finished


STATUSES = ("waiting", "stalled", "active", "review", "idle")  # what a chat is doing; the first that applies wins


def chat_status(s, now, record):
    """(status, detail): waiting (detail: why), stalled (the turn never ended and
    nothing was written for STALE seconds: the app quit or crashed), active (the
    agent generates or a tool runs now), review (finished with work to look at;
    detail: the note), or idle. The Claude desktop app says when work is ready;
    for other chats it is judged from the chat itself."""
    waiting = waiting_reason(s, now, record)
    if waiting:
        return "waiting", waiting
    if s["turn_open"]:
        return ("active", "") if now - s["mtime"] <= STALE else ("stalled", "")
    review = review_note(record) if record else finished_with_edits(s, now)
    return ("review", review) if review else ("idle", "")


def desktop_waiting(record):
    """What the Claude desktop app says a chat needs from you after its last turn, or ""."""
    if record.get("interruptedAwaitingPerson"):
        return "Waiting for you"
    summary = record.get("postTurnSummary") or {}
    # Only a summary of the latest turn counts; an older one is out of date.
    if record.get("postTurnSummaryFor") != record.get("lastAssistantUuid"):
        return ""
    # "review_ready" only means the work is done; it needs no input, so it does not count.
    # "blocked" is the app's own reading of the turn, which nothing clears when you settle it elsewhere: opening the chat does.
    opened = (record.get("lastFocusedAt") or 0) > (record.get("lastActivityAt") or 0)
    if summary.get("status_category") == "blocked" and not opened:
        return summary.get("needs_action") or "Blocked on you"
    return ""


def review_note(record):
    """The Claude desktop app's note when a chat's latest turn finished with work ready to review, or ""."""
    if not record or record.get("postTurnSummaryFor") != record.get("lastAssistantUuid"):
        return ""
    summary = record.get("postTurnSummary") or {}
    if summary.get("status_category") != "review_ready":
        return ""
    return summary.get("status_detail") or "Ready for review"


def waiting_question(s):
    """What a waiting chat wants answered: the question tool's text or the
    step to approve, else the end of the agent's last message."""
    if s["status"] != "waiting":
        return ""
    if s["question"] or s["approval"]:
        return s["question"] or s["approval"]
    if s["app_request"]:
        return s["app_request"][1]
    if not s["messages"] or s["messages"][-1][0] != "assistant":
        return ""
    last = asks(s["messages"][-1][1])[1] or _last_paragraph(s["messages"][-1][1])
    return "" if last == s["detail"] else last


def attach_agents(sessions, children, now):
    """Set s["agents"], newest first: Claude Code's from their files, and the
    Codex and Antigravity sub-agent threads whose parent is the chat."""
    by_id = {s["id"]: s for s in sessions}
    for s in sessions:
        s["agents"] = []
        if s["tool"] == "claude":  # the last day's; one still unfinished and written to lately runs
            s["agents"] = [{**a, "running": not a["finished"] and now - a["at"] <= STALE}
                           for a in claude_agents(s) if now - a["at"] <= RECENT]
    for c in children:
        if c["parent"] in by_id:
            by_id[c["parent"]]["agents"].append({"name": c["agent"] or "sub-agent", "task": c["task"], "at": c["ts"], "log": "",
                                                  "running": c["turn_open"] and now - c["mtime"] <= STALE,
                                                  "id": c["id"], "session": c if c["tool"] == "codex" else None,
                                                  "tokens": c["tokens"]})
    for s in sessions:
        s["agents"].sort(key=lambda a: a["at"], reverse=True)


def mark_shared_folders(sessions):
    """Set s["shared"]: the other chats active right now in the same working
    folder (a git worktree counts as its own folder). Agents there can
    overwrite each other's changes; a worktree each keeps them apart."""
    by_folder = {}
    for s in sessions:
        s["shared"] = []
        if s["status"] in ("active", "waiting") and s["turn_open"] and s["cwd"] and not s["archived"]:
            state = repo_state(s["cwd"])
            by_folder.setdefault(state["root"] if state else s["cwd"], []).append(s)
    for chats in by_folder.values():
        for s in chats:
            s["shared"] = [{"key": f"{c['tool']}:{c['id']}", "prompt": c["prompt"] or c["title"] or "(no prompt)"} for c in chats if c is not s]


REVIEW_NAMES = {"codex": "Codex review", "agy": "Antigravity review"}


_health = {}  # source -> (what fails, since when)


def check_health(now):
    """Set _health from this scan: per source, files whose latest read failed
    (of those scanned) and other failures (a database, GitHub), each with the
    time it started. The page warns instead of silently showing less."""
    global _health
    failed = {}
    for path, (source, error) in list(FAILED.items()):
        if path in READ:
            failed.setdefault(source, []).append(error)
    current = {source: f"{len(errors)} file{'s' if len(errors) != 1 else ''} unreadable ({errors[0]})" for source, errors in failed.items()}
    current.update(PROBLEMS)
    git = [error for when, error in list(GIT_FAILURES.values()) if now - when <= 3 * GIT_TTL]
    if git:
        current["git"] = f"{len(git)} git command{'s' if len(git) != 1 else ''} failed ({git[0]})"
    _health = {source: (text, _health.get(source, (None, now))[1]) for source, text in current.items()}


def health_problems(now=None):
    """The problems that have lasted a minute: a file caught mid-write fixes itself sooner."""
    now = now or time.time()
    return {source: (text, since) for source, (text, since) in _health.items() if now - since >= 60}


def link_review_runs(sessions, runs, now):
    """List one-shot runs of another harness (codex exec, agy -p) under the
    chat whose shell command started them, like its sub-agents: the chat
    whose command holds the run's prompt (up to 30 minutes before it), else
    the one whose call came last before it, within 2 minutes: a run starts
    at once. Runs no chat started stay hidden: they are jobs, not chats."""
    calls = [(at, " ".join(command.split()), s) for s in sessions for at, command in s["review_calls"]]
    for run in runs:
        prompt = next((t for r, t, _ in run["messages"] if r == "user"), "")
        snippet = " ".join(prompt.removeprefix("/plan ").split())[:60]
        started = run["started"] or run["ts"]
        word = "codex" if run["review_run"] == "codex" else "agy"
        near = [c for c in calls if word in c[1] and c[0] - 5 <= started <= c[0] + 1800]
        match = max([c for c in near if snippet and snippet in c[1]] or [c for c in near if started <= c[0] + 120],
                    key=lambda c: c[0], default=None)
        if match:
            match[2]["agents"].append({"name": REVIEW_NAMES[run["review_run"]], "task": _title(prompt), "at": run["ts"],
                                       "running": run["turn_open"] and now - run["mtime"] <= STALE, "id": run["id"], "log": "",
                                       "session": run if run["tool"] == "codex" else None, "tokens": run["tokens"]})
            match[2]["agents"].sort(key=lambda a: a["at"], reverse=True)


USAGE_FILE = os.path.join(HOME, "Library", "Application Support", "Agent Sessions", "usage.json")


def usage_key(project):
    return hashlib.sha256(project.encode()).hexdigest() if project else "all"


def usage_days(today):
    return [(today - timedelta(days=i)).isoformat() for i in range(28)]


def read_usage():
    data = _read_json(USAGE_FILE)
    if data is None and not os.path.exists(USAGE_FILE):
        return {}
    if isinstance(data, dict) and all(isinstance(row, dict) and all(
            type(n) is int and n >= 0 for n in row.values()) for row in data.values()):
        return data
    raise ValueError("Cannot read usage history.")


def record_usage(chats, today):
    """Keep the latest observed token total for each local date and project."""
    history = read_usage()
    days = usage_days(today)
    kept = {day: history[day] for day in days if day in history}
    totals = {"all": 0}
    for chat in chats:
        tokens = chat["tokens_today"][0]
        totals["all"] += tokens
        for project in projects_of_chat(chat):
            key = usage_key(project)
            totals[key] = totals.get(key, 0) + tokens
    if chats:
        kept[days[0]] = totals
    if kept == history:
        return
    folder = os.path.dirname(USAGE_FILE)
    os.makedirs(folder, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        path = os.path.join(temp, "usage.json")
        with open(path, "w") as out:
            os.fchmod(out.fileno(), 0o600)
            json.dump(kept, out)
        os.replace(path, USAGE_FILE)


def count_tokens_today(sessions):
    """Set s["tokens_today"]: [total, cached input] the chat and its sub-agents used on today's local date."""
    today = datetime.now().strftime("%Y-%m-%d")
    for s in sessions:
        s["token_date"] = today
        for agent in s["agents"]:
            agent["tokens_today"] = agent["tokens"].get(today, [0, 0])[0]
        days = [s["tokens"], *(a["tokens"] for a in s["agents"])]
        s["tokens_today"] = [sum(d.get(today, [0, 0])[i] for d in days) for i in (0, 1)]


def hold_for_side_sessions(sessions, records, now):
    """Set s["children"], how many side sessions a Claude desktop chat started
    are still working (their record's spawnedFrom names it). Such a chat is
    not ready for review yet, whatever its own last turn said; nor is one with
    a sub-agent or a background command still running."""
    record = lambda s: (records.get(s["id"]) or {}) if s["tool"] == "claude" else {}
    by_local = {record(s).get("sessionId"): s for s in sessions if record(s)}
    for s in sessions:
        s["children"] = 0
    for s in sessions:
        parent = by_local.get((record(s).get("spawnedFrom") or {}).get("sessionId"))
        if parent and s["status"] == "active":
            parent["children"] += 1
    for s in sessions:
        # Nor is a chat whose own sub-agents or background commands (tests, codex exec --ephemeral) still run: it goes on when they end.
        running = any(now - at <= BACKGROUND_LIMIT for at in s["background"].values())
        if s["status"] == "review" and (s["children"] or running or any(a["running"] for a in s["agents"])):
            s["status"], s["detail"] = "idle", ""


def recent_edits(s):
    """Files the session edited since the latest user message, including committed work."""
    since = max((_epoch(ts) or 0 for role, _, ts in s["messages"] if role == "user"), default=0)
    return [path for path, (at, *_rest) in s.get("edited", {}).items() if at > since]


def finished_with_edits(s, now):
    """For harnesses without a review status of their own: the agent's turn
    has ended, it edited files since your last prompt, and nothing is still
    running. Returns a short note, or ""."""
    if s["turn_open"] or s["pending"] or now - s["ts"] < IDLE:
        return ""
    if not s["messages"] or s["messages"][-1][0] != "assistant":
        return ""
    changed = recent_edits(s)
    if not changed:
        return ""
    return f"Finished: {len(changed)} file{'s' if len(changed) != 1 else ''} changed since your last message"


def waiting_reason(s, now, record=None):
    """Why a chat is waiting for the user, or "" when it is not. A tool call
    with no result is not enough: it may just be a long-running command."""
    if any(name in QUESTION_TOOLS for name in s["pending"]):
        return "Asked you a question"
    if s["ask"]:
        return s["ask"]
    if s["approval"]:  # Antigravity holds a step for you to allow
        return "Waiting for your approval"
    if s["app_request"] and now - s["app_request"][0] > APP_APPROVAL:  # Codex records the request nowhere, only the unfinished call
        return "Waiting for your approval"
    if record is not None:
        return desktop_waiting(record)
    last = s["messages"][-1] if s["messages"] else None
    if last and last[0] == "assistant" and not s["pending"] and not s["turn_open"]:
        return asks(last[1])[0]
    return ""


# A finished turn that asks you something: a request to confirm or decide, or a sentence ending in "?".
# "Let me know if you have any questions / need anything else" only signs off.
CONFIRM = re.compile(r"\b(please confirm|confirm (?:the|that|which|whether|if)|need your (?:confirmation|approval|go-ahead|decision|answer)"
                     r"|should I|shall I|do you want|would you like|want me to|let me know (?:whether|which|if(?! (?:any|there|you (?:encounter|run into|hit|need|have (?:any|more|other|further|questions))))))\b", re.I)


# A request to do something: sign in, approve, attach, run…; "please note/see/refer/find" only point at text.
ACT = re.compile(r"\bplease (?!note\b|see\b|refer\b|find\b)[a-z]+|\breturn control\b|\bwaiting for (?:you|your)\b|\bonce you(?:'ve| have)?\b", re.I)

# A message drafted for someone else: from a greeting with a name ("Hi @Sam!", "Hi team") to its sign-off, or to the end without one.
GREETING = re.compile(r"\W*(?:[Hh]i|[Hh]ello|[Hh]ey|[Dd]ear) (?:@?[A-Z]|@|team\b|all\b|everyone\b|folks\b)")
SIGN_OFF = re.compile(r"\b(?:thanks|thank you|regards|best|cheers)[^\w\n]*(?:\n.*)?$", re.I)


def _drop_draft(paragraphs):
    start = next((i for i, p in enumerate(paragraphs) if GREETING.match(p)), None)
    if start is None:
        return paragraphs
    end = next((i for i, p in enumerate(paragraphs) if i >= start and SIGN_OFF.search(p)), len(paragraphs))
    return paragraphs[:start] + paragraphs[end + 1:]


def asks(text):
    """(reason, paragraph) when a final message asks you something, else ("", "").
    Agents put the question first or last, so only those paragraphs count;
    code blocks and messages drafted for someone else are left out."""
    paragraphs = _drop_draft([p.strip() for p in re.split(r"\n\s*\n", re.sub(r"```.*?```", "", text, flags=re.S)) if p.strip()])
    for p in paragraphs[:1] + paragraphs[-1:]:
        if CONFIRM.search(p):
            return ("Asks you to confirm" if "confirm" in p.lower() else "Asked you a question"), p
        if ACT.search(p):
            return "Needs you to act", p
        if re.search(r"\?[*_`)\]]*\s*$", p, re.M):
            return "Asked you a question", p
    return "", ""


def resume_command(s):
    cd = f"cd {shlex.quote(s['cwd'])} && " if s["cwd"] and os.path.isdir(s["cwd"]) else ""
    tool = {"claude": "claude --resume", "codex": "codex resume", "agy": "agy --conversation"}[s["tool"]]
    return f"{cd}{tool} {shlex.quote(s['id'])}"


def open_in_terminal(command):
    script = 'tell application "Terminal"\nactivate\ndo script ' + json.dumps(command) + "\nend tell"
    subprocess.run(["osascript", "-e", script], check=True)


def open_in_app(s):
    """Open the chat in its harness's desktop app. Returns False when the app
    cannot show it (a Claude Code session started in a terminal)."""
    if s["tool"] == "claude":
        local_id = claude_desktop_id(s["id"])
        if not local_id or not re.fullmatch(r"local_[A-Za-z0-9-]{1,64}", local_id):
            return False
        url = f"claude://code/continue?session={local_id}"
        return subprocess.run(["open", url]).returncode == 0
    if s["tool"] == "codex":
        return subprocess.run(["open", f"codex://threads/{quote(s['id'])}"]).returncode == 0
    # Antigravity has no link to one conversation. "open -a" makes it active but leaves a full-screen
    # browser in view; any link of its own shows its window. "show" is not a page it knows, so it keeps
    # the view you left ("open" would replace it with a new chat).
    return subprocess.run(["open", "antigravity://show"]).returncode == 0


def find(tool, sid):
    return next((s for s in snapshot() if s["tool"] == tool and s["id"] == sid), None)


def find_agent(tool, sid, agent_id):
    """A chat's sub-agent as (its entry, its transcript as a chat), or
    (None, None). Only ids listed under the chat are looked up; Antigravity
    keeps no readable transcript, so its sub-agents have none."""
    s = find(tool, sid)
    a = next((a for a in s["agents"] if a["id"] == agent_id), None) if s else None
    if not a:
        return None, None
    if a["log"]:  # Claude Code: the sub-agent's own transcript, all sidechain lines
        return a, _cached(a["log"], functools.partial(parse_claude, sidechain=True), "Claude Code")
    return a, a["session"]


def notice_chat(key):
    """The chat a notice is about, {"tool", "id"}, or None for a pull request or a read problem."""
    return None if key[0] in ("pr", "health") else {"tool": key[0], "id": key[1]}


def notice_url(key):
    """Where a notice leads: the chat's page, the pull request, or the page itself."""
    if key[0] == "pr":
        return f"https://github.com/{key[1]}/pull/{key[2]}"
    return "/" if key[0] == "health" else f"/s?tool={key[0]}&id={quote(key[1])}"


def notice_kind(key):
    """A notice's kind, as phone.json's "kinds" names them: wait, review, stalled, overlap, shared, pr, health."""
    return key[0] if key[0] in ("pr", "health") else key[2]


_open_prs = None  # the watcher's latest open_pull_requests(); None until its first pass


_prs_today = []  # the PR thread's latest prs_today()
_snapshot = None  # the watcher's latest all_sessions()
_scanning = threading.Lock()  # one scan at a time: overlapping ones each run git and use up the open files


def snapshot(refresh=False):
    """Every chat as the watcher last saw it: pages read this instead of rescanning."""
    global _snapshot
    if refresh or _snapshot is None:
        with _scanning:
            if refresh or _snapshot is None:  # another request may have finished the first scan meanwhile
                _snapshot = all_sessions()
    return _snapshot


PR_ALERTS = {"failing": "checks failing", "CHANGES_REQUESTED": "changes requested"}


def notices(sessions, prs):
    """What deserves a notification now: key -> (title, message, brief). The
    brief line names only the kind of notice and the project or repository,
    for phones. A key that was not there on the last pass is announced once."""
    found = {}
    for s in sessions:
        name = s["prompt"] or os.path.basename(s["cwd"])
        where = os.path.basename(s["cwd"]) or HARNESSES[s["tool"]]
        # kind, the notice (empty: none), and what makes it new when it changes
        waiting, review = (s["detail"] if s["status"] == "waiting" else ""), (s["detail"] if s["status"] == "review" else "")
        for kind, reason, detail in (("wait", waiting, waiting),
                                     ("overlap", "Same files as another chat" if s["overlap"] else "", tuple(sorted(s["overlap"]))),
                                     ("shared", "Same folder as another active chat" if s["shared"] else "",
                                      tuple(sorted(c["key"] for c in s["shared"]))),
                                     ("stalled", "Stalled" if s["status"] == "stalled" else "", ""),
                                     ("review", "Ready for review" if review else "", review)):
            if reason:
                brief = {"wait": "Waiting for you"}.get(kind, reason)
                found[(s["tool"], s["id"], kind, detail)] = (f"{HARNESSES[s['tool']]}: {reason}", name, f"{brief} · {where}")
    for source, (text, _since) in health_problems().items():
        found[("health", source)] = (f"Agent sessions cannot read {source}", text, f"Cannot read {source}")
    # Your pull requests: CI starts failing, or a reviewer asks for changes.
    for pr, _chats in prs or []:
        for state in (pr["checks"], pr["review"]):
            if state in PR_ALERTS:
                found[("pr", pr["repo"], pr["number"], state)] = (f"Pull request: {PR_ALERTS[state]}", f"{pr['repo']}#{pr['number']} {pr['title']}",
                                                                  f"Pull request {PR_ALERTS[state]} · {pr['repo']}#{pr['number']}")
    return found


def watch_for_waiting(interval=5):
    """Rescan the chats every few seconds and send a macOS notification when a
    chat starts waiting for you, stalls, overlaps another chat or becomes ready
    for review, or one of your pull requests starts failing or gets changes
    requested. What is already so when this starts is not announced; nor is
    what the first pull request lookup finds."""
    seen, had_prs = None, False
    while True:
        try:
            everything = snapshot(refresh=True)
            prune_marks(everything, time.time())
            today = datetime.now().date()
            if all(s.get("token_date") == today.isoformat() for s in everything):
                try:
                    record_usage(everything, today)
                    PROBLEMS.pop("usage history", None)
                except (OSError, ValueError) as error:
                    PROBLEMS["usage history"] = str(error)
            sessions = [s for s in everything if not s["archived"]]
            prs = _open_prs
            now = notices(sessions, prs)
            if seen is not None:
                if prs is not None and not had_prs:
                    seen |= {key for key in now if key[0] == "pr"}
                for key in now.keys() - seen:
                    notify(*now[key], kind=notice_kind(key), url=notice_url(key), chat=notice_chat(key))
            flush_phone()  # alerts held during quiet hours go out as one summary when they end
            seen, had_prs = set(now), prs is not None
        except Exception as error:  # keep watching whatever one pass hits
            print("watch:", error)
        time.sleep(interval)


def collect_open_prs(sessions):
    """Your open pull requests: all of them on GitHub, plus any these chats
    mention, each with the chats that mention it, newest update first."""
    authored, searched_at = my_open_prs()
    chats = {key: [] for key in authored}
    for s in sessions:
        for key in s["prs"]:
            chats.setdefault(key, []).append(s)
    mine = my_logins()
    details = pull_requests(list(chats))
    if any(key in authored and pr is None for key, pr in zip(chats, details)):
        searched_at = None
    found = zip(details, chats.values())
    return sorted([(pr, cs) for pr, cs in found if pr and pr["state"] == "open" and pr["author"] in mine],
                  key=lambda item: item[0]["updated"], reverse=True), searched_at


prs_refreshed_at = None
prs_refresh_failed = False
github_retry = threading.Event()


def refresh_open_prs():
    """Publish the latest list. Keep the last successful time if a read fails."""
    global _open_prs, prs_refreshed_at, prs_refresh_failed
    retry = github_retry.is_set()
    try:
        if retry:
            reset_github_cache()
        current, searched_at = collect_open_prs([s for s in snapshot() if not s["archived"]])
        prs_refresh_failed = searched_at is None
        if searched_at is not None:
            prs_refreshed_at = searched_at
        if current or not prs_refresh_failed or _open_prs is None:
            _open_prs = current
    except Exception as error:
        print("prs:", error)
        prs_refresh_failed = True
        if retry:
            PROBLEMS["GitHub"] = f"GitHub retry failed ({type(error).__name__})."
    finally:
        if retry:
            github_retry.clear()


def watch_prs(interval=30):
    """Keep your open pull requests fresh. Apart from the chat scan: a lookup
    can take seconds and must not hold the chats up."""
    global _prs_today
    while True:
        refresh_open_prs()
        try:
            _prs_today = prs_today()
        except Exception as error:
            print("prs today:", error)
        github_retry.wait(interval)


def chat_version(s):
    """A digest of what a chat's page shows: its messages and status."""
    shown = [s.get("review_choice"), s["messages"], s["status"], s["detail"], s["question"], s["archived"],
             s.get("work"), s.get("overlap")]
    return hashlib.sha1(json.dumps(shown, default=str).encode()).hexdigest()[:16]


def transcript_version(sub):
    """A digest of what a sub-agent's page shows: its messages."""
    return hashlib.sha1(json.dumps(sub["messages"], default=str).encode()).hexdigest()[:16]


def version():
    """A digest of what the page shows, so an open page reloads only when it changes."""
    shown = [(s["tool"], s["id"], s["prompt"], s["title"], s["updated"], len(s["messages"]),
              s["models"], s["tokens_today"], s.get("review_choice"), s["status"], s["detail"], s["question"],
              s["children"], s["archived"], s["overlap"], [c["key"] for c in s["shared"]],
              [(w["root"], w["branch"], w["dirty"], w["unpushed"]) for w in s["work"]],
              [(a["name"], a["task"], a["running"], int(a["at"] // 60)) for a in s["agents"]]) for s in snapshot()]
    prs = [(pr["repo"], pr["number"], pr["title"], pr["checks"], pr["review"], pr["draft"], pr["updated"], [c["id"] for c in chats])
           for pr, chats in _open_prs or []] if _open_prs is not None else None
    shown_prs = [prs, _prs_today, prs_refreshed_at, prs_refresh_failed, github_retry.is_set()]
    return hashlib.sha1(json.dumps([shown, shown_prs, sorted(health_problems().items())], default=str).encode()).hexdigest()[:16]


# --- Projects, Today and worktrees: what the pages show, decided here ---------
def project_of(s):
    """The chat's project: its folder's git repository, else the folder itself."""
    if not s["cwd"]:
        return "(no folder)"
    state = repo_state(s["cwd"])
    return main_repo(state["root"]) if state else s["cwd"].replace(HOME, "~")


def projects_of_chat(s):
    """Every project a chat belongs to: its folder's, and any it left unpushed work in."""
    return {project_of(s), *(main_repo(w["root"]) for w in s["work"])}


# --- Work attribution: which uncommitted or unpushed files are whose ---------
EDIT_SLACK = 120  # seconds between an agent's edit call and the write landing on disk


def unpushed_work(s):
    """Per repository, the files this chat edited that are still uncommitted
    or committed but not pushed. A file only counts while it is still this
    chat's work: not changed on disk since the chat's last edit, and, for
    commits, the chat was on the branch they are on."""
    repos = {}
    for path, (edited_at, branch, edit_cwd) in s["edited"].items():
        full = _full_path(s, path)
        state = repo_state(os.path.dirname(full))
        if not state or not full.startswith(state["root"] + os.sep):
            continue
        relative = os.path.relpath(full, state["root"])
        entry = repos.setdefault(state["root"], {"root": state["root"], "branch": state["branch"], "dirty": [], "unpushed": []})
        if relative in state["dirty"] and _unchanged_since(full, edited_at):
            entry["dirty"].append(relative)
        if relative in state["unpushed"] and _same_branch(state, branch, edit_cwd):
            entry["unpushed"].append(relative)
    return [r for r in repos.values() if r["dirty"] or r["unpushed"]]


def _full_path(s, path):
    return os.path.normpath(path if os.path.isabs(path) else os.path.join(s["cwd"] or HOME, path))


def outstanding_edits(s):
    """The files this chat edited that still have uncommitted or unpushed
    changes, whoever made them, on the branch the chat edited them on:
    full path -> time of the chat's last edit."""
    found = {}
    for path, (edited_at, branch, edit_cwd) in s["edited"].items():
        full = _full_path(s, path)
        state = repo_state(os.path.dirname(full))
        if not state or not full.startswith(state["root"] + os.sep):
            continue
        if os.path.relpath(full, state["root"]) in state["dirty"] | state["unpushed"] and _same_branch(state, branch, edit_cwd):
            found[full] = edited_at
    return found


def _same_branch(state, branch, edit_cwd):
    """Whether an edit recorded on branch may be part of state's current
    branch. The recorded branch is the chat folder's, so it only tells us
    something about that repository's own files."""
    edit_repo = repo_state(edit_cwd) if edit_cwd else None
    same_repo = edit_repo and edit_repo["root"] == state["root"]
    known = branch not in ("", "HEAD")  # HEAD: Claude could not tell the branch
    return not same_repo or not known or branch == state["branch"]


def mark_overlaps(sessions):
    """Set s["overlap"]: other chat ("tool:id") -> {"title", "files"}, the files both chats edited whose
    changes are still not pushed, so two agents may be overwriting each other.
    The same edit time in both is one edit copied into a forked chat."""
    editors = {}
    for s in sessions:
        s["overlap"] = {}
        if not s["archived"]:
            for full, at in outstanding_edits(s).items():
                editors.setdefault(full, []).append((s, at))
    for full, chats in editors.items():
        for s, at in chats:
            for other, other_at in chats:
                if other is not s and other_at != at:
                    entry = s["overlap"].setdefault(f"{other['tool']}:{other['id']}", {"title": other["prompt"] or "(no prompt)", "files": []})
                    entry["files"].append(full.replace(HOME, "~"))


def _unchanged_since(full, edited_at):
    try:
        return os.path.getmtime(full) <= edited_at + EDIT_SLACK
    except OSError:
        return True  # a deleted file: nothing newer to blame


def assign_unclaimed(sessions, claimed, now):
    """Harnesses miss edits: Antigravity reports none, and Codex none it makes
    through shell scripts. A change no chat claims goes to the chat in that
    repository whose last activity came first at or after the change (a
    file's modification time; for a committed file, its latest unpushed
    commit's time). The chat whose activity followed the change most likely
    made it; one idle since before it cannot have."""
    by_root = {}
    for s in sessions:
        state = repo_state(s["cwd"]) if s["cwd"] and not s["archived"] else None
        if state:
            by_root.setdefault(state["root"], []).append(s)
    for root, chats in by_root.items():
        state, taken = repo_state(root), claimed.get(root, set())
        chats.sort(key=lambda c: c["ts"])
        for kind, files in (("dirty", state["dirty"]), ("unpushed", state["unpushed"])):
            for f in sorted(files - taken):
                path = os.path.join(root, f)
                at = state["committed"].get(f, now) if kind == "unpushed" else os.path.getmtime(path) if os.path.exists(path) else now
                owner = next((c for c in chats if c["ts"] >= at - EDIT_SLACK), None)
                if owner:
                    entry = next((w for w in owner["work"] if w["root"] == root), None)
                    if not entry:
                        entry = {"root": root, "branch": state["branch"], "dirty": [], "unpushed": []}
                        owner["work"].append(entry)
                    entry[kind].append(f)


def work_projects(s):
    """The projects a chat left unpushed work in."""
    return list(dict.fromkeys(main_repo(w["root"]) for w in s["work"]))


def recent_projects(sessions):
    """{project: time of its last activity} for every project the chats belong to, newest first."""
    latest = {}
    for s in sessions:
        for name in projects_of_chat(s):
            latest[name] = max(latest.get(name, 0), s["ts"])
    return dict(sorted(latest.items(), key=lambda item: item[1], reverse=True))


def filter_prs(prs, project):
    """The pull requests of one project: its repository by git remote, or a chat of it mentions them."""
    return [(pr, chats) for pr, chats in prs if pr["repo"].lower() in github_repos(project)
            or any(project in projects_of_chat(c) for c in chats)]


def chats_today(sessions):
    """The chats with activity on today's local date."""
    day = datetime.now().strftime("%Y-%m-%d")
    return [s for s in sessions if datetime.fromtimestamp(s["ts"]).strftime("%Y-%m-%d") == day]


def list_worktrees(projects, sessions):
    """(project, worktree) for each extra worktree of the projects' repositories,
    with one status: "gone" (its folder was deleted: git worktree prune),
    "safe" to remove (no chat works in it, nothing uncommitted or unpushed),
    or "kept", with the reasons."""
    busy = {repo_state(s["cwd"])["root"] for s in sessions if s["cwd"] and (s["status"] == "waiting" or s["turn_open"]) and repo_state(s["cwd"])}
    found = []
    for name in projects:
        main = os.path.expanduser(name)
        if name.startswith("~") or name.startswith("/"):
            for tree in worktrees(main):
                reasons = [r for r in ("chat working in it" if tree["path"] in busy else "",
                                       f"{tree['dirty']} uncommitted" if tree["dirty"] else "",
                                       f"{tree['unpushed']} not pushed" if tree["unpushed"] else "") if r]
                status = "gone" if tree["missing"] else "kept" if reasons else "safe"
                found.append((name, {**tree, "main": main, "status": status, "reasons": reasons}))
    return found


def summarize_today(chats, project):
    """What happened today, per project, newest first: [(project, {chats, commits, prs, counts})]
    and the totals. Commits are yours (marked when not pushed); pull requests yours, opened or merged."""
    days = {}
    for s in chats:
        days.setdefault(project_of(s), {"chats": [], "prs": []})["chats"].append(s)
    for pr in _prs_today:
        home = next((p for p in days if pr["repo"].lower() in github_repos(p)), None) or (None if project else pr["repo"])
        if home:
            days.setdefault(home, {"chats": [], "prs": []})["prs"].append(pr)
    totals = {"chats": 0, "commits": 0, "local": 0, "opened": 0, "merged": 0, "tokens": 0}
    for name, day in days.items():
        folder = os.path.expanduser(name)
        day["commits"] = commits_today(folder) if folder.startswith("/") else []
        day["latest"] = max([s["ts"] for s in day["chats"]] + [c["at"] for c in day["commits"]], default=0)
        day["counts"] = {"chats": len(day["chats"]), "commits": len(day["commits"]), "local": sum(not c["pushed"] for c in day["commits"]),
                         "opened": sum(p["opened"] for p in day["prs"]), "merged": sum(p["merged"] for p in day["prs"]),
                         "tokens": sum(s["tokens_today"][0] for s in day["chats"])}
        for k, n in day["counts"].items():
            totals[k] += n
    return sorted(days.items(), key=lambda item: item[1]["latest"], reverse=True), totals


def summarize_status():
    """For the menu bar icon: chats by status, the ones to look at (waiting,
    stalled, ready for review; at most 15), every one of those by "tool:id"
    (the app clears notifications that no longer apply), and lasting read problems."""
    chats = [s for s in snapshot() if not s["archived"]]
    order = ("waiting", "stalled", "review")
    look = sorted((s for s in chats if s["status"] in order), key=lambda s: (order.index(s["status"]), s["ts"]))
    return {"counts": {status: sum(s["status"] == status for s in chats) for status in STATUSES},
            "chats": [{"tool": s["tool"], "id": s["id"], "status": s["status"], "detail": s["detail"], "prompt": s["prompt"] or s["title"] or "(no prompt)",
                       "project": os.path.basename(project_of(s)), "url": f"/s?tool={s['tool']}&id={quote(s['id'])}"} for s in look[:15]],
            "statuses": {f"{s['tool']}:{s['id']}": s["status"] for s in look},
            "problems": [f"Cannot read {source}" for source in health_problems()]}
