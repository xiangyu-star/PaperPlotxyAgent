"""Small marks must compete fairly with broad color changes without more vision calls."""
from pathlib import Path
import tempfile
import unittest

import numpy as np
from PIL import Image, ImageDraw

from tools.visual_critic import (_box_iou, _native_crop, _opaque_rgb,
                                 _select_windows, build_visual_diff_artifacts)


class WindowTests(unittest.TestCase):
    def test_sparse_strokes_survive_dense_colour_changes(self):
        reference = Image.new("RGB", (900, 900), "white")
        generated = reference.copy()
        for im, color in [(reference, "#ffff00"), (generated, "#00ffff")]:
            ImageDraw.Draw(im).rectangle((0, 0, 382, 899), fill=color)
        draw = ImageDraw.Draw(reference)
        draw.text((800, 25), "10 units", fill="black")
        draw.line((520, 530, 754, 530), fill="black")
        a, b = (np.asarray(im, dtype=np.float32) for im in (generated, reference))
        windows = _select_windows(a, b, np.abs(a-b).mean(2),
                                  (a.min(2) < 245) | (b.min(2) < 245), 4)
        self.assertEqual(len(windows), 4)
        for i, (_, box, _) in enumerate(windows):
            self.assertTrue(all(_box_iou(box, prev) < .22 for _, prev, _ in windows[:i]))
        def covers(x, y):
            return any(l <= x < r and t <= y < bottom for _, (l, t, r, bottom), _ in windows)
        self.assertTrue(covers(130, 340) or covers(220, 170))
        self.assertTrue(covers(810, 30))
        self.assertTrue(covers(640, 530))

    def test_full_resolution_is_sampled_once(self):
        # 1px stripes disappear when first downsampled to the global canvas.
        image = Image.new("RGB", (2000, 2000), "white")
        pen = ImageDraw.Draw(image)
        for x in range(500, 900, 2):
            pen.line((x, 500, x, 899), fill="black")
        crop = _native_crop(image, (500, 500), (125, 125, 225, 225))
        self.assertGreater(float(np.asarray(crop)[100:360, 100:360, 0].std()), 65)
        wide = Image.new("RGB", (1000, 100), "red")
        margin = _native_crop(wide, (500, 500), (0, 0, 100, 100))
        self.assertEqual(margin.getpixel((230, 230)), (255, 255, 255))
        center = _native_crop(wide, (500, 500), (200, 200, 300, 300))
        self.assertEqual(center.getpixel((230, 230)), (255, 0, 0))
        self.assertEqual(center.getpixel((230, 10)), (255, 255, 255))

    def test_alpha_and_blank_pages(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            a, b = root / "generated.png", root / "reference.png"
            Image.new("RGBA", (650, 490), (0, 0, 0, 0)).save(a)
            Image.new("RGB", (650, 490), "white").save(b)
            self.assertEqual(_opaque_rgb(a).getpixel((9, 9)), (255, 255, 255))
            result = build_visual_diff_artifacts(a, b, root / "out")
            self.assertEqual(result["metrics"]["mean_abs_diff_0_255"], 0.0)
            self.assertEqual(len(result["hotspots"]), 4)
            self.assertTrue(all(h["focus"] == "overview" for h in result["hotspots"]))
