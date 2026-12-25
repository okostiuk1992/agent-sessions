"""Run: python3 -m unittest discover tests"""
import errno
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import alerts, common, github, harness, repos, sessions, startup, state, web  # noqa: E402


TMP = tempfile.TemporaryDirectory()


def tearDownModule():
    TMP.cleanup()


def transcript(lines):
    path = tempfile.mktemp(".jsonl", dir=TMP.name)
    with open(path, "w") as f:
        f.write("\n".join(json.dumps(line) for line in lines))
    return path


def claude(role, content, stop=None, ts="2026-12-10T10:00:00Z"):
    message = {"content": content}
    if role == "assistant":
        message.update(model="claude-test", stop_reason=stop)
    return {"type": role, "cwd": "/work", "timestamp": ts, "message": message}


def tool_use(name, call="t1", **args):
    return {"type": "tool_use", "id": call, "name": name, "input": args}


def tool_result(call="t1"):
    return [{"type": "tool_result", "tool_use_id": call}]


class ClaudeTranscript(unittest.TestCase):
    def test_finished_turn_with_edit(self):
        s = harness.parse_claude(transcript([
            claude("user", "Fix the bug\nmore detail"),
            claude("assistant", [tool_use("Edit", file_path="/work/a.py")], "tool_use", "2026-12-10T10:00:05Z"),
            claude("user", tool_result()),
            claude("assistant", [{"type": "text", "text": "Done."}], "end_turn", "2026-12-10T10:00:09Z"),
        ]))
        self.assertFalse(s["turn_open"])
        self.assertEqual(s["pending"], [])
        self.assertIn("/work/a.py", s["edited"])
        self.assertEqual(harness._title(s["messages"][0][1]), "Fix the bug")
        s["ts"] = time.time() - 3600
        self.assertTrue(state.finished_with_edits(s, time.time()).startswith("Finished: 1 file"))

    def test_open_question_tool_is_waiting(self):
        s = harness.parse_claude(transcript([
            claude("user", "Plan it"),
            claude("assistant", [tool_use("AskUserQuestion", questions=[])], "tool_use"),
        ]))
        self.assertEqual(state.waiting_reason(s, time.time()), "Asked you a question")

    def test_wrap_up_ask_waits_until_you_answer(self):
        lines = [claude("user", "Go"), claude("assistant", [tool_use("mcp__ccd_turn__wrap_up", ask="Push it?")], "tool_use"),
                 claude("user", tool_result()), claude("assistant", [{"type": "text", "text": "Ok"}], "end_turn")]
        self.assertEqual(state.waiting_reason(harness.parse_claude(transcript(lines)), time.time()), "Push it?")
        s = harness.parse_claude(transcript(lines + [claude("user", "yes")]))
        self.assertEqual(state.waiting_reason(s, time.time()), "")

    def test_queued_notification_ends_the_background_command_and_answers_nothing(self):
        lines = [claude("user", "Go"), claude("assistant", [tool_use("Bash", command="make test", run_in_background=True)], "tool_use"),
                 claude("user", tool_result()), claude("assistant", [tool_use("mcp__ccd_turn__wrap_up", "t2", ask="Push it?")], "tool_use")]
        self.assertIn("t1", harness.parse_claude(transcript(lines))["background"])
        queued = {"type": "attachment", "timestamp": "2026-12-10T10:01:00Z", "attachment": {
            "type": "queued_command", "prompt": "<task-notification>\n<tool-use-id>t1</tool-use-id>\n</task-notification>"}}
        s = harness.parse_claude(transcript(lines + [queued]))
        self.assertEqual((s["background"], s["ask"]), ({}, "Push it?"))

    def test_request_in_first_or_last_paragraph(self):
        confirm = "Please confirm **`v26.12.4`** for the rollout. I checked the tags.\n\n### Draft\n\n- one\n- two\n\n[Changes](https://x)"
        self.assertEqual(state.asks(confirm)[0], "Asks you to confirm")
        self.assertTrue(state.asks(confirm)[1].startswith("Please confirm"))
        self.assertEqual(state.asks("Done.\n\nWant me to open a PR for it?")[0], "Asked you a question")
        advice = "GitHub rejected the push.\n\nTo keep those commits, run:\n\n```sh\ngit reset --keep origin/master?\n```\n\nI left your files unchanged."
        self.assertEqual(state.asks(advice), ("", ""))
        self.assertEqual(state.asks("Why did it fail? The cache was stale.\n\nFixed it."), ("", ""))  # answered itself
        sign_in = "Claude requires sign-in to view the artifact. Please sign in in the browser tab I opened and return control."
        self.assertEqual(state.asks(sign_in)[0], "Needs you to act")
        self.assertEqual(state.asks("Added the notes.\n\nPlease note the tag moved."), ("", ""))
        for sign_off in ("you encounter any issues or need anything else", "you have any questions", "you need anything else", "anything is unclear", "there are any problems"):
            self.assertEqual(state.asks(f"Done.\n\nLet me know if {sign_off}."), ("", ""))
        for question in ("if you want the shorter version", "if you have a preference", "whether to merge it", "which one to keep"):
            self.assertEqual(state.asks(f"Done.\n\nLet me know {question}.")[0], "Asked you a question")
        draft = "Hi @Sam! Version 2 is live, so please ask everyone to update.\n\nCould you check the forms?\n\nThanks!"
        for text in (draft, f"Here is the message:\n\n{draft}", "Hi team, please update.\n\nDoes it work for you?"):
            self.assertEqual(state.asks(text), ("", ""))  # written for someone else
        self.assertEqual(state.asks(f"{draft}\n\nWant me to send it?")[1], "Want me to send it?")
        self.assertEqual(state.asks("Hi! Which repository should I use?")[0], "Asked you a question")

    def test_last_line_question(self):
        s = harness.parse_claude(transcript([
            claude("user", "Check"),
            claude("assistant", [{"type": "text", "text": "Found it.\nShall I fix it?"}], "end_turn"),
        ]))
        self.assertEqual(state.waiting_reason(s, time.time()), "Asked you a question")

    def test_app_added_text_is_a_note_not_your_prompt(self):
        hook = {**claude("user", "Stop hook feedback:\nrun tests"), "isMeta": True}
        s = harness.parse_claude(transcript([claude("user", "Fix it"), hook]))
        self.assertEqual([r for r, _, _ in s["messages"]], ["user", "note"])

    def test_codex_request_after_attached_files(self):
        self.assertEqual(harness._title("# Files mentioned by the user:\n## a.png: /x\n## My request:\nFix the header"), "Fix the header")

    def test_sub_agent_call_is_not_pending(self):
        s = harness.parse_claude(transcript([claude("user", "Go"), claude("assistant", [tool_use("Agent")], "tool_use")]))
        self.assertEqual(s["pending"], [])


def codex(kind, ts="2026-12-10T10:00:00Z", **payload):
    return {"type": kind, "timestamp": ts, "payload": payload}


class CodexTranscript(unittest.TestCase):
    def test_patch_edit_and_finished_turn(self):
        s = harness.parse_codex(transcript([
            codex("session_meta", id="c1", cwd="/work", git={"branch": "main"}),
            codex("event_msg", type="task_started"),
            codex("response_item", type="message", role="user", content=[{"type": "input_text", "text": "Fix it"}]),
            codex("response_item", type="custom_tool_call", call_id="x", name="apply_patch",
                  input="*** Begin Patch\n*** Update File: src/a.py\n@@\n*** End Patch"),
            codex("response_item", type="custom_tool_call_output", call_id="x"),
            codex("event_msg", type="task_complete"),
        ]))
        self.assertEqual(s["id"], "c1")
        self.assertFalse(s["turn_open"])
        self.assertEqual(s["edited"]["src/a.py"][1], "main")
        self.assertEqual(s["pending"], [])

    def test_sub_agent_thread_is_skipped(self):
        self.assertIsNone(harness.parse_codex(transcript([codex("session_meta", id="c2", parent_thread_id="c1")])))


