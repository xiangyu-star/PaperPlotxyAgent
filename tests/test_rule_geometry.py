import json
import unittest

import numpy as np

from tools.rule_geometry import rule_geometry


class RuleGeometryTests(unittest.TestCase):
    def setUp(self):
        self.rgb = np.full((180, 320, 3), 255, dtype=np.float32)

    def test_antialiased_axes_and_tick_intersections_have_one_centerline_each(self):
        self.rgb[116:119, 40:243] = np.array([185, 55, 170])[:, None, None]
        self.rgb[23:118, 39:42] = np.array([178, 45, 190])[None, :, None]
        for x in (77, 125, 184):
            self.rgb[117:123, x:x + 2] = 30
        self.rgb[117, 101] = 255
        result = rule_geometry(self.rgb)
        self.assertEqual(result["horizontal_y_x0_x1"], [[117, 39, 242]])
        self.assertEqual(result["vertical_x_y0_y1"], [[40, 23, 118]])
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_fills_colored_strokes_and_short_dashes_are_not_rules(self):
        self.rgb[10:55, 35:240] = 45
        self.rgb[55:150, 140:180] = 0
        self.rgb[70:72, 40:260] = [120, 54, 48]
        self.rgb[90, 40:265] = 224
        for x in range(20, 290, 12):
            self.rgb[160, x:x + 8] = 40
        self.assertFalse(any(rule_geometry(self.rgb).values()))

    def test_nearby_panels_have_distinct_endpoints_and_a_shortening_is_measurable(self):
        self.rgb[95, 13:125] = 75
        self.rgb[95, 132:280] = 76
        result = rule_geometry(self.rgb)["horizontal_y_x0_x1"]
        self.assertEqual(result, [[95, 13, 124], [95, 132, 279]])
        self.rgb[95, 93:125] = 255
        shorter = rule_geometry(self.rgb)["horizontal_y_x0_x1"]
        self.assertEqual(result[0][2] - shorter[0][2], 32)
        self.assertEqual(result[1], shorter[1])

    def test_only_eight_longest_per_direction_are_retained(self):
        for i in range(10):
            self.rgb[10 * i, 0:70 + i] = 40
            self.rgb[:90 + i, 130 + 10 * i] = 70
        result = rule_geometry(self.rgb)
        self.assertEqual(result["horizontal_y_x0_x1"], [[i * 10, 0, 69 + i] for i in range(2, 10)])
        self.assertEqual(result["vertical_x_y0_y1"], [[130 + i * 10, 0, 89 + i] for i in range(2, 10)])
