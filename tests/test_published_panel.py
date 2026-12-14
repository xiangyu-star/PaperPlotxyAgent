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

    def _form(self, resources, stream):
        xref = self.doc.get_new_xref()
        self.doc.update_object(xref, (
            "<< /Type /XObject /Subtype /Form /BBox [0 0 200 150] "
            "/Group << /S /Transparency /I true /CS /DeviceRGB >> /Resources " + resources + " >>"))
        self.doc.update_stream(xref, stream)
        return xref

    def _paint(self, resources, stream):
        self.page.draw_line((1, 1), (2, 2))
        self.doc.xref_set_key(self.page.xref, "Resources", resources)
        self.doc.update_stream(self.page.get_contents()[0], stream)

    def test_nested_group_opacity_survives_clips_without_changing_local_alpha(self):
        inner = self._form("<< >>", b"0 G 3 w 10 120 m 120 120 l S 0 g 32 110 20 2 re f")
        outer = self._form(
            f"<< /XObject << /Inner {inner} 0 R >> /ExtGState << /Half << /ca .5 /CA .5 /BM /Multiply >> >> >>",
            b"q 40 60 30 70 re W n /Half gs /Inner Do Q 0 G 3 w 10 100 m 120 100 l S")
        self._paint(
            f"<< /XObject << /Outer {outer} 0 R >> /ExtGState << /Fade << /ca .4 /CA .4 >> >> >>",
            b"q /Fade gs /Outer Do Q 0 G 3 w 10 90 m 120 90 l S")
        info = self.measure()
        # Some MuPDF versions report an additional unit-opacity group for the page.
        context = [row for row in self.rows(info, "path_groups")
                   if any(a != 1 for a in json.loads(row["group_opacities"]))]
        self.assertEqual([row["drawing_index"] for row in context], ["0", "1", "2"])
        for row in context[:2]:
            self.assertEqual([round(a, 2) for a in json.loads(row["group_opacities"])[-2:]], [.4, .5])
            self.assertEqual(json.loads(row["blend_modes"])[-2:], ["Normal", "Multiply"])
            self.assertEqual(json.loads(row["isolated"])[-2:], [True, True])
            self.assertEqual(json.loads(row["knockout"])[-2:], [False, False])
        self.assertEqual([round(a, 2) for a in json.loads(context[2]["group_opacities"]) if a != 1], [.4])
        kinds = self.rows(info, "path_types")
        self.assertEqual(list(kinds[0]), ["drawing_index", "kind", "stroke_opacity", "fill_opacity"])
        self.assertEqual(float(kinds[1]["fill_opacity"]), 1)
        lines = self.rows(info, "line_segments")
        self.assertTrue(all(float(row["stroke_opacity"]) == 1 for row in lines))
        self.assertEqual([self.coords(row) for row in lines],
                         [(40, 30, 70, 30), (20, 50, 100, 50), (20, 60, 100, 60)])
        with pymupdf.open(self.source) as doc:
            pix = doc[0].get_pixmap()
            # The same opaque black stroke is paler inside the nested groups.
            self.assertGreater(pix.pixel(60, 30)[0], pix.pixel(60, 50)[0])
            self.assertGreater(pix.pixel(60, 50)[0], pix.pixel(60, 60)[0])
        self.assertIn("composited group", info["stroke_measurement"]["note"])
        self.assertNotIn("path_groups", self.measure(clip=None))

    def test_sibling_groups_hidden_paths_and_limit(self):
        mark = self._form("<< >>", b"0 G 3 w 10 120 m 120 120 l S")
        self._paint(
            f"<< /XObject << /Mark {mark} 0 R >> /ExtGState << /Hide << /ca 0 /CA 0 >> "
            "/Light << /ca .4 /CA .4 >> /Dark << /ca .8 /CA .8 >> >> >>",
            b"q /Hide gs /Mark Do Q q /Light gs 1 0 0 1 0 -10 cm /Mark Do Q "
            b"q /Dark gs 1 0 0 1 0 -20 cm /Mark Do Q 0 G 3 w 10 90 m 120 90 l S")
        info = self.measure()
        groups = self.rows(info, "path_groups")
        alphas = [[round(a, 2) for a in json.loads(row["group_opacities"]) if a != 1] for row in groups]
        self.assertEqual([chain for chain in alphas if chain], [[.4], [.8]])
        self.assertEqual([self.coords(row)[1] for row in self.rows(info, "line_segments")], [40, 50, 60])
        with patch("tools.published_panel._DETAIL_LIMIT", 1):
            info = self.measure()
            self.assertEqual(self.rows(info, "path_groups"), groups[:1])
            self.assertIn("path_groups", info["stroke_measurement"]["truncated"])
            exact = self.measure([20, 35, 100, 45])
            self.assertNotIn("path_groups", exact["stroke_measurement"]["truncated"])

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
