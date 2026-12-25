"""Reading each harness's own files: Claude Code and Codex transcripts, Antigravity's summaries, the Claude desktop app's records."""
import functools
import glob
import html
import json
import re
import os
import shutil
import sqlite3
import tempfile
from datetime import datetime
from urllib.parse import unquote

from common import HOME, _cached, _epoch, _iso, _load_json


PR_URL = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)")


EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


PATCH_FILE = re.compile(r"^\*\*\* (?:Update|Add|Delete) File: (.+?)\s*$", re.M)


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


def _prompt_text(content):
    """Text of a Claude Code user message without the <system-reminder> blocks
    the app puts beside your words (in a forked chat, for example)."""
    if isinstance(content, list):
        content = [b for b in content if not (isinstance(b, dict) and str(b.get("text", "")).strip().startswith("<system-reminder>")
                                              and b["text"].strip().endswith("</system-reminder>"))]
    return _text(content)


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
        lines.append(q.get("question") or q.get("title", ""))  # request_user_input_async: title, options as plain text
        lines += [f"  • {o}" if isinstance(o, str) else f"  • {o.get('label', '')}" + (f": {o['description']}" if o.get("description") else "")
                  for o in q.get("options") or []]
    return "\n".join(lines)


def _last_paragraph(text):
    return next((p.strip() for p in reversed(text.split("\n\n")) if p.strip()), "")


# --- Claude Code: ~/.claude/projects/<project>/<session>.jsonl -------------
def _new_session(tool, path, sid=""):
    return {"tool": tool, "id": sid, "cwd": "", "models": [], "messages": [], "pending": {}, "done": set(), "turn_open": False,
            "prs": set(), "edited": {}, "asked": {}, "tokens": {}, "review_calls": [], "background": {}, "ask": "", "approval": "",
            "app_request": None, "parent": "", "agent": "", "task": "", "review_run": "", "started": None, "updated": _iso(os.path.getmtime(path))}


def _add_tokens(s, stamp, total, cached):
    """Count tokens on the local day they were used: day -> [total, cached input]."""
    at = _epoch(stamp)
    if at and total:
        day = s["tokens"].setdefault(datetime.fromtimestamp(at).strftime("%Y-%m-%d"), [0, 0])
        day[0] += total
        day[1] += cached or 0


_PATH = r"""['"]?([~\w./@+-]+\.\w+|[~\w./@+-]*/[\w.@+-]+)['"]?"""
_PY_PATH = re.compile(r"""(\w+)\s*=\s*Path\(\s*['"]([^'"]+)['"]\s*\)""")
_PY_WRITE = re.compile(r"""Path\(\s*['"]([^'"]+)['"]\s*\)\.write_(?:text|bytes)\(""")
_REDIRECT = re.compile(r"(?<![\d&<>=-])>>?\s*" + _PATH)  # not 2>, &>, =>, ->
_TEE = re.compile(r"\btee\s+(?:-a\s+)?" + _PATH)
_SED = re.compile(r"\bsed\s+(?:-[a-zA-Z]*\s+)*-i\b[^\n;&|]*?\s" + _PATH + r"\s*(?:$|[;&|\n])", re.M)


def shell_writes(command, cwd):
    """Files a shell command (or a script it runs) writes, as far as its text
    shows: Python Path.write_text/bytes, sed -i, > and >> redirections, tee.
    Relative paths count from a leading "cd dir &&", else from cwd."""
    if not isinstance(command, str) or not command:
        return set()
    lead = re.match(r"\s*cd\s+(['\"]?)([^'\"\s&;]+)\1\s*&&", command)
    base = os.path.expanduser(lead.group(2)) if lead else cwd or HOME
    # Most commands write nothing: a plain search first, as these patterns are slow over long scripts.
    names = set(_TEE.findall(command)) if "tee" in command else set()
    if "sed" in command:
        names |= set(_SED.findall(command))
    names |= {m for m in _REDIRECT.findall(command) if not m.startswith("/dev/")}
    if ".write_" in command:
        names |= set(_PY_WRITE.findall(command))
        variables = dict(_PY_PATH.findall(command))
        names |= {variables[v] for v in re.findall(r"(\w+)\.write_(?:text|bytes)\(", command) if v in variables}
    return {os.path.normpath(os.path.join(base, os.path.expanduser(n))) for n in names if "$" not in n and "*" not in n}


