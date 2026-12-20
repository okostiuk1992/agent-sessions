"""Your pull requests on GitHub, through the gh CLI and each of your accounts."""
import json
from datetime import datetime
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

from common import HOME, PROBLEMS


PR_TTL = 120  # seconds to keep a pull request's status before asking GitHub again


# --- Pull requests --------------------------------------------------------
def _gh_run(args, **kwargs):
    """Run gh from the home folder: inside a repository gh takes its host from
    the git remote, and an SSH host alias there breaks every call."""
    return subprocess.run(args, capture_output=True, text=True, cwd=HOME, **kwargs)


def _gh_accounts():
    """Your GitHub accounts and their tokens, from the gh CLI."""
    global _accounts_incomplete
    # JSON, because the plain output leaves names out when not run in a terminal.
    status = _gh_run(["gh", "auth", "status", "--json", "hosts"])
    try:
        entries = json.loads(status.stdout)["hosts"]["github.com"]
        logins = [a["login"] for a in entries if a.get("state") == "success"]
    except (ValueError, KeyError, TypeError):
        entries, logins = [], []
    accounts = {}
    for login in dict.fromkeys(logins):
        token = _gh_run(["gh", "auth", "token", "-u", login]).stdout.strip()
        if token:
            accounts[login] = token
    _accounts_incomplete = len(logins) < len(entries) or len(accounts) < len(set(logins))
    return accounts


_accounts = None
_accounts_incomplete = False


_pr_cache = {}  # (repo, number) -> (fetched_at, pr or None)


PR_FIELDS = "url,title,state,isDraft,author,updatedAt,headRefName,statusCheckRollup,reviewDecision"


FAILED = {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"}


def reset_github_cache():
    """Discard cached accounts and pull requests before a manual retry."""
    global _accounts, _search, _today
    _accounts = None
    _search = (0, set(), None)
    _today = (0, "", [])
    _pr_cache.clear()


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


_search = (0, set(), None)  # Attempt time, open PR keys and successful search time.


def my_open_prs():
    """Return open PR keys and the search time if all accounts succeeded."""
    global _accounts, _search
    if time.time() - _search[0] < PR_TTL:
        return _search[1:]
    if not _accounts or _accounts_incomplete:
        _accounts = _gh_accounts()
    keys, errors = set(), []
    for token in _accounts.values():
        result = _gh_run(["gh", "search", "prs", "--author", "@me", "--state", "open", "--limit", "200",
                          "--json", "repository,number"], env={**os.environ, "GH_TOKEN": token})
        if result.returncode == 0:
            keys.update((d["repository"]["nameWithOwner"], str(d["number"])) for d in json.loads(result.stdout))
        else:
            errors.append((result.stderr.strip().splitlines() or ["?"])[-1])
    if not _accounts:
        PROBLEMS["GitHub"] = "gh has no logged-in account: run gh auth login"
    elif errors:
        PROBLEMS["GitHub"] = f"pull request search failed: {errors[0]}"
    elif _accounts_incomplete:
        PROBLEMS["GitHub"] = "Some GitHub accounts are unavailable. Run gh auth status to check each account."
    else:
        PROBLEMS.pop("GitHub", None)
    now = time.time()
    _search = (now, keys, None if "GitHub" in PROBLEMS else now)
    return _search[1:]


def my_logins():
    """The logins of your gh accounts."""
    global _accounts
    if _accounts is None:
        _accounts = _gh_accounts()
    return set(_accounts)


def pull_requests(keys):
    """Each (repo, number)'s pull request, or None when no account can see it, in order."""
    with ThreadPoolExecutor(8) as pool:
        return list(pool.map(lambda key: pull_request(*key), keys))


_today = (0, "", [])  # (fetched_at, day, pull requests)


def prs_today():
    """Your pull requests opened or merged today (local date), across your
    accounts: [{repo, number, title, url, opened, merged}]."""
    global _accounts, _today
    day = datetime.now().strftime("%Y-%m-%d")
    if _today[1] == day and time.time() - _today[0] < PR_TTL:
        return _today[2]
    if _accounts is None:
        _accounts = _gh_accounts()
    found, failed = {}, []
    for token in _accounts.values():
        for flag, what in (("--created", "opened"), ("--merged-at", "merged")):
            result = _gh_run(["gh", "search", "prs", "--author", "@me", flag, f">={day}", "--limit", "100",
                              "--json", "repository,number,title,url"], env={**os.environ, "GH_TOKEN": token})
            if result.returncode:
                failed.append((result.stderr.strip().splitlines() or ["?"])[-1])
            for d in json.loads(result.stdout) if result.returncode == 0 else []:
                pr = found.setdefault((d["repository"]["nameWithOwner"], d["number"]), {
                    "repo": d["repository"]["nameWithOwner"], "number": d["number"], "title": d["title"], "url": d["url"],
                    "opened": False, "merged": False})
                pr[what] = True
    if failed:  # the Today tab would miss pull requests: say so
        PROBLEMS["GitHub (today's pull requests)"] = f"search failed: {failed[0]}"
    else:
        PROBLEMS.pop("GitHub (today's pull requests)", None)
    _today = (time.time(), day, sorted(found.values(), key=lambda pr: (pr["repo"], pr["number"])))
    return _today[2]
