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
            rows = memc.metadata([dict(cwd="/tmp", tool="codex", id="sid", status="waiting", prompt="secret")])
        self.assertEqual(rows, [{"project":"digest", "key":"codex:sid", "status":"waiting"}])

    def test_absent(self):
        with patch.object(memc, "endpoints", return_value=[]):
            memc.refresh(lambda: self.fail("Unexpected scan"))
        self.assertEqual(memc.projects(), {})

    def test_expired_target(self):
        with patch.object(memc, "_feed", (0, "old", {})), patch.object(memc, "exchange") as send:
            self.assertFalse(memc.open_target("a"*64))
            send.assert_not_called()
