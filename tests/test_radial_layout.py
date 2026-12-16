"""Radial diagnostics must never silently change a release decision or data."""
from pathlib import Path
import json
import math
import shutil
import subprocess
import tempfile
import unittest

from PIL import Image, ImageDraw

from agent.revision_memory import RevisionMemory
from agent.step_budget import StepBudget
from tools.planner_view import reference_message
from tools.radial_layout import radial_capacity, ring_comparison
from skills_runtime.backend_skill_bridge import BackendSkillBridge


def wheel(n, height=4, center=(167, 201), tangential=False):
    labels = []
    for i in range(n):
        angle = i * 2 * math.pi / n
        x, y = math.cos(angle), math.sin(angle)
        cx, cy = center[0]+100*x, center[1]+100*y
        if tangential:
            x, y = -y, x
        corners = [(cx+u*x-v*y, cy+u*y+v*x) for u, v in
                   ((-8, -height/2), (8, -height/2), (8, height/2), (-8, height/2))]
        labels.append(dict(corners=corners, dir=(x, y) if i % 2 else (-x, -y)))
    return labels


class RadialDiagnostics(unittest.TestCase):
    def test_preparation_prompts_are_bounded_and_cannot_grant_steps(self):
        budget = StepBudget(used=18)
        budget.start_stage("stage2_reconstruction")
        def hint(step, ref=False, data=False, preview=False):
            budget.used = 18 + step
            return budget.before_first_render(has_reference=ref, has_input=data, has_preview=preview)
        self.assertFalse(hint(7))
        self.assertIn("original_figure.png", hint(8))
        self.assertFalse(hint(14))
        self.assertIn("数据整理", hint(14, True))
        self.assertFalse(hint(20, True))
        self.assertIn("参数化绘图", hint(20, True, True))
        self.assertFalse(hint(26, True, True))
        self.assertEqual(budget.used, 44)
        self.assertEqual(len(budget.events), 3)
        budget = StepBudget(stage="stage2_reconstruction")
        self.assertFalse(hint(21, True, True, True))
        budget.start_stage("stage3_manuals")
        self.assertFalse(hint(30))

    def test_crowded_wheel_with_outliers_and_wrapped_seam(self):
        labels = wheel(240)
        hits = {id(label): 2 for label in labels}
        result = radial_capacity(labels + wheel(12, center=(290, 270)), hits, 500, 400)
        self.assertTrue(result["systemic_crowding"])
        self.assertEqual(result["center_pt_xy"], [167, 201])
        self.assertEqual(result["radial_labels"], 240)
        self.assertEqual(result["tight_neighbors_if_one_row"], 240)
        self.assertEqual(result["median_text_height_pt"], 4)
        self.assertAlmostEqual(result["median_neighbor_pitch_pt"], 2.41, places=2)
        json.dumps(result, allow_nan=False)
        memory = RevisionMemory()
        memory.record("test", {"blocking_defects": [{"category": "labels_and_typography"}],
                               "text_collision_audit": {"available": True, "collision_count": 240,
                                                        "clipped_count": 0, "radial_capacity": result}}, 1)
        self.assertEqual(memory.snapshot()[-1]["next_action"], "verify_radial_capacity")

    def test_one_row_capacity_is_not_a_verdict(self):
        self.assertFalse(radial_capacity(wheel(240), {}, 500, 400)["systemic_crowding"])
        self.assertEqual(radial_capacity(wheel(36), {}, 500, 400)["tight_neighbors_if_one_row"], 0)
        self.assertEqual(radial_capacity(wheel(120, tangential=True), {}, 500, 400), {})
        self.assertEqual(radial_capacity(wheel(120)[:32], {}, 500, 400), {})
        self.assertEqual(radial_capacity([wheel(1)[0]] * 40, {}, 500, 400), {})

    def test_projected_anchor_centres_leave_the_physical_glyphs_untouched(self):
        for scale in (.93, 1.13):
            labels = wheel(170)
            for label in labels:
                middle = sum(v for _, v in label["corners"]) / 4
                dy = (middle - 201) * (scale - 1)
                label["corners"] = [(x, y + dy) for x, y in label["corners"]]
            original = json.dumps(labels)
            result = radial_capacity(labels, {}, 500, 400)
            self.assertEqual(result["center_pt_xy"], [167, 201])
            self.assertEqual(result["radial_labels"], 170)
            self.assertEqual(result["estimated_anchor_scale_yx"], scale)
            self.assertEqual(result["median_text_height_pt"], 4)
            self.assertFalse(result["systemic_crowding"])
            self.assertEqual(original, json.dumps(labels))
            self.assertFalse(radial_capacity(labels[:60], {}, 500, 400))
        self.assertNotIn("estimated_anchor_scale_yx", radial_capacity(wheel(170), {}, 500, 400))

    def test_projected_fit_rejects_oblique_runs_and_unrelated_centres(self):
        labels = wheel(170)
        for i, item in enumerate(labels):
            x, y = item["dir"]
            theta = math.radians(5 if i % 3 == 0 else -4)
            item["dir"] = (x * math.cos(theta) - y * math.sin(theta),
                           x * math.sin(theta) + y * math.cos(theta))
        self.assertFalse(radial_capacity(labels, {}, 500, 400))
        self.assertFalse(radial_capacity(wheel(120) + wheel(120, center=(336, 200)), {}, 500, 400))

    def test_empty_interior_requires_contrasting_reference_not_a_donut(self):
        ring = Image.new("RGBA", (400, 360), (0, 0, 0, 0))
        ImageDraw.Draw(ring).ellipse((40, 20, 360, 340), outline="#225a7a", width=12)
        dense = ring.copy()
        ImageDraw.Draw(dense).rectangle((152, 138, 248, 222), fill="#853429")
        check = lambda gen, ref: ring_comparison(gen, ref)["ring_geometry"]["interior"]
        self.assertFalse(check(ring, ring)["check_missing_layer"])
        self.assertFalse(check(dense, dense)["check_missing_layer"])
        self.assertTrue(check(ring, dense)["check_missing_layer"])
        blank = Image.new("RGB", (440, 440), "white")
        result = check(blank, dense)
        self.assertEqual(result["center_source"], "reference_projected")
        self.assertTrue(result["check_missing_layer"])
        self.assertNotIn("interior", ring_comparison(blank.resize((8000, 100)), dense)["ring_geometry"])

    def test_reference_is_metadata_only_plus_pixels_no_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            case = Path(tmp)
            folder = case / "package/figure_ref"
            folder.mkdir(parents=True)
            ref = folder / "original_figure.png"
            seen = set()
            self.assertIsNone(reference_message(case, seen, responses=True))
            frame = Image.new("RGB", (300, 300), "white")
            ImageDraw.Draw(frame).ellipse((40, 40, 260, 260), outline="red", width=8)
            frame.save(ref)
            message = reference_message(case, seen, responses=True)
            self.assertIn("radial_layout", message["content"][0]["text"])
            self.assertIsNone(reference_message(case, seen, responses=False))
            self.assertFalse((case / "_work").exists())
            blank = Image.new("RGB", frame.size, "white")
            self.assertNotIn("ring_geometry", ring_comparison(frame, blank))
            comparison = ring_comparison(blank, frame)["ring_geometry"]
            self.assertFalse(comparison["generated"]["available"])
            self.assertTrue(comparison["reference"]["available"])

    @unittest.skipUnless(shutil.which("Rscript"), "Rscript unavailable")
    def test_r_solver_is_the_published_skill_example(self):
        skill = BackendSkillBridge().build_stage_prompt("radial_layout", include_skill_md=False)
        blocks = skill.split(chr(96) * 3 + "r\n")[1:]
        function, = [block.split(chr(96) * 3)[0] for block in blocks
                     if "place_radial_labels <- function" in block.split(chr(96) * 3)[0]]
        test = """
a <- c(0.1, 60, 90, 359.9)
w <- c(9, 11, 5, 8)
h <- rep(4, 4)
p <- place_radial_labels(a, w, h, 100, 115, 1)
stopifnot(all(p$radius_pt[2:3] == 100), p$overflow_pt == 3,
          diff(range(p$radius_pt[c(1,4)])) >= 9)
s <- place_radial_labels(c(0,90,180,270), w, h, 100, 130)
stopifnot(all(s$radius_pt == 100), s$overflow_pt == 0)
# One of two neighbours has less physical space. Reverse the binding
# constraint without changing angles, then test a non-uniform dense ring.
t <- place_radial_labels(c(0,1), c(10,12), c(5,5), 100, c(150,113), 1)
stopifnot(t$overflow_pt == 0, t$radius_pt[2] == 100, t$radius_pt[1] >= 113)
set.seed(246)
a <- (seq(0,359) + runif(360, -.18, .18)) %% 360
w <- runif(360, 5, 24)
h <- runif(360, 3, 5)
r <- place_radial_labels(a, w, h, 180, 320, .45)$radius_pt
stopifnot(length(r) == length(a), all(is.finite(r)), all(r >= 180))
for (i in seq_along(r)) {
  d <- abs(a-a[i])
  reach <- atan2((h + .45)/2, r)
  near <- which(seq_along(r) != i & pmin(d,360-d)*pi/180 < reach + reach[i] - 1e-8)
  stopifnot(all(r[i]+w[i]+.45 <= r[near]+1e-8 | r[near]+w[near]+.45 <= r[i]+1e-8))
}
"""
        subprocess.run(["Rscript", "--vanilla", "-"], input=function+test, text=True, check=True,
                       capture_output=True, timeout=20, encoding="utf-8")
