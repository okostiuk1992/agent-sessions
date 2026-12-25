"""Constants and small helpers every module of the page shares."""
import json
import os
from datetime import datetime, timezone



PORT = 7340


HARNESSES = {"claude": "Claude Code", "codex": "Codex", "agy": "Antigravity"}


HOME = os.path.expanduser("~")


_cache = {}  # path -> (mtime, session)
FAILED = {}  # path -> (source, error): files whose latest read failed, for the page's health notice
PROBLEMS = {}  # source -> what fails there now (a database, GitHub), set and cleared by each try
READ = set()  # paths _cached read during the current scan; the health notice counts failures among these


def _cached(path, parse, source):
    """parse(path), kept until the file changes. A failure is recorded in FAILED
    under source (such as "Codex"), so the page warns instead of showing less."""
    READ.add(path)
    mtime = os.path.getmtime(path)
    hit = _cache.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        session = parse(path)
        FAILED.pop(path, None)
    except Exception as error:  # a harness changed its format, or the file is cut short
        session = None
        FAILED[path] = (source, f"{type(error).__name__}: {error}")
    _cache[path] = (mtime, session)
    return session


def _epoch(stamp):
    """Seconds since 1970 for an ISO timestamp such as 2026-12-10T13:44:35.704Z, or None."""
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def _iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat() if isinstance(value, (int, float)) else value


def _load_json(path):
    """A JSON file's contents; raises when it cannot be read, for _cached to record."""
    with open(path) as f:
        return json.load(f)


def read_switch(form, name):
    """Whether a switch of a posted form is on. form: field -> list of values. An empty value is off."""
    return bool((form.get(name) or [""])[0])


def _read_json(path):
    """One of this page's own files (settings, marks): its contents, or None
    when it does not exist (the defaults apply). One that exists but cannot
    be read is recorded in PROBLEMS, so a broken file does not pass for absent."""
    name = f"its file {os.path.basename(path)}"
    if not os.path.exists(path):
        PROBLEMS.pop(name, None)
        return None
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError) as error:
        PROBLEMS[name] = f"{type(error).__name__}: {error}"
        return None
    PROBLEMS.pop(name, None)
    return data