class GitChanges(unittest.TestCase):
    def test_rename_and_copy_sources_are_not_status_entries(self):
        from unittest.mock import patch
        with patch.object(repos, "repository_root", return_value="/repo"), patch.object(repos, "_git", side_effect=[ "R  new\0original.py\0C  copy\0source.py\0 M next\0", "", "", "main"]):
            self.addCleanup(repos._git_cache.pop, "/repo", None)
            self.assertEqual(repos.repo_state("/repo")["dirty"], {"new", "copy", "next"})


class RepositoryCache(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(dir=TMP.name))
        subprocess.run(["git", "init", "-q", self.root], check=True)
        self.folders = [os.path.join(self.root, name) for name in ("a", "b", "c")]
        for folder in self.folders:
            os.mkdir(folder)
            open(os.path.join(folder, "new.py"), "w").close()
        self.addCleanup(patch.stopall)
        patch.dict(repos._git_cache, clear=True).start()
        patch.dict(repos._roots, clear=True).start()
        self.git = patch.object(repos, "_git", wraps=repos._git).start()

    def count(self, command):
        return sum(call.args[1] == command for call in self.git.call_args_list)

    def test_folders_of_one_repository_share_its_status(self):
        states = [repos.repo_state(folder) for folder in self.folders]
        self.assertEqual(states[0]["dirty"], {"a/new.py", "b/new.py", "c/new.py"})
        self.assertTrue(all(found is states[0] for found in states))
        self.assertEqual(self.count("status"), 1)

    def test_expired_status_is_read_again(self):
        repos.repo_state(self.folders[0])
        open(os.path.join(self.root, "later.py"), "w").close()
        with patch.object(repos, "time", Mock(time=lambda: time.time() + repos.GIT_TTL + 1)):
            self.assertIn("later.py", repos.repo_state(self.folders[0])["dirty"])
        self.assertEqual(self.count("status"), 2)

    def test_repository_created_inside_another(self):
        self.assertEqual(repos.repo_state(self.folders[0])["root"], self.root)
        subprocess.run(["git", "init", "-q", self.folders[0]], check=True)
        with patch.object(repos, "time", Mock(time=lambda: time.time() + repos.GIT_TTL + 1)):
            self.assertEqual(repos.repo_state(self.folders[0])["root"], self.folders[0])

    def test_removed_repository_is_not_a_git_failure(self):
        """A worktree keeps its .git file when its main repository is deleted. Its
        status expires here while a folder looked up later is still fresh."""
        clock = Mock(time=Mock(return_value=1000))
        failures = dict(repos.GIT_FAILURES)
        with patch.object(repos, "time", clock):
            repos.repo_state(self.folders[0])
            clock.time.return_value += repos.GIT_TTL - 10
            self.assertTrue(repos.repo_state(self.folders[1]))
            os.rename(os.path.join(self.root, ".git"), os.path.join(self.root, "old-git"))
            with open(os.path.join(self.root, ".git"), "w") as f:
                f.write(f"gitdir: {self.root}/deleted\n")
            clock.time.return_value += 11
            self.assertIsNone(repos.repo_state(self.folders[1]))
        self.assertEqual(repos.GIT_FAILURES, failures)

    def test_repository_deleted_after_its_status_was_read(self):
        """The Today, Worktrees and pull request views ask git about a repository whose kept status is still fresh."""
        email = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.email", "GIT_CONFIG_VALUE_0": "t@example.org"}
        patch.dict(os.environ, email).start()  # without an email, commits_today never reaches git log
        for read in (repos.worktrees, repos.commits_today, repos.github_repos.__wrapped__):
            with self.subTest(read=read.__name__):
                folder = os.path.realpath(tempfile.mkdtemp(dir=TMP.name))
                subprocess.run(["git", "init", "-q", folder], check=True)
                self.assertTrue(repos.repo_state(folder))
                os.rename(os.path.join(folder, ".git"), os.path.join(folder, "old-git"))
                failures = dict(repos.GIT_FAILURES)
                self.assertFalse(read(folder))
                self.assertEqual(repos.GIT_FAILURES, failures)

    def test_threads_share_one_read(self):
        real = repos._git

        def slow(*args, **kwargs):
            time.sleep(0.02)
            return real(*args, **kwargs)

        with patch.object(repos, "_git", side_effect=slow) as git, ThreadPoolExecutor(6) as pool:
            states = list(pool.map(repos.repo_state, self.folders * 2, timeout=10))
        self.assertTrue(states[0] and all(found is states[0] for found in states))
        self.assertEqual(sum(call.args[1] == "status" for call in git.call_args_list), 1)

    def test_folder_that_became_a_repository(self):
        plain = os.path.realpath(tempfile.mkdtemp(dir=TMP.name))
        self.assertIsNone(repos.repo_state(plain))
        subprocess.run(["git", "init", "-q", plain], check=True)
        with patch.object(repos, "time", Mock(time=lambda: time.time() + repos.GIT_TTL + 1)):
            self.assertEqual(repos.repo_state(plain)["root"], plain)


