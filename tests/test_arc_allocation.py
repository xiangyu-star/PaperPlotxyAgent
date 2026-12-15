"""Two large openings in an elliptical ring with repeated cells."""
import unittest

import numpy as np

from tools.ring_sectors import allocation_profile


AXES = (181, 146)


def cells(*, start=13., shift=0., openings=(28., 22.)):
    groups = [8, 6, 3, 4, 2, 7, 3, 8, 9]
    small, large = .37, 2.3
    span = 360 - sum(openings) - (sum(groups) - len(groups)) * small - (len(groups) - 2) * large
    rows = []
    angle = start - openings[0] / 2

    def bearing(degrees):
        x = np.radians(degrees)
        return float(np.degrees(np.arctan2(AXES[0] * np.sin(x), AXES[1] * np.cos(x))) % 360)

    for i, n in enumerate(groups):
        angle += {0: openings[0], 4: openings[1]}.get(i, large)
        width = span / sum(groups) + (shift / 21 if i < 4 else -shift / 29)
        for k in range(n):
            if k:
                angle += small
            rows.append(dict(start_deg=bearing(angle), end_deg=bearing(angle + width), group_index=i))
            angle += width
    return {"positions": rows, "confidence": .95}


class ArcAllocationTests(unittest.TestCase):
    def test_recovers_cell_and_group_terms_independent_of_rotation_and_seam(self):
        for start in (13, -7, 40):
            with self.subTest(start=start):
                data = cells(start=start)
                rows = data["positions"]
                data["positions"] = rows[11:] + rows[:11]
                r = allocation_profile(data, AXES)
                self.assertEqual(r["cells_per_side"], [21, 29])
                self.assertEqual(r["groups_per_side"], [4, 5])
                self.assertEqual(r["break_centres_deg"][0], start % 360)
                self.assertAlmostEqual(r["group_gap_term_deg"], -.965, delta=.01)
                self.assertEqual(r["break_widths_deg"], [28., 22.])
                self.assertEqual(r["median_inner_gap_deg"], .37)
                self.assertEqual(r["median_group_gap_deg"], 2.3)
                self.assertAlmostEqual(r["mean_cell_pitch_deg"], r["median_cell_width_deg"] + .37)
                self.assertEqual(r["residual_deg"], 0)
                self.assertEqual(r["equal_pitch_prediction_deg"], r["observed_offset_from_opposite_deg"])

    def test_same_centres_and_counts_do_not_establish_individual_widths(self):
        first = allocation_profile(cells(start=-3, openings=(28., 22.)), AXES)
        other = allocation_profile(cells(start=-3, openings=(12., 38.)), AXES)
        for key in ("residual_deg", "cells_per_side", "groups_per_side", "break_centres_deg",
                    "mean_cell_pitch_deg", "median_cell_width_deg"):
            self.assertEqual(first[key], other[key])
        self.assertEqual(first["break_widths_deg"], [28., 22.])
        self.assertEqual(other["break_widths_deg"], [12., 38.])

    def test_unequal_cell_angles_are_not_explained_by_counts(self):
        a = allocation_profile(cells(), AXES)
        b = allocation_profile(cells(shift=8), AXES)
        self.assertEqual(a["equal_pitch_prediction_deg"], b["equal_pitch_prediction_deg"])
        self.assertEqual(b["residual_deg"], 8)

    def test_abstains_when_breaks_or_measurements_are_unreliable(self):
        zero = cells()
        zero["positions"][1]["end_deg"] = zero["positions"][1]["start_deg"]
        for data in ({}, dict(cells(), confidence=.35), zero, cells(openings=(2.3, 2.3)),
                     cells(openings=(28., 2.3)), dict(positions=[], confidence=1.)):
            self.assertEqual(allocation_profile(data, AXES), {})
