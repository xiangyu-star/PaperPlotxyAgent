"""Profile tests use generated matrices, never a publication or a previous case."""
import csv
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from agent.react_tool_agent import build_default_registry, parameter_issue
from scripts.blind_trial import SKILL
from tools import membership_plot as renderer
from tools.pdf_text_audit import audit_pdf_text_collisions


ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / SKILL
SETTINGS = dict(source_keys=["A", "B", "C"],
                positive_titles=["High {A}^+", "High B", "High C"],
                negative_titles=["Low {A}^-", "Low B", "Low C"],
                positive_colors=["#D77F22", "#B24322", "#8B3028"],
                negative_colors=["#76BB83", "#448C8C", "#255C83"])


class MembershipTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root / "jobs" / "case" / "package"
        self.folder.mkdir(parents=True)
        (self.folder / "example_input").mkdir()
        for name in ("main.R", "plot.R", "package_list.txt"):
            shutil.copyfile(LIBRARY/"assets/protected-template"/(name + ".template"), self.folder/name)
        self.contract = self.folder/"backend_contract.json"
        self.contract.write_text(json.dumps(dict(entrypoint="main.R", backend="plot.R",
                                                  delivery_profile="compact", sources={"state": "test"})))
        self.main = self.folder/"main.R"
        self.plot = self.folder/"plot.R"

    def create(self, **kw):
        return renderer.prepare(self.folder, LIBRARY, settings={**SETTINGS, **kw})

    def change(self, **values):
        return renderer.prepare(self.folder, LIBRARY, changes=values)

    def test_missing_optional_styles_report_one_candidate_without_binding_it(self):
        path = self.folder / "example_input/members.tsv"
        initial = ("item\tA\tB\tC\tPrivateFlag\tPrivateAnnotation\n"
                   "PrivateOne\t1\t-1\t0\t1\tNS\nPrivateTwo\t1\t-1\t0\t0\tNS\n"
                   "PrivateThree\t1\t1\t1\t1\t***\n")
        path.write_text(initial, encoding="utf8")
        result = self.create()
        self.assertEqual(result["unbound_style_candidates"], {
            "emphasis": {"column_1based": 5, "ones": 2},
            "mark": {"column_1based": 6, "marked_groups": 2}})
        self.assertIn("final source filters", result["style_check"])
        self.assertNotIn("Private", repr(result))
        self.assertEqual(path.read_text(encoding="utf8"), initial)
        self.assertNotIn("PrivateFlag", self.contract.read_text(encoding="utf8"))
        self.assertNotIn("unbound_style_candidates", self.change(emphasize=False, show_marks=False))
        path.write_text(initial.replace("PrivateFlag", "emphasis").replace("PrivateAnnotation", "mark"))
        self.assertNotIn("unbound_style_candidates", self.change(emphasize=True, show_marks=True))

    def test_style_candidates_abstain_on_ambiguous_or_invalid_data(self):
        path = self.folder / "example_input/members.tsv"
        self.create()
        rows = ("item\tA\tB\tC\tone\ttwo\tthree\n"
                "x\t1\t-1\t0\t1\t0\tNS\ny\t1\t-1\t0\t0\t1\t**\nz\t1\t1\t1\t0\t0\t***\n")
        # Two binary columns, and conflicting marks within one group.
        for data in (rows, rows.replace("two", "rank.D"),
                     rows.replace("\t-1\t", "\tNA\t", 1).replace("two", "emphasis"),
                     rows.replace("one", "emphasis").replace("three", "mark"),
                     rows.replace("0\t0\t1\t**", "0\t0\t1\tNS").replace("\nz\t", "\nx\t")):
            path.write_text(data)
            self.assertNotIn("unbound_style_candidates", self.change(item_pt=5))

    def test_installs_matching_defaults_and_conditional_layers(self):
        report = self.create()
        self.assertTrue(report["ok"])
        self.assertTrue(80 <= report["parameter_count"] <= 100)
        spec = json.loads(self.contract.read_bytes())
        groups = {r["group"] for r in spec["parameters"]}
        for lang in ("cn", "en"):
            titles = spec["parameter_group_titles"][lang]
            self.assertEqual(set(titles), groups)
            self.assertEqual(len(set(titles.values())), len(groups))
            for title in titles.values():
                self.assertNotIn("_", title)
                if lang == "cn":
                    self.assertRegex(title, r"[\u3400-\u9fff]")
        original = self.plot.read_bytes()
        self.assertNotIn(b"@plotxy", original)
        self.assertNotIn(b"references/", original)
        self.assertNotIn(b"circlize::", original)
        for name in report["defaults"]:
            self.assertIn(f"  {name} = ", self.main.read_text("utf8"))
            self.assertIn("p$" + name, original.decode())
        self.change(mark_pt=8.5, positive_titles=["A", "B", "C"])
        self.assertIn("mark_pt = 8.5,", self.main.read_text("utf8"))
        self.assertEqual(self.plot.read_bytes(), original)
        self.assertEqual(json.loads(self.contract.read_bytes())["sources"], {"state": "test"})
        with self.assertRaises(ValueError):
            self.create()

    def test_invalid_override_names_identify_the_field_and_preserve_other_settings_on_retry(self):
        before = self.contract.read_bytes()
        values = {"bearing": 315, "source_gap": .4, "group_gap": 2.25}
        with self.assertRaisesRegex(ValueError, "transparency.+link_opacity.+remaining overrides"):
            self.create(defaults={**values, "transparency": .3})
        self.assertEqual(before, self.contract.read_bytes())
        report = self.create(defaults={**values, "link_opacity": .7})
        self.assertEqual(report["angular_scale"]["bearing_deg"], 315)
        self.assertEqual(report["angular_scale"]["source_gap_deg"], .4)
        self.assertEqual(report["angular_scale"]["group_gap_deg"], 2.25)
        self.assertEqual(report["defaults"]["link_opacity"], .7)
        self.assertEqual(report["title_check"]["opposite_superscripts_at_source_numbers"], [1])
        self.assertEqual(report["defaults"]["negative_titles"], SETTINGS["negative_titles"])
        with self.assertRaisesRegex(ValueError, "link_opacty.+link_opacity"):
            self.change(link_opacty=.6)
        self.assertNotIn("title_check", self.change(negative_titles=["Low {A}^+", "Low B", "Low C"]))

    def test_endpoint_examples_use_all_edges_and_a_common_source_unit(self):
        examples = [dict(degree=2, source_width=2, item_width=18),
                    dict(degree=3, source_width=2, item_width=12)]
        report = self.create(endpoint_examples=examples, bearing_anchor="start", defaults={"bearing": -31})
        self.assertEqual(report["defaults"]["item_weight"], 18)
        self.assertTrue(report["angular_scale"]["agrees_with_initial_examples"])
        self.assertEqual(report["angular_scale"]["item_end_per_edge_by_degree"], {"1": 18, "2": 9, "3": 6})
        spec = json.loads(self.contract.read_bytes())
        self.assertEqual(spec["scientific_rules"]["endpoint_examples"], examples)
        self.assertEqual(spec["bearing_anchor"], "start")
        self.assertIn("首个来源起点", self.main.read_text("utf8"))
        self.assertTrue(self.change(item_pt=5)["angular_scale"]["agrees_with_initial_examples"])
        self.assertFalse(self.change(item_weight=6)["angular_scale"]["agrees_with_initial_examples"])
        self.assertFalse(self.change(item_weight=0)["angular_scale"]["agrees_with_initial_examples"])

    def test_contradictory_or_unsafe_widths_do_not_install_a_profile(self):
        a = dict(degree=2, source_width=1, item_width=9)
        b = dict(degree=3, source_width=1, item_width=6)
        before = self.contract.read_bytes()
        for values in [[], [a, a], [a, dict(b, item_width=9)], [a, dict(b, source_width=2, item_width=12)],
                       [dict(a, degree=True)], [dict(a, degree=4)], [dict(a, source_width=0)],
                       [dict(a, item_width=float("inf"))], [dict(a, item_width="9")], [{}], ""]:
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.create(endpoint_examples=values)
        with self.assertRaisesRegex(ValueError, "item_weight=18"):
            self.create(endpoint_examples=[a, b], defaults={"item_weight": 9})
        with self.assertRaises(ValueError):
            self.create(bearing_anchor="arbitrary")
        self.assertEqual(self.contract.read_bytes(), before)

    def test_rejects_invalid_data_and_preserves_customized_files(self):
        for args in (dict(source_keys=["A", "B", "B"]), dict(source_keys=["A", "item", "C"]),
                     dict(source_keys=["A", "B"]), dict(positive_colors=["red"] * 3),
                     dict(defaults={"item_pt": float("nan")}), dict(defaults={"item_pt": True}),
                     dict(defaults={"dpi": 1.6}), dict(negative_titles=["a\nb"] * 3)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.create(**args)
        self.create()
        for patch in [dict(extra=True), dict(show_grid="FALSE"), dict(dpi=9999),
                      dict(figure_width=30, figure_height=30), dict(negative_colors=["#FF4433"])]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.change(**patch)
        self.main.write_text("custom drawing")
        before = self.contract.read_bytes()
        with self.assertRaises(ValueError):
            self.change(major_step=20)
        self.assertEqual(before, self.contract.read_bytes())
        self.assertEqual(self.main.read_text(), "custom drawing")

    def test_only_explicit_opt_in_and_current_case(self):
        name = "configure_membership_chords"
        lib = self.root/SKILL
        (lib/"references").mkdir(parents=True)
        (lib/"SKILL.md").touch()
        for f in ("signed-chords.R", "signed-profile.R"):
            shutil.copyfile(LIBRARY/"references"/f, lib/"references"/f)
        registry = build_default_registry(self.root)
        self.assertFalse(json.loads(registry.execute(name, {"settings": SETTINGS}))["ok"])
        registry.active_work = self.folder.parent/"_work"
        registry.active_work.mkdir()
        self.assertTrue(json.loads(registry.execute(name, {"settings": SETTINGS}))["ok"])
        self.assertTrue(json.loads(registry.execute(name, {"changes": {"positive_span": 19}}))["ok"])
        self.assertFalse(json.loads(registry.execute(name, {"changes": {"show_grid": 22}}))["ok"])

    def test_json_round_trip_preserves_scalar_controls_but_never_accepts_code_or_drift(self):
        self.create(defaults={"item_weight": 15.0, "grid_width": .04, "bearing": -30.0})
        spec = json.loads(self.contract.read_bytes())
        for row in spec["parameters"]:
            v = row["default"]
            if type(v) is float and v.is_integer():
                row["default"] = int(v)
        self.contract.write_text(json.dumps(spec), encoding="utf8")
        original = self.main.read_text("utf8").replace("grid_width = 0.04,", "grid_width = 0.040,")
        self.main.write_text(original, encoding="utf8")
        self.assertTrue(renderer._matches_main(original, spec["parameters"]))
        for literal in ("0.040000000000000000001", "0.4", "0.04 + 0", "4e-2", "0.040 # edit",
                        "0.04,\n  other = 0.04", "0.040L", '"0.040"', " 0.04", "-0.04"):
            with self.subTest(literal=literal):
                changed = original.replace("grid_width = 0.040,", "grid_width = " + literal + ",")
                self.main.write_text(changed, encoding="utf8")
                with self.assertRaisesRegex(ValueError, "Manually edited"):
                    self.change(link_order="rank")
                self.assertEqual(self.main.read_text("utf8"), changed)
        self.main.write_text(original, encoding="utf8")
        self.assertEqual(self.change(link_order="rank")["defaults"]["item_weight"], 15)

    def test_trial_reports_header_conflict_without_reinterpreting_or_copying_rows(self):
        work = self.folder.parent / "_work"
        work.mkdir()
        inputs = self.folder / "example_input"
        raw = b"item\tA\tB\tC\nprivate_value\t1\t0\t-1\n"
        (inputs / "members.tsv").write_bytes(raw)
        (inputs / "totals.tsv").write_bytes(b"source\tup\tdown\nA\t15\t25\n")
        result = renderer.try_layout(work, LIBRARY, settings=SETTINGS)
        report = result["input_check"]
        self.assertTrue(report["blank_active_scaffold"])
        self.assertEqual(report["tables"]["members.tsv"]["trial"], "absent")
        self.assertEqual(report["tables"]["totals.tsv"]["active"]["missing_columns"], ["positive", "negative"])
        trial = work.parent / report["trial_directory"]
        self.assertEqual(list(trial.iterdir()), [])
        with self.assertRaisesRegex(ValueError, "does not inherit"):
            renderer.adopt_trial(work, LIBRARY)
        (trial / "members.tsv").write_bytes(raw)
        (trial / "totals.tsv").write_bytes(b"source\tpositive\tnegative\nA\t15\t25\n")
        report = renderer.trial_inputs(work, LIBRARY)
        self.assertNotIn("private_value", json.dumps(report))
        self.assertEqual(report["tables"]["members.tsv"]["comparison"], "identical")
        self.assertEqual(report["tables"]["totals.tsv"]["comparison"], "header_only")
        with self.assertRaisesRegex(ValueError, "Only the headers differ"):
            renderer.adopt_trial(work, LIBRARY)
        (trial / "totals.tsv").write_bytes(b"source\tpositive\tnegative\nA\t25\t15\n")
        report = renderer.trial_inputs(work, LIBRARY)
        self.assertEqual(report["tables"]["totals.tsv"]["comparison"], "different_bytes")
        with self.assertRaisesRegex(ValueError, "Reconcile observations"):
            renderer.adopt_trial(work, LIBRARY)
        self.assertEqual((inputs / "totals.tsv").read_bytes(), b"source\tup\tdown\nA\t15\t25\n")

    def test_alternative_is_disposable_and_does_not_copy_current_science_or_approval(self):
        work = self.folder.parent / "_work"
        work.mkdir()
        self.main.write_text("custom implementation")
        self.plot.write_text("handwritten plot")
        (self.folder / "example_input/source.tsv").write_text("private contents")
        before = {p: p.read_bytes() for p in self.folder.rglob("*") if p.is_file()}
        with self.assertRaises(ValueError):
            renderer.try_layout(work, LIBRARY, settings={**SETTINGS, "source_keys": ["dup", "dup"]})
        self.assertEqual(list(work.iterdir()), [])
        result = renderer.try_layout(work, LIBRARY, settings=SETTINGS)
        self.assertTrue(result["trial_only"])
        scratch = self.folder.parent / result["directory"]
        self.assertEqual(list((scratch / "example_input").iterdir()), [])
        self.assertNotIn("sources", json.loads((scratch / "backend_contract.json").read_bytes()))
        self.assertFalse((scratch / "example_output").exists())
        self.assertFalse((scratch / "figure_ref").exists())
        renderer.try_layout(work, LIBRARY, changes={"title_pt": 8})
        self.assertIn("title_pt = 8", (scratch / "main.R").read_text("utf8"))
        with self.assertRaises(ValueError):
            renderer.try_layout(work, LIBRARY, settings=SETTINGS)
        with self.assertRaises(ValueError):
            renderer.try_layout(self.folder, LIBRARY, settings=SETTINGS)
        self.assertEqual({p: p.read_bytes() for p in self.folder.rglob("*") if p.is_file()}, before)

    def test_checked_trial_regenerates_only_approved_profile_and_two_tables(self):
        work = self.folder.parent / "_work"
        work.mkdir()
        result = renderer.try_layout(work, LIBRARY, settings={**SETTINGS, "bearing_anchor": "start",
            "endpoint_examples": [{"degree": 2, "source_width": 1, "item_width": 18}]})
        scratch = self.folder.parent / result["directory"]
        renderer.try_layout(work, LIBRARY, changes={"item_pt": 5.1})
        self.main.write_text(self.main.read_text("utf8").replace("__PAPER_IDENTITY__", "Example")
                             .replace("__FIGURE_PANEL__", "A").replace("__FIGURE_READY_FILE__", "data.tsv"))
        for file in ("members.tsv", "totals.tsv", "other.R"):
            (scratch / "example_input" / file).write_bytes(b"a\tb\r\n")
        (scratch / "example_output").mkdir()
        (scratch / "example_output/preview.pdf").write_bytes(b"old")
        (scratch / "review.json").write_text("old")
        (self.folder / "example_input/other.tsv").write_text("keep")
        report = renderer.adopt_trial(work, LIBRARY)
        self.assertTrue(report["adopted_trial"])
        self.assertEqual(report["defaults"]["item_pt"], 5.1)
        self.assertEqual(report["defaults"]["item_weight"], 36)
        self.assertEqual(report["angular_scale"]["bearing_anchor"], "start")
        self.assertEqual(json.loads(self.contract.read_bytes())["sources"], {"state": "test"})
        self.assertEqual((self.folder / "example_input/members.tsv").read_bytes(), b"a\tb\r\n")
        self.assertEqual({p.name for p in (self.folder / "example_input").iterdir()},
                         {"members.tsv", "totals.tsv", "other.tsv"})
        self.assertFalse((self.folder / "example_output").exists())
        self.assertFalse((self.folder / "review.json").exists())
        with self.assertRaises(ValueError):
            renderer.adopt_trial(work, LIBRARY)

    def test_adoption_cannot_clobber_edits_or_import_modified_code_or_changed_data(self):
        work = self.folder.parent / "_work"
        work.mkdir()
        result = renderer.try_layout(work, LIBRARY, settings=SETTINGS)
        trial = self.folder.parent / result["directory"]
        with self.assertRaises(ValueError):
            renderer.adopt_trial(work, LIBRARY)
        (trial / "example_input/members.tsv").write_text("new")
        for path in (self.plot, self.main, trial / "main.R", trial / "plot.R",
                     self.folder / "example_input/members.tsv", self.folder / "example_input/totals.tsv"):
            raw = path.read_bytes() if path.exists() else None
            path.write_bytes((raw or b"") + b"\n# change")
            before = {p: p.read_bytes() for p in self.folder.rglob("*") if p.is_file()}
            with self.subTest(path=path), self.assertRaises(ValueError):
                renderer.adopt_trial(work, LIBRARY)
            self.assertEqual({p: p.read_bytes() for p in self.folder.rglob("*") if p.is_file()}, before)
            if raw is None:
                path.unlink()
            else:
                path.write_bytes(raw)

    def test_alternative_refuses_redirects_and_mixed_install_modes(self):
        work = self.folder.parent / "_work"
        work.mkdir()
        with self.assertRaises(ValueError):
            renderer.try_layout(work, LIBRARY, changes={"major_step": 100})
        with self.assertRaises(ValueError):
            renderer.try_layout(work, LIBRARY, settings=SETTINGS, changes={"major_step": 100})
        self.assertEqual(list(work.iterdir()), [])
        (work / "membership_trial").write_text("reserved")
        with self.assertRaises(ValueError):
            renderer.try_layout(work, LIBRARY, settings=SETTINGS)
        self.assertEqual((work / "membership_trial").read_text(), "reserved")

    @unittest.skipUnless(shutil.which("Rscript") and importlib.util.find_spec("pymupdf"), "R and PDF required")
    def test_title_components_have_one_baseline_with_raised_editable_suffixes(self):
        import pymupdf
        self.create()
        program = """
source("plot.R", local = TRUE)
if (!capabilities("cairo")) quit(status = 77)
cairo_pdf("labels.pdf", width = 6, height = 6, pointsize = 10)
par(mar = rep(0, 4), xaxs = "i", yaxs = "i")
plot.new()
plot.window(c(-216, 216), c(-216, 216))
for (j in 1:4) {
  parts <- heading_runs("Phase {Region2}^hi", 8, j)
  stopifnot(identical(parts$text, c("Phase ", "Region2", "hi")),
            all(parts$lift[1:2] == 0), parts$lift[3] > 0, parts$width > parts$start[3])
  paint_heading(parts, c(5, 115, 208, 288)[j], 110, "black", j >= 3)
}
stopifnot(identical(heading_runs("Plain", 8, 1)$text, "Plain"),
          identical(heading_runs("{Region}", 8, 2)$text, "Region"),
          identical(heading_runs("Fig {A}^+", 8, 1)$text, c("Fig ", "A", "+")),
          identical(heading_runs("C {incomplete", 8, 2)$text, "C {incomplete"))
# The long tick in the east limits the east heading only. The north and
# south headings are longer, so their available page margin matters.
pos <- heading_distances(c(0, 90, 180, 270), c(43, 43, 43, 15), rep(8, 4),
                         c(100, 100), c(200, 200), 64, 38, 2, rep(4, 4),
                         c(359, 90, 182), c(48, 62, 55), 2)
stopifnot(all.equal(pos, c(55.75, 64, 57, 64)))
off <- heading_distances(c(0, 90), c(43, 43), c(8, 8), c(92, 103), c(200, 200),
                         64, 38, 2, c(4, 4), c(359, 86), c(51, 55), 2)
stopifnot(all.equal(off, c(53, 63.75)))
dev.off()
"""
        result = subprocess.run(["Rscript", "--vanilla", "-"], input=program, cwd=self.folder,
                                capture_output=True, encoding="utf8", timeout=25)
        if result.returncode == 77:
            self.skipTest("Cairo unavailable")
        self.assertEqual(result.returncode, 0, result.stderr[:500])
        path = self.folder / "labels.pdf"
        with pymupdf.open(path) as doc:
            runs = doc[0].get_texttrace()
        texts = ["".join(chr(c[0]) for c in run["chars"]).strip() for run in runs]
        indices = [i for i, v in enumerate(texts) if v == "hi"]
        self.assertEqual(len(indices), 4)
        for i in indices:
            self.assertEqual(texts[i-2:i], ["Phase", "Region2"])
            prefix, term, suffix = runs[i-2:i+1]
            u, v = term["dir"]
            x, y = term["chars"][-1][2]
            a, b = suffix["chars"][0][2]
            along = ((a-x)*u + (b-y)*v) / term["size"]
            rise = ((a-x)*v - (b-y)*u) / term["size"]
            self.assertTrue(.36 < along < .84, along)
            self.assertTrue(.2 < rise < .56, rise)
            self.assertAlmostEqual(suffix["size"]/term["size"], .7, delta=.015)
            for other in (prefix, suffix):
                self.assertAlmostEqual(u*other["dir"][0]+v*other["dir"][1], 1, delta=.001)
        check = audit_pdf_text_collisions(path)
        self.assertEqual((check["collision_count"], check["clipped_count"]), (0, 0))

    @unittest.skipUnless(shutil.which("Rscript") and importlib.util.find_spec("pymupdf"), "R and PDF required")
    def test_generated_backend_runs_outside_package_and_keeps_true_counts(self):
        def run(args, ok=True):
            res = subprocess.run(["Rscript", "--vanilla", *args], cwd=self.root,
                                 capture_output=True, text=True, encoding="utf8", timeout=45)
            self.assertEqual(res.returncode == 0, ok, res.stderr[:1000])
            return res.stdout

        missing = run(["-e", 'cat(all(vapply(c("jsonlite","pdftools"), requireNamespace, TRUE, quietly=TRUE)))'])
        if "TRUE" not in missing:
            self.skipTest("pdftools/jsonlite unavailable")
        self.create(defaults={"dpi": 120, "major_step": 100})
        pattern = [(1, 1, 1), (-1, -1, -1), (1, 1, 0), (-1, 0, -1), (1, -1, 1)]
        members = self.folder/"example_input/members.tsv"
        with members.open("w", encoding="utf8", newline="") as f:
            writer = csv.writer(f, delimiter="\t")
            writer.writerow(["item", "A", "B", "C", "emphasis", "mark"])
            for i in range(105):
                writer.writerow([f"E{i}", *pattern[i % len(pattern)], int(i % 8 == 0),
                                 ("NS", "*", "***", "", "**")[i % len(pattern)]])
        counts = self.folder/"example_input/totals.tsv"
        counts.write_text("source\tpositive\tnegative\nA\t504\t720\nB\t832\t123\nC\t114\t376\n")
        cfg = self.root/"test.json"
        cfg.write_text("{}")
        out = self.folder/"example_output"
        run([str(self.main)])
        self.assertEqual(parameter_issue(self.folder), "")
        a = audit_pdf_text_collisions(out/"preview.pdf")
        self.assertTrue(a["available"])
        # All path vertices, fills and draw positions are compared to the
        # exported intervals independently of the count of non-zero signs.
        expected = sum(sum(abs(x) for x in pattern[i % len(pattern)]) for i in range(105))
        paths = a["membership_coverage"]["pdf_ribbons"]
        self.assertEqual(paths["paint_positions_match_default"], expected)
        self.assertEqual(paths["both_ends_match"], expected)
        self.assertEqual(paths["source_color_matches_default"], expected)
        self.assertEqual(paths["opacity_matches_default"], expected)
        style = a["membership_coverage"]["pdf_label_styles"]
        self.assertEqual(style["unique_labels_checked"], 105)
        self.assertEqual(style["matching_defaults"]["rgb"], 105)
        self.assertEqual(style["matching_defaults"]["size"], 105)
        self.assertEqual(a["radial_capacity"]["one_row_probe"]["names"], 105)
        self.assertEqual(a["radial_capacity"]["ink"]["contact_count"], 0)
        self.assertEqual((a["collision_count"], a["clipped_count"]), (0, 0))
        # With adjacent scales, a terminal number can be closer than one
        # numeral height to the following zero. Test every printed value
        # against its own physical ray, not just the total number of labels.
        import math
        import pymupdf
        with (out/"preview.sources.tsv").open(encoding="utf8") as f:
            sources = list(csv.DictReader(f, delimiter="\t"))
        ticks = []
        for row in sources:
            for side in ("positive", "negative"):
                extent = int(row[side + "_total"])
                first = float(row[side + "_start_deg"])
                unit = float(row[side + "_width_deg"]) / extent
                ticks.extend((str(k), (first + k * unit) % 360) for k in range(0, extent + 1, 100))
        with pymupdf.open(out/"preview.pdf") as doc:
            actual = []
            for span in doc[0].get_texttrace():
                label = "".join(chr(part[0]) for part in span["chars"]).strip()
                if label.isdigit():
                    x, y = span["dir"]
                    actual.append((label, math.degrees(math.atan2(x, -y)) % 360))
        self.assertEqual(len(actual), len(ticks))
        for label, angle in ticks:
            match = min((abs((b - angle + 180) % 360 - 180), i)
                        for i, (name, b) in enumerate(actual) if name == label)
            self.assertLess(match[0], .005)
            actual.pop(match[1])
        expected = sum(sum(map(abs, pattern[i % len(pattern)])) for i in range(105))
        self.assertEqual(len((out/"preview.links.tsv").read_text().splitlines()), expected+1)
        self.assertEqual(len((out/"preview.items.tsv").read_text().splitlines()), 106)
        self.assertIn("A\t504\t720", (out/"preview.sources.tsv").read_text())
        digest = lambda: sha256((out/"preview.png").read_bytes()).hexdigest()
        initial = digest()
        shutil.rmtree(out)
        run([str(self.plot), "--config", str(cfg)])
        self.assertEqual(digest(), initial)
        cfg.write_text('{"item_weight":25}')
        run([str(self.plot), "--config", str(cfg)])
        self.assertNotEqual(digest(), initial)
        with (out/"preview.items.tsv").open(encoding="utf8") as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        with (out/"preview.links.tsv").open(encoding="utf8") as f:
            edges = list(csv.DictReader(f, delimiter="\t"))
        self.assertEqual(len(rows), 105)
        self.assertEqual(len(edges), expected)
        self.assertEqual(len({round(float(r["width_deg"]), 5) for r in rows}), 1)
        for row in rows:
            occupied = sum(float(r["target_width_deg"]) for r in edges if r["item"] == row["item"])
            self.assertAlmostEqual(occupied, float(row["width_deg"]), places=6)
        counts.write_text("source\tpositive\tnegative\tpositive_offset\tnegative_offset\n"
                          "A\t504\t720\t1.5\t2\nB\t832\t123\t0\t1\nC\t114\t376\t3\t4\n")
        cfg.write_text('{"item_weight":25,"link_origin_fill":0.8,"link_target_fill":0.6}')
        run([str(self.plot), "--config", str(cfg)])
        with (out/"preview.sources.tsv").open(encoding="utf8") as f:
            sectors = {r["source"]: r for r in csv.DictReader(f, delimiter="\t")}
        with (out/"preview.links.tsv").open(encoding="utf8") as f:
            edges = list(csv.DictReader(f, delimiter="\t"))
        self.assertEqual(min(float(r["source_start"]) for r in edges
                             if r["source"] == "A" and r["sign"] == "1"), 1.5)
        for r in edges:
            bank = sectors[r["source"]]
            side = "positive" if r["sign"] == "1" else "negative"
            unit = float(bank[side + "_width_deg"]) / int(bank[side + "_total"])
            start = float(bank[side + "_start_deg"]) + float(r["source_start"]) * unit
            self.assertAlmostEqual(float(r["source_start_deg"]), start % 360, places=6)
            self.assertAlmostEqual(float(r["source_width_deg"]), unit, places=6)
            self.assertEqual(r["link_drawn"], "TRUE")
            for endpoint, fraction in [("source", .8), ("target", .6)]:
                w = float(r[endpoint + "_width_deg"])
                pos = float(r[endpoint + "_start_deg"])
                self.assertAlmostEqual(float(r[endpoint + "_fill_width_deg"]), w * fraction, places=6)
                self.assertAlmostEqual(float(r[endpoint + "_fill_start_deg"]),
                                       (pos + w * (1 - fraction) / 2) % 360, places=6)
        valid = counts.read_text()
        for bad in ("-1", "500", "Inf", "xyz"):
            counts.write_text(valid.replace("1.5", bad))
            run([str(self.main)], ok=False)
        counts.write_text(valid)
        originals = members.read_text()
        lines = originals.splitlines()
        staged = [lines[0] + "\trank.A\trank.B\trank.C"]
        for i, row in enumerate(lines[1:]):
            directions = row.split("\t")[1:4]
            ranks = [str(400 - i * 3 - j if v != "0" else 0) for j, v in enumerate(directions)]
            staged.append(row + "\t" + "\t".join(ranks))
        ranked = "\n".join(staged) + "\n"
        members.write_text(ranked)
        cfg.write_text('{"link_order":"reverse_rank","item_weight":25}')
        run([str(self.plot), "--config", str(cfg)])
        report = audit_pdf_text_collisions(out/"preview.pdf")["membership_coverage"]["endpoint_allocation"]
        self.assertEqual(report["item_slots_in_supplied_order"], 105)
        self.assertEqual(report["source_arcs_in_supplied_order"], 6)
        self.assertEqual(report["item_total_in_source_units"], 25)
        self.assertNotIn("declared_layout", report)  # The CLI overrode a fixed-bank contract.
        self.change(item_weight=25)
        projection = audit_pdf_text_collisions(out/"preview.pdf")["membership_coverage"][
            "endpoint_allocation"]["declared_layout"]
        self.assertEqual(projection["matching_source_arcs"], 6)
        self.assertEqual(projection["matching_item_slots"], 105)
        self.assertEqual(projection["items_by_side"], [63, 42])
        self.change(item_weight=0)
        for data in (ranked.replace("rank.C", "rank.D"), ranked.replace("\t400\t", "\t399\t"),
                     ranked.replace("\t400\t", "\t0\t"), originals):
            members.write_text(data)
            run([str(self.plot), "--config", str(cfg)], ok=False)
        members.write_text(originals)
        cfg.write_text('{"negative_colors":["#00AA88","#00CC99","#112299"]}')
        run([str(self.plot), "--config", str(cfg)])
        changed = digest()
        self.assertNotEqual(changed, initial)
        for invalid in ('{"unknown":1}', '{"dpi":0}', '{"tick_pt":null}', '["one"]', '{"major_step":"50"}',
                        '{"major_step":2.5}', '{"major_step":1,"minor_divisions":20}'):
            cfg.write_text(invalid)
            run([str(self.plot), "--config", str(cfg)], ok=False)
            self.assertEqual(digest(), changed)
        counts.write_text("source\tpositive\tnegative\nA\t1\t720\nB\t832\t123\nC\t114\t376\n")
        run([str(self.main)], ok=False)
        self.assertEqual(digest(), changed)
        counts.unlink()
        run([str(self.main)])
        self.assertNotIn("A\t504\t720", (out/"preview.sources.tsv").read_text())
        members.write_text(members.read_text().replace("E100\t", "E10\t"))
        run([str(self.main)], ok=False)

    @unittest.skipUnless(shutil.which("Rscript") and importlib.util.find_spec("pymupdf"), "R and PDF required")
    def test_packed_labels_preserve_items_at_high_density_and_true_bearings(self):
        self.create(defaults={"dpi": 96, "major_step": 50})
        members = self.folder/"example_input/members.tsv"
        with members.open("w", encoding="utf8", newline="") as f:
            writer = csv.writer(f, delimiter="\t")
            writer.writerow(["item", "A", "B", "C", "emphasis", "mark"])
            for n in range(360):
                signs = [(1, 1, 0), (-1, -1, 0), (0, 1, 1), (0, -1, -1)][n % 4]
                writer.writerow([f"Qt{n}", *signs, int(n % 27 == 0), "NS"])
        script = """
source("plot.R")
if (!all(vapply(c("pdftools","jsonlite"), requireNamespace, TRUE, quietly=TRUE))) quit(status=77L)
angles <- c(359.9, .1, .5, 62, 170)
anchor <- pack_item_rays(angles, rep(.6,5), rep(8,5), 160, rep(210,5), 1)
stopifnot(all(diff(sort(anchor[1:3])) >= 9), all(anchor[4:5] == 160))
triangle <- pack_item_rays(angles, rep(.6,5), rep(8,5), 160, rep(210,5), 1, paired=TRUE)
stopifnot(identical(anchor, triangle))
chain <- c(358, 359, 0, 1, 2)
two <- pack_item_rays(chain, rep(.6,5), rep(8,5), 160, rep(210,5), 1, paired=TRUE)
stopifnot(identical(two, c(160,169,160,169,160)))
# Mixed widths can create unnecessary extra rows with sequential first-fit.
# A compact assignment exists with the shortest alternate labels kept close.
span <- c(13, 9, 7, 15, 12, 11, 18)
travel <- pack_item_rays(1:7, rep(.6,7), span, 160, rep(210,7), 1) - 160
stopifnot(max(travel) <= 16, min(travel) == 0,
          all(diff(travel) >= head(span, -1) + 1 | -diff(travel) >= tail(span, -1) + 1))
# If neither parity fits, the adaptive solution must be retained.
limit <- c(169,169,190,190,190)
stopifnot(identical(pack_item_rays(chain, rep(.6,5), rep(8,5), 160, limit, 2, paired=TRUE),
                    pack_item_rays(chain, rep(.6,5), rep(8,5), 160, limit, 2)))
advice <- character()
y <- withCallingHandlers(render_membership(".", list(item_layout="aligned")),
                         warning=function(w) {
                           advice <<- c(advice, conditionMessage(w))
                           invokeRestart("muffleWarning")
                         })
x <- render_membership(".")
z <- render_membership(".", list(item_layout="paired_narrow", item_pt=4.95, item_row_gap_pt=1.2,
                                 title_face=6L))
stopifnot(identical(x$labels,z$labels), identical(x$layout,z$layout))
tables <- list.files("example_output", pattern="[.]tsv$", full.names=TRUE)
before <- tools::md5sum(tables)
w <- render_membership(".", list(item_layout="packed_narrow", item_pt=4.95, item_row_gap_pt=1.2,
                                 title_face=6L))
stopifnot(identical(x$labels,w$labels), identical(x$layout,w$layout),
          length(tables) == 3L, identical(before,tools::md5sum(tables)))
stopifnot(nrow(x$layout$edge) == 720L, length(x$labels) == 360L, all(x$labels))
stopifnot(any(grepl("Single-row layout",advice,fixed=TRUE)), identical(x$labels, y$labels))
"""
        result = subprocess.run(["Rscript", "--vanilla", "-"], cwd=self.folder, input=script,
                                capture_output=True, text=True, encoding="utf8", timeout=45)
        if result.returncode == 77:
            self.skipTest("pdftools/jsonlite unavailable")
        self.assertEqual(result.returncode, 0, result.stderr[:1000])
        pdf = audit_pdf_text_collisions(self.folder/"example_output/preview.pdf")
        self.assertTrue(pdf["available"])
        self.assertGreaterEqual(pdf["total_labels"], 360)
        self.assertEqual((pdf["collision_count"], pdf["clipped_count"]), (0, 0))
        self.assertEqual(pdf["radial_capacity"]["ink"]["contact_count"], 0)
        self.assertGreaterEqual(pdf["radial_capacity"]["ink"]["label_count"], 360)
        self.assertFalse(pdf["radial_capacity"]["ink"].get("partial_coverage"))
        alignment = pdf["membership_coverage"]["angular_alignment"]
        self.assertEqual(alignment["name_rays_in_own_slot"], 360)
        self.assertEqual(alignment["marked_groups_in_place"], 4)
