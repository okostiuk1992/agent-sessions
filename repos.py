"""Git: what each chat left uncommitted or unpushed, files two chats both edited, worktrees and GitHub remotes."""
import functools
from datetime import datetime
import re
import os
import subprocess
import time

from common import HOME


GIT_TTL = 60  # seconds to keep a repository's git status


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
        commits = _git(root, *log, "--format=%H %ct", "--name-only") or ""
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
        state = {"root": root, "dirty": dirty, "unpushed": unpushed, "committed": committed, "commits": len(hashes), "branch": branch}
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
    remotes = _git(folder, "remote", "-v") if os.path.isdir(folder) else None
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
    email = (_git(folder, "config", "user.email") or "").strip() if os.path.isdir(folder) else ""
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
    for block in (_git(main, "worktree", "list", "--porcelain") or "").split("\n\n"):
        fields = dict((line.split(" ", 1) + [""])[:2] for line in block.splitlines() if line)
        path = fields.get("worktree", "")
        if not path or os.path.realpath(path) == os.path.realpath(main):
            continue
        entry = {"path": path, "branch": fields.get("branch", "").removeprefix("refs/heads/") or "(detached)",
                 "missing": not os.path.isdir(path) or "prunable" in fields, "dirty": 0, "unpushed": 0, "at": 0}
        if not entry["missing"]:
            entry["dirty"] = len([e for e in (_git(path, "status", "--porcelain", "-z") or "").split("\0") if e])
            entry["unpushed"] = len((_git(path, "log", "HEAD", "--not", "--remotes", "--format=%h") or "").split())
            entry["at"] = int((_git(path, "log", "-1", "--format=%ct") or "0").strip() or 0)
        found.append(entry)
    _worktrees[main] = (time.time(), found)
    return found
