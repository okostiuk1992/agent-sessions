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
        agent = dict(id="child", running=False, session=dict(cwd="/child", tool="codex"))
        with patch.object(memc, "repository_digest", side_effect=lambda path: path):
            rows = memc.metadata([dict(cwd="/parent", tool="claude", id="sid", status="active", agents=[agent])])
        self.assertEqual(rows[1], dict(key="codex:child", project="/child", status="idle", parent="claude:sid"))

    def test_relative_overlaps(self):
        session = dict(cwd="/app", overlap={"a": {"files": ["/app/b.py", "/another/secret", "/app/../x"]}})
        with patch.object(memc, "repo_state", return_value={"root": "/app"}):
            self.assertEqual(memc.overlaps(session), ["b.py"])
