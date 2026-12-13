"""Read the optional MemConstruct feed through a private local socket."""
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import time

from common import PROBLEMS
from repos import main_repo, repository_root, repository_digest

PROTOCOL = 2
LIMIT = 2_000_000
_feed = (0, {}, {})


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
    if "sessions" in request:
        request["project_version"] = 3
    data = json.dumps(dict(request, version=PROTOCOL)).encode()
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
    if not isinstance(result, dict) or result.get("version") != PROTOCOL:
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
            if not child:
                continue
            folder = memory_folder(child) or cwd
            if folder not in digests:
                digests[folder] = repository_digest(folder)
            if parent and digests[folder] != digests[cwd]:
                parent["tokens"] -= agent["tokens_today"]
            if digests[folder]:
                tool = child["tool"]
                row = {"project": digests[folder], "key": tool + ":" + agent["id"],
                       "parent": session["tool"] + ":" + session["id"],
                       "status": "active" if agent["running"] else "idle"}
                if digests[folder] != digests[cwd]:
                    row["tokens"] = agent["tokens_today"]
                rows.append(row)
    return rows


def bind_actions(project, path):
    """Keep browser keys specific to the UI that returned each route."""
    routes = {}

    def bind(item, name):
        key = item[name]
        if not isinstance(key, str) or len(key) != 64:
            raise ValueError("Invalid memory link.")
        token = hashlib.sha256(os.fsencode(path) + key.encode()).hexdigest()
        routes[token] = (path, key)
        item[name] = token

    bind(project, "overview")
    bind(project, "sharing")
    for task in project["links"]:
        bind(project["links"], task)
    for item in project["attention"]:
        bind(item, "link")
    for group in ("related", "review"):
        for items in project[group].values():
            for item in items:
                bind(item, "link")
    return routes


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
                folders[child["tool"] + ":" + agent["id"]] = memory_folder(child) or memory_folder(s)
    expected = {}
    for row in rows:
        expected.setdefault(row["project"], set()).add(row["key"])
    merged, routes = {}, {}
    # Poll every UI. The newest valid reply wins for each repository.
    for path in paths:
        try:
            projects = exchange(path, sessions=rows).get("projects")
        except (OSError, ValueError, RecursionError):
            continue
        if not isinstance(projects, dict):
            continue
        for digest, project in projects.items():
            if (digest in merged or digest not in expected or not isinstance(project, dict)
                    or not isinstance(project.get("sessions"), dict)
                    or set(project["sessions"]) != expected[digest]):
                continue
            try:
                bound = bind_actions(project, path)
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
            key = next(iter(project["sessions"]))
            project["label"] = main_repo(folders[key])
            merged[digest] = project
            routes.update(bound)
    _feed = (time.monotonic() + 35, routes, merged)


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
    expires, routes, _ = _feed
    if expires <= time.monotonic() or not isinstance(key, str) or key not in routes:
        return False
    path, target = routes[key]
    if path not in endpoints():
        return False
    try:
        return exchange(path, open=target).get("opened") is True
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
