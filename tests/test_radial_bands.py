"""A stable baseline depends on reference geometry, not the number of cells."""
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from tools.radial_bands import band_comparison, band_defect, reference_bands, row_guidance
from visual_fixtures import review_answer, defect as finding
from tools.visual_critic import critique_figure_pair


def artwork(n, *, size=1050, split=False, uneven_marks=False, angle=-12, aspect=1.09, missing=False):
    im = Image.new("RGB", (size, size), "white")
    draw = ImageDraw.Draw(im)
    rx, ry = size*.365, size*.365/aspect
    x, y = size*.49, size*.51
    cells = []

    def stroke(a, start, width, length, colour):
        t = math.radians(a)
        unit, v = math.sin(t), -math.cos(t)
        r = 1/math.hypot(unit/rx, v/ry)
        def pos(d):
            return x + r*(1+d)*unit, y + r*(1+d)*v
        draw.line((pos(start), pos(start + length)), fill=colour, width=width)

    for i in range(n):
        a = (angle+i*360/n) % 360
        cells.append({"center_deg": a, "start_deg": (a-135/n) % 360, "end_deg": (a+135/n) % 360,
                      "group_index": i // 5})
        if not missing or i < n//2:
            stroke(a, .04 + (.065 if split and i%2 else 0), 5, .02+.009*(i%5), "#888888")
        if i%5 == 2:
            stroke(a, .155 + (.052 if uneven_marks and i//5%2 else 0), 5, .025, "#111111")
    return im, {"center_pct_xy": [49, 51], "radii_px_xy": [rx, ry], "outer_edge_support": .75,
                "visible_divisions": {"confidence": .95}, "positions": cells}


def paired(**kwargs):
    a, af = artwork(150, size=1350, **kwargs)
    b, bf = artwork(100, angle=19, aspect=.94)
    return band_comparison(a, b, {"reference": bf, "generated": af})


def measured():
    return {"available": True, "collision_count": 0, "clipped_count": 0,
            "membership_coverage": {"input_items": 150, "input_marked_patterns": 30, "mark_counts_agree": True,
                                    "angular_alignment": {"name_rays_in_own_slot": 150, "marked_groups_in_place": 30}},
            "radial_capacity": {"one_row_probe": {"names": 150, "current_outward_p90_pt": 10,
                                "current_names_within_1pt_of_baseline": 80, "marks_measured": 30,
                                "mark_spread_p90_p10_pt": 11, "hypothetical_contact_pairs": 123}}}


class BandChecks(unittest.TestCase):
    def test_keep_reference_rows_when_the_generated_grid_is_not_yet_measurable(self):
        from agent.react_tool_agent import _review_excerpt

        im, fit = artwork(100)
        ref = reference_bands(im, fit)
        metrics = {"ring_geometry": {"label_bands": ref}}
        receipt = {"ok": True, "verdict": "NEEDS_REFINEMENT", "metrics": metrics,
                   "blocking_defects": [{"category": "labels_and_typography", "fix_instruction": "Check text"}]}
        self.assertIn("Do not stagger", _review_excerpt(json.dumps(receipt)))
        self.assertIn("separate common outer row", row_guidance(metrics))
        del ref["marks"]
        self.assertNotIn("group marks", row_guidance(metrics))
        for uncertain in (None, {}, {"names": True}, {"names": {"reference_compact": True}},
                          reference_bands(*artwork(100, split=True))):
            self.assertEqual(row_guidance({"ring_geometry": {"label_bands": uncertain}}), "")

    def test_one_tier_is_independent_of_lengths_counts_projection_and_seam(self):
        bands = paired()
        self.assertEqual(set(bands), {"marks", "names"})
        for b in bands.values():
            self.assertTrue(b["reference_compact"])
            self.assertFalse(b["check_split"])
            self.assertGreaterEqual(b["generated"]["near_band_fraction"], .95)
        self.assertFalse(band_defect(bands, measured()))

    def test_distinguish_two_roles_and_require_full_pdf_evidence(self):
        for changes, roles in [({"split": True}, ["names"]), ({"uneven_marks": True}, ["marks"]),
                               ({"split": True, "uneven_marks": True}, ["names", "marks"])]:
            b = paired(**changes)
            self.assertEqual(band_defect(b, measured())["roles"], roles)
            weak = measured()
            weak["radial_capacity"]["one_row_probe"].update(
                current_outward_p90_pt=.44, mark_spread_p90_p10_pt=.72)
            self.assertFalse(band_defect(b, weak))
            self.assertFalse(band_defect(b, {}))
            weak = measured()
            weak["membership_coverage"]["angular_alignment"]["name_rays_in_own_slot"] -= 1
            self.assertFalse(band_defect(b, weak))

    def test_multiline_reference_sparse_ink_and_low_resolution_do_not_impose_one_row(self):
        im, fit = artwork(150, split=True, uneven_marks=True)
        bands = band_comparison(im, im, {"reference": fit, "generated": fit})
        self.assertFalse(bands["names"]["reference_compact"])
        self.assertFalse(band_defect(bands, measured()))
        for pic, data in (artwork(100, size=640), artwork(100, missing=True),
                          (im, dict(fit, positions=[])), (im, {}), (im, dict(fit, radii_px_xy=[0, 30]))):
            self.assertFalse(reference_bands(pic, data))

    def test_a_high_model_score_cannot_overrule_a_verified_split_or_touch(self):
        provider = Mock()
        provider.analyze_images_prompt.return_value = json.dumps(review_answer(overall_score=98, verdict="PASS"))
        with tempfile.TemporaryDirectory() as tmp:
            case = Path(tmp)
            a, b = case/"page.png", case/"ref.png"
            for file in (a, b):
                Image.new("RGB", (500, 500), "white").save(file)
            a.with_suffix(".pdf").touch()
            for index, expected in enumerate(("V_RADIAL_BANDS", "V_TEXT_OVERLAP", None), 1):
                sample = paired(split=index == 1)
                pdf = measured()
                if index == 2:
                    pdf["radial_capacity"]["ink"] = {"available": True, "contact_count": 1}
                with patch("tools.visual_critic.ring_comparison", return_value={
                        "ring_geometry": {"label_bands": sample}}), \
                        patch("tools.visual_critic.audit_pdf_text_collisions", return_value=pdf):
                    answer = critique_figure_pair(provider, a, b, case/"audit", round_index=index)
                self.assertEqual(answer["overall_score"], 95 if expected else 100)
                self.assertEqual(bool(answer["scorecard"]["measured_failures"]), bool(expected))
                prompt = provider.analyze_images_prompt.call_args.kwargs["user_prompt"]
                self.assertIn("Do not stagger names", prompt)
                self.assertNotIn("individual_move_candidates_right_down_pt", prompt)
                self.assertNotIn("or baseline adjustments", prompt)
                self.assertEqual(answer["verdict"], "NEEDS_REFINEMENT" if expected else "PASS")
                self.assertEqual([x["id"] for x in answer["blocking_defects"]], [expected] if expected else [])
                if expected:
                    self.assertEqual(answer["convergence_status"], "REFINING")
