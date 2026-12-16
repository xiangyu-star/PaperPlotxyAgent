"""Typography search uses a generated case. It cannot change data or carry release authority."""
import csv
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from agent.react_tool_agent import _layout_proof_action, _review_excerpt
from scripts.blind_trial import SKILL
from tools import membership_plot as profile
from tools.membership_trials import (blocked_layout_trials, _variants, _aligned_variants, _clean, _shortlist, _title_variants,
                                     _same_renderer, _display_marks, _opening_adjustment, _mark_inset)


LIB = Path(__file__).resolve().parents[1] / SKILL
SETTINGS = dict(source_keys=["A", "B", "C"],
                positive_titles=["High {A}^+", "High B", "High C"],
                negative_titles=["Low {A}^+", "Low B", "Low C"],
                positive_colors=["#D77F22", "#B24322", "#8B3028"],
                negative_colors=["#76BB83", "#448C8C", "#255C83"])
RIM = {"reference": {"body_radius_pct_short_side": 32.2, "center_source": "fitted"},
       "generated": {"body_radius_pct_short_side": 39.5, "center_source": "fitted"}}


class LayoutProofs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.case = Path(tmp.name).resolve()
        self.work = self.case / "_work"
        self.work.mkdir()
        self.pkg = self.case / "package"
        (self.pkg / "example_input").mkdir(parents=True)
        for file in ("main.R", "plot.R", "package_list.txt"):
            shutil.copyfile(LIB/"assets/protected-template"/(file + ".template"), self.pkg/file)
        contract = {"entrypoint": "main.R", "backend": "plot.R", "delivery_profile": "compact"}
        (self.pkg / "backend_contract.json").write_text(json.dumps(contract))
        self.defaults = profile.prepare(self.pkg, LIB, settings={
            **SETTINGS, "defaults": {"body_radius": .395, "figure_width": 7.1, "figure_height": 7.2,
                                     "major_step": 40, "dpi": 96}})["defaults"]
        with (self.pkg / "example_input/members.tsv").open("w", encoding="utf8", newline="") as f:
            writer = csv.writer(f, delimiter="\t")
            writer.writerow(["item", "A", "B", "C", "emphasis", "mark"])
            for n in range(288):
                signs = [(1, 1, 0), (-1, -1, 0), (0, 1, 1), (0, -1, -1)][n % 4]
                writer.writerow([f"Name{n}", *signs, int(n % 31 == 0), "NS"])
        self.review = dict(ok=True, verdict="NEEDS_REFINEMENT", reference_extent="complete",
                           blocking_defects=[{"category": "labels_and_typography"}],
                           text_collision_audit={"available": True, "membership_coverage": {"input_items": 288},
                                                 "radial_capacity": {}, "clipped_count": 2, "collision_count": 0},
                           metrics={"ring_geometry": {"fidelity": RIM}})

    def check(self, **changes):
        return blocked_layout_trials(self.work, LIB, {**self.review, **changes}, "Rscript", os.environ.copy())

    def snapshot(self):
        return {str(f.relative_to(self.case)): sha256(f.read_bytes()).hexdigest()
                for f in self.case.rglob("*") if f.is_file()}

    def test_limited_to_unchanged_controlled_input_and_a_blocked_review(self):
        before = self.snapshot()
        with patch("tools.membership_trials.run_script", side_effect=subprocess.TimeoutExpired("Rscript", 1)) as run:
            self.assertFalse(self.check(verdict="PASS"))
            self.assertFalse(self.check(reference_extent="incomplete"))
            self.assertFalse(self.check(blocking_defects=[]))
            self.assertFalse(self.check(text_collision_audit={}))
            run.assert_not_called()
            self.assertFalse(self.check())
            run.assert_called_once()
            self.assertEqual(before, self.snapshot())
            self.assertEqual(list(self.work.iterdir()), [])
            (self.pkg / "plot.R").write_text("stop('custom job code should not run')")
            self.assertFalse(self.check())
            run.assert_called_once()

    def test_variants_use_fitted_body_proportion_only_and_never_change_the_data_map(self):
        for metrics, expected in ((RIM, .322), (None, .395),
                                  (dict(RIM, generated=dict(RIM["generated"], center_source="frame_midpoint")), .395),
                                  (dict(RIM, generated=dict(RIM["generated"], body_radius_pct_short_side=31)), .395)):
            opts = _variants(self.defaults, metrics)
            self.assertTrue(1 <= len(opts) <= 6)
            for change in opts:
                self.assertLessEqual(set(change), {"item_layout", "item_pt", "accent_pt", "item_row_gap_pt", "body_radius"})
                self.assertEqual(change.get("body_radius", .395), expected)
                self.assertGreaterEqual(change.get("item_pt", 4.2), 4.2)
        brief = _review_excerpt(json.dumps(dict(self.review, layout_proofs={"options": [{"changes": opts[0]}]})))
        self.assertIn("Local type proofs", brief)
        self.assertIn("Rerender", brief)

    def test_planner_sees_one_complete_compatible_measured_change_even_after_compression(self):
        patch = {"item_layout": "aligned_fit", "item_pt": 4.5, "figure_width": 8.4, "title_pt": 8}
        options = [{"changes": {"item_layout": "packed"}}, {"changes": patch}]
        row = dict(self.review, summary_zh="a" * 3000, layout_proofs={"reference_single_row": True,
                                                                    "options": options})
        action = _layout_proof_action(row)
        self.assertEqual(action, "configure_membership_chords(" +
                         json.dumps({"changes": patch}, separators=(",", ":")) + ")")
        excerpt = _review_excerpt(json.dumps(row))
        self.assertIn(action, excerpt)
        self.assertNotIn("packed", excerpt)
        self.assertIn("Rerender all layers", excerpt)
        self.assertFalse(_layout_proof_action(dict(row, verdict="PASS")))
        self.assertFalse(_layout_proof_action(dict(row, blocking_defects=[])))
        for value in (None, {}, {"item_weight": 45}, {"title_pt": True}, {"title_pt": "9"},
                      {"body_radius": float("nan")}, {"main.R": "replace"}, {"item_layout": "untrusted"}):
            options[1] = {"changes": value}
            self.assertFalse(_layout_proof_action(row), value)

    def test_typography_edits_keep_proofs_available_but_never_enter_the_process(self):
        plot = self.pkg / "plot.R"
        standard = profile.profile_source(LIB)
        edited = standard.replace('      if (!nzchar(mark)) next',
                                  '      if (!nzchar(mark)) next\n      mark <- toupper(mark)\n'
                                  '      stop("local annotation must not run")')
        self.assertNotEqual(edited, standard)
        plot.write_text(edited, encoding="utf8")
        audit = self.review["text_collision_audit"]
        audit["radial_capacity"] = {"one_row_probe": {"current_outward_p90_pt": 24.5}}
        before = self.snapshot()

        def inspect(cmd, **kwargs):
            p = Path(kwargs["cwd"])
            self.assertEqual((p / "profile.R").read_text(encoding="utf8"), standard)
            self.assertNotIn("local annotation", (p / "proof.R").read_text(encoding="utf8"))
            (p / "valid-1.pdf").touch()
            return subprocess.CompletedProcess(cmd, 0)

        with patch("tools.membership_trials.run_script", side_effect=inspect) as run, \
                patch("tools.membership_trials._clean", return_value={"outward_p90_pt": 14}):
            proofs = self.check()
            self.assertTrue(proofs["local_typography_excluded"])
            self.assertEqual(proofs["reviewed_outward_p90_pt"], 24.5)
            brief = _review_excerpt(json.dumps(dict(self.review, layout_proofs=proofs)))
            self.assertIn("Custom type edits excluded", brief)
            self.assertIn("current 24.5 pt", brief)
            self.assertEqual(before, self.snapshot())
            plot.write_text(edited.replace("  radius <- min(size)", "  radius <- .8 * min(size)"), encoding="utf8")
            self.assertFalse(self.check())
            run.assert_called_once()

    def test_row_assignment_and_font_width_are_independent_at_fixed_point_size(self):
        proof = {"clipped_count": 1, "clipped_ink_pt": [{"text": "Low B", "edges": {"bottom": .4}}]}
        for layout in ("packed", "paired", "packed_narrow", "paired_narrow", "aligned"):
            current = dict(self.defaults, item_layout=layout)
            options = _variants(current, RIM)
            self.assertLessEqual(len(options), 6)
            same = {p.get("item_layout", layout) for p in options if "item_pt" not in p}
            self.assertEqual(same, {"packed", "paired", "packed_narrow", "paired_narrow",
                                    "aligned_fit", "aligned_fit_narrow"})
            headings = _title_variants(current, proof)
            self.assertLessEqual(len(headings), 6)
            tested = {p.get("item_layout", layout) for p in headings}
            self.assertTrue({layout, "aligned_fit", "aligned_fit_narrow"} <= tested)

    def test_reference_row_geometry_selects_single_row_trials_even_after_a_high_score(self):
        review = dict(self.review, dimension_scores={"labels_and_typography": 97},
                      blocking_defects=[{"id": "V_RADIAL_BANDS", "category": "labels_and_typography"}])
        audit = review["text_collision_audit"]
        audit.update(clipped_count=0, collision_count=0, radial_capacity={"median_neighbor_pitch_pt": 2.8})
        geo = review["metrics"]["ring_geometry"]
        geo["label_bands"] = {"names": {"reference_compact": True}}
        expected = _aligned_variants(self.defaults, geo, audit["radial_capacity"])
        self.assertTrue(1 <= len(expected) <= 6)
        self.assertTrue(any("figure_width" in p for p in expected))
        for changes in expected:
            opt = {**self.defaults, **changes}
            self.assertTrue(opt["item_layout"].startswith("aligned"))
            self.assertGreaterEqual(min(opt["item_pt"], opt["accent_pt"]), 4)
            self.assertLessEqual(max(opt["figure_width"], opt["figure_height"]), 8.65)
            self.assertFalse({"group_gap", "source_gap", "item_weight", "label_mode", "bearing",
                              "link_order", "show_marks", "item_row_gap_pt"} & changes.keys())

        def inspect(cmd, **kwargs):
            self.assertEqual(json.loads((Path(kwargs["cwd"])/"variants.json").read_bytes()), expected)
            raise subprocess.TimeoutExpired("proof", 1)

        with patch("tools.membership_trials.run_script", side_effect=inspect) as run:
            self.assertFalse(self.check(**review))
            run.assert_called_once()

    def test_resized_sheet_preserves_apparent_scale_of_unconstrained_text(self):
        ring = {"median_neighbor_pitch_pt": 2.7}
        variants = _aligned_variants(self.defaults, {}, ring)
        larger = [v for v in variants if "figure_width" in v]
        self.assertTrue(larger)
        for variant in larger:
            ratio = variant["figure_width"] / self.defaults["figure_width"]
            for key in ("mark_pt", "tick_pt", "title_pt"):
                self.assertAlmostEqual(variant[key] / ratio, self.defaults[key], delta=.006)
            self.assertLess(variant.get("item_pt", self.defaults["item_pt"]) / ratio,
                            self.defaults["item_pt"])
        hidden = dict(self.defaults, show_titles=False, show_marks=False, show_axis=False)
        self.assertFalse(any({"title_pt", "title_face", "mark_pt", "tick_pt"} & v.keys()
                             for v in _aligned_variants(hidden, {}, ring)))
        # Compare at equal width. A larger nominal font on a wider sheet
        # can still make the names smaller in the final figure.
        original = dict(changes={"item_pt": 4.3}, outward_p90_pt=.24)
        wider = dict(changes={"item_pt": 4.5, "figure_width": 8.5}, outward_p90_pt=.23)
        self.assertIs(_shortlist([wider, original], self.defaults)[0], original)

    def test_reflow_can_preserve_a_measured_secondary_row_without_changing_text_or_data(self):
        def band(n, k, at):
            return {"reference_compact": True, "reference": {"sampled": n, "measured": n - 1,
                    "start_p10_pct": at - .5, "start_median_pct": at},
                    "generated": {"sampled": k, "measured": k - 1}}
        metric = {"label_bands": {"names": band(150, 215, 4), "marks": band(19, 27, 16)}}
        coverage = {"mark_counts_agree": True, "input_marked_patterns": 27,
                    "angular_alignment": {"marked_groups_in_place": 27}}
        current = dict(self.defaults, item_layout="aligned_fit", show_marks=True)
        patch = {"figure_width": 8.6, "figure_height": 8.6, "item_pt": 4.}
        def inset(p=patch, c=coverage, m=metric, initial=current):
            return _mark_inset(initial, m, c, p)
        value = inset()
        self.assertTrue(10 <= value <= 40)
        self.assertIsNone(inset(p={}))
        self.assertIsNone(inset(p=dict(patch, item_layout="packed")))
        self.assertIsNone(inset(initial=dict(current, mark_min_offset_pt=8)))
        self.assertIsNone(inset(initial=dict(current, show_marks=False)))
        self.assertIsNone(inset(c=dict(coverage, mark_counts_agree=False)))
        self.assertIsNone(inset(c=dict(coverage, input_marked_patterns=29)))
        self.assertIsNone(inset(c=None))
        self.assertIsNone(inset(initial={}))
        self.assertIsNone(inset(p={"item_layout": None}))
        self.assertIsNone(inset(p={"figure_width": 0}))
        self.assertIsNone(inset(c=dict(coverage, mark_counts_agree="false")))
        self.assertIsNone(inset(m={}))
        self.assertIsNone(inset(m={"label_bands": None}))
        metric["label_bands"]["marks"]["reference_compact"] = False
        self.assertIsNone(inset())
        self.assertNotIn("mark_min_offset_pt", patch)
        proof = {"options": [{"changes": {**patch, "mark_min_offset_pt": value}}], "reference_single_row": True}
        self.assertIn("mark_min_offset_pt", _layout_proof_action(dict(self.review, layout_proofs=proof)))

    def test_opening_scale_changes_need_a_role_match_and_keep_unsized_proofs(self):
        issues = [{"category": "labels_and_typography",
                   "generated_observation": "The headings are smaller and lighter at equal width."}]
        banks = dict(generated=dict(traces_per_side=[3, 3], tangential_px=11.8, darkness_density=.22),
                     reference=dict(traces_per_side=[3, 3], tangential_px=16.5, darkness_density=.28))
        geo = dict(equal_width_ink=dict(opening_bands=banks), label_bands={"names": {"reference_compact": True}})
        defaults = dict(self.defaults, title_face=1)
        self.assertEqual(_opening_adjustment(defaults, geo, issues), {"title_face": 6, "factor": 1.22})
        self.assertFalse(_opening_adjustment(defaults, geo, []))
        self.assertFalse(_opening_adjustment(defaults, geo, [dict(issues[0], generated_observation="Small names")]))
        self.assertFalse(_opening_adjustment(dict(defaults, show_titles=False), geo, issues))
        audit = self.review["text_collision_audit"]
        audit["radial_capacity"]["median_neighbor_pitch_pt"] = 2.7
        base = _aligned_variants(self.defaults, geo, audit["radial_capacity"])
        def read_trials(cmd, **kwargs):
            variants = json.loads((Path(kwargs["cwd"])/"variants.json").read_bytes())
            self.assertEqual(len(variants), len(base))
            self.assertGreaterEqual(len(variants), 4)
            self.assertEqual(variants[:-2], base[:-2])
            for actual, before in zip(variants[-2:], base[-2:]):
                self.assertGreater(actual["title_pt"], before.get("title_pt", self.defaults["title_pt"]))
                self.assertLessEqual({key for key in actual if before.get(key)!=actual[key]}, {"title_face","title_pt"})
            raise subprocess.TimeoutExpired("Rscript", 1)
        with patch("tools.membership_trials.run_script", side_effect=read_trials) as run:
            self.assertFalse(self.check(metrics={"ring_geometry": geo}, blocking_defects=issues))
            run.assert_called_once()
        banks["generated"].update(darkness_density=.28)
        self.assertEqual(_opening_adjustment(defaults, geo, issues)["title_face"], 5)
        for change in (dict(tangential_px=15.8), dict(tangential_px=float("nan")), dict(traces_per_side=[3, 2])):
            pair = dict(banks, generated=dict(banks["generated"], **change))
            self.assertFalse(_opening_adjustment(defaults, dict(equal_width_ink=dict(opening_bands=pair)), issues))
        revised = dict(changes={"title_pt": 9}, heading_trial=True, outward_p90_pt=.26)
        regular = dict(changes={"item_space_pt": .1}, outward_p90_pt=.23)
        self.assertIs(_shortlist([regular, revised], defaults)[0], revised)
        revised["outward_p90_pt"] = 6
        self.assertIs(_shortlist([regular, revised], defaults)[0], regular)

    def test_projection_and_horizontal_radius_require_reliable_measurements(self):
        samples = {"reference": dict(RIM["reference"], rim_aspect_xy=1.08, horizontal_radius_pct_short_side=33.4),
                   "generated": dict(RIM["generated"], rim_aspect_xy=1., horizontal_radius_pct_short_side=39.5)}
        for patchset in _variants(self.defaults, samples):
            self.assertAlmostEqual(patchset["body_radius"], .334)
            self.assertAlmostEqual(patchset["body_aspect"], 1.08)
        samples["generated"]["rim_aspect_xy"] = .85
        self.assertFalse(any("body_aspect" in patchset for patchset in _variants(self.defaults, samples)))

    def test_rank_by_measured_ink_distance_and_keep_a_readable_alternative(self):
        tiny_edit = {"changes": {"item_pt": 4.7}, "outward_p90_pt": 32}
        compact = {"changes": {"item_layout": "paired_narrow", "item_pt": 4.7, "accent_pt": 4.9},
                   "outward_p90_pt": 14.7}
        regular = {"changes": {"item_layout": "paired", "item_pt": 4.7}, "outward_p90_pt": 19}
        missing = {"changes": {"item_layout": "packed"}}
        self.assertEqual(_shortlist([tiny_edit, missing, regular, compact], self.defaults), [compact, regular])
        self.assertEqual(_shortlist([compact], self.defaults), [compact])
        self.assertEqual(_shortlist([missing], self.defaults), [missing])
        self.assertEqual(_shortlist([], self.defaults), [])
        tied = dict(regular, outward_p90_pt=14.7)
        self.assertIs(_shortlist([compact, tied], self.defaults)[0], tied)
        close = dict(regular, outward_p90_pt=15.0)
        self.assertIs(_shortlist([compact, close], self.defaults)[0], close)
        packed = dict(compact, changes={"item_layout": "packed_narrow", "item_pt": 4.7})
        self.assertIs(_shortlist([packed, close], self.defaults)[0], close)
        closer = dict(packed, outward_p90_pt=12.8)
        self.assertEqual(_shortlist([compact, closer, regular], self.defaults), [closer, regular])
        unknown = dict(missing, outward_p90_pt=float("nan"))
        self.assertIs(_shortlist([unknown, regular], self.defaults)[0], regular)

    def test_confirmed_clipped_heading_has_one_fixed_scale_trial_after_the_initial_proof(self):
        audit = self.review["text_collision_audit"]
        used = {self.work}
        before = self.snapshot()

        def test():
            return blocked_layout_trials(self.work, LIB, self.review, "Rscript", {}, attempted=used)

        def inspect(cmd, **kwargs):
            variants = json.loads((Path(kwargs["cwd"]) / "variants.json").read_text())
            self.assertTrue(1 <= len(variants) <= 6)
            self.assertEqual({p["title_face"] for p in variants}, {5, 6})
            self.assertTrue(any("item_layout" not in p for p in variants))
            for option in variants:
                self.assertLessEqual(set(option), {"item_layout", "title_face"})
            raise subprocess.TimeoutExpired("proof", 1)

        with patch("tools.membership_trials.run_script", side_effect=inspect) as run:
            for text, overflow in (("Name15", 2), ("High A+", 0), ("Low C", False)):
                audit["clipped_ink_pt"] = [{"text": text, "edges": {"top": overflow}}]
                self.assertFalse(test())
            audit["clipped_ink_pt"] = [{"text": "High A+", "edges": {"top": .25}}]
            self.review["reference_extent"] = "unavailable"
            self.assertFalse(test())
            run.assert_not_called()
            self.review["reference_extent"] = "complete"
            self.assertFalse(test())
            self.assertFalse(test())
            run.assert_called_once()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(used, {self.work, (self.work, "title_clip")})

    def test_heading_options_preserve_style_and_avoid_identity_edits(self):
        proof = {"clipped_count": 1, "clipped_ink_pt": [{"text": "Low B", "edges": {"bottom": .4}}]}
        defaults = dict(self.defaults, title_face=4)
        self.assertEqual(_title_variants(defaults, proof)[0], {"title_face": 8})
        self.assertEqual(_title_variants(dict(defaults, show_titles=False), proof), [])
        self.assertEqual(_title_variants(defaults, dict(proof, clipped_count=0)), [])
        opts = _title_variants(dict(defaults, title_face=8), proof)
        self.assertTrue(all(opts))
        self.assertIn({"title_face": 7}, opts)

    def test_reader_difference_can_only_supply_the_display_case_of_existing_marks(self):
        source = "item\tX\tmark\nx\t1\tlow\ny\t-1\t*\n"
        exported = "mark\titem\n*\ty\nLOW\tx\n"
        self.assertEqual(_display_marks(source, exported), source.replace("low", "LOW"))
        for bad in (exported.replace("LOW", "high"), exported.replace("*", "**"),
                    exported.replace("LOW", "ℒow"), exported.replace("\ty", "\tx"),
                    exported.replace("mark", "other"), exported + "LOW\tt\n"):
            with self.assertRaises(ValueError):
                _display_marks(source, bad)
        canonical = profile.profile_source(LIB)
        reader = canonical.replace('  z <- read_tab("members.tsv")', '  stop("local code")')
        self.assertFalse(profile.same_chord_geometry(reader, canonical))
        self.assertTrue(_same_renderer(reader, canonical))
        self.assertFalse(_same_renderer(reader.replace("radius <- min(size)", "radius <- 1"), canonical))
        self.assertFalse(_same_renderer(reader + "pack_arc <- function() 1", canonical))

    @unittest.skipUnless(shutil.which("Rscript") and importlib.util.find_spec("pymupdf"), "R and PDF required")
    def test_modified_reader_must_reproduce_every_layout_table_before_proposing_text(self):
        # This test isolates reader compatibility from a new label fitting
        # decision. The synthetic geometry intentionally uses two rows.
        profile.prepare(self.pkg, LIB, changes={"body_radius": .322, "item_layout": "paired"})
        result = subprocess.run(["Rscript", "--vanilla", "main.R"], cwd=self.pkg, capture_output=True, timeout=50)
        self.assertEqual(result.returncode, 0, result.stderr[:400])
        plot = self.pkg / "plot.R"
        plot.write_text(plot.read_text("utf8").replace('  z <- read_tab("members.tsv")', '  stop("never execute")'),
                        encoding="utf8")
        members = self.pkg / "example_input/members.tsv"
        members.write_text(members.read_text("utf8").replace("\tNS", "\tns"), encoding="utf8")
        self.review["text_collision_audit"]["clipped_ink_pt"] = [{"text": "High A+", "edges": {"top": 1.}}]
        before = self.snapshot()
        clean = self.check()
        self.assertTrue(clean.get("reader_exports_reproduced"))
        self.assertTrue(clean["measured_title_clip"])
        self.assertTrue(all(o["changes"]["title_face"] in (5, 6) for o in clean["options"]))
        self.assertEqual(self.snapshot(), before)
        links = self.pkg / "example_output/preview.links.tsv"
        links.write_text(links.read_text("utf8").replace("TRUE", "FALSE", 1), encoding="utf8")
        self.assertFalse(self.check())
        self.assertEqual(list(self.work.iterdir()), [])

    def test_missing_blocked_annotation_layer_does_not_consume_the_layout_attempt(self):
        review = {**self.review, "blocking_defects": [{"category": "annotations_and_significance"}]}
        used = set()
        with patch("tools.membership_trials.run_script", side_effect=subprocess.TimeoutExpired("Rscript", 1)) as run:
            self.assertFalse(blocked_layout_trials(self.work, LIB, review, "Rscript", {}, attempted=used))
            run.assert_not_called()
            self.assertFalse(used)
            review["text_collision_audit"]["membership_coverage"]["input_marked_patterns"] = 4
            self.assertFalse(blocked_layout_trials(self.work, LIB, review, "Rscript", {}, attempted=used))
            run.assert_called_once()
            self.assertEqual(used, {self.work})

    def test_type_defect_can_trigger_trials_without_intersections_only_with_verified_extent(self):
        audit = dict(self.review["text_collision_audit"], clipped_count=0)
        with patch("tools.membership_trials.run_script", side_effect=subprocess.TimeoutExpired("Rscript", 1)) as run:
            for status in ("uncertain", "unavailable", "incomplete"):
                self.assertFalse(self.check(text_collision_audit=audit, reference_extent=status,
                                            dimension_scores={"labels_and_typography": 78}))
            self.assertFalse(self.check(text_collision_audit=audit, dimension_scores={"labels_and_typography": 95}))
            run.assert_not_called()
            self.assertFalse(self.check(text_collision_audit=audit, dimension_scores={"labels_and_typography": 78}))
            run.assert_called_once()

    def test_missing_context_never_drives_framing_and_only_a_real_proof_is_charged(self):
        tried = set()
        def check(extent, clipped):
            audit = dict(self.review["text_collision_audit"], clipped_count=clipped)
            audit.pop("radial_capacity")
            review = dict(self.review, reference_extent=extent, text_collision_audit=audit)
            return blocked_layout_trials(self.work, LIB, review, "Rscript", {}, attempted=tried)

        def inspect(cmd, **kwargs):
            variants = json.loads((Path(kwargs["cwd"]) / "variants.json").read_text())
            self.assertTrue(variants)
            self.assertFalse(any("body_radius" in p for p in variants))
            raise subprocess.TimeoutExpired("proof", 1)

        with patch("tools.membership_trials.run_script", side_effect=inspect) as run:
            for extent in ("incomplete", "uncertain", None):
                self.assertFalse(check(extent, 1))
            self.assertFalse(check("complete", 0))
            run.assert_not_called()
            self.assertFalse(tried)
            self.assertFalse(check("unavailable", 1))
            self.assertEqual(tried, {self.work})
            self.assertFalse(check("complete", 1))
            run.assert_called_once()

    @unittest.skipUnless(importlib.util.find_spec("pymupdf"), "PDF required")
    def test_an_embedded_narrow_heading_cannot_substitute_for_narrow_names(self):
        path = self.pkg / "example_output/preview.pdf"
        def trace(word, size):
            return {"font": "LiberationSansNarrow", "size": size, "chars": [(ord(c),) for c in word]}
        with patch("pymupdf.open") as reader, patch("tools.membership_trials.audit_pdf_text_collisions",
                                                    return_value={}) as audit:
            page = reader.return_value.__enter__.return_value[0]
            runs = [trace("Low B", 9)] + [trace("Name" + str(i), 4.2) for i in range(287)]
            page.get_texttrace.return_value = runs
            self.assertFalse(_clean(path, 288, True, narrow_title_pt=9))
            audit.assert_not_called()
            runs.append(trace("Name287", 4.2))
            self.assertFalse(_clean(path, 288, True, narrow_title_pt=9))
            audit.assert_called_once_with(path)

    def test_incomplete_ink_coverage_or_a_single_displaced_name_disqualifies_a_proof(self):
        coverage = {"input_items": 288, "names_matched_in_pdf": 288, "angular_alignment": {
            "name_rays_in_own_slot": 288, "marked_groups_in_place": 4}, "input_marked_patterns": 4,
            "mark_counts_agree": True}
        ink = {"available": True, "contact_count": 0, "label_count": 303}
        audit = dict(available=True, collision_count=0, clipped_count=0, internal_clip_check_complete=True,
                     membership_coverage=coverage, radial_capacity={"ink": ink})
        with patch("tools.membership_trials.audit_pdf_text_collisions", return_value=audit):
            self.assertTrue(_clean(None, 288, False))
            for prop in (dict(partial_coverage=True), dict(contact_count=1), dict(available=False)):
                with patch.dict(ink, prop):
                    self.assertFalse(_clean(None, 288, False))
            for prop in (dict(name_rays_in_own_slot=287), dict(marked_groups_in_place=3)):
                with patch.dict(coverage["angular_alignment"], prop):
                    self.assertFalse(_clean(None, 288, False))

    @unittest.skipUnless(shutil.which("Rscript") and importlib.util.find_spec("pymupdf"), "R and PDF required")
    def test_clean_pdfs_can_show_a_spacing_gain_only_at_fixed_type_and_geometry(self):
        from tools.pdf_text_audit import compare_label_layouts
        import pymupdf
        self.change_layout_for_comparison()
        commands = """
source("plot.R")
if (!all(vapply(c("pdftools","jsonlite"), requireNamespace, TRUE, quietly=TRUE))) quit(status=77L)
proof <- function(name, patch) {
  render_membership(".", patch)
  stopifnot(file.copy("example_output/preview.pdf", file.path("../_work", paste0(name, ".pdf"))))
}
proof("compact", list(item_row_gap_pt=1))
proof("changed", list(item_row_gap_pt=1, item_color="#202020"))
proof("redrawn", list(item_row_gap_pt=1, grid_color="#232323"))
render_membership(".")
"""
        result = subprocess.run(["Rscript", "--vanilla", "-"], cwd=self.pkg, input=commands, text=True,
                                capture_output=True, encoding="utf8", timeout=50)
        if result.returncode == 77:
            self.skipTest("pdftools/jsonlite unavailable")
        self.assertEqual(result.returncode, 0, result.stderr[:500])
        base = self.pkg / "example_output/preview.pdf"
        good = self.work / "compact.pdf"
        with pymupdf.open(good) as doc:
            # An extra line must invalidate the placement-only comparison.
            doc[0].draw_line((8, 8), (18, 28))
            doc.save(self.work / "extra.pdf")
        files = [self.work / (key + ".pdf") for key in ("compact", "changed", "redrawn", "extra")]
        before = self.snapshot()
        res = compare_label_layouts(base, files)
        self.assertEqual(res["baseline_issues"], 0)
        self.assertEqual(res["best_index"], 0, res["results"][0])
        accepted, recolored, redrawn, extra = res["results"]
        self.assertTrue(accepted["closer_at_same_style"])
        self.assertEqual(accepted["names_in_own_slot"], 288)
        self.assertGreater(accepted["baseline_outward_p90_pt"] - accepted["outward_p90_pt"], 3.)
        self.assertFalse(recolored["closer_at_same_style"])
        self.assertNotIn("outward_p90_pt", redrawn)
        self.assertNotIn("outward_p90_pt", extra)
        self.assertEqual(before, self.snapshot())
        self.assertNotIn("Name27", json.dumps(res))

    def change_layout_for_comparison(self):
        profile.prepare(self.pkg, LIB, changes={"body_radius": .322, "item_layout": "paired",
                                               "item_pt": 4.5, "item_row_gap_pt": 7})

    @unittest.skipUnless(shutil.which("Rscript") and importlib.util.find_spec("pymupdf"), "R and PDF required")
    def test_offline_trials_measure_all_names_and_leave_no_files_or_verdict(self):
        # The renderer uses named columns. The temporary proof must bind
        # the same matrix even if the caller keeps extra descriptions.
        path = self.pkg / "example_input/members.tsv"
        rows = path.read_text(encoding="utf8").splitlines()
        rows[0] += "\tpattern"
        path.write_text("\n".join([rows[0]] + [r + "\tcategory" for r in rows[1:]]) + "\n", encoding="utf8")
        before = self.snapshot()
        res = self.check()
        self.assertTrue(res, "Expected a complete scratch proof on the current inputs")
        self.assertLessEqual(len(res["options"]), 2)
        for opt in res["options"]:
            self.assertEqual(opt["names_in_own_slot"], 288)
            self.assertEqual(opt["group_marks_in_place"], 4)
            self.assertAlmostEqual(opt["changes"]["body_radius"], .322)
            self.assertGreaterEqual(opt["ink_runs"], 292)
            self.assertGreaterEqual(opt["outward_p90_pt"], 0.)
            self.assertGreater(opt["names_within_1pt"], 0)
        self.assertNotIn("verdict", res)
        self.assertNotIn("Name27", json.dumps(res))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(list(self.work.iterdir()), [])
