import unittest
from pathlib import Path
import tempfile

import pymupdf

from tools.pdf_text_audit import suggest_text_move, _sat_overlap_depth, audit_pdf_text_collisions


def box(x, y, w=5, h=5, vertical=False):
    return dict(bbox=(x, y, x+w, y+h), font_size=6, text="example",
                dir=(0, 1) if vertical else (1, 0),
                corners=[(x, y), (x+w, y), (x+w, y+h), (x, y+h)])


class LabelMoves(unittest.TestCase):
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