# codex exec / agy run as a command: at a line start or after && || ; | $(, maybe after VAR=… or timeout N.
REVIEW_CALL = re.compile(r"(?m)(?:^|&&|\|\||;|\||\$\()\s*(?:\w+=\S*\s+)*(?:timeout\s+\S+\s+)?(?:codex\s+exec|agy)\b")
TASK_CALL = re.compile(r"<tool-use-id>([^<]+)</tool-use-id>")  # in Claude Code's <task-notification> for a background command
ENTITY = re.compile(r"&#(x[0-9a-fA-F]+|\d+);")


def _plain(text):
    """Your text with numeric character references (&#x20;, from some pastes) turned back into characters."""
    return ENTITY.sub(lambda m: html.unescape(m[0]), text)


TOOL_ARGS = ("command", "cmd", "file_path", "path", "pattern", "query", "url", "description", "prompt")


def tool_line(name, args):
    """A tool call in one line: its name and its main argument."""
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return f"{name} {args}"[:300]
    args = args if isinstance(args, dict) else {}
    main = next((args[k] for k in TOOL_ARGS if args.get(k)), "")
    main = " ".join(main) if isinstance(main, list) else str(main)
    return f"{name} {main}".strip()[:300]


def parse_claude(path, sidechain=False):
    s = _new_session("claude", path, os.path.basename(path)[:-6])
    counted = set()
    tasks = {}  # background command's task id -> its tool call
    for line in _lines(path):
        s["prs"].update(PR_URL.findall(line))
        try:
            d = json.loads(line)
        except ValueError:
            continue
        queued = d.get("attachment")
        if d.get("type") == "attachment" and isinstance(queued, dict) and queued.get("type") == "queued_command":
            # What reached the agent while it worked (your prompt, a task notification) has no "user" line of its own.
            d = {**d, "type": "user", "isMeta": queued.get("isMeta"), "message": {"content": queued.get("prompt")}}
        result = d.get("toolUseResult")
        cwd = d.get("cwd")
        if isinstance(cwd, str) and os.path.isabs(cwd) and "\0" not in cwd:
            s["cwd"] = cwd
            if sidechain or not d.get("isSidechain"):
                s.setdefault("launch_cwd", cwd)
        if d.get("isSidechain") and not sidechain:
            continue
        if d.get("type") in ("user", "assistant") and d.get("timestamp"):
            s["last"] = max(s.get("last", ""), d["timestamp"])
        m = d.get("message") or {}
        # Only the chat's own lines: an api-request-blob line repeats a tool call, without a time.
        spoken = d.get("type") in ("user", "assistant") and isinstance(m.get("content"), list)
        for block in m["content"] if spoken else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                s["pending"][block.get("id")] = block.get("name", "")
                if sidechain:  # a sub-agent's page shows what it did, call by call
                    s["messages"].append(("tool", tool_line(block.get("name", ""), block.get("input")), d.get("timestamp", "")))
                if block.get("name") in QUESTION_TOOLS:
                    s["asked"][block.get("id")] = question_text(block.get("input"))
                path = (block.get("input") or {}).get("file_path") or (block.get("input") or {}).get("notebook_path")
                if block.get("name", "").endswith("wrap_up"):
                    # The desktop app's end-of-turn box; its "ask" is a question waiting for your answer.
                    s["ask"] = ((block.get("input") or {}).get("ask") or "").strip()
                if block.get("name") in EDIT_TOOLS and isinstance(path, str):
                    s["edited"][path] = (_epoch(d.get("timestamp")) or 0, d.get("gitBranch") or "", d.get("cwd") or "")
                if block.get("name") == "Bash" and REVIEW_CALL.search((block.get("input") or {}).get("command") or ""):
                    # A review by another harness (codex exec, agy -p): its run is listed under this chat.
                    s["review_calls"].append((_epoch(d.get("timestamp")) or 0, block["input"]["command"]))
                if block.get("name") == "Bash" and (block.get("input") or {}).get("run_in_background"):
                    s["background"][block.get("id")] = _epoch(d.get("timestamp")) or 0  # running until a task notification names this call
                if block.get("name") == "TaskStop":  # a stopped command sends no notification
                    s["background"].pop(tasks.get((block.get("input") or {}).get("task_id")), None)
                if block.get("name") == "Bash":  # files a command writes, as far as its text shows
                    for written in shell_writes((block.get("input") or {}).get("command"), d.get("cwd") or s["cwd"]):
                        s["edited"][written] = (_epoch(d.get("timestamp")) or 0, d.get("gitBranch") or "", d.get("cwd") or "")
            elif block.get("type") == "tool_result":
                s["done"].add(block.get("tool_use_id"))
                if isinstance(result, dict) and isinstance(result.get("backgroundTaskId"), str):
                    tasks[result["backgroundTaskId"]] = block.get("tool_use_id")
                s["turn_open"] = True  # the agent goes on with the result
        if d.get("type") == "user" and "<task-notification>" in _text(m.get("content")):  # a background command ended
            for call in TASK_CALL.findall(_text(m.get("content"))):
                s["background"].pop(call, None)
        if d.get("type") == "user" and _is_prompt(_prompt_text(m.get("content"))):
            # Text the app adds as if you wrote it (hook feedback, skills, other sessions' messages, summaries) is a note.
            role = "note" if d.get("isMeta") or d.get("isCompactSummary") else "user"
            s["messages"].append((role, _plain(_prompt_text(m["content"])), d.get("timestamp", "")))
            s["ask"] = ""  # you answered
            s["turn_open"] = True
        elif d.get("type") == "assistant":
            usage = m.get("usage") or {}
            if usage and m.get("id") not in counted:  # a long message repeats its usage on each of its lines
                counted.add(m.get("id"))
                cached = usage.get("cache_read_input_tokens") or 0
                _add_tokens(s, d.get("timestamp"), (usage.get("input_tokens") or 0) + (usage.get("cache_creation_input_tokens") or 0)
                            + cached + (usage.get("output_tokens") or 0), cached)
            if m.get("stop_reason"):
                s["turn_open"] = m["stop_reason"] != "end_turn"
            if m.get("model") and not m["model"].startswith("<") and m["model"] not in s["models"]:
                s["models"].append(m["model"])
            if _text(m.get("content")).strip():
                s["messages"].append(("assistant", _text(m["content"]), d.get("timestamp", "")))
    s["pending"] = _unfinished(s)
    return s


