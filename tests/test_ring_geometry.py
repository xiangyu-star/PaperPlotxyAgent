import json
import unittest

import numpy as np
from PIL import Image, ImageDraw

from tools.ring_geometry import inspect_ring


class RingGeometryTests(unittest.TestCase):
    def test_off_center_ellipse_in_native_units_and_no_in_place_resize(self):
        image = Image.new("RGB", (1600, 1200), "white")
        draw = ImageDraw.Draw(image)
        draw.ellipse((160, 200, 1120, 1000), outline="#3a2694", width=30)
        draw.ellipse((280, 300, 1000, 900), outline="black", width=10)
        draw.text((1400, 75), "Legend", fill="black")
        result = inspect_ring(image)
        self.assertTrue(result["available"])
        self.assertEqual(image.size, (1600, 1200))
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        np.testing.assert_allclose(result["center_pct_xy"], [40, 50], atol=.4)
        np.testing.assert_allclose(result["center_offset_pct_xy"], [-10, 0], atol=.4)
        np.testing.assert_allclose(result["radii_px_xy"], [480, 400], atol=6)
        self.assertAlmostEqual(result["radius_px"], (480 * 400) ** .5, delta=6)
        self.assertAlmostEqual(result["radius_pct_short_side"], 36.51, delta=.6)
        self.assertEqual(result["outer_band_gaps"], [])
        self.assertEqual(result["color_bands"], [])

    def test_transparent_ink_and_gap_wrapping_around_north(self):
        image = Image.new("RGBA", (320, 300), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        for start in (-75, 105):
            draw.arc((40, 30, 280, 270), start, start + 150, fill="#af4287", width=8)
        result = inspect_ring(image)
        self.assertEqual(result["gap_signal"], "chromatic")
        gaps = result["outer_band_gaps"]
        self.assertEqual(len(gaps), 2)
        for angle in (0, 180):
            distance = min(abs((g["center_deg"] - angle + 180) % 360 - 180) for g in gaps)
            self.assertLess(distance, 2)
        for gap in gaps:
            self.assertAlmostEqual(gap["width_deg"], 30, delta=3)

    def test_monochrome_gaps_on_dark_background(self):
        image = Image.new("L", (320, 300), 10)
        draw = ImageDraw.Draw(image)
        for start in (12, 192):
            draw.arc((40, 30, 280, 270), start, start + 156, fill=224, width=9)
        result = inspect_ring(image)
        self.assertEqual(result["gap_signal"], "contrast")
        angles = sorted(g["center_deg"] for g in result["outer_band_gaps"])
        np.testing.assert_allclose(angles, [90, 270], atol=2)
        self.assertEqual(result["color_bands"], [])

    def test_colored_canvas_does_not_count_as_a_color_band(self):
        image = Image.new("RGB", (300, 300), "#d5a04b")
        ImageDraw.Draw(image).arc((30, 30, 270, 270), 20, 340, fill="#223382", width=10)
        result = inspect_ring(image)
        self.assertEqual(len(result["outer_band_gaps"]), 1)
        self.assertAlmostEqual(result["outer_band_gaps"][0]["center_deg"], 90, delta=2)
        self.assertAlmostEqual(result["outer_band_gaps"][0]["width_deg"], 40, delta=3)
        self.assertEqual(result["color_bands"], [])

    def test_bearings_follow_observed_colors_as_the_ring_rotates(self):
        image = Image.new("RGB", (320, 320), "white")
        draw = ImageDraw.Draw(image)
        draw.arc((40, 40, 280, 280), -90, 90, fill="#854aba", width=12)
        draw.arc((40, 40, 280, 280), 90, 270, fill="#0ca94b", width=12)
        for frame, angle in ((image, 90), (image.transpose(Image.Transpose.ROTATE_270), 180)):
            result = inspect_ring(frame)
            self.assertFalse(result["outer_band_gaps"])
            self.assertEqual(len(result["color_bands"]), 2)
            band = max(result["color_bands"], key=lambda b: b["mean_rgb"][2])
            self.assertAlmostEqual(band["center_deg"], angle, delta=2)
            self.assertAlmostEqual(band["coverage_deg"], 180, delta=3)

    def test_no_measurement_on_empty_unrelated_or_solid_shapes(self):
        blank = Image.new("RGB", (240, 220), "white")
        disk, square, bars = (blank.copy() for _ in range(3))
        ImageDraw.Draw(disk).ellipse((30, 20, 210, 200), fill="red")
        ImageDraw.Draw(square).rectangle((30, 20, 210, 200), outline="black", width=7)
        for y in range(0, 220, 11):
            ImageDraw.Draw(bars).rectangle((15, y, y + 20, y + 5), fill="#487263")
        noise = Image.fromarray(np.random.default_rng(7).integers(0, 256, (220, 240), dtype=np.uint8))
        for image in (blank, blank.resize((15, 15)), disk, square, bars, noise):
            with self.subTest(size=image.size, mode=image.mode):
                result = inspect_ring(image)
                self.assertFalse(result["available"])
                self.assertIsNone(result["radius_px"])
                self.assertIsNone(result["center_pct_xy"])
                self.assertEqual(json.loads(json.dumps(result)), result)
