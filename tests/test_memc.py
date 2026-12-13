import subprocess
import tempfile
import unittest
from unittest.mock import patch

import memc
from repos import repository_digest


class ConnectionTests(unittest.TestCase):
    def test_worktrees(self):
        with tempfile.TemporaryDirectory() as root:
            subprocess.run(["git", "init", "-q", root], check=True)
            subprocess.run(["git", "-C", root, "-c", "user.name=test", "-c", "user.email=t@example.org",
                            "commit", "-qm", "test", "--allow-empty"], check=True)
            subprocess.run(["git", "-C", root, "worktree", "add", "-q", "--detach", root+"/other"], check=True)
            self.assertTrue(repository_digest(root))
            self.assertEqual(repository_digest(root), repository_digest(root+"/other"))

    def test_metadata(self):
        with patch.object(memc, "repository_digest", return_value="digest"):
            rows = memc.metadata([dict(cwd="/tmp", tool="codex", id="sid", status="waiting", tokens_today=[1234, 500], prompt="secret")])
        self.assertEqual(rows, [{"project":"digest", "key":"codex:sid", "status":"waiting", "files":[], "tokens":1234}])

    def test_absent(self):
        with patch.object(memc, "endpoints", return_value=[]):
            memc.refresh(lambda: self.fail("Unexpected scan"))
        self.assertEqual(memc.projects(), {})

    def test_expired_target(self):
        with patch.object(memc, "_feed", (0, "old", {})), patch.object(memc, "exchange") as send:
            self.assertFalse(memc.open_target("a"*64))
            send.assert_not_called()

    def test_subagent_identity(self):
        agent = dict(id="child", running=False, tokens_today=0, session=dict(cwd="/child", tool="codex"))
        with patch.object(memc, "repository_digest", side_effect=lambda path: path):
            rows = memc.metadata([dict(cwd="/parent", tool="claude", id="sid", status="active", agents=[agent])])
        self.assertEqual(rows[1], dict(key="codex:child", project="/child", status="idle", parent="claude:sid", tokens=0))

    def test_relative_overlaps(self):
        session = dict(cwd="/app", overlap={"a": {"files": ["/app/b.py", "/another/secret", "/app/../x"]}})
        with patch.object(memc, "repository_root", return_value="/app"):
            self.assertEqual(memc.overlaps(session), ["b.py"])

    def test_finish_only_for_ready_sessions(self):
        from test_pages import chat, web
        for status in ("review", "active", "waiting", "idle"):
            page = web.session_page(chat("id", "Prompt", status=status)).split("</article>")[0]
            self.assertIn("data-memory='claude:id'", page)
            self.assertEqual(" data-review hidden" in page, status == "review")

    def test_overlap_with_symlinked_parent(self):
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root/"app").mkdir()
            (root/"alias").symlink_to(root/"app")
            session = dict(cwd=str(root/"app"), overlap={"peer": {"files":[str(root/"alias"/"billing.py")]}})
            with patch.object(memc, "repository_root", return_value=str(root/"app")):
                self.assertEqual(memc.overlaps(session), ["billing.py"])

    def test_unrelated_response_is_ignored(self):
        with patch.object(memc, "endpoints", return_value=["test"]), patch.object(memc, "exchange",
                return_value={"projects":{"unknown":{"sessions":{}}}}):
            memc.refresh(lambda: [])
        self.assertEqual(memc.projects(), {})

    def test_local_actions_require_the_page_origin(self):
        from http.client import HTTPConnection
        from http.server import HTTPServer
        from threading import Thread
        import web
        with HTTPServer(("127.0.0.1", 0), web.Handler) as server, patch.object(web, "PORT", 0):
            web.PORT = server.server_port
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                local = "http://127.0.0.1:" + str(web.PORT)
                with patch.object(memc, "open_target", return_value=True) as launch:
                    for origin, flag, expected in [(local, "0", 403), ("http://example.org", "1", 403), (local, "1", 403)]:
                        client = HTTPConnection("127.0.0.1", web.PORT, timeout=3)
                        client.request("POST", "/memory/open", "key=example",
                                       {"Origin": origin, "X-Agent-Sessions": flag})
                        response = client.getresponse()
                        self.assertEqual(response.status, expected)
                        response.read()
                        client.close()
                    launch.assert_not_called()
                    def post(path, credential="", body=""):
                        client = HTTPConnection("127.0.0.1", web.PORT, timeout=3)
                        client.request("POST", path, body, {"Origin":local, "X-Agent-Sessions":"1",
                                                         "X-Memory-Access":credential})
                        response = client.getresponse()
                        data = response.read()
                        client.close()
                        return response.status, data
                    with patch.object(memc, "projects", return_value={"sample":"private"}):
                        status, data = post("/integration","wrong")
                        self.assertEqual(status,403)
                        self.assertNotIn(b"private",data)
                        with patch.object(memc, "redeem", side_effect=[False, True]):
                            self.assertEqual(post("/memory/connect",body="ticket=wrong")[0],403)
                            status, data = post("/memory/connect",body="ticket=valid")
                        self.assertEqual(status,200)
                        import json
                        access = json.loads(data)["access"]
                        self.assertIn(b"private",post("/integration",access)[1])
                        self.assertEqual(post("/memory/open",access,"key=example")[0],200)
                    launch.assert_called_once_with("example")
            finally:
                server.shutdown()
                thread.join()

    def test_usage_splits_only_other_repositories(self):
        import state
        from datetime import datetime
        today = datetime.now().strftime("%Y-%m-%d")
        def child(folder, n):
            return dict(id=folder, session=dict(cwd=folder, tool="codex"), running=False, tokens={today:[n,0]})
        chat=dict(cwd="main", id="sid", tool="claude", status="active", tokens={today:[10,0]},
                  agents=[child("main",5),child("other",19)])
        state.count_tokens_today([chat])
        with patch.object(memc,"repository_digest",side_effect=lambda folder: folder):
            rows=memc.metadata([chat])
        self.assertEqual(chat["tokens_today"],[34,0])
        self.assertEqual([row.get("tokens",0) for row in rows],[15,0,19])

    def test_claude_links_to_launch_repository_after_directory_change(self):
        import json
        from harness import parse_claude
        from pathlib import Path
        with tempfile.TemporaryDirectory() as root:
            log = Path(root)/"chat.jsonl"
            log.write_text("\n".join(json.dumps(dict(type="user",cwd=folder,
                                message={"content":"sample"})) for folder in ("/first","/second")))
            chat = parse_claude(str(log))
        chat.update(status="waiting", agents=[])
        self.assertEqual(chat["cwd"],"/second")
        with patch.object(memc,"repository_digest",side_effect=lambda folder: folder):
            self.assertEqual(memc.metadata([chat])[0]["project"],"/first")

    def test_overlap_ownership_needs_no_repository_scan(self):
        from pathlib import Path
        import repos
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root/"src").mkdir()
            (root/"nested").mkdir()
            for repo in [root, root/"nested"]:
                subprocess.run(["git","init","-q",str(repo)],check=True)
            files = [str(root/"src"/name) for name in ("a","b")] + [str(root/"nested"/"x")]
            chat=dict(tool="codex", id="a", cwd=str(root),status="active",overlap={"peer":{"files":files}})
            with patch.object(repos, "_git", wraps=repos._git) as calls:
                rows = memc.metadata([chat,dict(chat,id="b")])
            self.assertEqual(rows[0]["files"],["src/a","src/b"])
            self.assertEqual([call.args[1] for call in calls.call_args_list],["rev-parse"]*4)

    def test_watch_recovers_from_one_failed_snapshot(self):
        from common import PROBLEMS
        with (patch.dict(PROBLEMS),
              patch.object(memc, "refresh", side_effect=[KeyError("status"), None]) as run,
              patch("time.sleep", side_effect=[None, StopIteration]),
              patch("builtins.print") as logged):
            with self.assertRaises(StopIteration):
                memc.watch(lambda: [])
            self.assertEqual(run.call_count, 2)
            logged.assert_called_once()
            self.assertNotIn("MemConstruct", PROBLEMS)
