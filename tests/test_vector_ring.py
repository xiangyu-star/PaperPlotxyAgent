"""A clock angle is not a defect when equal pitch and current grouping explain it."""
import math
from pathlib import Path
import tempfile
import unittest

import pymupdf

from tools.vector_ring import vector_allocation


class VectorRingTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name).resolve() / "drawing.pdf"
        self.groups = [((1, 0, 1), 4), ((0, 1, 1), 7), ((1, 1, 1), 7),
                       ((-1, -1, 0), 3), ((0, -1, -1), 5), ((-1, 0, -1), 5),
                       ((-1, -1, -1), 5), ((1, -1, -1), 6)]
        self.signs = [sig for sig, n in self.groups for _ in range(n)]
        self.names = [f"item{i}" for i in range(len(self.signs))]

    def draw(self, *, missing=False, repeat=False, irregular=False):
        def point(angle, radius):
            a = math.radians(angle)
            return 235 + radius * math.sin(a), 249 - radius * math.cos(a)
        doc = pymupdf.open()
        page = doc.new_page(width=485, height=510)
        radius = 166
        small, large, width = .65, 2.75, 6.5
        total = len(self.names) * width + (len(self.names) - len(self.groups)) * small
        # Two different openings, one straddles north.
        extra = (360 - total - 6 * large)
        first = extra * .53
        angle = first / 2
        rays = {}
        k = 0
        for i, (_, count) in enumerate(self.groups):
            for j in range(count):
                w = 3 if irregular and not k else width
                if not missing or k:
                    for col in [(0, .6, .7)] + ([(.4, .4, .4)] if repeat else []):
                        page.draw_polyline([point(angle, radius), point(angle, radius + 4),
                                            point(angle + w, radius + 4), point(angle + w, radius)],
                                           closePath=True, fill=col, color=None)
                rays[self.names[k]] = [(angle + width / 2) % 360]
                k += 1
                angle += width + (small if j < count-1 else extra - first if i == 2 else large)
        doc.save(self.path)
        doc.close()
        return rays

    def test_vector_cells_separate_count_and_gap_terms_without_a_text_fit(self):
        rays = self.draw()
        r = vector_allocation(self.path, self.names, self.signs, {})
        self.assertEqual(r["cells_per_side"], [18, 24])
        self.assertEqual(r["groups_per_side"], [3, 5])
        self.assertEqual(r["count_partition"], "positive_first")
        self.assertAlmostEqual(r["cell_count_term_deg"], -21.45, places=1)
        self.assertAlmostEqual(r["group_gap_term_deg"], -2.1, places=1)
        self.assertAlmostEqual(r["residual_deg"], 0, places=1)
        self.assertNotIn("conditional_name_alignment", r)
        a = vector_allocation(self.path, self.names, self.signs, rays)["conditional_name_alignment"]
        self.assertEqual(a["best_rays_over_cells"], 42)
        rays[self.names[0]].append(33)
        self.assertNotIn("conditional_name_alignment", vector_allocation(self.path, self.names, self.signs, rays))
        self.assertNotIn("item7", str(r))

    def test_reversed_and_incompatible_partitions_remain_conditional(self):
        self.draw()
        reverse = [tuple(-v for v in sig) for sig in self.signs]
        self.assertEqual(vector_allocation(self.path, self.names, reverse, {})["count_partition"], "nonpositive_first")
        new = [(0, -1, 0) if sig == self.signs[0] else sig for sig in self.signs]
        self.assertEqual(vector_allocation(self.path, self.names, new, {})["count_partition"], "different_partition")
        new[0] = self.signs[-1]
        self.assertFalse(vector_allocation(self.path, self.names, new, {}))

    def test_missing_line_fit_uses_complete_separate_runs_at_vector_center(self):
        rays = self.draw()
        painted = []
        for name, (angle,) in rays.items():
            theta = math.radians(angle)
            dx, dy = math.sin(theta), -math.cos(theta)
            x, y = 235 + 186*dx, 249 + 186*dy
            painted.append(dict(text=name, dir=(dx, dy), bbox=(x-3, y-2, x+3, y+2)))
        fit = lambda a, b: vector_allocation(self.path, self.names, self.signs, a, painted=b).get(
            "conditional_name_alignment", {})
        self.assertEqual(fit({}, painted)["best_rays_over_cells"], len(self.names))
        self.assertEqual(fit({}, painted)["text_basis"], "paint_runs")
        self.assertEqual(fit(rays, painted)["text_basis"], "pdf_lines")
        self.assertEqual(fit({self.names[-1]: rays[self.names[-1]]}, painted[:-1]), {})
        self.assertEqual(fit({}, painted + painted[:1]), {})

    def test_no_matching_evidence_for_irregular_missing_or_ambiguous_cells(self):
        for key in ("irregular", "repeat", "missing"):
            self.draw(**{key: True})
            self.assertFalse(vector_allocation(self.path, self.names, self.signs, {}))
