"""Cases found in real use, each kept as a fixture in the harness's own format with made-up content.
The whole scan (state.all_sessions) runs on a fake home folder built from tests/fixtures/home and
an Antigravity database made here; each case's status, question, prompt and sub-agents are checked.
In the fixtures, @-N@ stands for N seconds before the test runs.
Run: python3 -m unittest discover tests"""
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import common, harness, state  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "home")
AGE = re.compile(r"@-(\d+)@")


def varint(n):
    out = b""
    while n >= 0x80:
        out += bytes([n & 0x7F | 0x80])
        n >>= 7
    return out + bytes([n])


def pb(number, payload):
    """One length-delimited protobuf field."""
    return varint(number << 3 | 2) + varint(len(payload)) + payload


def pb_int(number, value):
    return varint(number << 3) + varint(value)


def build_home(now):
    """Copy the fixtures into a fresh folder with real times; each file's time is its newest line's."""
    home = tempfile.mkdtemp()
    for folder, _, names in os.walk(FIXTURES):
        for name in names:
            source = os.path.join(folder, name)
            target = os.path.join(home, os.path.relpath(source, FIXTURES))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(source) as f:
                text = f.read()
            ages = [int(n) for n in AGE.findall(text)]
            with open(target, "w") as f:
                f.write(AGE.sub(lambda m: datetime.fromtimestamp(now - int(m[1]), timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"), text))
            newest = now - min(ages, default=60)
            os.utime(target, (newest, newest))
    write_antigravity(home, now)
    return home


def write_antigravity(home, now):
    """Antigravity's summaries database, with the columns and raw_summary fields the real one has."""
    folder = os.path.join(home, ".gemini", "antigravity")
    os.makedirs(folder)
    con = sqlite3.connect(os.path.join(folder, "conversation_summaries.db"))
    con.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, title TEXT, preview TEXT, workspace_uris TEXT,"
                " last_modified_time TEXT, step_count INTEGER, status TEXT, raw_summary BLOB, not_fully_idle INTEGER, nesting_depth INTEGER,"
                " parent_conversation_id TEXT, agent_name TEXT, source TEXT, last_user_input_step_index INTEGER)")
    arg = lambda key, value: pb(1, pb(1, key) + pb(2, value))
    # A shell command waiting for you to allow it (policy "ask", with a reason) ...
    command = (pb(5, pb(4, pb(1, b"call_1") + pb(2, b"run_command")) + pb(34, pb(4, b"ask") + pb(5, b"It stops a running dev server.")))
               + pb(140, arg(b"CommandLine", b"make test")))
    # ... and an MCP tool call waiting too, with no policy block at all.
    mcp = pb(5, pb(4, pb(1, b"call_2") + pb(2, b"call_mcp_tool"))) + pb(140, arg(b"ServerName", b"devtools") + arg(b"ToolName", b"fill")
                                                                         + arg(b"Arguments", b'{"value":"x"}'))
    when = lambda age: datetime.fromtimestamp(now - age, timezone.utc).strftime("%Y-%m-%d %H:%M:%S.000000+00:00")
    rows = [
        ("agy-approval", "Update the profile screen", "RUNNING", pb(8, pb(1, command)), 1, 0, "", "", "", 5, 400),
        ("agy-mcp", "Fill the form", "RUNNING", pb(8, pb(1, mcp)), 1, 0, "", "", "", 5, 100),
        # A chat whose own status is IDLE while a sub-agent it started runs: not_fully_idle says so.
        ("agy-parent", "Add text markup", "IDLE", b"", 1, 0, "", "", "", 5, 60),
        ("agy-reviewer", "", "RUNNING", b"", 1, 1, "agy-parent", "reviewer", "", -1, 30),
        # A one-shot agy -p run a Claude chat started: source CLI, no turn of yours; start time at 7.1.
        ("agy-headless", "", "IDLE", pb(7, pb_int(1, int(now - 95))), 0, 0, "", "", "CORTEX_TRAJECTORY_SOURCE_CLI", -1, 60),
    ]
    for cid, title, status, raw, busy, depth, parent, agent, source, last_input, age in rows:
        preview = "/plan Review the cache layer once" if cid == "agy-headless" else title
        con.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (cid, title, preview, '["file:///work/app"]', when(age), 10, f"CASCADE_RUN_STATUS_{status}", raw, busy, depth,
                     parent, agent, source, last_input))
    con.commit()
    con.close()


class RealCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.now = time.time()
        cls.home = build_home(cls.now)
        cls.saved = {(m, n): getattr(m, n) for m in (state, harness) for n in ("HOME",)}
        cls.saved.update({(state, n): getattr(state, n) for n in ("HIDDEN_FILE", "REVIEWED_FILE")})
        for module in (state, harness):
            module.HOME = cls.home
        state.HIDDEN_FILE = os.path.join(cls.home, "archived.json")
        state.REVIEWED_FILE = os.path.join(cls.home, "reviewed.json")
        cls.chats = {f"{s['tool']}:{s['id']}": s for s in state.all_sessions()}

    @classmethod
    def tearDownClass(cls):
        for (module, name), value in cls.saved.items():
            setattr(module, name, value)
        shutil.rmtree(cls.home)

    def status(self, key):
        s = self.chats[key]
        return s["status"], s["detail"]

    def agents(self, key):
        return [(a["name"], a["task"], a["running"]) for a in self.chats[key]["agents"]]

    def test_every_file_reads(self):
        self.assertEqual({path: error for path, error in common.FAILED.items() if path.startswith(self.home)}, {})

    # Codex
    def test_codex_request_to_confirm_leads_the_message(self):
        self.assertEqual(self.status("codex:codex-confirm"), ("waiting", "Asks you to confirm"))
        self.assertTrue(self.chats["codex:codex-confirm"]["question"].startswith("Please confirm **`v1.2.3`**"))

    def test_codex_request_to_act(self):
        self.assertEqual(self.status("codex:codex-sign-in"), ("waiting", "Needs you to act"))

    def test_codex_app_waiting_for_approval(self):
        self.assertEqual(self.status("codex:codex-app-approval"), ("waiting", "Waiting for your approval"))
        self.assertEqual(self.chats["codex:codex-app-approval"]["question"], "Let Codex use TextEdit?\nPreparing a text backup")

    def test_codex_app_that_just_started_opening_is_active(self):
        s = {**self.chats["codex:codex-app-approval"], "app_request": (self.now - 5, "Let Codex use TextEdit?"), "mtime": self.now - 5}
        self.assertEqual(state.chat_status(s, self.now, None), ("active", ""))

    def test_codex_async_question_waits_until_you_reply(self):
        # request_user_input_async gets its result at once and the agent works on; your reply comes later as a user message.
        self.assertEqual(self.status("codex:codex-async-question"), ("waiting", "Asked you a question"))
        self.assertEqual(self.chats["codex:codex-async-question"]["question"],
                         "Should I open the installer after review?\n  • Leave the changes in the workspace\n  • Open the installer")

    def test_codex_advice_is_not_a_request(self):
        self.assertEqual(self.status("codex:codex-advice"), ("idle", ""))

    def test_codex_drafted_message_sign_off_is_not_a_question(self):
        self.assertEqual(self.status("codex:codex-draft-message"), ("idle", ""))

    def test_codex_sub_agent_under_its_chat_from_its_task(self):
        self.assertEqual(self.agents("codex:codex-parent"), [("Kant · reviewer", "required copy review", True)])
        child = self.chats["codex:codex-parent"]["agents"][0]["session"]
        self.assertEqual(child["messages"][0], ("user", "Review the caller's scope independently.", child["messages"][0][2]))
        self.assertNotIn("codex:codex-child", self.chats)

    def test_codex_guardian_check_is_left_out(self):
        self.assertNotIn("codex:codex-guardian", self.chats)
        self.assertFalse(any(a["id"] == "codex-guardian" for s in self.chats.values() for a in s["agents"]))

    def test_codex_shell_edit_counts(self):
        self.assertIn("/work/app/src/flags.py", self.chats["codex:codex-shell-edit"]["edited"])

    # Claude Code and the desktop app
    def test_claude_wrap_up_question_waits(self):
        self.assertEqual(self.status("claude:claude-wrapup"), ("waiting", "Push it to main?"))

    def test_claude_reply_sent_while_the_agent_works_answers_the_question(self):
        self.assertEqual(self.status("claude:claude-queued"), ("active", ""))
        self.assertEqual(self.chats["claude:claude-queued"]["prompt"], "Yes, ship it")

    def test_claude_prompt_after_an_app_reminder_answers_the_question(self):
        self.assertEqual(self.status("claude:claude-fork"), ("idle", ""))
        self.assertIn("how to add DNS", [text for role, text, _ in self.chats["claude:claude-fork"]["messages"] if role == "user"])

    def test_claude_note_is_not_your_prompt_and_split_usage_counts_once(self):
        s = self.chats["claude:claude-notes"]
        self.assertEqual(s["prompt"], "Fix the login form")
        self.assertIn("note", [role for role, _, _ in s["messages"]])
        self.assertEqual(sum(total for total, _ in s["tokens"].values()), 2000)

    def test_claude_running_sub_agent(self):
        self.assertEqual(self.agents("claude:claude-subagent"), [("reviewer", "Review the diff", True)])

    def test_review_runs_listed_under_the_chat_that_started_them(self):
        names = {(a["name"], a["task"]) for a in self.chats["claude:claude-reviews"]["agents"]}
        self.assertEqual(names, {("Codex review", "Review the auth change for regressions"), ("Antigravity review", "/plan Review the cache layer once")})
        self.assertNotIn("codex:codex-exec", self.chats)
        self.assertNotIn("agy:agy-headless", self.chats)

    def test_review_held_while_a_background_review_command_runs(self):
        # codex exec --ephemeral writes no session file: the transcript's own record of the background command is all there is.
        self.assertEqual(self.status("claude:claude-bg-review"), ("idle", ""))
        self.assertEqual(self.status("claude:claude-bg-review-done"), ("review", "Finished: 1 file changed since your last message"))

    def test_review_held_while_a_background_command_runs(self):
        # The turn ended, but its test run goes on: the chat will continue when it ends. A stopped command sends no notification.
        self.assertEqual(self.status("claude:claude-bg-script"), ("idle", ""))
        self.assertEqual(self.status("claude:claude-bg-script-stopped"), ("review", "Finished: 1 file changed since your last message"))

    def test_desktop_review_held_while_its_side_session_works(self):
        self.assertEqual(self.status("claude:claude-side"), ("active", ""))
        self.assertEqual((self.chats["claude:claude-parent"]["status"], self.chats["claude:claude-parent"]["children"]), ("idle", 1))

    def test_desktop_summary_waits_until_you_open_the_chat(self):
        # The app judges "blocked" from the turn's text and keeps it after you settle the matter in another chat.
        self.assertEqual(self.status("claude:claude-blocked"), ("waiting", "your word on committing"))
        self.assertEqual(self.status("claude:claude-blocked-opened"), ("idle", ""))

    # Antigravity
    def test_antigravity_command_waiting_for_approval(self):
        self.assertEqual(self.status("agy:agy-approval"), ("waiting", "Waiting for your approval"))
        self.assertEqual(self.chats["agy:agy-approval"]["question"], "run_command make test\nIt stops a running dev server.")

    def test_antigravity_mcp_call_waiting_for_approval(self):
        self.assertEqual(self.status("agy:agy-mcp"), ("waiting", "Waiting for your approval"))
        self.assertTrue(self.chats["agy:agy-mcp"]["question"].startswith("call_mcp_tool devtools/fill"))

    def test_antigravity_chat_active_while_its_sub_agent_runs(self):
        self.assertEqual(self.status("agy:agy-parent"), ("active", ""))
        self.assertEqual(self.agents("agy:agy-parent"), [("reviewer", "", True)])


if __name__ == "__main__":
    unittest.main()
