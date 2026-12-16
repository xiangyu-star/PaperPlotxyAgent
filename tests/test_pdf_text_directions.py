"""Regression checks for neighboring and inline text in rotated PDF labels."""
import math
from pathlib import Path
import runpy
import tempfile
import unittest

import pymupdf

from tools.pdf_text_audit import _baseline_runs, _trace_directions, audit_pdf_text_collisions

SKILL_AUDIT = Path(__file__).resolve().parents[1] / (
    ".agents/skills/paper-figure-reproduction-backend/scripts/audit_package.py"
)


class PdfTextDirections(unittest.TestCase):
    def audit(self, parts):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "labels.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page(width=200, height=200)
                for text, size, x, y, angle, font in parts:
                    page.insert_text((x, y), text, fontsize=size, fontname=font,
                                     morph=(pymupdf.Point(x, y), pymupdf.Matrix(angle)))
                doc.save(path)
            result = audit_pdf_text_collisions(path)
            findings = []
            runpy.run_path(str(SKILL_AUDIT))["_audit_preview_pdf"](path, findings)
            codes = {entry["code"] for entry in findings}
            self.assertNotIn("pdf_inspection_failed", codes, findings)
            self.assertEqual("pdf_text_label_overlap" in codes, result["collision_count"] > 0, findings)
            self.assertEqual("pdf_text_label_clipped" in codes, result["clipped_count"] > 0, findings)
            return result

    def test_oversize_advisory_scales_to_the_limiting_dimension_without_changing_pdf(self):
        inspect = runpy.run_path(str(SKILL_AUDIT))["_audit_preview_pdf"]
        with tempfile.TemporaryDirectory() as folder:
            for width, height, expected, text in ((244, 160, 6, True), (120, 494, 4, True),
                                                   (244, 160, None, False), (183, 220, None, True)):
                with self.subTest(width=width, height=height, text=text):
                    path = Path(folder) / f"test-{width}-{height}-{text}.pdf"
                    with pymupdf.open() as doc:
                        page = doc.new_page(width=width*72/25.4, height=height*72/25.4)
                        if text:
                            page.insert_text((32, 32), "Small label", fontsize=8)
                        doc.save(path)
                    original = path.read_bytes()
                    findings = []
                    inspect(path, findings)
                    preflight = audit_pdf_text_collisions(path)
                    self.assertEqual(original, path.read_bytes())
                    if width == 183:
                        self.assertFalse(findings)
                        self.assertNotIn("print_fit", preflight)
                        continue
                    measure, = [f for f in findings if f["code"] == "pdf_oversized_beyond_nature_page"]
                    self.assertEqual(measure["severity"], "WARNING")
                    fit = measure["print_fit"]
                    self.assertEqual(fit["page_mm"], [width, height])
                    self.assertEqual(fit["comparison_box_mm"], [183, 247])
                    self.assertEqual(fit.get("fitted_body_pt"), expected)
                    if text:
                        self.assertEqual(fit["smallest_body_pt"], 8)
                        self.assertAlmostEqual(fit["scale"], expected / 8)
                        self.assertEqual(preflight["print_fit"]["scale"], fit["scale"])
                        self.assertEqual(preflight["print_fit"]["common_label_sizes"],
                                         [{"native_pt": 8, "fitted_pt": expected, "count": 1}])
                    else:
                        self.assertNotIn("smallest_body_pt", fit)
                        self.assertNotIn("print_fit", preflight)

    def test_real_crossing_and_partial_page_clip_survive_segmentation(self):
        result = self.audit([("North", 8, 80, 80, 25, "heit"),
                             ("South", 8, 82, 76, -23, "hebi"),
                             ("Partial", 8, 190, 40, 0, "helv"),
                             ("OffPage", 8, 250, 40, 0, "helv")])
        self.assertEqual(result["collision_count"], 1)
        self.assertEqual(result["clipped_count"], 1)
        self.assertEqual(result["total_labels"], 3)

    def test_neighboring_mixed_size_labels_have_separate_baselines(self):
        # MuPDF may put both spans on the first baseline. The step between
        # them is only 0.31 em, within normal superscript displacement.
        result = self.audit([("Abcde", 4, 47.9, 30.55, -84.403, "heit"),
                             ("Xyz", 5, 50.47, 40.73, -84.837, "hebi")])
        self.assertEqual(result["total_labels"], 2)
        collision, = result["all_collisions"]
        self.assertEqual((collision["label_a"], collision["label_b"]), ("Abcde", "Xyz"))

    def test_rotated_inline_super_and_subscripts_stay_with_base(self):
        advance = pymupdf.get_text_length("Base", fontsize=10)
        for angle in (0, 45, 125):
            theta = math.radians(angle)
            for offset in (-4, 3):
                with self.subTest(angle=angle, offset=offset):
                    x = 100 + advance * math.cos(theta) + offset * math.sin(theta)
                    y = 100 - advance * math.sin(theta) + offset * math.cos(theta)
                    result = self.audit([("Base", 10, 100, 100, angle, "helv"),
                                         ("XY", 7, x, y, angle, "heit")])
                    self.assertEqual(result["total_labels"], 1)
                    self.assertEqual(result["collision_count"], 0)

    def test_small_turn_without_a_baseline_step_keeps_inline_text(self):
        result = self.audit([("Foo", 10, 30, 50, 0, "helv"),
                             ("Bar", 10, 47.5, 50, .6, "heit")])
        self.assertEqual(result["total_labels"], 1)

    def test_unavailable_and_ambiguous_trace_use_raw_direction(self):
        self.assertEqual(_trace_directions(object()), {})

        class Overprint:
            def get_texttrace(self):
                return [{"dir": d, "chars": [(ord("x"), 1, (10, 7), ())]}
                        for d in ((1, 0), (0, 1))]

        line = {"spans": [{"size": 10, "chars": [{"c": "A", "origin": (0, 10)}]},
                          {"size": 7, "chars": [{"c": "x", "origin": (10, 7)}]}]}
        runs = list(_baseline_runs(line, (1, 0), _trace_directions(Overprint())))
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0][-1]["_dir"], (1, 0))

    def test_separate_paint_counts_exclude_title_pieces_overprints_and_hidden_text(self):
        with pymupdf.open() as doc:
            p = doc.new_page()
            p.insert_text((31, 35), "Title ", fontsize=11)
            offset = pymupdf.get_text_length("Title ", fontsize=11)
            p.insert_text((31+offset, 35), "Member", fontsize=11, fontname="heit")
            p.insert_text((31, 75), "Other", fontsize=7, render_mode=2)
            p.insert_text((31, 95), "Hidden", fontsize=7, render_mode=3)
            p.insert_text((31, 105), "Invisible", fontsize=7, fill_opacity=0)
            painted = []
            self.assertEqual(_trace_directions(p, painted), _trace_directions(p))
            self.assertEqual([r["text"] for r in painted], ["Other"])
