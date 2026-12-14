"""Coarse profiles retain pale marks without exporting individual pixels."""
import csv
from pathlib import Path
import tempfile
import unittest

from PIL import Image
import pymupdf

from tools.published_panel import measure_panel


class InkProfileTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name).resolve()
        self.img = self.work / "source.png"
        im = Image.new("RGB", (21, 13), "white")
        im.paste((250, 255, 255), (2, 2, 10, 6))
        im.paste((0, 100, 255), (10, 2, 19, 6))
        im.save(self.img)

    def measure(self, bins, **kwargs):
        params = {"clip": [2, 2, 19, 11], "background": "#FFFFFF", "profile_bins": bins, **kwargs}
        result, _ = measure_panel(self.work, self.img, **params)
        with (self.work / result["ink_profile"]["path"]).open(encoding="utf8") as stream:
            return result, list(csv.DictReader(stream, delimiter="\t"))

    def test_contrast_below_threshold_is_preserved_and_counts_do_not_leak(self):
        m, rows = self.measure([2, 2])
        self.assertEqual(len(rows), 4)
        self.assertEqual([float(r["coverage"]) for r in rows], [0, 1, 0, 0])
        self.assertEqual([float(r["mean_contrast"]) for r in rows], [5, 255, 0, 0])
        self.assertEqual(sum(int(r["area_px"]) for r in rows), 17 * 9)
        self.assertEqual(float(rows[0]["left"]), 2)
        self.assertEqual(float(rows[-1]["bottom"]), 11)
        self.assertNotIn("rgb", rows[0])
        m2, low = self.measure([2, 2], tolerance=1)
        self.assertNotEqual(m2["manifest"], m["manifest"])
        self.assertEqual(float(low[0]["coverage"]), 1)
        self.assertNotEqual(m["manifest"], self.measure([1, 2])[0]["manifest"])

    def test_pdf_coordinates_and_blank_region(self):
        path = self.work / "page.pdf"
        with pymupdf.open() as doc:
            doc.new_page(width=30, height=30)
            doc.save(path)
        self.img = path
        meta, rows = self.measure([4, 4])
        self.assertEqual(meta["unit"], "pt")
        self.assertEqual(float(rows[-1]["right"]), 19)
        self.assertEqual(float(rows[0]["left"]), 2)
        self.assertTrue(all(float(r["mean_contrast"]) == 0 for r in rows))

    def test_invalid_or_near_pixel_grids(self):
        for bins in (1, [], [1], [True, 2], [0, 2], [3, 3], [17, 9], [100, 60], [1.1, 1]):
            with self.subTest(bins=bins), self.assertRaises(ValueError):
                self.measure(bins)
        for kwargs in ({"clip": None}, {"background": ""}):
            with self.assertRaises(ValueError):
                self.measure([2, 2], **kwargs)

    def test_existing_measurements_stay_opt_in(self):
        result, _ = measure_panel(self.work, self.img, background="#FFFFFF")
        self.assertNotIn("ink_profile", result)
        self.assertNotIn("profile_bins", result)
