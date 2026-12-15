"""Known angles for a synthetic ring, with no reference publication or measured pixels."""
import json
from pathlib import Path
import tempfile
import unittest

from tools.membership_layout_check import declared_projection


class LayoutProjectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pkg = Path(tmp.name).resolve()
        self.values = dict(item_weight=5, group_gap=4, source_gap=2, bearing=350)
        # 30 degrees of gaps and 33 weight units leave 10 degrees per unit.
        # The first source crosses north and the second bank is in reverse order.
        self.tables = {
            "members.tsv": [dict(item=g, A=a, B=b) for g, a, b in (
                ("x", 1, 1), ("y", 1, 1), ("z", 0, 1), ("n", 0, -1), ("m", -1, -1))],
            "preview.items.tsv": [dict(item=g, center_deg=w, width_deg=50) for g, w in
                                  zip("xyzmn", (71, 123, 177, 267, 321))],
            "preview.sources.tsv": [
                dict(source="A", positive_total=2, positive_visible=2, positive_start_deg=350, positive_width_deg=20,
                     negative_total=1, negative_visible=1, negative_start_deg=228, negative_width_deg=10),
                dict(source="B", positive_total=3, positive_visible=3, positive_start_deg=12, positive_width_deg=30,
                     negative_total=2, negative_visible=2, negative_start_deg=206, negative_width_deg=20)]}

    def project(self, anchor="start", **overrides):
        controls = dict(self.values, **overrides)
        spec = dict(source_keys=["A", "B"], bearing_anchor=anchor,
                    parameters=[dict(name=k, default=v) for k,v in controls.items()])
        (self.pkg / "backend_contract.json").write_text(json.dumps(spec))
        return declared_projection(self.pkg, self.tables)

    def test_asymmetric_counts_shift_only_the_predicted_opening(self):
        r = self.project()
        self.assertEqual(r["departure_from_180_deg"], dict(item_counts=26, pattern_counts=0, combined=26))
        self.assertEqual(r["source_centres_deg"], [16, 222])
        self.assertEqual(r["source_spans_deg"], [52, 32])
        self.assertEqual((r["matching_source_arcs"], r["matching_item_slots"]), (4, 5))
        self.assertEqual(r, self.project("center", bearing=16))
        self.assertEqual(r, self.project(bearing=-10))
        self.assertNotIn("verdict", r)
        self.assertNotIn("passed", r)

    def test_same_counts_do_not_hide_rotation_or_swapped_items(self):
        items = self.tables["preview.items.tsv"]
        items[0]["center_deg"], items[1]["center_deg"] = 123, 71
        report = self.project()
        self.assertEqual(report["matching_item_slots"], 3)
        self.assertEqual(report["matching_source_arcs"], 4)
        r = self.project(bearing=1)
        self.assertEqual(r["matching_source_arcs"], 0)
        self.assertEqual(r["matching_item_slots"], 0)
        self.assertEqual(r["departure_from_180_deg"], report["departure_from_180_deg"])

    def test_distinct_pattern_counts_have_separate_effect_at_equal_item_count(self):
        for key in ("members.tsv", "preview.items.tsv"):
            self.tables[key].pop(2)
        r = self.project()
        self.assertEqual(r["items_by_side"], [2, 2])
        self.assertEqual(r["patterns_by_side"], [1, 2])
        self.assertEqual(r["departure_from_180_deg"], dict(item_counts=0, pattern_counts=-1, combined=-1))

    def test_no_inference_when_shared_scale_cannot_be_established(self):
        for values in [dict(anchor="unknown"), dict(item_weight=0), dict(item_weight=True),
                       dict(item_weight=float("nan")), dict(group_gap=100), dict(source_gap=-1)]:
            self.assertEqual(self.project(**values), {})
        self.tables["members.tsv"][0]["outside"] = 1
        self.assertEqual(self.project(), {})
        self.tables["members.tsv"][0].pop("outside")
        (self.pkg / "example_input").mkdir()
        (self.pkg / "example_input/totals.tsv").write_text("unreadable")
        self.assertEqual(self.project(), {})
