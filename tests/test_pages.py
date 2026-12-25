"""Rendered pages: every tab, a chat and a sub-agent, on fixed sample data.
Run: python3 -m unittest discover tests"""
import html
import json
import os
import re
import sys
import tempfile
import time
import unittest
from html.parser import HTMLParser

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import alerts, startup, state, web  # noqa: E402

NOW = time.time()
VOID = {"meta", "input", "br", "img", "hr", "link"}


def chat(id, prompt, **extra):
    """A chat as the snapshot holds it, idle and with nothing to show unless extra says so."""
    return {"tool": "claude", "id": id, "prompt": prompt, "title": f"first {prompt}", "cwd": "/nowhere/app", "models": ["claude-test"],
            "ts": NOW - 300, "updated": "2026-12-11T09:00:00+00:00", "status": "idle", "detail": "", "question": "",
            "turn_open": False, "children": 0, "tokens_today": [0, 0], "shared": [], "archived": False, "work": [], "overlap": {}, "agents": [],
            "messages": [("user", prompt, "2026-12-11T09:00:00Z"), ("assistant", "**Done.**\n\n- one\n- two", "2026-12-11T09:01:00Z")], **extra}


SAMPLE = [
    chat("a", "busy one", status="active", turn_open=True, tokens_today=[2_500_000, 2_000_000], agents=[{"name": "reviewer", "task": "check it", "running": True, "at": NOW, "id": "x", "log": "", "session": None}]),
    chat("s", "shares one", status="active", turn_open=True, shared=[{"key": "claude:a", "prompt": "busy one"}]),
    chat("w", "asks one", status="waiting", detail="Asked you a question", question="Which repo?\n  • api", ts=NOW - 3600),
    chat("r", "ready one", status="review", detail="Finished: 2 files changed"),
    chat("u", "unpushed one", work=[{"root": "/nowhere/app", "branch": "main", "dirty": ["a.py"], "unpushed": []}]),
    chat("h", "hidden one", archived=True),
    chat("o", "other project one", cwd="/nowhere/web"),
]
PR = {"repo": "org/app", "number": 7, "url": "https://github.com/org/app/pull/7", "title": "Fix <it>", "state": "open", "draft": False,
      "author": "me", "updated": "2026-12-11T08:00:00Z", "branch": "fix", "checks": "failing", "review": "CHANGES_REQUESTED"}


class Balanced(HTMLParser):
    """Fails on a closing tag that does not match the open one, or tags left open."""
    def __init__(self):
        super().__init__()
        self.stack = []

    def handle_starttag(self, tag, attrs):
        if tag not in VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        assert self.stack and self.stack[-1] == tag, f"</{tag}> closes <{self.stack[-1] if self.stack else None}>"
        self.stack.pop()


def check(test, html):
    parser = Balanced()
    parser.feed(html)
    test.assertEqual(parser.stack, [], "tags left open")
    return html


