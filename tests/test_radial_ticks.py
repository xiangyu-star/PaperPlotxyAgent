"""A radial number can touch a coloured track without touching another label."""
import math
import unittest

import pymupdf as fitz

from tools.radial_ticks import radial_tick_hints


class RadialTickHintTests(unittest.TestCase):
    def draw(self, *, shift=15, cover=False, background=(.2, .6, .9), color=(0, 0, 0),
             repeated=True, all_moved=False, tangential=False):
        with fitz.open() as doc:
            page = doc.new_page(width=310, height=310)
            center = (155, 155)
            for index in range(10):
                deg = 36*index
                theta = math.radians(deg)
                x, y = math.cos(theta), -math.sin(theta)
                r = 105-(shift if index == 0 or all_moved else 0)
                origin = fitz.Point(155+r*x, 155+r*y)
                if index == 0:
                    area = fitz.Rect(origin.x-3, origin.y-11, origin.x+24, origin.y+3)
                    page.draw_rect(area, color=None, fill=background)
                    if cover:
                        page.draw_rect(area, color=None, fill=(1, 1, 1))
                text = "450" if index % 2 == 0 else "150"
                if not repeated and index == 0:
                    text = "990"
                mat = fitz.Matrix(deg + (90 if tangential else 0))
                page.insert_text(origin, text, fontsize=8, color=color, morph=(origin, mat))
            return radial_tick_hints(page, fitz, center)

    def test_checks_same_values_on_a_common_row_and_actual_painted_background(self):
        hint = self.draw()
        self.assertEqual((hint["observed"], hint["near_common_row"]), (10, 9))
        hit, = hint["examples"]
        self.assertEqual(hit["value"], "450")
        self.assertAlmostEqual(hit["inward_pt"], 15, delta=.25)
        self.assertGreater(hit["coloured_fraction"], .25)
        self.assertNotIn("blocking_defects", hint)
        self.assertNotIn("collision_count", hint)

    def test_masked_neutral_or_intentionally_consistent_rows_are_not_flagged(self):
        for change in ({"shift": 0}, {"shift": 6}, {"cover": True}, {"background": (.35, .35, .35)},
                       {"color": (.2, .3, .7)}, {"tangential": True}, {"repeated": False}, {"all_moved": True}):
            with self.subTest(change=change):
                self.assertEqual(self.draw(**change), {})

    def test_abstains_without_a_reliable_center(self):
        with fitz.open() as doc:
            page = doc.new_page()
            for center in (None, [], [1], ["bad", 2]):
                self.assertEqual(radial_tick_hints(page, fitz, center), {})
