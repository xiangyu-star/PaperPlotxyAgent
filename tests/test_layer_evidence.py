"""Same-task diagnostics never supply new observations or grant approval."""
from pathlib import Path
import tempfile
import unittest

from tools.layer_evidence import layer_evidence


class LayerEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.case = Path(temp.name).resolve() / "case"
        self.package = self.case / "package"
        self.out = self.package / "example_output"
        self.out.mkdir(parents=True)
        self.derived = self.case / "_work" / "derived"
        self.derived.mkdir(parents=True)
        self.summary = self.out / "preview.groups.tsv"
        self.summary.write_text("group\ttotal\ttest_status\nPrivateA\t2\tUNAVAILABLE\n"
                                "PrivateB\t4\tESTIMATE_MISSING\n", encoding="utf8")
        self.estimates = self.derived / "estimates.csv"
        self.payload = "total,group,p_adj,conf.low\n4,PrivateB,0.12345,2.1\n2,PrivateA,0.9,0.3\n"
        self.estimates.write_text(self.payload, encoding="utf8")

    def test_match_requires_a_second_invariant_and_never_returns_cell_values(self):
        result = layer_evidence(self.package)
        self.assertNotIn("PrivateA", repr(result))
        self.assertNotIn("0.12345", repr(result))
        self.assertNotIn("passed", result)
        self.assertNotIn(str(self.case), repr(result))
        item, = result["unavailable_layer_candidates"]
        self.assertEqual(item, {"output": "preview.groups.tsv", "candidate_in_work": "derived/estimates.csv",
                                "matching_columns": ["group", "total"], "rows": 2,
                                "additional_numeric_fields": ["p_adj", "conf.low"]})

    def test_rejects_ambiguous_mismatched_and_unusable_candidates(self):
        for content in (self.payload.replace("4,PrivateB", "5,PrivateB"),
                        self.payload.replace("PrivateB", "PrivateA"),
                        self.payload.replace("total,", "other,"),
                        self.payload.replace("p_adj,conf.low", "extra,name"),
                        self.payload.replace("p_adj,conf.low", "p_adj,p_adj"),
                        self.payload.replace("0.12345,2.1", "Inf,NaN"),
                        self.payload + "1,PrivateC,1,0.5\n", self.payload + "short\n",
                        "x" * 1_048_577):
            with self.subTest(length=len(content)):
                self.estimates.write_text(content, encoding="utf8")
                self.assertEqual(layer_evidence(self.package), {})

    def test_no_assumption_without_missing_status_or_with_unrelated_input(self):
        self.summary.write_text("group\ttotal\ttest_status\nPrivateA\t2\tOK\nPrivateB\t4\tUNAVAILABLE\n")
        self.assertFalse(layer_evidence(self.package))
        self.summary.write_text("group\ttotal\nPrivateA\t2\nPrivateB\t4\n")
        self.assertFalse(layer_evidence(self.package))
        self.summary.write_text("group\ttotal\ttest_status\nPrivateA\t2\tOK\nPrivateB\t4\tOK\n")
        self.assertFalse(layer_evidence(self.package))

    def test_does_not_scan_neighboring_jobs_or_imported_sources(self):
        self.estimates.unlink()
        for folder in (self.case.parent / "other/_work/derived", self.case / "_work/repo",
                       self.case / "_work/visual_audit", self.case / "release"):
            folder.mkdir(parents=True)
            (folder / "another.csv").write_text(self.payload, encoding="utf8")
        self.assertFalse(layer_evidence(self.package))
        self.assertFalse(layer_evidence(self.case))

    def test_distinguishes_collision_losses_from_explicit_subsets(self):
        self.summary.unlink()
        path = self.out / "preview.labels.csv"
        path.write_text("label_drawn,status\nTRUE,drawn\nFALSE,not_selected\n0,crowded_or_clipped\n"
                        "false,collision\n1,overlap\n", encoding="utf8")
        self.assertEqual(layer_evidence(self.package), {"suppressed_for_layout": [
            {"output": "preview.labels.csv", "rows": 5, "visible": 2, "hidden_for_layout": 2,
             "other_hidden": 1}]})
        for content in ("visible,status\ntrue,drawn\n0,unselected\n",
                        "visible,status\ntrue,drawn\nNA,overlap\n",
                        "visible,status\ntrue,drawn\nfalse,off\n",
                        "status\nclipped\nclipped\n"):
            path.write_text(content, encoding="utf8")
            self.assertEqual(layer_evidence(self.package), {})