class Pages(unittest.TestCase):
    def test_archived_chats_have_no_review_actions(self):
        for status, choice in (("review", None), ("idle", "later"), ("idle", "reviewed")):
            item = chat("old", "Archived", status=status, archived=True, review_choice=choice)
            for page in (web.open_form(item), web.session_page(item).split("</article>")[0]):
                self.assertIn("formaction=/unarchive", page)
                self.assertNotRegex(page, r"formaction=/(reviewed|later|reopen)")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(setattr, state, "USAGE_FILE", state.USAGE_FILE)
        state.USAGE_FILE = os.path.join(temp.name, "usage.json")
        self.saved = state._snapshot, state._open_prs
        state._snapshot, state._open_prs = [dict(c) for c in SAMPLE], [(dict(PR), [SAMPLE[0]])]

    def tearDown(self):
        state._snapshot, state._open_prs = self.saved
        state._prs_today = []

    def tab(self, group, project=""):
        return check(self, web.index_page(group, project))

    def test_review_card_uses_context_and_recent_files(self):
        item = chat("ready", "do it", status="review", title="First task")
        item["messages"].insert(0, ("user", "Repair the invoice export", "2026-12-11T08:00:00Z"))
        since = web._epoch(item["messages"][1][2])
        item["edited"] = {"old.py": (since - 1, "", ""), "src/new&file.py": (since + 1, "", "")}
        state._snapshot = [item]
        page = self.tab("review")
        self.assertIn("id=review-tools", page)
        card = web._rows([item], group="review")
        self.assertIn(">Repair the invoice export</a>", card)
        self.assertIn("Conversation context", card)
        self.assertIn("do it", card)
        self.assertIn("View changed files", card)
        self.assertIn("new&amp;file.py", card)
        self.assertNotIn("old.py", card)
        self.assertNotIn("Ready for review", card)
        self.assertEqual(card.count("Mark reviewed"), 1)
        self.assertIn("src/new&amp;file.py", web.session_context(item))
        self.assertNotIn("id=review-tools", self.tab("all"))
        self.assertIn("<div id=results><p class=empty>No archived chats.</p></div>", self.tab("archived"))

    def test_every_tab_renders(self):
        expect = {"active": ["busy one", "asks one", "reviewer"], "all": ["busy one", "ready one", "unpushed one"],
                  "waiting": ["asks one", "Which repo?", "class=since"], "review": ["ready one", "Mark reviewed", "Review later"],
                  "work": ["unpushed one", "1 uncommitted"], "prs": ["Fix &lt;it&gt;", "checks failing", "changes requested"],
                  "archived": ["hidden one", "Unarchive"]}
        for group, words in expect.items():
            page = self.tab(group)
            for word in words:
                self.assertIn(word, page, f"{group} tab lacks {word!r}")

    def test_favorites_and_resizable_panes(self):
        page = self.tab("favorites", "/nowhere/app")
        self.assertIn("href='/?g=favorites' aria-current=page", page)
        self.assertIn("id=favorite-count", page)
        self.assertIn("id=favorite-list hidden", page)
        self.assertIn("hidden one", page)
        self.assertNotIn("other project one", page)
        self.assertIn("id=no-favorites", page)
        self.assertNotIn("type=range", page)
        self.assertEqual(page.count("role=separator tabindex=0"), 2)

    def test_overview_collapses_multiple_subagents(self):
        agent = SAMPLE[0]["agents"][0]
        state._snapshot[0]["agents"] = [dict(agent, name=f"research {i}", running=i == 0) for i in range(7)]
        page = self.tab("overview")
        self.assertIn("<details class=agent-list><summary>7 subagents · 1 running</summary>", page)
        self.assertIn("research 6", page)
        self.assertNotIn("+2 earlier", page)

    def test_overview_links_to_the_matching_queues(self):
        page = self.tab("overview")
        self.assertIn("Waiting for your answer", page)
        self.assertIn("Longest wait", page)
        self.assertIn("Which repo?", page)
        self.assertIn("Recently finished", page)
        self.assertIn("href='/?g=failed'", page)
        self.assertIn("busy one", page)
        self.assertNotIn("hidden one", page)
        self.assertIn("checks failing", self.tab("failed"))
        self.assertIn("No stalled sessions", self.tab("stalled"))
        self.assertIn("No sessions edited", self.tab("overlap"))
        self.assertNotIn("asks one", self.tab("working"))

    def test_waiting_card_prioritizes_the_decision(self):
        state._snapshot = [chat("decision", "Document the callback", status="waiting",
                                detail="Merge PR #220?", question="**Context**\n\n- Verify <callback>")]
        page = self.tab("waiting")
        card = page.split("<article class=session-card", 1)[1].split("</article>", 1)[0]
        self.assertIn(">Merge PR #220?</a>", card)
        self.assertLess(card.index("Merge PR #220?</a>"), card.index("Show conversation context"))
        self.assertIn("<b>Context</b>", card)
        self.assertIn("Verify &lt;callback&gt;", card)
        self.assertNotIn("Default order", page)
        self.assertIn("Longest waiting", page)

    def test_context_omits_attachment_preamble(self):
        message = "Files attached here\n## My request:\nSummarize this\n**Include examples**"
        session = chat("attached", "Summarize this", messages=[("user", message, "")])
        card = check(self, web._rows([session]))
        self.assertIn("<b>Include examples</b>", card)
        self.assertNotIn("Files attached here", card)

    def test_long_prompt_and_overlap_details(self):
        prompt = "Check this file " * 7
        session = chat("long", prompt.strip(), title=prompt.strip(),
                       overlap={"codex:x": dict(title="Review <file>", files=["a&b.py"])})
        card = check(self, web._rows([session]))
        self.assertIn("Show more", card)
        self.assertIn(prompt.strip(), card)
        self.assertIn("1 overlapping file", card)
        self.assertIn("class=overlap-details", card)
        self.assertIn("Review &lt;file&gt;", card)
        self.assertIn("<code>a&amp;b.py</code>", card)

    def test_queue_filters_and_overlap_details(self) -> None:
        waiting = self.tab("waiting")
        self.assertIn("id=status aria-label=Status hidden", waiting)
        for control in ("sort-order", "matches-count", "chips", "data-tokens="):
            self.assertIn(control, waiting)
        self.assertIn("aria-controls=overlap-help", waiting)
        self.assertIn("aria-controls=preset-panel", waiting)
        self.assertIn("id=overlap-help class=filter-panel hidden", waiting)
        self.assertIn("class=overlap-filter hidden", self.tab("archived"))
        state._snapshot[0]["overlap"] = {
            "claude:r": {"title": "Check the UI", "files": ["~/App/A&B.py"]},
            "codex:x": {"title": "Add tests", "files": ["~/App/A&B.py"]},
        }
        page = self.tab("overlap")
        self.assertIn("id=overlap-help class=filter-panel>", page)
        self.assertIn("does not confirm a Git conflict", page)
        self.assertIn("Compare sessions", page)
        self.assertIn("Also edited by Add tests, Check the UI", page)
        self.assertIn("~/app/a&amp;b.py", page)
        self.assertEqual(page.count("<code>~/App/A&amp;B.py</code>"), 1)

    def test_tokens_today_per_chat_and_harness(self):
        page = self.tab("all")
        self.assertIn("2.5M tokens today", page)
        self.assertIn("Claude Code 2.5M tokens today", page)
        self.assertIn("2.0M of them cached input (80%)", page)

    def test_shared_folder_warning(self):
        self.assertIn("Same folder as: busy one", self.tab("active"))

    def test_lasting_read_problem_shows_in_the_header(self):
        saved = state._health
        self.addCleanup(setattr, state, "_health", saved)
        state._health = {"Antigravity": ("summaries unreadable: OperationalError: no such column", NOW - 120),
                         "Codex": ("1 file unreadable", NOW - 5)}
        page = self.tab("active")
        self.assertIn("Cannot read Antigravity since", page)
        self.assertNotIn("Cannot read Codex", page)

    def test_github_retry_button(self):
        from unittest.mock import patch
        import threading

        with patch.object(state, "_health", {}), patch.object(state, "github_retry", threading.Event()):
            state._health["Codex"] = ("error", NOW - 120)
            self.assertNotIn("id=retry-github>Retry now", self.tab("active"))
            state._health["GitHub"] = ("login failed", NOW - 120)
            self.assertIn("id=retry-github>Retry now", self.tab("active"))
            before = state.version()
            handler = web.Handler.__new__(web.Handler)
            host = f"localhost:{web.PORT}"
            handler.headers = {"Host": host, "Origin": "http://" + host}
            handler.path = "/retry-github"
            with patch.object(handler, "_send") as send:
                handler.do_POST()
                self.assertEqual(send.call_args.args[0], 202)
            self.assertNotEqual(before, state.version())
            self.assertIn("aria-disabled=true>Retrying…", self.tab("active"))
            state.github_retry.clear()
            state._health["GitHub"] = ("search failed", NOW - 120)
            self.assertNotEqual(before, state.version())

    def test_pr_refresh_without_warning(self):
        import threading
        from unittest.mock import patch

        with (patch.object(state, "_health", {}), patch.object(state, "github_retry", threading.Event()),
              patch.object(state, "prs_refreshed_at", None), patch.object(state, "prs_refresh_failed", False)):
            self.assertNotIn("id=refresh-prs", self.tab("active"))
            self.assertIn("id=refresh-prs>Refresh", self.tab("prs"))
            before = state.version()
            state.prs_refreshed_at = NOW
            self.assertNotEqual(before, state.version())
            self.assertIn(f"data-time='{NOW}'", self.tab("prs"))
            handler = web.Handler.__new__(web.Handler)
            host = f"localhost:{web.PORT}"
            handler.headers = {"Host": host, "Origin": "http://" + host}
            handler.path = "/refresh-prs"
            with patch.object(handler, "_send") as send:
                handler.do_POST()
                self.assertEqual(send.call_args.args[0], 202)
            self.assertIn("aria-disabled=true>Refreshing…", self.tab("prs"))
            state.github_retry.clear()
            state.prs_refresh_failed = True
            self.assertIn("Refresh incomplete.", self.tab("prs"))
            self.assertIn("Refresh incomplete.", self.tab("failed"))
            for result in (None, []):
                state._open_prs = result
                for group in ("prs", "failed"):
                    self.assertIn("The pull request list is incomplete.", self.tab(group))

    def test_today_tab_per_project(self):
        state._prs_today = [{"repo": "org/elsewhere", "number": 9, "title": "Merged <fix>", "url": "https://github.com/org/elsewhere/pull/9",
                             "opened": True, "merged": True}]
        page = self.tab("today")
        self.assertIn("busy one", page)
        self.assertIn("1 PR opened, 1 merged", page)
        self.assertIn("#9 Merged &lt;fix&gt;", page)
        self.assertIn("2.5M tokens", page)

    def test_work_by_branch(self):
        old = state.github_repos
        self.addCleanup(setattr, state, "github_repos", old)
        state.github_repos = lambda repo: {"org/app"} if repo == "/nowhere/app" else set()
        work = [dict(root=root, branch="fix", dirty=[path], unpushed=[])
                for root, path in (("/nowhere/app", "one.py"), ("/nowhere/web", "two.py"))]
        work[0]["dirty"].extend(["a", "b", "c", "d"])
        page = check(self, web.work_groups([chat("multi", "multi", work=work, overlap={"peer": dict(title="peer", files=["/nowhere/app/one.py", "/nowhere/web/two.py", "/nowhere/app/nested/file"])})], "/nowhere/app", [(PR, [])]))
        self.assertIn("Show more (2)", page)
        self.assertIn("1 overlapping file", page)
        self.assertIn("one.py", page)
        self.assertNotIn("two.py", page)
        self.assertIn("checks failing", page)
        self.assertIn("changes requested", page)

    def test_worktrees_tab(self):
        trees = [{"path": "/nowhere/app-wt/a", "branch": "done", "missing": False, "dirty": 0, "unpushed": 0, "at": NOW - 86400},
                 {"path": "/nowhere/app-wt/b", "branch": "wip", "missing": False, "dirty": 2, "unpushed": 1, "at": NOW},
                 {"path": "/nowhere/app-wt/c", "branch": "gone", "missing": True, "dirty": 0, "unpushed": 0, "at": 0}]
        old = state.worktrees
        state.worktrees = lambda main: trees if main == "/nowhere/app" else []
        self.addCleanup(setattr, state, "worktrees", old)
        page = self.tab("worktrees")
        filtered = self.tab("worktrees", "/nowhere/app")
        self.assertIn("Copy command", filtered)
        self.assertIn("data-facets='safe'", filtered)
        self.assertIn("data-facets='failing changes'", self.tab("prs"))
        self.assertIn("Worktrees <span class=muted>1</span>", page)
        self.assertIn("git -C /nowhere/app worktree remove /nowhere/app-wt/a", page)
        self.assertIn("2 uncommitted, 1 not pushed", page)
        self.assertIn("git -C /nowhere/app worktree prune", page)

    def test_settings_save_and_page(self):
        old = alerts.PHONE_FILE
        alerts.PHONE_FILE = os.path.join(tempfile.mkdtemp(), "phone.json")
        self.addCleanup(setattr, state, "PHONE_FILE", old)
        form = {"topic": ["agent-x1"], "server": ["https://ntfy.sh/"], "token": ["tk"], "detail": ["brief"],
                "phone_kinds": ["wait", "pr"], "quiet_on": ["1"], "quiet_start": ["22:00"], "quiet_end": ["08:00"]}
        self.assertEqual(alerts.save_phone_settings(form), "")
        self.assertEqual(json.load(open(alerts.PHONE_FILE)), {"topic": "agent-x1", "server": "https://ntfy.sh", "token": "tk",
                                                             "kinds": ["wait", "pr"], "quiet": ["22:00", "08:00"]})
        self.assertEqual(alerts.save_phone_settings({**form, "token": [""], "phone_kinds": list(alerts.PHONE_KINDS), "quiet_on": []}), "")
        self.assertEqual(json.load(open(alerts.PHONE_FILE)), {"topic": "agent-x1", "server": "https://ntfy.sh", "token": "tk"})  # token kept
        page = check(self, web.settings_page({"saved": "1"}))
        self.assertIn("value='agent-x1'", page)
        self.assertIn("class=bn-kind value=wait", page)
        self.assertEqual(page.count("<div class='choice-row "), 7 + 3 + 2 + 2 + 8 + 1)  # alerts, Mac, startup, browser, phone with a saved token, appearance
        self.assertIn("<input type=radio name=quiet_on value=''  checked><span>Off</span>".replace("  ", " "), page)
        self.assertIn("id=theme-system", page)
        self.assertEqual(page.count("<a href=#"), page.count("<section class='card choices' id=") + 1)  # a tab per section, and the phone hint
        self.assertNotIn("switch", page.split("id=settings")[1].split("</form>")[0])
        self.assertIn("Saved.", page)
        self.assertIn("<a id=settings-link href=/settings title=Settings aria-current=page>", page)  # in the header of the shared shell
        self.assertNotIn("<strong>System</strong>", page)
        self.assertLess(page.index("id=settings"), page.index("id=results"))  # outside what a live update replaces
        self.assertNotIn("tk", page.split("Access token")[1][:200])  # the token is never shown
        self.assertIn("server must be", alerts.save_phone_settings({**form, "server": ["http://example.com"]}))
        self.assertIn("topic is", alerts.save_phone_settings({**form, "topic": ["bad topic"]}))
        self.assertEqual(alerts.save_phone_settings({"topic": [""]}), "")
        self.assertFalse(os.path.exists(alerts.PHONE_FILE))  # off

    def test_tab_counts_leave_archived_out(self):
        page = self.tab("all")
        self.assertIn(">All <span class=muted>6</span>", page)
        self.assertNotIn("hidden one", page)

    def test_project_filter_with_nothing_offers_all_projects(self):
        page = self.tab("review", "/nowhere/web")
        self.assertIn("No chats ready for review for", page)
        self.assertIn("Show all projects", page)
        self.assertNotIn("ready one", page)

    def test_project_picker_lists_every_project(self):
        page = self.tab("all", "/nowhere/web")
        self.assertIn("<button id=proj type=button class=alt popovertarget=proj-list value='/nowhere/web'", page)
        self.assertIn("<span id=proj-name>web</span>", page)
        listed = json.loads(html.unescape(re.search(r"data-projects='([^']*)'", page)[1]))
        self.assertIn("/nowhere/web", [path for path, _, _ in listed])
        self.assertEqual(listed, sorted(listed, key=lambda row: row[2], reverse=True))
        self.assertNotIn("More projects", page)

    def test_transcript_includes_session_context(self):
        self.assertIn("Which repo?", check(self, web.session_page(SAMPLE[2])))
        self.assertIn("Uncommitted · <code>a.py", check(self, web.session_page(SAMPLE[4])))
        self.assertIn("Subagents (1)", check(self, web.session_page(SAMPLE[0])))

    def test_usage_history(self):
        day = state.datetime.now().date()
        for age in (29, 1, 1, 0):
            state.record_usage(state._snapshot, day - state.timedelta(days=age))
        data = state.read_usage()
        self.assertEqual(len(data), 2)
        self.assertNotIn("/nowhere", json.dumps(data))
        self.assertNotIn("busy one", json.dumps(data))
        page = self.tab("usage")
        self.assertIn("5,000,000", page)
        self.assertIn("2/7 days", page)
        self.assertIn("80.0%", page)
        self.assertNotIn("5,000,000", self.tab("usage", "/nowhere/web"))
        with open(state.USAGE_FILE, "w") as out:
            json.dump({"bad": []}, out)
        self.assertIn("Cannot read usage history", self.tab("usage"))

    def test_activity_and_usage_respect_project_scope(self):
        page = self.tab("usage")
        self.assertIn("2,500,000 tokens today", page)
        self.assertIn("2,000,000 cached", page)
        self.assertNotIn("2,500,000", self.tab("usage", "/nowhere/web"))
        page = self.tab("activity", "/nowhere/web")
        self.assertIn("other project one", page)
        self.assertNotIn("busy one", page)

    def test_session_navigation_and_actions(self):
        page = self.tab("all")
        self.assertIn("aria-current=page", page)
        self.assertIn("aria-label='More actions'", page)
        self.assertIn("Hide locally", page)
        self.assertIn("Archive in Codex", web.open_form(chat("c", "Ask", tool="codex")))
        self.assertIn("id=presets", page)
        self.assertIn("Saved views", page)
        self.assertNotIn("Saved filters", page)
        self.assertIn("id=new-view class=alt hidden", page)
        self.assertIn("<dialog id=view-dialog", page)
        self.assertIn("id=view-summary", page)
        self.assertIn("id=undo-view", page)
        self.assertNotIn("id=theme", page)  # the theme choice is on Settings
        self.assertIn("data-agent='claude'", page)

    def test_chat_page(self):
        page = check(self, web.session_page(state._snapshot[0]))
        self.assertIn("<b>Done.</b>", page)
        self.assertIn("Open in Claude", page)

    def test_sub_agent_page(self):
        sub = chat("x", "check it", messages=[("user", "check it", ""), ("tool", "Bash git diff", ""), ("assistant", "No findings.", "")])
        page = check(self, web.session_page(sub, parent=state._snapshot[0], agent=SAMPLE[0]["agents"][0]))
        self.assertIn("reviewer: check it", page)
        self.assertIn("1 tool call", page)
        self.assertNotIn("Open in Claude", page)

    def test_reply_in_the_same_minute_refreshes_the_preview(self):
        session = state._snapshot[0]
        before = state.version()
        session["updated"] = "2026-12-11T09:00:30+00:00"
        session["messages"] = [*session["messages"], ("assistant", "Complete.", session["updated"])]
        self.assertNotEqual(before, state.version())

    def test_version_follows_what_pages_show(self):
        before = state.version()
        next(c for c in state._snapshot if c["id"] == "w").update(status="idle", detail="")
        self.assertNotEqual(before, state.version())


if __name__ == "__main__":
    unittest.main()
