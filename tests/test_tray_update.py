"""Exercise the installed update helper without restarting a real app."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path


class UpdateTests(unittest.TestCase):
    def test_only_apply_the_confirmed_fast_forward(self) -> None:
        helper = Path(__file__).resolve().parents[1] / "tray/update.sh"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local = root / "local checkout"
            upstream = root / "remote"
            stub = root / "launchctl"
            stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$HOME/job"\n')
            stub.chmod(0o700)
            env = dict(os.environ, HOME=tmp, PATH=tmp + os.pathsep + os.environ["PATH"])
            for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
                env.pop(key, None)

            def git(folder: Path, *args: str) -> str:
                return subprocess.check_output(
                    ["git", "-C", str(folder), "-c", "user.name=Test", "-c",
                     "user.email=test@example.org", *args], env=env, text=True
                ).strip()

            def run(mode: str = "check", revision: str = "", ok: bool = True) -> str:
                result = subprocess.run(
                    ["sh", str(helper), mode, str(local), revision, "runtime"],
                    env=env, text=True, capture_output=True, timeout=20
                )
                self.assertEqual(result.returncode == 0, ok, result.stderr + result.stdout)
                return result.stdout.strip()

            git(root, "init", "-q", "-b", "main", str(upstream))
            git(upstream, "commit", "--allow-empty", "-qm", "base")
            git(root, "clone", "-q", str(upstream), str(local))
            base = git(local, "rev-parse", "HEAD")
            self.assertEqual(run(), base)
            git(upstream, "commit", "--allow-empty", "-qm", "first")
            target = run()
            self.assertNotEqual(base, target)
            git(upstream, "commit", "--allow-empty", "-qm", "second")
            run("apply", target, ok=False)
            latest = run()
            (local / "notes").write_text("keep")
            run("apply", latest, ok=False)
            self.assertEqual((local / "notes").read_text(), "keep")
            (local / "notes").unlink()
            self.assertEqual(git(local, "rev-parse", "HEAD"), base)
            self.assertFalse((root / "job").exists())
            (local / ".git/info/exclude").write_text("private.txt\n")
            (local / "private.txt").write_text("keep")
            (upstream / "private.txt").write_text("remote")
            git(upstream, "add", "private.txt")
            git(upstream, "commit", "-qm", "add file")
            latest = run()
            run("apply", latest, ok=False)
            self.assertEqual((local / "private.txt").read_text(), "keep")
            (local / "private.txt").unlink()
            run("apply", latest)
            self.assertEqual(git(local, "rev-parse", "HEAD"), latest)
            job = (root / "job").read_text().splitlines()
            command = job[job.index("--") + 1:]
            # A failed installer must also remove the launchd job.
            installer = root / "failed.sh"
            installer.write_text("exit 1")
            command[command.index("restart") - 1] = str(installer)
            subprocess.run(command, env=env, timeout=5)
            self.assertEqual((root / "job").read_text().splitlines(), ["remove", job[2]])
            git(local, "commit", "--allow-empty", "-qm", "local")
            git(upstream, "commit", "--allow-empty", "-qm", "remote")
            run(ok=False)
            git(local, "switch", "-qc", "feature")
            run(ok=False)

    def test_update_preserves_bundle_and_manual_startup(self):
        import startup
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "Agent Sessions.app"
            app.mkdir()
            (app / "old").touch()

            def compile_app(bundle):
                Path(bundle).mkdir()
                (Path(bundle) / "new").touch()
                return ""

            with (patch.object(startup, "TRAY_BUNDLE", str(app)),
                  patch.object(startup, "read_startup", return_value={"tray":False}),
                  patch.object(startup, "set_menu_bar_icon") as enable,
                  patch.object(startup, "compile_menu_bar_app", return_value="failed") as build,
                  patch.object(startup.subprocess, "run") as launch):
                self.assertEqual(startup.update_menu_bar_app(), "failed")
                launch.assert_not_called()
                self.assertTrue((app / "old").exists())
                build.side_effect = compile_app
                launch.return_value = subprocess.CompletedProcess([], 1, stderr="error")
                self.assertEqual(startup.update_menu_bar_app(), "error")
                self.assertTrue((app / "old").exists())
                launch.return_value = subprocess.CompletedProcess([], 0)
                self.assertFalse(startup.update_menu_bar_app())
                self.assertTrue((app / "new").exists())
                self.assertEqual(launch.call_args.args[0], ["open", "-g", str(app), "--args", "--updated"])
                enable.assert_not_called()
