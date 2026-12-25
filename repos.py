"""Git: what each chat left uncommitted or unpushed, files two chats both edited, worktrees and GitHub remotes."""
import functools
import hashlib
from datetime import datetime
import re
import os
import subprocess
import threading
import time

from common import HOME


GIT_TTL = 60  # seconds to keep a repository's git status, and which repository a folder is in


_roots = {}  # folder -> (fetched_at, its repository's root or None)


# --- Unpushed work --------------------------------------------------------
_git_cache = {}  # repository root -> (fetched_at, state)
_reading = threading.Lock()  # one thread reads git at a time; the others then find its result


GIT_FAILURES = {}  # (folder, command) -> (when, error): git commands that failed, for the health notice


def _git(cwd, *args, expected=False):
    """git's output, or None when it fails. expected: a failure is an answer
    (not a repository, no upstream, no email set), not a problem to record."""
    key = (cwd, " ".join(args[:2]))
    try:
        result = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=10)
    except subprocess.TimeoutExpired:
        GIT_FAILURES[key] = (time.time(), f"git {args[0]} timed out in {cwd}")
        return None
    if result.returncode == 0:
        GIT_FAILURES.pop(key, None)
        return result.stdout
    if not expected:
        GIT_FAILURES[key] = (time.time(), f"git {args[0]} in {cwd}: {(result.stderr.strip().splitlines() or ['?'])[-1]}")
    return None


def repository_root(cwd):
    """Resolve the owning worktree without reading its changes or commit history."""
    if not cwd or not os.path.isdir(cwd):
        return None
    root = _git(cwd, "rev-parse", "--show-toplevel", expected=True)
    return root.rstrip("\n") if root else None


def _cached_state(cwd):
    """Whether what is kept about cwd is fresh, and its repository's state (None: not in one)."""
    at, root = _roots.get(cwd, (0, None))
    state = None
    if root:
        read_at, state = _git_cache.get(root, (0, None))
        at = min(at, read_at)
    return time.time() - at < GIT_TTL, state


def repo_state(cwd):
    """For the git repository holding cwd: its root, the files with uncommitted
    changes, and the files changed by commits that are not pushed. Folders of
    one repository share one read."""
    fresh, state = _cached_state(cwd)
    if fresh:
        return state
    with _reading:
        fresh, state = _cached_state(cwd)  # another thread may have read it meanwhile
        if fresh:
            return state
        root = repository_root(cwd)  # also before a new status: the repository may be gone
        _roots[cwd] = (time.time(), root)
        fresh, state = _cached_state(cwd)  # another folder may have read this repository
        if not fresh:
            state = _read_state(root)
            _git_cache[root] = (time.time(), state)
        return state


def _read_state(root):
    status = _git(root, "status", "--porcelain", "-z", "--untracked-files=all") or ""
    dirty = set()
    entries = iter(status.split("\0"))
    for entry in entries:
        if len(entry) <= 3:
            continue
        dirty.add(entry[3:])
        if "R" in entry[:2] or "C" in entry[:2]:
            next(entries, None)  # Git gives the source path after the destination.
    # Unpushed: commits on this branch missing from its upstream, or from every remote branch when it has none.
    upstream = _git(root, "rev-parse", "--abbrev-ref", "@{u}", expected=True)
    log = ["log", "@{u}..HEAD"] if upstream else ["log", "HEAD", "--not", "--remotes"]
    commits = _git(root, *log, "--format=%H %ct", "--name-only", expected=not upstream) or ""  # no upstream may mean no commits yet
    # Newest commit first: a file's first sighting is its latest unpushed commit, whose time is kept.
    hashes, committed, at = [], {}, 0
    for line in filter(None, commits.splitlines()):
        if re.fullmatch(r"[0-9a-f]{40} \d+", line):
            hashes.append(line)
            at = int(line.split()[1])
        else:
            committed.setdefault(line, at)
    unpushed = set(committed)
    branch = (_git(root, "branch", "--show-current") or "").strip()
    return {"root": root, "dirty": dirty, "unpushed": unpushed, "committed": committed, "commits": len(hashes), "branch": branch}


