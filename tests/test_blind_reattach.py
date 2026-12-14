"""Simulate a host interruption using only synthetic receipts and mocked Docker clients."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from scripts import blind_trial as blind


class ReattachTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.target = root / "case01"
        self.runtime = root / "runtime"
        self.work = self.target / "jobs/trial/_work"
        self.work.mkdir(parents=True)
        files = {}
        for name in ("main.py", blind.STYLE, blind.SKILL+"/SKILL.md", blind.SKILL+"/scripts/new_case.py"):
            path = self.runtime / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
            files[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.cid = "a" * 64
        task = ["react-pipeline", "paper", "Figure 3", "--case-name", "trial",
                "--reference-package", "/app/"+blind.STYLE, "--allow-published-geometry"]
        profile = dict(model="fixture", reasoning_effort="high", verify_response=True)
        self.record = dict(task=task, files=files, image_id="sha256:"+"b"*64, commit="c"*40,
                           provider=profile, mounts={"/app": "read-only", "/app/jobs": "empty"}, resume=False)
        raw = json.dumps(self.record).encode()
        (self.target / "inputs.json").write_bytes(raw)
        (self.target / "worker.cid").write_text(self.cid)
        self.log = self.target / "run.log"
        self.log.write_bytes(b"first line\n")
        self.output = self.log.read_bytes() + b"next line\n[PIPELINE DONE] status=INCOMPLETE | handoff=trial\n"
        self.worker = dict(id=self.cid, name="/"+blind.WORKER, status="running", cwd="/app", readonly=True,
                           user="10001:10001", image=self.record["image_id"], digest=hashlib.sha256(raw).hexdigest(),
                           cmd=["python", "-Bu", "-c", blind.ENTRY, *task], entry=None,
                           mounts=[dict(Type="bind", Destination="/app", Source=str(self.runtime), RW=False),
                                   dict(Type="bind", Destination="/app/jobs", Source=str(self.target/"jobs"), RW=True)])
        budget = {"reported_tokens": {"verified_responses": 2}}
        self.report = dict(case_name="trial", overall_status="INCOMPLETE", paper_query="paper", figure_id="Figure 3",
                           allow_published_geometry=True, budget=budget, provider=profile)
        (self.work / "stage_handoff.json").write_text(json.dumps(self.report))
        (self.work / "progress.json").write_text(json.dumps(dict(status="INCOMPLETE", budget=budget)))
        self.marker = self.target / "host.running"
        self.result = self.target / "result.json"
        self.code = b"1\n"
        self.follower = MagicMock()
        self.follower.__enter__.return_value = self.follower
        self.follower.poll.return_value = 0
        self.follower.wait.return_value = 0
        for patcher in (patch.object(blind, "STYLE_SHA", files[blind.STYLE]),
                        patch.object(subprocess, "run", side_effect=AssertionError("no worker launch")),
                        patch.object(subprocess, "check_output", side_effect=self.docker),
                        patch.object(subprocess, "Popen", side_effect=self.logs)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def docker(self, args, **kwargs):
        if args[:3] == ["docker", "container", "inspect"]:
            self.assertEqual(args[-1], self.cid)
            self.assertNotIn(".Config.Env", args[-2])
            self.assertIn(blind.INPUT_LABEL, args[-2])
            return json.dumps(self.worker).encode()
        self.assertEqual(args, ["docker", "wait", self.cid])
        self.assertTrue(self.marker.exists())
        return self.code

    def logs(self, args, *, stdout, stderr):
        self.assertEqual(args, ["docker", "logs", "--follow", self.cid])
        self.assertEqual(stderr, subprocess.STDOUT)
        stdout.write(self.output)
        return self.follower

    def assert_unchanged(self):
        self.assertEqual(self.log.read_bytes(), b"first line\n")
        self.assertFalse(self.result.exists())
        self.assertFalse((self.target / "host.reattaching").exists())

    def test_id_and_record_hash_stay_outside_worker_mounts(self):
        args = blind.command(self.runtime, self.target/"jobs", "image", [], input_digest=self.worker["digest"])
        self.assertEqual(Path(args[args.index("--cidfile")+1]), self.target/"worker.cid")
        self.assertEqual(args[args.index("--label")+1], blind.INPUT_LABEL + "=" + self.worker["digest"])

    def test_orphaned_worker_uses_original_receipt_and_restores_complete_log(self):
        self.marker.touch()
        os.utime(self.marker, (1, 1))
        self.assertEqual(blind.reattach(self.target), "INCOMPLETE")
        self.assertEqual(self.log.read_bytes(), self.output)
        self.assertEqual(json.loads(self.result.read_bytes()), {"status": "INCOMPLETE", "detail": ""})
        self.assertFalse(self.marker.exists())
        with self.assertRaises(RuntimeError):
            blind.reattach(self.target)
        self.assertEqual(subprocess.Popen.call_count, 1)

    def test_live_or_untracked_case_cannot_be_claimed(self):
        self.marker.touch()
        with self.assertRaises(RuntimeError):
            blind.reattach(self.target)
        self.assertTrue(self.marker.exists())
        self.marker.unlink()
        (self.target / "worker.cid").write_text(self.cid[:12])
        with self.assertRaises(ValueError):
            blind.reattach(self.target)
        subprocess.check_output.assert_not_called()
        self.assert_unchanged()

    def test_refuse_wrong_container_command_mounts_and_changed_files_before_following(self):
        app, jobs = self.worker["mounts"]
        for field, value in [("id", "d"*64), ("digest", "d"*64), ("name", "/another"), ("image", "sha256:"+"e"*64),
                             ("status", "exited"), ("entry", ["python"]), ("cmd", self.worker["cmd"][:-1]),
                             ("readonly", False), ("mounts", [dict(app, RW=True), jobs]), ("mounts", [app, jobs, jobs]),
                             ("mounts", [app, dict(jobs, Source=str(self.runtime))])]:
            with self.subTest(field=field), patch.dict(self.worker, {field: value}), self.assertRaises(ValueError):
                blind.reattach(self.target)
        (self.runtime / "main.py").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            blind.reattach(self.target)
        subprocess.Popen.assert_not_called()
        self.assert_unchanged()

    def test_ambiguous_log_and_failed_exit_or_profile_checks_preserve_original(self):
        for output in (self.output * 2, b"incomplete", self.output.replace(b"first", b"other")):
            with patch.object(self, "output", output), self.assertRaises(RuntimeError):
                blind.reattach(self.target)
            self.assert_unchanged()
        for code in (b"0", b"137"):
            with patch.object(self, "code", code), self.assertRaises(RuntimeError):
                blind.reattach(self.target)
            self.assert_unchanged()
        self.report["provider"]["model"] = "other"
        (self.work / "stage_handoff.json").write_text(json.dumps(self.report))
        with self.assertRaises(blind.ModelProfileMismatch):
            blind.reattach(self.target)
        self.assert_unchanged()

    def test_completed_without_an_archive_is_not_delivered(self):
        self.code = b"0"
        self.output = self.output.replace(b"INCOMPLETE", b"COMPLETED")
        for name in ("progress.json", "stage_handoff.json"):
            path = self.work / name
            path.write_bytes(path.read_bytes().replace(b"INCOMPLETE", b"COMPLETED"))
        with self.assertRaises(ValueError):
            blind.reattach(self.target)
        self.assert_unchanged()
