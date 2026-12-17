"""Do not mistake self-consistency, duplicated calls or missing reviews for accuracy."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from scripts.review_repeatability import audit, read_pairs
from tools import visual_rubric as rubric
from visual_fixtures import defect, review_answer


def receipt(n, sample, *, fail=None, minor=None, na=None, overlap=False):
    changes = {k: state for k, state in ((fail, "fail"), (minor, "minor"), (na, "na")) if k}
    answer = review_answer(changes=changes, blocking_defects=[defect(fail)] if fail else [])
    findings, errors = rubric.findings(answer)
    measured = {"available": True, "collision_count": int(overlap)}
    if overlap and fail != "overlap":
        findings.append({"id": "V_TEXT_OVERLAP"})
    card = rubric.assess(answer, findings, measured, "complete", errors)
    return dict(ok=True, scoring_method=rubric.METHOD, scorecard=card, reference_extent="complete",
                overall_score=card["overall_score"], dimension_scores=card["dimension_scores"],
                reviewed_files={"preview.png": "b"*64, "source.png": "c"*64},
                text_collision_audit=measured, blocking_defects=findings,
                verdict="NEEDS_REFINEMENT" if findings else "PASS",
                convergence_status="REFINING" if findings else "PASSED",
                vision_model="same-model", reasoning_effort="high",
                visual_call=dict(invocation=f"{n:032x}", input_sha256=f"{sample:064x}",
                                 profile_verified=True, response_id_sha256=f"{n+10000:064x}"))


class Repeatability(unittest.TestCase):
    def test_reliability_reports_raw_and_measured_changes_without_counting_cosmetics_as_rejections(self):
        result = audit({
            "a": (receipt(1, 1, minor="ticks"), receipt(2, 1)),
            "b": (receipt(3, 2, fail="overlap", overlap=True), receipt(4, 2, overlap=True)),
            "c": (receipt(5, 3), receipt(6, 3, fail="roles")),
            "d": (receipt(7, 4, fail="scales"), receipt(8, 4, na="scales"))})
        summary = result["summary"]
        self.assertEqual(summary["comparable_pairs"], 4)
        self.assertEqual(summary["verdict_agreement"], 2)
        self.assertEqual(summary["verdict_kappa"], 0)
        self.assertEqual(summary["items_compared"], 84)
        self.assertEqual(summary["checks"]["changed_blockers"], 3)
        self.assertEqual(summary["effective_checks"]["changed"], 3)
        self.assertEqual(summary["effective_checks"]["changed_blockers"], 2)
        self.assertEqual(summary["effective_checks"]["changed_applicability"], 1)
        self.assertEqual(result["pairs"]["b"]["checks"]["changed"], ["overlap"])
        self.assertFalse(result["pairs"]["b"]["effective_checks"]["changed"])

    def test_copies_missing_unverified_and_stale_reviews_never_increase_agreement(self):
        a, b = receipt(1, 1), receipt(2, 1)
        for reason, bad in [
            ("same_call", deepcopy(a)), ("missing", {}), ("reused", dict(b, reused_review=True)),
            ("unverified", dict(b, visual_call={})), ("unscored", dict(b, overall_score=42)),
            ("same_call", dict(b, visual_call={**b["visual_call"],
                                                "response_id_sha256": a["visual_call"]["response_id_sha256"]})),
            ("different_evidence_or_profile", receipt(3, 4)),
            ("different_evidence_or_profile", dict(b, reasoning_effort="low")),
            ("different_evidence_or_profile", dict(b, reviewed_files={**b["reviewed_files"], "x.pdf": "a"*64})),
        ]:
            with self.subTest(reason=reason):
                row = audit({"sample": (a, bad)})["summary"]
                self.assertEqual(row["exclusions"], {reason: 1})
                self.assertEqual(row["comparable_pairs"], 0)
                self.assertIsNone(row["verdict_kappa"])
        row = audit({"one": (a, b), "copy": (a, b), "repeat": (receipt(3, 1), receipt(4, 1))})["summary"]
        self.assertEqual(row["comparable_pairs"], 1)
        self.assertEqual(row["exclusions"], {"same_call": 1, "repeated_pair": 1})
        self.assertIsNone(row["verdict_kappa"])

    def test_paired_files_use_only_first_two_named_attempts(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for index in (1, 2, 3):
                path = root / "s1" / str(index) / "round_1/critique_round_1.json"
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps(receipt(index, 1, fail="body" if index == 2 else None)))
            (root / "s2").mkdir()
            summary = audit(read_pairs(root))["summary"]
            self.assertEqual(summary["submitted_pairs"], 2)
            self.assertEqual(summary["exclusions"], {"missing": 1})
            self.assertEqual(summary["pass_then_revise"], 1)
            self.assertEqual(summary["verdict_agreement"], 0)

    def test_a_consistently_wrong_judge_is_not_a_reliable_detector(self):
        pairs = {"good": (receipt(1, 1, fail="marks"), receipt(2, 1, fail="marks")),
                 "bad": (receipt(3, 2), receipt(4, 2)),
                 "wrong_reason": (receipt(5, 3, fail="extras"), receipt(6, 3, fail="extras")),
                 "extra": (receipt(7, 4, fail="roles", overlap=True), receipt(8, 4, fail="roles"))}
        expected = {"good": [], "bad": ["clipping"], "wrong_reason": ["roles"], "extra": ["roles"],
                    "absent": ["reading"]}
        result = audit(pairs, expected)
        s = result["summary"]
        self.assertEqual(s["verdict_agreement"], 4)
        self.assertEqual(s["verdict_kappa"], 1)
        self.assertEqual(s["exclusions"], {"missing": 1})
        self.assertEqual(s["controls"], dict(planned_pairs=5, comparable_pairs=4, expected_pass_calls=2,
                                             expected_repair_calls=6, false_rejections=2, false_acceptances=2,
                                             correct_decisions=4, all_required_defects_found=2, exact_failure_sets=1))
        control = result["pairs"]["wrong_reason"]["control"][0]
        self.assertEqual(control, dict(correct_decision=True, missed=["roles"], additional=["extras"]))
        self.assertEqual(result["pairs"]["extra"]["control"][0]["additional"], ["overlap"])
        for bad in ({}, [], {"good": "PASS"}, {"bad": [False]}, {"x": ["bad"]}, {"x": ["body", "body"]}):
            with self.assertRaises(ValueError):
                audit(pairs, bad)
