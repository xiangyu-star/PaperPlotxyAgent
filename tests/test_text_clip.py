"""In-memory fixtures for scoped PDF text clipping warnings."""
import json
from pathlib import Path
import tempfile
import unittest

import pymupdf
from PIL import Image

from tools.pdf_text_audit import render_text_collision_grid
from tools.text_clip import inspect_text_clips


class TextClipTests(unittest.TestCase):
    def setUp(self):
        self.doc = pymupdf.open()
        self.addCleanup(self.doc.close)
        self.page = self.doc.new_page(width=240, height=200)

    def write(self, text, at=(40, 60), clips=(), **options):
        self.page.insert_text(at, text, fontsize=25, **options)
        xref = self.page.get_contents()[-1]
        stream = self.doc.xref_stream(xref)
        # Test rectangles use displayed points. PDF content streams use a
        # bottom-left origin, and each additional q introduces a nested scope.
        for clip in reversed(clips):
            if isinstance(clip, bytes):
                path = clip
            else:
                left, top, right, bottom = clip
                path = f"{left} {200-bottom} {right-left} {bottom-top} re".encode()
            stream = b"q " + path + b" W n\n" + stream + b"\nQ\n"
        self.doc.update_stream(xref, stream)

    def inspect(self):
        result = inspect_text_clips(self.page, pymupdf)
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        return result

    def test_parent_intersection_and_restored_graphics_state(self):
        self.write("Square", clips=[(35, 39, 115, 130), (15, 20, 180, 64)])
        self.write("Sibling", at=(100, 61))
        before = self.page.read_contents()
        hits = self.inspect()
        self.assertEqual(self.page.read_contents(), before)
        self.assertEqual({hit["text"] for hit in hits}, {"Square"})
        self.assertEqual({hit["edge"] for hit in hits}, {"right", "bottom"})
        for hit in hits:
            self.assertEqual(hit["clip_rect_pt"], [35, 39, 115, 64])
            self.assertAlmostEqual(hit["ink_beyond_pt"], 4.5 if hit["edge"] == "right" else 1.4,
                                   delta=.35)

    def test_whole_trailing_glyphs_and_rotated_page(self):
        self.write("Example", clips=[(20, 15, 91, 95)])
        original = self.inspect()
        self.assertEqual(len(original), 1)
        self.assertEqual(original[0]["edge"], "right")
        x0, y0, x1, y1 = original[0]["bbox_pt"]
        self.assertTrue(x0 < 91 < x1 and 35 < y0 < y1 < 70)
        self.assertGreater(original[0]["ink_beyond_pt"], 25)
        self.page.set_rotation(90)
        turned = self.inspect()
        self.assertEqual(len(turned), 1)
        self.assertEqual(turned[0]["edge"], "bottom")
        self.assertAlmostEqual(turned[0]["ink_beyond_pt"], original[0]["ink_beyond_pt"], delta=.3)
        self.assertEqual(self.page.rotation, 90)

    def test_rotated_text_and_left_clipping(self):
        self.write("Vertical", at=(100, 130), clips=[(60, 80, 180, 170)], rotate=90)
        self.write("Horizontal", at=(25, 60), clips=[(50, 6, 220, 75)])
        found = {(hit["text"], hit["edge"]) for hit in self.inspect()}
        self.assertEqual(found, {("Vertical", "top"), ("Horizontal", "left")})

    def test_ignore_blank_bearings_hidden_text_and_page_clip(self):
        # Helvetica capitals have blank space above their actual outlines.
        self.write("HH   ", clips=[(38, 41, 78, 61)])
        self.write("Unpainted", clips=[(35, 10, 55, 80)], render_mode=3)
        self.write("Invisible", clips=[(35, 10, 55, 80)], fill_opacity=0)
        self.write("Outside", at=(40, 110), clips=[(35, 30, 115, 64)])
        self.write("Off page", at=(200, 160), clips=[(0, 0, 240, 200)])
        self.assertEqual(self.inspect(), [])

    def test_non_rectangular_ancestor_is_not_approximated_by_its_bounds(self):
        triangle = b"35 136 m 115 136 l 115 161 l h"
        self.write("Square", clips=[triangle, (35, 39, 115, 64)])
        self.assertEqual(self.inspect(), [])
        status = {}
        inspect_text_clips(self.page, pymupdf, coverage=status)
        self.assertFalse(status["complete"])
        self.write("Separate", clips=[(25, 37, 110, 80)])
        self.assertEqual([hit["text"] for hit in self.inspect()], ["Separate"])

    def test_internal_clip_without_coarse_overlap_generates_a_focused_proof(self):
        self.write("Example", clips=[(20, 15, 91, 95)])
        status = {}
        audit = {"internal_clip_warnings": inspect_text_clips(self.page, pymupdf, coverage=status)}
        self.assertTrue(status["complete"])
        with tempfile.TemporaryDirectory() as folder:
            source, proof = Path(folder) / "input.pdf", Path(folder) / "proof.png"
            self.doc.save(source)
            self.assertEqual(render_text_collision_grid(source, audit, proof), str(proof))
            with Image.open(proof) as image:
                left = image.crop((14, 48, 274, 468)).convert("L")
                right = image.crop((274, 48, 534, 468)).convert("L")
                self.assertGreater(sum(left.histogram()[:45]), 3_000)
                self.assertLess(sum(right.histogram()[:45]), 500)

    def test_reused_form_is_only_reported_for_its_cropped_instance(self):
        with pymupdf.open() as source:
            form = source.new_page(width=200, height=120)
            form.insert_text((15, 50), "Boundaries", fontsize=15)
            self.page.show_pdf_page(pymupdf.Rect(10, 20, 80, 120), source, 0,
                                    clip=pymupdf.Rect(0, 0, 70, 100))
            self.page.show_pdf_page(pymupdf.Rect(90, 20, 230, 120), source, 0)
        hits = self.inspect()
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["text"], "Boundaries")
        self.assertEqual(hits[0]["clip_rect_pt"], [10, 20, 80, 120])
        self.assertEqual(hits[0]["edge"], "right")

    def test_missing_binding_and_empty_page_abstain(self):
        self.assertEqual(self.inspect(), [])
        self.assertEqual(inspect_text_clips(self.page, object()), [])
