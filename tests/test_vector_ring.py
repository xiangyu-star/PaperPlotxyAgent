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

    def draw(self, *, missing=False, repeat=False, irregular=False, subdivisions=None, gaps=None):
        def point(angle, radius):
            a = math.radians(angle)
            return 235 + radius * math.sin(a), 249 - radius * math.cos(a)
        doc = pymupdf.open()
        page = doc.new_page(width=485, height=510)
        radius = 166
        small, large, width = .65, 2.75, 6.5
        total = len(self.names) * width + (len(self.names) - len(self.groups)) * small
        # Two different openings, one straddles north.
        gaps = gaps or [large] * 6
        extra = 360 - total - sum(gaps)
        separators = iter(gaps)
        first = extra * .53
        angle = first / 2
        rays = {}
        k = 0
        for i, (_, count) in enumerate(self.groups):
            for j in range(count):
                w = 3 if irregular and not k else width
                if not missing or k:
                    for col in [(0, .6, .7)] + ([(.4, .4, .4)] if repeat else []):
                        vertices = [point(angle, radius), point(angle, radius + 4),
                                    point(angle + w, radius + 4), point(angle + w, radius)]
                        if subdivisions:
                            offset = .15 if subdivisions == "bent" else 0.
                            steps = (1., 3., 2.) if subdivisions == "backtrack" else (1., 2., 3.)
                            vertices[1:1] = [point(angle + offset, radius+t) for t in steps]
                            vertices[-1:-1] = [point(angle+w, radius+t) for t in reversed(steps)]
                            vertices = vertices[2:] + vertices[:2]
                        page.draw_polyline(vertices, closePath=True, fill=col, color=None)
                rays[self.names[k]] = [(angle + width / 2) % 360]
                k += 1
                angle += width + (small if j < count-1 else extra - first if i == 2 else next(separators, 0))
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

    def test_side_specific_spacing_is_separate_from_the_counts_and_angular_probe(self):
        from agent.revision_memory import RevisionMemory
        def hint(r):
            pre = dict(available=True, total_labels=56, collision_count=0, clipped_count=0,
                       membership_coverage={"pdf_cell_allocation": r})
            return RevisionMemory().preflight_hint(dict(ok=True, pdf_preflight=pre))
        reference = vector_allocation(self.path, self.names, self.signs, self.draw())
        self.assertNotIn("group_gap_by_side_deg", reference)
        self.assertIn("统一间距", hint(reference))
        for change in (1.5, -.75):
            gaps = [2.75 + change, 2.75 - change/2]
            rays = self.draw(gaps=[gaps[0]] * 2 + [gaps[1]] * 4)
            flipped = {k: [(90 - a[0]) % 360] for k, a in rays.items()}
            r = vector_allocation(self.path, self.names, self.signs, flipped)
            for key in ("cell_count_term_deg", "group_gap_term_deg", "cells_per_side", "groups_per_side"):
                self.assertEqual(r[key], reference[key])
            self.assertEqual(r["group_gap_by_side_deg"], gaps)
            self.assertEqual(r["unequal_spacing_term_deg"], change * 2)
            self.assertEqual(r["residual_deg"], change * 2)
            self.assertEqual(r["residual_after_spacing_deg"], 0)
            self.assertEqual(r["angle_convention_probe"]["hypothetical_aligned"], 42)
            self.assertLess(r["radial_occupancy"]["cells_with_possible_ray"], 42)
            self.assertIn("假设", hint(r))
            self.assertIn("组间距分别", hint(r))
        # The same gap histogram scattered through both arcs is not evidence.
        noisy = self.draw(gaps=[4.25, 2., 2., 4.25, 2., 2.])
        self.assertFalse(vector_allocation(self.path, self.names, self.signs, noisy))

    def test_segmented_straight_sides_retain_the_same_cells_and_arcs(self):
        reference = vector_allocation(self.path, self.names, self.signs, self.draw())
        self.assertTrue(reference)
        for variant in ("straight", "bent", "backtrack"):
            rays = self.draw(subdivisions=variant)
            found = vector_allocation(self.path, self.names, self.signs, rays)
            if variant == "straight":
                for key in ("cells_per_side", "groups_per_side", "count_partition", "radial_occupancy",
                            "observed_offset_from_opposite_deg", "conditional_name_alignment"):
                    self.assertEqual(found[key], reference[key])
            else:
                self.assertFalse(found)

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

    def test_shared_baselines_reveal_empty_cells_without_supposing_label_order(self):
        rays = self.draw()
        def check():
            return vector_allocation(self.path, self.names, self.signs, rays)
        self.assertEqual(check()["radial_occupancy"]["cells_with_possible_ray"], 42)
        for i in range(1, 6):
            rays[self.names[i]] = rays[self.names[0]]
        result = check()
        self.assertNotIn("conditional_name_alignment", result)
        self.assertEqual(result["radial_occupancy"]["cells_with_possible_ray"], 37)
        self.assertEqual(result["radial_occupancy"]["cells_with_multiple_rays"], 1)
        del rays[self.names[3]]
        self.assertNotIn("radial_occupancy", check())

    def test_angle_conversion_is_only_a_conditional_diagnosis_never_a_repair(self):
        from agent.revision_memory import RevisionMemory
        rays = self.draw()
        original = vector_allocation(self.path, self.names, self.signs, rays)
        self.assertNotIn("angle_convention_probe", original)
        flipped = {k: [(90 - coord[0]) % 360] for k, coord in rays.items()}
        observed = vector_allocation(self.path, self.names, self.signs, flipped)
        self.assertLess(observed["radial_occupancy"]["cells_with_possible_ray"], 40)
        self.assertEqual(observed["angle_convention_probe"]["hypothetical_aligned"], 42)
        self.assertNotEqual(observed["conditional_name_alignment"].get("best_rays_over_cells"), 42)
        pre = dict(available=True, total_labels=56, collision_count=0, clipped_count=0,
                   membership_coverage={"pdf_cell_allocation": observed})
        text = RevisionMemory().preflight_hint(dict(ok=True, pdf_preflight=pre))
        self.assertIn("42/42", text)
        self.assertIn("假设", text)
        self.assertIn("radial_labels", text)
        flipped[self.names[1]][0] += 2 * 6.5
        bad = vector_allocation(self.path, self.names, self.signs, flipped)
        self.assertNotIn("angle_convention_probe", bad)

    def test_local_trial_cannot_trade_a_caption_collision_for_the_loss_of_a_cell(self):
        from tools.pdf_text_audit import compare_label_layouts
        root = self.path.parent
        src = root / "package/example_input"
        base = root / "package/example_output/preview.pdf"
        work = root / "_work"
        for path in (src, base.parent, work):
            path.mkdir(parents=True)
        keys = ("A", "B", "C")
        (src/"totals.tsv").write_text("source\tpositive\tnegative\nA\t40\t40\nB\t40\t40\nC\t40\t40\n")
        (src/"members.tsv").write_text("item\tA\tB\tC\n" + "".join(
            "\t".join([name, *map(str, signs)]) + "\n" for name, signs in zip(self.names, self.signs)))
        rays = self.draw()

        def render(path, *, shift=False, crowded=False):
            with pymupdf.open(self.path) as doc:
                p = doc[0]
                for n, name in enumerate(self.names):
                    moved = n == 5 and shift
                    angle = rays[self.names[n - int(moved)]][0]
                    rad = math.radians(angle)
                    radius = 205 if moved else 177
                    xy = (235 + radius*math.sin(rad), 249 - radius*math.cos(rad))
                    p.insert_text(xy, name, fontsize=5,
                                  morph=(pymupdf.Point(xy), pymupdf.Matrix(90-angle)))
                p.insert_text((202, 235), "Above", fontsize=10)
                p.insert_text((203, 235 if crowded else 248), "Below", fontsize=10)
                doc.save(path)
        render(base, crowded=True)
        bad, good = work/"shift.pdf", work/"kept.pdf"
        render(bad, shift=True)
        render(good)
        report = compare_label_layouts(base, [bad, good])
        self.assertEqual(report["baseline_collisions"], 1)
        self.assertEqual(report["best_index"], 1)
        self.assertEqual([row["collisions"] for row in report["results"]], [0, 0])
        self.assertEqual([row["possible_radial_slots"] for row in report["results"]], [41, 42])
