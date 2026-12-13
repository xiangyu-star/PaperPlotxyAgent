import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import tools.repo_checkout as repos


class CheckoutTests(unittest.TestCase):
    def test_timeout_falls_back_to_code_and_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            origin = base / "original"
            origin.mkdir()
            def git(*args):
                return subprocess.check_output(["git", *args], cwd=origin)
            git("init", "-q")
            git("config", "uploadpack.allowFilter", "true")
            (origin / "scripts").mkdir()
            (origin / "scripts" / "drawing [1].R").write_text("plot(1)")
            (origin / "input.tsv").write_text("1")
            git("add", ".")
            git("-c", "user.name=Test", "-c", "user.email=check@example.invalid", "commit", "-qm", "fixture")
            dest = base / "repo"
            run = repos._git
            def slow(*args, **kwargs):
                if args[0] == "clone" and "--no-checkout" not in args:
                    (Path(args[-1]) / ".git").mkdir(parents=True)
                    raise subprocess.TimeoutExpired("git", 1)
                return run(*args, **kwargs)
            with patch.object(repos, "_git", side_effect=slow):
                result = repos.checkout(origin.as_uri(), dest)
            self.assertTrue(result["clone_success"], result)
            self.assertTrue(result["timeout_fallback"])
            self.assertEqual(result["checkout_mode"], "code_only")
            self.assertEqual(result["commit"], git("rev-parse", "HEAD").decode().strip())
            self.assertTrue((dest / "scripts" / "drawing [1].R").is_file())
            self.assertFalse((dest / "input.tsv").exists())
            self.assertIn("input.tsv", Path(result["file_inventory"]).read_text())
            self.assertFalse(list(base.glob(".fetch-*")))
            result = repos.checkout(origin.as_uri(), dest, overwrite=True)
            self.assertEqual(result["checkout_mode"], "full")
            self.assertTrue((dest / "input.tsv").is_file())

    def test_double_timeout_leaves_old_checkout_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "repo"
            target.mkdir()
            original = target / "old.R"
            original.write_text("saved")
            with patch.object(repos, "_git", side_effect=subprocess.TimeoutExpired("git", 1)) as call:
                result = repos.checkout("https://github.com/test/repo", target, overwrite=True)
            self.assertFalse(result["clone_success"])
            self.assertEqual(call.call_count, 2)
            self.assertEqual(original.read_text(), "saved")
