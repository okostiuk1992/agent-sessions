"""Git: what each chat left uncommitted or unpushed, files two chats both edited, worktrees and GitHub remotes."""
import functools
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
