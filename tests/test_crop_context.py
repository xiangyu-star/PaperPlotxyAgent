"""Source context is independent of the model-selected panel extent."""
import json
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from PIL import Image, ImageDraw, ImageFont

from tools.crop_context import source_context, print_scale
from tools.visual_critic import SCORE_FLOORS, critique_figure_pair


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

    def test_pdf_clip_matches_requested_page_and_reports_boundary_words(self):
        import pymupdf
        source = self.work / "paper.pdf"
        with pymupdf.open() as doc:
            doc.new_page(width=160, height=120)
            page = doc.new_page(width=160, height=120)
            page.insert_text((10, 30), "Expression", fontsize=12)
            page.draw_rect((40, 50, 100, 80), fill=(0.2, 0.4, 0.7))
            doc.save(source)
        with pymupdf.open(source) as doc:
            doc[1].get_pixmap(matrix=pymupdf.Matrix(4, 4),
                              clip=pymupdf.Rect(30, 10, 110, 100)).save(self.reference)
        dest = self.root / "check.png"
        outside = self.root / "other.pdf"
        outside.write_bytes(source.read_bytes())
        self.assertFalse(source_context(self.work, self.reference, dest, [(source, 1), (outside, 2)]))
        result = source_context(self.work, self.reference, dest, [(source, 2)])
        self.assertEqual(result["crop_pt"], [30, 10, 110, 100])
        self.assertEqual(result["page"], 2)
        self.assertEqual([row["word"] for row in result["boundary_words"]], ["Expression"])
        self.assertAlmostEqual(result["scale_estimates"]["placed_width_mm"], 28.22)
        mock = Mock()
        mock.analyze_images_prompt.return_value = json.dumps({
            "verdict": "PASS", "overall_score": 97, "reference_extent": "complete"})
        review = critique_figure_pair(provider=mock, generated_image=self.reference,
            reference_image=self.reference, output_dir=self.work / "visual_audit",
            source_dir=self.work, pdf_pages=[(source, 2)])
        self.assertEqual(review["reference_extent"], "incomplete")
        self.assertEqual(review["convergence_status"], "REFINING")

    def test_honors_embedded_dpi_and_clip_specific_antialiasing(self):
        import pymupdf
        from tools.crop_context import _match
        path = self.work / "test.pdf"
        with pymupdf.open() as doc:
            page = doc.new_page(width=140, height=110)
            page.insert_text((15, 29), "Subjects", fontsize=10)
            page.draw_rect((24, 38, 99, 78), fill=(.4, .7, .2))
            doc.save(path)
        with pymupdf.open(path) as doc:
            page = doc[0]
            panel = page.get_pixmap(dpi=450, clip=pymupdf.Rect(10, 12, 110, 90))
            panel.save(self.reference)
        result = source_context(self.work, self.reference, self.root / "margin.png", [(path, 1)])
        self.assertEqual(result["crop_xyxy"], [62, 75, 688, 563])
        clipped = self.sheet.crop((61, 15, 197, 180))
        parent = self.sheet.copy()
        parent.putpixel((62, 19), (254, 254, 254))
        self.assertIsNone(_match(parent, clipped))
        self.assertEqual(_match(parent, clipped, lambda box: self.sheet.crop(box)), (61, 15, 197, 180))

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

    def test_isolated_raster_ink_requires_a_verified_context_and_is_never_erased(self):
        source = (self.work / "sheet.png").resolve()
        dest = self.root / "context.png"
        sheet = Image.new("RGB", (640, 590), "white")
        drawing = ImageDraw.Draw(sheet)
        drawing.ellipse((72, 90, 426, 465), outline="purple", width=6)
        drawing.rectangle((0, 0, 3, 15), fill="black")
        drawing.rectangle((0, 0, 10, 2), fill="black")
        drawing.rectangle((0, 7, 8, 9), fill="black")
        for kind in ("isolated", "nearby", "color", "solid"):
            page = sheet.copy()
            pen = ImageDraw.Draw(page)
            if kind == "nearby":
                pen.rectangle((20, 4, 26, 10), fill="black")
            if kind == "color":
                pen.line((0, 0, 0, 8), fill="red")
            if kind == "solid":
                pen.rectangle((0, 0, 12, 18), fill="black")
            page.save(source)
            page.crop((0, 0, 480, 480)).save(self.reference)
            before = self.reference.read_bytes()
            receipt = {source: sha256(source.read_bytes()).hexdigest()}
            self.assertNotIn("panel_letter_candidate", source_context(self.work, self.reference, dest))
            result = source_context(self.work, self.reference, dest, raster_sources=receipt)
            self.assertEqual(result["source"], "sheet.png")
            if kind == "isolated":
                candidate = result["panel_letter_candidate"]
                self.assertEqual(candidate["local_xyxy"], [0, 0, 11, 16])
                self.assertNotIn("letter", candidate)
            else:
                self.assertNotIn("panel_letter_candidate", result)
            self.assertEqual(self.reference.read_bytes(), before)

    def test_registered_white_corner_exposes_intact_source_without_assuming_a_letter(self):
        source = (self.work / "full.png").resolve()
        # A nonzero crop origin is different from the local change rectangle.
        box = (50, 12, 220, 190)
        ink = ImageDraw.Draw(self.sheet)
        ink.rectangle((50, 12, 56, 19), fill="black")
        self.sheet.save(source)
        panel = self.sheet.crop(box)
        ImageDraw.Draw(panel).rectangle((0, 0, 6, 7), fill="white")
        panel.save(self.reference)
        before = self.reference.read_bytes()
        dest = self.root / "margin.png"
        digest = sha256(source.read_bytes()).hexdigest()
        for receipts in (None, {source: "0"*64}, {self.root/"elsewhere.png": digest}):
            self.assertFalse(source_context(self.work, self.reference, dest, raster_sources=receipts))
        actual = source_context(self.work, self.reference, dest, raster_sources={source: digest})
        self.assertEqual(actual["crop_xyxy"], list(box))
        self.assertEqual(actual["white_edge_change_xyxy"], [0, 0, 7, 8])
        self.assertNotIn("omitted_panel_letter", actual)
        self.assertEqual(self.reference.read_bytes(), before)
        self.assertEqual(sha256(source.read_bytes()).hexdigest(), digest)
        self.assertTrue(dest.is_file())

        mock = Mock()
        mock.analyze_images_prompt.return_value = json.dumps({
            "verdict": "PASS", "overall_score": 99, "reference_extent": "incomplete"})
        review = critique_figure_pair(provider=mock, generated_image=self.reference,
            reference_image=self.reference, output_dir=self.work / "visual_audit",
            source_dir=self.work, raster_sources={source: digest})
        self.assertEqual(review["reference_extent"], "incomplete")
        self.assertNotEqual(review["verdict"], "PASS")
        self.assertIn("corner was whitened", str(mock.analyze_images_prompt.call_args))

    def test_corner_receipt_does_not_allow_interior_nonwhite_large_or_ambiguous_edits(self):
        source = (self.work / "full.png").resolve()
        dest = self.root / "context.png"
        for mode in ["interior", "color", "wide", "ambiguous", "replaced"]:
            with self.subTest(mode=mode):
                image = self.sheet.copy()
                box = (50, 12, 220, 190)
                width = 20 if mode == "wide" else 6
                ImageDraw.Draw(image).rectangle((50, 12, 50 + width, 19), fill="black")
                panel = image.crop(box)
                ImageDraw.Draw(panel).rectangle((0, 0, width, 7), fill="white")
                if mode == "interior":
                    panel.putpixel((95, 90), (40, 70, 90))
                if mode == "color":
                    panel.putpixel((0, 0), (255, 254, 255))
                if mode == "ambiguous":
                    twin = Image.new("RGB", (680, 220), "white")
                    twin.paste(image)
                    twin.paste(image, (340, 0))
                    image = twin
                image.save(source)
                digest = sha256(source.read_bytes()).hexdigest()
                if mode == "replaced":
                    image.putpixel((51, 13), (0, 50, 50))
                    image.save(source)
                panel.save(self.reference)
                self.assertFalse(source_context(self.work, self.reference, dest,
                                                raster_sources={source: digest}))

    def test_verify_omitted_pdf_panel_letter_without_accepting_other_changes(self):
        import pymupdf
        source = self.work / "source.pdf"
        with pymupdf.open() as doc:
            page = doc.new_page(width=260, height=180)
            page.insert_text((15, 23), "B", fontsize=11)
            page.insert_text((75, 35), "Cohort", fontsize=11)
            page.draw_rect((44, 62, 200, 125), fill=(.3, .45, .6))
            doc.save(source)
        with pymupdf.open(source) as doc:
            page = doc[0]
            pix = page.get_pixmap(matrix=pymupdf.Matrix(3, 3), clip=pymupdf.Rect(10, 10, 235, 160))
            panel = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        ImageDraw.Draw(panel).rectangle((9, 3, 42, 43), fill="white")
        panel.save(self.reference)
        path = self.root / "margin.png"
        actual = source_context(self.work, self.reference, path, [(source, 1)])
        self.assertEqual(actual["omitted_panel_letter"], "B")
        self.assertEqual(actual["crop_pt"], [10, 10, 235, 160])
        with Image.open(path) as context:
            self.assertLess(context.crop((52, 50, 89, 86)).convert("L").getextrema()[0], 90)
        panel.putpixel((195, 303), (255, 255, 255))
        panel.save(self.reference)
        self.assertFalse(source_context(self.work, self.reference, path, [(source, 1)]))

    def test_overprinted_corner_tags_use_the_clipped_pixmap_origin(self):
        import pymupdf

        for text in ("O.", "(A)", "b"):
            with self.subTest(text=text):
                source = self.work / "panels.pdf"
                with pymupdf.open() as doc:
                    page = doc.new_page(width=320, height=240)
                    for offset in (0, .08):
                        page.insert_text((37 + offset, 34), text, fontsize=11)
                    page.draw_rect((84, 75, 256, 140), fill=(.3, .4, .7))
                    page.draw_line((90, 78), (242, 135), color=(1, 1, 1), width=2)
                    doc.save(source)
                with pymupdf.open(source) as doc:
                    pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(4, 4),
                                            clip=pymupdf.Rect(32.2, 19.6, 282, 202))
                pix.save(self.reference)
                original = self.reference.read_bytes()
                dest = self.root / "context.png"
                result = source_context(self.work, self.reference, dest, [(source, 1)])
                candidate = result["panel_letter_candidate"]
                self.assertEqual(self.reference.read_bytes(), original)
                self.assertEqual(candidate["text"], text)
                local = candidate["local_xyxy"]
                absolute = candidate["pixmap_xyxy"]
                self.assertEqual(absolute, [n + d for n, d in zip(local, [pix.x, pix.y] * 2)])
                self.assertIn("set_rect", candidate["note"])
                # A local rectangle misses the tag on a nonzero-origin pixmap.
                pix.set_rect(pymupdf.IRect(local), (255, 255, 255))
                self.assertEqual(pix.tobytes("png"), original)
                pix.set_rect(pymupdf.IRect(absolute), (255, 255, 255))
                pix.save(self.reference)
                clean = source_context(self.work, self.reference, dest, [(source, 1)])
                self.assertEqual(clean["omitted_panel_letter"], text.strip("()."))
                self.assertNotIn("panel_letter_candidate", clean)
                self.assertEqual(clean["crop_xyxy"], result["crop_xyxy"])

    def test_tag_must_be_isolated_upright_and_outside_the_plot(self):
        import pymupdf
        from tools.crop_context import _corner_letter

        for text, pos, angle, mark in [
            ("O. species", (15, 23), 0, False),
            ("A+", (15, 23), 0, False),
            ("(AB)", (15, 23), 0, False),
            ("1.", (15, 23), 0, False),
            ("y", (24, 23), 90, False),
            ("x", (117, 88), 0, False),
            ("B", (15, 23), 0, True),
        ]:
            with self.subTest(text=text), pymupdf.open() as doc:
                page = doc.new_page(width=260, height=180)
                page.insert_text(pos, text, fontsize=11, rotate=angle)
                if mark:
                    page.draw_line((14, 24), (66, 24))
                pix = page.get_pixmap(matrix=pymupdf.Matrix(3, 3), clip=pymupdf.Rect(10, 10, 235, 160))
                image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                self.assertIsNone(_corner_letter(page, 3, tuple(pix.irect), image))

    def test_tag_recheck_rejects_partial_erasure_and_unrelated_pixel_change(self):
        import pymupdf
        from tools.crop_context import _corner_letter, _omitted_letter

        with pymupdf.open() as doc:
            page = doc.new_page(width=260, height=180)
            page.insert_text((15, 23), "A.", fontsize=11)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(3, 3), clip=pymupdf.Rect(10, 10, 235, 160))
            bounds = tuple(pix.irect)
            image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            x0, y0, x1, y1 = _corner_letter(page, 3, bounds, image)["local_xyxy"]
            edited = image.copy()
            edited.paste("white", (x0, y0, x1 - 2, y1))
            self.assertIsNone(_omitted_letter(page, 3, bounds, image, edited))
            edited.paste("white", (x0, y0, x1, y1))
            edited.putpixel((x1 + 1, y1), (254, 254, 254))
            self.assertIsNone(_omitted_letter(page, 3, bounds, image, edited))

    def test_white_edge_exclusion_restores_intact_context_and_does_not_verify_interior_changes(self):
        import pymupdf
        path = self.work / "panels.pdf"
        with pymupdf.open() as doc:
            page = doc.new_page(width=180, height=140)
            page.draw_rect((111, 5, 126, 15), fill=(0, .8, 0))
            page.draw_rect((122, 17, 134, 23), fill=(1, .5, 0))
            page.draw_rect((28, 45, 94, 96), fill=(.3, .3, .7))
            page.draw_line((30, 48), (90, 94), color=(1, 1, 1), width=2)
            doc.save(path)
        with pymupdf.open(path) as doc:
            pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(2, 2), clip=pymupdf.Rect(10, 10, 140, 120))
            panel = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        draw = ImageDraw.Draw(panel)
        draw.rectangle((206, 0, 259, 12), fill="white")
        draw.rectangle((220, 13, 259, 31), fill="white")
        panel.save(self.reference)
        dest = self.root / "context.png"
        result = source_context(self.work, self.reference, dest, [(path, 1)])
        self.assertEqual(result["crop_pt"], [10, 10, 140, 120])
        self.assertIn("white_edge_change_xyxy", result)
        with Image.open(dest) as original:
            self.assertEqual(original.getpixel((250, 35)), (0, 204, 0))
        for xy, color in [((80, 118), (255, 255, 255)), ((252, 5), (255, 0, 0))]:
            changed = panel.copy()
            changed.putpixel(xy, color)
            changed.save(self.reference)
            self.assertFalse(source_context(self.work, self.reference, dest, [(path, 1)]))

    def test_rotated_pdf_axis_title_just_outside_crop_is_advisory(self):
        import pymupdf

        source = self.work / "paired_panels.pdf"
        with pymupdf.open() as doc:
            page = doc.new_page(width=260, height=230)
            page.draw_rect((80, 55, 200, 180), fill=(.3, .4, .6))
            page.draw_line((90, 70), (190, 165), color=(1, 1, 1), width=2)
            page.insert_text((53, 159), "Percentage of cells", fontsize=11, rotate=90)
            page.insert_text((19, 165), "Adjacent panel axis", fontsize=11, rotate=90)
            page.insert_text((63, 24), "b", fontsize=13)
            page.insert_text((188, 23), "Next panel", fontsize=11)
            doc.save(source)
        with pymupdf.open(source) as doc:
            doc[0].get_pixmap(matrix=pymupdf.Matrix(3, 3),
                              clip=pymupdf.Rect(62, 30, 216, 198)).save(self.reference)

        result = source_context(self.work, self.reference, self.root / "margin.png", [(source, 1)])
        self.assertEqual(result["boundary_words"], [])
        self.assertEqual([(line["edge"], line["text"]) for line in result["outside_text"]],
                         [("left", "Percentage of cells")])
        provider = Mock()
        for round_index, extent in enumerate(("complete", "incomplete"), 1):
            provider.analyze_images_prompt.return_value = json.dumps({
                "verdict": "PASS", "overall_score": 97, "reference_extent": extent,
                "dimension_scores": dict(SCORE_FLOORS), "blocking_defects": [],
            })
            review = critique_figure_pair(
                provider=provider, generated_image=self.reference, reference_image=self.reference,
                output_dir=self.work / "visual_audit", round_index=round_index,
                source_dir=self.work, pdf_pages=[(source, 1)],
            )
            self.assertEqual(review["reference_extent"], extent)
            self.assertEqual(review["verdict"], "PASS" if extent == "complete" else "NEEDS_REFINEMENT")
            prompt = provider.analyze_images_prompt.call_args.kwargs["user_prompt"]
            self.assertIn("Percentage of cells", prompt)
            self.assertIn("which panel the feature belongs to", prompt)
            self.assertNotIn("Adjacent panel axis", prompt)

    def test_raster_highlights_centered_margin_ink_without_neighbor_stroke_or_corner_tag(self):
        sheet = Image.new("RGB", (420, 320), "white")
        draw = ImageDraw.Draw(sheet)
        draw.rectangle((125, 48, 327, 240), fill="#6c8dbd", outline="black")
        draw.line((142, 70, 302, 223), fill="white", width=4)
        draw.line((348, 0, 348, 319), fill="black", width=3)
        font = ImageFont.load_default(size=15)
        draw.text((65, 12), "b", fill="black", font=font)
        label = Image.new("RGB", (120, 20), "white")
        ImageDraw.Draw(label).text((2, 2), "Percentage of cells", fill="black", font=font)
        sheet.paste(label.transpose(Image.Transpose.ROTATE_90), (55, 82))
        sheet.save(self.work / "full.png")
        sheet.crop((78, 24, 340, 283)).save(self.reference)
        result = source_context(self.work, self.reference, self.root / "margin.png")
        self.assertEqual(len(result["outside_ink"]), 1)
        hit = result["outside_ink"][0]
        self.assertEqual(hit["edge"], "left")
        self.assertTrue(55 <= hit["bbox_px"][0] < hit["bbox_px"][2] <= 75)
        self.assertTrue(82 <= hit["bbox_px"][1] < hit["bbox_px"][3] <= 202)

    def test_high_score_cannot_pass_with_missing_title(self):
        mock = Mock()
        for i, extent in enumerate(["incomplete", "uncertain", None, "complete"], 1):
            mock.analyze_images_prompt.return_value = json.dumps({
                "verdict": "PASS", "overall_score": 97, "reference_extent": extent,
                "dimension_scores": dict(SCORE_FLOORS),
                "blocking_defects": [], "expected_data_differences": ["counts"]})
            result = critique_figure_pair(provider=mock, generated_image=self.reference,
                reference_image=self.reference, output_dir=self.work / "visual_audit",
                round_index=i, source_dir=self.work)
            self.assertEqual(result["convergence_status"] == "PASSED", extent == "complete")
            self.assertIn("source_context", result["artifacts"])
            if extent != "complete":
                self.assertEqual(result["blocking_defects"][0]["id"], "V_REFERENCE_EXTENT")

    def test_readable_style_variation_can_pass_first_review_but_never_override_blockers(self):
        mock = Mock()
        style = ("labels_and_typography", "color_palette_and_opacity", "axes_ticks_and_line_weights")
        dims = {**SCORE_FLOORS, **dict.fromkeys(style, 80)}
        for i, (score, changes, blockers, passed) in enumerate([
            (85, {}, [], True), (84, {}, [], False),
            (93, {"global_orientation_and_geometry": 87}, [], False),
            (93, {"tracks_and_layers_hierarchy": 87}, [], False),
            (93, {"annotations_and_significance": 85}, [], False),
            (93, {"cleanliness_and_no_corner_tag": 94}, [], False),
            (96, {}, [{"id": "wrong_sum", "category": "tracks_and_layers_hierarchy"}], False),
            *((96, {k: 79}, [], False) for k in style),
        ], 1):
            mock.analyze_images_prompt.return_value = json.dumps({
                "verdict": "PASS", "overall_score": score,
                "dimension_scores": {**dims, **changes}, "blocking_defects": blockers,
                "minor_polish": ["slightly different tint"]})
            result = critique_figure_pair(provider=mock, generated_image=self.reference,
                reference_image=self.reference, output_dir=self.work / "visual_audit", round_index=i)
            self.assertEqual(result["convergence_status"] == "PASSED", passed)
            self.assertEqual(result["acceptance_thresholds"], {"overall": 85, "dimensions": SCORE_FLOORS})
            self.assertEqual(result["minor_polish"], ["slightly different tint"])

    def test_low_or_missing_dimension_cannot_hide_behind_overall(self):
        mock = Mock()
        for i, (key, value) in enumerate([("labels_and_typography", 52),
                                          ("axes_ticks_and_line_weights", 22),
                                          ("color_palette_and_opacity", None),
                                          ("annotations_and_significance", "unscored"),
                                          ("tracks_and_layers_hierarchy", 130)], 3):
            mock.analyze_images_prompt.return_value = json.dumps({
                "verdict": "PASS", "overall_score": 99,
                "dimension_scores": {**SCORE_FLOORS, key: value}, "blocking_defects": []})
            result = critique_figure_pair(provider=mock, generated_image=self.reference,
                reference_image=self.reference, output_dir=self.work / "visual_audit", round_index=i)
            self.assertIn(key, result["below_minimum"] + result["invalid_review_fields"])
            self.assertEqual(result["convergence_status"], "REFINING")
            self.assertEqual(result["verdict"], "NEEDS_REFINEMENT")
            self.assertTrue(result["blocking_defects"])

    def test_local_evidence_survives_vision_error_without_verdict(self):
        from providers.llm_provider import APIError
        mock = Mock()
        mock.analyze_images_prompt.side_effect = APIError("private body")
        audit = self.work / "visual_audit"
        with self.assertRaises(APIError) as err:
            critique_figure_pair(provider=mock, generated_image=self.reference,
                reference_image=self.reference, output_dir=audit, round_index=1)
        local = json.loads((audit / "round_1/local_diagnostics.json").read_bytes())
        self.assertEqual(local, err.exception.local_diagnostics)
        self.assertIn("orientation", local["metrics"])
        self.assertIn("text_collision_audit", local)
        self.assertNotIn("private body", str(local))
        self.assertNotIn("verdict", local)
        self.assertFalse(list(audit.rglob("critique_*.json")))

    def test_round_number_and_repeated_previews_are_not_convergence(self):
        provider = Mock()
        provider.analyze_images_prompt.return_value = json.dumps({
            "verdict": "NEEDS_REFINEMENT", "overall_score": 92,
            "dimension_scores": dict(SCORE_FLOORS), "blocking_defects": []})
        generated = self.root / "preview.png"
        statuses = []
        for i, color in enumerate(["red", "red", "green", "blue"], 30):
            Image.new("RGB", (150, 240), color).save(generated)
            result = critique_figure_pair(provider=provider, generated_image=generated,
                reference_image=self.reference, output_dir=self.work / "visual_audit", round_index=i)
            statuses.append(result["convergence_status"])
        self.assertEqual(statuses, ["REFINING"] * 3 + ["CONVERGED_READY_FOR_RELEASE"])
        Image.new("RGB", (150, 240), "yellow").save(self.reference)
        result = critique_figure_pair(provider=provider, generated_image=generated,
            reference_image=self.reference, output_dir=self.work / "visual_audit", round_index=34)
        self.assertEqual(result["convergence_status"], "REFINING")
