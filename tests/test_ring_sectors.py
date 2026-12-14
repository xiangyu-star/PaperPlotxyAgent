"""Synthetic rasters for the repeated-cell detector, independent of any paper."""
import io
import json
import unittest

import numpy as np
from PIL import Image

from tools.ring_sectors import inspect_sectors


def _drawing(groups, *, axes=(178, 164), start=6, fill=(42, 99, 170),
             background=(255, 255, 255), small=1.1, large=6, irregular=False):
    """Rasterize concentric arcs using angle intervals in the unstretched plot."""
    w, h = 500, 410
    cx, cy = 210, 198
    x, y = np.meshgrid((np.arange(w) - cx) / axes[0], (np.arange(h) - cy) / axes[1])
    angle = (np.degrees(np.arctan2(x, -y)) - start) % 360
    radius = np.hypot(x, y)
    band = (radius >= .84) & (radius <= 1)
    total = sum(groups)
    cell = (360 - (total - len(groups)) * small - len(groups) * large) / total
    begin = 0
    paint = np.zeros_like(band)
    for count in groups:
        for i in range(count):
            width = cell * (1 + .65 * (-1) ** i) if irregular else cell
            paint |= (angle >= begin) & (angle < begin + width)
            begin += width + (large if i == count - 1 else small)
    rgb = np.full((h, w, 3), background, dtype=np.uint8)
    rgb[paint & band] = fill
    geometry = {"available": True, "center_pct_xy": [(cx + .5) * 100 / w, (cy + .5) * 100 / h],
                "radii_px_xy": list(axes)}
    return Image.fromarray(rgb), geometry


class RingSectorTests(unittest.TestCase):
    def test_equal_cells_with_group_gaps_and_a_stretched_canvas(self):
        groups = [11, 2, 7, 18, 4, 6]
        image, geometry = _drawing(groups, axes=(185, 155))
        result = inspect_sectors(image, geometry)
        self.assertEqual(result["estimated_cells"], sum(groups))
        self.assertEqual(result["estimated_groups"], len(groups))
        self.assertEqual(result["group_counts"], groups)
        self.assertGreaterEqual(result["confidence"], .8)
        self.assertGreaterEqual(result["evidence"]["matching_radii"], 3)
        self.assertGreaterEqual(result["evidence"]["matching_thresholds"], 2)
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_no_privileged_break_on_uniform_ring_crossing_north(self):
        image, geometry = _drawing([60], start=-2, small=1.4, large=1.4,
                                   fill=(214, 211, 148), background=(12, 13, 18))
        result = inspect_sectors(image, geometry)
        self.assertEqual(result["group_counts"], [60])
        self.assertIsNone(result["first_group_start_deg"])

    def test_group_spanning_north_is_counted_once(self):
        image, geometry = _drawing([6, 10, 12, 15], start=-21)
        result = inspect_sectors(image.convert("L"), geometry)
        self.assertEqual(result["group_counts"], [10, 12, 15, 6])

    def test_jpeg_boundary_at_north_remains_one_sequence(self):
        groups = [11, 2, 7, 18, 4, 6]
        image, geometry = _drawing(groups, start=0)
        encoded = io.BytesIO()
        image.save(encoded, format="JPEG", quality=75)
        with Image.open(encoded) as compressed:
            self.assertEqual(inspect_sectors(compressed, geometry)["group_counts"], groups)

    def test_two_different_repeated_tracks_are_ambiguous(self):
        outer, geometry = _drawing([60], axes=(180, 180), small=1.4, large=1.4)
        inner, _ = _drawing([36], axes=(131, 131), small=1.1, large=1.1)
        image = Image.fromarray(np.minimum(np.asarray(outer), np.asarray(inner)))
        result = inspect_sectors(image, geometry)
        self.assertFalse(result["available"])
        self.assertEqual(result["reason"], "competing_cell_patterns")

    def test_smooth_blank_noise_and_irregular_widths_abstain(self):
        smooth, geometry = _drawing([1], small=0, large=0)
        irregular, _ = _drawing([32], small=2, large=2, irregular=True)
        rng = np.random.default_rng(4)
        noise = Image.fromarray(rng.integers(0, 256, (410, 500, 3), dtype=np.uint8))
        blank = Image.new("RGB", smooth.size, "white")
        for image in (smooth, blank, noise, irregular):
            with self.subTest(image=image):
                result = inspect_sectors(image, geometry)
                self.assertFalse(result["available"])
                self.assertNotIn("estimated_cells", result)

    def test_missing_geometry_and_cropped_ring_abstain(self):
        image, geometry = _drawing([20])
        for bad in ({}, {"available": False}, {"available": True},
                    {**geometry, "center_pct_xy": [2, 2]},
                    {**geometry, "radii_px_xy": [1, 1]}):
            self.assertFalse(inspect_sectors(image, bad)["available"])
