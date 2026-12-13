"""Offline tests for bounded measurements of PDF strokes in a selected panel."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pymupdf

from tools.published_panel import measure_panel


class PublishedStrokeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.source = self.work / "paper.pdf"
        self.doc = pymupdf.open()
        self.addCleanup(self.doc.close)
        self.page = self.doc.new_page(width=200, height=150)

    def measure(self, clip=(20, 20, 100, 100)):
        if not self.source.exists():
            self.doc.save(self.source)
        info, _ = measure_panel(self.work, self.source, clip=clip)
        self.assertEqual(json.loads((self.work / info["manifest"]).read_text(encoding="utf-8")),
                         {key: value for key, value in info.items() if key not in {"ok", "manifest"}})
        return info

    def rows(self, info, table):
        with (self.work / info[table]["path"]).open(encoding="utf-8") as stream:
            return list(csv.DictReader(stream, delimiter="\t"))

    @staticmethod
    def coords(row):
        return tuple(float(row[key]) for key in ("start_x_pt", "start_y_pt", "end_x_pt", "end_y_pt"))

    def test_opposite_diagonals_share_bounds_but_not_endpoints_or_direction(self):
        self.page.draw_line((10, 10), (110, 110), stroke_opacity=.35)
        self.page.draw_line((110, 10), (10, 110))
        self.page.set_rotation(90)
        info = self.measure()
        marks = self.rows(info, "vector_marks")
        self.assertEqual(list(marks[0]), ["drawing_index", "left", "top", "right", "bottom", "stroke", "fill",
                                          "width_pt", "segments"])
        self.assertEqual([tuple(row[key] for key in ("left", "top", "right", "bottom")) for row in marks],
                         [("10.0", "10.0", "110.0", "110.0")] * 2)
        first, second = self.rows(info, "line_segments")
        self.assertEqual(self.coords(first), (20, 20, 100, 100))
        self.assertEqual(self.coords(second), (100, 20, 20, 100))
        self.assertAlmostEqual(float(first["direction_x"]), 2**-.5)
        self.assertAlmostEqual(float(second["direction_x"]), -(2**-.5))
        self.assertAlmostEqual(float(second["direction_y"]), 2**-.5)
        self.assertAlmostEqual(float(first["stroke_opacity"]), .35)
        self.assertEqual((first["start_clipped"], first["end_clipped"]), ("1", "1"))

    def test_horizontal_vertical_and_only_part_of_a_multiline_path(self):
        self.page.draw_polyline([(150, 40), (50, 40), (50, 110), (140, 120)])
        self.page.draw_line((0, 31), (31, 0))  # Bounds overlap the clip but the stroke misses it.
        self.page.draw_line((0, 40), (40, 0))  # Corner touch.
        self.page.draw_line((31, 31), (31, 31))
        self.page.draw_line((22, 22), (45, 58), stroke_opacity=0)
        self.page.draw_line((20, 70), (100, 70))
        info = self.measure()
        lines = self.rows(info, "line_segments")
        self.assertEqual([self.coords(row) for row in lines], [(100, 40, 50, 40), (50, 40, 50, 100), (20, 70, 100, 70)])
        self.assertEqual([(row["start_clipped"], row["end_clipped"]) for row in lines],
                         [("1", "0"), ("0", "1"), ("0", "0")])
        self.assertEqual(lines[0]["drawing_index"], lines[1]["drawing_index"])
        self.assertEqual(self.rows(info, "path_types")[0]["kind"], "multiple_lines")

    def test_no_rectangle_diagonals_curve_chords_or_fill_only_segments(self):
        self.page.draw_rect((25, 25, 45, 45))
        self.page.draw_oval((60, 60, 90, 90), color=None, fill=(1, 0, 0), fill_opacity=.6)
        self.page.draw_polyline([(40, 75), (40, 80), (70, 75)], color=None, fill=(0, 1, 0))
        info = self.measure()
        kinds = self.rows(info, "path_types")
        self.assertEqual([row["kind"] for row in kinds[:2]], ["rectangle", "curve"])
        self.assertAlmostEqual(float(kinds[1]["fill_opacity"]), .6)
        self.assertNotIn("line_segments", info)

    def test_mixed_path_measures_only_the_straight_section(self):
        shape = self.page.new_shape()
        shape.draw_line((10, 30), (48, 30))
        shape.draw_bezier((48, 30), (55, 75), (82, 40), (90, 55))
        shape.finish(closePath=False)
        shape.commit()
        info = self.measure()
        self.assertEqual(self.rows(info, "path_types")[0]["kind"], "mixed")
        self.assertEqual([self.coords(row) for row in self.rows(info, "line_segments")], [(20, 30, 48, 30)])

    def test_nested_pdf_clips_and_mask_do_not_leak_beyond_their_scope(self):
        for y in (30, 40, 50):
            self.page.draw_line((10, y), (120, y))
        nested, triangle, _ = self.page.get_contents()
        for xref, mask in ((nested, b"40 70 35 60 re W n 25 70 35 60 re W n"),
                           (triangle, b"20 50 m 80 50 l 80 135 l h W n")):
            self.doc.update_stream(xref, b"q " + mask + b"\n" + self.doc.xref_stream(xref) + b"\nQ")
        info = self.measure()
        lines = self.rows(info, "line_segments")
        self.assertEqual([self.coords(row) for row in lines], [(40, 30, 60, 30), (20, 50, 100, 50)])
        self.assertEqual([row["drawing_index"] for row in lines], ["0", "2"])
        self.assertEqual(info["stroke_measurement"]["skipped_masked_paths"], 1)
        self.assertEqual(info["vector_marks"]["rows"], 3)

    def test_no_full_page_endpoint_dump_and_truncation_is_explicit(self):
        for y in (30, 40, 50):
            self.page.draw_line((10, y), (120, y))
        for clip in (None, [0, 0, 200, 150]):
            info = self.measure(clip)
            self.assertNotIn("line_segments", info)
            self.assertNotIn("path_types", info)
            self.assertEqual(info["vector_marks"]["rows"], 3)
        with patch("tools.published_panel._DETAIL_LIMIT", 2):
            info = self.measure()
            self.assertEqual(info["stroke_measurement"]["truncated"], ["path_types", "line_segments"])
            self.assertEqual(len(self.rows(info, "line_segments")), 2)
            self.assertEqual(len(self.rows(info, "path_types")), 2)
            exact = self.measure([20, 20, 100, 45])
            self.assertEqual(exact["stroke_measurement"]["truncated"], [])


if __name__ == "__main__":
    unittest.main()
