"""Keep membership, graphic attachment and the source figure separate."""
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from agent.revision_memory import RevisionMemory
from tools.radial_attachment import _alignment, grid_attachment


def sample(sizes=(7, 12, 10, 13), origin=319, drift=0):
    positions, rays = [], []
    unit = (360 - 4 * len(sizes)) / sum(sizes)
    a = origin
    for k, size in enumerate(sizes):
        for j in range(size):
            positions.append(dict(start_deg=(a-unit*.42) % 360, center_deg=a % 360,
                                  end_deg=(a+unit*.42) % 360, group_index=k))
            rays.append(((a+drift) % 360, (k, 3)))
            a += unit
        a += 4
    return positions, rays


class AttachmentTests(unittest.TestCase):
    def test_seam_input_order_and_distinct_group_sizes(self):
        for first in (1, 12, 37, 90, 183, 359):
            cells, rays = sample(origin=first)
            r = _alignment(cells[4:] + cells[:4], list(reversed(rays)), 540)
            self.assertEqual(r["ordered_pattern_fits"], 1)
            self.assertEqual(r["best_rays_over_cells"], len(cells))
            self.assertEqual(r["best_median_offset_deg"], 0)
            self.assertNotIn("verdict", r)

    def test_same_count_one_slot_drift_is_not_good_attachment(self):
        cells, rays = sample(drift=9)
        r = _alignment(cells, rays, 540)
        self.assertEqual(r["ordered_pattern_fits"], 1)
        self.assertEqual(r["best_rays_over_cells"], 0)
        self.assertEqual(r["best_median_offset_deg"], 9)
        self.assertGreater(r["best_median_offset_deg"], r["median_slot_step_deg"])

    def test_unknown_rotation_or_repeated_sizes_take_most_favourable_alignment(self):
        cells, rays = sample((7, 7, 7, 7))
        r = _alignment(cells, list(reversed(rays)), 510)
        self.assertEqual(r["ordered_pattern_fits"], 4)
        self.assertEqual(r["best_rays_over_cells"], 28)
        t, u = rays[1], rays[12]
        rays[1], rays[12] = (t[0], u[1]), (u[0], t[1])
        r = _alignment(cells, rays, 510)
        self.assertEqual(r["ordered_pattern_fits"], 0)
        self.assertNotIn("best_rays_over_cells", r)

    def test_no_result_for_duplicated_rays_incomplete_or_incompatible_grid(self):
        cells, rays = sample()
        for bad in ([(math.nan, rays[0][1])] + rays[1:], rays[:-1], [rays[1]] + rays[1:],
                    [(a, (0,)) for a, _ in rays]):
            self.assertFalse(_alignment(cells, bad, 530))
        self.assertFalse(_alignment(cells, rays, 10))
        cells[3]["start_deg"] = cells[3]["end_deg"]
        self.assertFalse(_alignment(cells, rays, 530))

    def test_only_supported_rasters_with_unambiguous_name_rays(self):
        cells, pairs = sample()
        names = ["private"+str(i) for i in range(len(pairs))]
        rays = {k: [pair[0]] for k, pair in zip(names, pairs)}
        codes = [k[1] for k in pairs]
        fit = dict(angular_allocation={"groups": 4}, visible_divisions={"confidence": .95},
                   radii_px_xy=[550, 550], positions=cells)
        with tempfile.TemporaryDirectory() as t, patch("tools.radial_layout.ring_evidence", return_value=fit):
            path = Path(t).resolve() / "preview.png"
            Image.new("RGB", (1200, 1200), "white").save(path)
            replace = dict(rays)
            replace[names[0]] = [12, 150]
            self.assertFalse(grid_attachment(path, replace, names, codes))
            r = grid_attachment(path, rays, names, codes)
            self.assertNotIn("private", str(r))
            self.assertEqual(r["best_rays_over_cells"], len(names))
            fit["radii_px_xy"] = [500, 610]
            self.assertFalse(grid_attachment(path, rays, names, codes))
            fit["radii_px_xy"] = [500, 500]
            fit["visible_divisions"]["confidence"] = .6
            self.assertFalse(grid_attachment(path, rays, names, codes))
            self.assertFalse(grid_attachment(path.with_suffix(".bad"), rays, names, codes))

    def test_preflight_is_conditional_and_detects_regression_without_granting_review(self):
        memory = RevisionMemory()
        draft = {"available": True, "total_labels": 90, "collision_count": 0, "clipped_count": 0}
        result = dict(ok=True, pdf_preflight=draft)
        self.assertFalse(memory.preflight_hint(result))
        draft["collision_count"] = 120
        self.assertIn("compare_label_layouts", memory.preflight_hint(result))
        self.assertFalse(memory.preflight_hint(result))
        draft["collision_count"] = 0
        check = _alignment(*sample(drift=9), 540)
        draft["membership_coverage"] = {"conditional_grid_alignment": check}
        self.assertIn("0/42", memory.preflight_hint(result))
        check["ordered_pattern_fits"] = 0
        self.assertEqual(memory.preflight_hint(result), "")
        check["ordered_pattern_fits"] = 1
        draft["membership_coverage"]["angular_alignment"] = {
            "name_rays_measured": 42, "name_rays_in_own_slot": 41}
        self.assertIn("导出格", memory.preflight_hint(result))
        self.assertEqual(memory.snapshot(), [])

    def test_occupancy_is_a_conditional_warning_and_exact_slot_evidence_takes_priority(self):
        occ = {"cells": 60, "measured_names": 60, "cells_with_possible_ray": 51}
        match = {"pdf_cell_allocation": {"radial_occupancy": occ}}
        draft = dict(available=True, total_labels=72, collision_count=1, clipped_count=0,
                     membership_coverage=match)
        hint = lambda: RevisionMemory().preflight_hint(dict(ok=True, pdf_preflight=draft))
        self.assertIn("至少 9 个", hint())
        self.assertIn("引线", hint())
        occ["measured_names"] = 59
        self.assertEqual(hint(), "")
        occ["measured_names"] = 60
        match["angular_alignment"] = {"name_rays_measured": 60, "name_rays_in_own_slot": 60}
        self.assertEqual(hint(), "")
