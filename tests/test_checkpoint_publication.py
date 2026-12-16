"""A concurrent reader must not replay a step or expose partial progress."""
import errno
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.pipeline_status import pipeline_session, publish_checkpoint


class CheckpointPublicationTests(unittest.TestCase):
    def test_windows_reader_can_hold_last_progress_during_linux_rename(self):
        with tempfile.TemporaryDirectory() as root:
            work = Path(root)
            live = work / "progress.json"
            with pipeline_session(work) as record:
                record(step=7, tool=None)
                original = live.read_bytes()
                actual_replace = Path.replace
                attempts = []

                def held(source, target):
                    self.assertEqual(target, live)
                    self.assertEqual(live.read_bytes(), original)
                    attempts.append(source.read_bytes())
                    if len(attempts) < 4:
                        raise PermissionError(errno.EACCES, "host reader")
                    return actual_replace(source, target)

                with patch.object(Path, "replace", held), patch("tools.pipeline_status.time.sleep") as wait:
                    record(step=7, tool="run_job_script")
                self.assertEqual(wait.call_count, 3)
                self.assertEqual(len(set(attempts)), 1)
                self.assertEqual(live.read_bytes(), attempts[0])
                self.assertEqual(json.loads(live.read_bytes())["tool"], "run_job_script")
                self.assertFalse((work / "progress.json.tmp").exists())
                record(status="COMPLETED")

    def test_permanent_denial_preserves_the_previous_handoff_and_raises(self):
        with tempfile.TemporaryDirectory() as root:
            live = Path(root) / "stage_handoff.json"
            pending = live.with_suffix(".tmp")
            live.write_bytes(b"old")
            pending.write_bytes(b"new")
            for code in (errno.EPERM, errno.EACCES, errno.EBUSY):
                with self.subTest(code=code), patch("tools.pipeline_status.time.sleep") as wait, \
                        patch.object(Path, "replace", side_effect=OSError(code, "held")):
                    with self.assertRaises(OSError) as raised:
                        publish_checkpoint(pending, live)
                    self.assertEqual(raised.exception.errno, code)
                    self.assertGreater(wait.call_count, 0)
                    self.assertLess(sum(c.args[0] for c in wait.call_args_list), 1.2)
                    self.assertEqual(live.read_bytes(), b"old")
                    self.assertEqual(pending.read_bytes(), b"new")

    def test_unrelated_storage_errors_are_immediate(self):
        with patch("tools.pipeline_status.time.sleep") as wait, \
                patch.object(Path, "replace", side_effect=OSError(errno.ENOSPC, "full")):
            with self.assertRaises(OSError) as raised:
                publish_checkpoint(Path("pending"), Path("live"))
            self.assertEqual(raised.exception.errno, errno.ENOSPC)
            wait.assert_not_called()