# --- Codex: ~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl -------------------
SPAWNED = "You are now a newly spawned child agent"


GET_APP = re.compile(r"""\bcua\.getApp\(\s*(?:['"]([^'"]+)['"])?""")


def app_request(args):
    """What a Codex computer-use script that opens an app asks for, or "" for any other script."""
    app = GET_APP.search(str(args.get("code") or ""))
    return "\n".join(filter(None, [f"Let Codex use {app[1] or 'an app'}?", str(args.get("title") or "")])) if app else ""


def parse_codex(path):
    s = _new_session("codex", path)
    app_calls = {}  # computer-use calls that open an app: call id -> (time, what it asks)
    open_asks = set()  # request_user_input_async calls: answered by a later user message, not by their result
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
            if s["id"]:
                continue  # a sub-agent's file also holds its parent's, copied: the first is its own
            if p.get("parent_thread_id"):
                if p.get("thread_source") != "subagent":
                    return None  # an automatic check, such as a guardian review of an approval
                # A sub-agent the chat spawned: listed under it. Its history starts as a copy of the parent's.
                s["parent"] = p["parent_thread_id"]
                s["agent"] = " · ".join(filter(None, [p.get("agent_nickname"), p.get("agent_role")]))
                s["task"] = os.path.basename(p.get("agent_path") or "").replace("_", " ")
                s["copied"], s["start"] = True, p.get("subagent_history_start_ordinal")
            s["id"], s["cwd"] = p.get("id", ""), p.get("cwd", "")
            if p.get("originator") == "codex_exec":  # a one-shot codex exec run, such as a review another chat asked for
                s["review_run"], s["started"] = "codex", _epoch(p.get("timestamp"))
            s["branch"] = (p.get("git") or {}).get("branch") or ""
        elif d.get("type") == "turn_context":
            s["cwd"] = p.get("cwd") or s["cwd"]
            if p.get("model") and p["model"] not in s["models"]:
                s["models"].append(p["model"])
        elif d.get("type") == "event_msg" and p.get("type") == "token_count" and not s.get("copied"):
            usage = (p.get("info") or {}).get("last_token_usage") or {}
            _add_tokens(s, d.get("timestamp"), usage.get("total_tokens"), usage.get("cached_input_tokens"))
        elif d.get("type") == "event_msg" and p.get("type") in ("task_started", "task_complete", "turn_aborted"):
            s["turn_open"] = p["type"] == "task_started"
        elif d.get("type") == "response_item" and p.get("type") in ("function_call", "custom_tool_call"):
            s["pending"][p.get("call_id")] = p.get("name", "")
            if s.get("parent") and not s.get("copied"):  # a sub-agent's page shows what it did, call by call
                s["messages"].append(("tool", tool_line(p.get("name", ""), p.get("arguments") or p.get("input")), d.get("timestamp", "")))
            if p.get("name") in QUESTION_TOOLS:
                s["asked"][p.get("call_id")] = question_text(p.get("arguments") or p.get("input"))
            if p.get("name") == ASYNC_QUESTION:
                open_asks.add(p.get("call_id"))
            code = p.get("input") or p.get("arguments") or ""
            try:  # exec_command passes JSON arguments; exec passes a script with the commands in it
                args = json.loads(code) if p.get("arguments") else {}
            except ValueError:
                args = {}
            if p.get("name") == "js" and isinstance(args, dict) and (request := app_request(args)):
                app_calls[p.get("call_id")] = (_epoch(d.get("timestamp")) or 0, request)
            command = (args.get("cmd") or args.get("command") or "") if isinstance(args, dict) else ""
            command = " ".join(command) if isinstance(command, list) else command
            for written in shell_writes(command or code, (args.get("workdir") if isinstance(args, dict) else "") or s["cwd"]):
                s["edited"][written] = (_epoch(d.get("timestamp")) or 0, s.get("branch", ""), s["cwd"])
            if "File: " in code:
                for f in PATCH_FILE.findall(code):
                    if "${" not in f:
                        s["edited"][f] = (_epoch(d.get("timestamp")) or 0, s.get("branch", ""), s["cwd"])
        elif d.get("type") == "response_item" and p.get("type") in ("function_call_output", "custom_tool_call_output"):
            if p.get("call_id") not in open_asks:  # an async question's result only says it was shown
                s["done"].add(p.get("call_id"))
        elif d.get("type") == "response_item" and p.get("type") == "message" and p.get("role") in ("user", "assistant", "developer"):
            text = _text(p.get("content"))
            text = _plain(text) if p["role"] == "user" else text
            if p["role"] == "user":  # your reply names the question's call; a new prompt leaves it behind
                answered = {call for call in open_asks if call in text or _is_prompt(text)}
                s["done"] |= answered
                open_asks -= answered
            if s.get("copied"):  # a sub-agent: the parent's history comes first, up to the note that spawns it
                if text.startswith(SPAWNED):
                    s["copied"], s["task_next"] = False, True
                    continue
                if s["start"] is None or (d.get("ordinal") or 0) < s["start"]:
                    continue
                s["copied"] = False
            if p["role"] == "developer":
                if s.pop("task_next", False):  # the task the sub-agent was given
                    s["messages"].append(("user", text, d.get("timestamp", "")))
                continue
            if p["role"] == "assistant" or _is_prompt(text):
                s["messages"].append((p["role"], text, d.get("timestamp", "")))
    if s["turn_open"]:
        s["app_request"] = next((request for call, request in app_calls.items() if call not in s["done"]), None)
    s["pending"] = _unfinished(s)
    if not s["id"]:
        raise ValueError("no session_meta with an id")  # every Codex file starts with one: the format changed
    return s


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


