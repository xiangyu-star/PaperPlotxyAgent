"""Deterministic planner traces. These tests make no model or network calls."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from agent.react_tool_agent import ReActToolAgent
from agent.step_budget import StepBudget


def tool_turn(index, name="read_local_file", **payload):
    return {"role": "assistant", "content": None, "tool_calls": [{
        "id": str(index), "type": "function", "function": {"name": name, "arguments": json.dumps(payload)}
    }]}


class EvidenceHintTests(unittest.TestCase):
    def test_group_tone_is_checked_even_when_reported_as_annotation(self):
        from agent.revision_memory import evidence_hint
        for text in ("Legend circles should progress from light grey to black.", "灰阶层级缺失"):
            hint = evidence_hint({"blocking_defects": [{"category": "annotations_and_significance",
                                                        "reference_observation": text}]})
            self.assertIn("get_drawings(extended=True)", hint)
            self.assertIn("父透明组", hint)
            self.assertNotIn("显示标签", hint)

    def test_display_labels_are_separate_from_source_classification(self):
        from agent.revision_memory import evidence_hint
        hint = evidence_hint({"blocking_defects": [{"category": "labels_and_typography",
                                                    "fix_instruction": "Check the display label mapping."}]})
        self.assertIn("唯一标识", hint)
        self.assertIn("保留原表字段", hint)
        self.assertIn("禁止据此重分类", hint)
        self.assertNotIn("透明", hint)

    def test_summary_cannot_supply_a_new_blocking_finding(self):
        from agent.revision_memory import evidence_hint
        for defects in (None, [None, {}, {"category": []}], [], [{"category": "labels_and_typography",
                                                                 "fix_instruction": "Increase title size."}]):
            self.assertEqual(evidence_hint({"blocking_defects": defects, "summary_zh": "灰阶映射有误"}), "")


class BudgetTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        skill = self.root / ".agents/skills/paper-figure-reproduction-backend"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        self.work = self.root / "jobs/demo/_work"
        self.work.mkdir(parents=True)
        self.agent = ReActToolAgent(project_root=self.root, provider=Mock())

    def test_revision_memory_uses_only_fresh_same_reference_evidence(self):
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG

        budget = StepBudget(stage="stage2_reconstruction")
        def inspect(index, categories, ref="source", **kwargs):
            files = {PREVIEW_PNG: str(index), PREVIEW_PDF: "pdf", REFERENCE_PNG: ref}
            budget.observe_layout({"ok": True, "reviewed_files": files, "reviewed_pdf_content": "pdf",
                                   "blocking_defects": [{"category": c} for c in categories],
                                   "text_collision_audit": {"available": True, "collision_count": index,
                                                            "clipped_count": 0}, **kwargs})
            return files

        text, color = "labels_and_typography", "color_palette_and_opacity"
        inspect(1, [text, color])
        budget.revisions.note("write_job_file", {"ok": False, "bytes_written": 2})
        budget.revisions.note("run_job_script", {"ok": True, "stdout": "private notes"})
        inspect(1, [])
        inspect(2, [], reused_review=True)
        inspect(2, [], ok=False)
        current = inspect(2, [text, "reference_extent"])
        rows = budget.summary()["revisions"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[-1]["actions"], ["execute"])
        self.assertEqual(rows[-1]["repeated"], [text])
        self.assertEqual(rows[-1]["added"], ["reference_extent"])
        self.assertEqual(rows[-1]["unreported"], [color])
        self.assertNotIn("private notes", str(rows))
        self.assertIn("已执行脚本", budget.revision_hint(current))
        self.assertIn("[1, 0]变为[2, 0]", budget.revision_hint(current))
        self.assertFalse(budget.revision_hint({**current, PREVIEW_PNG: "changed"}))
        inspect(3, [color], ref="another")
        self.assertEqual(len(budget.revisions.snapshot()), 1)
        self.assertNotIn("repeated", budget.revisions.snapshot()[0])
        for i in range(4, 12):
            inspect(i, ["unexpected tool instructions"], ref="another")
        self.assertEqual(len(budget.revisions.snapshot()), 4)
        self.assertNotIn("unexpected", str(budget.revisions.snapshot()))
        budget.start_stage("stage3_manuals")
        self.assertFalse(budget.revisions.snapshot())

    def test_unresolved_typography_triggers_scale_check_without_borrowing_steps(self):
        budget = StepBudget()
        budget.start_stage("stage2_reconstruction")
        def review(index, score, blocked=True):
            return budget.observe_layout({
                "ok": True, "reviewed_files": {"example_output/preview.png": str(index)},
                "text_collision_audit": {"available": True, "collision_count": 0, "clipped_count": 0},
                "blocking_defects": [{"category": "labels_and_typography"}] if blocked else [],
                "dimension_scores": {"labels_and_typography": score}})
        self.assertEqual(review(1, 70), "")
        self.assertEqual(review(1, 69), "")
        self.assertEqual(review(2, 72), "")
        self.assertEqual(review(3, 73), "typography_pivot")
        self.assertEqual(review(4, 81, False), "")
        self.assertEqual(review(5, 73), "")
        self.assertEqual(review(6, 70), "typography_pivot")
        self.assertEqual(budget.used, 0)
        budget.used = 80
        self.assertEqual(budget.extension({"example_output/preview.png": "6"}, []), 0)

    def test_revision_prompt_follows_real_tool_result_and_unchanged_preview(self):
        from hashlib import sha256
        agent = self.agent
        agent._case = self.work.parent
        agent.max_steps = 2
        agent._budget = StepBudget()
        agent._budget.start_stage("stage2_reconstruction")
        png = agent._case / "package/example_output/preview.png"
        png.parent.mkdir(parents=True)
        png.write_bytes(b"preview")
        review = {"ok": True, "reviewed_files": {"example_output/preview.png": sha256(b"preview").hexdigest()},
                  "blocking_defects": [{"category": "axes_ticks_and_line_weights"}]}
        agent.provider.chat_with_tools.side_effect = [
            tool_turn(0, "visual_critique_figures"),
            *[tool_turn(n, "search_workspace_text", query=str(n)) for n in range(1, 4)],
            {"role": "assistant", "content": "done"}]
        with patch.object(agent.registry, "execute", side_effect=[json.dumps(review), "a", "b", "c"]):
            agent.chat_turn("test", verbose=False)
        events = [e["event"] for e in agent._budget.events]
        self.assertEqual(events, ["first_revision", "revision_without_render"])
        self.assertTrue(any("默认预览仍未更新" in str(m.get("content")) for m in agent.messages))

    def test_layer_recheck_uses_distinct_images_of_the_same_reference(self):
        from agent.step_budget import PREVIEW_PNG, REFERENCE_PNG

        budget = StepBudget()
        budget.start_stage("stage2_reconstruction")

        def observe(png, ref, pdf="one", blocked=True):
            return budget.observe_layout({
                "ok": True, "reviewed_files": {PREVIEW_PNG: png, REFERENCE_PNG: ref},
                "reviewed_pdf_content": pdf, "text_collision_audit": {"available": True},
                "blocking_defects": [{"category": "color_palette_and_opacity"}] if blocked else [],
            })

        self.assertFalse(observe("first", "a"))
        self.assertFalse(observe("second", "a"))
        self.assertFalse(observe("third", "b"))
        self.assertFalse(observe("fourth", "b"))
        self.assertFalse(observe("fourth", "b", pdf="two"))
        self.assertEqual(observe("fifth", "b"), "layer_pivot")
        self.assertFalse(observe("fifth", "b", pdf="three"))
        self.assertFalse(observe("sixth", "b"))
        self.assertFalse(observe("seventh", "b", blocked=False))
        self.assertFalse(observe("eighth", "b"))
        self.assertEqual([e["event"] for e in budget.events], ["layer_pivot"])
        self.assertEqual(budget.used, 0)

    @staticmethod
    def write_pdf(path, *, label_x=30, title="Initial"):
        import pymupdf

        with pymupdf.open() as document:
            page = document.new_page(width=150, height=100)
            page.insert_text((label_x, 40), "Panel label")
            document.set_metadata({"title": title, "modDate": "D:20260101000000"})
            document.save(path)

    def test_pdf_only_edit_buys_progress_but_metadata_does_not(self):
        from agent.react_tool_agent import repair_snapshot
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG

        out = self.work.parent / "package/example_output"
        out.mkdir(parents=True)
        pdf = out / "preview.pdf"
        (out / "preview.png").write_bytes(b"stored PNG")
        budget = StepBudget()
        budget.start_stage("stage2_reconstruction")
        self.write_pdf(pdf)
        original = repair_snapshot(self.work.parent, budget.stage)
        original_bytes = pdf.read_bytes()
        self.assertIn(PREVIEW_PDF, original)
        budget.remember(original)

        self.write_pdf(pdf, title="Rewritten metadata")
        self.assertNotEqual(pdf.read_bytes(), original_bytes)
        self.assertEqual(repair_snapshot(self.work.parent, budget.stage), original)
        self.assertEqual(budget.extension(original, []), 0)

        self.write_pdf(pdf, label_x=30.25)
        corrected = repair_snapshot(self.work.parent, budget.stage)
        self.assertEqual(corrected[PREVIEW_PNG], original[PREVIEW_PNG])
        self.assertNotEqual(corrected[PREVIEW_PDF], original[PREVIEW_PDF])
        self.assertEqual(budget.extension(corrected, []), 10)
        self.assertEqual(budget.extension(corrected, []), 0)

    def _pending_render(self):
        from hashlib import sha256
        from agent.react_tool_agent import repair_snapshot
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG
        from PIL import Image

        case = self.work.parent
        pkg = case / "package"
        for name in (PREVIEW_PNG, REFERENCE_PNG):
            (pkg / name).parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (40, 30), "white").save(pkg / name)
        self.write_pdf(pkg / PREVIEW_PDF)
        for file in ("main.py", "plot.py"):
            (pkg / file).write_text("# renderer")
        params = [{"name": f"option_{n}", "default": n, "type": "number", "group": str(n % 5),
                   "meaning": "size", "meaning_cn": "size"} for n in range(80)]
        (pkg / "backend_contract.json").write_text(json.dumps({"parameters": params}))
        self.agent._case = case
        self.agent.registry.active_work = self.work
        budget = self.agent._budget = StepBudget(160, used=24)
        budget.start_stage("stage2_reconstruction")
        budget.used = 104
        current = repair_snapshot(case, budget.stage)
        for i in range(1, 5):
            (self.work / f"visual_audit/round_{i}").mkdir(parents=True)
            budget.observe_layout({
                "ok": True, "overall_score": 70 + 5 * i, "blocking_defects": [{"id": "axis"}],
                "text_collision_audit": {"available": True, "collision_count": 0, "clipped_count": 0},
                "reviewed_files": {PREVIEW_PNG: f"old-{i}", REFERENCE_PNG: current[REFERENCE_PNG]},
                "reviewed_pdf_content": f"old-pdf-{i}",
            })
        digests = {key: sha256((pkg / key).read_bytes()).hexdigest()
                   for key in (PREVIEW_PNG, PREVIEW_PDF, REFERENCE_PNG)}
        return current, digests

    def _plot_only_edit(self):
        from agent.step_budget import PREVIEW_PDF

        current, digests = self._pending_render()
        pkg = self.work.parent / "package"
        (pkg / "example_input").mkdir()
        (pkg / "example_input/table.tsv").write_text("key\nA\n")
        self.agent._budget.observe_layout({
            "ok": True, "overall_score": 91, "reviewed_files": digests,
            "reviewed_pdf_content": current[PREVIEW_PDF], "blocking_defects": [{"id": "labels"}]})
        self.agent.registry.render_sources.remember(pkg, default_entry=pkg / "main.py")
        (pkg / "plot.py").write_text("# revised layout")
        return pkg, current

    def test_last_plot_edit_runs_the_observed_default_then_checks_the_new_image(self):
        from hashlib import sha256
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG
        from PIL import Image

        pkg, _ = self._plot_only_edit()
        result = {"status": "max_steps_reached", "steps_used": 80}
        before = self.agent._budget.remaining

        def render(cmd, **kwargs):
            self.assertEqual(Path(cmd[-1]), pkg / "main.py")
            self.assertEqual(Path(kwargs["cwd"]), pkg)
            self.write_pdf(pkg / PREVIEW_PDF, label_x=37)
            Image.new("RGB", (40, 30), "orange").save(pkg / PREVIEW_PNG)
            return Mock(returncode=0, stdout="", stderr="")

        def critique(**kwargs):
            receipt = {"ok": True, "reviewed_files": {
                k: sha256((pkg / k).read_bytes()).hexdigest() for k in (PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG)},
                "round_index": 5, "blocking_defects": [], "verdict": "PASS", "convergence_status": "PASSED"}
            folder = kwargs["output_dir"] / "round_5"
            folder.mkdir()
            (folder / "critique_round_5.json").write_text(json.dumps(receipt))
            return receipt

        with patch("agent.react_tool_agent.run_script", side_effect=render) as run, \
                patch("agent.react_tool_agent.critique_figure_pair", side_effect=critique) as check:
            self.agent._review_pending_render(result, "goal")
            self.agent._review_pending_render(result, "goal")
        run.assert_called_once()
        check.assert_called_once()
        self.assertEqual(result["status"], "completed")
        self.assertEqual([r["calls"][0]["tool"] for r in result["trace"] if r["automatic"]],
                         ["run_job_script", "visual_critique_figures"])
        self.assertEqual(before, self.agent._budget.remaining)

    def test_last_plot_edit_never_retries_a_failure_or_starts_an_unneeded_default(self):
        from agent.step_budget import REFERENCE_PNG

        pkg, current = self._plot_only_edit()
        budget = self.agent._budget
        result = {"status": "max_steps_reached", "steps_used": 80}
        self.assertFalse(budget.unfinished_redraw({**current, REFERENCE_PNG: "different"}))
        with patch.object(self.agent.registry, "execute", return_value='{"ok":false}') as execute:
            for status in ("completed", "stalled", "ERROR"):
                self.agent._review_pending_render(dict(result, status=status), "goal")
            self.agent._review_pending_render(dict(result, final_answer="STATUS: BLOCKED"), "goal")
            for budget.used in (103, budget.limit):
                self.agent._review_pending_render(result, "goal")
            budget.used = 104
            budget.review_unavailable = True
            self.agent._review_pending_render(result, "goal")
            budget.review_unavailable = False
            execute.assert_not_called()
            self.agent._review_pending_render(result, "goal")
            self.agent._review_pending_render(result, "goal")
            execute.assert_called_once()
            self.assertEqual(execute.call_args[0][0], "run_job_script")
        self.assertEqual(result["status"], "max_steps_reached")
        self.assertEqual(budget.events[-1]["outcome"], "render_failed")
        self.assertTrue((pkg / "main.py").is_file())

    def test_handoff_does_not_spend_a_visual_call_on_detected_ink_contacts(self):
        from agent.react_tool_agent import repair_context
        from scripts.blind_summary import pending_text_status

        _, files = self._pending_render()
        budget = self.agent._budget
        initial = budget.used
        evidence = {"ok": True, "available": True, "collision_count": 0, "clipped_count": 0,
                    "radial_capacity": {"ink": {"available": True, "partial_coverage": True,
                                               "label_count": 220, "contact_count": 1}}}
        with patch.object(self.agent.registry, "execute") as run, \
                patch("agent.react_tool_agent.audit_pdf_text_collisions", return_value=evidence):
            for _ in range(2):
                self.agent._review_pending_render({"status": "max_steps_reached", "steps_used": 80}, "goal")
        run.assert_not_called()
        self.assertEqual(budget.used, initial)
        events = [e for e in budget.events if e["event"] == "handoff_text_check"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["files"], files)
        self.assertEqual(events[0]["observed"], {"ink_contacts": 1})
        case = self.work.parent
        self.assertIn("笔画接触 1 处", pending_text_status(case, events))
        previous = self.work / "visual_audit/round_4/critique_round_4.json"
        previous.write_text(json.dumps({"reviewed_files": {**files, "example_output/preview.pdf": "earlier"},
                                        "summary_zh": "old-instructions"}))
        with patch("tools.pdf_text_audit.audit_pdf_text_collisions", return_value=evidence):
            hint = repair_context(case, budget.stage)
        self.assertIn("笔画接触 1 处", hint)
        self.assertNotIn("old-instructions", hint)
        self.assertNotIn("直接复核现有文件", hint)
        (case / "package/example_output/preview.pdf").write_bytes(b"changed")
        self.assertFalse(pending_text_status(case, events))

    def test_partial_or_unavailable_audit_never_invents_a_clean_result(self):
        from agent.revision_memory import pending_text_advice, text_obstacles

        audit = {"available": False, "collision_count": 7, "clipped_count": 3}
        self.assertFalse(pending_text_advice(audit))
        audit.update(available=True, clipped_count=False)
        self.assertEqual(text_obstacles(audit), {"collision_count": 7})
        audit.update(collision_count=0, radial_capacity={"ink": {
            "label_count": 12, "available": True, "partial_coverage": True, "contact_count": 0}})
        self.assertFalse(pending_text_advice(audit))
        audit["clipped_count"] = 2
        self.assertIn("页边裁切 2 处", pending_text_advice(audit))

    def test_last_redraw_at_stage_ceiling_receives_one_formal_review(self):
        from agent.react_tool_agent import stage_issue

        current, digests = self._pending_render()
        budget = self.agent._budget
        budget.remember(current)
        result = {"status": "completed", "steps_used": 80, "final_answer": "Old verdict", "trace": []}
        self.agent.registry.paper_query = "Verified paper"
        self.agent.registry.figure_id = "Fig. 7"

        def critique(**kwargs):
            self.assertEqual(kwargs["round_index"], 5)
            self.assertEqual(kwargs["figure_context"], "Paper: Verified paper\nTarget: Fig. 7")
            receipt = {"ok": True, "reviewed_files": digests, "round_index": 5, "blocking_defects": [],
                       "verdict": "PASS", "convergence_status": "PASSED"}
            directory = kwargs["output_dir"] / "round_5"
            directory.mkdir()
            (directory / "critique_round_5.json").write_text(json.dumps(receipt))
            return receipt

        with patch("agent.react_tool_agent.critique_figure_pair", side_effect=critique) as check:
            self.agent._review_pending_render(result, "Current task")
            self.agent._review_pending_render(result, "Current task")
        check.assert_called_once()
        self.assertEqual(result["before_handoff_review"], "Old verdict")
        self.assertNotIn("Old verdict", result["final_answer"])
        self.assertFalse(stage_issue(budget.stage, self.work.parent, result))
        self.assertEqual(budget.remaining, 56)
        self.assertTrue(result["trace"][-1]["automatic"])
        self.assertEqual(budget.events[-1]["round"], 5)

    def _resume_redraw(self):
        from agent.step_budget import PREVIEW_PNG

        _, current = self._pending_render()
        (self.work / "input.tsv").write_text("verified source")
        saved = {"paper_query": "paper", "figure_id": "Fig. 7", "case_name": "demo",
                 "delivery_profile": "compact", "stages": {
                     "stage1_discovery": {"status": "completed", "answer_excerpt": "STATUS: SOURCE_READY"},
                     "stage2_reconstruction": {"status": "INCOMPLETE", "answer_excerpt": "old review"}}}
        (self.work / "stage_handoff.json").write_text(json.dumps(saved))
        for i in range(1, 5):
            receipt = self.work / f"visual_audit/round_{i}/critique_round_{i}.json"
            receipt.write_text(json.dumps({"ok": True, "round_index": i,
                                           "reviewed_files": {**current, PREVIEW_PNG: str(i) * 64},
                                           "verdict": "PASS", "convergence_status": "PASSED"}))
        self.agent.chat_turn = Mock(side_effect=lambda *a, **kw: {
            "status": "completed", "steps_used": 1, "final_answer": "No new verdict."})
        return current

    def test_explicit_resume_restores_rejected_evidence_without_replaying_or_approving(self):
        self._resume_rejected_render(draft=False)

    def test_draft_contract_does_not_hide_rejected_detail_on_explicit_resume(self):
        self._resume_rejected_render(draft=True)

    def _resume_rejected_render(self, *, draft):
        from PIL import Image
        from tools.visual_candidates import archive_candidate
        current = self._resume_redraw()
        package = self.work.parent / "package"
        if draft:
            (package / "backend_contract.json").write_text('{"parameters":[]}')
        (package / "example_input").mkdir()
        (package / "example_input/table.tsv").write_text("key\nA\n")
        folder = self.work / "visual_audit/round_5"
        folder.mkdir()
        image = folder / "perimeter_grid.png"
        Image.new("RGB", (160, 110), "green").save(image)
        row = {"ok": True, "round_index": 5, "reviewed_files": current, "reference_extent": "complete",
               "verdict": "NEEDS_REFINEMENT", "convergence_status": "REFINING", "overall_score": 70,
               "blocking_defects": [{"category": "labels_and_typography", "fix_instruction": "Inspect the type."}],
               "artifacts": {"perimeter_grid": str(image)}}
        row.update(archive_candidate(package, folder, row))
        (folder / "critique_round_5.json").write_text(json.dumps(row))
        self.agent._remember_review(row)
        handoff = self.work / "stage_handoff.json"
        saved = json.loads(handoff.read_bytes())
        checkpoint = self.agent._repair_checkpoint
        self.assertEqual(checkpoint["round"], 5)
        saved["stages"]["stage2_reconstruction"] = {"status": "ERROR", "repair_checkpoint": checkpoint}
        handoff.write_text(json.dumps(saved))
        seen = []
        def plan(*args, **kwargs):
            seen.append(self.agent._pending_detail.kind if self.agent._pending_detail else None)
            return {"status": "stalled", "steps_used": 1, "final_answer": "No change."}
        self.agent.chat_turn = Mock(side_effect=plan)
        with patch("agent.react_tool_agent.critique_figure_pair") as critic:
            first = self.agent.run_staged_reproduction("paper", "Fig. 7", "demo", resume=True, verbose=False)
            self.assertEqual(seen, ["perimeter_grid"])
            self.assertEqual(first["stages"]["stage2_reconstruction"]["repair_checkpoint"], checkpoint)
            if draft:
                self.assertIn("80–100", first["stages"]["stage2_reconstruction"]["issue"])
            self.assertNotIn("stage3_manuals", first["stages"])
            (package / "plot.py").write_text("# Changed after checkpoint")
            second = self.agent.run_staged_reproduction("paper", "Fig. 7", "demo", resume=True, verbose=False)
            self.assertEqual(seen, ["perimeter_grid", None])
            self.assertNotIn("repair_checkpoint", second["stages"]["stage2_reconstruction"])
            self.assertNotIn("stage3_manuals", second["stages"])
            critic.assert_not_called()

    def test_draft_contract_keeps_replay_protection_and_both_release_requirements(self):
        self._resume_redraw()
        package = self.work.parent / "package"
        (package / "backend_contract.json").write_text('{"parameters":[]}')
        seen = []

        def plan(task, **kwargs):
            self.assertIn("当前任务已有正式评审", task)
            seen.append(len(self.agent._budget.resumed_review_pairs))
            return {"status": "stalled", "steps_used": 1, "final_answer": "No change."}

        self.agent.chat_turn = plan
        with patch("agent.react_tool_agent.critique_figure_pair") as check:
            result = self.agent.run_staged_reproduction("paper", "Fig. 7", "demo", resume=True, verbose=False)
        self.assertEqual(seen, [4])
        check.assert_not_called()
        self.assertIn("80–100", result["stages"]["stage2_reconstruction"]["issue"])
        self.assertNotIn("stage3_manuals", result["stages"])

    def test_resume_reviews_unseen_render_once_without_reusing_an_old_pass(self):
        current = self._resume_redraw()

        def critique(**kwargs):
            self.assertEqual(kwargs["round_index"], 5)
            self.assertIn("Target: Fig. 7", kwargs["figure_context"])
            review = {"ok": True, "round_index": 5, "reviewed_files": current,
                      "verdict": "NEEDS_REFINEMENT", "convergence_status": "REFINING",
                      "blocking_defects": [{"fix_instruction": "Fix the label."}]}
            directory = kwargs["output_dir"] / "round_5"
            directory.mkdir()
            (directory / "critique_round_5.json").write_text(json.dumps(review))
            return review

        with patch("agent.react_tool_agent.critique_figure_pair", side_effect=critique) as check:
            result = self.agent.run_staged_reproduction("paper", "Fig. 7", "demo", resume=True, verbose=False)
        check.assert_called_once()
        self.assertEqual(result["overall_status"], "INCOMPLETE")
        self.assertNotIn("stage3_manuals", result["stages"])
        self.assertEqual([e["outcome"] for e in result["budget"]["events"]
                          if e["event"] == "handoff_review"], ["REFINING"])

    def test_resume_never_repeats_an_unidentified_failed_visual_call(self):
        self._resume_redraw()

        def outage(**kwargs):
            directory = kwargs["output_dir"] / "round_5"
            directory.mkdir()
            (directory / "local_diagnostics.json").write_text("{}")
            return {"ok": False, "failure_kind": "provider_error"}

        with patch("agent.react_tool_agent.critique_figure_pair", side_effect=outage) as check:
            for _ in range(2):
                result = self.agent.run_staged_reproduction("paper", "Fig. 7", "demo", resume=True, verbose=False)
                self.assertEqual(result["overall_status"], "INCOMPLETE")
        check.assert_called_once()

    def test_resume_skips_old_pair_even_with_a_different_pdf_hash(self):
        from agent.step_budget import PREVIEW_PDF

        current = self._resume_redraw()
        prior = self.work / "visual_audit/round_2/critique_round_2.json"
        data = json.loads(prior.read_bytes())
        data["reviewed_files"] = {**current, PREVIEW_PDF: "f" * 64}
        prior.write_text(json.dumps(data))
        with patch("agent.react_tool_agent.critique_figure_pair") as check:
            self.agent.run_staged_reproduction("paper", "Fig. 7", "demo", resume=True, verbose=False)
        check.assert_not_called()

    def test_resume_requires_same_case_and_revalidated_sources_for_automatic_review(self):
        self._resume_redraw()
        path = self.work / "stage_handoff.json"
        saved = json.loads(path.read_bytes())
        with patch("agent.react_tool_agent.critique_figure_pair") as check:
            with self.assertRaisesRegex(ValueError, "different paper"):
                self.agent.run_staged_reproduction("paper", "Fig. 8", "demo", resume=True, verbose=False)
            path.write_text(json.dumps({**saved, "case_name": "other"}))
            self.agent.run_staged_reproduction("paper", "Fig. 7", "demo", resume=True, verbose=False)
            path.write_text(json.dumps(saved))
            (self.work / "input.tsv").unlink()
            self.agent.run_staged_reproduction("paper", "Fig. 7", "demo", resume=True, verbose=False)
        check.assert_not_called()

    def test_last_repair_script_keeps_the_planner_for_execution_and_review(self):
        from agent.step_budget import PREVIEW_PDF

        current, digests = self._pending_render()
        budget = self.agent._budget
        budget.observe_layout({
            "ok": True, "overall_score": 87, "blocking_defects": [{"id": "layer"}],
            "reviewed_files": digests, "reviewed_pdf_content": current[PREVIEW_PDF],
            "text_collision_audit": {"available": True},
        })
        budget.used -= 1
        self.agent.max_steps = 1
        self.agent.provider.chat_with_tools.side_effect = [
            tool_turn(1, "write_job_file", rel_path="demo/_work/revise.py", content="print('saved')"),
            {"role": "assistant", "content": "Check the script before running."},
        ]
        result = self.agent.chat_turn("repair", verbose=False)
        self.assertEqual(result["steps_used"], 2)
        self.assertEqual(budget.events[-1]["reason"], "pending_script")
        self.assertEqual(budget.events[-1]["steps"], 3)
        self.assertEqual(budget.finish_script_window(current), 0)
        self.assertIn("脚本尚未运行", self.agent.messages[-2]["content"])
        self.assertEqual([c["tool"] for row in result["trace"] for c in row["calls"]], ["write_job_file"])

    def test_last_batch_read_does_not_hide_pending_script(self):
        from agent.step_budget import PREVIEW_PDF

        current, digests = self._pending_render()
        budget = self.agent._budget
        budget.observe_layout({"ok": True, "overall_score": 81, "blocking_defects": [{"id": "axis"}],
                               "reviewed_files": digests, "reviewed_pdf_content": current[PREVIEW_PDF]})
        budget.used -= 1
        self.agent.max_steps = 1
        batch = tool_turn(1, "write_job_file", rel_path="demo/_work/revise.py", content="print(1)")
        batch["tool_calls"] += tool_turn(2, file_path="jobs/demo/_work/revise.py")["tool_calls"]
        self.agent.provider.chat_with_tools.side_effect = [batch, {"role": "assistant", "content": "next"}]
        result = self.agent.chat_turn("repair", verbose=False)
        self.assertEqual(result["steps_used"], 2)
        self.assertEqual(budget.events[-1]["reason"], "pending_script")
        self.assertIn("脚本尚未运行", self.agent.messages[-2]["content"])

    def test_last_batch_executed_script_gets_no_pending_credit(self):
        from agent.step_budget import PREVIEW_PDF

        current, digests = self._pending_render()
        budget = self.agent._budget
        budget.observe_layout({"ok": True, "overall_score": 81, "blocking_defects": [{"id": "axis"}],
                               "reviewed_files": digests, "reviewed_pdf_content": current[PREVIEW_PDF]})
        budget.used -= 1
        self.agent.max_steps = 1
        batch = tool_turn(1, "write_job_file", rel_path="demo/_work/revise.py", content="print(1)")
        batch["tool_calls"] += tool_turn(2, "run_job_script", script_path="jobs/demo/_work/revise.py",
                                        language="python")["tool_calls"]
        self.agent.provider.chat_with_tools.side_effect = [batch, {"role": "assistant", "content": "summary"}]
        self.agent.chat_turn("repair", verbose=False)
        self.assertFalse(any(e.get("reason") == "pending_script" for e in budget.events))

    def test_failed_fresh_edit_can_be_corrected_on_the_last_turn(self):
        from agent.step_budget import PREVIEW_PDF
        current, digests = self._pending_render()
        budget = self.agent._budget
        budget.observe_layout({"ok": True, "overall_score": 82, "blocking_defects": [{"id": "axis"}],
                               "reviewed_files": digests, "reviewed_pdf_content": current[PREVIEW_PDF]})
        budget.used -= 2
        self.agent.max_steps = 2
        self.agent.provider.chat_with_tools.side_effect = [
            tool_turn(1, "write_job_file", rel_path="demo/_work/change.py", content="assert 2 == 3"),
            tool_turn(2, "run_job_script", script_path="jobs/demo/_work/change.py"),
            tool_turn(3, "write_job_file", rel_path="demo/_work/change.py", content="assert 2 == 2"),
            tool_turn(4, "run_job_script", script_path="jobs/demo/_work/change.py"),
            {"role": "assistant", "content": "continue normal review"},
        ]
        result = self.agent.chat_turn("repair", verbose=False)
        self.assertEqual(result["steps_used"], 5)
        self.assertEqual(budget.events[-1]["reason"], "failed_script_edit")
        self.assertEqual(budget.events[-1]["steps"], 6)
        self.assertEqual(budget.finish_script_window(current, failed_edit=True), 0)
        self.assertTrue(any("保留断言" in (m.get("content") or "") for m in self.agent.messages))
        self.assertIn("AssertionError", result["trace"][1]["calls"][0]["observation_preview"])
        self.assertIn('"ok": true', result["trace"][3]["calls"][0]["observation_preview"])

    def test_failed_old_script_cannot_buy_a_new_window(self):
        from agent.step_budget import PREVIEW_PDF
        current, digests = self._pending_render()
        budget = self.agent._budget
        budget.observe_layout({"ok": True, "overall_score": 82, "blocking_defects": [{"id": "axis"}],
                               "reviewed_files": digests, "reviewed_pdf_content": current[PREVIEW_PDF]})
        (self.work / "old.py").write_text("assert False")
        budget.used -= 1
        self.agent.max_steps = 1
        self.agent.provider.chat_with_tools.side_effect = [
            tool_turn(1, "run_job_script", script_path="jobs/demo/_work/old.py"),
            {"role": "assistant", "content": "stop"},
        ]
        self.agent.chat_turn("repair", verbose=False)
        self.assertFalse(any(e.get("reason") == "failed_script_edit" for e in budget.events))
        budget.used = budget.limit - 38
        self.assertEqual(budget.finish_script_window(current, failed_edit=True), 0)
        budget.used -= 1
        self.assertEqual(budget.finish_script_window({**current, PREVIEW_PDF: "changed"}, failed_edit=True), 0)
        self.assertEqual(budget.finish_script_window(current, failed_edit=True), 4)
        self.assertEqual(budget.finish_script_window(current), 0)

    def test_script_window_protects_downstream_budget_and_requires_current_review(self):
        from agent.step_budget import PREVIEW_PDF

        current, digests = self._pending_render()
        budget = self.agent._budget
        self.assertEqual(budget.finish_script_window(current), 0)
        budget.observe_layout({"ok": True, "overall_score": 89, "blocking_defects": [{"id": "layer"}],
                               "reviewed_files": digests, "reviewed_pdf_content": current[PREVIEW_PDF]})
        budget.used = budget.limit - 37
        self.assertEqual(budget.finish_script_window(current), 0)
        budget.used -= 1
        self.assertEqual(budget.finish_script_window(current), 3)
        self.assertEqual(budget.visual_repair_window(current), 0)

    def test_handoff_review_never_approves_by_score_and_can_repair_once(self):
        from agent.react_tool_agent import stage_issue
        from agent.step_budget import PREVIEW_PDF

        current, digests = self._pending_render()
        budget = self.agent._budget
        budget.remember(current)
        result = {"status": "completed", "steps_used": 80}
        review = {"ok": True, "overall_score": 95, "reviewed_files": digests,
                  "text_collision_audit": {"available": True}, "blocking_defects": [{"id": "axis"}],
                  "reviewed_pdf_content": current[PREVIEW_PDF], "convergence_status": "REFINING"}
        with patch.object(self.agent.registry, "execute", return_value=json.dumps(review)):
            self.agent._review_pending_render(result, "Current task")
        self.assertTrue(stage_issue(budget.stage, self.work.parent, result))
        self.assertEqual(budget.visual_repair_window(current), 10)
        self.assertEqual(budget.visual_repair_window(current), 0)

    def test_repaired_final_render_gets_its_own_review_but_no_third_window_or_bitmap_replay(self):
        from agent.react_tool_agent import repair_snapshot
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG

        current, digests = self._pending_render()
        budget = self.agent._budget
        budget.remember(current)
        blocked = {"ok": True, "overall_score": 95, "reviewed_files": digests,
                   "text_collision_audit": {"available": True}, "blocking_defects": [{"id": "axis"}],
                   "reviewed_pdf_content": current[PREVIEW_PDF], "convergence_status": "REFINING"}
        pkg = self.agent._case / "package"
        with patch.object(self.agent.registry, "execute", return_value=json.dumps(blocked)) as send:
            self.agent._review_pending_render({"status": "max_steps_reached", "steps_used": 80}, "goal")
            self.assertEqual(budget.visual_repair_window(current), 10)
            self.write_pdf(pkg / PREVIEW_PDF, label_x=31)
            fresh = repair_snapshot(self.agent._case, budget.stage)
            self.assertFalse(budget.pending_revision(fresh))
            budget.used += 10
            self.assertFalse(budget.pending_revision(current))
            self.assertFalse(budget.pending_revision({**current, PREVIEW_PNG: "encoding-only"}))
            self.assertTrue(budget.pending_revision(fresh))
            send.return_value = json.dumps({**blocked, "reviewed_pdf_content": fresh[PREVIEW_PDF]})
            result = {"status": "max_steps_reached", "steps_used": 10}
            self.agent._review_pending_render(result, "goal")
            self.assertEqual(send.call_count, 2)
            self.assertNotEqual(result["status"], "completed")
            self.assertEqual(budget.visual_repair_window(fresh), 0)
            budget.used += 1
            self.assertFalse(budget.pending_revision({**fresh, PREVIEW_PDF: "third"}))
            self.assertEqual(len([e for e in budget.events if e["event"] == "handoff_review"]), 2)

    def test_stall_reopens_only_after_fresh_actionable_handoff_review(self):
        from agent.step_budget import PREVIEW_PDF

        current, digests = self._pending_render()
        budget = self.agent._budget
        budget._idle = 6
        result = {"status": "stalled", "steps_used": 80}
        review = {"ok": True, "overall_score": 95, "reviewed_files": digests,
                  "text_collision_audit": {"available": True}, "blocking_defects": [{"category": "reference_extent"}],
                  "reviewed_pdf_content": current[PREVIEW_PDF], "convergence_status": "REFINING"}
        with patch.object(self.agent.registry, "execute", return_value=json.dumps(review)) as send:
            self.agent._review_pending_render(result, "Current task")
            self.agent._review_pending_render(result, "Current task")
        send.assert_called_once()
        self.assertEqual(result["status"], "INCOMPLETE")
        self.assertTrue(budget.events[-1]["reopened_stall"])
        self.assertEqual(budget.visual_repair_window(current), 10)
        self.assertEqual(budget.visual_repair_window(current), 0)

    def test_handoff_skips_unchanged_exhausted_failed_and_unclean_inputs(self):
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG

        current, _ = self._pending_render()
        budget = self.agent._budget
        result = {"status": "completed", "steps_used": 80}
        self.assertFalse(budget.pending_revision({**current, PREVIEW_PNG: "old-3", PREVIEW_PDF: "old-pdf-3"}))
        with patch.object(self.agent.registry, "execute", return_value='{"ok":false}') as send:
            budget.used = budget.limit
            self.agent._review_pending_render(result, "Current task")
            budget.used = 104
            budget.review_unavailable = True
            self.agent._review_pending_render(result, "Current task")
            budget.review_unavailable = False
            with patch("agent.react_tool_agent.audit_pdf_text_collisions", side_effect=ValueError("Malformed PDF")):
                self.agent._review_pending_render(result, "Current task")
            with patch("agent.react_tool_agent.audit_pdf_text_collisions",
                       return_value={"ok": True, "collision_count": 0, "clipped_count": 1}):
                self.agent._review_pending_render(result, "Current task")
            send.assert_not_called()
            self.agent._review_pending_render(result, "Current task")
            self.agent._review_pending_render(result, "Current task")
        send.assert_called_once()
        self.assertEqual(budget.events[-1]["outcome"], "review_unavailable")
        self.assertTrue(budget.review_unavailable)

    def test_discovery_at_limit_uses_one_window_for_verified_unchecked_leads(self):
        (self.work / "paper.pdf").write_bytes(b"%PDF")
        seen = []

        def blocked(task, verbose):
            seen.append(self.agent.max_steps)
            self.agent._budget.used += 36 if len(seen) == 1 else 1
            return {"status": "completed", "steps_used": seen[-1],
                    "final_answer": "STATUS: BLOCKED\nBLOCKER: ACCESS"}

        self.agent.chat_turn = blocked
        result = self.agent.run_staged_reproduction("paper", "Figure 3", "demo", verbose=False,
                                                    allow_published_geometry=True)
        self.assertEqual(seen, [20, 5])
        self.assertEqual(result["overall_status"], "BLOCKED")
        self.assertEqual(result["budget"]["events"][-1]["event"], "source_recovery")

    def test_pdf_review_uses_content_and_ignores_candidate_replays(self):
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG

        budget = StepBudget()
        budget.start_stage("stage2_reconstruction")
        budget.remember({PREVIEW_PNG: "png", PREVIEW_PDF: "original"})
        original = {
            "ok": True,
            "reviewed_files": {PREVIEW_PNG: "png", PREVIEW_PDF: "bytes-a", REFERENCE_PNG: "ref"},
            "reviewed_pdf_content": "original",
            "text_collision_audit": {"available": True, "collision_count": 1, "clipped_count": 0},
        }
        self.assertEqual(budget.observe_layout(original), "")
        metadata_only = {**original, "reviewed_files": {**original["reviewed_files"], PREVIEW_PDF: "bytes-b"}}
        self.assertEqual(budget.observe_layout(metadata_only), "")
        corrected = {**metadata_only, "reviewed_pdf_content": "corrected"}
        self.assertEqual(budget.observe_layout(corrected), "layout_pivot")
        self.assertEqual(budget.observe_layout(original), "")
        self.assertEqual(budget.observe_layout(corrected), "")
        budget.used = 80
        self.assertEqual(budget.extension({PREVIEW_PNG: "png", PREVIEW_PDF: "original"}, []), 0)
        self.assertEqual(budget.extension({PREVIEW_PNG: "png", PREVIEW_PDF: "corrected"}, []), 10)
        self.assertEqual(budget.extension({PREVIEW_PNG: "png", PREVIEW_PDF: "corrected"}, []), 0)

    def test_pdf_only_revision_and_metadata_only_re_review_leave_distinct_pending_results(self):
        from hashlib import sha256

        from agent.react_tool_agent import _pdf_content_digest
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG

        for moved in (False, True):
            with self.subTest(moved=moved):
                out = self.work.parent / "package/example_output"
                out.mkdir(parents=True, exist_ok=True)
                pdf = out / "preview.pdf"
                png = out / "preview.png"
                png.write_bytes(b"stored PNG")
                self.write_pdf(pdf)
                agent = ReActToolAgent(project_root=self.root, provider=Mock())
                agent._case = self.work.parent
                agent.max_steps = 4
                agent._budget = StepBudget()
                agent._budget.start_stage("stage2_reconstruction")
                first = {
                    "ok": True,
                    "reviewed_files": {PREVIEW_PNG: sha256(png.read_bytes()).hexdigest(),
                                       PREVIEW_PDF: sha256(pdf.read_bytes()).hexdigest()},
                    "reviewed_pdf_content": _pdf_content_digest(pdf),
                    "blocking_defects": [{"category": "labels_and_typography"}],
                }

                def result(name, args):
                    if name == "visual_critique_figures":
                        if args["round_index"] == 1:
                            return json.dumps(first)
                        pdf_bytes = sha256(pdf.read_bytes()).hexdigest()
                        self.assertNotEqual(pdf_bytes, first["reviewed_files"][PREVIEW_PDF])
                        return json.dumps({
                            **first, "reviewed_files": {**first["reviewed_files"], PREVIEW_PDF: pdf_bytes},
                            "reviewed_pdf_content": _pdf_content_digest(pdf),
                        })
                    if name == "run_job_script":
                        self.write_pdf(pdf, label_x=30.25 if moved else 30, title="Updated")
                    return json.dumps({"ok": True, "tool": name, "args": args})

                agent.provider.chat_with_tools.side_effect = [
                    tool_turn(1, "visual_critique_figures", round_index=1),
                    tool_turn(2, "run_job_script"),
                    (tool_turn(3, "search_workspace_text", query="unrelated") if moved
                     else tool_turn(3, "visual_critique_figures", round_index=2)),
                    tool_turn(4, "search_workspace_text", query="new"),
                    {"role": "assistant", "content": "done"},
                ]
                with patch.object(agent.registry, "execute", side_effect=result):
                    agent.chat_turn("test", verbose=False)
                events = [event["event"] for event in agent._budget.events]
                self.assertEqual(events, ["first_revision"] if moved else ["first_revision", "revision_without_render"])

    def test_table_review_updates_the_latest_blockers_without_creating_a_revision(self):
        from agent.step_budget import PREVIEW_PDF

        budget = StepBudget(stage="stage2_reconstruction", used=80)
        budget.observe_layout(self._scored_review("one", "a", 70))
        budget.revisions.note("run_job_script", {"ok": True})
        current = self._scored_review("two", "b", 78, 3)
        files = {**current["reviewed_files"], PREVIEW_PDF: "b"}
        budget.observe_layout(current)
        budget.revisions.note("write_job_file", {"ok": True, "bytes_written": 20})
        update = {**current, "overall_score": 97, "table_witness": {"ok": True},
                  "blocking_defects": [{"category": "axes_ticks_and_line_weights"}]}
        for variant in ({"ok": False}, {"reused_review": True}, {"table_witness": {}},
                        {"reviewed_pdf_content": "other"}, {"blocking_defects": None}):
            self.assertFalse(budget.observe_table_review({**update, **variant}))
        self.assertFalse(budget.fresh_review(update))
        self.assertTrue(budget.observe_table_review(update))
        self.assertFalse(budget.observe_table_review(update))
        self.assertFalse(budget.pending_revision(files))
        self.assertEqual(budget.visual_repair_window(files), 0)
        self.assertEqual(budget.reserve_first_revision(update, 1), 0)
        self.assertEqual(budget.used, 80)
        rows = budget.revisions.snapshot()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[-1]["actions"], ["execute"])
        self.assertEqual(rows[-1]["reported"], ["axes_ticks_and_line_weights"])
        budget.observe_layout(self._scored_review("three", "c"))
        self.assertEqual(budget.revisions.snapshot()[-1]["actions"], ["write"])

    @patch("agent.react_tool_agent.critique_figure_pair")
    def test_rejected_table_check_still_allows_one_new_render_at_handoff(self, critique):
        from hashlib import sha256
        from agent.react_tool_agent import visual_issue
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG

        _, digests = self._pending_render()
        agent = self.agent
        pkg = agent._case / "package"
        agent._budget = budget = StepBudget(stage="stage2_reconstruction")
        source = self.work / "source.csv"
        source.write_bytes(b"row,group\n1,a\n2,a\n")
        routine = pkg / "example_input/plot.csv"
        routine.parent.mkdir()
        routine.write_bytes(b"row,group\n1,a\n2,b\n")
        agent.registry.table_downloads[source.resolve()] = sha256(source.read_bytes()).hexdigest()
        query = dict(source=source.name, input=routine.name, key="row", columns=["group"], order="asc", rank=1)
        args = dict(generated_image=str(pkg / PREVIEW_PNG), reference_image=str(pkg / REFERENCE_PNG),
                    output_dir=str(self.work / "visual_audit"))

        def review(**kw):
            n = kw["round_index"]
            files = {key: sha256((pkg / key).read_bytes()).hexdigest() for key in digests}
            result = self._scored_review("", "", reviewed_files=files, round_index=n)
            if files != digests:
                result.update(blocking_defects=[], convergence_status="PASSED")
            receipt = kw["output_dir"] / f"round_{n}/critique_round_{n}.json"
            receipt.parent.mkdir()
            receipt.write_text(json.dumps(result))
            return result

        critique.side_effect = review
        agent.provider.chat_with_tools.side_effect = [
            tool_turn(1, "visual_critique_figures", **args),
            tool_turn(2, "visual_critique_figures", **args, table_check=query),
            {"role": "assistant", "content": "done"}]
        result = agent.chat_turn("repair", verbose=False)
        rejected = [json.loads(m["content"]) for m in agent.messages if m["role"] == "tool"][-1]
        self.assertEqual(rejected["error"], "table_mismatch")
        self.assertEqual(rejected["failure_kind"], "table_check_rejected")
        self.assertFalse(budget.review_unavailable)
        self.assertEqual(critique.call_count, 1)
        self.assertEqual(len(budget.revisions.snapshot()), 1)
        self.assertTrue(visual_issue(pkg))
        routine.write_bytes(source.read_bytes())
        self.write_pdf(pkg / PREVIEW_PDF, label_x=35)
        agent._review_pending_render(result, "Current task")
        agent._review_pending_render(result, "Current task")
        self.assertEqual(critique.call_count, 2)
        self.assertEqual(visual_issue(pkg), "")

    def test_gated_review_schema_keeps_first_call_to_three_paths(self):
        agent = self.agent
        def props(tools):
            fn = next(t["function"] for t in tools if t["function"]["name"] == "visual_critique_figures")
            return set(fn["parameters"]["properties"])
        original = props(agent.registry.openai_tools())
        paths = {"generated_image", "reference_image", "output_dir"}
        self.assertIn("table_check", original)
        agent._budget = budget = StepBudget(stage="stage2_reconstruction")
        self.assertEqual(props(agent._planner_tools()), paths)
        agent.registry.table_downloads[self.work / "table.csv"] = "digest"
        self.assertEqual(props(agent._planner_tools()), paths)
        review = self._scored_review("png", "pdf")
        budget.observe_layout(review)
        self.assertEqual(props(agent._planner_tools()), paths | {"table_check"})
        budget.review_unavailable = True
        self.assertEqual(props(agent._planner_tools()), paths)
        budget.review_unavailable = False
        self.assertTrue(budget.observe_table_review({**review, "table_witness": {"ok": True}}))
        self.assertEqual(props(agent._planner_tools()), paths)
        budget.observe_layout(self._scored_review("fresh", "fresh_pdf", blocking_defects=[]))
        self.assertEqual(props(agent._planner_tools()), paths)
        self.assertEqual(props(agent.registry.openai_tools()), original)
        agent._budget = None
        self.assertEqual(props(agent._planner_tools()), original)

    @patch("agent.react_tool_agent.critique_figure_pair")
    def test_rejected_table_check_keeps_same_batch_script_pending(self, critique):
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG

        current, digests = self._pending_render()
        agent = self.agent
        pkg = agent._case / "package"
        budget = agent._budget
        budget.observe_layout(self._scored_review("", current[PREVIEW_PDF], 87, reviewed_files=digests))
        budget.used -= 1
        agent.max_steps = 1
        batch = tool_turn(1, "write_job_file", rel_path="demo/_work/revise.py", content="print(1)")
        batch["tool_calls"] += tool_turn(
            2, "visual_critique_figures", generated_image=str(pkg / PREVIEW_PNG),
            reference_image=str(pkg / REFERENCE_PNG), output_dir=str(self.work / "visual_audit"),
            table_check={})["tool_calls"]
        agent.provider.chat_with_tools.side_effect = [batch, {"role": "assistant", "content": "done"}]
        agent.chat_turn("repair", verbose=False)
        critique.assert_not_called()
        self.assertEqual(budget.events[-1]["reason"], "pending_script")

    @patch("agent.react_tool_agent.critique_figure_pair")
    def test_rejected_table_check_does_not_reset_provider_failure(self, critique):
        from agent.step_budget import PREVIEW_PNG, REFERENCE_PNG

        current, _ = self._pending_render()
        agent = self.agent
        pkg = agent._case / "package"
        args = dict(generated_image=str(pkg / PREVIEW_PNG), reference_image=str(pkg / REFERENCE_PNG),
                    output_dir=str(self.work / "visual_audit"))
        critique.return_value = {"ok": False, "failure_kind": "provider_error"}
        agent.provider.chat_with_tools.side_effect = [
            tool_turn(1, "visual_critique_figures", **args),
            tool_turn(2, "visual_critique_figures", **args, table_check={}),
            {"role": "assistant", "content": "done"}]
        result = agent.chat_turn("repair", verbose=False)
        self.assertTrue(agent._budget.review_unavailable)
        self.assertFalse(agent._budget.pending_revision(current))
        agent._review_pending_render(result, "Current task")
        critique.assert_called_once()

    @patch("agent.react_tool_agent.critique_figure_pair")
    def test_passed_table_review_cancels_old_reminder_and_reuses_intact_verdict(self, critique):
        from hashlib import sha256
        from agent.react_tool_agent import visual_issue
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG

        current, digests = self._pending_render()
        agent = self.agent
        pkg = agent._case / "package"
        agent._budget = budget = StepBudget(5, stage="stage2_reconstruction")
        agent.max_steps = 4
        source = self.work / "source.csv"
        source.write_bytes(b"row,group\n1,a\n2,a\n")
        routine = pkg / "example_input/plot.csv"
        routine.parent.mkdir()
        routine.write_bytes(source.read_bytes())
        agent.registry.table_downloads[source.resolve()] = sha256(source.read_bytes()).hexdigest()
        query = dict(source=source.name, input=routine.name, key="row", columns=["group"], order="asc", rank=1)
        args = dict(generated_image=str(pkg / PREVIEW_PNG), reference_image=str(pkg / REFERENCE_PNG),
                    output_dir=str(self.work / "visual_audit"))

        def evaluate(**kw):
            n = kw["round_index"]
            files = {**digests, PREVIEW_PDF: sha256((pkg / PREVIEW_PDF).read_bytes()).hexdigest()}
            result = self._scored_review("", "", reviewed_files=files)
            if kw.get("table_witness"):
                result.update(table_witness=kw["table_witness"], blocking_defects=[], convergence_status="PASSED")
            receipt = kw["output_dir"] / f"round_{n}/critique_round_{n}.json"
            receipt.parent.mkdir()
            receipt.write_text(json.dumps(result))
            return result

        critique.side_effect = evaluate
        agent.provider.chat_with_tools.side_effect = [
            tool_turn(i, "visual_critique_figures", **args, **extra)
            for i, extra in enumerate(({}, {"table_check": query}, {"table_check": query}, {}))
        ] + [{"role": "assistant", "content": "done"}]
        with patch.object(budget, "extension", wraps=budget.extension) as extend:
            agent.chat_turn("test", verbose=False)
        self.assertEqual(extend.call_args.args[1], [])
        self.assertEqual([e["event"] for e in budget.events], ["first_revision", "table_review"])
        self.assertFalse(budget.revision_hint(current))
        self.assertEqual(len(budget.revisions.snapshot()), 1)
        self.assertEqual(visual_issue(pkg), "")
        tools = [json.loads(m["content"]) for m in agent.messages if m["role"] == "tool"]
        self.assertEqual([bool(r.get("reused_review")) for r in tools], [False, False, True, True])
        self.assertFalse(budget.finish_script_window(current))
        self.write_pdf(pkg / PREVIEW_PDF, title="Only metadata")
        self.assertTrue(visual_issue(pkg))
        self.assertFalse(json.loads(agent.registry.execute(
            "visual_critique_figures", {**args, "table_check": query}))["ok"])
        self.assertEqual(critique.call_count, 2)
        # A newly fingerprinted PDF requires its own review. Changing just its
        # metadata cannot unlock a second rank query for the same picture.
        blocked = json.loads(agent.registry.execute("visual_critique_figures", args))
        self.assertTrue(blocked["blocking_defects"])
        self.assertFalse(json.loads(agent.registry.execute(
            "visual_critique_figures", {**args, "table_check": {**query, "rank": 2}}))["ok"])
        self.assertEqual(critique.call_count, 3)

    def test_first_actionable_review_reserves_once_within_total(self):
        b = StepBudget(160, used=30)
        b.start_stage("stage2_reconstruction")
        b.used = 97
        review = {"ok": True, "reviewed_files": {"example_output/preview.png": "one"},
                  "blocking_defects": [{"category": "tracks_and_layers_hierarchy"}]}
        for variant in ({"ok": False}, {"reused_review": True}, {"blocking_defects": []}):
            self.assertEqual(b.reserve_first_revision({**review, **variant}, 11), 0)
        self.assertEqual(b.reserve_first_revision(review, 11), 5)
        self.assertEqual(b.reserve_first_revision(review, 1), 0)
        self.assertGreaterEqual(b.remaining - 16 - 1, 34)
        b = StepBudget(160, used=123)
        b.start_stage("stage2_reconstruction")
        self.assertEqual(b.reserve_first_revision(review, 1), 1)
        b.start_stage("stage3_manuals")
        self.assertEqual(b.reserve_first_revision(review, 0), 0)

    def test_only_new_content_earns_time_within_limits(self):
        for stage, expected in (("stage1_discovery", 5), ("stage2_reconstruction", 10),
                                ("stage3_manuals", 8), ("stage4_audit_release", 6)):
            b = StepBudget()
            b.start_stage(stage)
            b.remember({"a": "old"})
            self.assertEqual(b.extension({"a": "old"}, []), 0)
            self.assertEqual(b.extension({"a": "revised"}, []), expected)
            self.assertEqual(b.extension({"a": "old"}, []), 0)
            self.assertEqual(b.extension({}, ["audit_backend_package"]), expected)
            self.assertEqual(b.extension({}, ["audit_backend_package"]), 0)
        b = StepBudget(160, used=122)
        b.start_stage("stage2_reconstruction")
        self.assertEqual(b.extension({"plot.R": "changed"}, []), 4)
        b.used += 4
        self.assertEqual(b.repair_window(16), 0)
        b.start_stage("stage3_manuals")
        self.assertEqual(b.repair_window(16), 16)

    def test_layout_oscillation_and_one_review_bound_spare_window(self):
        b = StepBudget(160, used=36)
        b.start_stage("stage2_reconstruction")
        path = "example_output/preview.png"
        def review(key, collisions, clipped):
            return b.observe_layout({"ok": True, "reviewed_files": {path: key},
                                     "text_collision_audit": {"available": True,
                                                              "collision_count": collisions,
                                                              "clipped_count": clipped}})
        self.assertEqual(review("first", 72, 0), "")
        self.assertEqual(review("next", 0, 2), "")
        self.assertEqual(review("next", 0, 2), "")
        self.assertEqual(review("third", 2, 0), "layout_pivot")
        b.used = 116
        self.assertEqual(b.extension({path: "not-reviewed"}, []), 0)
        self.assertEqual(b.extension({path: "third"}, []), 9)
        b.used += 9
        self.assertEqual(b.remaining, 35)
        review("fourth", 1, 0)
        self.assertEqual(b.extension({path: "fourth"}, []), 0)
        b.start_stage("stage3_manuals")
        self.assertEqual(review("ignored", 5, 0), "")
        self.assertEqual(b.repair_window(18), 18)

    def test_progress_at_boundary_keeps_the_same_conversation(self):
        self.agent._case = self.work.parent
        self.agent._budget = StepBudget()
        self.agent._budget.start_stage("stage3_manuals")
        self.agent.max_steps = 1
        self.agent.provider.chat_with_tools.side_effect = [
            tool_turn(1, "write_job_file", rel_path="demo/_work/manual_en.txt", content="English chapter"),
            {"role": "assistant", "content": "draft saved"},
        ]
        result = self.agent.chat_turn("write", verbose=False)
        self.assertEqual(result["steps_used"], 2)
        self.assertEqual(self.agent._budget.events[0]["steps"], 8)
        self.assertEqual(self.agent._budget.events[0]["changed"], ["_work/manual_en.txt"])
        calls = self.agent.provider.chat_with_tools.call_args_list
        self.assertEqual(calls[1].kwargs["messages"][-2]["tool_call_id"], "1")
        self.assertIn("追加", calls[1].kwargs["messages"][-1]["content"])
        self.assertEqual(calls[0].kwargs["messages"][0], calls[1].kwargs["messages"][0])

    def test_spare_window_follows_visual_progress_after_labels_are_clean(self):
        from agent.step_budget import PREVIEW_PNG, REFERENCE_PNG
        for score, count, reference, grant in [(88, 3, "same", 10), (84, 2, "same", 10),
                                                (84, 3, "same", 0), (88, 1, "different", 0),
                                                (93, 0, "same", 0), (80, 1, "same", 0)]:
            with self.subTest(score=score, count=count, reference=reference):
                budget = StepBudget()
                budget.start_stage("stage2_reconstruction")
                for key, current, defects, ref in (("old", 84, 3, "same"), ("new", score, count, reference)):
                    budget.observe_layout({"ok": True, "overall_score": current,
                                           "reviewed_files": {PREVIEW_PNG: key, REFERENCE_PNG: ref},
                                           "text_collision_audit": {"available": True},
                                           "blocking_defects": [{"category": "axes_ticks_and_line_weights"}] * defects})
                budget.used = 80
                budget.review_unavailable = True
                self.assertEqual(budget.visual_repair_window({PREVIEW_PNG: "new"}), 0)
                budget.review_unavailable = False
                self.assertEqual(budget.extension({PREVIEW_PNG: "new"}, []), grant)
                self.assertEqual(budget.extension({PREVIEW_PNG: "new"}, []), 0)
                if grant:
                    self.assertEqual(budget.events[-1]["reason"], "visual_progress")

    @staticmethod
    def _scored_review(png, pdf, score=91, count=2, ref="ref", **extra):
        from agent.step_budget import PREVIEW_PNG, REFERENCE_PNG

        return {"ok": True, "overall_score": score,
                "blocking_defects": [{"id": str(i)} for i in range(count)],
                "reviewed_files": {PREVIEW_PNG: png, REFERENCE_PNG: ref},
                "reviewed_pdf_content": pdf, "convergence_status": "REFINING",
                "text_collision_audit": {"available": True, "collision_count": 0, "clipped_count": 0},
                **extra}

    def test_last_mapping_check_only_uses_surplus_after_an_improving_clean_review(self):
        from agent.step_budget import PREVIEW_PNG, PREVIEW_PDF, REFERENCE_PNG
        from tools.visual_candidates import _inputs
        root = self.work.parent / "package"
        inputs = root / "example_input"
        inputs.mkdir(parents=True, exist_ok=True)
        path = inputs / "data.tsv"
        path.write_text("x\n1\n")
        current = {PREVIEW_PNG: "two", PREVIEW_PDF: "second", REFERENCE_PNG: "ref"}
        digest = _inputs(inputs)
        audit = {"available": True, "internal_clip_check_complete": True,
                 "collision_count": 0, "clipped_count": 0, "total_labels": 75}

        def eligible(score=90, count=1, used=121, **values):
            b = StepBudget()
            b.used = 31
            b.start_stage("stage2_reconstruction")
            b._borrowed = True
            options = {"reference_extent": "complete", "text_collision_audit": audit,
                       "visual_candidate": {"input_sha256": digest, "regressions": []}}
            b.observe_layout(self._scored_review("one", "first", 89, 1, **options))
            b.used = used
            options.update(values)
            b.observe_layout(self._scored_review("two", "second", score, count, **options))
            return b

        b = eligible()
        self.assertEqual(b.final_check_window(current, root), 4)
        self.assertEqual(b.remaining - 4 - 1, 34)
        self.assertEqual(b.final_check_window(current, root), 0)
        self.assertEqual(eligible(used=112).final_check_window(current, root), 5)
        for case in (eligible(score=89), eligible(score=88), eligible(count=0), eligible(count=2),
                     eligible(used=123), eligible(reference_extent="uncertain"),
                     eligible(text_collision_audit={**audit, "collision_count": 1}),
                     eligible(text_collision_audit={**audit, "total_labels": 74}),
                     eligible(visual_candidate={"input_sha256": digest, "regressions": ["clip"]}),
                     eligible(invalid_review_fields=["score"]), eligible(ref="changed")):
            self.assertEqual(case.final_check_window(current, root), 0)
        for key in current:
            self.assertEqual(eligible().final_check_window({**current, key: "stale"}, root), 0)
        b = eligible()
        path.write_text("x\n2\n")
        self.assertEqual(b.final_check_window(current, root), 0)

    def test_revision_memory_receives_successful_registered_plot_and_count_operations(self):
        agent = self.agent
        agent._case = self.work.parent
        agent._budget = budget = StepBudget(stage="stage2_reconstruction")
        budget.observe_layout(self._scored_review("a", "old"))
        agent.provider.chat_with_tools.side_effect = [
            tool_turn(1, "randomize_membership_patterns"), tool_turn(2, "configure_membership_chords"),
            {"content": "done"}, tool_turn(3, "randomize_membership_patterns"),
            tool_turn(4, "configure_membership_chords"), {"content": "done"}]
        with patch.object(agent.registry, "execute", side_effect=[
                json.dumps({"ok": value}) for value in [True, True, False, False]]):
            agent.chat_turn("test", verbose=False)
            budget.observe_layout(self._scored_review("b", "changed"))
            self.assertEqual(budget.revisions.snapshot()[-1]["actions"], ["randomization", "write"])
            agent.chat_turn("test again", verbose=False)
            budget.observe_layout(self._scored_review("c", "another"))
            self.assertEqual(budget.revisions.snapshot()[-1]["actions"], [])

    def test_last_repair_window_defers_batch_sweeps_only_after_two_blocked_renders(self):
        agent = self.agent
        agent._budget = budget = StepBudget(stage="stage2_reconstruction", used=69)
        names = lambda: {tool["function"]["name"] for tool in agent._planner_tools()}
        budget.observe_layout(self._scored_review("one", "a"))
        budget.used = 78
        self.assertIn("probe_plot_parameters", names())
        budget.used = 69
        current = self._scored_review("two", "b")
        budget.observe_layout(current)
        self.assertIn("probe_plot_parameters", names())
        budget.used = 70
        active = names()
        self.assertNotIn("probe_plot_parameters", active)
        self.assertTrue({"run_job_script", "compare_label_layouts", "visual_critique_figures"} <= active)
        approved = {**current, "blocking_defects": [], "convergence_status": "PASSED",
                    "table_witness": {"ok": True}}
        self.assertTrue(budget.observe_table_review(approved))
        self.assertIn("probe_plot_parameters", names())
        budget.observe_layout(self._scored_review("three", "c"))
        self.assertIn("probe_plot_parameters", names())
        budget.observe_layout(self._scored_review("four", "d"))
        self.assertNotIn("probe_plot_parameters", names())
        budget.observe_layout(self._scored_review("five", "e", ref="different"))
        self.assertIn("probe_plot_parameters", names())
        budget.observe_layout(self._scored_review("six", "f", count=0, ref="different"))
        self.assertIn("probe_plot_parameters", names())

    def test_actual_glyph_contacts_get_one_bounded_repair_only_for_current_reviewed_type_issue(self):
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG

        files = {PREVIEW_PNG: "picture", PREVIEW_PDF: "pdf", REFERENCE_PNG: "ref"}
        for contacts, category, same, expected in (
            (12, "labels_and_typography", True, 10), (False, "labels_and_typography", True, 0),
            (1, "other", True, 0), (0, "labels_and_typography", True, 0),
            (4, "labels_and_typography", False, 0), (None, "labels_and_typography", True, 0),
        ):
            b = StepBudget(stage="stage2_reconstruction", used=80)
            r = self._scored_review("picture", "pdf", 77, blocking_defects=[{"category": category}])
            r["text_collision_audit"]["radial_capacity"] = {
                "radial_labels": 100, "ink": {"available": True, "contact_count": contacts, "label_count": 100}}
            b.observe_layout(r)
            self.assertEqual(b.visual_repair_window({**files, REFERENCE_PNG: "ref" if same else "new"}), expected)
            if expected:
                self.assertEqual(b.events[-1]["reason"], "reviewed_glyph_repair")
                self.assertEqual(b.visual_repair_window(files), 0)

    def test_removing_all_text_faults_can_spend_the_existing_spare_on_a_tied_review(self):
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG

        files = {PREVIEW_PNG: "clean", PREVIEW_PDF: "new", REFERENCE_PNG: "ref"}
        clear = dict(available=True, collision_count=0, clipped_count=0, total_labels=175,
                     internal_clip_check_complete=True,
                     radial_capacity={"ink": dict(available=True, label_count=182, contact_count=0)})
        data = {"input_sha256": "a" * 64, "regressions": []}
        first = self._scored_review("earlier", "old", score=83, visual_candidate=data, reference_extent="complete",
                                    text_collision_audit={**clear, "collision_count": 2})
        last = self._scored_review("clean", "new", score=83, visual_candidate=data, reference_extent="complete",
                                   text_collision_audit=clear)
        for changes in ({"text_collision_audit": {**clear, "total_labels": 173}},
                        {"text_collision_audit": {**clear, "internal_clip_check_complete": False}},
                        {"text_collision_audit": {**clear, "radial_capacity": None}},
                        {"text_collision_audit": {**clear, "radial_capacity": {
                            "ink": dict(available=True, label_count=182, contact_count=1)}}},
                        {"visual_candidate": {**data, "input_sha256": "b"*64}},
                        {"visual_candidate": {**data, "regressions": ["lost marks"]}},
                        {"reference_extent": "partial"}, {"overall_score": 82},
                        {"blocking_defects": [{}, {}, {}]}, {"reviewed_pdf_content": "old"},
                        {"convergence_status": "FAILED"}):
            with self.subTest(changes=changes):
                budget = StepBudget(stage="stage2_reconstruction", used=80)
                budget.observe_layout(first)
                budget.observe_layout({**last, **changes})
                self.assertEqual(budget.visual_repair_window(files), 0)
        for used, grant in ((110, 10), (119, 6), (125, 0)):
            budget = StepBudget(160, used=used-80)
            budget.start_stage("stage2_reconstruction")
            budget.observe_layout(first)
            budget.observe_layout(last)
            budget.used = used
            self.assertEqual(budget.visual_repair_window({PREVIEW_PNG: "clean", PREVIEW_PDF: "new"}), 0)
            self.assertEqual(budget.extension(files, []), grant)
            if grant:
                self.assertEqual(budget.events[-1]["reason"], "verified_text_clearance")
                self.assertEqual(budget.visual_repair_window(files), 0)
                self.assertGreaterEqual(budget.remaining - grant - 1, 34)

    def test_complete_clearance_and_fewer_existing_blockers_share_one_repair_despite_rating_noise(self):
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG

        files = {PREVIEW_PNG: "clean", PREVIEW_PDF: "new", REFERENCE_PNG: "ref"}
        audit = dict(available=True, collision_count=0, clipped_count=0, total_labels=40,
                     internal_clip_check_complete=True,
                     radial_capacity={"ink": dict(available=True, label_count=45, contact_count=0)})
        base = dict(visual_candidate={"input_sha256": "e" * 64, "regressions": []}, reference_extent="complete")
        labels = {"category": "labels_and_typography"}
        geometry = {"category": "global_orientation_and_geometry"}
        axes = {"category": "axes_ticks_and_line_weights"}
        prior = self._scored_review("previous", "old", 89, **base, blocking_defects=[labels, labels, geometry],
                                    text_collision_audit={**audit, "clipped_count": 1})
        after = self._scored_review("clean", "new", 85, **base, blocking_defects=[labels, geometry],
                                    text_collision_audit=audit)
        for changes, grant in (({}, 10), ({"blocking_defects": [axes]}, 0),
                               ({"blocking_defects": [labels, {}]}, 0), ({"invalid_review_fields": ["issue"]}, 0),
                               ({"blocking_defects": [labels, labels, geometry]}, 0),
                               ({"text_collision_audit": {**audit, "total_labels": 39}}, 0),
                               ({"visual_candidate": {**base["visual_candidate"], "regressions": ["lost row"]}}, 0),
                               ({"reference_extent": "partial"}, 0), ({"reviewed_pdf_content": "old"}, 0)):
            with self.subTest(changes=changes):
                b = StepBudget(160, used=25)
                b.start_stage("stage2_reconstruction")
                b.observe_layout(prior)
                b.used += 80
                b.observe_layout({**after, **changes})
                self.assertEqual(b.visual_repair_window(files), grant)
                self.assertEqual(b.visual_repair_window(files), 0)
                if grant:
                    self.assertEqual(b.events[-1]["reason"], "verified_text_clearance")
                    self.assertGreaterEqual(b.remaining - grant - 1, 34)

    def test_visual_progress_requires_unseen_render_even_when_scores_improve(self):
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG

        # Cover both paths to visual_progress: a score gain and fewer blockers.
        for score, count in ((88, 3), (84, 2)):
            for prior_pdf, png, pdf, grant in (
                ("b", "current", "c", 0), ("b", "new", "b", 0),
                ("b", "older", "c", 0), ("b", "new", "a", 0),
                ("b", "resumed", "c", 0), ("b", "new", "c", 10),
                ("", "current", "c", 0), ("b", "current", "", 0),
                ("", "new", "c", 10), ("b", "new", "", 10), ("", "new", "", 10),
            ):
                with self.subTest(score=score, count=count, prior_pdf=prior_pdf, png=png, pdf=pdf):
                    budget = StepBudget(stage="stage2_reconstruction", used=80)
                    budget.resumed_review_pairs.add(("resumed", "ref"))
                    budget.observe_layout(self._scored_review("older", "a", 84, 3))
                    budget.observe_layout(self._scored_review("current", prior_pdf, 84, 3))
                    budget.observe_layout(self._scored_review(png, pdf, score, count))
                    files = {PREVIEW_PNG: png, PREVIEW_PDF: pdf, REFERENCE_PNG: "ref"}
                    self.assertEqual(budget.visual_repair_window(files), grant)
                    if grant:
                        self.assertEqual(budget.events[-1]["reason"], "visual_progress")

    def test_fewer_blockers_can_offset_one_point_once_and_preserve_reserve(self):
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG

        for used, grant in ((110, 10), (116, 9), (124, 1), (125, 0)):
            with self.subTest(used=used):
                budget = StepBudget(160, used=used - 80)
                budget.start_stage("stage2_reconstruction")
                budget.observe_layout(self._scored_review("first", "a", 92, 3))
                budget.observe_layout(self._scored_review("new", "b"))
                budget.used = used
                files = {PREVIEW_PNG: "new", PREVIEW_PDF: "b", REFERENCE_PNG: "ref"}
                self.assertEqual(budget.extension(files, []), grant)
                self.assertEqual(budget.visual_repair_window(files), 0)
                self.assertGreaterEqual(budget.remaining - grant - 1, 34)
                if grant:
                    self.assertEqual(budget.events[-1].get("reason"), "fewer_blockers")
                    self.assertEqual(budget.finish_script_window(files), 0)

    def test_score_dip_needs_fresh_bound_renders_and_two_measured_audits(self):
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG

        review = self._scored_review
        first = review("first", "a", 92, 3)
        current = review("new", "b")
        incomplete = {"text_collision_audit": {"available": True}}
        for old, new in [
            (first, review("new", "b", score=90)),
            (first, review("new", "b", count=3)),
            (first, review("new", "b", count=0)),
            (first, review("new", "b", ref="other")),
            (first, review("first", "b")),
            (first, review("new", "a")),
            (first, review("new", "")),
            (first, review("new", "b", reused_review=True)),
            (first, review("new", "b", ok=False)),
            ({**first, **incomplete}, current),
            (first, {**current, **incomplete}),
            (first, review("old", "x")),
            (first, review("resumed", "b")),
        ]:
            with self.subTest(old=old, new=new):
                budget = StepBudget(stage="stage2_reconstruction", used=80)
                budget.resumed_review_pairs.add(("resumed", "ref"))
                budget.observe_layout(review("old", "x", 91, 3))
                budget.observe_layout(old)
                budget.observe_layout(new)
                files = {**new["reviewed_files"], PREVIEW_PDF: new["reviewed_pdf_content"]}
                self.assertEqual(budget.visual_repair_window(files), 0)

        budget = StepBudget(stage="stage2_reconstruction", used=80)
        budget.observe_layout(first)
        budget.observe_layout(current)
        files = {PREVIEW_PNG: "new", PREVIEW_PDF: "b", REFERENCE_PNG: "ref"}
        for key in files:
            self.assertEqual(budget.visual_repair_window({**files, key: "changed"}), 0)
            self.assertEqual(budget.visual_repair_window({k: v for k, v in files.items() if k != key}), 0)
        budget.review_unavailable = True
        self.assertEqual(budget.visual_repair_window(files), 0)
        budget.review_unavailable = False
        self.assertEqual(budget.visual_repair_window(files), 10)

    def _text_redraw(self):
        from agent.step_budget import REFERENCE_PNG
        from tools.visual_candidates import _inputs

        files, _ = self._pending_render()
        pkg = self.work.parent / "package"
        table = pkg / "example_input/rows.tsv"
        table.parent.mkdir()
        table.write_text("item\na\nb\n")
        ink = {"available": True, "label_count": 45, "contact_count": 0}
        before = {"available": True, "total_labels": 42, "internal_clip_check_complete": True,
                  "clipped_count": 8, "collision_count": 0, "radial_capacity": {"ink": ink}}
        self.agent._budget.observe_layout(self._scored_review(
            "first", "earlier", ref=files[REFERENCE_PNG], text_collision_audit=before,
            reference_extent="complete", visual_candidate={"input_sha256": _inputs(table.parent.resolve())}))
        return self.agent._budget, pkg, files, dict(before, clipped_count=1), table

    def test_unreviewed_redraw_must_improve_on_same_inputs_without_trading_faults(self):
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG

        budget, pkg, files, audit, table = self._text_redraw()
        read = Mock(return_value=audit)
        for key, old in ((PREVIEW_PNG, "first"), (PREVIEW_PDF, "earlier"), (REFERENCE_PNG, "other"),
                         (PREVIEW_PNG, "old-2"), (PREVIEW_PDF, "old-pdf-3")):
            self.assertEqual(budget.redraw_window({**files, key: old}, pkg, read), 0)
        original = table.read_bytes()
        table.write_text("item\na\n")
        self.assertEqual(budget.redraw_window(files, pkg, read), 0)
        read.assert_not_called()
        table.write_bytes(original)
        ink = audit["radial_capacity"]["ink"]
        for change in ({"clipped_count": 3}, {"total_labels": 41}, {"collision_count": 1},
                       {"clipped_count": -1}, {"clipped_count": False}, {"radial_capacity": None},
                       {"internal_clip_check_complete": False}, {"internal_clip_warnings": [{}]},
                       *({"radial_capacity": {"ink": dict(ink, **c)}} for c in (
                           {"partial_coverage": True}, {"contact_count": 1}, {"label_count": 44}))):
            self.assertEqual(budget.redraw_window(files, pkg, lambda p: {**audit, **change}), 0)
        budget.used = 123
        self.assertEqual(budget.redraw_window(files, pkg, read), 0)
        budget.used = 116
        self.assertEqual(budget.redraw_window(files, pkg, read), 9)
        self.assertEqual(budget.events[-1]["after"], 1)
        self.assertTrue(budget.pending_revision(files))
        self.assertEqual(budget.redraw_window(files, pkg, read), 0)
        self.assertEqual(budget.visual_repair_window({PREVIEW_PNG: "first", PREVIEW_PDF: "earlier"}), 0)

    def test_style_progress_with_a_new_one_sided_overrun_can_use_the_spare_once(self):
        from agent.step_budget import REFERENCE_PNG
        from tools.visual_candidates import _inputs
        budget, pkg, files, audit, table = self._text_redraw()
        audit.update(clipped_count=0)
        original = table.read_bytes()
        review = dict(reference_extent="complete", text_collision_audit=audit,
                      visual_candidate={"input_sha256": _inputs(table.parent.resolve())})
        measured = {"edge": "bottom", "font_size": 8.5, "ink_beyond_pt": 2.75,
                    "edge_depths_pt": {"bottom": 2.75}}
        fresh = dict(audit, clipped_count=3, clipped_labels=[measured]*3)
        check = Mock(return_value=fresh)
        budget.used = 116
        budget.observe_layout(self._scored_review(
            "second", "second-pdf", 67, 4, ref=files[REFERENCE_PNG], **review))
        self.assertFalse(budget.redraw_window(files, pkg, check))
        budget.observe_layout(self._scored_review(
            "third", "third-pdf", 72, 3, ref=files[REFERENCE_PNG], **review))
        table.write_bytes(original + b"more\n")
        self.assertFalse(budget.redraw_window(files, pkg, check))
        table.write_bytes(original)
        for changes in ({"collision_count": 1}, {"total_labels": 41}, {"internal_clip_check_complete": False},
                        {"clipped_labels": []}, {"clipped_labels": [measured]*2},
                        {"clipped_labels": [measured, measured, dict(measured, edge="top", edge_depths_pt={"top": 2.75})]},
                        {"radial_capacity": {"ink": dict(fresh["radial_capacity"]["ink"], contact_count=2)}}):
            self.assertFalse(budget.redraw_window(files, pkg, lambda path: {**fresh, **changes}))
        self.assertEqual(budget.redraw_window(files, pkg, check), 9)
        self.assertEqual(budget.events[-1]["reason"], "edge_repair")
        self.assertEqual(budget.events[-1]["max_ink_beyond_pt"], 2.75)
        self.assertEqual(budget.events[-1]["edge"], "bottom")
        self.assertGreaterEqual(budget.remaining-budget.events[-1]["steps"], 35)
        self.assertTrue(budget.pending_revision(files))
        self.assertFalse(budget.redraw_window(files, pkg, check))

    def test_edge_guidance_uses_measured_depth_and_never_moves_individual_labels(self):
        from agent.react_tool_agent import _edge_advice
        from agent.step_budget import edge_overflow
        measured = {"edge": "right", "font_size": 6.5, "ink_beyond_pt": 0.8,
                    "edge_depths_pt": {"right": 0.8}, "text": "private-label"}
        def evidence(**update):
            return edge_overflow(dict(available=True, internal_clip_check_complete=True, total_labels=18,
                                      clipped_count=1, collision_count=0, clipped_labels=[{**measured, **update}]))
        for change in ({"font_size": -1}, {"ink_beyond_pt": True}, {"ink_beyond_pt": None},
                       {"ink_beyond_pt": 7, "edge_depths_pt": {"right": 7}},
                       {"edge": "corner"}, {"edge_depths_pt": {"right": .8, "top": .2}}):
            self.assertFalse(evidence(**change))
        self.assertEqual(evidence(), {"edge": "right", "clipped": 1, "max_ink_beyond_pt": .8})
        text = _edge_advice(evidence())
        self.assertIn("右页边", text)
        self.assertIn("0.80 pt", text)
        self.assertNotIn("private-label", text)

    def test_last_default_render_can_finish_a_real_repair_within_the_original_budget(self):
        budget, pkg, files, audit, _ = self._text_redraw()
        budget.used -= 1
        self.agent.max_steps = 1
        self.agent.provider.chat_with_tools.side_effect = [
            tool_turn(1, "run_job_script"), {"role": "assistant", "content": "Continue the repair."}]
        with patch.object(self.agent.registry, "execute", return_value='{"ok":true,"pdf_preflight":{}}'), \
                patch("agent.react_tool_agent.audit_pdf_text_collisions", return_value=audit) as check:
            self.agent.chat_turn("repair", verbose=False)
        check.assert_called_once_with(pkg / "example_output/preview.pdf")
        self.assertEqual(budget.events[-1]["reason"], "measured_redraw")
        self.assertEqual(budget.events[-1]["steps"], 10)
        self.assertEqual(budget.limit, 160)
        self.assertTrue(budget.pending_revision(files))
        self.assertIn("正式视觉复核", self.agent.messages[-2]["content"])

    def test_measured_local_trial_survives_edit_and_redraw_before_window_boundary(self):
        from agent.step_budget import PREVIEW_PDF
        current, digests = self._pending_render()
        budget = self.agent._budget
        budget.used = budget.stage_start + 67
        budget.observe_layout({
            "ok": True, "overall_score": 84, "blocking_defects": [{"id": "type"}],
            "reviewed_files": digests, "reviewed_pdf_content": current[PREVIEW_PDF],
            "text_collision_audit": {"available": True, "collision_count": 0, "clipped_count": 3},
        })
        trial = {"ok": True, "active_baseline_content": current[PREVIEW_PDF],
                 "baseline_collisions": 0, "baseline_clipped": 3,
                 "baseline_warnings": {"radial_ink_contacts": 0, "radial_ink_labels": 110},
                 "results": [{"same_canvas": True, "missing_glyphs": 2, "extra_glyphs": 2,
                              "radial_ink_labels": 110, "collisions": 1, "clipped": 0,
                              "radial_ink_contacts": 1}]}
        self.agent.max_steps = 3
        self.agent.provider.chat_with_tools.side_effect = [
            tool_turn(1, "compare_label_layouts", baseline="current", candidates=["candidate"]),
            tool_turn(2, "write_job_file", rel_path="demo/_work/local.py", content="print(1)"),
            tool_turn(3, "run_job_script", script_path="jobs/demo/_work/local.py", language="python"),
            {"role": "assistant", "content": "Continue with the new measurement."},
        ]
        actions = [trial, {"ok": True, "file_path": str(self.work / "local.py"), "bytes_written": 9},
                   {"ok": True, "exit_code": 0}]
        with patch.object(self.agent.registry, "execute", side_effect=[json.dumps(r) for r in actions]):
            result = self.agent.chat_turn("repair", verbose=False)
        self.assertEqual(result["steps_used"], 4)
        self.assertEqual(budget.events[-1]["reason"], "measured_trial_progress")
        self.assertEqual(budget.events[-1]["steps"], 10)
        self.assertEqual(budget.trial_repair_window(current, trial), 0)
        self.assertIn("不要用有回退的候选", self.agent.messages[-2]["content"])
        self.assertFalse(budget._borrowed)

    def test_trial_progress_requires_coverage_and_respects_remaining_stage_allowance(self):
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG
        budget = StepBudget(160, used=24)
        budget.start_stage("stage2_reconstruction")
        files = {PREVIEW_PNG: "new", PREVIEW_PDF: "b", REFERENCE_PNG: "ref"}
        review = self._scored_review("new", "b")
        review["text_collision_audit"] = {"available": True, "collision_count": 0, "clipped_count": 4}
        budget.observe_layout(review)
        budget.used += 76
        row = {"same_canvas": True, "missing_glyphs": 0, "clipped": 1, "radial_ink_labels": 99,
               "internal_clip_check_complete": True}
        trial = {"ok": True, "active_baseline_content": "b", "baseline_clipped": 4,
                 "baseline_warnings": {"internal_clip_check_complete": True, "radial_ink_labels": 99},
                 "results": [row]}
        for edit in ({"radial_ink_labels": 98}, {"internal_clip_check_complete": False},
                     {"missing_glyphs": -1}, {"extra_glyphs": None}, {"clipped": 4}):
            self.assertEqual(budget.trial_repair_window(files, dict(trial, results=[dict(row, **edit)])), 0)
        budget.review_unavailable = True
        self.assertEqual(budget.trial_repair_window(files, trial), 0)
        budget.review_unavailable = False
        self.assertEqual(budget.trial_repair_window(files, trial), 4)
        budget.used += 4
        self.assertEqual(budget.trial_repair_window(files, trial), 0)
        self.assertFalse(budget._borrowed)

    def test_trial_at_ceiling_can_use_the_same_spare_without_installing_the_candidate(self):
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG

        files = {PREVIEW_PNG: "new", PREVIEW_PDF: "b", REFERENCE_PNG: "ref"}
        case = {"ok": True, "active_baseline_content": "b", "baseline_collisions": 2,
                "baseline_clipped": 0, "baseline_warnings": {"radial_ink_contacts": 14}}
        example = {"same_canvas": True, "missing_glyphs": 1, "extra_glyphs": 1, "collisions": 3,
                   "clipped": 0, "radial_ink_contacts": 8}
        trial = {**case, "results": [example]}
        budget = StepBudget(160, used=36)
        budget.start_stage("stage2_reconstruction")
        review = self._scored_review("new", "b")
        review["text_collision_audit"] = {"available": True, "collision_count": 2, "clipped_count": 0}
        budget.observe_layout(review)
        budget.used += 80
        for bad in [None, {**trial, "active_baseline_content": "old"}, {**trial, "ok": False},
                    *(dict(case, results=[{**example, **v}]) for v in (
                        {"missing_glyphs": 2}, {"same_canvas": False}, {"radial_ink_contacts": 14}))]:
            self.assertEqual(budget.trial_repair_window(files, bad), 0)
        for key in files:
            self.assertEqual(budget.trial_repair_window({**files, key: "other"}, trial), 0)
        self.assertEqual(budget.trial_repair_window(files, trial), 9)
        self.assertEqual(budget.events[-1]["trigger"], "layout_trial")
        self.assertEqual(budget.visual_repair_window(files), 0)
        self.assertEqual(budget.trial_repair_window(files, trial), 0)

    def test_review_at_last_planner_step_keeps_tools_for_a_real_redraw(self):
        from PIL import Image
        from agent.react_tool_agent import repair_snapshot
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG

        current, _ = self._pending_render()
        task = self.work.parent
        budget = self.agent._budget = StepBudget(160, used=30)
        budget.start_stage("stage2_reconstruction")
        budget.used += 78
        prior = self._scored_review(current[PREVIEW_PNG], current[PREVIEW_PDF], 92, 3, current[REFERENCE_PNG])
        budget.reserve_first_revision(prior, 16)
        budget.observe_layout(prior)
        self.agent.max_steps = 2

        def execute(name, args):
            if name == "run_job_script":
                Image.new("RGB", (40, 30), "red").save(task / "package" / PREVIEW_PNG)
                self.write_pdf(task / "package" / PREVIEW_PDF, label_x=33)
                return '{"ok":true}'
            self.assertEqual(name, "visual_critique_figures")
            new = repair_snapshot(task, budget.stage)
            return json.dumps(self._scored_review(new[PREVIEW_PNG], new[PREVIEW_PDF], ref=new[REFERENCE_PNG]))

        self.agent.provider.chat_with_tools.side_effect = [
            tool_turn(1, "run_job_script"), tool_turn(2, "visual_critique_figures"),
            {"role": "assistant", "content": "continue repair"}]
        with patch.object(self.agent.registry, "execute", side_effect=execute):
            self.agent.chat_turn("repair", verbose=False)
        self.assertEqual(budget.events[-1].get("reason"), "fewer_blockers")
        self.assertEqual(budget.events[-1]["steps"], 10)
        self.assertEqual(budget.events[-1]["step"], 110)
        self.assertTrue(self.agent.provider.chat_with_tools.call_args.kwargs["tools"])

    def test_fewer_blockers_at_handoff_allows_repair_without_approval(self):
        from agent.react_tool_agent import stage_issue
        from agent.step_budget import PREVIEW_PDF, PREVIEW_PNG, REFERENCE_PNG

        current, digests = self._pending_render()
        budget = self.agent._budget = StepBudget(160, used=24)
        budget.start_stage("stage2_reconstruction")
        budget.used += 80
        budget.observe_layout(self._scored_review("first", "a", 92, 3, current[REFERENCE_PNG]))
        budget.remember(current)
        result = {"status": "completed", "steps_used": 80}
        receipt = self._scored_review(current[PREVIEW_PNG], current[PREVIEW_PDF], reviewed_files=digests)
        with patch.object(self.agent.registry, "execute", return_value=json.dumps(receipt)) as send:
            self.agent._review_pending_render(result, "Current task")
        send.assert_called_once()
        self.assertTrue(stage_issue(budget.stage, self.work.parent, result))
        self.assertEqual(budget.visual_repair_window(current), 10)
        self.assertEqual(budget.visual_repair_window(current), 0)
        self.assertEqual(budget.events[-1].get("reason"), "fewer_blockers")

    def test_whole_run_limit_includes_summary(self):
        self.agent.provider.chat_with_tools.side_effect = [
            tool_turn(i, file_path=f"jobs/demo/_work/{i}.csv") for i in range(20)
        ] + [{"role": "assistant", "content": "unknown"}]
        result = self.agent.run_staged_reproduction("example", "Fig. 1", "demo",
                                                    max_pipeline_steps=21, verbose=False)
        self.assertEqual(self.agent.provider.chat_with_tools.call_count, 21)
        self.assertEqual(result["budget"]["remaining"], 0)
        self.assertNotEqual(result["overall_status"], "COMPLETED")
        self.assertIsNone(self.agent._budget)
        self.assertEqual(self.agent.max_steps, 48)

    def test_private_library_is_cleaned_up_even_after_failed_inference(self):
        paths = []
        def fail(**kwargs):
            lib = self.agent.registry.r_library
            self.assertTrue(lib.is_dir())
            paths.append(lib)
            raise RuntimeError("offline fixture")
        self.agent.provider.chat_with_tools.side_effect = fail
        for name in ["first", "second"]:
            reply = self.agent.run_staged_reproduction("example", "Fig. 1", name, verbose=False)
            self.assertEqual(reply["overall_status"], "ERROR")
            self.assertIsNone(self.agent.registry.r_library)
            self.assertFalse(paths[-1].exists())
        self.assertNotEqual(*paths)

    def test_short_limit_cannot_trigger_extra_summary(self):
        self.agent.provider.chat_with_tools.return_value = tool_turn(1, file_path="jobs/demo/_work/missing.csv")
        result = self.agent.run_staged_reproduction("example", "Fig. 1", "demo",
                                                    max_pipeline_steps=1, verbose=False)
        self.assertEqual(self.agent.provider.chat_with_tools.call_count, 1)
        self.assertEqual(result["overall_status"], "MAX_STEPS_REACHED")

    def test_unchanged_reads_trigger_pivot_and_stop(self):
        self.agent.provider.chat_with_tools.side_effect = [
            tool_turn(i, file_path="jobs/demo/_work/unknown.csv") for i in range(8)]
        result = self.agent.run_staged_reproduction("example", "Fig. 1", "demo", verbose=False)
        self.assertEqual(result["overall_status"], "STALLED")
        self.assertEqual(result["budget"]["used"], 7)
        self.assertEqual([e["event"] for e in result["budget"]["events"]], ["pivot", "stalled"])

    def test_new_observation_breaks_repeat_streak(self):
        b = StepBudget()
        b.start_stage("stage2_reconstruction")
        a = {"tool": "read_local_file", "arguments": {"path": "plot.R"}, "result_digest": "A"}
        for _ in range(3):
            self.assertEqual(b.observe([a]), "")
        self.assertEqual(b.observe([a]), "pivot")
        self.assertEqual(b.observe([{**a, "result_digest": "B"}]), "")
        self.assertEqual(b.observe([a]), "")
        self.assertEqual(b.observe([a]), "")

    def test_repartitioned_reads_do_not_earn_progress(self):
        budget = StepBudget()
        budget.start_stage("stage1_discovery")

        def read(text, path="a.py"):
            reply = json.dumps({"file_path": path, "content": text})
            return budget.observe([{"tool": "read_local_file", "result_digest": reply,
                                    "new_lines": budget.observe_read(reply)}])

        self.assertEqual(read("1: one\n2: two\n3: three"), "")
        self.assertEqual(read("2: two"), "reread")
        self.assertEqual(read("1: one\n2: two"), "")
        self.assertEqual(read("2: two\n3: three"), "pivot")
        self.assertEqual(read("2: changed"), "")
        self.assertEqual(read("2: changed", "other.py"), "")
        budget.start_stage("stage2_reconstruction")
        self.assertEqual(read("2: changed"), "")

    def test_script_search_keeps_new_evidence_and_distinguishes_it_from_review(self):
        budget = StepBudget()
        budget.start_stage("stage2_reconstruction")
        path = "jobs/demo/_work/repository/analysis/draw.R"
        line = "render(x)"
        self.assertTrue(budget.observe_read(json.dumps({"file_path": "/app/" + path, "content": "2: " + line})))

        def search(name, body=line):
            return budget.observe_search(json.dumps({"ok": True, "hits": [
                {"file": name, "line": 2, "text": body}]}))

        self.assertFalse(search(path))
        self.assertTrue(search(path, "render(other)"))
        self.assertFalse(search(path, "render(other)"))
        self.assertFalse(budget.repeated_review([{"tool": "search_workspace_text",
                                                "arguments": {"rel_dir": path}, "new_lines": False}]))
        self.assertIsNone(search(path.replace("draw.R", "matrix.tsv")))
        self.assertIsNone(search(path.replace("_work/repository", "_work/../../package")))
        self.assertTrue(search(path.replace("demo", "new")))
        budget.start_stage("stage2_reconstruction")
        self.assertTrue(search(path))

    def test_alternating_searches_only_pause_after_a_wholly_redundant_turn(self):
        b = StepBudget(stage="stage2_reconstruction")
        path = "jobs/demo/_work/repo/analysis.py"
        b.observe_read(json.dumps({"file_path": "/app/" + path,
                                   "content": "\n".join(f"{i}: v{i}" for i in range(10, 20))}))

        def turn(*indices, file=path):
            b.take()
            return b.observe([{"tool": "search_workspace_text", "arguments": {"rel_dir": file, "query": str(i)},
                               "new_lines": b.observe_search(json.dumps({"ok": True, "hits": [
                                   {"file": file, "line": i, "text": f"v{i}"}]}))}
                              for i in indices])

        self.assertEqual(turn(21, 22, 23), "")
        self.assertEqual(turn(12), "reread")
        self.assertEqual(turn(20), "")
        self.assertEqual(turn(23, 24), "")
        self.assertFalse(b.paused_read())
        self.assertEqual(turn(13, 20), "consolidate_script")
        self.assertEqual(b.inspected_script_ranges(), "10–24")
        self.assertEqual(b.events[-1]["turns"], 5)
        for i in range(2):
            b.take()
            self.assertEqual(b.paused_read(), "search_workspace_text")
            b.observe([{"tool": "run_job_script", "arguments": {"script_path": path},
                        "result_digest": f"new-evidence-{i}"}])
        self.assertEqual(turn(14), "reread")
        self.assertFalse(b.paused_read())
        self.assertEqual(turn(30), "")
        self.assertEqual(turn(31), "")
        self.assertEqual(turn(5, file=path + ".py"), "")
        self.assertEqual(turn(15), "reread")
        self.assertFalse(b.paused_read())
        b.start_stage("stage3_manuals")
        self.assertEqual(b.inspected_script_ranges(), "")

    def test_only_repeated_script_reader_pauses_for_two_planner_turns(self):
        agent = self.agent
        agent._case = self.work.parent
        agent.registry.active_work = self.work
        agent.max_steps = 10
        agent._budget = StepBudget(stage="stage2_reconstruction")
        script = self.work / "draw.R"
        script.write_text("draw_fine_ticks(x)\n")
        path = script.relative_to(self.root).as_posix()
        agent.provider.chat_with_tools.side_effect = [
            tool_turn(0, file_path=path),
            *[tool_turn(n, "search_workspace_text", rel_dir=path, query=query)
              for n, query in enumerate(("draw", "fine", "ticks"), 1)],
            tool_turn(4, "write_job_file", file_path="jobs/demo/_work/test.R", content="print(1)"),
            tool_turn(5, file_path="jobs/demo/_work/test.R"),
            {"role": "assistant", "content": "done"}]
        agent.chat_turn("test", verbose=False)
        tools = [{fn["function"]["name"] for fn in call.kwargs["tools"]}
                 for call in agent.provider.chat_with_tools.call_args_list]
        self.assertEqual([n for n, names in enumerate(tools) if "search_workspace_text" not in names], [4, 5])
        self.assertTrue(all({"read_local_file", "run_job_script"} <= names for names in tools))
        self.assertEqual(agent._budget.events[-1]["resume_at"], 7)

    def test_script_read_pause_preserves_stall_limit_and_resets_on_stage_change(self):
        call = {"tool": "read_local_file", "arguments": {"file_path": "jobs/demo/_work/src/x.py"},
                "new_lines": False}
        b = StepBudget(stage="stage2_reconstruction")
        for _ in range(3):
            b.take()
            b.observe([call])
        self.assertEqual(b.paused_read(), "read_local_file")
        for _ in range(3):
            b.take()
            signal = b.observe([call])
        self.assertEqual(signal, "stalled")
        self.assertFalse(b.paused_read())
        b.start_stage("stage1_discovery")
        for _ in range(3):
            b.take()
            b.observe([call])
        self.assertFalse(b.paused_read())

    def test_review_search_compares_hits_across_queries_without_counting_other_evidence(self):
        budget = StepBudget()
        budget.start_stage("stage2_reconstruction")
        path = "jobs/demo/_work/visual_audit/round_2/critique_round_2.json"
        line = "start " + "y" * 300 + " end"
        read = {"file_path": "C:\\project\\" + path.replace("/", "\\"), "content": "7: " + line}
        self.assertTrue(budget.observe_read(json.dumps(read)))
        hit = {"file": path, "line": 7, "column": 4, "text": line[:260]}

        def search(*hits):
            return budget.observe_search(json.dumps({"ok": True, "hits": hits}))

        self.assertFalse(search(hit))
        self.assertFalse(search({**hit, "column": 300, "text": line[-260:]}))
        self.assertIsNone(search())
        self.assertIsNone(search(hit, {**hit, "file": "jobs/demo/package/plot.R"}))
        self.assertIsNone(budget.observe_search('{"ok": false}'))
        self.assertTrue(search({**hit, "file": path.replace("demo", "other")}))
        self.assertTrue(search({**hit, "file": path.replace("round_2", "round_3")}))
        self.assertTrue(search({**hit, "text": "revised"}))
        self.assertFalse(search({**hit, "text": "revised", "column": 6}))
        self.assertTrue(search({**hit, "line": 8}))
        for n in range(9, 550):
            self.assertTrue(search({**hit, "line": n}))
        self.assertLessEqual(len(budget._review_lines), 512)
        budget.start_stage("stage2_reconstruction")
        self.assertTrue(search({**hit, "line": 549}))

    def test_repeat_review_prompts_repair_even_when_search_terms_change(self):
        agent = self.agent
        agent._case = self.work.parent
        agent.registry.active_work = self.work
        agent.max_steps = 10
        agent._budget = StepBudget()
        agent._budget.start_stage("stage2_reconstruction")
        review = self.work / "visual_audit/round_2/critique_round_2.json"
        review.parent.mkdir(parents=True)
        review.write_text('{"fix_instruction": "Restore the fine tick marks"}', encoding="utf-8")
        path = review.relative_to(self.root).as_posix()
        agent.provider.chat_with_tools.side_effect = [
            tool_turn(0, file_path=path),
            *[tool_turn(n, "search_workspace_text", rel_dir=path, query=query)
              for n, query in enumerate(("Restore", "tick", "fine"), 1)],
            {"role": "assistant", "content": "done"}]
        result = agent.chat_turn("test", verbose=False)
        self.assertEqual([row["calls"][0]["new_lines"] for row in result["trace"] if row.get("calls")],
                         [True, False, False, False])
        notes = [m["content"] for m in agent.messages if m.get("role") == "user"]
        self.assertEqual(sum("停止换关键词" in text for text in notes), 2)
        self.assertFalse(any("精确搜索对应字段" in text for text in notes))
        self.assertEqual([e["event"] for e in agent._budget.events], ["pivot"])

    def test_late_review_fixes_survive_both_compaction_and_repair_handoff(self):
        from agent.react_tool_agent import _review_excerpt, repair_context

        review = self.work / "visual_audit/round_2/critique_round_2.json"
        review.parent.mkdir(parents=True)
        receipt = {"ok": True, "verdict": "NEEDS_REFINEMENT", "summary_zh": "s" * 600,
                   "expected_data_differences": ["different input"],
                   "visual_candidate": {"regressions": ["连续减少 " + "m" * 100, "核对图层 " + "a" * 100]},
                   "blocking_defects": [{"id": f"V{n}", "priority": "medium", "region": "r" * 100,
                                         "fix_instruction": f"fix-{n} " + "x" * 800} for n in range(1, 11)]}
        review.write_text(json.dumps(receipt), encoding="utf-8")
        excerpt = _review_excerpt(json.dumps(receipt))
        handoff = repair_context(self.work.parent, "stage2_reconstruction")
        for text in (excerpt, handoff):
            self.assertIn("连续减少", text)
            self.assertIn("核对图层", text)
        for n in range(1, 11):
            self.assertIn(f"fix-{n} ", excerpt)
            self.assertIn(f"fix-{n} ", handoff)
        receipt["blocking_defects"] *= 2
        receipt["blocking_defects"].append({"priority": "high", "generated_observation": "urgent endpoint"})
        excerpt = _review_excerpt(json.dumps(receipt))
        self.assertLess(len(excerpt), 1500)
        self.assertIn("urgent endpoint", excerpt)
        self.assertIn("Additional findings", excerpt)
        self.assertIn("Preserve supported data", excerpt)

    def test_hard_quota_is_not_a_plot_failure_or_retry(self):
        from providers.llm_provider import QuotaExhausted
        self.agent.provider.chat_with_tools.side_effect = QuotaExhausted("sensitive error text")
        result = self.agent.run_staged_reproduction("paper", "Fig. 1", "demo", verbose=False)
        self.assertEqual(result["overall_status"], "QUOTA_EXHAUSTED")
        self.assertEqual(self.agent.provider.chat_with_tools.call_count, 1)
        self.assertNotIn("sensitive", json.dumps(result))
        with patch.dict(self.agent.registry._handlers, {"vision": Mock(side_effect=QuotaExhausted())}):
            with self.assertRaises(QuotaExhausted):
                self.agent.registry.execute("vision", {})

    def test_reported_token_limit_stops_before_another_request(self):
        from providers.openai_provider import OpenAIProvider
        from providers.llm_provider import TokenBudgetReached
        p = OpenAIProvider(api_key="fixture", model="gpt-5", reasoning_effort="high")
        p.start_usage_window(20)
        response = Mock(status_code=200)
        response.json.return_value = {"output": [{"type": "message", "content": [
            {"type": "output_text", "text": "ok"}]}], "usage": {
            "input_tokens": 17, "output_tokens": 6, "input_tokens_details": {"cached_tokens": 5}}}
        with patch("providers.openai_provider.requests.post", return_value=response) as post:
            p.chat_with_tools([{"role": "user", "content": "test"}])
            self.assertEqual(p.usage["total"], 23)
            self.assertEqual(p.usage["cached_input"], 5)
            with self.assertRaises(TokenBudgetReached):
                p.chat_with_tools([{"role": "user", "content": "test"}])
            self.assertEqual(post.call_count, 1)
        p.start_usage_window(100)
        p._record_usage({"usage": {"prompt_tokens": 13, "completion_tokens": 8, "total_tokens": 21}})
        p._record_usage({})
        self.assertEqual(p.usage["total"], 21)
        self.assertEqual(p.usage["unreported_responses"], 1)

    def test_resume_points_to_drafts_without_copying_their_contents(self):
        from agent.react_tool_agent import repair_context
        (self.work / "create_reports.py").write_text("private working draft")
        (self.work / "manual_cn.txt").write_text("long chapter")
        (self.work / "unrelated.txt").write_text("not a report")
        hint = repair_context(self.work.parent, "stage3_manuals")
        self.assertIn("create_reports.py", hint)
        self.assertIn("manual_cn.txt", hint)
        self.assertNotIn("unrelated", hint)
        self.assertNotIn("private working draft", hint)
