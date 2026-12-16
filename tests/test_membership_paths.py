"""Synthetic paths distinguish signed endpoints, device resolution and paint order."""
from copy import deepcopy
import math
import unittest
from unittest.mock import Mock

from tools.membership_paths import _measure, _paint_index, _quadratic_trace


class PathTests(unittest.TestCase):
    def setUp(self):
        self.page = Mock(rotation=0)
        self.page.rect.width, self.page.rect.height = 400, 500
        self.keys = ["north", "south"]
        p = dict(show_links=True, link_opacity=.7, body_radius=.35, center_x_pt=-3, center_y_pt=4,
                 positive_colors=["#FF0000", "#00FF00"], negative_colors=["#0000FF", "#888888"],
                 link_order="reverse_rank")
        self.spec = dict(source_keys=self.keys, parameters=[dict(name=k, default=v) for k, v in p.items()])
        self.paths, self.rows = [], []
        self.page.get_cdrawings.return_value = self.paths

        def xy(angle):
            phi = math.radians(90 - angle)
            return 197 + 140 * math.cos(phi), 246 - 140 * math.sin(phi)

        for i in range(12):
            a, b = (75 + i) % 360, (359 + 14 * i) % 360
            pts = [xy(a), (204, 224), xy(b + 5), xy(b), (207, 225), xy(a + .04), xy(a)]
            self.paths.append(dict(type="f", fill=(1, 0, 0) if i % 2 == 0 else (0, 0, 1), fill_opacity=.699,
                                   items=[("l", u, v) for u, v in zip(pts, pts[1:])]))
            self.rows.append(dict(source="north", sign="1" if i % 2 == 0 else "-1", link_drawn="TRUE",
                                  source_start=str(i), source_fill_start_deg=str(a), source_fill_width_deg=".04",
                                  target_fill_start_deg=str(b), target_fill_width_deg="5", placement_rank=str(12 - i)))

    def check(self):
        return _measure(self.rows, self.spec, self.page)

    def add_curves(self, tension, aspect):
        for key, val in (("link_tension", tension), ("body_aspect", aspect)):
            self.spec["parameters"].append(dict(name=key, default=val))

        def side(start, end):
            cx, cy = 197, 246
            for i in range(81):
                t = i / 80
                # Interpolate on the chord then bend toward the center.
                k = 2 * (tension - 1) * t * (1 - t)
                x = start[0] + t * (end[0] - start[0]) + k * (start[0] + end[0] - 2 * cx)
                y = start[1] + t * (end[1] - start[1]) + k * (start[1] + end[1] - 2 * cy)
                yield round(x * 256) / 256, round((cy + (y - cy) / aspect) * 256) / 256

        for path in self.paths:
            a, _, b, c, _, d = [line[1] for line in path["items"]]
            pts = [*side(a, b), *side(c, d)]
            path["items"] = [("l", u, v) for u, v in zip(pts, pts[1:] + pts[:1])]

    def test_curve_interior_and_endpoints_have_independent_evidence(self):
        self.add_curves(.42, 1.09)
        report = self.check()
        self.assertEqual(report["curve_sides_checked"], 24)
        self.assertEqual(report["curve_sides_match_default"], 24)
        items = self.paths[4]["items"]
        x, y = items[27][1]
        items[26:28] = [("l", items[26][1], (x + 1, y)), ("l", (x + 1, y), items[27][2])]
        report = self.check()
        self.assertEqual(report["both_ends_match"], 12)
        self.assertEqual(report["curve_sides_match_default"], 23)
        # A second path has different source ends. Do not count its shape as a failure too.
        self.rows[5]["source_fill_start_deg"] = "89"
        report = self.check()
        self.assertEqual(report["both_ends_match"], 11)
        self.assertEqual(report["curve_sides_checked"], 22)
        self.assertEqual(report["curve_sides_match_default"], 21)

    def test_curve_shortcuts_and_unresolved_chords(self):
        start, end = (100., 0.), (-100., 0.)
        self.assertTrue(_quadratic_trace([start, end], start, end, (0, 0), 1., .5))
        end = (0., 100.)
        self.assertFalse(_quadratic_trace([start, end], start, end, (0, 0), 1., .5))
        self.assertTrue(_quadratic_trace([start, end], start, end, (0, 0), 1., 1.))
        tiny = (100., .5)
        self.assertIsNone(_quadratic_trace([start, tiny], start, tiny, (0, 0), 1., .5))
        self.assertNotIn("curve_sides_checked", self.check())

    def test_curve_diagnostic_skips_unrecognized_or_discontinuous_traces(self):
        self.add_curves(.5, .9)
        items = self.paths[0]["items"]
        items[10] = ("l", items[10][1], (204, 222))
        self.assertEqual(self.check()["curve_sides_checked"], 22)
        self.spec["parameters"][-2]["default"] = True
        self.assertNotIn("curve_sides_checked", self.check())

    def test_wrap_and_offsets_have_independent_link_color_alpha_and_order_counts(self):
        self.assertEqual(set(self.check().values()), {12})
        self.paths[0], self.paths[1] = self.paths[1], self.paths[0]
        self.paths[0]["fill"] = (1, 0, 0)
        self.paths[2]["fill_opacity"] = 1.
        self.rows[3]["source_fill_start_deg"] = "99"
        report = self.check()
        self.assertEqual(report["both_ends_match"], 11)
        self.assertEqual(report["paint_positions_match_default"], 10)
        self.assertEqual(report["source_color_matches_default"], 11)
        self.assertEqual(report["opacity_matches_default"], 11)
        self.assertEqual(report["unique_target_intervals"], 12)
        self.assertNotIn("north", str(report))

    def test_duplicate_path_cannot_cover_an_omitted_edge(self):
        self.paths[0] = deepcopy(self.paths[1])
        report = self.check()
        self.assertEqual(report["boundary_paths"], 12)
        self.assertEqual(report["both_ends_match"], 11)
        self.assertNotIn("paint_positions_match_default", report)
        self.paths.pop()
        self.assertEqual(self.check()["unique_target_intervals"], 10)
        self.paths.pop()
        self.assertFalse(self.check())

    def test_projected_xy_coordinates_still_require_exact_physical_endpoints(self):
        def project(v):
            return v[0], 246 + (v[1] - 246) / 1.12
        for path in self.paths:
            path["items"] = [(op, project(a), project(b)) for op, a, b in path["items"]]
        self.assertFalse(self.check())
        self.spec["parameters"].append(dict(name="body_aspect", default=1.12))
        self.assertEqual(set(self.check().values()), {12})
        self.rows[1]["source_fill_start_deg"] = "87"
        self.assertEqual(self.check()["both_ends_match"], 11)
        self.spec["parameters"][-1]["default"] = -1
        self.assertFalse(self.check())

    def test_ambiguous_or_subpixel_sources_and_alternate_devices_do_not_claim_success(self):
        self.rows[0]["source_fill_width_deg"] = ".00001"
        self.assertFalse(self.check())
        self.rows[0]["source_fill_width_deg"] = ".04"
        self.page.rotation = 180
        self.assertFalse(self.check())
        self.page.rotation = 0
        self.rows[0]["link_drawn"] = "FALSE"
        self.assertFalse(self.check())

    def test_known_paint_modes_do_not_conflate_position_with_stacking(self):
        for mode, result in [
                ("rank", list(range(11, -1, -1))), ("target", list(range(12))),
                ("source", [*range(0, 12, 2), *range(1, 12, 2)]),
                ("reverse", list(range(11, -1, -1))), ("narrow_last", None)]:
            self.assertEqual(_paint_index(self.rows, self.keys, mode), result)
        self.rows[0]["placement_rank"] = "1"
        self.assertIsNone(_paint_index(self.rows, self.keys, "rank"))