def _created(raw):
    """When an Antigravity conversation started: its summary's field 7.1, in seconds, or None."""
    try:
        when = next((v for n, v in _pb(raw or b"") if n == 7 and isinstance(v, bytes)), b"")
        return next((v for n, v in _pb(when) if n == 1 and isinstance(v, int)), None)
    except (IndexError, ValueError):
        return None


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
                          "pending": [], "mtime": stamp, "question": "", "ask": "", "tokens": {}, "review_calls": [], "background": {},
                          "turn_open": status == "CASCADE_RUN_STATUS_RUNNING" or bool(busy), "prs": set(), "edited": {},
                          "approval": approval_request(raw), "app_request": None, "parent": "", "agent": "", "task": "", "review_run": "", "started": None}
            found[cid]["created"] = _created(raw)
            if depth:  # a sub-agent the chat started: listed under it
                found[cid].update(parent=parent, agent=agent or "sub-agent", task=title or preview or "")
    for cid in headless & found.keys():
        found[cid]["review_run"] = "agy"  # listed under the chat that started it, if one did
        found[cid]["started"] = found[cid].pop("created", None)
    return list(found.values())


# Calls that wait on another agent, not on you.
AGENT_TOOLS = {"Agent", "Task", "SendMessage", "spawn_agent", "wait", "wait_agent", "send_input", "close_agent", "resume_agent"}


