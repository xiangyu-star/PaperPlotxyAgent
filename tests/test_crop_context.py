"""Source context is independent of the model-selected panel extent."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from PIL import Image, ImageDraw

from tools.crop_context import source_context, print_scale
from tools.visual_critic import critique_figure_pair


class CropChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.work = self.root / "_work"
        self.work.mkdir()
        self.reference = self.root / "panel.png"
        self.sheet = Image.new("RGB", (340, 220), "white")
        ink = ImageDraw.Draw(self.sheet)
        ink.text((22, 90), "Units", fill="black")
        ink.line((65, 26, 65, 173, 190, 173), fill="black", width=3)
        ink.ellipse((110, 63, 180, 138), fill="blue")
        self.sheet.save(self.work / "full.png")
        self.sheet.crop((61, 15, 197, 180)).save(self.reference)

    def test_narrow_panel_is_not_rounded_up_to_a_minimum_canvas(self):
        self.assertEqual(print_scale(240, 1200), {"width_fraction": 0.2,
                         "if_full_width_89_mm": 17.8, "if_full_width_183_mm": 36.6})

    def test_verified_crop_and_ambiguous_matches(self):
        path = self.root / "context.png"
        result = source_context(self.work, self.reference, path)
        self.assertEqual(result["crop_xyxy"], [61, 15, 197, 180])
        self.assertTrue(path.is_file())
        both = Image.new("RGB", (680, 220), "white")
        for x in (0, 340):
            both.paste(self.sheet, (x, 0))
        both.save(self.work / "full.png")
        self.assertFalse(source_context(self.work, self.reference, path))
        self.sheet.putpixel((67, 60), (255, 0, 0))
        self.sheet.save(self.work / "full.png")
        self.assertFalse(source_context(self.work, self.reference, path))

    def test_high_score_cannot_pass_with_missing_title(self):
        mock = Mock()
        for i, extent in enumerate(["incomplete", "uncertain", None, "complete"], 1):
            mock.analyze_images_prompt.return_value = json.dumps({
                "verdict": "PASS", "overall_score": 97, "reference_extent": extent,
                "blocking_defects": [], "expected_data_differences": ["counts"]})
            result = critique_figure_pair(provider=mock, generated_image=self.reference,
                reference_image=self.reference, output_dir=self.work / "visual_audit",
                round_index=i, source_dir=self.work)
            self.assertEqual(result["convergence_status"] == "PASSED", extent == "complete")
            self.assertIn("source_context", result["artifacts"])
            if extent != "complete":
                self.assertEqual(result["blocking_defects"][0]["id"], "V_REFERENCE_EXTENT")
