"""Independent controls for projected type size, darkness, spacing and missing evidence."""
import math
import unittest

from PIL import Image, ImageDraw

from agent.revision_memory import RevisionMemory
from tools.radial_typography import compare_radial_ink


def fixture(*, count=160, size=8, ink=124, heading_ink=56, heads=3, offset=0):
    image = Image.new("RGB", (1120, 1120), "white")
    draw = ImageDraw.Draw(image)
    cx, cy = 565, 552
    rx, ry = 408, 391
    gaps = [356, 172+offset]
    fit = {"center_pct_xy": [cx*100/1120, cy*100/1120], "radii_px_xy": [rx, ry],
           "outer_edge_support": .78, "angular_allocation": {
               "break_centres_deg": gaps, "break_widths_deg": [32, 27]}}

    def strip(angle, low, high, width, gray):
        t = math.radians(angle)
        x, y = rx*math.sin(t), -ry*math.cos(t)
        r = math.hypot(x, y)
        u, v = x/r, y/r
        points = [(cx+x+u*a-v*b, cy+y+v*a+u*b) for a, b in
                  [(low, -width/2), (high, -width/2), (high, width/2), (low, width/2)]]
        draw.polygon(points, fill=(gray,)*3)

    for k in range(count):
        angle = k*360/count
        if min(abs((angle-g+180) % 360-180) for g in gaps) > 20:
            for r in (9, 30, 52):
                strip(angle, r, r+size*.72, size, ink)
    for pos in gaps:
        for k in range(heads):
            for j in range(9):
                strip(pos - 7 + k*7, 40+9*j, 43+9*j, 12, heading_ink)
    return image, fit


def compare(a, b):
    return compare_radial_ink(a[0], b[0], {"generated": a[1], "reference": b[1]})


class RadialTypeTests(unittest.TestCase):
    def test_multiple_ink_roles_follow_their_own_changes(self):
        ref = fixture()
        gen = fixture(count=182, size=10, heading_ink=112, offset=-14)
        sample = compare(gen, ref)
        heading, ordinary = sample["opening_bands"], sample["outer_gray_fragments"]
        first, other = heading["generated"], heading["reference"]
        self.assertEqual(first["traces_per_side"], [3, 3])
        self.assertAlmostEqual(first["tangential_px"], other["tangential_px"], delta=1.2)
        self.assertLess(first["darkness_density"], other["darkness_density"]*.87)
        self.assertGreater(ordinary["generated"]["tangential_px"], ordinary["reference"]["tangential_px"]*1.12)
        self.assertNotIn("verdict", sample)
        self.assertNotIn("score", sample)

    def test_text_density_is_not_the_number_of_samples_or_a_size_change(self):
        sample = compare(fixture(count=185, ink=85), fixture(count=118))
        gen, ref = (sample["outer_gray_fragments"][k] for k in ("generated", "reference"))
        self.assertGreater(gen["samples"], ref["samples"]*1.3)
        self.assertAlmostEqual(gen["tangential_px"], ref["tangential_px"], delta=.4)
        self.assertGreater(gen["mean_darkness_in_box"], ref["mean_darkness_in_box"]*1.16)

    def test_cell_pitch_separates_density_from_apparent_type_size_without_approving_either(self):
        ref, dense = fixture(count=140, size=10), fixture(count=175, size=8)
        self.assertNotIn("outer_spacing", compare(dense, ref))
        for (_, fit), count in [(ref, 140), (dense, 175)]:
            fit["angular_allocation"].update(mean_cell_pitch_deg=360/count,
                                             cells_per_side=[round(.38*count)]*2)
        result = compare(dense, ref)
        spacing = result["outer_spacing"]
        self.assertAlmostEqual(spacing["pitch_ratio"], .8, delta=.005)
        self.assertLess(spacing["height_ratio"], .9)
        self.assertAlmostEqual(spacing["height_relative_to_pitch"], 1, delta=.1)
        self.assertNotIn("verdict", result)
        self.assertNotIn("score", result)
        for bad in [float("nan"), True, 50, .25]:
            dense[1]["angular_allocation"]["mean_cell_pitch_deg"] = bad
            result = compare(dense, ref)
            self.assertNotIn("outer_spacing", result)
            self.assertIn("outer_gray_fragments", result)

    def test_abstain_on_incomplete_unmatched_or_undersampled_regions(self):
        ref = fixture()
        image, fit = ref
        partial = compare(fixture(heads=2), ref)
        self.assertNotIn("opening_bands", partial)
        self.assertIn("outer_gray_fragments", partial)
        for gen in ((image, {}), (image, {**fit, "outer_edge_support": .2}),
                    (image.resize((484, 484)), fit), (Image.new("RGB", image.size, "white"), fit)):
            self.assertFalse(compare(gen, ref))

    def test_memory_keeps_recent_equal_width_ratios_only_on_the_same_reference(self):
        mem = RevisionMemory()
        def record(key, part, index):
            mem.record(key, dict(reference_extent="complete", blocking_defects=[dict(
                       category="labels_and_typography", region="side")],
                       metrics={"ring_geometry": {"equal_width_ink": part}}), index)
        samples = {"opening_bands": {"generated": {"tangential_px": 9, "darkness_density": .25},
                                    "reference": {"tangential_px": 10, "darkness_density": .2}}}
        record("img1", samples, 1)
        self.assertIn("[0.9, 1.25]", mem.hint())
        samples["opening_bands"]["generated"]["darkness_density"] = .2
        record("img1", samples, 2)
        self.assertIn("[0.9, 1.25]→[0.9, 1.0]", mem.hint())
        record("img2", samples, 3)
        self.assertNotIn("1.25", mem.hint())
        samples["opening_bands"]["reference"]["tangential_px"] = 0
        record("img2", samples, 4)
        self.assertNotIn("ink_ratios", mem.snapshot()[-1])