ASYNC_QUESTION = "request_user_input_async"  # Codex: the agent asks and works on until you reply
QUESTION_TOOLS = {"AskUserQuestion", "ExitPlanMode", "request_user_input", ASYNC_QUESTION}


def claude_agents(s):
    """A Claude Code chat's sub-agents, from the .meta.json the CLI writes
    beside each one's transcript under <session>/subagents: name, task,
    whether it finished, and when its transcript last changed."""
    agents = []
    for meta_path in glob.glob(os.path.join(s["path"][:-len(".jsonl")], "subagents", "*.meta.json")):
        meta = _cached(meta_path, _load_json, "Claude Code") or {}  # unreadable: recorded, and listed without its name and task
        log = meta_path[:-len(".meta.json")] + ".jsonl"
        child_id = os.path.basename(log)[len("agent-"):-len(".jsonl")]
        if not os.path.exists(log):
            log = ""
        at = os.path.getmtime(log or meta_path)
        child = _cached(log, functools.partial(parse_claude, sidechain=True), "Claude Code") if log else None
        agents.append({"name": meta.get("agentType") or "agent", "task": meta.get("description") or "",
                       "finished": meta.get("finished") is True, "at": at,
                       "id": child_id, "log": log,
                       "session": child, "tokens": child["tokens"] if child else {}})
    return agents


def desktop_records():
    """The Claude desktop app's record of each Claude Code chat it ran, by CLI session id."""
    records = {}
    pattern = os.path.join(HOME, "Library/Application Support/Claude/claude-code-sessions/*/*/local_*.json")
    for path in sorted(glob.glob(pattern), key=os.path.getmtime):
        record = _cached(path, _load_json, "Claude desktop app")
        if record:
            for key in (record.get("cliSessionId"), record.get("lastAssistantCliSessionId")):
                if key:
                    records[key] = record
    return records


def claude_desktop_id(cli_session_id):
    """The Claude desktop app's local_ id for a Claude Code session it ran, or None."""
    return (desktop_records().get(cli_session_id) or {}).get("sessionId")
