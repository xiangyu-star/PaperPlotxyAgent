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
        function = skill.split(chr(96) * 3 + "r\n")[1].split(chr(96) * 3)[0]
        test = """
a <- c(0.1, 60, 90, 359.9)
w <- c(9, 11, 5, 8)
h <- rep(4, 4)
p <- place_radial_labels(a, w, h, 100, 115, 1)
stopifnot(all(p$radius_pt[2:3] == 100), p$overflow_pt == 3,
          diff(range(p$radius_pt[c(1,4)])) >= 9)
s <- place_radial_labels(c(0,90,180,270), w, h, 100, 130)
stopifnot(all(s$radius_pt == 100), s$overflow_pt == 0)
"""
        subprocess.run(["Rscript", "--vanilla", "-"], input=function+test, text=True, check=True,
                       capture_output=True, timeout=20, encoding="utf-8")
