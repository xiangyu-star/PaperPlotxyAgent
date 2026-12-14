"""Offline checks for equal-width typography evidence, independent of the critic."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import pymupdf

from tools.crop_context import equal_width_typography, source_context
from tools.visual_critic import critique_figure_pair, SCORE_FLOORS


class PdfTypographyTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.work = self.root / "work"
        self.work.mkdir()
        self.source = self.work / "paper.pdf"
        self.plot = self.root / "preview.pdf"
        self.context = {"source": self.source.name, "page": 1, "crop_pt": [50, 20, 250, 190]}

    @staticmethod
    def pdf(path, labels, width=300, rotation=0, pages=1):
        with pymupdf.open() as doc:
            for i in range(pages):
                page = doc.new_page(width=width, height=220)
                if i == pages - 1:
                    for text, size, x, y, *angle in labels:
                        page.insert_text((x, y), text, fontsize=size, rotate=angle[0] if angle else 0)
                    page.set_rotation(rotation)
            doc.save(path)

    def compare(self, **changes):
        return equal_width_typography(self.work, {**self.context, **changes}, self.plot)

    def test_measures_verified_crop_not_entire_paper_at_different_scale(self):
        self.pdf(self.source, [("Title", 10, 64, 55), ("Group", 8, 100, 114)], pages=2)
        self.pdf(self.plot, [("Title", 20, 42, 55), ("Group", 16, 120, 170)], width=400)
        ref = self.root / "ref.png"
        with pymupdf.open(self.source) as doc:
            doc[1].get_pixmap(matrix=pymupdf.Matrix(3, 3),
                              clip=pymupdf.Rect(self.context["crop_pt"])).save(ref)
        context = source_context(self.work, ref, self.root / "context.png", [(self.source, 2)])
        before = self.source.read_bytes(), self.plot.read_bytes()
        result = equal_width_typography(self.work, context, self.plot)
        self.assertEqual((result["unique_matches"], result["source_page"]), (2, 2))
        self.assertEqual(result["source_crop_pt"], self.context["crop_pt"])
        self.assertEqual(result["ratio_range"], [1, 1])
        self.assertEqual(result["median_ratio"], 1)
        self.assertEqual(before, (self.source.read_bytes(), self.plot.read_bytes()))

    def test_width_and_font_corrections_have_opposite_directions(self):
        self.pdf(self.source, [("Label", 8, 80, 60)])
        for current, ratio in [(6, .5), (12, 1), (18, 1.5)]:
            with self.subTest(current=current):
                self.pdf(self.plot, [("Label", current, 25, 55)])
                result = self.compare()
                self.assertEqual(result["median_ratio"], ratio)
                self.assertEqual(result["if_same_fonts_canvas_width_mm"], round(300 * ratio * 25.4 / 72, 2))
                self.assertEqual(result["examples"][0]["if_same_canvas_font_pt"], 12)
                self.assertNotIn("verdict", result)

    def test_evidence_reaches_review_and_receipt_without_overriding_verdict(self):
        self.pdf(self.source, [("Label", 8, 80, 60)])
        self.pdf(self.plot, [("Label", 9, 25, 55)])
        ref = self.root / "ref.png"
        generated = self.plot.with_suffix(".png")
        with pymupdf.open(self.source) as doc:
            doc[0].get_pixmap(matrix=pymupdf.Matrix(3, 3),
                              clip=pymupdf.Rect(self.context["crop_pt"])).save(ref)
        with pymupdf.open(self.plot) as doc:
            doc[0].get_pixmap(matrix=pymupdf.Matrix(2, 2)).save(generated)
        provider = Mock()
        provider.analyze_images_prompt.return_value = json.dumps({
            "verdict": "PASS", "overall_score": 92, "reference_extent": "complete",
            "dimension_scores": dict(SCORE_FLOORS), "blocking_defects": []})
        review = critique_figure_pair(provider, generated, ref, self.root / "audit",
                                      source_dir=self.work, pdf_pages=[(self.source, 1)],
                                      figure_context="PUBLISHED_GEOMETRY", published_geometry=False)
        metrics = review["metrics"]["equal_width_typography"]
        self.assertEqual(metrics["median_ratio"], .75)
        prompt = provider.analyze_images_prompt.call_args.kwargs["user_prompt"]
        self.assertIn(json.dumps(metrics, ensure_ascii=False), prompt)
        self.assertNotIn("These are calibrated published marks", prompt)
        self.assertEqual(review["convergence_status"], "PASSED")

    def test_witness_is_evidence_only_and_file_paths_stay_local(self):
        self.pdf(self.plot, [("Label", 9, 25, 55)])
        rendered = self.plot.with_suffix(".png")
        with pymupdf.open(self.plot) as doc:
            doc[0].get_pixmap(matrix=pymupdf.Matrix(2, 2)).save(rendered)
        provider = Mock()
        defect = {"category": "tracks_and_layers_hierarchy", "region": "H2"}
        provider.analyze_images_prompt.return_value = json.dumps({
            "verdict": "PASS", "overall_score": 94, "reference_extent": "complete",
            "dimension_scores": dict(SCORE_FLOORS), "blocking_defects": [defect]})
        witness = {"rows": 12, "groups": 5, "order": "asc", "rank": 2,
                   "columns": ["phase"], "counts": [{"values": [1], "count": 2}],
                   "scope": "Check row order.", "source_file": "local-only.csv", "input_file": "path-only.tsv"}
        review = critique_figure_pair(provider, rendered, rendered, self.root / "audit", table_witness=witness)
        prompt = provider.analyze_images_prompt.call_args.kwargs["user_prompt"]
        self.assertIn("Check row order.", prompt)
        self.assertNotIn("local-only", prompt)
        self.assertNotIn("path-only", prompt)
        self.assertEqual(review["table_witness"], witness)
        self.assertEqual(review["convergence_status"], "REFINING")
        self.assertEqual(review["blocking_defects"], [defect])

    def test_repeated_clipped_masked_and_rotated_labels_are_not_false_matches(self):
        common = [("Heading", 9, 55, 35), ("Repeat", 9, 80, 60), ("Twice", 9, 80, 95),
                  ("Unique", 9, 90, 120), ("Turn", 9, 100, 160), ("A.", 12, 60, 180)]
        self.pdf(self.source, common + [("Repeat", 9, 140, 60), ("Unique", 9, 90.05, 120),
                                       ("Cropped", 9, 35, 75), ("Other", 9, 5, 48)])
        self.pdf(self.plot, common[:4] + [common[-1], ("Twice", 9, 160, 95), ("Cropped", 9, 80, 75),
                                         ("Other", 9, 80, 48), ("Turn", 9, 100, 160, 90)])
        result = self.compare(crop_xyxy=[150, 60, 750, 570], white_edge_change_xyxy=[0, 0, 138, 63])
        self.assertEqual(result["unique_matches"], 1)
        self.assertEqual(result["examples"][0]["label"], "Unique")

    def test_rotated_page_matches_in_display_coordinates(self):
        self.pdf(self.source, [("Axis", 8, 85, 105, 90), ("Caption", 8, 40, 30, 90)], rotation=90)
        self.pdf(self.plot, [("Axis", 16, 90, 60), ("Caption", 8, 120, 42)], width=200)
        result = self.compare(crop_pt=[60, 60, 160, 150])
        self.assertEqual(result["median_ratio"], 1)
        self.assertEqual(result["unique_matches"], 1)

    def test_dense_plot_reports_minimum_maximum_and_named_subgroups(self):
        rows = [("Group %s" % i, 8, 55, 32 + 10 * i) for i in range(13)]
        self.pdf(self.source, rows + [("Header", 10, 55, 170), ("Note", 6, 55, 185)])
        self.pdf(self.plot, [("Group %s" % i, 7, 55, 32 + 10 * i) for i in range(13)]
                 + [("Header", 15, 55, 170), ("Note", 3, 55, 185)], width=200)
        result = self.compare()
        self.assertEqual(result["unique_matches"], 15)
        self.assertEqual(result["median_ratio"], .875)
        self.assertEqual(result["ratio_range"], [.5, 1.5])
        self.assertLessEqual(len(result["examples"]), 6)
        self.assertEqual({row["ratio"] for row in result["examples"]}, {.5, .875, 1.5})

    def test_ambiguous_or_unavailable_evidence_is_silent(self):
        self.pdf(self.source, [("Title", 10, 60, 80)])
        self.pdf(self.plot, [("Title", 10, 60, 80)])
        outside = self.root / "outside.pdf"
        outside.write_bytes(self.source.read_bytes())
        self.assertFalse(equal_width_typography(self.work, {}, self.plot))
        for changes in [{"source": "../outside.pdf"}, {"source": "other.png"}, {"page": 0}, {"page": 2},
                        {"crop_pt": [0, 0, 350, 150]}, {"crop_pt": [0, 0, 0, 42]}, {"crop_pt": None}]:
            with self.subTest(changes=changes):
                self.assertEqual(self.compare(**changes), {})
        self.pdf(self.plot, [("Title", 10, 60, 80)], pages=2)
        self.assertEqual(self.compare(), {})
        self.pdf(self.plot, [("title", 10, 60, 80)])
        self.assertEqual(self.compare(), {})
        self.plot.write_bytes(b"invalid pdf")
        self.assertEqual(self.compare(), {})
