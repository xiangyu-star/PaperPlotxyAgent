"""Synthetic angular strips exercise order, wrap, offsets, and abstention."""
import unittest

import numpy as np
from PIL import Image

from tools.arc_swatches import opening_swatches


class OpeningColorTests(unittest.TestCase):
    def ring(self, *, duplicate=False, blank=False, single=False):
        fit = {"center_pct_xy": [49, 51], "radii_px_xy": [290, 245],
               "angular_allocation": {"break_centres_deg": [355, 163], "break_widths_deg": [32, 26]}}
        yy, xx = np.mgrid[0:640, 0:720]
        u = (xx + .5 - .49*720) / 290
        v = (yy + .5 - .51*640) / 245
        rad = np.hypot(u, v)
        angle = np.degrees(np.arctan2(u, -v))
        colors = [[(201, 48, 21), (230, 146, 45), (139, 34, 81)],
                  [(25, 95, 185), (53, 201, 174)]]
        image = np.full((640, 720, 3), 255, dtype=np.uint8)
        for center, span, palette in zip([355,163], [32,26], colors):
            delta = ((angle-center+180) % 360 - 180) / span + .5
            if blank and center == 163:
                continue
            if single:
                palette = palette[:1]
            band = (rad > .88) & (rad < .916)
            if duplicate:
                band |= (rad > .76) & (rad < .796)
            for i, rgb in enumerate(palette):
                image[band & (delta*len(palette) >= i+.025) & (delta*len(palette) < i+.975)] = rgb
        return Image.fromarray(image), fit

    def test_samples_local_fills_clockwise_through_zero_on_an_offset_ellipse(self):
        im, fit = self.ring()
        values = opening_swatches(im, fit)
        self.assertEqual(values, [
            {"center_deg": 355, "clockwise_swatches": ["#C93015", "#E6922D", "#8B2251"]},
            {"center_deg": 163, "clockwise_swatches": ["#195FB9", "#35C9AE"]}])
        self.assertEqual(opening_swatches(im.convert("RGBA"), fit), values)
        self.assertNotIn("verdict", str(values))

    def test_abstain_on_ambiguous_missing_or_unmeasurable_bands(self):
        for kw in (dict(duplicate=True), dict(blank=True), dict(single=True)):
            self.assertFalse(opening_swatches(*self.ring(**kw)))
        im, fit = self.ring()
        self.assertFalse(opening_swatches(im, {}))
        self.assertFalse(opening_swatches(im.resize((240,210)), fit))
        for key,value in [("radii_px_xy", [70,60]), ("center_pct_xy", [5, 0]),
                          ("angular_allocation", {"break_centres_deg":[0,20], "break_widths_deg":[15, 18]})]:
            self.assertFalse(opening_swatches(im, {**fit, key:value}))
