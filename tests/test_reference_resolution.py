import hashlib
from pathlib import Path
import tempfile
import unittest

from PIL import Image, ImageDraw

from tools.reference_resolution import resolution_choices


class SourceResolutionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.work = self.root / "_work"
        self.work.mkdir()
        self.files = {}

    def save(self, name, size, offset=0, blank=False):
        path = self.work / name
        im = Image.new("RGB", (size, size), "white")
        if not blank:
            painter = ImageDraw.Draw(im)
            for i in range(4):
                x = size * (i + 1) / 6
                painter.rectangle((x, size * (.2 + offset), x + size * .1, size * .8), "#387c88")
        im.save(path)
        self.files[path.resolve()] = hashlib.sha256(path.read_bytes()).hexdigest()
        return path

    def test_repeated_versions_are_advisory_and_must_match_downloads(self):
        small = self.save("small.jpg", 384)
        large = self.save("large.png", 1536)
        before = small.read_bytes()
        choices = resolution_choices(self.work, self.files)
        self.assertEqual(choices, [dict(larger=large.name, larger_px=[1536, 1536],
                                        smaller=small.name, smaller_px=[384, 384])])
        self.assertEqual(small.read_bytes(), before)
        large.write_bytes(large.read_bytes() + b"changed")
        self.assertFalse(resolution_choices(self.work, self.files))

    def test_unrelated_files_user_assets_and_blank_pages_are_ignored(self):
        self.save("local.png", 384)
        self.save("../elsewhere.png", 1536)
        self.save("changed.png", 1536, offset=.22)
        self.save("blank.png", 768, blank=True)
        self.save("blank2.png", 192, blank=True)
        self.save("similar.png", 440)
        self.assertFalse(resolution_choices(self.work, self.files))
