"""Counterfactual and integrity checks for the visual checklist."""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from agent.react_tool_agent import visual_issue
from scripts.blind_summary import CHECK_LABELS, render, visual_status, _score_detail
from tools import visual_rubric as rubric
from tools.visual_critic import critique_figure_pair, VISUAL_CRITIC_SYSTEM_PROMPT
from visual_fixtures import review_answer, defect


class ChecklistTests(unittest.TestCase):
    def report(self, answer, *, audit=None, extent="complete"):
        blockers, errors = rubric.findings(answer)
        return rubric.assess(answer, blockers, audit or {}, extent, errors)

    def test_every_named_requirement_is_graded_once_independently(self):
        self.assertEqual(len(rubric.GROUPS), 7)
        self.assertEqual(len(rubric.CATEGORY), 21)
        self.assertEqual(CHECK_LABELS.keys(), rubric.CATEGORY.keys())
        for key, category in rubric.CATEGORY.items():
            with self.subTest(check=key):
                self.assertIn(key + ":", VISUAL_CRITIC_SYSTEM_PROMPT)
                answer = review_answer(changes={key: "fail"}, blocking_defects=[defect(key), defect(key, "H4")])
                card = self.report(answer)
                self.assertEqual(card["failed"], [key])
                self.assertEqual((card["satisfied"], card["applicable"]), (20, 21))
                self.assertEqual(card["dimension_scores"][category], 67)
                self.assertEqual(card["overall_score"], 95)
                self.assertEqual(sum(s < 100 for s in card["dimension_scores"].values()), 1)

    def test_unknown_is_not_a_failure_or_a_repair_instruction(self):
        answer = review_answer(changes={"reading": "unknown"})
        del answer["checks"]["hierarchy"]
        card = self.report(answer, extent="uncertain")
        self.assertEqual(card["pending"], ["reading", "hierarchy", "reference_extent"])
        self.assertIsNone(card["overall_score"])
        self.assertIn("待核实 文字可读性、字号与字形、原图裁切范围", _score_detail({"scorecard": card}))
        self.assertIsNone(self.report(review_answer(), extent="uncertain")["overall_score"])

    def test_measured_problem_survives_an_unresolved_relationship(self):
        answer = review_answer(changes={"mapping": "unknown"})
        card = self.report(answer, audit={"available": True, "collision_count": 23})
        self.assertEqual(card["status"], "incomplete")
        self.assertEqual(card["pending_evidence"], {"layers": answer["evidence"]["layers"]})
        self.assertEqual(card["measured_failures"], {"overlap": ["pdf_text_collision"]})
        self.assertEqual(card["pending"], ["mapping"])
        self.assertNotIn("satisfied", card)
        self.assertIsNone(card["overall_score"])
        self.assertIn("Missing row-level evidence alone", VISUAL_CRITIC_SYSTEM_PROMPT)

    def test_retry_independent_of_round_and_duplicate_keys_do_not_erase_a_finding(self):
        provider = Mock()
        original = json.dumps(review_answer())
        provider.analyze_images_prompt.side_effect = [original, original, original.replace(
            '"marks": "met"', '"marks": "fail", "marks": "met"')]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            im = root / "plot.png"
            Image.new("RGB", (200, 165), "white").save(im)
            reports = [critique_figure_pair(provider, im, im, root, i) for i in (1, 2, 3)]
        prompts = [call.kwargs["user_prompt"] for call in provider.analyze_images_prompt.call_args_list]
        self.assertEqual(len(set(prompts)), 1)
        self.assertEqual([r["overall_score"] for r in reports], [100, 100, None])
        self.assertEqual([r["round_index"] for r in reports], [1, 2, 3])

    def test_local_text_blocker_is_added_only_for_unreported_checks(self):
        provider = Mock()
        provider.analyze_images_prompt.return_value = json.dumps(review_answer(
            changes={"overlap": "fail"}, blocking_defects=[defect("overlap")]))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            im = root / "plot.png"
            Image.new("RGB", (200, 165), "white").save(im)
            im.with_suffix(".pdf").touch()
            for n in (0, 1):
                audit = {"available": True, "collision_count": 1, "clipped_count": n}
                with patch("tools.visual_critic.audit_pdf_text_collisions", return_value=audit), \
                        patch("tools.visual_critic.render_text_collision_grid", return_value=None):
                    result = critique_figure_pair(provider, im, im, root, n + 1)
                self.assertEqual(len(result["blocking_defects"]), n + 1)
                if n:
                    self.assertEqual(result["blocking_defects"][0]["measured_checks"], ["clipping"])
                self.assertEqual(result["scorecard"]["failed"], ["overlap", "clipping"][:1+n])
                self.assertTrue(rubric.consistent(result))

    def test_free_points_priority_and_order_cannot_change_evaluated_findings(self):
        answer = review_answer(changes={"roles": "fail", "placement": "fail", "strokes": "minor"},
                               blocking_defects=[defect("roles"), defect("placement")])
        expected = self.report(answer)
        answer["checks"] = dict(reversed(list(answer["checks"].items())))
        answer["blocking_defects"].reverse()
        for score in (0, 85, 92, 100, False, None, "perfect"):
            with self.subTest(score=score):
                answer.update(overall_score=score, verdict="PASS", dimension_scores={"score": score})
                self.assertEqual(self.report(answer), expected)
        self.assertEqual(expected["overall_score"], 90)
        self.assertEqual(expected["minor"], 1)

    def test_annotation_free_panel_has_no_free_points(self):
        answer = review_answer(changes=dict(keys="na", notation="na", placement="na",
                                            ticks="na", scales="na", strokes="na", attachment="minor"))
        card = self.report(answer)
        self.assertEqual((card["satisfied"], card["applicable"], card["minor"]), (15, 15, 1))
        self.assertIsNone(card["dimension_scores"]["axes_ticks_and_line_weights"])
        self.assertIsNone(card["dimension_scores"]["annotations_and_significance"])
        self.assertEqual(card["failed"], [])
        self.assertEqual(card["overall_score"], 100)
        answer["checks"]["marks"] = "na"
        self.assertIsNone(self.report(answer)["overall_score"])

    def test_concrete_finding_takes_precedence_over_conflicting_model_tick(self):
        card = self.report(review_answer(blocking_defects=[defect("marks")]))
        self.assertEqual(card["checks"]["marks"], "met")
        self.assertEqual(card["effective_checks"]["marks"], "fail")
        self.assertEqual(card["failed"], ["marks"])

    def test_data_disagreement_and_cosmetics_never_trigger_automatic_failure(self):
        answer = review_answer(changes=dict.fromkeys(rubric.CATEGORY, "minor"),
                               expected_data_differences=["Different observation count."], minor_polish=["Tint."])
        card = self.report(answer)
        self.assertEqual(card["minor"], 21)
        self.assertEqual(card["satisfied"], card["applicable"])
        self.assertFalse(card["failed"])

    def test_missing_unsupported_and_unresolved_observations_are_unscored(self):
        for bad in ({"checks": {}}, {"evidence": None}, {"blocking_defects": [{}]},
                    {"blocking_defects": [{"criterion": "body"}]}, {"blocking_defects": "none"},
                    {"checks": {**review_answer()["checks"], "invented": "met"}}):
            self.assertIsNone(self.report(review_answer(**bad))["overall_score"])
        for key in rubric.CATEGORY:
            for value in (True, 89, "fail", "", "unknown", None, {}, []):
                self.assertIsNone(self.report(review_answer(changes={key: value}))["overall_score"])
        for key in rubric.GROUPS:
            answer = review_answer()
            answer["evidence"][key] = " "
            self.assertIsNone(self.report(answer)["overall_score"])

    def test_hard_measurements_and_overlapping_causes_are_deduplicated(self):
        answer = review_answer(changes={"overlap": "fail"}, blocking_defects=[defect("overlap")])
        audit = {"available": True, "collision_count": 3, "clipped_count": 1,
                 "radial_capacity": {"ink": {"available": True, "contact_count": 2}}}
        card = self.report(answer, audit=audit, extent="incomplete")
        self.assertEqual(card["failed"], ["scope", "overlap", "clipping"])
        self.assertEqual(len(card["measured_failures"]["overlap"]), 2)
        self.assertEqual(card["satisfied"], 18)
        self.assertEqual(card["overall_score"], 86)
        audit["available"] = False
        self.assertFalse(self.report(review_answer(), audit=audit)["measured_failures"])

    def test_no_freeform_score_only_fallback_and_no_automatic_convergence(self):
        provider = Mock()
        provider.analyze_images_prompt.return_value = json.dumps(
            dict(overall_score=100, dimension_scores={v: 100 for v in rubric.CATEGORY.values()},
                 verdict="PASS", blocking_defects=[]))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            im = root / "plot.png"
            Image.new("RGB", (150, 150), "white").save(im)
            r = critique_figure_pair(provider, im, im, root / "audit", round_index=100)
            self.assertFalse(r["ok"])
            self.assertEqual(r["convergence_status"], "REFINING")
            self.assertIsNone(r["overall_score"])
            self.assertFalse(rubric.consistent(r))
            self.assertNotIn("Minimum scores", provider.analyze_images_prompt.call_args.kwargs["user_prompt"])

    def test_receipt_is_recomputed_before_handoff_and_summary_includes_reasons(self):
        provider = Mock()
        provider.analyze_images_prompt.return_value = json.dumps(review_answer(
            changes={"opacity": "minor", "ticks": "na"}, overall_score=20, verdict="NEEDS_REFINEMENT"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = root / "case01/jobs/trial"
            package = job / "package"
            png = package / "example_output/preview.png"
            ref = package / "figure_ref/original_figure.png"
            for img in (png, ref):
                img.parent.mkdir(parents=True)
                Image.new("RGB", (220, 180), "white").save(img)
            png.with_suffix(".pdf").write_bytes(b"test render")
            out = job / "_work/visual_audit"
            with patch("tools.visual_critic.audit_pdf_text_collisions",
                       return_value={"available": True, "collision_count": 0, "clipped_count": 0}):
                result = critique_figure_pair(provider, png, ref, out)
            receipt = out / "round_1/critique_round_1.json"
            self.assertEqual(result["overall_score"], 100)
            self.assertTrue(rubric.consistent(result))
            self.assertEqual(visual_issue(package), "")
            self.assertEqual(visual_status(job, result)[0], "视觉通过")
            report = render(root)
            self.assertIn("达标 20/20 项", report)
            self.assertIn("可润色 透明度", report)
            self.assertIn("不适用 刻度与单位", report)
            self.assertNotIn("At equal width the central", report)
            for mutate in [
                    lambda x: x.update(overall_score=80),
                    lambda x: x.update(convergence_status="CONVERGED_READY_FOR_RELEASE"),
                    lambda x: x["scorecard"].update(satisfied=21),
                    lambda x: x["scorecard"]["checks"].update(ticks="met"),
                    lambda x: x["text_collision_audit"].update(collision_count=1),
                    lambda x: x["dimension_scores"].update(labels_and_typography=99),
                    lambda x: x.pop("scorecard"),
                    lambda x: x.pop("scoring_method")]:
                bad = deepcopy(result)
                mutate(bad)
                self.assertFalse(rubric.consistent(bad))
                receipt.write_text(json.dumps(bad))
                self.assertIn("checklist", visual_issue(package))
                self.assertEqual(visual_status(job, bad)[0], "评审异常")
                self.assertIn("不计分", render(root))

    def test_old_receipts_report_actual_floors_and_identical_png_caveat(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in (1, 2):
                folder = root / "case01/jobs/trial/_work/visual_audit" / f"round_{i}"
                folder.mkdir(parents=True)
                path = folder / f"critique_round_{i}.json"
                path.write_text(json.dumps(dict(ok=True, reviewed_files={
                    "example_output/preview.png": "b"*64, "figure_ref/original_figure.png": "a"*64,
                    "example_output/preview.pdf": str(i)*64}, overall_score=80+i,
                    acceptance_thresholds={"dimensions": {"labels_and_typography": 80}},
                    dimension_scores={"labels_and_typography": 75})))
                os.utime(path, (1100+i, 1100+i))
            page = render(root)
            self.assertIn("原评分 81", page)
            self.assertIn("文字 75＜80", page)
            self.assertIn("两张 PNG 与上轮相同", page)
            self.assertNotIn("达标 21/21", page)