@functools.cache
def main_repo(root):
    """A repository's folder, shortened; a git worktree belongs to the repository it was made from."""
    common = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common and common.strip().endswith("/.git"):
        root = os.path.dirname(common.strip())
    return root.replace(HOME, "~")


REMOTE_REPO = re.compile(r"github\.com[^:/\s]*[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?\s")


@functools.cache
def github_repos(project):
    """The GitHub repositories ("owner/repo", lowercased) a project's git
    remotes point at. SSH host aliases such as github.com-work count."""
    folder = os.path.expanduser(project)
    remotes = _git(folder, "remote", "-v") if repository_root(folder) else None  # a chat's folder need not be a repository
    return {m.lower() for m in REMOTE_REPO.findall(remotes or "")}


_commits = {}  # repository folder -> (fetched_at, day, commits)


def commits_today(folder):
    """Your commits made today (local date) in the repository at folder, on
    any branch, merges and stashes left out, newest first: [{hash, at,
    subject, pushed}]. Pushed: on some remote branch."""
    day = datetime.now().strftime("%Y-%m-%d")
    hit = _commits.get(folder)
    if hit and hit[1] == day and time.time() - hit[0] < GIT_TTL:
        return hit[2]
    commits = []
    email = (_git(folder, "config", "user.email", expected=True) or "").strip() if repository_root(folder) else ""  # git config finds the global email outside a repository too
    if email:
        log = _git(folder, "log", "--exclude=refs/stash", "--all", "--no-merges", f"--since={day}T00:00:00",
                   f"--author={email}", "--format=%h%x09%ct%x09%s") or ""
        local = set((_git(folder, "log", "--exclude=refs/stash", "--all", "--not", "--remotes", "--format=%h") or "").split())
        for line in log.splitlines():
            short, at, subject = line.split("\t", 2)
            commits.append({"hash": short, "at": int(at), "subject": subject, "pushed": short not in local})
    _commits[folder] = (time.time(), day, commits)
    return commits


_worktrees = {}  # main repository folder -> (fetched_at, worktrees)


def worktrees(main):
    """The extra git worktrees of the repository at main (main's own folder
    left out): [{path, branch, missing, dirty, unpushed, at}]. dirty and
    unpushed count uncommitted files and commits on no remote branch; at is
    the last commit's time. missing: the folder is gone (git worktree prune)."""
    hit = _worktrees.get(main)
    if hit and time.time() - hit[0] < GIT_TTL:
        return hit[1]
    found = []
    listing = _git(main, "worktree", "list", "--porcelain") if repository_root(main) else ""  # a chat's folder need not be a repository
    for block in (listing or "").split("\n\n"):
        fields = dict((line.split(" ", 1) + [""])[:2] for line in block.splitlines() if line)
        path = fields.get("worktree", "")
        if not path or os.path.realpath(path) == os.path.realpath(main):
            continue
        entry = {"path": path, "branch": fields.get("branch", "").removeprefix("refs/heads/") or "(detached)",
                 "missing": not os.path.isdir(path) or "prunable" in fields, "dirty": 0, "unpushed": 0, "at": 0}
        if not entry["missing"]:
            entry["dirty"] = len([e for e in (_git(path, "status", "--porcelain", "-z") or "").split("\0") if e])
            entry["unpushed"] = len((_git(path, "log", "HEAD", "--not", "--remotes", "--format=%h") or "").split())
            entry["at"] = int((_git(path, "log", "-1", "--format=%ct", expected=True) or "0").strip() or 0)  # none: no commits yet
        found.append(entry)
    _worktrees[main] = (time.time(), found)
    return found

def repository_digest(cwd):
    """Linked worktrees share the Git common directory."""
    if not cwd or not os.path.isdir(cwd):
        return None
    common = _git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir", expected=True)
    if common:
        return hashlib.sha256(os.fsencode(os.path.realpath(common.rstrip("\n")))).hexdigest()
