import unittest
from pathlib import Path
import tempfile

import pymupdf

from tools.pdf_text_audit import (
    _baseline_runs, _sat_overlap_depth, audit_pdf_text_collisions, suggest_text_move,
)


def box(x, y, w=5, h=5, vertical=False):
    return dict(bbox=(x, y, x+w, y+h), font_size=6, text="example",
                dir=(0, 1) if vertical else (1, 0),
                corners=[(x, y), (x+w, y), (x+w, y+h), (x, y+h)])


class LabelMoves(unittest.TestCase):
    def test_split_rotated_ticks_and_staggered_headers_but_keep_inline_subscripts(self):
        def span(text, x, y, size=10):
            return {"size": size, "chars": [{"c": c, "origin": (x, y)} for c in text]}

        def runs(spans, direction):
            return ["".join(ch["c"] for ch in run)
                    for run in _baseline_runs({"spans": spans}, direction)]

        ticks = span("0", 7, 20)
        ticks["chars"].extend(span("2.5", 14, 20)["chars"])
        self.assertEqual(runs([ticks], (0, -1)), ["0", "2.5"])
        headers = [span("Unit", 1, 20), span("Label", 22, 16)]
        self.assertEqual(runs(headers, (1, 0)), ["Unit", "Label"])
        inline = [span("Log", 0, 10), span("2", 15, 13, 7),
                  span("fold", 19, 10), span("x", 39, 7, 7), span("0", 42, 4)]
        self.assertEqual(runs(inline, (1, 0)), ["Log2foldx", "0"])

    def test_tick_next_to_heading_does_not_inherit_the_heading_height(self):
        def read(space=True, gap=5, size=11, text="250"):
            parts = [
                {"size": 7., "chars": [{"c": c, "origin": (40, 50 + i * 4)} for i, c in enumerate(text)]},
                {"size": size, "chars": [{"c": " ", "origin": (40, 62), "synthetic": space}]},
                {"size": size, "chars": [{"c": c, "origin": (40, 62 + gap + i * 6)} for i, c in enumerate("Signal")]},
                {"size": 6., "chars": [{"c": "+", "origin": (43, 98 + gap)}]},
            ]
            return ["".join(c["c"] for c in run) for run in _baseline_runs({"spans": parts}, (0, 1))]
        self.assertEqual(read(), ["250", "Signal+"])
        self.assertEqual(read(space=False), ["250 Signal+"])
        self.assertEqual(read(gap=2), ["250 Signal+"])
        self.assertEqual(read(size=7), ["250 Signal+"])
        self.assertEqual(read(text="Log"), ["Log Signal+"])

    def test_adjacent_vertical_scale_and_title_remain_distinct_on_pdf(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "vertical.pdf"
            for other_x, expected in ((54, 0), (58, 1)):
                with self.subTest(other_x=other_x), pymupdf.open() as doc:
                    page = doc.new_page(width=160, height=180)
                    page.insert_text((60, 30), "250", fontsize=7, rotate=270)
                    end = 30 + pymupdf.get_text_length("250", fontsize=7)
                    page.insert_text((60, end + 5), "Signal", fontsize=11, rotate=270)
                    page.insert_text((other_x, 31), "0", fontsize=7, rotate=270)
                    doc.save(path)
                    result = audit_pdf_text_collisions(path)
                    self.assertEqual(result["total_labels"], 3)
                    self.assertEqual(result["collision_count"], expected)

    @unittest.skipUnless(hasattr(pymupdf, "TEXT_ACCURATE_BBOXES"), "requires glyph bounds")
    def test_distant_descender_does_not_raise_a_false_collision(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "offset.pdf"
            for y, collisions in [(33.1, 0), (30, 1)]:
                with pymupdf.open() as doc:
                    page = doc.new_page(width=150, height=100)
                    page.insert_text((20, 25), "Glyphs", fontsize=10)
                    page.insert_text((46, y), "Heading", fontsize=10)
                    doc.save(path)
                result = audit_pdf_text_collisions(path)
                self.assertEqual(result["total_labels"], 2)
                self.assertEqual(result["collision_count"], collisions)

    def test_shared_anchors_rank_repeated_titles_by_location_and_actual_conflicts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "crossing.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page(width=220, height=120)
                for x, rows in [(73, [35, 45]), (173, [35, 45, 55])]:
                    for y in rows:
                        page.insert_text((x - 10, y), "XX", fontsize=8)
                    page.insert_text((x, 60), "ABCDEFG", fontsize=10, rotate=90)
                doc.save(path)
            result = audit_pdf_text_collisions(path)
            self.assertEqual(result["collision_count"], 5)
            first, second = result["shared_anchors"]
            self.assertEqual([first["collision_count"], second["collision_count"]], [3, 2])
            self.assertEqual(first["label"], second["label"])
            self.assertAlmostEqual(first["anchor_pt"][0] - second["anchor_pt"][0], 100)
            self.assertAlmostEqual(first["page_clearance_pt"]["right"], 46.8, places=1)
            self.assertEqual(result["candidate_moves"][0]["anchor_pt"], first["anchor_pt"])

    def test_glyph_crossing_inside_box_tolerance_excludes_bearings_and_full_bleed_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "edge.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page(width=100, height=100)
                for text, y in (("Y", 25), ("I", 50), ("M", 75)):
                    width = pymupdf.get_text_length(text, fontsize=10)
                    page.insert_text((100 - width + .33, y), text, fontsize=10)
                page.draw_line((99.8, 0), (99.8, 100), width=2)
                doc.save(path)
            result = audit_pdf_text_collisions(path)
            self.assertEqual(result["total_labels"], 3)
            self.assertEqual(result["clipped_count"], 1)
            crossing, = result["clipped_labels"]
            self.assertEqual((crossing["text"], crossing["edge"]), ("Y", "right"))
            self.assertGreater(crossing["ink_beyond_pt"], .1)
            self.assertLess(crossing["ink_beyond_pt"], .5)

    def test_equal_repairs_prefer_visible_clearance_without_creating_a_blocker(self):
        from tools.pdf_text_audit import compare_label_layouts

        with tempfile.TemporaryDirectory() as folder:
            def draw(y):
                pdf = Path(folder) / f"{y}.pdf"
                with pymupdf.open() as doc:
                    page = doc.new_page(width=150, height=100)
                    page.insert_text((10, y), "HHH", fontsize=10)
                    # A border touches every edge. Only live text should count.
                    page.draw_rect(page.rect, width=3)
                    doc.save(pdf)
                return pdf

            base, tight, almost, good, farther = [draw(y) for y in (101, 99.9, 99.66, 98, 94)]
            variants = [tight, almost, good, farther]
            result = compare_label_layouts(base, variants)
            self.assertEqual(result["baseline_clipped"], 1)
            self.assertEqual(result["best_index"], 2)
            self.assertEqual([r["clipped"] for r in result["results"]], [0] * 4)
            for row, margin in zip(result["results"], [.1, .34]):
                self.assertAlmostEqual(row["near_edge_ink_pt"]["bottom"], margin, delta=.04)
            self.assertNotIn("near_edge_ink_pt", result["results"][2])
            self.assertEqual(compare_label_layouts(base, [good, tight])["best_index"], 0)
            self.assertEqual(compare_label_layouts(base, [tight, almost])["best_index"], 1)
            self.assertIsNone(compare_label_layouts(tight, [good])["best_index"])

    def test_rotated_text_clearance_is_measured_at_the_ink_edge(self):
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / "rotated.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page(width=180, height=120)
                page.insert_text((179.85, 90), "HHH", fontsize=10, rotate=90)
                page.insert_text((.20, 50), "HHH", fontsize=10, rotate=270)
                page.insert_text((55, .25), "HHH", fontsize=10, rotate=180)
                doc.save(pdf)
            result = audit_pdf_text_collisions(pdf)
            self.assertEqual(result["clipped_count"], 0)
            near = result["near_edge_ink_pt"]
            self.assertEqual(set(near), {"top", "right", "left"})
            for edge, value in (("top", .25), ("right", .15), ("left", .2)):
                self.assertAlmostEqual(near[edge], value, delta=.04)

    def test_exported_font_sizes_are_measured_from_pdf_labels(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "text.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page(width=150, height=150)
                for row, size in enumerate([6, 4.2, 6]):
                    page.insert_text((20, 20 + row * 30), "label", fontsize=size)
                doc.save(path)
            result = audit_pdf_text_collisions(path)
            self.assertEqual(result["label_sizes_pt"], [{"pt": 4.2, "count": 1}, {"pt": 6.0, "count": 2}])

    def test_straight_leader_intrusions_are_advisory(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "labels.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page(width=200, height=200)
                page.insert_text((20, 30), "Leader", fontsize=12)
                page.insert_text((20, 70), "Other", fontsize=12)
                page.draw_bezier((15, 15), (25, 20), (35, 25), (45, 30), width=0.5)
                page.draw_line((15, 78), (120, 78), width=0.5)
                doc.save(path)
            result = audit_pdf_text_collisions(path)
            self.assertEqual([row["text"] for row in result["stroke_label_hints"]], ["Leader"])
            self.assertEqual(result["collision_count"], 0)
            self.assertEqual(result["clipped_count"], 0)

    def test_respects_neighbors_and_edges(self):
        label = box(4, 1, vertical=True)
        others = [box(0, 1), box(9, 1)]
        move = suggest_text_move(label, [label, *others], 16, 20)
        self.assertGreater(move["dy_pt"], 5)
        shifted = [(x+move["dx_pt"], y+move["dy_pt"]) for x, y in label["corners"]]
        self.assertTrue(all(_sat_overlap_depth(shifted, b["corners"]) <= 0 for b in others))
        self.assertEqual(label["bbox"], (4, 1, 9, 6))

    def test_clipping_and_impossible_layout(self):
        label = box(-1, 3)
        self.assertGreater(suggest_text_move(label, [label], 20, 20)["dx_pt"], 1)
        self.assertIsNone(suggest_text_move(label, [label], 4, 4))
