import hashlib
import io
import os
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from scripts import blind_trial as blind
from skills_runtime.backend_skill_bridge import BackendSkillBridge


class BlindTrialTests(unittest.TestCase):
    @staticmethod
    def receipts(status="COMPLETED", verified=3):
        profile = {"model": "fixture", "reasoning_effort": "high", "verify_response": True}
        record = {"task": ["react-pipeline", "paper", "Figure 1", "--allow-published-geometry"],
                  "provider": profile}
        usage = {"verified_responses": verified} if verified is not None else {}
        report = {"case_name": "trial", "paper_query": "paper", "figure_id": "Figure 1",
                  "allow_published_geometry": True, "overall_status": status,
                  "provider": dict(profile), "budget": {"reported_tokens": dict(usage)}}
        progress = {"status": status, "budget": {"reported_tokens": dict(usage)}}
        return record, report, progress

    def test_host_receipt_requires_release_bytes_and_matching_filename(self):
        from scripts.blind_summary import summarize

        with tempfile.TemporaryDirectory() as folder:
            case = Path(folder).resolve() / "case01"
            job = case / "jobs/trial"
            (job / "package").mkdir(parents=True)
            (job / "release").mkdir()
            artifact = job / "package/plot.R"
            artifact.write_bytes(b"valid")
            archive = job / "release/plot.zip"
            with ZipFile(archive, "w") as bundle:
                bundle.writestr("plot/plot.R", b"valid")
            checksum = archive.with_suffix(".zip.sha256")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            checksum.write_text(digest + "  other.zip")
            with self.assertRaises(ValueError):
                blind.record_result(case, "COMPLETED")
            checksum.write_text(digest + "  plot.zip")
            artifact.write_bytes(b"stale")
            with self.assertRaises(ValueError):
                blind.record_result(case, "COMPLETED")
            self.assertFalse((case / "result.json").exists())
            artifact.write_bytes(b"valid")
            blind.record_result(case, "COMPLETED")
            self.assertEqual(summarize(case)[2], "交付校验通过")
            self.assertEqual(json.loads((case / "result.json").read_bytes())["detail"], digest)
            warnings = [dict(code="pdf_oversized_beyond_nature_page", detail="private-text",
                             print_fit=dict(comparison_box_mm=[183, 247], smallest_body_pt=6, fitted_body_pt=4.5))]
            receipt = dict(ok=True, audit_passed=True, replay_passed=True, sha256=digest,
                           audit_warning_count=1, audit_warnings=warnings)
            handoff = job / "_work/stage_handoff.json"
            handoff.parent.mkdir(exist_ok=True)
            def write_handoff():
                stage = {"status": "completed", "answer_excerpt": json.dumps({"release": receipt})}
                handoff.write_text(json.dumps({"overall_status": "COMPLETED",
                                               "stages": {"stage4_audit_release": stage}}))
            write_handoff()
            status = summarize(case)[2]
            self.assertIn("1 项审计提醒", status)
            self.assertIn("6.00 → 4.50 pt", status)
            self.assertNotIn("private", status)
            warnings[0]["print_fit"]["fitted_body_pt"] = "private"
            write_handoff()
            self.assertEqual(summarize(case)[2], "交付校验通过 · 1 项审计提醒")
            receipt["sha256"] = "a" * 64
            write_handoff()
            self.assertEqual(summarize(case)[2], "交付校验通过")
            checksum.write_text(digest + "  other.zip")
            self.assertEqual(summarize(case)[2], "交付校验异常")

    def test_host_summary_separates_conflict_rate_limit_and_exhausted_quota(self):
        from scripts.blind_summary import summarize

        with tempfile.TemporaryDirectory() as folder:
            case = Path(folder).resolve() / "case01"
            work = case / "jobs/trial/_work"
            work.mkdir(parents=True)
            for status, issue, expected in (("ERROR", "HTTP 409", "接口冲突"),
                                            ("ERROR", "HTTP 429", "接口限流"),
                                            ("QUOTA_EXHAUSTED", "", "本次请求额度不足"),
                                            ("TOKEN_BUDGET_REACHED", "", "本次用量")):
                (work / "stage_handoff.json").write_text(json.dumps({
                    "stages": {"stage1_discovery": {"issue": issue}}}))
                blind.record_result(case, status)
                self.assertIn(expected, summarize(case)[2])

    def test_tool_throttling_is_not_model_throttling(self):
        from scripts.blind_summary import summarize
        with tempfile.TemporaryDirectory() as tmp:
            case = Path(tmp)
            work = case / "jobs/trial/_work"
            work.mkdir(parents=True)
            (case / "run.log").write_text(
                '[Step 1 | OBSERVATION] {"ok":false,"http_status":429,"url":"private"}\n')
            notes = summarize(case)[-1]
            self.assertIn("工具请求 HTTP 429 × 1", notes)
            self.assertNotIn("模型接口限流", notes)
            (work / "progress.json").write_text(json.dumps({"budget": {"reported_tokens": {"rate_limits": 2}}}))
            notes = summarize(case)[-1]
            self.assertIn("工具请求 HTTP 429 × 1", notes)
            self.assertIn("模型接口限流 × 2", notes)
            self.assertNotIn("private", notes)

    def test_receipt_matches_assigned_paper_panel_and_geometry_mode(self):
        record, report, progress = self.receipts()
        self.assertEqual(blind.validate_receipt(record, report, progress), "COMPLETED")
        for field, value in (("paper_query", "other"), ("figure_id", "Figure 2"),
                             ("figure_scope", "a hint"), ("source_panel", {"filename": "reference.png"}),
                             ("source_pdf", {"filename": "provided_article.pdf"}),
                             ("case_name", "previous"), ("allow_published_geometry", False)):
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                blind.validate_receipt(record, {**report, field: value}, progress)
        with self.assertRaises(RuntimeError):
            blind.validate_receipt(record, report, {**progress, "status": "RUNNING"})
        record["task"].pop()
        report["allow_published_geometry"] = False
        self.assertEqual(blind.validate_receipt(record, report, progress), "COMPLETED")

    def test_receipt_rejects_runtime_drift_and_unverified_responses(self):
        for field, value in (("model", "other"), ("reasoning_effort", "low"), ("verify_response", False)):
            record, report, progress = self.receipts()
            report["provider"][field] = value
            with self.subTest(field=field), self.assertRaises(blind.ModelProfileMismatch):
                blind.validate_receipt(record, report, progress)
        for verified in (None, 0, -1, True, "1"):
            with self.subTest(verified=verified), self.assertRaises(blind.ModelProfileMismatch):
                blind.validate_receipt(*self.receipts(verified=verified))
        for side in (1, 2):
            receipts = self.receipts(status="ERROR")
            receipts[side]["budget"]["reported_tokens"]["profile_mismatch"] = True
            with self.subTest(side=side), self.assertRaises(blind.ModelProfileMismatch):
                blind.validate_receipt(*receipts)
        record, report, progress = self.receipts()
        progress["budget"]["reported_tokens"]["verified_responses"] += 1
        with self.assertRaises(RuntimeError):
            blind.validate_receipt(record, report, progress)

    def test_first_request_failure_preserves_status_without_claiming_verification(self):
        for status in ("ERROR", "QUOTA_EXHAUSTED", "TOKEN_BUDGET_REACHED"):
            record, report, progress = self.receipts(status, verified=None)
            self.assertEqual(blind.validate_receipt(record, report, progress), status)
            for receipt in (report, progress):
                receipt["budget"]["reported_tokens"]["unreported_responses"] = 1
            with self.assertRaises(blind.ModelProfileMismatch):
                blind.validate_receipt(record, report, progress)

    def test_report_distinguishes_process_images_from_verified_downloads(self):
        from scripts.blind_summary import render
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            case = root / "case01"
            job = case / "jobs/trial"
            package = job / "package"
            (package / "example_output").mkdir(parents=True)
            (package / "example_output/preview.png").write_bytes(b"preview")
            (package / "test figure_cn.html").write_text("report")
            (case / "inputs.json").write_text(json.dumps({
                "task": ["react-pipeline", "<paper>", "Figure 3"],
                "provider": {"model": "fixture", "reasoning_effort": "high", "verify_response": True},
            }))
            (job / "release").mkdir()
            archive = job / "release/test #1.zip"
            archive.write_bytes(b"archive")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            archive.with_suffix(".zip.sha256").write_text(digest)
            page = render(root)
            self.assertIn("过程图", page)
            self.assertNotIn('>ZIP</a>', page)
            (case / "result.json").write_text(json.dumps({"status": "COMPLETED", "detail": digest}))
            page = render(root)
            for label in ["test%20%231.zip", "test%20figure_cn.html", "&lt;paper&gt;", "fixture / high"]:
                self.assertIn(label, page)
            archive.with_suffix(".zip.sha256").write_text(digest + "  test #1.zip")
            self.assertIn("test%20%231.zip", render(root))
            archive.write_bytes(b"changed")
            self.assertNotIn('>ZIP</a>', render(root))

    def test_parameter_checks_count_observations_and_expire_on_backend_changes(self):
        from scripts.blind_summary import parameter_status
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp)
            package = job / "package"
            (package / "example_input").mkdir(parents=True)
            files = ("main.R", "plot.R", "example_input/input.csv", "backend_contract.json")
            for name in files:
                (package / name).write_text("code")
            (package / files[-1]).write_text(json.dumps({"parameters": [
                {"name": name} for name in ("first", "second", "third")]}))
            receipt = {"fingerprints": {n: hashlib.sha256((package / n).read_bytes()).hexdigest()
                                        for n in files},
                       "status": {"first": "image_changed", "second": "no_effect"}}
            self.assertEqual(parameter_status(job, {}), "未复核")
            self.assertEqual(parameter_status(job, receipt), "已验证 1/3，1 项需复测")
            receipt["status"].update(second="export_changed", third="input_checked")
            self.assertEqual(parameter_status(job, receipt), "已验证 3/3")
            trial = dict(receipt, overrides={"first": 1}, contexts={"first": {"first": 1.0}})
            self.assertEqual(parameter_status(job, trial), "已验证 2/3，1 项需复测")
            receipt["status"]["other"] = "output_checked"
            self.assertEqual(parameter_status(job, receipt), "契约待核实")
            del receipt["status"]["other"]
            for name in files:
                path = package / name
                old = path.read_bytes()
                path.write_text("changed")
                self.assertIn("待复核", parameter_status(job, receipt))
                path.write_bytes(old)

    def test_review_calls_keep_stage_boundaries_without_log_arguments(self):
        from scripts.blind_summary import review_calls
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "run.log"
            log.write_text('[PIPELINE] stage2_reconstruction, attempt 1\n'
                           '[Step 2 | TOOL CALL] write_job_file("private")\n'
                           '[Step 3 | TOOL CALL] visual_critique_figures("private")\n'
                           '[Step 4 | TOOL CALL] write_job_file("<script>")\n'
                           '[Step 4 | TOOL CALL] run_job_script("private")\n'
                           '[Step 6 | TOOL CALL] visual_critique_figures({})\n'
                           '[PIPELINE] stage3_manuals, attempt 1\n'
                           '[Step 1 | TOOL CALL] write_job_file("private")\n', encoding="utf8")
            trail = review_calls(log)
            self.assertIn("3 请求视觉评审 → 4 写文件 → 4 执行脚本 → 6 请求视觉评审", trail)
            for word in ("private", "script", "2 写文件", "1 写文件"):
                self.assertNotIn(word, trail)

    def test_review_history_tracks_missing_calls_and_recurring_categories(self):
        from scripts.blind_summary import render
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            work = root / "case01/jobs/trial/_work"
            for index, categories in enumerate([["labels_and_typography", "reference_extent"],
                                                None, ["labels_and_typography", "tracks_and_layers_hierarchy"]]):
                folder = work / f"visual_audit/round_{index}"
                folder.mkdir(parents=True)
                path = folder / ("local_diagnostics.json" if categories is None else f"critique_round_{index}.json")
                path.write_text(json.dumps({"ok": categories is not None, "round_index": index,
                    "reviewed_files": {"figure_ref/original_figure.png": "same"},
                    "blocking_defects": [{"category": key} for key in categories or []]}))
                os.utime(path, (1000 + index, 1000 + index))
            (work / "progress.json").write_text(json.dumps({"budget": {"reported_tokens": {
                "planner_previews": 3, "preview_fallbacks": 1}}}))
            page = render(root)
            self.assertIn("隔离式端到端复现评测", page)
            for fragment in ["3 / 1", "仅本地检测", "再次出现 文字", "新增 图层", "本轮未报 原图范围"]:
                self.assertIn(fragment, page)

    def test_different_references_do_not_imply_a_repaired_defect(self):
        from scripts.blind_summary import review_history
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for index, ref in enumerate(("old", "new", None)):
                folder = root / f"visual_audit/round_{index}"
                folder.mkdir(parents=True)
                path = folder / f"critique_round_{index}.json"
                path.write_text(json.dumps({"ok": True, "reviewed_files": {"figure_ref/original_figure.png": ref},
                                            "blocking_defects": [{"category": "reference_extent"}]}))
                os.utime(path, (1000 + index, 1000 + index))
            result = review_history(root, root)
            self.assertIn("参考图已变更", result)
            self.assertNotIn("再次出现", result)

    def test_download_clock_ignores_prior_transfers_and_conflicts_need_host_confirmation(self):
        import os
        from scripts.blind_summary import summarize
        with tempfile.TemporaryDirectory() as tmp:
            case = Path(tmp)
            work = case / "jobs/trial/_work"
            work.mkdir(parents=True)
            (work / "progress.json").write_text(json.dumps(
                dict(stage="stage1_discovery", started=100, updated=160, tool="download_to_job")))
            for name, size, ts in [("old", 2097152, 150), ("current", 1048576, 340)]:
                path = work / f".{name}.part"
                path.write_bytes(b"X" * size)
                os.utime(path, (ts, ts))
            row = summarize(case)
            self.assertIn("1.0 MiB", row[2])
            self.assertEqual(row[5], "4.0")
            (case / "result.json").write_text('{"status":"BLOCKED"}')
            record = dict(image_id="id", commit="old", reason="TARGET_CONFLICT")
            (case / "host_review.json").write_text(json.dumps(record))
            (case / "inputs.json").write_text(json.dumps(dict(image_id="id", commit="new")))
            self.assertNotIn("图号冲突", summarize(case)[2])
            (case / "host_review.json").write_text(json.dumps(dict(record, commit="new")))
            self.assertIn("图号冲突", summarize(case)[2])

    def test_source_stops_are_inspectable_without_a_render_or_private_log_dump(self):
        from scripts.blind_summary import render
        with tempfile.TemporaryDirectory() as tmp:
            case = Path(tmp) / "case01"
            work = case / "jobs/trial/_work"
            work.mkdir(parents=True)
            (case / "result.json").write_text('{"status":"BLOCKED"}')
            (work / "stage1_source_handoff.md").write_text("private report")
            for code, answer, text in (("", "STATUS: BLOCKED\nBLOCKER: ACCESS", "来源访问受限"),
                                       ("MISSING_EVIDENCE", "", "缺少可核实材料"),
                                       ("PANEL_MISMATCH", "", "图号或范围待核实")):
                (work / "stage_handoff.json").write_text(json.dumps({"stages": {"stage1_discovery": {
                    "status": "BLOCKED", "issue": code, "answer_excerpt": answer + "\nprivate note"}}}))
                page = render(Path(tmp))
                for label in (text, "阶段记录", "来源核查"):
                    self.assertIn(label, page)
                self.assertNotIn("private", page)
                self.assertNotIn(">ZIP</a>", page)

    def test_summary_distinguishes_approximation_and_release_integrity(self):
        from scripts.blind_summary import render
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            case = root / "case01"
            job = case / "jobs/trial"
            (job / "_work").mkdir(parents=True)
            (job / "release").mkdir()
            (job / "_work/stage_handoff.json").write_text(json.dumps({"stages": {
                "stage1_discovery": {"answer_excerpt": "STATUS: APPROXIMATE_PUBLIC_RECONSTRUCTION",
                                     "attempts": [{}, {}]}}}))
            (case / "run.log").write_text(
                '[Step 1 | TOOL CALL] fetch("private-argument")\n'
                '[Step 1 | OBSERVATION] {"ok": false, "http_status": 403, "url": "private-url"}\n')
            archive = job / "release/plot.zip"
            with ZipFile(archive, "w") as z:
                z.writestr("plot/preview.txt", "test")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            archive.with_suffix(".zip.sha256").write_text(digest + "  plot.zip")
            (case / "result.json").write_text(json.dumps({"status": "COMPLETED", "detail": digest}))
            stamp = {"commit": "abc123", "image_id": "sha256:123"}
            (case / "inputs.json").write_text(json.dumps(stamp))
            (case / "host_review.json").write_text(json.dumps({**stamp, "outcome": "RETEST", "visual": "CONFIRMED"}))
            page = render(root)
            self.assertIn("需复测", page)
            self.assertIn("已确认", page)
            (case / "host_review.json").write_text(json.dumps({
                **stamp, "outcome": "RETEST", "visual": "CONFIRMED", "reviewed_files": {}}))
            self.assertNotIn("已确认", render(root))
            self.assertIn("图已更新，待复核", render(root))
            (case / "inputs.json").write_text(json.dumps({**stamp, "image_id": "sha256:new"}))
            self.assertNotIn("需复测", render(root))
            self.assertNotIn("已确认", render(root))
            self.assertNotIn("private-", page)
            for value in ("近似重建", "HTTP 403", "交付校验通过"):
                self.assertIn(value, page)
            archive.write_bytes(b"changed")
            self.assertIn("交付校验异常", render(root))

    def test_visual_result_is_separate_from_data_and_bound_to_files(self):
        from scripts.blind_summary import visual_status
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp)
            data = {"ok": True, "convergence_status": "PASSED",
                    "expected_data_differences": ["reconstructed input"], "reviewed_files": {},
                    "text_collision_audit": {"available": True, "collision_count": 0, "clipped_count": 0}}
            for name in ("example_output/preview.png", "example_output/preview.pdf", "figure_ref/original_figure.png"):
                target = job / "package" / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"same")
                data["reviewed_files"][name] = hashlib.sha256(b"same").hexdigest()
            self.assertEqual(visual_status(job, data), ("视觉通过", "0 / 0"))
            data["text_collision_audit"]["radial_capacity"] = {
                "ink": {"available": True, "contact_count": 4, "label_count": 15}}
            self.assertEqual(visual_status(job, data), ("待修正", "0 / 0，笔画接触 4 处"))
            del data["text_collision_audit"]["radial_capacity"]
            data["text_collision_audit"]["clipped_count"] = 1
            self.assertEqual(visual_status(job, data), ("待修正", "0 / 1"))
            data["text_collision_audit"]["clipped_count"] = 0
            target.write_bytes(b"changed")
            self.assertEqual(visual_status(job, data)[0], "需重新评审")
            data["blocking_defects"] = [{"id": "previous-label"}]
            self.assertEqual(visual_status(job, data), ("需重新评审", "上轮 0 / 0"))

    def test_local_preflight_cannot_stand_in_for_a_review_or_follow_a_different_render(self):
        from scripts.blind_summary import summarize
        with tempfile.TemporaryDirectory() as tmp:
            case = Path(tmp) / "case01"
            job = case / "jobs/trial"
            work = job / "_work"
            work.mkdir(parents=True)
            files = {}
            for name in ("example_output/preview.png", "example_output/preview.pdf", "figure_ref/original_figure.png"):
                p = job / "package" / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(name.encode())
                files[name] = hashlib.sha256(p.read_bytes()).hexdigest()
            item = {"event": "handoff_text_check", "files": files,
                    "observed": {"collision_count": 2, "clipped_count": False, "ink_contacts": 5,
                                 "outside": "private-text"}}
            (work / "progress.json").write_text(json.dumps({"budget": {"events": [item]}}))
            row = summarize(case)
            self.assertEqual(row[8], "未评审")
            self.assertEqual(row[10], "当前稿预检发现文字框相交 2 处，笔画接触 5 处")
            self.assertNotIn("private-text", str(row))
            p.write_bytes(b"new reference")
            self.assertEqual(summarize(case)[10], "—")

    def test_snapshot_only_contains_runtime_and_approved_style(self):
        buf = io.BytesIO()
        approved = ["main.py", blind.SKILL+"/SKILL.md", blind.SKILL+"/scripts/new_case.py",
                    "agent/react_tool_agent.py", "tools/visual_critic.py", "tools/column_profile.py",
                    "tools/membership_evidence.py", "tools/membership_plot.py", "tools/visual_candidates.py",
                    blind.SKILL+"/references/signed-chords.R",
                    blind.SKILL+"/references/radial-labels.R",
                    blind.SKILL+"/references/chord-endpoints.R",
                    blind.SKILL+"/references/signed-draws.R",
                    blind.SKILL+"/references/signed-profile.R"]
        denied = ["jobs/b01/main.py", "workflow_training_v0/agent/demo.py", ".env", "tools/cache/data.tsv",
                  "examples/plot.R", "tools/../answer.py", "data/output.zip", "tests/test.py",
                  blind.SKILL+"/examples/answer.zip", blind.SKILL+"/scripts/inputs.csv",
                  blind.SKILL+"/references/solution.R"]
        with ZipFile(buf, "w") as archive:
            for name in approved + denied:
                archive.writestr(name, b"demo")
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "input"
            dest.mkdir()
            style = Path(tmp) / "reference.zip"
            style.write_bytes(b"unapproved")
            with self.assertRaises(ValueError):
                blind.snapshot(dest, style, "HEAD")
            self.assertFalse(list(dest.iterdir()))
            style.write_bytes(b"approved")
            with patch.object(blind, "STYLE_SHA", hashlib.sha256(b"approved").hexdigest()), \
                    patch.object(blind, "git", return_value=buf.getvalue()):
                manifest = blind.snapshot(dest, style, "HEAD")
            self.assertEqual(set(manifest), set(approved + [blind.STYLE]))
            self.assertEqual(set(manifest), {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()})

    def test_optional_model_proxy_is_passed_via_stdin_only(self):
        proxy = "http://proxy.invalid:1234"
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)/"check"
            with patch.dict(os.environ, {"OPENAI_HTTPS_PROXY": proxy, "OPENAI_API_KEY": "private-key",
                                         "PAPERPLOT_DOWNLOAD_PROXY": "http://files.invalid:81"}, clear=True), \
                    patch.object(blind, "git", return_value=b"abc"), \
                    patch.object(blind.subprocess, "check_output", return_value=b"image"), \
                    patch.object(blind, "snapshot", return_value={}), \
                    patch.object(blind.subprocess, "run") as run, \
                    patch.object(blind, "finish_trial", return_value="ERROR"):
                run.return_value.returncode = 0
                blind.trial("paper", "Fig. 2", None, dest)
            record = json.loads((dest/"inputs.json").read_bytes())
            self.assertTrue(record["model_https_proxy"])
            self.assertTrue(record["download_https_proxy"])
            self.assertEqual(json.loads(run.call_args.kwargs["input"])["PAPERPLOT_DOWNLOAD_PROXY"],
                             "http://files.invalid:81")
            self.assertEqual(json.loads(run.call_args.kwargs["input"])["OPENAI_HTTPS_PROXY"], proxy)
            for private in (proxy, "private-key", "files.invalid"):
                self.assertNotIn(private, str(record))
                self.assertNotIn(private, str(run.call_args.args[0]))

    def test_failed_image_or_style_preflight_leaves_the_slot_free(self):
        from subprocess import CalledProcessError
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "case05"
            with patch.object(blind, "git", return_value=b"abc"), \
                    patch.object(blind.subprocess, "check_output", side_effect=CalledProcessError(1, "docker")), \
                    self.assertRaises(CalledProcessError):
                blind.trial("", "", None, path, preflight=True)
            self.assertFalse(path.exists())
            with patch.object(blind, "git", return_value=b"abc"), \
                    patch.object(blind.subprocess, "check_output", return_value=b"image"), \
                    patch.object(blind, "snapshot", side_effect=ValueError("template")), self.assertRaises(ValueError):
                blind.trial("", "", None, path, preflight=True)
            self.assertFalse(path.exists())

    def test_standalone_heartbeat_is_host_only_and_expires(self):
        from scripts.blind_summary import following, request_status
        import time

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            case = root / "case03"
            case.mkdir()
            progress = {"status": "RUNNING", "step": 7, "updated": time.time()}
            marker = case / "host.running"
            with self.assertRaisesRegex(RuntimeError, "stopped"), blind._host_heartbeat(case):
                self.assertTrue(following(root))
                self.assertNotIn("最后记录", request_status(case, progress))
                os.utime(marker, (1, 1))
                self.assertFalse(following(root))
                self.assertIn("最后记录", request_status(case, progress))
                raise RuntimeError("stopped")
            self.assertFalse(marker.exists())

    def test_trial_does_not_reuse_an_output_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileExistsError):
                blind.trial("paper", "Fig 1", None, Path(tmp))
        args = blind.command("runtime", "empty", "image", [])
        self.assertIn("--init", args)
        self.assertEqual([args[i+1] for i,a in enumerate(args) if a=="--mount"],
                         ["type=bind,source=runtime,target=/app,readonly",
                          "type=bind,source=empty,target=/app/jobs"])
        self.assertNotIn("--resume", args)
        self.assertNotIn("OPENAI_API_KEY", " ".join(args))

    def test_reference_supplied_to_final_browser_check(self):
        bridge = BackendSkillBridge()
        with patch.object(bridge, "_run_script") as run:
            bridge.run_report_audit("package", blind.STYLE)
            run.assert_called_once_with("audit_gsea_report.py",
                                        [str(Path("package").resolve()), str(Path(blind.STYLE).resolve())])
