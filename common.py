"""Constants and small helpers every module of the page shares."""
import json
import os
from datetime import datetime, timezone



PORT = 7340


RECENT = 24 * 3600  # show chats with activity in the last day


STALE = 10 * 60  # an open turn with no writes for this long was interrupted, not running


HARNESSES = {"claude": "Claude Code", "codex": "Codex", "agy": "Antigravity"}


HOME = os.path.expanduser("~")


_cache = {}  # path -> (mtime, session)
FAILED = {}  # path -> (source, error): files whose latest read failed, for the page's health notice
PROBLEMS = {}  # source -> what fails there now (a database, GitHub), set and cleared by each try
SOURCES = {"parse_claude": "Claude Code", "parse_codex": "Codex", "_read_json": "Claude desktop app"}


def _cached(path, parse):
    mtime = os.path.getmtime(path)
    hit = _cache.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        session = parse(path)
        FAILED.pop(path, None)
    except Exception as error:  # a harness changed its format, or the file is cut short
        session = None
        name = getattr(getattr(parse, "func", parse), "__name__", "")
        FAILED[path] = (SOURCES.get(name, name), f"{type(error).__name__}: {error}")
    _cache[path] = (mtime, session)
    return session


def _lines(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        yield from f


def _epoch(stamp):
    """Seconds since 1970 for an ISO timestamp such as 2026-12-10T13:44:35.704Z, or None."""
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def _iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat() if isinstance(value, (int, float)) else value


IDLE = 60  # seconds without activity before a finished turn counts as finished


def _read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None