class Snapshot(unittest.TestCase):
    def setUp(self):
        self.running = self.most = self.scans = 0
        self.addCleanup(patch.stopall)
        patch.object(state, "_snapshot", None).start()
        patch.object(state, "all_sessions", self.scan).start()

    def scan(self):
        self.scans += 1
        self.running += 1
        self.most = max(self.most, self.running)
        time.sleep(0.05)
        self.running -= 1
        return [self.scans]

    def read_at_once(self, count, **kwargs):
        found = []
        threads = [threading.Thread(target=lambda: found.append(state.snapshot(**kwargs))) for _ in range(count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return found

    def test_requests_before_the_first_scan_ends_share_it(self):
        self.assertEqual(self.read_at_once(8), [[1]] * 8)
        self.assertEqual(self.scans, 1)

    def test_refreshes_scan_one_at_a_time(self):
        self.read_at_once(3, refresh=True)
        self.assertEqual((self.scans, self.most), (3, 1))  # each needs a scan that began after its own change

    def test_a_failed_scan_does_not_block_the_next(self):
        with patch.object(state, "all_sessions", side_effect=OSError):
            self.assertRaises(OSError, state.snapshot)
        self.assertEqual(state.snapshot(), [1])


class Log(unittest.TestCase):
    def test_every_line_starts_with_the_time(self):
        out = io.StringIO()
        log = sessions.StampedLog(out)
        print("watch:", OSError("two\nlines"), file=log)
        try:
            raise ValueError("bad")
        except ValueError:
            traceback.print_exc(file=log)
        lines = out.getvalue().splitlines()
        self.assertEqual([line[20:] for line in lines[:3]], ["watch: two", "lines", "Traceback (most recent call last):"])
        self.assertEqual(lines[-1][20:], "ValueError: bad")
        for line in lines:
            datetime.strptime(line[:20], "%Y-%m-%d %H:%M:%S ")

    def test_threads_do_not_mix_their_lines(self):
        out = io.StringIO()
        log = sessions.StampedLog(out)
        log.write("watch:")  # print writes its arguments one by one
        other = threading.Thread(target=print, args=("Traceback",), kwargs={"file": log})
        other.start()
        other.join()
        log.write(" failed\n")
        self.assertEqual([line[20:] for line in out.getvalue().splitlines()], ["Traceback", "watch: failed"])


class Stop(BaseException):
    """Ends the endless reload loop."""


class Reload(unittest.TestCase):
    """The reload loop runs over a folder of its own; each step runs before one pass."""

    def setUp(self):
        self.here = tempfile.mkdtemp(dir=TMP.name)
        self.static = os.path.join(self.here, "static")
        os.mkdir(self.static)
        self.code = os.path.join(self.here, "sessions.py")
        self.write(self.code, 1)

    def write(self, path, mtime):
        open(path, "w").close()
        os.utime(path, (mtime, mtime))

    def run_loop(self, steps, checks=()):
        steps = iter(steps)

        def sleep(_):
            step = next(steps, None)
            if step is None:
                raise Stop
            step()

        with (patch.object(sessions, "__file__", self.code), patch.object(sessions, "STATIC", self.static),
              patch.object(sessions, "time", Mock(sleep=sleep)), patch("builtins.print"),
              patch.object(sessions.subprocess, "run", side_effect=list(checks)) as check,
              patch.object(sessions.os, "execv", side_effect=Stop) as restart):
            self.assertRaises(Stop, sessions.reload_on_change)
        return check.call_count, restart.call_count

    def test_restarts_when_a_file_changes(self):
        good = SimpleNamespace(returncode=0, stderr="")
        for path in (self.code, os.path.join(self.static, "page.js")):
            with self.subTest(path=path):
                self.assertEqual(self.run_loop([lambda: self.write(path, 2)], [good]), (1, 1))
                self.write(self.code, 1)

    def test_a_check_that_cannot_start_is_tried_again(self):
        full = OSError(errno.EMFILE, "Too many open files")
        good = SimpleNamespace(returncode=0, stderr="")
        self.assertEqual(self.run_loop([lambda: self.write(self.code, 2), lambda: None], [full, good]), (2, 1))

    def test_broken_code_is_checked_once_per_change(self):
        bad = SimpleNamespace(returncode=1, stderr="SyntaxError: invalid syntax")
        self.assertEqual(self.run_loop([lambda: self.write(self.code, 2), lambda: None], [bad]), (1, 0))

    def test_a_folder_that_cannot_be_listed_is_not_a_change(self):
        full = OSError(errno.EMFILE, "Too many open files")
        blocks = [patch.object(os, name, side_effect=full) for name in ("listdir", "scandir")]
        self.addCleanup(patch.stopall)
        steps = [lambda: [b.start() for b in blocks], lambda: [b.stop() for b in blocks]]
        self.assertEqual(self.run_loop(steps), (0, 0))

    def test_a_folder_that_cannot_be_listed_at_the_start(self):
        full = OSError(errno.EMFILE, "Too many open files")
        block = patch.object(os, "listdir", side_effect=full)
        self.addCleanup(patch.stopall)
        block.start()
        # What changed meanwhile is unknown, so the first readable pass restarts.
        self.assertEqual(self.run_loop([lambda: None, block.stop], [SimpleNamespace(returncode=0, stderr="")]), (1, 1))

    def test_hidden_files_do_not_restart(self):
        self.assertEqual(self.run_loop([lambda: self.write(os.path.join(self.static, ".DS_Store"), 2)]), (0, 0))


class Overlaps(unittest.TestCase):
    def test_same_title_chats_stay_apart(self):
        chats = [{"tool": "claude", "id": i, "title": "First", "prompt": "Same", "archived": False} for i in "abc"]
        edits = {"a": {"/r/x.py": 1}, "b": {"/r/x.py": 2}, "c": {"/r/x.py": 3}}
        old = state.outstanding_edits
        state.outstanding_edits = lambda s: edits[s["id"]]
        self.addCleanup(setattr, state, "outstanding_edits", old)
        state.mark_overlaps(chats)
        self.assertEqual(sorted(chats[0]["overlap"]), ["claude:b", "claude:c"])
        self.assertEqual(chats[0]["overlap"]["claude:b"], {"title": "Same", "files": ["/r/x.py"]})

    def test_forked_copy_of_one_edit_is_not_an_overlap(self):
        chats = [{"tool": "claude", "id": i, "title": i, "prompt": i, "archived": False} for i in "ab"]
        old = state.outstanding_edits
        state.outstanding_edits = lambda s: {"/r/x.py": 5}
        self.addCleanup(setattr, state, "outstanding_edits", old)
        state.mark_overlaps(chats)
        self.assertEqual(chats[0]["overlap"], {})


class Markdown(unittest.TestCase):
    def test_blocks(self):
        out = web.markdown("## Head\nline one\nline two\n\n- a\n  1. b\n\n```\n<x>\n```\n| A | B |\n|---|:-:|\n| 1 | 2 |")
        self.assertIn("<h4>Head</h4><p>line one<br>line two</p>", out)
        self.assertIn("<span class=mk>•</span><span>a</span>", out)
        self.assertIn("margin-left:14px'><span class=mk>1.</span>", out)
        self.assertIn("<pre><code>&lt;x&gt;</code></pre>", out)
        self.assertIn("<th>A</th><th>B</th></tr></thead><tbody><tr><td>1</td><td>2</td>", out)

    def test_inline(self):
        self.assertEqual(web._inline("**Cache `a*b`** *now* [f](f.py:3)"), "<b>Cache <code>a*b</code></b> <i>now</i> <u>f</u>")
        self.assertEqual(web._inline("<script>"), "&lt;script&gt;")

    def test_link_cannot_leave_its_attribute(self):
        self.assertNotIn("'onmouseover", web._inline("https://x.com/a'onmouseover='alert(1)"))

    def test_page_shows_newest_turn_first(self):
        s = {"prompt": "bravo", "agents": [], "work": [], "overlap": {},
             "tool": "claude", "id": "x", "title": "t", "models": [], "cwd": "", "archived": False,
             "status": "idle", "detail": "", "question": "",
             "messages": [("user", "alpha", ""), ("assistant", "oscar", ""), ("user", "bravo", ""), ("assistant", "tango", "")]}
        page = web.session_page(s)
        self.assertLess(page.index("bravo"), page.index("alpha"))
        self.assertLess(page.index("bravo"), page.index("tango"))
        self.assertIn(f"data-version='{state.chat_version(s)}'", page)
        s["messages"].append(("assistant", "three", ""))
        self.assertNotEqual(state.chat_version(s), state.chat_version({**s, "messages": s["messages"][:-1]}))


class Projects(unittest.TestCase):
    def test_labels_tell_same_names_apart(self):
        self.assertEqual(web.project_labels(["~/work/api", "~/home/api", "~/x/web"]),
                         {"~/work/api": "api (work)", "~/home/api": "api (home)", "~/x/web": "web"})

    def test_remote_urls_name_their_repository(self):
        remotes = ("origin\thttps://github.com/a/b.git (fetch)\nwork\tgit@github.com-work:Org/Repo (push)\n"
                   "x\tssh://git@github.com/e/f.git/ (push)\ny\tgit@gitlab.com:g/h.git (push)\n")
        self.assertEqual(repos.REMOTE_REPO.findall(remotes), ["a/b", "Org/Repo", "e/f"])

    def test_every_tab_says_what_a_project_filter_hid(self):
        self.assertEqual(set(web.EMPTY_FILTERED), {"active", "prs", "failed", "usage", "activity", "today", "worktrees", "archived", *web.LISTS})

    def test_html_leads_with_the_name(self):
        out = web.project_html("~/code/<app>")
        self.assertIn("<b class=pname>&lt;app&gt;</b> <span class=muted>~/code</span>", out)
        self.assertEqual(out, web.project_html("~/code/<app>"))  # same colour every time


class SideSessions(unittest.TestCase):
    def test_parent_waits_for_working_child(self):
        parent = {"tool": "claude", "id": "p", "status": "review", "detail": "Ready", "agents": [], "background": {}}
        child = {"tool": "claude", "id": "c", "status": "active", "detail": "", "agents": [], "background": {}}
        records = {"p": {"sessionId": "local_p"}, "c": {"sessionId": "local_c", "spawnedFrom": {"sessionId": "local_p"}}}
        state.hold_for_side_sessions([parent, child], records, 0)
        self.assertEqual((parent["children"], parent["status"]), (1, "idle"))
        parent.update(status="review", detail="Ready")
        child["status"] = "idle"
        state.hold_for_side_sessions([parent, child], records, 0)
        self.assertEqual((parent["children"], parent["status"], parent["detail"]), (0, "review", "Ready"))

    def test_running_sub_agent_holds_review(self):
        s = {"tool": "codex", "id": "x", "status": "review", "detail": "Finished: 2 files changed",
             "agents": [{"name": "Zeno", "task": "", "running": True, "at": 0}], "background": {}}
        state.hold_for_side_sessions([s], {}, 0)
        self.assertEqual(s["status"], "idle")

    def test_background_review_holds_review_until_it_must_have_died(self):
        s = {"tool": "claude", "id": "x", "status": "review", "detail": "Finished", "agents": [], "background": {"call": 1000}}
        state.hold_for_side_sessions([s], {}, 1000 + state.BACKGROUND_LIMIT)
        self.assertEqual(s["status"], "idle")
        s.update(status="review")
        state.hold_for_side_sessions([s], {}, 1001 + state.BACKGROUND_LIMIT)
        self.assertEqual(s["status"], "review")


class SubAgents(unittest.TestCase):
    def test_codex_spawned_agent_is_kept_guardian_check_is_not(self):
        meta = {"id": "k", "cwd": "/w", "parent_thread_id": "p"}
        spawned = harness.parse_codex(transcript([codex("session_meta", **meta, thread_source="subagent", agent_nickname="Zeno",
                                                  agent_role="reviewer", agent_path="/root/review_fix")]))
        self.assertEqual((spawned["parent"], spawned["agent"], spawned["task"]), ("p", "Zeno · reviewer", "review fix"))
        self.assertIsNone(harness.parse_codex(transcript([codex("session_meta", **meta, thread_source="guardian_review")])))

    def test_codex_sub_agent_transcript_starts_at_its_task(self):
        msg = lambda role, text, ordinal: {**codex("response_item", type="message", role=role,
                                                   content=[{"type": "input_text", "text": text}]), "ordinal": ordinal}
        s = harness.parse_codex(transcript([
            codex("session_meta", id="k", cwd="/w", parent_thread_id="p", thread_source="subagent",
                  agent_nickname="Kant", subagent_history_start_ordinal=9),
            codex("session_meta", id="p", cwd="/w"),  # the parent's, copied
            msg("user", "the parent's own prompt", 1),
            msg("developer", harness.SPAWNED + " The preceding conversation is the caller's.", 5),
            msg("developer", "Review the caller's scope.", 6),
            {**codex("response_item", type="function_call", call_id="c", name="exec_command", arguments='{"cmd": "git diff"}'), "ordinal": 7},
            msg("assistant", "No findings.", 8),
        ]))
        self.assertEqual(s["id"], "k")
        self.assertEqual([(r, t) for r, t, _ in s["messages"]],
                         [("user", "Review the caller's scope."), ("tool", "exec_command git diff"), ("assistant", "No findings.")])

    def test_children_listed_under_parent_newest_first(self):
        now = time.time()
        parent = {"tool": "codex", "id": "p"}
        kids = [{"tool": "codex", "parent": "p", "id": "a", "agent": "A", "task": "one", "ts": now - 50, "mtime": now - 50, "turn_open": False, "tokens": {}},
                {"tool": "codex", "parent": "p", "id": "b", "agent": "B", "task": "two", "ts": now - 5, "mtime": now - 5, "turn_open": True, "tokens": {}},
                {"tool": "codex", "parent": "gone", "id": "c", "agent": "C", "task": "", "ts": now, "mtime": now, "turn_open": False, "tokens": {}}]
        state.attach_agents([parent], kids, now)
        self.assertEqual([(a["name"], a["running"]) for a in parent["agents"]], [("B", True), ("A", False)])


class ShellWrites(unittest.TestCase):
    def test_writes_a_command_shows(self):
        script = 'cd /r && python3 - <<PY\nfrom pathlib import Path\np=Path("a/b.py")\np.write_text(s)\nPath("c.md").write_text(t)\nPY'
        self.assertEqual(harness.shell_writes(script, "/elsewhere"), {"/r/a/b.py", "/r/c.md"})
        self.assertEqual(harness.shell_writes("sed -i '' 's/x/y/' web.py && echo hi > out.txt 2>/dev/null | tee -a log/t.md", "/w"),
                         {"/w/web.py", "/w/out.txt", "/w/log/t.md"})

    def test_reads_and_arrows_are_not_writes(self):
        self.assertEqual(harness.shell_writes("cat a.py && grep -n x b.py; f = (e) => e.textContent", "/w"), set())

    def test_codex_exec_command_edits_count(self):
        s = harness.parse_codex(transcript([
            codex("session_meta", id="c", cwd="/w"),
            codex("response_item", type="function_call", call_id="x", name="exec_command",
                  arguments=json.dumps({"cmd": "sed -i 's/a/b/' src/app.py", "workdir": "/w"})),
        ]))
        self.assertIn("/w/src/app.py", s["edited"])


class SharedFolders(unittest.TestCase):
    def test_active_chats_in_one_worktree(self):
        old = state.repo_state
        state.repo_state = lambda cwd: {"root": "/r/wt" if "wt" in cwd else "/r"}
        self.addCleanup(setattr, state, "repo_state", old)
        mk = lambda id, cwd, status="active": {"tool": "codex", "id": id, "prompt": id, "title": "", "cwd": cwd, "status": status,
                                                "turn_open": status == "active", "archived": False}
        a, b, worktree, idle = mk("a", "/r/src"), mk("b", "/r"), mk("w", "/r/wt"), mk("i", "/r", status="idle")
        state.mark_shared_folders([a, b, worktree, idle])
        self.assertEqual([c["prompt"] for c in a["shared"]], ["b"])
        self.assertEqual((worktree["shared"], idle["shared"]), ([], []))


class ReviewRuns(unittest.TestCase):
    def test_calls_are_commands_not_mentions(self):
        self.assertTrue(harness.REVIEW_CALL.search('cd /r && out=$(timeout 600 codex exec - < brief.md)'))
        self.assertTrue(harness.REVIEW_CALL.search('agy -p "review it"'))
        for text in ('grep -n agy x.py', 'echo "codex exec"', 'git commit -m "notes on `agy -p` runs"'):
            self.assertFalse(harness.REVIEW_CALL.search(text), text)

    def test_codex_exec_run_is_marked(self):
        s = harness.parse_codex(transcript([codex("session_meta", id="e", cwd="/w", originator="codex_exec", timestamp="2026-12-11T09:00:00Z")]))
        self.assertEqual(s["review_run"], "codex")

    def test_run_listed_under_the_chat_that_started_it(self):
        now = time.time()
        mk = lambda id, calls: {"tool": "claude", "id": id, "agents": [], "review_calls": calls}
        by_prompt = mk("p", [(now - 900, 'codex exec "Review the auth change carefully"')])
        by_time = mk("t", [(now - 60, "codex exec - < brief.md")])
        run = lambda id, prompt: {"tool": "codex", "id": id, "review_run": "codex", "started": now - 30, "ts": now, "mtime": now,
                                  "turn_open": False, "tokens": {}, "messages": [("user", prompt, "")]}
        named, unnamed = run("r1", "Review the auth change carefully"), run("r2", "from a file")
        stray = {**run("r3", "x"), "started": now - 5000}
        state.link_review_runs([by_prompt, by_time], [named, unnamed, stray], now)
        self.assertEqual([a["id"] for a in by_prompt["agents"]], ["r1"])
        self.assertEqual([a["id"] for a in by_time["agents"]], ["r2"])
        self.assertEqual(by_time["agents"][0]["name"], "Codex review")


class Prompts(unittest.TestCase):
    def test_character_references_become_characters(self):
        s = harness.parse_claude(transcript([claude("user", "&#x20;/doctor prompt-audit &amp; more")]))
        self.assertEqual(s["messages"][0][1], " /doctor prompt-audit &amp; more")


class Health(unittest.TestCase):
    def test_failed_read_is_reported_until_it_reads(self):
        path = transcript([codex("event_msg", type="task_started")])  # no session_meta: an unknown format
        common.READ.clear()
        saved = dict(repos.GIT_FAILURES)
        self.addCleanup(lambda: (repos.GIT_FAILURES.clear(), repos.GIT_FAILURES.update(saved)))
        repos.GIT_FAILURES.clear()  # this test is about files
        self.assertIsNone(common._cached(path, harness.parse_codex, "Codex"))
        self.assertEqual(common.FAILED[path][0], "Codex")
        state.check_health(1000)
        self.assertIn("1 file unreadable (ValueError", state._health["Codex"][0])
        self.assertEqual(state.health_problems(1030), {})  # under a minute: maybe a file mid-write
        self.assertIn("Codex", state.health_problems(1061))
        with open(path, "w") as f:
            f.write(json.dumps(codex("session_meta", id="x", cwd="/w")))
        os.utime(path, (2000, 2000))
        common._cached(path, harness.parse_codex, "Codex")
        state.check_health(2000)
        self.assertEqual(state._health, {})

    def test_failed_git_command_is_reported(self):
        saved = dict(repos.GIT_FAILURES)
        self.addCleanup(lambda: (repos.GIT_FAILURES.clear(), repos.GIT_FAILURES.update(saved)))
        repos.GIT_FAILURES.clear()
        folder = tempfile.mkdtemp()
        self.assertIsNone(repos._git(folder, "rev-parse", "--show-toplevel", expected=True))  # not a repository: an answer
        self.assertEqual(repos.GIT_FAILURES, {})
        self.assertIsNone(repos._git(folder, "status", "--porcelain"))
        state.check_health(time.time())
        self.assertIn("1 git command failed", state._health["git"][0])

    def test_git_reads_skip_a_folder_that_is_no_repository(self):
        saved = dict(repos.GIT_FAILURES)
        self.addCleanup(lambda: (repos.GIT_FAILURES.clear(), repos.GIT_FAILURES.update(saved)))
        repos.GIT_FAILURES.clear()
        self.assertEqual(state.list_worktrees([tempfile.mkdtemp()], []), [])
        self.assertEqual(repos.commits_today(tempfile.mkdtemp()), [])
        self.assertEqual(repos.github_repos(tempfile.mkdtemp()), set())
        self.assertEqual(repos.GIT_FAILURES, {})

    def test_broken_settings_file_is_not_absent(self):
        path = os.path.join(TMP.name, "phone-broken.json")
        with open(path, "w") as f:
            f.write("{not json")
        self.addCleanup(common.PROBLEMS.pop, "its file phone-broken.json", None)
        self.assertIsNone(common._read_json(path))
        self.assertIn("its file phone-broken.json", common.PROBLEMS)
        self.assertIsNone(common._read_json(os.path.join(TMP.name, "absent.json")))  # absent: defaults, no problem


class Startup(unittest.TestCase):
    def setUp(self):
        old = startup.HOME
        startup.HOME = tempfile.mkdtemp()  # LaunchAgents go to a scratch folder, never ~/Library
        self.addCleanup(setattr, startup, "HOME", old)

    def test_login_start_writes_and_removes_its_launch_agent(self):
        import plistlib
        self.assertEqual(startup.read_startup(), {"login": False, "tray": False})
        self.assertEqual(startup.save_startup_settings({"login_start": ["1"]}), "")
        with open(startup._launch_agent(startup.SERVER_LABEL), "rb") as f:
            agent = plistlib.load(f)
        self.assertEqual(agent["ProgramArguments"][1], os.path.join(startup.HERE, "sessions.py"))
        self.assertEqual((agent["RunAtLoad"], agent["KeepAlive"]), (True, {"SuccessfulExit": False}))
        self.assertEqual(startup.read_startup()["login"], True)
        startup.save_startup_settings({})
        self.assertEqual(startup.read_startup(), {"login": False, "tray": False})

    def test_summary_for_the_menu_bar(self):
        saved = state._snapshot
        self.addCleanup(setattr, state, "_snapshot", saved)
        base = {"tool": "codex", "title": "", "cwd": "", "archived": False, "detail": "", "prompt": "p"}
        state._snapshot = [{**base, "id": "a", "status": "review", "ts": 2}, {**base, "id": "b", "status": "waiting", "ts": 1, "detail": "Asks you to confirm"},
                           {**base, "id": "c", "status": "idle", "ts": 3}, {**base, "id": "d", "status": "waiting", "ts": 4, "archived": True}]
        summary = state.summarize_status()
        self.assertEqual((summary["counts"]["waiting"], summary["counts"]["review"]), (1, 1))
        self.assertEqual([c["url"] for c in summary["chats"]], ["/s?tool=codex&id=b", "/s?tool=codex&id=a"])
        self.assertEqual((summary["chats"][0]["tool"], summary["chats"][0]["id"]), ("codex", "b"))  # the menu opens it in its app
        self.assertEqual(summary["statuses"]["codex:b"], summary["chats"][0]["status"])


class UnclaimedWork(unittest.TestCase):
    def test_change_goes_to_the_chat_active_after_it(self):
        now = time.time()
        repo = {"root": "/r", "branch": "b", "dirty": set(), "unpushed": {"a.py", "mine.py"}, "committed": {"a.py": now - 600, "mine.py": now - 600}}
        old = state.repo_state
        state.repo_state = lambda cwd: repo
        self.addCleanup(setattr, state, "repo_state", old)
        idle = {"tool": "agy", "id": "i", "cwd": "/r", "archived": False, "ts": now - 86000, "work": []}
        codex_chat = {"tool": "codex", "id": "c", "cwd": "/r", "archived": False, "ts": now - 500, "work": []}
        later = {"tool": "claude", "id": "l", "cwd": "/r", "archived": False, "ts": now, "work": []}
        state.assign_unclaimed([later, idle, codex_chat], {"/r": {"mine.py"}}, now)
        self.assertEqual(idle["work"], [])
        self.assertEqual(codex_chat["work"], [{"root": "/r", "branch": "b", "dirty": [], "unpushed": ["a.py"]}])
        self.assertEqual(later["work"], [])


class Checks(unittest.TestCase):
    def test_retry_after_github_login(self):
        from unittest.mock import patch

        with (patch.object(github, "_accounts", None), patch.object(github, "_search", (0, set(), None)),
              patch.object(github, "PROBLEMS", {}), patch.object(github.time, "time", return_value=1000) as now,
              patch.object(github, "_gh_accounts", side_effect=[{}, {"me": "test"}]) as accounts,
              patch.object(github, "_gh_run") as run):
            run.return_value.returncode = 0
            run.return_value.stdout = "[]"
            github.my_open_prs()
            self.assertIn("GitHub", github.PROBLEMS)
            github.my_open_prs()
            accounts.assert_called_once()
            now.return_value += github.PR_TTL
            github.my_open_prs()
            run.assert_called_once()
            self.assertNotIn("GitHub", github.PROBLEMS)

    def test_partial_account_discovery_does_not_count_as_success(self):
        from subprocess import CompletedProcess
        from unittest.mock import patch

        hosts = {"github.com": [{"login": name, "state": "success"} for name in ("one", "two")]}
        status = CompletedProcess([], 0, json.dumps({"hosts": hosts}))
        token = CompletedProcess([], 0, "test")
        missing = CompletedProcess([], 1, "")
        empty = CompletedProcess([], 0, "[]")
        with (patch.object(github, "_accounts", None), patch.object(github, "_accounts_incomplete", False),
              patch.object(github, "_search", (0, set(), None)), patch.object(github, "PROBLEMS", {}),
              patch.object(github.time, "time", return_value=1000) as now,
              patch.object(github, "_gh_run", side_effect=[status, token, missing, empty, status, token, token, empty, empty])):
            self.assertIsNone(github.my_open_prs()[1])
            self.assertIn("gh auth status", github.PROBLEMS["GitHub"])
            now.return_value += github.PR_TTL
            self.assertEqual(github.my_open_prs()[1], now.return_value)
            self.assertNotIn("GitHub", github.PROBLEMS)

    def test_manual_retry_bypasses_github_caches(self):
        import threading
        from unittest.mock import patch

        retry = threading.Event()
        retry.set()
        with (patch.object(state, "github_retry", retry), patch.object(retry, "wait", side_effect=StopIteration),
              patch.object(state, "_snapshot", []), patch.object(state, "_open_prs"), patch.object(state, "_prs_today"),
              patch.object(state, "prs_refreshed_at", None), patch.object(state, "prs_refresh_failed", False),
              patch.object(github, "_accounts", {"old": "test"}), patch.object(github, "_pr_cache", {1: None}),
              patch.object(github, "_search", (time.time(), set(), None)), patch.object(github, "_today", (time.time(), time.strftime("%Y-%m-%d"), [])),
              patch.object(github, "PROBLEMS", {"GitHub": "error"}), patch.object(github, "_gh_accounts", return_value={"new": "test"}),
              patch.object(github, "_gh_run") as run):
            run.return_value.returncode = 0
            run.return_value.stdout = "[]"
            with self.assertRaises(StopIteration):
                state.watch_prs()
            self.assertFalse(retry.is_set())
            self.assertIsNotNone(state.prs_refreshed_at)
            self.assertEqual(github.my_logins(), {"new"})
            self.assertEqual(run.call_count, 3)
            self.assertFalse(github._pr_cache)
            self.assertNotIn("GitHub", github.PROBLEMS)

    def test_pr_refresh_time_survives_cache_hits_and_failures(self):
        from unittest.mock import patch

        with (patch.object(state, "_snapshot", []), patch.object(state, "_open_prs", None),
              patch.object(state, "prs_refreshed_at", None), patch.object(state, "prs_refresh_failed", False),
              patch.object(github, "_accounts", {"me": "test"}), patch.object(github, "_search", (0, set(), None)),
              patch.object(github, "PROBLEMS", {}), patch.object(github.time, "time", return_value=1000) as now,
              patch.object(github, "_gh_run") as run, patch.object(state, "pull_requests", return_value=[]) as details):
            run.return_value.returncode = 0
            run.return_value.stdout = "[]"
            for moment in (1000, 1030):
                now.return_value = moment
                state.refresh_open_prs()
                self.assertEqual(state.prs_refreshed_at, 1000)
                self.assertFalse(state.prs_refresh_failed)
            run.assert_called_once()
            for code in (1, 0):
                now.return_value += github.PR_TTL
                run.return_value.returncode = code
                run.return_value.stderr = "offline"
                run.return_value.stdout = '[{"repository":{"nameWithOwner":"org/repo"},"number":1}]'
                details.return_value = [] if code else [None]
                state.refresh_open_prs()
                self.assertTrue(state.prs_refresh_failed)
                self.assertEqual(state.prs_refreshed_at, 1000)

    def test_github_retry_command_failure(self):
        import threading
        from unittest.mock import patch

        retry = threading.Event()
        retry.set()
        with (patch.object(state, "github_retry", retry),
              patch.object(state, "_snapshot", []), patch.object(state, "reset_github_cache"),
              patch.object(state, "collect_open_prs", side_effect=FileNotFoundError),
              patch.object(state, "prs_refresh_failed", False),
              patch.object(state, "PROBLEMS", {"GitHub": "login failed"}), patch("builtins.print")):
            state.refresh_open_prs()
            self.assertFalse(retry.is_set())
            self.assertIn("FileNotFoundError", state.PROBLEMS["GitHub"])

    def test_rerun_replaces_failure(self):
        old = {"workflowName": "CI", "name": "test", "status": "COMPLETED", "conclusion": "FAILURE", "startedAt": "1"}
        new = {**old, "conclusion": "SUCCESS", "startedAt": "2"}
        self.assertEqual(github._checks([new, old]), "passing")

    def test_states(self):
        self.assertEqual(github._checks([{"name": "a", "status": "IN_PROGRESS"}]), "pending")
        self.assertEqual(github._checks([{"context": "ci", "state": "ERROR"}]), "failing")
        self.assertEqual(github._checks([]), "")


def varint(n):
    out = b""
    while n >= 0x80:
        out += bytes([n & 0x7F | 0x80])
        n >>= 7
    return out + bytes([n])


def pb(number, payload):
    """One length-delimited protobuf field."""
    return varint(number << 3 | 2) + varint(len(payload)) + payload


class AntigravitySummary(unittest.TestCase):
    def step(self, policy):
        arg = lambda k, v: pb(1, pb(1, k) + pb(2, v))
        step = (b"\x08\x84\x01" + pb(5, b"\x18\x02" + pb(4, pb(1, b"call_1") + pb(2, b"run_command"))
                                    + pb(34, pb(4, policy) + pb(5, b"It stops a running dev server.")))
                + pb(140, arg(b"CommandLine", b"make test") + arg(b"toolSummary", b"Run tests")))
        return pb(8, pb(1, step) + b"\x10\x9e\x02")

    def test_step_waiting_for_approval(self):
        self.assertEqual(harness.approval_request(pb(1, b"x") + b"\x10\x9f\x02" + self.step(b"ask")),
                         "run_command make test\nIt stops a running dev server.")

    def test_mcp_tool_step(self):
        arg = lambda k, v: pb(1, pb(1, k) + pb(2, v))
        step = (pb(5, pb(4, pb(1, b"call_2") + pb(2, b"call_mcp_tool")) + b"\xb0\x02\x03")
                + pb(140, arg(b"Arguments", b'{"value":"x"}') + arg(b"ServerName", b"devtools") + arg(b"ToolName", b"fill")))
        self.assertEqual(harness.approval_request(pb(8, pb(1, step))), 'call_mcp_tool devtools/fill\n{"value":"x"}')

    def test_no_pending_step(self):
        self.assertEqual(harness.approval_request(pb(1, b"x") + b"\x10\x9f\x02"), "")
        self.assertEqual(harness.approval_request(None), "")
        self.assertEqual(harness.approval_request(b"\x0a\x05ab"), "")  # cut short


class Questions(unittest.TestCase):
    ASK = {"questions": [{"question": "Which repo?", "header": "Repo", "multiSelect": False,
                          "options": [{"label": "api", "description": "Python"}, {"label": "web"}]}]}

    def test_question_tool_text(self):
        self.assertEqual(harness.question_text(self.ASK), "Which repo?\n  • api: Python\n  • web")
        self.assertEqual(harness.question_text(json.dumps(self.ASK)), harness.question_text(self.ASK))  # Codex passes JSON text
        self.assertTrue(harness.question_text({"plan": "1. Do it"}).endswith("1. Do it"))

    def test_unanswered_question_until_answered(self):
        lines = [claude("user", "Go"), claude("assistant", [tool_use("AskUserQuestion", **self.ASK)], "tool_use")]
        self.assertTrue(harness.parse_claude(transcript(lines))["question"].startswith("Which repo?"))
        self.assertEqual(harness.parse_claude(transcript(lines + [claude("user", tool_result())]))["question"], "")

    def test_antigravity_approval_is_the_question(self):
        s = {"status": "waiting", "detail": "Waiting for your approval", "question": "", "approval": "run_command make test", "messages": []}
        self.assertEqual(state.waiting_question(s), "run_command make test")
        self.assertEqual(state.waiting_reason({"pending": [], "ask": "", "approval": "x", "messages": []}, 0), "Waiting for your approval")

    def test_chat_page_follows_its_status(self):
        s = {"messages": [], "status": "active", "detail": "", "question": "", "archived": False}
        self.assertNotEqual(state.chat_version(s), state.chat_version({**s, "status": "waiting", "detail": "Asked you a question"}))

    def test_last_paragraph_when_no_question_tool(self):
        s = {"status": "waiting", "detail": "Asked you a question", "question": "", "approval": "", "app_request": None,
             "messages": [("assistant", "Found two bugs.\n\nFix both now, or only the first?", "")]}
        self.assertEqual(state.waiting_question(s), "Fix both now, or only the first?")
        self.assertEqual(state.waiting_question({**s, "detail": "Fix both now, or only the first?"}), "")  # same as the reason
        self.assertEqual(state.waiting_question({**s, "status": "idle", "detail": ""}), "")


class Archive(unittest.TestCase):
    def setUp(self):
        self.old = state.HIDDEN_FILE
        state.HIDDEN_FILE = os.path.join(TMP.name, "archived.json")
        self.addCleanup(setattr, state, "HIDDEN_FILE", self.old)

    def test_old_list_file_still_reads(self):
        with open(state.HIDDEN_FILE, "w") as f:
            json.dump(["claude:a"], f)
        self.assertEqual(state.hidden(), {"claude:a": 0})
        state.prune_marks([{"tool": "claude", "id": "a"}], time.time())
        self.assertEqual(state.hidden(), {"claude:a": 0})  # still on the page: kept

    def test_prune_drops_only_old_and_gone(self):
        day = time.time() - state.RECENT - 60
        keys = {"claude:old-gone": day, "claude:old-here": day, "claude:new": time.time()}
        state._save_hidden(keys)
        state.prune_marks([{"tool": "claude", "id": "old-here"}], time.time())
        self.assertEqual(sorted(state.hidden()), ["claude:new", "claude:old-here"])


class Reviewed(unittest.TestCase):
    def setUp(self):
        old = state.REVIEWED_FILE
        state.REVIEWED_FILE = os.path.join(TMP.name, "reviewed.json")
        self.addCleanup(setattr, state, "REVIEWED_FILE", old)

    def test_review_form_rechecks_the_current_revision(self):
        from io import BytesIO
        from unittest.mock import patch
        old = dict(tool="codex", id="sample", ts=100, status="review", archived=False)
        body = b"tool=codex&id=sample&stamp=100"
        handler = web.Handler.__new__(web.Handler)
        host = f"localhost:{web.PORT}"
        handler.headers = {"Host": host, "Origin": "http://" + host, "Content-Length": str(len(body))}
        handler.path = "/reviewed"
        handler.rfile = BytesIO(body)
        with patch.object(state, "_snapshot", [old]), patch.object(state, "all_sessions", return_value=[dict(old, ts=101)]), patch.object(handler, "_send") as send:
            handler.do_POST()
            self.assertEqual(send.call_args.args[0], 409)
            self.assertNotIn("codex:sample", state.reviewed())

    def test_batch_checks_all_revisions_before_writing(self):
        chats = [dict(tool="claude", id=name, ts=123.25, status="review") for name in ("one", "two")]
        targets = {"claude:one": "123.25", "claude:two": "123.25"}
        stale = {**targets, "claude:two": "123.24"}
        self.assertFalse(state.review_batch(chats, stale, "reviewed"))
        self.assertFalse(state.review_batch(chats[:1], targets, "reviewed"))
        self.assertNotIn("claude:one", state.reviewed())
        self.assertTrue(state.review_batch(chats, targets, "reviewed"))
        self.assertFalse(state.review_batch(chats, targets, "later"))
        self.assertFalse(state.review_batch(chats, stale, "undo-reviewed"))
        self.assertEqual(state.reviewed()["claude:one"], 123.25)
        self.assertTrue(state.review_batch(chats, targets, "undo-reviewed"))
        self.assertNotIn("claude:two", state.reviewed())
        self.assertTrue(state.review_batch(chats, targets, "later"))
        self.assertFalse(state.review_batch(chats, targets, "undo-reviewed"))
        self.assertTrue(state.review_batch(chats, targets, "undo-later"))
        self.assertNotIn("later:claude:one", state.reviewed())

    def test_cleared_until_newer_activity(self):
        now = time.time()
        s = {"tool": "claude", "id": "a", "ts": now - 60, "status": "review", "detail": "Ready"}
        self.assertTrue(state.review_batch([s], {"claude:a": None}, "reviewed", single=True))
        state.apply_reviewed([s], now)
        self.assertEqual(s["status"], "idle")
        later = {**s, "ts": now, "status": "review", "detail": "Ready again"}  # the agent did more
        state.apply_reviewed([later], now)
        self.assertEqual((later["status"], later["detail"]), ("review", "Ready again"))

    def test_defer_and_reopen(self):
        chat = dict(tool="claude", id="pending", ts=time.time(), status="review")
        self.assertTrue(state.review_batch([chat], {"claude:pending": str(chat["ts"])}, "later", single=True))
        copy = chat.copy()
        state.apply_reviewed([copy], time.time())
        self.assertEqual(copy["review_choice"], "later")
        self.assertTrue(state.review_batch([copy], {"claude:pending": str(copy["ts"])}, "reopen", single=True))
        state.apply_reviewed([chat], time.time())
        self.assertEqual(chat["status"], "review")

    def test_marks_of_chats_gone_for_a_day_are_forgotten(self):
        state._save_reviewed({"claude:old": time.time() - state.RECENT - 60, "claude:here": 0})
        state.prune_marks([{"tool": "claude", "id": "here"}], time.time())
        self.assertEqual(list(state.reviewed()), ["claude:here"])


class Notices(unittest.TestCase):
    def test_pull_request_alerts(self):
        pr = {"repo": "o/r", "number": 7, "title": "Fix", "checks": "failing", "review": "CHANGES_REQUESTED"}
        found = state.notices([], [(pr, [])])
        self.assertEqual(found[("pr", "o/r", 7, "failing")], ("Pull request: checks failing", "o/r#7 Fix", "Pull request checks failing · o/r#7"))
        self.assertIn(("pr", "o/r", 7, "CHANGES_REQUESTED"), found)
        self.assertEqual(state.notices([], [({**pr, "checks": "passing", "review": "APPROVED"}, [])]), {})
        self.assertEqual(state.notices([], None), {})

    def test_chat_notices(self):
        s = {"tool": "codex", "id": "c1", "title": "First", "prompt": "T", "cwd": "/r/w", "status": "waiting",
             "detail": "Asked you a question", "overlap": {}, "shared": []}
        self.assertEqual(list(state.notices([s], []).values()), [("Codex: Asked you a question", "T", "Waiting for you · w")])

    def test_phone_gets_only_the_brief_line_unless_full(self):
        import http.server, threading as th
        got = []

        class Hook(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append((json.loads(self.rfile.read(int(self.headers["Content-Length"]))), self.headers.get("Authorization")))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Hook)
        th.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        old = alerts.PHONE_FILE
        alerts.PHONE_FILE = os.path.join(TMP.name, "phone.json")
        self.addCleanup(setattr, state, "PHONE_FILE", old)
        self.assertIsNone(alerts.send_phone("t", "secret prompt", "Waiting for you · app"))  # no file: off
        for full in (False, True):
            with open(alerts.PHONE_FILE, "w") as f:
                json.dump({"topic": "me", "server": f"http://127.0.0.1:{server.server_port}", "token": "tk", "full": full}, f)
            alerts.send_phone("Codex: Push it?", "secret prompt", "Waiting for you · app").join(5)
        self.assertEqual(got[0], ({"topic": "me", "title": "Agent sessions", "message": "Waiting for you · app"}, "Bearer tk"))
        self.assertEqual(got[1][0]["message"], "secret prompt")

        def write(**config):
            with open(alerts.PHONE_FILE, "w") as f:
                json.dump({"topic": "me", "server": f"http://127.0.0.1:{server.server_port}", **config}, f)

        write(kinds=["pr"])
        self.assertIsNone(alerts.send_phone("t", "m", "Waiting for you · app", "wait"))  # kept on the Mac
        alerts.send_phone("t", "m", "Pull request checks failing · o/r#1", "pr").join(5)
        self.assertEqual(got[-1][0]["message"], "Pull request checks failing · o/r#1")
        write(quiet=["00:00", "23:59:59"])  # quiet all day: held
        self.assertIsNone(alerts.send_phone("t", "m", "Waiting for you · app", "wait"))
        self.assertIsNone(alerts.send_phone("t", "m", "Waiting for you · web", "wait"))
        self.assertIsNone(alerts.flush_phone())  # still quiet
        from datetime import datetime
        write(quiet=["22:00", "08:00"])
        alerts.flush_phone(datetime(2026, 12, 12, 9, 0)).join(5)
        self.assertEqual(got[-1][0]["message"], "While quiet: 2 Waiting for you")

    def test_recent_notices_for_open_pages(self):
        saved = list(alerts._recent)
        self.addCleanup(lambda: alerts._recent.__setitem__(slice(None), saved))
        alerts._recent.clear()
        self.assertEqual(alerts.recent(None), {"latest": 0, "notices": []})
        alerts.remember("Codex: Waiting", "Fix it?", "wait", state.notice_url(("codex", "c 1", "wait", "")))
        alerts.remember("Pull request: checks failing", "o/r#7", "pr", state.notice_url(("pr", "o/r", 7, "failing")))
        first = alerts._recent[0]["id"]
        self.assertEqual(alerts.recent(None)["notices"], [])  # a page that saw nothing yet counts from now
        self.assertEqual([n["url"] for n in alerts.recent(first - 1)["notices"]], ["/s?tool=codex&id=c%201", "https://github.com/o/r/pull/7"])
        self.assertEqual(len(alerts.recent(first)["notices"]), 1)

    def test_mac_settings(self):
        ran = []
        old_run, old_file = state.subprocess.run, alerts.MAC_FILE
        state.subprocess.run = lambda args, **kw: ran.append(args[-1])
        alerts.MAC_FILE = os.path.join(TMP.name, "mac.json")
        self.addCleanup(setattr, state.subprocess, "run", old_run)
        self.addCleanup(setattr, state, "MAC_FILE", old_file)
        self.assertTrue(alerts.mac_alert("T", "M", "wait"))  # no file: on, all kinds, with a sound
        self.assertIn('sound name "Glass"', ran[-1])
        alerts.save_mac_settings({"mac_on": ["1"], "mac_kinds": ["pr"]})
        self.assertEqual(json.load(open(alerts.MAC_FILE)), {"sound": False, "kinds": ["pr"]})
        self.assertFalse(alerts.mac_alert("T", "M", "wait"))
        self.assertTrue(alerts.mac_alert("T", "M", "pr"))
        self.assertNotIn("sound name", ran[-1])
        alerts.save_mac_settings({"mac_on": [""], "mac_sound": [""]})  # an empty value is off, as an absent one
        self.assertEqual(json.load(open(alerts.MAC_FILE))["off"], True)
        alerts.save_mac_settings({})
        self.assertFalse(alerts.mac_alert("T", "M", "pr"))  # off
        alerts.save_mac_settings({"mac_on": ["1"], "mac_sound": ["1"], "mac_kinds": list(alerts.PHONE_KINDS)})
        self.assertFalse(os.path.exists(alerts.MAC_FILE))  # all defaults: no file

    def test_mac_app_shows_alerts_while_it_listens(self):
        ran = []
        old_run, old_file, old_app = state.subprocess.run, alerts.MAC_FILE, dict(alerts._mac_app)
        state.subprocess.run = lambda args, **kw: ran.append(args[-1])
        alerts.MAC_FILE = os.path.join(TMP.name, "mac-none.json")
        self.addCleanup(setattr, state.subprocess, "run", old_run)
        self.addCleanup(setattr, state, "MAC_FILE", old_file)
        self.addCleanup(alerts._mac_app.update, old_app)
        alerts._mac_app.update(seen=0, allowed=False)
        chat = state.notice_chat(("codex", "c1", "wait", ""))
        self.assertTrue(alerts.mac_alert("Codex: Waiting", "Fix it?", "wait", "/s?tool=codex&id=c1", chat))
        self.assertEqual(len(ran), 1)  # no app: osascript shows it
        alerts.note_mac_app(False)
        self.assertEqual(alerts.mac_app_status(), "not_allowed")
        alerts.mac_alert("Codex: Waiting", "Fix it?", "wait", "/s?tool=codex&id=c1", chat)
        self.assertEqual(len(ran), 2)  # the app may not notify: osascript still shows it
        alerts.note_mac_app(True)
        alerts.mac_alert("Codex: Waiting", "Fix it?", "wait", "/s?tool=codex&id=c1", chat)
        self.assertEqual(len(ran), 2)  # the app listens: it shows this one
        self.assertEqual({k: alerts._recent[-1][k] for k in ("chat", "mac", "sound")}, {"chat": {"tool": "codex", "id": "c1"}, "mac": True, "sound": True})
        self.assertEqual(alerts.mac_app_status(time.time() + 60), "not_running")  # it stopped asking: osascript again

    def test_quiet_hours_cross_midnight(self):
        from datetime import datetime
        night = {"quiet": ["22:00", "08:00"]}
        self.assertTrue(alerts._quiet(night, datetime(2026, 1, 1, 23, 30)))
        self.assertTrue(alerts._quiet(night, datetime(2026, 1, 1, 7, 59)))
        self.assertFalse(alerts._quiet(night, datetime(2026, 1, 1, 8, 0)))
        self.assertFalse(alerts._quiet({}, datetime(2026, 1, 1, 3, 0)))

    def test_antigravity_opens_by_its_link(self):
        from unittest import mock
        with mock.patch.object(state.subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertTrue(state.open_in_app({"tool": "agy", "id": "a", "cwd": TMP.name}))
        run.assert_called_once_with(["open", "antigravity://show"])  # "open -a" stays behind a full-screen browser


if __name__ == "__main__":
    unittest.main()
