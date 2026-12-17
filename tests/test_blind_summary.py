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

    def test_keep_resumes_separate_even_if_only_cli_or_receipt_survived(self):
        (self.case / "inputs.json").write_text(json.dumps({"resume": False}))
        for i, manifest in enumerate((
                {"resume": True},
                {"task": ["react-pipeline", "paper", "Fig. 2", "--resume"]},
                {"recovery": {"remaining_steps": 95}}), 2):
            case = self.root / f"case{i:02d}"
            preview = case / "jobs/trial/package/example_output/preview.png"
            preview.parent.mkdir(parents=True)
            preview.write_bytes(b"image")
            (case / "inputs.json").write_text(json.dumps(manifest))
        page = render(self.root)
        self.assertIn("首次运行　已有预览 0/1", page)
        self.assertIn("续跑单独统计　已有预览 3/3", page)
        self.assertEqual(page.count("续跑 · "), 3)
        self.assertIn("case03（续跑）", page)
        self.assertNotIn("已有预览 3/4", page)

    def test_preflight_and_continuation_do_not_create_a_first_attempt(self):
        (self.case / "inputs.json").write_text(json.dumps({"task": ["--preflight"]}))
        self.assertIn("暂无已启动任务", render(self.root))
        extra = self.root / "case02"
        extra.mkdir()
        (extra / "inputs.json").write_text(json.dumps({"resume": True}))
        page = render(self.root)
        self.assertIn("首次运行　无记录", page)
        self.assertIn("续跑单独统计　已有预览 0/1", page)
        self.assertNotIn("case01/inputs.json", page)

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

    def test_visual_snapshot_requires_current_input_even_without_table_witness(self):
        from tools.visual_candidates import _inputs
        path, review = self.review()
        folder = self.job / "package/example_input"
        folder.mkdir()
        source = folder / "members.tsv"
        source.write_bytes(b"gene\na\n")
        stamp = _inputs(folder)
        path.write_text(json.dumps(dict(review, visual_candidate={"input_sha256": stamp})))
        self.assertIn("视觉通过 1/1", render(self.root))
        source.write_bytes(b"gene\nb\n")
        self.assertIn("需重新评审", render(self.root))
        self.assertIn("当前评审 0/1", render(self.root))
        source.write_bytes(b"gene\na\n")
        source.rename(folder / "other.tsv")
        self.assertIn("当前评审 0/1", render(self.root))
        for malformed in (None, {}, {"input_sha256": 0}):
            path.write_text(json.dumps(dict(review, visual_candidate=malformed)))
            self.assertIn("当前评审 0/1", render(self.root))
        # Standalone image reviews from before the snapshot format still work.
        path.write_text(json.dumps(review))
        self.assertIn("视觉通过 1/1", render(self.root))

    def test_history_keeps_source_differences_and_current_input_coverage_separate(self):
        path, review = self.review()
        review["expected_data_differences"] = ["private text", " ", None, {}, 7, "another"]
        coverage = dict(input_items=19, names_matched_in_pdf=0, input_signed_links=41,
                        exported_signed_links=40, signed_links_matched_in_export=39,
                        input_marked_patterns=2, pdf_mark_strings=2, mark_counts_agree=False)
        review["text_collision_audit"]["membership_coverage"] = coverage
        path.write_text(json.dumps(review))
        path.with_name("perimeter_grid.png").write_bytes(b"grid")
        page = render(self.root)
        self.assertIn("评审另列数据差异 2 项", page)
        self.assertIn("本轮报告 无阻断项", page)
        self.assertIn("PDF 名称命中 0/19", page)
        self.assertIn("有向关系匹配 39 条（输入 41，导出 40）", page)
        self.assertIn("带标注组合 2 组，PDF 标注 2 处", page)
        self.assertIn("标注种类或次数不符", page)
        self.assertIn('round_1/perimeter_grid.png">四方位局部</a>', page)
        self.assertNotIn("private text", page)
        self.assertNotIn("another", page)
        for bad in (False, -1, 1.5, 10**12, "fake-count", 42):
            coverage.update(names_matched_in_pdf=bad, signed_links_matched_in_export=bad)
            review["expected_data_differences"] = "private text"
            path.write_text(json.dumps(review))
            page = render(self.root)
            self.assertNotIn("fake-count", page)
            self.assertNotIn("评审另列", page)
            self.assertNotIn("有向关系匹配", page)
            self.assertNotIn("PDF 名称命中 ", page)
        coverage.update(input_marked_patterns=0, pdf_mark_strings=0, mark_counts_agree=True)
        path.write_text(json.dumps(review))
        self.assertIn("带标注组合 0 组，PDF 标注 0 处", render(self.root))
        coverage["export_marked_patterns"] = coverage.pop("input_marked_patterns")
        path.write_text(json.dumps(review))
        self.assertIn("导出带标注组合 0 组", render(self.root))
        self.assertNotIn("输入带标注组合", render(self.root))
        review["text_collision_audit"]["membership_coverage"] = ["invalid"]
        path.write_text(json.dumps(review))
        self.assertNotIn("带标注组合", render(self.root))

    def test_round_images_cannot_point_to_a_different_case(self):
        path, review = self.review()
        path.write_text(json.dumps(review))
        foreign = self.root / "case02/private.png"
        foreign.parent.mkdir()
        foreign.write_bytes(b"foreign")
        for name in ("equal_size_side_by_side.png", "perimeter_grid.png"):
            try:
                path.with_name(name).symlink_to(foreign)
            except OSError:
                self.skipTest("creating symlinks unavailable")
        page = render(self.root)
        self.assertNotIn("equal_size_side_by_side.png", page)
        self.assertNotIn("perimeter_grid.png", page)
        self.assertNotIn("private.png", page)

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
