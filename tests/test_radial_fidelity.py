"""Synthetic comparisons of the coloured interior, independent of any paper."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from PIL import Image, ImageDraw, ImageOps

from tools.radial_fidelity import radial_fidelity
from tools.radial_layout import ring_comparison
from tools.visual_critic import SCORE_FLOORS, critique_figure_pair


def chart(size=400, radius=.32, colors=("red", "orange", "green", "blue"), *, ellipse=1., center=.5):
    image = Image.new("RGB", (size, size), "white")
    draw = ImageDraw.Draw(image)

    def box(r):
        return tuple(round(v * size) for v in
                     (center-r*ellipse, .5-r/ellipse, center+r*ellipse, .5+r/ellipse))
    draw.ellipse(box(.4), fill="teal")
    draw.ellipse(box(.375), fill="white")
    for i, color in enumerate(colors):
        draw.pieslice(box(radius), i*360/len(colors)-90, (i+1)*360/len(colors)-90, fill=color)
    return image


def fitted(center=.5, ellipse=1.):
    return {"available": True, "center_pct_xy": [center*100, 50],
            "radii_px_xy": [160*ellipse, 160/ellipse]}


class RadialFidelityTests(unittest.TestCase):
    def setUp(self):
        self.ref = chart()
        self.geometry = {"reference": fitted(), "generated": fitted()}

    def test_real_detector_and_two_resolutions_ignore_the_outer_stripe(self):
        other = chart(800)
        geometry = ring_comparison(other, self.ref)["ring_geometry"]
        result = radial_fidelity(other, self.ref, geometry)
        self.assertAlmostEqual(result["radius_ratio"], 1, delta=.02)
        self.assertAlmostEqual(result["reference"]["body_radius_pct_short_side"], 32, delta=.6)
        self.assertEqual(result["warnings"], [])
        json.dumps(result, allow_nan=False)

    def test_small_body_and_collapsed_palette_with_mixed_sides(self):
        generated = chart(radius=.175, colors=("orange", "green", "orange", "green"))
        result = radial_fidelity(generated, self.ref, {"reference": fitted(), "generated": {"available": False}})
        self.assertEqual(result["generated"]["center_source"], "frame_midpoint")
        self.assertAlmostEqual(result["radius_ratio"], .175/.32, delta=.025)
        self.assertEqual(len(result["reference"]["families"]), 4)
        self.assertEqual(len(result["generated"]["families"]), 2)
        self.assertEqual(len(result["warnings"]), 3)

    def test_mirror_preserves_radius_and_families_but_switches_sides(self):
        result = radial_fidelity(ImageOps.mirror(self.ref), self.ref, self.geometry)
        self.assertAlmostEqual(result["radius_ratio"], 1, delta=.02)
        self.assertEqual(len(result["warnings"]), 1)
        self.assertIn("switch sides", result["warnings"][0])

    def test_visual_gate_requires_combined_evidence_even_with_a_high_model_score(self):
        reviewer = Mock()
        reviewer.analyze_images_prompt.return_value = json.dumps({
            "overall_score": 98, "verdict": "PASS", "blocking_defects": [],
            "dimension_scores": {key: 98 for key in SCORE_FLOORS},
        })
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ref, preview = root / "paper.png", root / "preview.png"
            self.ref.save(ref)
            for i, (im, block) in enumerate([
                    (chart(radius=.175, colors=("orange", "green", "orange", "green")), True),
                    (chart(radius=.175), False), (self.ref, False)], 1):
                im.save(preview)
                result = critique_figure_pair(reviewer, preview, ref, root / "audit", round_index=i)
                self.assertEqual(result["verdict"], "NEEDS_REFINEMENT" if block else "PASS")
                self.assertEqual([x["id"] for x in result["blocking_defects"]],
                                 ["V_RING_GEOMETRY"] if block else [])
                self.assertIn("ring_geometry.fidelity", reviewer.analyze_images_prompt.call_args.kwargs["user_prompt"])

    def test_shift_and_ellipticity_use_own_fit(self):
        other = chart(560, center=.46, ellipse=1.09)
        result = radial_fidelity(other, self.ref, {"reference": fitted(), "generated": fitted(.46, 1.09)})
        self.assertAlmostEqual(result["radius_ratio"], 1, delta=.02)
        self.assertEqual(result["warnings"], [])
        self.assertEqual(radial_fidelity(self.ref, other, {"reference": fitted(.46, 1.09)}), {})

    def test_unmeasurable_or_nonradial_skips_diagnostic(self):
        rectangle = Image.new("RGB", self.ref.size, "white")
        ImageDraw.Draw(rectangle).rectangle((110, 110, 290, 290), fill="orange")
        for generated in (rectangle, chart(radius=.32, colors=("white",)), chart(size=80),
                          Image.new("RGB", self.ref.size, "purple"), ImageOps.grayscale(self.ref)):
            with self.subTest(image=generated):
                self.assertEqual(radial_fidelity(generated, self.ref, {"reference": fitted()}), {})
        for bad in ({}, {"reference": {"available": False}}, {"reference": {"available": True}},
                    {"reference": fitted(), "generated": None}):
            self.assertEqual(radial_fidelity(self.ref, self.ref, bad), {})

    def test_transparency_is_composited_without_mutating_images(self):
        image = self.ref.convert("RGBA")
        before = image.tobytes()
        other = self.ref.convert("RGBA")
        ImageDraw.Draw(other).rectangle((0, 0, 20, 20), fill=(255, 0, 0, 0))
        result = radial_fidelity(other, image, self.geometry)
        self.assertEqual(result["warnings"], [])
        self.assertEqual(image.tobytes(), before)
