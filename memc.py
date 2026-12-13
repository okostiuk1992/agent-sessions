"""Read the optional MemConstruct feed through a private local socket."""
import json
import os
from pathlib import Path
import socket
import stat
import time

from common import PROBLEMS
from repos import main_repo, repository_root, repository_digest

LIMIT = 2_000_000
_feed = (0, None, {})


def endpoints():
    folder = Path.home() / ".memconstruct-links"
    if os.getenv("MEMC_SESSION_LINK") == "0":
        return []
    try:
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            return []
        found = []
        for path in folder.glob("mc-*.sock"):
            info = path.lstat()
            if stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077:
                found.append((info.st_mtime, path))
        return [path for _, path in sorted(found, reverse=True)]
    except OSError:
        return []


def exchange(path, **request):
    data = json.dumps(dict(request, version=1)).encode()
    if len(data) > LIMIT:
        raise ValueError("Too many sessions.")
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(4)
        client.connect(str(path))
        client.sendall(data + b"\n")
        with client.makefile("rb") as stream:
            line = stream.readline(LIMIT + 1)
    if len(line) > LIMIT or not line.endswith(b"\n"):
        raise ValueError("Incomplete response.")
    result = json.loads(line)
    if not isinstance(result, dict) or result.get("version") != 1:
        raise ValueError("Unknown version.")
    return result


def memory_folder(session):
    return session.get("launch_cwd") or session["cwd"]


def overlaps(session, roots=None):
    if not session.get("overlap"):
        return []
    if roots is None:
        roots = {}

    def owner(folder):
        if folder not in roots:
            roots[folder] = repository_root(folder)
        return roots[folder]

    root = owner(memory_folder(session))
    if not root:
        return []
    paths = set()
    for item in session["overlap"].values():
        for name in item["files"]:
            folder, filename = os.path.split(os.path.expanduser(name))
            full = os.path.join(os.path.realpath(folder), filename)
            if filename in ("", ".", "..") or not full.startswith(root + os.sep):
                continue
            relative = os.path.relpath(full, root)
            if len(relative) <= 512 and owner(os.path.dirname(full)) == root:
                paths.add(relative)
    return sorted(paths)[:30]


def metadata(sessions):
    roots = {}
    digests = {}
    rows = []
    for session in sessions:
        cwd = memory_folder(session)
        if cwd not in digests:
            digests[cwd] = repository_digest(cwd)
        parent = None
        if digests[cwd]:
            parent = {"project": digests[cwd], "key": session["tool"] + ":" + session["id"],
                         "tokens": session.get("tokens_today", [0])[0],
                         "files": overlaps(session, roots), "status": "archived" if session.get("archived") else session["status"]}
            rows.append(parent)
        for agent in session.get("agents", []):
            child = agent["session"]
            if not child and not agent["log"]:
                continue
            folder = memory_folder(child) if child else cwd
            if folder not in digests:
                digests[folder] = repository_digest(folder)
            if digests[folder]:
                tool = child["tool"] if child else session["tool"]
                row = {"project": digests[folder], "key": tool + ":" + agent["id"],
                       "parent": session["tool"] + ":" + session["id"],
                       "status": "active" if agent["running"] else "idle"}
                if digests[folder] != digests[cwd]:
                    row["tokens"] = agent["tokens_today"]
                    if parent:
                        parent["tokens"] -= row["tokens"]
                rows.append(row)
    return rows


def refresh(snapshot):
    global _feed
    paths = endpoints()
    sessions = snapshot() if paths else []
    rows = metadata(sessions)
    folders = {s["tool"] + ":" + s["id"]: memory_folder(s) for s in sessions}
    for s in sessions:
        for agent in s.get("agents", []):
            child = agent["session"]
            if child:
                folders[child["tool"] + ":" + agent["id"]] = memory_folder(child)
    expected = {}
    for row in rows:
        expected.setdefault(row["project"], set()).add(row["key"])
    for path in paths:
        try:
            projects = exchange(path, sessions=rows).get("projects")
            if isinstance(projects, dict):
                for digest, project in projects.items():
                    if (digest not in expected or not isinstance(project, dict)
                            or not isinstance(project.get("sessions"), dict)
                            or set(project["sessions"]) != expected[digest]):
                        raise ValueError("The session list changed.")
                    key = next(iter(project["sessions"]))
                    project["label"] = main_repo(folders[key])
                _feed = (time.monotonic() + 35, path, projects)
                return
        except (OSError, ValueError, RecursionError):
            continue
    _feed = (0, None, {})


def projects():
    expires, _, data = _feed
    return data if expires > time.monotonic() else {}


def watch(snapshot):
    while True:
        try:
            refresh(snapshot)
        except Exception as exc:
            # One failed scan must not end the watcher. Keep session content out of logs.
            message = f"Cannot refresh MemConstruct ({type(exc).__name__}). Retrying."
            PROBLEMS["MemConstruct"] = message
            print(message, flush=True)
        else:
            PROBLEMS.pop("MemConstruct", None)
        time.sleep(12)


def open_target(key):
    expires, path, _ = _feed
    if not isinstance(key, str) or len(key) != 64 or expires <= time.monotonic() or path not in endpoints():
        return False
    try:
        return exchange(path, open=key).get("opened") is True
    except (OSError, ValueError, RecursionError):
        return False

def redeem(ticket):
    """Only a MemConstruct socket owned by this account can accept a browser ticket."""
    if len(ticket) != 64:
        return False
    for path in endpoints():
        try:
            if exchange(path, redeem=ticket).get("accepted") is True:
                return True
        except (ValueError, OSError, RecursionError):
            continue
    return False
