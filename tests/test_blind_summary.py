"""Host-side reporting fixtures. No worker, provider or live job directories."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from scripts.blind_summary import checksum, render, request_status, summarize


class SummaryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.case = self.root / "case01"
        self.job = self.case / "jobs/trial"
        self.work = self.job / "_work"
        self.work.mkdir(parents=True)

    def test_report_labels_mobile_rows_and_does_not_refresh_finished_runs(self):
        page = render(self.root)
        self.assertIn('name="viewport"', page)
        self.assertIn('data-label="阶段"', page)
        self.assertNotIn('href="case01/inputs.json"', page)
        self.assertNotIn('http-equiv="refresh"', page)
        (self.case / "host.running").touch()
        self.assertIn('http-equiv="refresh"', render(self.root))

    def review(self):
        files = {}
        for name in ("example_output/preview.png", "example_output/preview.pdf", "figure_ref/original_figure.png"):
            path = self.job / "package" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
            files[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        path = self.work / "visual_audit/round_1/critique_round_1.json"
        path.parent.mkdir(parents=True)
        return path, {"ok": True, "reviewed_files": files, "convergence_status": "PASSED",
                      "text_collision_audit": {"available": True, "collision_count": 0, "clipped_count": 0}}

    def test_counts_current_verdict_with_or_without_blockers_and_excludes_empty_slots(self):
        (self.root / "case02").mkdir()
        (self.root / "case03").mkdir()
        (self.root / "case03/inputs.json").write_text("{}")
        path, review = self.review()
        self.assertIn("已有预览 1/2", render(self.root))
        self.assertIn("当前评审 0/2", render(self.root))
        path.write_text(json.dumps(dict(review, blocking_defects=[{"category": "reference_extent"}])))
        page = render(self.root)
        self.assertIn("当前评审 1/2", page)
        self.assertIn("视觉通过 0/2", page)
        path.write_text(json.dumps(review))
        self.assertIn("视觉通过 1/2", render(self.root))
        (self.job / "package/example_output/preview.pdf").write_bytes(b"new")
        page = render(self.root)
        self.assertIn("当前评审 0/2", page)
        self.assertIn("需重新评审", page)
        (self.job / "package/example_output/preview.png").write_bytes(b"")
        self.assertIn("已有预览 0/2", render(self.root))
        self.assertNotIn('href="case01/jobs/trial/package/example_output/preview.png"', render(self.root))

    def test_changing_source_or_input_invalidates_a_review_with_table_evidence(self):
        path, review = self.review()
        witness = {"ok": True}
        tables = {"source": self.work / "private-source.csv",
                  "input": self.job / "package/example_input/private-input.csv"}
        for key, table in tables.items():
            table.parent.mkdir(exist_ok=True)
            table.write_bytes(b"a,b\n1,2\n")
            witness[key + "_file"] = table.name
            witness[key + "_sha256"] = hashlib.sha256(table.read_bytes()).hexdigest()
        path.write_text(json.dumps(dict(review, table_witness=witness)))
        for table in tables.values():
            original = table.read_bytes()
            self.assertIn("当前评审 1/1", render(self.root))
            table.write_bytes(b"x,y\n4,5\n")
            page = render(self.root)
            self.assertIn("当前评审 0/1", page)
            self.assertNotIn("private-", page)
            table.write_bytes(original)

    def test_worker_replay_and_host_receipt_bind_separately_to_archive(self):
        archive = self.job / "release/figure.zip"
        archive.parent.mkdir()
        with ZipFile(archive, "w") as bundle:
            bundle.writestr("figure/plot.R", b"plot()")
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        archive.with_suffix(".zip.sha256").write_text(digest + "  figure.zip")
        self.assertFalse(checksum(self.job, None))
        self.assertIn("流程验收打包 0/1", render(self.root))
        for replay in (False, True):
            receipt = dict(ok=True, audit_passed=True, replay_passed=replay, sha256=digest)
            stage = dict(status="completed", answer_excerpt=json.dumps({"release": receipt}))
            (self.work / "stage_handoff.json").write_text(json.dumps({
                "overall_status": "COMPLETED", "stages": {"stage4_audit_release": stage}}))
            page = render(self.root)
            self.assertIn(f"流程验收打包 {int(replay)}/1", page)
            self.assertIn("主机校验通过 0/1", page)
            self.assertNotIn(">ZIP</a>", page)
        self.assertIn("待主机核验", page)
        for host in ("", "0" * 64, digest):
            (self.case / "result.json").write_text(json.dumps({"status": "COMPLETED", "detail": host}))
            page = render(self.root)
            self.assertIn("流程验收打包 1/1", page)
            self.assertIn(f"主机校验通过 {int(host == digest)}/1", page)
            self.assertEqual(">ZIP</a>" in page, host == digest)
        archive.write_bytes(b"changed")
        page = render(self.root)
        self.assertIn("流程验收打包 0/1", page)
        self.assertIn("主机校验通过 0/1", page)
        self.assertNotIn(">ZIP</a>", page)

    def test_stage_window_exhaustion_and_total_exhaustion_are_distinct(self):
        (self.case / "result.json").write_text('{"status":"MAX_STEPS_REACHED"}')
        for remaining, expected in [(12, "绘图阶段步数用尽，全程还剩 12 步"), (0, "全程步数用尽")]:
            (self.work / "stage_handoff.json").write_text(json.dumps({
                "budget": {"remaining": remaining}, "stages": {"stage2_reconstruction": {}}}))
            self.assertEqual(summarize(self.case)[2], expected)

    def test_percentage_never_rounds_up_or_claims_live_progress_without_heartbeat(self):
        marker = self.case / "host.running"
        marker.touch()
        activity = {"received_bytes": 9999, "total_bytes": 10000}
        progress = dict(status="RUNNING", step=6, tool="download_to_job", download_activity=activity)
        self.assertIn("99%", request_status(self.case, progress))
        for total in (None, 0, 1, False, "private-name"):
            activity["total_bytes"] = total
            self.assertNotIn("%", request_status(self.case, progress))
        activity["total_bytes"] = 10000
        os.utime(marker, (1, 1))
        self.assertNotIn("MiB", request_status(self.case, progress))
