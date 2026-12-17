"""Review snapshots belong to one case and have no release authority."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from agent.react_tool_agent import build_default_registry
from tools.visual_candidates import RenderSources, archive_candidate, matches_review_inputs
from tools.text_retention import TextBaseline


class CandidateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.case = Path(temp.name).resolve() / "jobs" / "trial"
        self.package = self.case / "package"
        self.audit = self.case / "_work/visual_audit"
        self.png, self.pdf, self.ref = ("example_output/preview.png", "example_output/preview.pdf",
                                       "figure_ref/original_figure.png")
        for name in (self.png, self.pdf, self.ref, "main.R", "plot.R", "backend_contract.json",
                     "example_input/table.tsv"):
            file = self.package / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(name.encode())
        self.table = self.package / "example_input/table.tsv"

    def test_changed_implementation_requires_the_same_observed_pair(self):
        tracker = RenderSources()
        for ext in (".R", ".py"):
            if ext == ".py":
                for stem in ("main", "plot"):
                    (self.package / f"{stem}.R").rename(self.package / f"{stem}.py")
            plot = self.package / f"plot{ext}"
            tracker.remember(self.package)
            prior = plot.read_bytes()
            plot.write_bytes(prior + b" revision")
            self.assertEqual(tracker.changed(self.package), [plot.name])
            self.assertFalse(tracker.changed(self.case / "other/package"))
            plot.write_bytes(prior)
            self.assertFalse(tracker.changed(self.package))
            self.table.write_bytes(b"changed source " + ext.encode())
            self.assertEqual(tracker.changed(self.package), ["example_input"])
            (self.package / self.pdf).write_bytes(b"detached output " + ext.encode())
            self.assertFalse(tracker.changed(self.package))
        self.table.unlink()
        tracker.remember(self.package)
        self.assertFalse(tracker.changed(self.package))

    def test_review_preserves_support_code_and_detects_changed_scripts(self):
        tracker = RenderSources()
        entry = self.package / "main.R"
        for index, ext in enumerate((".R", ".py"), 1):
            if ext == ".py":
                for stem in ("main", "plot"):
                    (self.package / f"{stem}.R").rename(self.package / f"{stem}.py")
                entry = self.package / "main.py"
            helper = self.package / ("source_core" + ext)
            tracker.remember(self.package, default_entry=entry)
            helper.write_bytes(b"helper implementation text")
            self.assertEqual(tracker.changed(self.package, edited=helper), [helper.name])
            self.assertEqual(tracker.changed(self.package), [helper.name])
            self.assertIsNone(tracker.unfinished_plot(self.package))
            tracker.remember(self.package, default_entry=entry)
            folder, review = self.review(index)
            review.update(archive_candidate(self.package, folder, review))
            self.assertTrue(matches_review_inputs(self.package, review))
            self.assertEqual((folder / "candidate" / helper.name).read_bytes(), helper.read_bytes())
            self.assertNotIn("helper implementation text", json.dumps(review))
            helper.write_bytes(b"revised")
            self.assertFalse(matches_review_inputs(self.package, review))
            self.assertEqual(tracker.changed(self.package), [helper.name])
            self.assertIsNone(tracker.unfinished_plot(self.package))
            helper.unlink()
            self.assertEqual(tracker.changed(self.package), [helper.name])
            self.assertFalse(matches_review_inputs(self.package, review))

    def test_reject_unsafe_or_unrelated_candidate_paths_and_tampered_helpers(self):
        from tools.visual_candidates import _valid_files
        core = {"main.R", "plot.R", "backend_contract.json", self.pdf, self.png}
        for name in ("../x.R", "nested/a.R", r"..\bad.py", ".hidden.R", "x.txt", "x.py:payload",
                     "plot.r", "/tmp/x.R", "example_input/settings.R", "bad.py\n"):
            self.assertFalse(_valid_files(core | {name}), name)
        self.assertFalse(_valid_files(core | {f"helper{i}.py" for i in range(9)}))
        (self.package / "core.R").write_text("core")
        (self.package / "notes.txt").write_text("exclude")
        first = self.save(1)
        path = self.case / first["path"]
        self.assertFalse((path / "notes.txt").exists())
        (path / "core.R").write_text("unreviewed")
        (self.package / self.png).write_bytes(b"next")
        self.assertNotIn("previous_path", self.save(2))

    def test_unfinished_plot_requires_the_same_default_and_no_other_changes(self):
        tracker = RenderSources()
        for ext in (".R", ".py"):
            if ext == ".py":
                for stem in ("main", "plot"):
                    (self.package / f"{stem}.R").rename(self.package / f"{stem}.py")
            main = self.package / ("main" + ext)
            plot = self.package / ("plot" + ext)
            for entry in (None, plot, self.case / "_work" / main.name, main):
                tracker.remember(self.package, default_entry=entry)
                self.assertIsNone(tracker.unfinished_plot(self.package))
                plot.write_bytes(plot.read_bytes() + b" edit")
                self.assertEqual(tracker.unfinished_plot(self.package), main if entry == main else None)
            for other in (main, self.table, self.package / "backend_contract.json",
                          self.package / self.png, self.package / self.pdf):
                before = other.read_bytes()
                other.write_bytes(before + b" change")
                self.assertIsNone(tracker.unfinished_plot(self.package))
                other.write_bytes(before)
            tracker.begin_script(self.case / "_work" / main.name)
            self.assertEqual(tracker.unfinished_plot(self.package), main)
            tracker.begin_script(main)
            self.assertIsNone(tracker.unfinished_plot(self.package))

    def test_final_settings_edits_require_matching_literals_and_an_unchanged_entry(self):
        tracker = RenderSources()
        contract = self.package / "backend_contract.json"
        for ext in (".R", ".py"):
            if ext == ".py":
                for stem in ("main", "plot"):
                    (self.package / f"{stem}.R").rename(self.package / f"{stem}.py")
            entry = self.package / ("main" + ext)
            plot = self.package / ("plot" + ext)

            def settings(value, extra="", target="preview", run="render(settings)", value_expr=None):
                data = {"name": "label_pt", "type": "number", "default": value}
                contract.write_text(json.dumps({"target": target, "parameters": [data]}))
                literal = value_expr or str(value)
                block = (f"settings <- list(\n  # label\n  label_pt = {literal}{extra}\n)\n"
                         if ext == ".R" else f'settings = {{\n  "label_pt": {literal}{extra}\n}}\n')
                entry.write_text(block + run + "\n")

            settings(6)
            tracker.remember(self.package, default_entry=entry)
            settings(7)
            self.assertEqual(tracker.unfinished_plot(self.package), entry)
            plot.write_text("new layout")
            self.assertEqual(tracker.unfinished_plot(self.package), entry)
            for change in ({"target": "another_output"}, {"run": "run_other_task()"},
                           {"extra": ",\n  label_pt = 7"}, {"value_expr": "5 + 2"},
                           {"value_expr": "8"}, {"value_expr": "True"}):
                settings(7, **change)
                self.assertIsNone(tracker.unfinished_plot(self.package), change)
            settings(7)
            old = self.table.read_bytes()
            self.table.write_bytes(b"unreviewed input")
            self.assertIsNone(tracker.unfinished_plot(self.package))
            self.table.write_bytes(old)
            self.assertEqual(tracker.unfinished_plot(self.package), entry)
            tracker.begin_script(entry)
            self.assertIsNone(tracker.unfinished_plot(self.package))

    def test_redraw_can_replace_a_literal_control_but_not_change_computation(self):
        tracker = RenderSources()
        entry = self.package / "main.R"
        plot = self.package / "plot.R"

        def settings(name, line):
            p = [{"name": name, "default": "#123456"}, {"name": "labels", "default": ["X", "Y"]},
                 {"name": "titles", "default": False}]
            (self.package / "backend_contract.json").write_text(json.dumps({"parameters": p}))
            entry.write_text("read_options <- function() {\n  list(\n"
                             f'    {line},\n    labels = c("X", "Y"),\n    titles = FALSE\n  )\n}}\n')

        settings("fill", 'fill = "#123456"')
        tracker.remember(self.package, default_entry=entry)
        settings("stroke", 'stroke = "#123456"')
        plot.write_text("draw_stroke()")
        self.assertEqual(tracker.unfinished_plot(self.package), entry)
        settings("stroke", 'stroke = compute_color()')
        self.assertIsNone(tracker.unfinished_plot(self.package))

    @patch("agent.react_tool_agent.critique_figure_pair", return_value={"ok": True})
    @patch("agent.react_tool_agent.audit_pdf_text_collisions", return_value={"available": False})
    @patch("agent.react_tool_agent.run_script")
    def test_do_not_spend_a_visual_turn_on_a_previous_default_after_edits(self, run, audit, critique):
        root = self.case.parents[1]
        skill = root / ".agents/skills/paper-figure-reproduction-backend"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        registry = build_default_registry(root, provider=Mock())
        registry.active_work = self.case / "_work"
        registry.active_work.mkdir()
        script = registry.active_work / "plot.py"
        script.touch()

        def execute(name, **kw):
            return json.loads(registry.execute(name, kw))

        def render(*args, **kwargs):
            for name in (self.png, self.pdf):
                (self.package / name).write_bytes(b"default" * (run.call_count + 1))
            return Mock(returncode=0, stdout="", stderr="")

        def review():
            return execute("visual_critique_figures", generated_image=str(self.package / self.png),
                           reference_image=str(self.package / self.ref), output_dir=str(self.audit))

        run.side_effect = render
        self.assertTrue(execute("run_job_script", script_path=str(script))["ok"])
        trial = execute("write_job_file", rel_path=str(script), content="# local comparison")
        self.assertNotIn("preview_notice", trial)
        write = execute("write_job_file", rel_path=str(self.package / "plot.R"), content="# altered")
        self.assertIn("preview_notice", write)
        self.assertEqual(review()["failure_kind"], "outdated_default_render")
        self.assertFalse(self.audit.exists())
        run.side_effect = None
        run.return_value = Mock(returncode=1, stdout="", stderr="invalid")
        self.assertFalse(execute("run_job_script", script_path=str(script))["ok"])
        self.assertEqual(review()["changed"], ["plot.R"])
        critique.assert_not_called()
        run.side_effect = render
        self.assertTrue(execute("run_job_script", script_path=str(script))["ok"])
        self.assertTrue(review()["ok"])
        critique.assert_called_once()

    def review(self, n, collisions=4, clipped=0, labels=98, geometry=90, layers=90):
        folder = self.audit / f"round_{n}"
        folder.mkdir(parents=True, exist_ok=True)
        receipt = {"ok": True, "round_index": n,
                   "reviewed_files": {k: hashlib.sha256((self.package / k).read_bytes()).hexdigest()
                                      for k in (self.png, self.pdf, self.ref)},
                   "dimension_scores": {"global_orientation_and_geometry": geometry,
                                        "tracks_and_layers_hierarchy": layers},
                   "text_collision_audit": {"available": True, "total_labels": labels,
                                            "collision_count": collisions, "clipped_count": clipped}}
        return folder, receipt

    def save(self, n, **kw):
        return archive_candidate(self.package, *self.review(n, **kw))["visual_candidate"]

    def _page(self, titles=("Outer title", "Inner title", "Third title", "Last title"),
              size=14, body=90, words="ordinary", hidden=False):
        import pymupdf
        with pymupdf.open() as doc:
            page = doc.new_page()
            for i, text in enumerate(titles):
                page.insert_text((20+120*i, 30), text, fontsize=size, render_mode=3 if hidden else 0)
            for i in range(body):
                page.insert_text((15+120*(i%4), 60+12*(i//4)), words + str(i), fontsize=7)
            (self.package / self.pdf).write_bytes(doc.tobytes())

    def _baseline(self, n=1):
        folder, receipt = self.review(n)
        receipt.update(verdict="NEEDS_REFINEMENT")
        receipt.update(archive_candidate(self.package, folder, receipt))
        return receipt, TextBaseline.capture(self.package, receipt)

    def test_small_prominent_layer_can_disappear_in_a_dense_plot(self):
        self._page()
        receipt, prior = self._baseline()
        self.assertIsNotNone(prior)
        self.assertFalse(prior.compare(self.package))
        self._page(titles=())
        warning = prior.compare(self.package)
        self.assertEqual(warning["review_round"], 1)
        self.assertGreater(warning["missing_letter_matches"], 20)
        self.assertNotIn("Outer title", json.dumps(warning))
        self.assertNotIn("verdict", warning)
        self.assertIsNone(TextBaseline.capture(self.package, receipt))
        self._page(hidden=True)
        self.assertTrue(prior.compare(self.package))
        self._page(titles=(), words="different")
        self.assertFalse(prior.compare(self.package))
        self._page(titles=(), body=12)
        self.assertFalse(prior.compare(self.package))

    def test_title_case_size_reflow_and_numeric_ticks_are_not_layer_loss(self):
        self._page()
        _, prior = self._baseline()
        for titles in [("OUTER TITLE inner title", "THIRD", "TITLE LAST TITLE"),
                       ("Outer title", "Inner title", "Third title", "Last title", "200"),
                       ("Outer title", "Inner title", "Third title")]:
            self._page(titles=titles, size=7)
            self.assertFalse(prior.compare(self.package))
        self._page(body=87)
        self.assertFalse(prior.compare(self.package))
        self._page(titles=("a", "b", "c", "d"))
        self.assertIsNone(self._baseline(2)[1])

    def test_text_comparison_requires_the_same_review_inputs_and_reference(self):
        self._page()
        review, prior = self._baseline()
        for changed in ({"ok": False}, {"verdict": "PASS"}, {"round_index": 2},
                        {"visual_candidate": {}}, {"reviewed_files": {}}):
            self.assertIsNone(TextBaseline.capture(self.package, {**review, **changed}))
        self._page(titles=())
        self.assertFalse(prior.compare(self.case / "scratch"))
        for target in (self.table, self.package / self.ref):
            data = target.read_bytes()
            target.write_bytes(data+b"x")
            self.assertFalse(prior.compare(self.package))
            target.write_bytes(data)
        self.assertTrue(prior.compare(self.package))
        (self.package / self.pdf).write_bytes(b"not a PDF")
        self.assertFalse(prior.compare(self.package))

    def test_repeated_contacts_match_real_type_and_size_on_both_pages(self):
        import pymupdf
        from agent.revision_memory import RevisionMemory

        def page(*, size=5, family="helv", dx=0, duplicate=False):
            with pymupdf.open() as document:
                sheet = document.new_page()
                for i, label in enumerate(["Test-1", "Test2", "Test3", "Test4"] + ["X" + str(j) for j in range(30)]):
                    sheet.insert_text((30 + dx, 30 + 10*i), label, fontsize=size, fontname=family)
                if duplicate:
                    sheet.insert_text((140, 80), "Test2", fontsize=size, fontname=family)
                (self.package / self.pdf).write_bytes(document.tobytes())

        def audit(extra=(), **kw):
            samples = [{"text_a": name, "text_b": other} for name, other in
                       [("Test2", "Test\u22121"), ("Test3", "Test4"), ("NS", "0"), *extra]]
            ink = dict(available=True, label_count=34, contact_count=len(samples), examples=samples)
            return dict(available=True, total_labels=34, collision_count=0, clipped_count=0,
                        radial_capacity=dict(ink={**ink, **kw}))

        page()
        before, _ = self._baseline()
        before["text_collision_audit"] = audit()
        prior = TextBaseline.capture(self.package, before)
        self.assertIsNotNone(prior)
        self.assertEqual(prior.changes(self.package, audit()), {})
        page(dx=1)
        current = audit()
        current["radial_capacity"]["ink"]["examples"][0] = dict(text_a="Test-1", text_b="Test2")
        changes = prior.changes(self.package, current)
        self.assertEqual(set(changes), {"repeated_ink_contacts"})
        sample = changes["repeated_ink_contacts"]
        self.assertEqual((sample["same_type_and_size_pairs"], sample["median_size_pt"]), (2, 5))
        self.assertNotIn("Test2", json.dumps(sample))
        self.assertNotIn("verdict", sample)
        hint = RevisionMemory().preflight_hint({"ok": True, "pdf_preflight": {**current, **changes}})
        self.assertIn("2 对", hint)
        self.assertIn("circos_label_row", hint)
        for invalid in (None, {}, audit(available=False), audit(contact_count=0),
                        audit(examples=[]), audit(examples=[None, {"text_a": ["x"]}])):
            self.assertEqual(prior.changes(self.package, invalid), {})
        for args in ({"size": 5.15}, {"family": "cour"}, {"duplicate": True}):
            page(**args)
            self.assertEqual(prior.changes(self.package, current), {})
        page(dx=2)
        for path in (self.package / self.ref, self.table):
            old = path.read_bytes()
            path.write_bytes(old + b"x")
            self.assertFalse(prior.changes(self.package, current))
            path.write_bytes(old)
        self.assertIn("repeated_ink_contacts", prior.changes(self.package, current))

    @patch("agent.react_tool_agent.critique_figure_pair")
    @patch("agent.react_tool_agent.run_script")
    def test_render_preflight_catches_missing_headings_before_next_review(self, run, critique):
        root = self.case.parents[1]
        skill = root / ".agents/skills/paper-figure-reproduction-backend"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        registry = build_default_registry(root, provider=Mock())
        registry.active_work = self.case / "_work"
        registry.active_work.mkdir()
        script = registry.active_work / "plot.py"
        script.touch()
        self._page()

        def inspect(**kw):
            review, _ = self._baseline()
            (self.audit / "round_1/critique_round_1.json").write_text(json.dumps(review))
            return review

        def redraw(*args, **kwargs):
            self._page(titles=())
            return Mock(returncode=0, stdout="", stderr="")

        critique.side_effect = inspect
        run.side_effect = redraw
        review = json.loads(registry.execute("visual_critique_figures", {
            "generated_image": str(self.package / self.png), "reference_image": str(self.package / self.ref),
            "output_dir": str(self.audit)}))
        self.assertTrue(review["ok"], review)
        result = json.loads(registry.execute("run_job_script", {"script_path": str(script)}))
        self.assertIn("prominent_text_change", result["pdf_preflight"])
        critique.assert_called_once()

    def test_glyph_regression_uses_equal_coverage_and_never_turns_missing_ink_into_zero(self):
        def put(n, contacts, measured=97, **flags):
            (self.package / self.png).write_text(str(n))
            folder, receipt = self.review(n, collisions=0)
            receipt["text_collision_audit"]["radial_capacity"] = {
                "radial_labels": 96,
                "ink": {"available": True, "label_count": measured, "contact_count": contacts, **flags}}
            return archive_candidate(self.package, folder, receipt)["visual_candidate"]

        put(1, 0)
        self.assertIn("字形接触", put(2, 4)["regressions"][0])
        self.assertFalse(put(3, 5, measured=98)["regressions"])
        self.assertFalse(put(4, 6, measured=98, partial_coverage=True)["regressions"])
        self.assertFalse(put(5, 8, measured=98)["regressions"])
        self.assertFalse(put(6, 9, measured=30)["regressions"])

    def test_recoverable_copy_and_regression_advice_do_not_change_current_render(self):
        folder, receipt = self.review(1)
        before = json.dumps(receipt)
        first = archive_candidate(self.package, folder, receipt)["visual_candidate"]
        self.assertEqual(before, json.dumps(receipt))
        backup = self.case / first["path"]
        self.assertEqual({x.relative_to(backup).as_posix() for x in backup.rglob("*") if x.is_file()},
                         {"main.R", "plot.R", "backend_contract.json", self.png, self.pdf, "snapshot.json"})
        self.assertNotIn("example_input", (backup / "snapshot.json").read_text())
        self.assertNotIn("previous_path", first)
        for name in ("plot.R", self.png, self.pdf):
            (self.package / name).write_bytes(b"modified")
        second = self.save(2, labels=60, collisions=30, clipped=2, geometry=54, layers=41)
        self.assertEqual(second["previous_path"], first["path"])
        self.assertEqual(second["input_sha256"], first["input_sha256"])
        self.assertEqual(len(second["regressions"]), 5)
        self.assertIn("重新渲染", second["advice"])
        self.assertNotIn("verdict", second)
        for name in ("plot.R", self.png, self.pdf):
            self.assertEqual((backup / name).read_bytes(), name.encode())
            self.assertEqual((self.package / name).read_bytes(), b"modified")
        self.assertEqual(archive_candidate(self.package, *self.review(1)), {})
        self.assertEqual((backup / "plot.R").read_bytes(), b"plot.R")

    def test_slot_regression_requires_complete_counts_and_matching_candidate_grids(self):
        def put(n, count, key=None, observed=50, basis="paint_runs"):
            (self.package / self.png).write_text(str(n))
            folder, receipt = self.review(n, collisions=max(0, 12-n))
            match = {"input_items": 50}
            if key is None:
                match["angular_alignment"] = {"name_rays_measured": observed, "name_rays_in_own_slot": count}
            else:
                match["pdf_cell_allocation"] = {"grid_id": key*20, "radial_occupancy": {
                    "cells": 50, "measured_names": observed, "text_basis": basis, "cells_with_possible_ray": count}}
            receipt["text_collision_audit"]["membership_coverage"] = match
            return archive_candidate(self.package, folder, receipt)["visual_candidate"].get("regressions")

        put(1, 50)
        self.assertIn("对准本格", put(2, 48)[0])
        self.assertFalse(put(3, 40, observed=45))
        self.assertFalse(put(4, 50, "a"))
        self.assertIn("有名称指向", put(5, 40, "a")[0])
        self.assertFalse(put(6, 34, "b"))
        self.assertFalse(put(7, 26, "b", basis="pdf_lines"))
        self.assertFalse(put(8, 21, "b", observed=49, basis="pdf_lines"))

    def test_python_small_variations_or_same_png_are_not_regression(self):
        for stem in ("main", "plot"):
            (self.package / f"{stem}.R").rename(self.package / f"{stem}.py")
        first = self.save(1)
        self.assertTrue((self.case / first["path"] / "plot.py").is_file())
        (self.package / self.pdf).write_bytes(b"other metadata")
        self.assertNotIn("previous_path", self.save(2, geometry=40))
        (self.package / self.png).write_bytes(b"new render")
        result = self.save(3, collisions=5, geometry=37, layers=86)
        self.assertEqual(result["previous_round"], 2)
        self.assertEqual(result["regressions"], [])
        self.assertNotIn("advice", result)

    def test_do_not_transfer_advice_between_sources_or_inputs(self):
        self.save(1)
        (self.package / self.png).write_bytes(b"new render")
        (self.package / self.ref).write_bytes(b"new reference")
        self.assertNotIn("previous_round", self.save(2, labels=4))
        self.table.write_bytes(b"revised data")
        (self.package / self.png).write_bytes(b"third")
        self.assertNotIn("previous_round", self.save(3, collisions=160))
        self.table.rename(self.table.with_name("changed.tsv"))
        (self.package / self.png).write_bytes(b"fourth")
        self.assertNotIn("previous_round", self.save(4, collisions=350))

    def test_revised_inputs_invalidate_a_review_even_when_image_bytes_match(self):
        from agent.react_tool_agent import STALE_VISUAL_REVIEW, visual_issue

        folder, receipt = self.review(1, collisions=0)
        receipt.update(convergence_status="PASSED", blocking_defects=[])
        receipt.update(archive_candidate(self.package, folder, receipt))
        (folder / "critique_round_1.json").write_text(json.dumps(receipt))
        self.assertTrue(matches_review_inputs(self.package, receipt))
        self.assertEqual(visual_issue(self.package), "")
        original = self.table.read_bytes()
        self.table.write_bytes(b"a corrected input value")
        self.assertEqual(visual_issue(self.package), STALE_VISUAL_REVIEW)
        self.table.write_bytes(original)
        self.assertEqual(visual_issue(self.package), "")
        self.table.rename(self.table.with_name("renamed.tsv"))
        self.assertEqual(visual_issue(self.package), STALE_VISUAL_REVIEW)
        self.assertFalse(matches_review_inputs(self.package, {"visual_candidate": {}}))

    def test_changed_measured_export_invalidates_the_review_even_if_the_image_is_identical(self):
        from agent.react_tool_agent import STALE_VISUAL_REVIEW, visual_issue

        output = self.package / "example_output/preview.links.tsv"
        output.write_bytes(b"item\tsource\tsign\nFirst\tGroup\t1\nSecond\tGroup\t-1\n")
        folder, receipt = self.review(1, collisions=0)
        receipt.update(convergence_status="PASSED", blocking_defects=[])
        receipt["text_collision_audit"]["membership_coverage"] = {"input_signed_links": 2}
        receipt.update(archive_candidate(self.package, folder, receipt))
        (folder / "critique_round_1.json").write_text(json.dumps(receipt))
        self.assertIn("output_evidence_sha256", receipt["visual_candidate"])
        self.assertNotIn("First", json.dumps(receipt))
        self.assertEqual(visual_issue(self.package), "")
        original = output.read_bytes()
        output.write_bytes(original.replace(b"\t1\n", b"\t-1\n"))
        self.assertEqual(visual_issue(self.package), STALE_VISUAL_REVIEW)
        output.write_bytes(original)
        self.assertEqual(visual_issue(self.package), "")
        output.unlink()
        self.assertEqual(visual_issue(self.package), STALE_VISUAL_REVIEW)

    @patch("agent.react_tool_agent.critique_figure_pair")
    def test_reverting_to_a_recent_rejection_cannot_buy_another_verdict(self, critique):
        root = self.case.parents[1]
        skill = root / ".agents/skills/paper-figure-reproduction-backend"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        grid = build_default_registry(root, provider=Mock())
        grid.active_work = self.case / "_work"
        grid.active_work.mkdir(exist_ok=True)

        def issue(**kw):
            index = kw["round_index"]
            folder, result = self.review(index)
            result.update(verdict="NEEDS_REFINEMENT", blocking_defects=[{"id": "A"}],
                          reference_extent="complete", convergence_status="REFINING")
            result.update(archive_candidate(self.package, folder, result))
            (folder / f"critique_round_{index}.json").write_text(json.dumps(result))
            return result

        def submit(color):
            (self.package / self.png).write_bytes(color)
            return json.loads(grid.execute("visual_critique_figures", {
                "generated_image": str(self.package / self.png), "reference_image": str(self.package / self.ref),
                "output_dir": str(self.audit)}))

        critique.side_effect = issue
        with patch("agent.react_tool_agent._pdf_content_digest", return_value="pdf"):
            self.assertEqual(submit(b"A")["round_index"], 1)
            self.assertEqual(submit(b"B")["round_index"], 2)
            returned = submit(b"A")
            self.assertTrue(returned["reused_review"])
            self.assertTrue(returned["unchanged_render"])
            self.assertEqual(returned["round_index"], 1)
            self.assertEqual(critique.call_count, 2)
            self.assertFalse((self.audit / "round_3").exists())
            (self.audit / "round_2/critique_round_2.json").write_text("altered")
            self.assertEqual(submit(b"B")["round_index"], 3)
            self.table.write_bytes(b"new data")
            self.assertEqual(submit(b"A")["round_index"], 4)
            self.assertEqual(critique.call_count, 4)

    def test_invalid_reviews_paths_or_incomplete_copies_do_not_publish(self):
        folder, record = self.review(1)
        for field in ({"ok": False}, {"reused_review": True}, {"round_index": 2},
                      {"reviewed_files": {**record["reviewed_files"], "../extra": "abc"}}):
            self.assertEqual(archive_candidate(self.package, folder, {**record, **field}), {})
        for name in (self.png, self.pdf, self.ref):
            path = self.package / name
            path.write_bytes(b"stale")
            self.assertEqual(archive_candidate(self.package, folder, record), {})
            path.write_bytes(name.encode())
        self.assertEqual(archive_candidate(self.package, self.package, record), {})
        with patch.object(Path, "rename", side_effect=OSError("unavailable")):
            self.assertEqual(archive_candidate(self.package, folder, record), {})
        self.assertEqual(list(folder.iterdir()), [])

    def test_damaged_old_drawing_is_not_recommended(self):
        first = self.save(1)
        (self.case / first["path"] / "plot.R").write_bytes(b"changed outside the review")
        (self.package / self.png).write_bytes(b"new")
        second = self.save(2, collisions=100)
        self.assertNotIn("previous_path", second)
        self.assertTrue((self.case / second["path"] / "plot.R").is_file())

    def test_gradual_collision_drift_uses_a_complete_uncropped_baseline(self):
        for n, values in enumerate([
            dict(collisions=0, clipped=2), dict(collisions=1, labels=90),
            dict(collisions=3), dict(collisions=4), dict(collisions=5), dict(collisions=7)
        ], 1):
            (self.package / self.png).write_bytes(str(n).encode())
            result = self.save(n, **values)
        self.assertEqual(result["previous_round"], 5)
        self.assertEqual(result["baseline_round"], 3)
        self.assertTrue((self.case / result["baseline_path"] / self.pdf).is_file())
        self.assertEqual(len(result["regressions"]), 1)
        self.assertIn("3 对增至 7 对", result["regressions"][0])
        self.assertNotIn("verdict", result)

    def test_history_does_not_cross_inputs_replay_or_damaged_snapshots(self):
        first = self.save(1, collisions=0)
        (self.package / self.png).write_bytes(b"two")
        self.save(2, collisions=7)
        (self.package / self.png).write_bytes(b"three")
        (self.case / first["path"] / "plot.R").write_bytes(b"edited")
        third = self.save(3, collisions=8)
        self.assertEqual(third["previous_round"], 2)
        self.assertEqual(third["regressions"], [])
        self.table.write_bytes(b"other rows")
        (self.package / self.png).write_bytes(b"four")
        self.save(4, collisions=20)
        (self.package / self.png).write_bytes(b"five")
        self.assertEqual(self.save(5, collisions=21)["regressions"], [])
        self.assertNotIn("baseline_path", self.save(6, collisions=50))

    def test_malformed_history_preserves_direct_comparison(self):
        backup = self.case / self.save(1)["path"]
        (self.package / self.png).write_bytes(b"two")
        self.save(2)
        (backup / "snapshot.json").write_text("{", encoding="utf8")
        (self.package / self.png).write_bytes(b"three")
        third = self.save(3, collisions=40)
        self.assertEqual(third["previous_round"], 2)
        self.assertEqual(len(third["regressions"]), 1)

    def test_gradual_label_loss_is_observed_even_after_collisions_clear(self):
        for n, (count, collisions) in enumerate([(150, 21), (137, 6), (122, 1), (109, 0)], 1):
            (self.package / self.png).write_bytes(str(n).encode())
            result = self.save(n, labels=count, collisions=collisions)
        self.assertEqual(result["previous_round"], 3)
        self.assertEqual(result["coverage_round"], 1)
        self.assertTrue((self.case / result["coverage_path"] / self.pdf).is_file())
        self.assertIn("150 项减至 109 项", result["regressions"][0])
        self.assertNotIn("baseline_path", result)
        self.assertNotIn("verdict", result)

    def test_label_recovery_and_missing_counts_interrupt_the_decline(self):
        for n, count in enumerate([190, None, 120, 128, 115], 1):
            (self.package / self.png).write_bytes(str(n).encode())
            result = self.save(n, labels=count, collisions=0)
            self.assertNotIn("coverage_round", result)
        self.assertFalse(result["regressions"])

    def test_other_review_dimensions_survive_while_better_text_is_retained(self):
        dims = {"color_palette_and_opacity": 97, "labels_and_typography": 71,
                "annotations_and_significance": 91, "axes_ticks_and_line_weights": 86,
                "cleanliness_and_no_corner_tag": 100}
        folder, first = self.review(1, collisions=20)
        first["dimension_scores"].update(dims)
        archive_candidate(self.package, folder, first)
        (self.package / self.png).write_bytes(b"second")
        folder, next_review = self.review(2, collisions=0)
        next_review["dimension_scores"].update({**dims, "color_palette_and_opacity": 79,
            "labels_and_typography": 95, "annotations_and_significance": 70,
            "axes_ticks_and_line_weights": 68, "cleanliness_and_no_corner_tag": 81})
        result = archive_candidate(self.package, folder, next_review)["visual_candidate"]
        self.assertEqual(len(result["regressions"]), 4)
        self.assertTrue(any("标注与显著性" in item for item in result["regressions"]))
        self.assertFalse(any("文字排版" in item for item in result["regressions"]))
        self.assertNotIn("verdict", result)

    def test_redirected_input_and_output_are_not_archived(self):
        outside = self.case / "unrelated"
        outside.mkdir()
        folder, receipt = self.review(1)
        try:
            (self.table.parent / "redirect").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks not available")
        self.assertEqual(archive_candidate(self.package, folder, receipt), {})
        (self.table.parent / "redirect").unlink()
        (folder / "candidate").symlink_to(outside, target_is_directory=True)
        self.assertEqual(archive_candidate(self.package, folder, receipt), {})
        self.assertEqual(list(outside.iterdir()), [])
