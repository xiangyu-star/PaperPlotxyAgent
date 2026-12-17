"""Synthetic comparisons of the coloured interior, independent of any paper."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw, ImageOps

from tools.radial_fidelity import radial_fidelity, reference_radii
from tools.membership_plot import rim_hint
from tools.radial_layout import ring_comparison
from tools.visual_critic import SCORE_FLOORS, _paired_openings, _perimeter_grid, critique_figure_pair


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

    def test_reference_hint_separates_projected_ribbon_edge_from_outer_stripe(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            (folder / "figure_ref").mkdir()
            path = folder / "figure_ref/original_figure.png"
            for t in (1., 1.036):
                picture = chart(720, ellipse=t)
                picture.save(path)
                mark = rim_hint(folder)["reference_rim"]
                self.assertAlmostEqual(mark["interior_horizontal_radius_fraction"], .32 * t, delta=.004)
                self.assertAlmostEqual(mark["outer_horizontal_radius_fraction"], .40 * t, delta=.004)
                self.assertIn("body_radius", mark["advice"])
            hollow = chart()
            ImageDraw.Draw(hollow).ellipse((60, 60, 340, 340), fill="white")
            hollow.save(path)
            self.assertNotIn("interior_horizontal_radius_fraction", rim_hint(folder)["reference_rim"])
            self.assertEqual(reference_radii(picture, fitted()), {})
            same = {**fitted(), "outer_edge_support": .8, "radii_px_xy": [129, 129]}
            self.assertEqual(reference_radii(self.ref, same), {})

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

    def test_perimeter_keeps_side_order_and_relative_scale_at_different_resolutions(self):
        dense = {"available": True, "radial_capacity": {"radial_labels": 72}}
        with tempfile.TemporaryDirectory() as tmp:
            a, b, out = (Path(tmp)/name for name in ("a.png", "b.png", "out.png"))
            fits = {}
            for name, size, path in [("reference", 800, b), ("generated", 1600, a)]:
                frame = Image.new("RGBA", (size, size), (0, 0, 0, 0))
                draw = ImageDraw.Draw(frame)
                r = int(.4*size)
                for dx, dy, color in [(0, -1, "red"), (1, 0, "blue"), (0, 1, "yellow"), (-1, 0, "green")]:
                    x, y = size//2 + dx*r, size//2 + dy*r
                    pad = size // (100 if name == "generated" else 50)
                    draw.rectangle([x-pad, y-pad, x+pad-1, y+pad-1], fill=color)
                frame.save(path)
                fits[name] = {**fitted(), "radii_px_xy": [r, r]}
            for audit, geo in [({}, fits), (dense, {}), (dense, {"generated": fitted()}),
                               ({"available": True, "radial_capacity": {"radial_labels": 20}}, fits),
                               (dense, {**fits, "reference": {**fitted(), "radii_px_xy": [999, 222]}})]:
                self.assertIsNone(_perimeter_grid(a, b, geo, audit, out))
                self.assertFalse(out.exists())
            self.assertEqual(_perimeter_grid(a, b, fits, dense, out), str(out))
            with Image.open(out) as grid:
                self.assertLessEqual(max(grid.size), 1800)
                # The crops end at the edge of the page and use one scale
                # for both pages, even with a 2x raster export.
                centers = [(220, 200), (1128, 248), (220, 754), (1032, 706)]
                colors = [(255, 0, 0), (0, 0, 255), (255, 255, 0), (0, 128, 0)]
                for (x, y), color in zip(centers, colors):
                    self.assertEqual(grid.getpixel((x, y)), color)
                    self.assertEqual(grid.getpixel((x+430, y)), color)
                    self.assertEqual(grid.getpixel((x+24, y)), (255, 255, 255))
                    self.assertEqual(grid.getpixel((x+430+24, y)), color)

    def test_break_alignment_preserves_orientation_and_abstains_on_ambiguous_pairs(self):
        def fit(a, b):
            return {**fitted(), "radii_px_xy": [400, 400], "angular_allocation": {"break_centres_deg": [a, b]}}

        fits = {"reference": fit(180, 359), "generated": fit(1, 150)}
        self.assertEqual(_paired_openings(fits), {0: (1, 359), 2: (150, 180)})
        for bad in (None, {}, fit(88, 270), fit(35, 178), fit(0, 148), fit(2, 8), fit(2, float("nan"))):
            self.assertFalse(_paired_openings({**fits, "generated": bad}))
        with tempfile.TemporaryDirectory() as tmp:
            a, b, out = (Path(tmp)/name for name in ("a.png", "b.png", "out.png"))
            for name, x, y in [(a, 700, 846), (b, 500, 900)]:
                frame = Image.new("RGB", (1000, 1000), "white")
                draw = ImageDraw.Draw(frame)
                draw.rectangle((x-10, y-10, x+10, y+10), fill="teal")
                draw.rectangle((x+25, y-10, x+45, y+10), fill="purple")
                frame.save(name)
            dense = {"available": True, "radial_capacity": {"radial_labels": 72}}
            self.assertEqual(_perimeter_grid(a, b, fits, dense, out), str(out))
            with Image.open(out) as image:
                for x, y in ((220, 706), (650, 754)):
                    self.assertEqual(image.getpixel((x, y)), (0, 128, 128))
                    self.assertEqual(image.getpixel((x+56, y)), (128, 0, 128))

    def test_dense_comparison_attaches_perimeter_to_existing_critique_only(self):
        reviewer = Mock()
        reviewer.analyze_images_prompt.return_value = json.dumps({
            "overall_score": 96, "verdict": "PASS", "blocking_defects": [],
            "dimension_scores": {k: 96 for k in SCORE_FLOORS}})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ref, preview = root / "ref.png", root / "preview.png"
            chart(840).save(ref)
            chart(980).save(preview)
            preview.with_suffix(".pdf").touch()
            audit = {"available": True, "radial_capacity": {"radial_labels": 80,
                     "tight_neighbors_if_one_row": 29}, "total_labels": 92}
            with patch("tools.visual_critic.audit_pdf_text_collisions", return_value=audit):
                result = critique_figure_pair(reviewer, preview, ref, root / "audit")
            reviewer.analyze_images_prompt.assert_called_once()
            detail = result["artifacts"]["perimeter_grid"]
            self.assertTrue(Path(detail).is_file())
            args = reviewer.analyze_images_prompt.call_args.kwargs
            self.assertIn(detail, [path for label, path in args["image_paths"]])
            self.assertIn("26%", args["user_prompt"])
            self.assertIn("neither an observed collision count", args["user_prompt"])
            self.assertIn("smallest legible adjustment", args["system_prompt"])
            self.assertIn("Do not require exhaustive optimization", args["system_prompt"])
            self.assertIn("zero collisions", args["user_prompt"])
            self.assertEqual(result["verdict"], "PASS")
            audit["radial_capacity"]["one_row_probe"] = {
                "disjoint_baseline_pairs": 36,
                "individual_insets_from_4pt": {"tested": 37, "baseline_contacts": 37,
                                              "quarter_contacts": 35, "both_contacts": 35}}
            audit["collision_count"] = 1
            with patch("tools.visual_critic.audit_pdf_text_collisions", return_value=audit), \
                    patch("tools.visual_critic.render_text_collision_grid", return_value=None):
                conflict = critique_figure_pair(reviewer, preview, ref, root / "audit", round_index=2)
            self.assertEqual(conflict["verdict"], "NEEDS_REFINEMENT")
            prompt = reviewer.analyze_images_prompt.call_args.kwargs["user_prompt"]
            self.assertIn("disjoint_baseline_pairs counts hypothetical", prompt)
            self.assertIn("cannot justify adding a second", prompt)
            self.assertNotIn("Do not require a single row", prompt)
            self.assertIn("V_TEXT_OVERLAP", [r["id"] for r in conflict["blocking_defects"]])
            feedback = next(r for r in conflict["blocking_defects"] if r["id"] == "V_TEXT_OVERLAP")
            self.assertNotIn("0 radial ink contacts", feedback["generated_observation"])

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
                measured = result["text_collision_audit"]
                self.assertIs(measured["available"], False)
                self.assertEqual(measured["reason"], "no_matching_pdf")
                for field in ("collision_count", "clipped_count", "total_labels"):
                    self.assertNotIn(field, measured)
                self.assertIn("Text counts are unavailable", reviewer.analyze_images_prompt.call_args.kwargs["user_prompt"])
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
