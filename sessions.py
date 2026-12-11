#!/usr/bin/env python3
"""One local page for every Claude Code, Codex and Antigravity session on this Mac.

Run: python3 sessions.py   then open http://127.0.0.1:7340
"Open" starts the session again in Terminal with its own tool, in its folder.
"""
import functools
import glob
import hashlib
import html
import json
import re
import os
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import zlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

PORT = 7340
RECENT = 24 * 3600  # show chats with activity in the last day
STALE = 10 * 60  # an open turn with no writes for this long was interrupted, not running
PR_URL = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)")
PR_TTL = 120  # seconds to keep a pull request's status before asking GitHub again
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
PATCH_FILE = re.compile(r"^\*\*\* (?:Update|Add|Delete) File: (.+?)\s*$", re.M)
GIT_TTL = 60  # seconds to keep a repository's git status
HARNESSES = {"claude": "Claude Code", "codex": "Codex", "agy": "Antigravity"}
HOME = os.path.expanduser("~")
_cache = {}  # path -> (mtime, session)


def _cached(path, parse):
    mtime = os.path.getmtime(path)
    hit = _cache.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        session = parse(path)
    except Exception:
        session = None
    _cache[path] = (mtime, session)
    return session


def _lines(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        yield from f


def _text(content):
    """Plain text of a message's content, skipping tool calls and results."""
    if isinstance(content, str):
        return content
    parts = []
    for block in content or []:
        if isinstance(block, dict) and block.get("type") in ("text", "input_text", "output_text"):
            parts.append(block.get("text", ""))
    return "\n".join(parts)


def _is_prompt(text):
    t = text.strip()
    return bool(t) and not t.startswith(("<", "# AGENTS.md instructions"))


def _title(text):
    """First meaningful line of a prompt: inside a Machinist request entry if
    there is one, skipping image placeholders."""
    # Codex puts attached files first; your words follow a "## My request" heading.
    text = re.split(r"^## My request[^\n]*:\s*$", text, maxsplit=1, flags=re.M)[-1]
    if '<entry kind="request"' in text:
        text = text.split('<entry kind="request"', 1)[1].split(">", 1)[-1].split("</entry>", 1)[0]
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("[Image"):
            return line[:120]
    return ""


def _unfinished(s):
    """Names of tool calls that never got a result. Results can be written
    before their calls, so match them as sets rather than in order."""
    done = s.pop("done")
    # The latest question still unanswered, as text.
    s["question"] = next((text for call, text in reversed(s.pop("asked").items()) if call not in done), "")
    return [name for call, name in s["pending"].items() if call not in done and name not in AGENT_TOOLS]


def question_text(args):
    """Readable text of a question tool's input: each question with its
    choices, or the plan waiting for approval."""
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return args
    if not isinstance(args, dict):
        return ""
    if args.get("plan"):
        return "Approve this plan?\n" + args["plan"]
    lines = []
    for q in args.get("questions") or []:
        lines.append(q.get("question", ""))
        lines += [f"  • {o.get('label', '')}" + (f": {o['description']}" if o.get("description") else "") for o in q.get("options") or []]
    return "\n".join(lines)


def _last_paragraph(text):
    return next((p.strip() for p in reversed(text.split("\n\n")) if p.strip()), "")


def _epoch(stamp):
    """Seconds since 1970 for an ISO timestamp such as 2026-12-10T13:44:35.704Z, or None."""
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def _iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat() if isinstance(value, (int, float)) else value


# --- Claude Code: ~/.claude/projects/<project>/<session>.jsonl -------------
def _new_session(tool, path, sid=""):
    return {"tool": tool, "id": sid, "cwd": "", "models": [], "messages": [], "pending": {}, "done": set(), "turn_open": False,
            "prs": set(), "edited": {}, "asked": {}, "updated": _iso(os.path.getmtime(path))}


def parse_claude(path):
    s = _new_session("claude", path, os.path.basename(path)[:-6])
    for line in _lines(path):
        s["prs"].update(PR_URL.findall(line))
        try:
            d = json.loads(line)
        except ValueError:
            continue
        s["cwd"] = d.get("cwd") or s["cwd"]  # the latest folder: a chat can move
        if d.get("isSidechain"):
            continue
        if d.get("type") in ("user", "assistant") and d.get("timestamp"):
            s["last"] = max(s.get("last", ""), d["timestamp"])
        m = d.get("message") or {}
        for block in m.get("content") if isinstance(m.get("content"), list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                s["pending"][block.get("id")] = block.get("name", "")
                if block.get("name") in QUESTION_TOOLS:
                    s["asked"][block.get("id")] = question_text(block.get("input"))
                path = (block.get("input") or {}).get("file_path") or (block.get("input") or {}).get("notebook_path")
                if block.get("name", "").endswith("wrap_up"):
                    # The desktop app's end-of-turn box; its "ask" is a question waiting for your answer.
                    s["ask"] = ((block.get("input") or {}).get("ask") or "").strip()
                if block.get("name") in EDIT_TOOLS and isinstance(path, str):
                    s["edited"][path] = (_epoch(d.get("timestamp")) or 0, d.get("gitBranch") or "", d.get("cwd") or "")
            elif block.get("type") == "tool_result":
                s["done"].add(block.get("tool_use_id"))
                s["turn_open"] = True  # the agent goes on with the result
        if d.get("type") == "user" and _is_prompt(_text(m.get("content"))):
            # Text the app adds as if you wrote it (hook feedback, skills, other sessions' messages, summaries) is a note.
            role = "note" if d.get("isMeta") or d.get("isCompactSummary") else "user"
            s["messages"].append((role, _text(m["content"]), d.get("timestamp", "")))
            s["ask"] = ""  # you answered
            s["turn_open"] = True
        elif d.get("type") == "assistant":
            if m.get("stop_reason"):
                s["turn_open"] = m["stop_reason"] != "end_turn"
            if m.get("model") and not m["model"].startswith("<") and m["model"] not in s["models"]:
                s["models"].append(m["model"])
            if _text(m.get("content")).strip():
                s["messages"].append(("assistant", _text(m["content"]), d.get("timestamp", "")))
    s["pending"] = _unfinished(s)
    return s


# --- Codex: ~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl -------------------
def parse_codex(path):
    s = _new_session("codex", path)
    for line in _lines(path):
        s["prs"].update(PR_URL.findall(line))
        try:
            d = json.loads(line)
        except ValueError:
            continue
        p = d.get("payload") or {}
        # Only the conversation counts as activity: the app logs other events when it merely opens a thread.
        if d.get("type") == "response_item" and d.get("timestamp"):
            s["last"] = max(s.get("last", ""), d["timestamp"])
        if d.get("type") == "session_meta":
            if p.get("parent_thread_id"):
                if p.get("thread_source") != "subagent":
                    return None  # an automatic check, such as a guardian review of an approval
                # A sub-agent the chat spawned: listed under it. Its history starts as a copy of the parent's.
                s["parent"] = p["parent_thread_id"]
                s["agent"] = " · ".join(filter(None, [p.get("agent_nickname"), p.get("agent_role")]))
                s["task"] = os.path.basename(p.get("agent_path") or "").replace("_", " ")
            s["id"], s["cwd"] = p.get("id", ""), p.get("cwd", "")
            s["branch"] = (p.get("git") or {}).get("branch") or ""
        elif d.get("type") == "turn_context":
            s["cwd"] = p.get("cwd") or s["cwd"]
            if p.get("model") and p["model"] not in s["models"]:
                s["models"].append(p["model"])
        elif d.get("type") == "event_msg" and p.get("type") in ("task_started", "task_complete", "turn_aborted"):
            s["turn_open"] = p["type"] == "task_started"
        elif d.get("type") == "response_item" and p.get("type") in ("function_call", "custom_tool_call"):
            s["pending"][p.get("call_id")] = p.get("name", "")
            if p.get("name") in QUESTION_TOOLS:
                s["asked"][p.get("call_id")] = question_text(p.get("arguments") or p.get("input"))
            code = p.get("input") or p.get("arguments") or ""
            if "File: " in code:
                for f in PATCH_FILE.findall(code):
                    if "${" not in f:
                        s["edited"][f] = (_epoch(d.get("timestamp")) or 0, s.get("branch", ""), s["cwd"])
        elif d.get("type") == "response_item" and p.get("type") in ("function_call_output", "custom_tool_call_output"):
            s["done"].add(p.get("call_id"))
        elif d.get("type") == "response_item" and p.get("type") == "message" and p.get("role") in ("user", "assistant"):
            text = _text(p.get("content"))
            if p["role"] == "assistant" or _is_prompt(text):
                s["messages"].append((p["role"], text, d.get("timestamp", "")))
    s["pending"] = _unfinished(s)
    return s if s["id"] else None


# --- Antigravity: summaries only (full transcripts are protobuf) -------------
def _pb(data):
    """A protobuf message's top-level fields: (number, int or bytes) pairs."""
    fields, i = [], 0

    def varint():
        nonlocal i
        n = shift = 0
        while True:
            c = data[i]
            i += 1
            n |= (c & 0x7F) << shift
            shift += 7
            if c < 0x80:
                return n

    while i < len(data):
        key = varint()
        wire = key & 7
        if wire == 0:
            fields.append((key >> 3, varint()))
        elif wire == 2:
            size = varint()
            fields.append((key >> 3, data[i:i + size]))
            i += size
        elif wire in (1, 5):
            i += 8 if wire == 1 else 4
        else:
            raise ValueError("unsupported wire type")
    return fields


def _pb_values(data, *path):
    """The messages or strings at a path of nested fields."""
    values = [data]
    for number in path:
        values = [v for d in values for n, v in _pb(d) if n == number and isinstance(v, bytes)]
    return values


def _pb_text(data, *path):
    return next((v.decode("utf-8", "replace") for v in _pb_values(data, *path)), "")


def approval_request(raw):
    """What an Antigravity chat waits for you to allow, as text, or "". Its
    summary keeps a step that needs you at field 8.1, whatever the tool: 5.4.2
    names the tool, 140.1 holds its arguments (CommandLine, or ServerName,
    ToolName and Arguments for an MCP tool) and 5.34.5, when present, says
    why. A running chat sits like that, unchanged, until you answer."""
    data = raw.encode() if isinstance(raw, str) else raw or b""
    try:
        for step in _pb_values(data, 8, 1):
            args = {_pb_text(kv, 1): _pb_text(kv, 2) for kv in _pb_values(step, 140, 1)}
            what = args.get("CommandLine") or "/".join(filter(None, [args.get("ServerName"), args.get("ToolName")]))
            lines = [" ".join(filter(None, [_pb_text(step, 5, 4, 2), what])), args.get("Arguments", "")[:300], _pb_text(step, 5, 34, 5)]
            return "\n".join(filter(None, lines)) or "A step needs your approval"
    except (IndexError, ValueError):
        pass
    return ""


def antigravity_sessions():
    found, headless = {}, set()
    for app in ("antigravity-cli", "antigravity"):
        db = os.path.join(HOME, ".gemini", app, "conversation_summaries.db")
        if not os.path.exists(db):
            continue
        with tempfile.TemporaryDirectory() as tmp:  # copy: agy keeps the file locked
            for suffix in ("", "-wal", "-shm"):
                if os.path.exists(db + suffix):
                    shutil.copy(db + suffix, os.path.join(tmp, "s.db" + suffix))
            con = sqlite3.connect(os.path.join(tmp, "s.db"))
            rows = con.execute("SELECT conversation_id,title,preview,workspace_uris,last_modified_time,step_count,status,raw_summary,not_fully_idle,"
                               "nesting_depth,parent_conversation_id,agent_name FROM conversation_summaries").fetchall()
            # One-shot runs of the agy command (agy -p "…"): started from the command line, with no
            # turn of yours after the prompt. They are jobs, not chats; only the app's file says so.
            headless.update(cid for cid, in con.execute("SELECT conversation_id FROM conversation_summaries"
                                                         " WHERE source='CORTEX_TRAJECTORY_SOURCE_CLI' AND last_user_input_step_index<0"))
            con.close()
        for cid, title, preview, workspaces, updated, steps, status, raw, busy, depth, parent, agent in rows:
            try:
                uris = json.loads(workspaces or "[]")
            except ValueError:
                uris = (workspaces or "").split(",")
            cwd = unquote(uris[0]).removeprefix("file://") if uris else ""
            stamp = datetime.fromisoformat(str(updated)).timestamp()
            # turn_open: the chat's own status stays IDLE while a sub-agent it started runs; not_fully_idle covers both.
            found[cid] = {"tool": "agy", "id": cid, "cwd": cwd, "models": [], "updated": _iso(stamp), "ts": stamp,
                          "title": title, "messages": [("user", preview, "")], "steps": steps,
                          "pending": [],
                          "turn_open": status == "CASCADE_RUN_STATUS_RUNNING" or bool(busy), "prs": set(), "edited": {},
                          "question": approval_request(raw)}
            found[cid]["ask"] = "Waiting for your approval" if found[cid]["question"] else ""
            if depth:  # a sub-agent the chat started: listed under it
                found[cid].update(parent=parent, agent=agent or "sub-agent", task=title or preview or "")
    return [s for cid, s in found.items() if cid not in headless]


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


def prune_hidden(keys, present):
    """Forget chats archived more than a day ago that no longer show up:
    they have left the page anyway. Returns the keys kept."""
    cutoff = time.time() - RECENT
    kept = {k: at for k, at in keys.items() if at > cutoff or k in present}
    if kept != keys:
        _save_hidden(kept)
    return kept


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
    sessions = []
    files = [(p, parse_claude) for p in glob.glob(os.path.join(HOME, ".claude/projects/*/*.jsonl"))]
    files += [(p, parse_codex) for p in glob.glob(os.path.join(HOME, ".codex/sessions/**/*.jsonl"), recursive=True)]
    for path, parse in files:
        mtime = os.path.getmtime(path)
        # The file's time is only a first cut: apps append bookkeeping to old chats.
        if now - mtime <= RECENT and (session := _cached(path, parse)):
            ts = _epoch(session.get("last")) or mtime
            sessions.append({**session, "ts": ts, "updated": _iso(ts), "mtime": mtime, "path": path})
    try:
        sessions += [s for s in antigravity_sessions() if now - s["ts"] <= RECENT]
    except (OSError, sqlite3.Error, ValueError):
        pass
    # Sub-agents are listed under the chat that started them, not as chats of their own.
    children = [s for s in sessions if s.get("parent")]
    sessions = [s for s in sessions if not s.get("parent")]
    records = desktop_records()
    archived = prune_hidden(hidden(), {f"{s['tool']}:{s['id']}" for s in sessions})
    for s in sessions:
        s["archived"] = f"{s['tool']}:{s['id']}" in archived
    sessions = [s for s in sessions if s["messages"] and now - s["ts"] <= RECENT and "/.machinist/runner/" not in s["cwd"]
                and not (records.get(s["id"]) or {}).get("isArchived")]
    for s in sessions:
        prompts = [t for t in (_title(m) for r, m, _ in s["messages"] if r == "user") if t]
        s.setdefault("title", prompts[0] if prompts else "")
        # Lists show your latest prompt: what the chat is doing now. Antigravity's own title already says that.
        s["prompt"] = prompts[-1] if prompts and s["tool"] != "agy" else s["title"]
        # Active: the agent is generating or a tool is running right now.
        s["active"] = s["turn_open"] and now - s.get("mtime", s["ts"]) <= STALE
        s["work"] = [] if s["tool"] == "agy" else unpushed_work(s)
        record = records.get(s["id"]) if s["tool"] == "claude" else None
        s["waiting"] = waiting_reason(s, now, record)
        s["question"] = waiting_question(s)
        # Stalled: the turn never ended, yet nothing was written for STALE seconds (the app quit or crashed).
        s["stalled"] = s["turn_open"] and not s["active"] and not s["waiting"]
        # The Claude desktop app says when work is ready; for other chats, judge from the chat itself.
        s["review"] = "" if s["waiting"] else (review_note(record) if record else finished_with_edits(s, now))
    attach_agents(sessions, children, now)
    hold_for_side_sessions(sessions, records)
    mark_overlaps(sessions)
    claimed = {}
    for s in sessions:
        for w in s["work"]:
            claimed.setdefault(w["root"], set()).update(w["dirty"] + w["unpushed"])
    for s in sessions:
        if s["tool"] == "agy":
            s["work"] = antigravity_work(s, claimed)
            # Antigravity's edits cannot be read: an idle chat with changes in its project is ready to look at.
            if not s["turn_open"] and s["work"] and now - s["ts"] >= IDLE:
                files = sum(len(w["dirty"]) + len(w["unpushed"]) for w in s["work"])
                s["review"] = f"Idle with {files} changed file{'s' if files != 1 else ''} in its project"
    return sorted(sessions, key=lambda s: s["ts"], reverse=True)


# Calls that wait on another agent, not on you.
AGENT_TOOLS = {"Agent", "Task", "SendMessage", "spawn_agent", "wait", "wait_agent", "send_input", "close_agent", "resume_agent"}
QUESTION_TOOLS = {"AskUserQuestion", "ExitPlanMode", "request_user_input"}


def desktop_waiting(record):
    """What the Claude desktop app says a chat needs from you after its last turn, or ""."""
    if record.get("interruptedAwaitingPerson"):
        return "Waiting for you"
    summary = record.get("postTurnSummary") or {}
    # Only a summary of the latest turn counts; an older one is out of date.
    if record.get("postTurnSummaryFor") != record.get("lastAssistantUuid"):
        return ""
    # "review_ready" only means the work is done; it needs no input, so it does not count.
    if summary.get("status_category") == "blocked":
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


IDLE = 60  # seconds without activity before a finished turn counts as finished


def waiting_question(s):
    """What a waiting chat wants answered: the question tool's text or the
    step to approve, else the end of the agent's last message."""
    if not s["waiting"] or s["question"]:
        return s["question"] if s["waiting"] else ""
    if not s["messages"] or s["messages"][-1][0] != "assistant":
        return ""
    last = _last_paragraph(s["messages"][-1][1])
    return "" if last == s["waiting"] else last


def claude_agents(s, now):
    """A Claude Code chat's sub-agents from the last day, from the .meta.json
    the CLI writes beside each one's transcript under <session>/subagents."""
    agents = []
    for meta_path in glob.glob(os.path.join(s["path"][:-len(".jsonl")], "subagents", "*.meta.json")):
        meta = _cached(meta_path, _read_json) or {}
        log = meta_path[:-len(".meta.json")] + ".jsonl"
        at = os.path.getmtime(log if os.path.exists(log) else meta_path)
        if now - at <= RECENT:
            agents.append({"name": meta.get("agentType") or "agent", "task": meta.get("description") or "",
                           "running": not meta.get("finished") and now - at <= STALE, "at": at})
    return agents


def attach_agents(sessions, children, now):
    """Set s["agents"], newest first: Claude Code's from their files, and the
    Codex and Antigravity sub-agent threads whose parent is the chat."""
    by_id = {s["id"]: s for s in sessions}
    for s in sessions:
        s["agents"] = claude_agents(s, now) if s["tool"] == "claude" else []
    for c in children:
        if c["parent"] in by_id:
            by_id[c["parent"]]["agents"].append({"name": c["agent"] or "sub-agent", "task": c.get("task", ""), "at": c["ts"],
                                                  "running": c["turn_open"] and now - c.get("mtime", c["ts"]) <= STALE})
    for s in sessions:
        s["agents"].sort(key=lambda a: a["at"], reverse=True)


def hold_for_side_sessions(sessions, records):
    """Set s["children"], how many side sessions a Claude desktop chat started
    are still working (their record's spawnedFrom names it). Such a chat is
    not ready for review yet, whatever its own last turn said; nor is one with
    a sub-agent still running."""
    record = lambda s: (records.get(s["id"]) or {}) if s["tool"] == "claude" else {}
    by_local = {record(s).get("sessionId"): s for s in sessions if record(s)}
    for s in sessions:
        s["children"] = 0
    for s in sessions:
        parent = by_local.get((record(s).get("spawnedFrom") or {}).get("sessionId"))
        if parent and s["active"]:
            parent["children"] += 1
    for s in sessions:
        # Nor is a chat whose own sub-agents still run.
        if s["children"] or any(a["running"] for a in s.get("agents", [])):
            s["review"] = ""


def finished_with_edits(s, now):
    """For harnesses without a review status of their own: the agent's turn
    has ended, it edited files since your last prompt, and nothing is still
    running. Returns a short note, or ""."""
    if s["turn_open"] or s["pending"] or now - s["ts"] < IDLE:
        return ""
    if not s["messages"] or s["messages"][-1][0] != "assistant":
        return ""
    since = max((_epoch(ts) or 0 for role, _, ts in s["messages"] if role == "user"), default=0)
    changed = [path for path, (at, *_rest) in s["edited"].items() if at > since]
    if not changed:
        return ""
    return f"Finished: {len(changed)} file{'s' if len(changed) != 1 else ''} changed since your last message"


def waiting_reason(s, now, record=None):
    """Why a chat is waiting for the user, or "" when it is not. A tool call
    with no result is not enough: it may just be a long-running command."""
    if any(name in QUESTION_TOOLS for name in s["pending"]):
        return "Asked you a question"
    if s.get("ask"):
        return s["ask"]
    if record is not None:
        return desktop_waiting(record)
    last = s["messages"][-1] if s["messages"] else None
    if last and last[0] == "assistant" and not s["pending"] and not s["turn_open"]:
        tail = last[1].strip().splitlines()[-1].strip() if last[1].strip() else ""
        if tail.endswith("?"):
            return "Asked you a question"
    return ""


# --- Unpushed work --------------------------------------------------------
_git_cache = {}  # cwd -> (fetched_at, state or None)


def _git(cwd, *args):
    result = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=10)
    return result.stdout if result.returncode == 0 else None


def repo_state(cwd):
    """For the git repository holding cwd: its root, the files with uncommitted
    changes, and the files changed by commits that are not pushed."""
    hit = _git_cache.get(cwd)
    if hit and time.time() - hit[0] < GIT_TTL:
        return hit[1]
    state = None
    root = _git(cwd, "rev-parse", "--show-toplevel") if os.path.isdir(cwd) else None
    if root:
        root = root.strip()
        status = _git(root, "status", "--porcelain", "-z", "--untracked-files=all") or ""
        dirty = {entry[3:] for entry in status.split("\0") if len(entry) > 3}
        # Unpushed: commits on this branch missing from its upstream, or from every remote branch when it has none.
        upstream = _git(root, "rev-parse", "--abbrev-ref", "@{u}")
        log = ["log", "@{u}..HEAD"] if upstream else ["log", "HEAD", "--not", "--remotes"]
        commits = _git(root, *log, "--format=%H", "--name-only") or ""
        lines = [line for line in commits.splitlines() if line]
        hashes = [line for line in lines if re.fullmatch(r"[0-9a-f]{40}", line)]
        unpushed = {line for line in lines if line not in hashes}
        branch = (_git(root, "branch", "--show-current") or "").strip()
        state = {"root": root, "dirty": dirty, "unpushed": unpushed, "commits": len(hashes), "branch": branch}
    _git_cache[cwd] = (time.time(), state)
    return state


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


def antigravity_work(s, claimed):
    """Antigravity's edits cannot be read, so an Antigravity chat takes the
    uncommitted and unpushed files in its project that no other chat claims,
    as long as they changed before the chat's last activity."""
    state = repo_state(s["cwd"]) if s["cwd"] else None
    if not state:
        return []
    taken = claimed.get(state["root"], set())
    dirty = sorted(f for f in state["dirty"] if f not in taken and _unchanged_since(os.path.join(state["root"], f), s["ts"]))
    unpushed = sorted(f for f in state["unpushed"] if f not in taken)
    if not dirty and not unpushed:
        return []
    return [{"root": state["root"], "branch": state["branch"], "dirty": dirty, "unpushed": unpushed}]


# --- Pull requests --------------------------------------------------------
def _gh_run(args, **kwargs):
    """Run gh from the home folder: inside a repository gh takes its host from
    the git remote, and an SSH host alias there breaks every call."""
    return subprocess.run(args, capture_output=True, text=True, cwd=HOME, **kwargs)


def _gh_accounts():
    """Your GitHub accounts and their tokens, from the gh CLI."""
    # JSON, because the plain output leaves names out when not run in a terminal.
    status = _gh_run(["gh", "auth", "status", "--json", "hosts"])
    try:
        logins = [a["login"] for a in json.loads(status.stdout)["hosts"]["github.com"] if a.get("state") == "success"]
    except (ValueError, KeyError, TypeError):
        logins = []
    accounts = {}
    for login in dict.fromkeys(logins):
        token = _gh_run(["gh", "auth", "token", "-u", login]).stdout.strip()
        if token:
            accounts[login] = token
    return accounts


_accounts = None
_pr_cache = {}  # (repo, number) -> (fetched_at, pr or None)


PR_FIELDS = "url,title,state,isDraft,author,updatedAt,headRefName,statusCheckRollup,reviewDecision"
FAILED = {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"}


def _checks(rollup):
    """"failing", "pending", "passing", or "" for a pull request with no checks.
    Check runs have a status and a conclusion; commit statuses have a state.
    Only the latest run of each check counts: reruns leave the old ones listed."""
    latest = {}
    for c in sorted(rollup, key=lambda c: c.get("startedAt") or ""):
        latest[(c.get("workflowName"), c.get("name") or c.get("context"))] = c
    states = [c.get("conclusion") or c.get("state") or "" if c.get("status", "COMPLETED") == "COMPLETED" else "PENDING" for c in latest.values()]
    if any(s in FAILED for s in states):
        return "failing"
    if any(s in ("PENDING", "EXPECTED", "") for s in states):
        return "pending"
    return "passing" if states else ""


def pull_request(repo, number):
    """A pull request's state, read with whichever of your accounts can see it."""
    global _accounts
    hit = _pr_cache.get((repo, number))
    if hit and time.time() - hit[0] < PR_TTL:
        return hit[1]
    if _accounts is None:
        _accounts = _gh_accounts()
    pr = None
    owner = repo.split("/")[0].lower()
    # Try the account named like the owner first; the rest only when it cannot see the repository.
    for _, token in sorted(_accounts.items(), key=lambda item: item[0].lower() != owner):
        result = _gh_run(["gh", "pr", "view", number, "-R", repo, "--json", PR_FIELDS], env={**os.environ, "GH_TOKEN": token})
        if result.returncode == 0:
            d = json.loads(result.stdout)
            pr = {"repo": repo, "number": int(number), "url": d["url"], "title": d["title"], "state": d["state"].lower(),
                  "draft": d["isDraft"], "author": d["author"]["login"], "updated": d["updatedAt"], "branch": d["headRefName"],
                  "checks": _checks(d["statusCheckRollup"] or []), "review": d["reviewDecision"] or ""}
            break
    _pr_cache[(repo, number)] = (time.time(), pr)
    return pr


_search = (0, set())  # (fetched_at, your open pull requests as (repo, number))


def my_open_prs():
    """Every open pull request any of your accounts authored, from GitHub search."""
    global _accounts, _search
    if time.time() - _search[0] < PR_TTL:
        return _search[1]
    if _accounts is None:
        _accounts = _gh_accounts()
    keys = set()
    for token in _accounts.values():
        result = _gh_run(["gh", "search", "prs", "--author", "@me", "--state", "open", "--limit", "200",
                          "--json", "repository,number"], env={**os.environ, "GH_TOKEN": token})
        if result.returncode == 0:
            keys.update((d["repository"]["nameWithOwner"], str(d["number"])) for d in json.loads(result.stdout))
    _search = (time.time(), keys)
    return keys


def open_pull_requests(sessions):
    """Your open pull requests: all of them on GitHub, plus any these chats
    mention, each with the chats that mention it."""
    chats = {key: [] for key in my_open_prs()}
    for s in sessions:
        for key in s["prs"]:
            chats.setdefault(key, []).append(s)
    with ThreadPoolExecutor(8) as pool:
        found = list(pool.map(lambda key: (pull_request(*key), chats[key]), chats))
    mine = [(pr, cs) for pr, cs in found if pr and pr["state"] == "open" and pr["author"] in _accounts]
    return sorted(mine, key=lambda item: item[0]["updated"], reverse=True)


def resume_command(s):
    cd = f"cd {shlex.quote(s['cwd'])} && " if s["cwd"] and os.path.isdir(s["cwd"]) else ""
    tool = {"claude": "claude --resume", "codex": "codex resume", "agy": "agy --conversation"}[s["tool"]]
    return f"{cd}{tool} {shlex.quote(s['id'])}"


def open_in_terminal(command):
    script = 'tell application "Terminal"\nactivate\ndo script ' + json.dumps(command) + "\nend tell"
    subprocess.run(["osascript", "-e", script], check=True)


def _read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def desktop_records():
    """The Claude desktop app's record of each Claude Code chat it ran, by CLI session id."""
    records = {}
    pattern = os.path.join(HOME, "Library/Application Support/Claude/claude-code-sessions/*/*/local_*.json")
    for path in sorted(glob.glob(pattern), key=os.path.getmtime):
        record = _cached(path, _read_json)
        if record:
            for key in (record.get("cliSessionId"), record.get("lastAssistantCliSessionId")):
                if key:
                    records[key] = record
    return records


def claude_desktop_id(cli_session_id):
    """The Claude desktop app's local_ id for a Claude Code session it ran, or None."""
    return (desktop_records().get(cli_session_id) or {}).get("sessionId")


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
    # Antigravity has no link to one conversation: open its app on the chat's folder.
    folder = [s["cwd"]] if s["cwd"] and os.path.isdir(s["cwd"]) else []
    return subprocess.run(["open", "-a", "Antigravity", *folder]).returncode == 0


# --- Pages ----------------------------------------------------------------
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
with open(os.path.join(STATIC, "style.css")) as _f:
    CSS = _f.read()
with open(os.path.join(STATIC, "page.js")) as _f:
    JS = _f.read()
with open(os.path.join(STATIC, "chat.js")) as _f:
    CHAT_JS = f"<script>{_f.read()}</script>"
with open(os.path.join(STATIC, "collapse.js")) as _f:
    COLLAPSE = "<button id=collapse type=button class=alt></button>", f"<script>{_f.read()}</script>"  # button, script


def page(title, body):
    return f"<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>{html.escape(title)}</title><style>{CSS}</style></head><body><main>{body}</main></body></html>"


ARCHIVE_HINT = {"codex": "Archive in Codex (codex archive)", "claude": "Hide on this page (Claude Code has no archive command)",
                "agy": "Hide on this page (Antigravity has no archive command)"}
APP_NAMES = {"claude": "Claude", "codex": "Codex", "agy": "Antigravity"}


def open_form(s):
    hidden = (f"<input type=hidden name=tool value={html.escape(s['tool'])}>"
              f"<input type=hidden name=id value='{html.escape(s['id'])}'>")
    return (f"<form method=post action=/open class=open>{hidden}"
            f"<button name=where value=app>Open in {APP_NAMES[s['tool']]}</button>"
            f"<button name=where value=terminal class=alt title='Resume in Terminal'>Terminal</button>"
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


def _agents_html(agents, shown=5):
    """A chat's sub-agents, newest first, the running ones marked."""
    lines = "".join(f"<div class=agent><span class='adot{' run' if a['running'] else ''}' title='{'Running' if a['running'] else 'Finished'}'></span>"
                    f"<b>{html.escape(a['name'])}</b> {html.escape(a['task'])} <span class=muted>{datetime.fromtimestamp(a['at']):%H:%M}</span></div>"
                    for a in agents[:shown])
    if len(agents) > shown:
        lines += f"<div class='agent muted'>+{len(agents) - shown} earlier</div>"
    return f"<div class=agents>{lines}</div>" if lines else ""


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
        labels = f"<div class=labels>{labels}</div>" if labels else ""
        labels += _agents_html(s["agents"])
        rows.append(
            f"<tr data-search='{search}'>"
            f"<td class=title>{dot}<a class=latest href='/s?tool={s['tool']}&id={html.escape(s['id'])}'>{html.escape(s['prompt'] or '(no prompt)')}</a>{first}"
            f"<div class=muted>{wait}{'' if in_project else f"<span class=pchip title='{html.escape(project, quote=True)}'>{project_html(project_of(s), parent=False)}</span>"}</div>{question}{labels}</td>"
            f"<td><span class='tag {s['tool']}'>{s['tool']}</span><div class=muted>{html.escape(', '.join(s['models']))}</div></td>"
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


@functools.cache
def main_repo(root):
    """A repository's folder, shortened; a git worktree belongs to the repository it was made from."""
    common = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common and common.strip().endswith("/.git"):
        root = os.path.dirname(common.strip())
    return root.replace(HOME, "~")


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


REMOTE_REPO = re.compile(r"github\.com[^:/\s]*[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?\s")


@functools.cache
def github_repos(project):
    """The GitHub repositories ("owner/repo", lowercased) a project's git
    remotes point at. SSH host aliases such as github.com-work count."""
    folder = os.path.expanduser(project)
    remotes = _git(folder, "remote", "-v") if os.path.isdir(folder) else None
    return {m.lower() for m in REMOTE_REPO.findall(remotes or "")}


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


EMPTY_FILTERED = {"active": "waiting or active chats", "all": "chats in the last 24 hours", "waiting": "chats waiting for you",
                  "review": "chats ready for review", "work": "unpushed work", "prs": "open pull requests", "archived": "archived chats"}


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
    prs = _open_prs if _open_prs is None or not project else \
        [(pr, chats) for pr, chats in _open_prs if pr["repo"].lower() in github_repos(project)
         or any(project in projects_of_chat(c) for c in chats)]
    if group not in ("active", "prs", "archived", *LISTS):
        group = "active"
    tabs = [("active", "Active", sum(bool(s["active"] or s["waiting"] or s["stalled"]) for s in sessions))]
    tabs += [(k, label, sum(bool(pick(s)) for s in sessions)) for k, (label, pick, *_) in LISTS.items()]
    tabs.append(("prs", "Pull requests", "…" if prs is None else len(prs)))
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
    body = f"""<header class=top><h1>Agent sessions <span class=muted>last 24 hours</span></h1>{picker}</header>
<nav class=tabs data-version='{version()}'>{nav}</nav>
<div class=bar><input id=q placeholder="Search prompts, projects, models" autofocus>{COLLAPSE[0]}</div>
{groups}
<script>{JS}</script>{COLLAPSE[1]}"""
    return page("Agent sessions", body)


def find(tool, sid):
    return next((s for s in snapshot() if s["tool"] == tool and s["id"] == sid), None)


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


def session_page(s, open_turns=3):
    """The chat as turns, newest first: your message, then the agent's
    replies in order. The newest few are open; the rest show the prompt."""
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
        msgs = "".join(f"<div class='msg {r}'><div class=role>{ {'user': 'You', 'note': 'Note'}.get(r, 'Agent')} · {_local_time(ts)}</div>"
                       f"<div class=md>{markdown(t)}</div></div>" for r, t, ts in turn)
        blocks.append(f"<details class=turn data-key={len(turns) - n}{' open' if n < open_turns else ''}><summary><span class=when>{_local_time(stamp)}</span>"
                      f"<span class=prompt>{html.escape(summary)}</span><span class=muted>{replies} repl{'ies' if replies != 1 else 'y'}</span></summary>{msgs}</details>")
    note = "<p class=muted>Antigravity keeps full transcripts in a binary format; this shows its summary. Open it to see everything.</p>" if s["tool"] == "agy" else ""
    body = f"""<p><a href=/>← All sessions</a></p><h1>{html.escape(s['title'] or '(no prompt)')}</h1>
<p><span class='tag {s['tool']}'>{s['tool']}</span> <span class=muted>{html.escape(', '.join(s['models']) or '')} · {html.escape(s['cwd'].replace(HOME, '~'))}</span></p>
<div class=actions>{open_form(s)}<code>{html.escape(resume_command(s))}</code></div>{note}
<div class=bar data-version='{chat_version(s)}'><span class=muted>{len(turns)} turn{'s' if len(turns) != 1 else ''}, newest first</span>{COLLAPSE[0]}</div>{''.join(blocks)}{CHAT_JS}{COLLAPSE[1]}"""
    return page(s["title"] or "Session", body)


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
        if url.path == "/version":  # with tool and id: one chat's page
            s = find(qs.get("tool"), qs.get("id")) if "id" in qs else None
            digest = chat_version(s) if s else "gone" if "id" in qs else version()
            return self._send(200, digest, "text/plain", [("Cache-Control", "no-store")])
        if url.path == "/s":
            s = find(qs.get("tool"), qs.get("id"))
            return self._send(200, session_page(s)) if s else self._send(404, page("Not found", "<p>No such session. <a href=/>Back</a></p>"))
        self._send(404, "not found", "text/plain")

    def do_POST(self):
        # Only this page may open sessions: refuse requests from other sites.
        origin = self.headers.get("Origin", "")
        if origin not in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"):
            return self._send(403, "forbidden", "text/plain")
        length = int(self.headers.get("Content-Length", 0))
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(min(length, 4096)).decode()).items()}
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
        if self.path != "/open":
            return self._send(404, "not found", "text/plain")
        # Prefer the harness's own app; use Terminal when asked, or when the app cannot show this chat.
        if form.get("where") == "terminal" or not open_in_app(s):
            open_in_terminal(resume_command(s))
        self._send(303, "", headers=[("Location", self.headers.get("Referer") or "/")])

    def log_message(self, *args):
        pass


def notify(title, message):
    script = f"display notification {json.dumps(message)} with title {json.dumps(title)} sound name \"Glass\""
    subprocess.run(["osascript", "-e", script], check=False)


_open_prs = None  # the watcher's latest open_pull_requests(); None until its first pass
_snapshot = None  # the watcher's latest all_sessions()


def snapshot(refresh=False):
    """Every chat as the watcher last saw it: pages read this instead of rescanning."""
    global _snapshot
    if refresh or _snapshot is None:
        _snapshot = all_sessions()
    return _snapshot


PR_ALERTS = {"failing": "checks failing", "CHANGES_REQUESTED": "changes requested"}


def notices(sessions, prs):
    """What deserves a notification now: key -> (title, message). A key that
    was not there on the last pass is announced once."""
    found = {}
    for s in sessions:
        name = s["prompt"] or os.path.basename(s["cwd"])
        # kind, the notice (empty: none), and what makes it new when it changes
        for kind, reason, detail in (("wait", s["waiting"], s["waiting"]),
                                     ("overlap", "Same files as another chat" if s["overlap"] else "", tuple(sorted(s["overlap"]))),
                                     ("stalled", "Stalled" if s["stalled"] else "", ""),
                                     ("review", "Ready for review" if s["review"] else "", s["review"])):
            if reason:
                found[(s["tool"], s["id"], kind, detail)] = (f"{HARNESSES[s['tool']]}: {reason}", name)
    # Your pull requests: CI starts failing, or a reviewer asks for changes.
    for pr, _chats in prs or []:
        for state in (pr["checks"], pr["review"]):
            if state in PR_ALERTS:
                found[("pr", pr["repo"], pr["number"], state)] = (f"Pull request: {PR_ALERTS[state]}", f"{pr['repo']}#{pr['number']} {pr['title']}")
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
            sessions = [s for s in snapshot(refresh=True) if not s["archived"]]
            prs = _open_prs
            now = notices(sessions, prs)
            if seen is not None:
                if prs is not None and not had_prs:
                    seen |= {key for key in now if key[0] == "pr"}
                for key in now.keys() - seen:
                    notify(*now[key])
            seen, had_prs = set(now), prs is not None
        except Exception as error:  # keep watching whatever one pass hits
            print("watch:", error)
        time.sleep(interval)


def watch_prs(interval=30):
    """Keep your open pull requests fresh. Apart from the chat scan: a lookup
    can take seconds and must not hold the chats up."""
    global _open_prs
    while True:
        try:
            _open_prs = open_pull_requests([s for s in snapshot() if not s["archived"]])
        except Exception as error:
            print("prs:", error)
        time.sleep(interval)


def chat_version(s):
    """A digest of what a chat's page shows."""
    return hashlib.sha1(json.dumps([s["messages"], s["waiting"], s["active"], s["question"], s["archived"]], default=str).encode()).hexdigest()[:16]


def version():
    """A digest of what the page shows, so an open page reloads only when it changes."""
    shown = [(s["tool"], s["id"], s["prompt"], s["title"], s["updated"][:16], s["active"], s["waiting"], s["question"],
              s["review"], s["stalled"], s["children"], s["archived"], sorted(s["overlap"]),
              [(w["root"], w["branch"], w["dirty"], w["unpushed"]) for w in s["work"]],
              [(a["name"], a["task"], a["running"], int(a["at"] // 60)) for a in s["agents"]]) for s in snapshot()]
    prs = [(pr["repo"], pr["number"], pr["title"], pr["checks"], pr["review"], pr["draft"], pr["updated"], [c["id"] for c in chats])
           for pr, chats in _open_prs or []] if _open_prs is not None else None
    return hashlib.sha1(json.dumps([shown, prs], default=str).encode()).hexdigest()[:16]


def reload_on_change():
    """Restart this server when sessions.py or static/ changes, once the new
    code imports; until then the old code keeps serving."""
    def stamp():
        return {f: os.path.getmtime(f) for f in [os.path.abspath(__file__), *glob.glob(os.path.join(STATIC, "*"))]}
    last = stamp()
    while True:
        time.sleep(1)
        try:
            now = stamp()
        except OSError:  # a file mid-save
            continue
        if now == last:
            continue
        last = now
        check = subprocess.run([sys.executable, "-c", "import sessions"], cwd=os.path.dirname(STATIC), capture_output=True, text=True)
        if check.returncode:
            print("reload skipped:", (check.stderr.strip().splitlines() or ["?"])[-1], flush=True)
            continue
        print("code changed: restarting", flush=True)
        os.execv(sys.executable, [sys.executable, *sys.argv])


if __name__ == "__main__":
    threading.Thread(target=watch_for_waiting, daemon=True).start()
    threading.Thread(target=watch_prs, daemon=True).start()
    threading.Thread(target=reload_on_change, daemon=True).start()
    print(f"Agent sessions on http://127.0.0.1:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
