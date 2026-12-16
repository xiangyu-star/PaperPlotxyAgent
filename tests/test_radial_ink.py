"""Offline checks for rendered radial PDF labels, independent of layout scoring."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pymupdf
import numpy as np
from PIL import Image

from tools.pdf_text_audit import audit_pdf_text_collisions, render_text_collision_grid
from tools.radial_row_probe import _disjoint_pairs, _local_clearance, _shift
from tools.text_clip import inspect_radial_ink


class RadialInkTests(unittest.TestCase):
    def setUp(self):
        self.doc = pymupdf.open()
        self.addCleanup(self.doc.close)
        self.page = self.doc.new_page(width=360, height=300)
        self.center = (110, 150)

    def measure(self):
        result = inspect_radial_ink(self.page, pymupdf, self.center)
        self.assertEqual(result, json.loads(json.dumps(result, allow_nan=False)))
        return result

    def write(self, label, x, y, angle=0, **options):
        origin = pymupdf.Point(x, y)
        self.page.insert_text(origin, label, fontsize=12,
                              morph=(origin, pymupdf.Matrix(angle)), **options)

    def test_sub_byte_shifts_preserve_mask_bits_in_both_directions(self):
        bits = np.array([[3, 155, 199], [100, 109, 210]], dtype=np.uint8)
        y, x = np.nonzero(np.unpackbits(bits, axis=1))
        for dx in range(-22, 23):
            left, top, moved = _shift(bits, 11, 43, dx, -9)
            v, u = np.nonzero(np.unpackbits(moved, axis=1))
            np.testing.assert_array_equal(u + 8 * left, x + 88 + dx)
            np.testing.assert_array_equal(v + top, y + 34)

    def test_shadow_alignment_never_counts_as_an_observed_contact_or_discloses_labels(self):
        self.write("WWW", 240, 154)
        self.write("MMM", 280, 154)
        before = self.page.read_contents()
        slots = {"WWW": (1, 0, 130.5), "MMM": (1, 0, 130.5)}
        def probe(data):
            return inspect_radial_ink(self.page, pymupdf, self.center,
                                      row_probe={"slots": data, "center": self.center})
        result = probe(slots)
        self.assertEqual(result["contact_count"], 0)
        self.assertEqual(result["examples"], [])
        self.assertEqual(result["one_row_probe"]["hypothetical_contact_pairs"], 1)
        self.assertEqual(result["one_row_probe"]["hypothetical_names_in_contact"], 2)
        self.assertEqual(result["one_row_probe"]["disjoint_baseline_pairs"], 1)
        self.assertNotIn("disjoint_baseline_pairs", result)
        self.assertEqual(result["one_row_probe"]["quarter_inset_contact_pairs"], 1)
        self.assertEqual(result["one_row_probe"]["quarter_inset_names_in_contact"], 2)
        self.assertEqual(result["one_row_probe"]["individual_insets_from_4pt"],
                         dict(tested=1, quarter_contacts=1, baseline_contacts=1, both_contacts=1))
        self.assertNotIn("WWW", str(result))
        self.assertEqual(self.measure(), {k: v for k, v in result.items() if k != "one_row_probe"})
        self.assertNotIn("one_row_probe", probe(dict(slots, absent=(1, 0, 125))))
        self.assertNotIn("one_row_probe", probe(dict(slots, MMM=(0, 1, 130))))
        self.assertEqual(before, self.page.read_contents())
        self.write("ANA", 239, 154)
        result = probe(slots)
        self.assertGreater(result["contact_count"], 0)
        self.assertNotIn("one_row_probe", result)

    def test_disjoint_contacts_bound_separate_moves_in_paths_cycles_and_stars(self):
        self.assertEqual(_disjoint_pairs([]), 0)
        self.assertEqual(_disjoint_pairs([(1, 2), (0, 1), (2, 3)]), 2)
        self.assertEqual(_disjoint_pairs([(0, n) for n in range(1, 9)]), 1)
        self.assertEqual(_disjoint_pairs([(0, 2), (1, 2), (3, 4), (0, 1)]), 2)
        self.assertEqual(_disjoint_pairs([(i, (i + 1) % 48) for i in range(48)]), 24)

    def test_large_radial_gaps_can_tolerate_partial_but_not_complete_compression(self):
        self.write("WWW", 240, 154)
        self.write("MMM", 309, 154)
        slots = {"WWW": (1, 0, 130.5), "MMM": (1, 0, 130.5)}
        result = inspect_radial_ink(self.page, pymupdf, self.center,
                                    row_probe={"slots": slots, "center": self.center})
        self.assertEqual(result["contact_count"], 0)
        self.assertEqual(result["one_row_probe"]["quarter_inset_contact_pairs"], 0)
        self.assertEqual(result["one_row_probe"]["hypothetical_contact_pairs"], 1)
        self.assertEqual(result["one_row_probe"]["individual_insets_from_4pt"],
                         dict(tested=1, quarter_contacts=0, baseline_contacts=1, both_contacts=0))

    def test_hypothetical_local_moves_keep_the_other_name_stationary(self):
        # Two outward labels move together with no touch. Moving just the
        # second one to the first one's current box has a different result.
        mask = np.array([[255, 255]], dtype=np.uint8)
        rows = [(0, 1, mask), (4, 1, mask), (8, 1, mask)]
        moves = [(1, (3, 1, mask), (0, 1, mask)), (2, (5, 1, mask), (0, 1, mask))]
        before = [r[2].copy() for r in rows]
        self.assertEqual(_local_clearance(rows, moves, float("inf")),
                         dict(tested=2, quarter_contacts=1, baseline_contacts=2, both_contacts=1))
        self.assertEqual(_local_clearance(rows, moves, 0), {})
        self.assertEqual(_local_clearance(rows, [], float("inf")), {})
        for original, row in zip(before, rows):
            np.testing.assert_array_equal(original, row[2])

    def test_multiple_rotated_spans_in_one_text_paint_are_measured_separately(self):
        self.write("WW", 240, 150)
        ref = self.page.get_contents()[-1]
        # A Cairo-style object with two text matrices and a shared font.
        for y, contacts in [(144, 1), (136, 0)]:
            stream = (f"q BT /helv 12 Tf 1 0 0 1 240 150 Tm (WW) Tj "
                      f".999048 .043619 -.043619 .999048 240 {y} Tm (MM) Tj ET Q").encode()
            self.doc.update_stream(ref, stream)
            before = self.page.read_contents()
            result = self.measure()
            self.assertTrue(result["available"])
            self.assertEqual(result["label_count"], 2)
            self.assertEqual(result["contact_count"], contacts)
            self.assertEqual(before, self.page.read_contents())

    def test_unsplittable_batch_does_not_certify_a_partial_inspection(self):
        self.write("WW", 240, 150)
        ref = self.page.get_contents()[-1]
        self.doc.update_stream(ref, b"BT /helv 12 Tf 1 0 0 1 240 150 Tm (WW) Tj "
                               b".999 .044 -.044 .999 240 144 Tm (" + b"M" * 205 + b") Tj ET")
        self.assertFalse(self.measure()["available"])

    def test_distinct_rotated_ink_has_measurable_area(self):
        self.write("WW", 240.11, 150)
        self.write("MM", 240.37, 156, -2.5)
        before = self.page.read_contents()
        result = self.measure()
        self.assertTrue(result["available"])
        self.assertEqual(result["contact_count"], 1)
        self.assertEqual(result["contacts_by_clock"], {"3": 1})
        self.assertEqual(result["contacted_spans"], 2)
        hit = result["examples"][0]
        self.assertEqual({hit["text_a"], hit["text_b"]}, {"MM", "WW"})
        self.assertGreater(hit["overlap_area_pt2"], .1)
        x0, y0, x1, y1 = hit["bbox_pt"]
        self.assertTrue(239 < x0 < x1 < 266 and 145 < y0 < y1 < 151)
        self.assertEqual(self.page.read_contents(), before)

    def test_elliptical_positions_still_trigger_the_actual_pdf_ink_check(self):
        for i in range(84):
            a = 2 * np.pi * i / 84
            x, y = np.cos(a), np.sin(a)
            pt = pymupdf.Point(166 + 118 * x - 1.45 * y, 148 + 106 * y + 1.45 * x)
            self.page.insert_text(pt, "WW", fontsize=4, morph=(pt, pymupdf.Matrix(-np.degrees(a))))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "drawing.pdf"
            self.doc.save(path)
            info = audit_pdf_text_collisions(path)["radial_capacity"]
            self.assertAlmostEqual(info["estimated_anchor_scale_yx"], 106/118, delta=.01)
            self.assertEqual(info["ink"]["label_count"], 84)
            self.assertEqual(info["ink"]["contact_count"], 0)
            self.page.insert_text((284.1, 151.1), "MM", fontsize=4)
            self.doc.save(path)
            result = audit_pdf_text_collisions(path)["radial_capacity"]
            self.assertEqual(result["ink"]["label_count"], 85)
            self.assertEqual(result["ink"]["contact_count"], 1)
            pair = result["ink"]["examples"][0]
            self.assertEqual({pair["text_a"], pair["text_b"]}, {"WW", "MM"})

    def test_skipped_clip_does_not_hide_loss_of_coverage(self):
        for i, y in enumerate((150, 154, 160, 170)):
            self.write(f"ALPHA{i}", 240, y)
        before = self.measure()
        self.assertEqual(before["label_count"], 4)
        self.assertGreater(before["contact_count"], 0)
        for ref in self.page.get_contents()[:2]:
            self.doc.update_stream(ref, b"q 0 0 m 360 0 l 360 300 l 0 299 l h W n\n"
                                   + self.doc.xref_stream(ref) + b"\nQ")
        after = self.measure()
        self.assertEqual(after["label_count"], 2)
        self.assertEqual(after["contact_count"], 0)
        self.assertEqual(self.page.get_text().count("ALPHA"), 4)

    def test_proof_crop_resolves_ink_when_box_audit_is_clear(self):
        self.write("WW", 240.11, 150)
        self.write("MM", 240.37, 156, -2.5)
        audit = {"radial_capacity": {"ink": self.measure()}}
        with tempfile.TemporaryDirectory() as folder:
            source, target = Path(folder) / "input.pdf", Path(folder) / "proof.png"
            self.doc.save(source)
            self.assertEqual(render_text_collision_grid(source, audit, target), str(target))
            with Image.open(target) as im:
                # At the high-resolution focus the two characters fill most
                # of the tile. Test the rendered text, excluding the title.
                detail = im.crop((14, 48, 534, 468)).convert("L")
                self.assertGreater(sum(detail.histogram()[:45]), 10_000)

    def test_boxes_overlap_but_strokes_are_separate(self):
        self.write("WW", 240, 150)
        self.write("MM", 240, 159)
        a, b = self.page.get_texttrace()
        self.assertTrue(pymupdf.Rect(a["bbox"]).intersects(b["bbox"]))
        self.assertEqual(self.measure(), {"available": True, "label_count": 2,
                                          "contact_count": 0, "examples": []})

    def test_clipped_intersection_is_not_visible(self):
        self.write("WW", 240, 150)
        self.write("MM", 240, 156)
        ref = self.page.get_contents()[-1]
        # Show the second label only below y=151 in displayed coordinates.
        self.doc.update_stream(ref, b"q 100 120 240 29 re W n\n" + self.doc.xref_stream(ref) + b"\nQ")
        result = self.measure()
        self.assertTrue(result["available"])
        self.assertEqual(result["contact_count"], 0)

    def test_duplicate_paint_invisible_and_tangential_runs_are_excluded(self):
        self.write("WW", 240, 150)
        self.write("WW", 240, 150)
        self.write("Other", 240, 156, render_mode=3)
        self.write("Tangent", 250, 150, 90)
        self.write("Next", 240, 165)
        result = self.measure()
        self.assertEqual(result["label_count"], 2)
        self.assertEqual(result["contact_count"], 0)

    def test_cap_examples_without_truncating_count(self):
        for i in range(7):
            self.write("Layer" + str(i), 240, 150 + .2 * i)
        result = self.measure()
        self.assertGreater(result["contact_count"], 8)
        self.assertEqual(result["contacts_by_clock"], {"3": result["contact_count"]})
        self.assertEqual(result["contacted_spans"], 7)
        self.assertEqual(len(result["examples"]), 8)
        areas = [item["overlap_area_pt2"] for item in result["examples"]]
        self.assertEqual(areas, sorted(areas, reverse=True))

    def test_clock_uses_displayed_ink_around_the_actual_center(self):
        # Page centre is (180,150), fitted centre (110,150).
        for x, y, dx, dy, angle in [(110, 65, 6, 0, 90), (110, 239, -6, 0, -90),
                                    (49, 150, 0, -6, 180), (240, 150, 0, 6, 0)]:
            self.write("WW", x, y, angle)
            self.write("MM", x + dx, y + dy, angle)
        result = self.measure()
        self.assertEqual(result["contact_count"], 4)
        self.assertEqual(result["contacted_spans"], 8)
        self.assertEqual(result["contacts_by_clock"], {"12": 1, "3": 1, "6": 1, "9": 1})

    def test_unavailable_or_exhausted_pass_does_not_report_zero(self):
        self.assertFalse(self.measure()["available"])
        self.write("WW", 240, 150)
        self.write("MM", 240, 156)
        for center in (None, (), [1], [float("nan"), 50], [1, -1]):
            self.assertFalse(inspect_radial_ink(self.page, pymupdf, center)["available"])
        self.assertFalse(inspect_radial_ink(self.page, object(), self.center)["available"])
        with patch("tools.text_clip._MAX_INK_PIXELS", 1):
            self.assertEqual(self.measure(), {"available": False, "contact_count": None, "examples": []})
