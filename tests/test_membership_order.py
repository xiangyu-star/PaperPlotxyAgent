"""An inspected method must be reconciled to the full signed relation before reuse."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent.react_tool_agent import build_default_registry
from scripts.blind_trial import SKILL
from tools import membership_order as order, membership_plot as backend


LIB = Path(__file__).resolve().parents[1] / SKILL
SETTINGS = dict(source_keys=["A", "B"], positive_titles=["A+", "B+"], negative_titles=["A-", "B-"],
                positive_colors=["#AA2233", "#AA8811"], negative_colors=["#228855", "#225588"],
                defaults={"item_weight": 20, "body_aspect": 1.09, "dpi": 96})
ARGS = dict(table="_work/selected.tsv", source="group", item="entity", direction="status",
            positive="high", negative="low", source_levels=["left", "right"],
            item_ties="direction_then_source", link_sort=True, link_decreasing=True, padding="half_remainder_self")
EDGES = ("group\tentity\tstatus\nright\tZulu\thigh\nright\tAble\thigh\nright\tRose\tlow\n"
         "left\tAble\thigh\nleft\tZulu\thigh\nleft\tRose\tlow\n")
MEMBERS = "item\tA\tB\temphasis\tmark\nZulu\t1\t1\t1\t**\nRose\t-1\t-1\t0\tNS\nAble\t1\t1\t0\t**\n"
TOTALS = "source\tpositive\tnegative\nB\t16\t15\nA\t18\t11\n"


class NativeOrderTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.work = self.root / "jobs/current/_work"
        self.work.mkdir(parents=True)
        self.src = self.work / "selected.tsv"
        self.src.write_text(EDGES)
        self.folder = self.work.parent / "package"
        self.inp = self.folder / "example_input"
        self.inp.mkdir(parents=True)
        for filename in ("main.R", "plot.R", "package_list.txt"):
            shutil.copyfile(LIB / "assets/protected-template" / (filename + ".template"), self.folder / filename)
        self.contract = self.folder / "backend_contract.json"
        self.contract.write_text(json.dumps(dict(entrypoint="main.R", backend="plot.R", delivery_profile="compact")))
        backend.prepare(self.folder, LIB, settings=SETTINGS)
        (self.inp / "members.tsv").write_text(MEMBERS)
        (self.inp / "totals.tsv").write_text(TOTALS)

    def snapshot(self):
        return {p.relative_to(self.folder): sha256(p.read_bytes()).hexdigest()
                for p in self.folder.rglob("*") if p.is_file()}

    def call(self, **args):
        return order.apply_order(self.work, LIB, {**ARGS, **args}, "Rscript", os.environ.copy())

    def test_workspace_and_work_paths_resolve_to_the_identical_prepared_table(self):
        target = self.work / "inputs/edges.tsv"
        target.parent.mkdir()
        target.write_text(EDGES)
        for name in ("inputs/edges.tsv", "_work/inputs/edges.tsv", "jobs/current/_work/inputs/edges.tsv",
                     r"jobs\current\_work\inputs\edges.tsv"):
            with self.subTest(name=name):
                self.assertEqual(order._validated(self.work, dict(ARGS, table=name)), target)

    def test_workspace_prefix_does_not_bypass_case_and_directory_checks(self):
        for name in ("jobs/other/_work/a.tsv", "jobs/current/package/a.tsv", "jobs/current/_work",
                     "_work/jobs/current/_work/a.tsv", "/jobs/current/_work/a.tsv",
                     *(f"jobs/current/_work/{suffix}" for suffix in
                       ("../a.tsv", "jobs/a.tsv", "_work/a.tsv", "repo/a.tsv", "REPO_copy/a.tsv",
                        "visual_audit/a.tsv", "membership_trial/a.tsv", "a/b/c/d/e.tsv"))):
            with self.subTest(name=name), self.assertRaises(ValueError):
                order._validated(self.work, dict(ARGS, table=name))

    def test_input_failures_never_call_the_library_or_modify_observations(self):
        before = self.snapshot()
        with patch("tools.membership_order._compute") as run:
            for bad in (dict(table="../selected.tsv"), dict(table="repo/old.tsv"),
                        dict(item="group"), dict(negative="high"), dict(link_decreasing=1),
                        dict(padding="none"), dict(item_ties="guess"), dict(source_levels=["left", "left"])):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    self.call(**bad)
            for text in (EDGES.replace("Rose", "Alien", 1), EDGES.replace("low", "high", 1),
                         EDGES + "left\tAble\thigh\n", EDGES.rsplit("\n", 2)[0] + "\n", ""):
                self.src.write_text(text)
                with self.assertRaises(ValueError):
                    self.call()
            run.assert_not_called()
        self.assertEqual(self.snapshot(), before)

    def test_source_only_allows_quoted_header_after_an_exact_signed_join(self):
        quoted = "\n".join("\t".join(f'"{cell}"' for cell in row.split("\t"))
                           for row in EDGES.splitlines()) + "\n"
        with self.assertRaises(ValueError):
            order._table(quoted, ["group", "entity", "status"])
        original = self.snapshot()
        with patch("tools.membership_order._compute", side_effect=ValueError("reached layout")) as compute:
            for bad in (quoted.replace('"right"', '"left"', 1),
                        quoted.replace('"Zulu"', '"Zulu\tX"', 1),
                        quoted.replace('"low"', '"low"x', 1),
                        quoted.replace('"status"', 'status', 1)):
                self.src.write_text(bad)
                with self.assertRaises(ValueError):
                    self.call()
                compute.assert_not_called()
            self.src.write_text(quoted)
            with self.assertRaisesRegex(ValueError, "reached layout"):
                self.call()
            compute.assert_called_once()
        self.assertEqual(original, self.snapshot())

    def test_only_surrogate_ids_and_numeric_widths_reach_native_command(self):
        before = self.snapshot()
        def inspect(cmd, **kwargs):
            path = Path(kwargs["cwd"])
            self.assertEqual(sorted(p.name for p in path.iterdir()), ["edges.tsv", "flags.json", "prepare.R"])
            rows = (path / "edges.tsv").read_text()
            self.assertIn("b1\ti0\t1\t10.0", rows)
            self.assertNotIn("Zulu", rows)
            self.assertNotIn("left", rows)
            self.assertNotIn("library(", (path / "prepare.R").read_text())
            raise subprocess.TimeoutExpired("prepare", 30)
        with patch("tools.membership_order.run_script", side_effect=inspect):
            with self.assertRaisesRegex(ValueError, "timed out"):
                self.call()
        self.assertEqual(self.snapshot(), before)

    def test_presentation_only_install_and_distinct_tie_modes(self):
        original = (self.folder/"plot.R").read_bytes()
        result = dict(rank=[6, 5, 4, 3, 2, 1], paint="reverse_rank", version="test",
                      offsets={"b0": 8, "b1": 7, "b2": 5, "b3": 7})
        with patch("tools.membership_order._compute", return_value=result):
            for rule, expected in (("members", ["Zulu", "Rose", "Able"]), ("first_edge", ["Zulu", "Able", "Rose"]),
                                   ("direction_then_source", ["Able", "Zulu", "Rose"])):
                (self.inp/"members.tsv").write_text(MEMBERS)
                response = self.call(item_ties=rule)
                self.assertEqual(response["source_blocks"], [1, 0])
                self.assertEqual(response["ordered_table_sha256"], sha256(self.src.read_bytes()).hexdigest())
                text = (self.inp/"members.tsv").read_text()
                self.assertEqual([r.split("\t")[0] for r in text.splitlines()[1:]], expected)
                self.assertIn("Zulu\t1\t1\t1\t**\t2\t6", text)
                self.assertIn("B\t16\t15\t7\t7", (self.inp/"totals.tsv").read_text())
                self.assertNotIn("Zulu", json.dumps(response))
            self.assertEqual((self.folder/"plot.R").read_bytes(), original)
            self.assertIn('link_order = "reverse_rank"', (self.folder/"main.R").read_text(encoding="utf8"))
            before = self.snapshot()
            broken = dict(result, rank=[1, 1, 2, 3, 4, 5])
            with patch("tools.membership_order._compute", return_value=broken):
                with self.assertRaises(ValueError):
                    self.call()
            self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.src.read_text(), EDGES)

    def test_evidence_of_unsorted_blocks_requires_a_method_decision_before_installation(self):
        shutil.copytree(LIB, self.root / SKILL)
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        repo = self.work / "repo"
        repo.mkdir()
        script = repo / "diagram.R"
        excerpt = ('t <- rbindlist(x, idcol="origin") |> arrange(origin, state)\n'
                   'chordDiagram(t,link.sort=TRUE,link.decreasing=TRUE)')
        script.write_text(excerpt)
        registry.plot_calls.inspect(self.work, script, excerpt, 1)
        def apply(**extra):
            return json.loads(registry.execute("configure_membership_chords", {"native_order": dict(ARGS, **extra)}))
        before = self.snapshot()
        result = dict(rank=[6, 5, 4, 3, 2, 1], paint="reverse_rank", version="test",
                      offsets={"b0": 8, "b1": 7, "b2": 5, "b3": 7})
        with patch("tools.membership_order._compute", return_value=result) as compute:
            blocked = apply()
            self.assertFalse(blocked["ok"])
            self.assertFalse(blocked["installed"])
            self.assertEqual(blocked["input_order_review"]["character_sort_1based"], [1, 2])
            self.assertEqual(blocked["tie_positions_differ"], 2)
            self.assertEqual(before, self.snapshot())
            compute.assert_not_called()
            sorted_result = apply(source_row_order="character_ascending")
            self.assertTrue(sorted_result["ok"])
            self.assertEqual(sorted_result["tie_positions_differ"], 0)
            self.assertEqual([r[:2] for r in compute.call_args.args[2][:3]],
                             [("b0", "i2"), ("b0", "i0"), ("b2", "i1")])
            as_given = apply(source_row_order="as_supplied")
            self.assertTrue(as_given["ok"])
            self.assertEqual(as_given["effective_rows_sha256"], sha256(EDGES.encode()).hexdigest())
            self.assertNotEqual(as_given["effective_rows_sha256"], sorted_result["effective_rows_sha256"])
            self.assertEqual(as_given["ordered_table_sha256"], sorted_result["ordered_table_sha256"])
            self.assertEqual(self.src.read_text(), EDGES)
            self.assertEqual(compute.call_count, 2)

    def test_no_implicit_reordering_of_interleaved_or_locale_dependent_rows(self):
        before = self.snapshot()
        self.src.write_text(EDGES.replace("left", "Été"), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "locale-specific"):
            self.call(source_levels=["Été", "right"], source_row_order="character_ascending")
        rows = EDGES.splitlines(keepends=True)
        self.src.write_text("".join(rows[i] for i in [0, 1, 4, 2, 5, 3, 6]))
        with self.assertRaisesRegex(ValueError, "interleaved"):
            self.call(source_row_order="character_ascending")
        with self.assertRaisesRegex(ValueError, "Invalid native_order"):
            self.call(source_row_order="guess")
        self.assertEqual(self.snapshot(), before)

    def test_local_annotation_edits_survive_ordering_but_changed_link_logic_is_refused(self):
        path = self.folder/"plot.R"
        profile = path.read_text(encoding="utf8")
        custom = profile.replace("      if (!nzchar(mark)) next",
                                 "      if (!nzchar(mark)) next\n      mark <- toupper(mark)")
        custom = custom.replace("  offsets <- numeric(length(counts))",
                                "  # Source interval\n  offsets <- numeric(length(counts))")
        custom = custom.replace("plot_signed_layout <- function(",
                                "local_clearance <- function(x) x * 1.01\nplot_signed_layout <- function(")
        custom = custom.replace("  anchors <- label_r", "  anchors <- local_clearance(label_r)")
        self.assertNotEqual(custom, profile)
        path.write_text(custom, encoding="utf8")
        original = path.read_bytes()
        proof = dict(rank=[6, 5, 4, 3, 2, 1], paint="reverse_rank", version="test",
                     offsets={"b0": 8, "b1": 7, "b2": 5, "b3": 7})
        with patch("tools.membership_order._compute", return_value=proof) as run:
            self.assertTrue(self.call()["custom_text_layout_preserved"])
            self.assertEqual(path.read_bytes(), original)
            self.assertIn("rank.A", (self.inp/"members.tsv").read_text())
            for bad in [custom.replace("p$link_order", "p$other_order"),
                        custom.replace("layout$edge", "layout$other"),
                        custom.replace("offsets <- numeric", "offsets <- integer"),
                        custom + "\n# changed entry\n", custom.replace("if (p$show_marks)", "if (FALSE)"),
                        custom + "\n  if (p$show_marks) {\n"]:
                path.write_text(bad, encoding="utf8")
                before = self.snapshot()
                with self.assertRaisesRegex(ValueError, "customizing plot"):
                    self.call()
                self.assertEqual(self.snapshot(), before)
            run.assert_called_once()

    def test_unconfirmed_binding_and_custom_code_are_not_overwritten(self):
        shutil.copytree(LIB, self.root / SKILL)
        registry = build_default_registry(self.root)
        registry.active_work = self.work
        for other in ({"adopt_trial": True}, {"changes": {"body_radius": .34}}, {"settings": {}}):
            r = json.loads(registry.execute("configure_membership_chords", {"native_order": ARGS, **other}))
            self.assertFalse(r["ok"])
            self.assertIn("separately", r["error"])
        (self.folder / "plot.R").write_text("stop('never run')")
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "customizing plot"):
            self.call()
        self.assertEqual(self.snapshot(), before)

    @unittest.skipUnless(shutil.which("Rscript"), "Native R runtime not available")
    def test_local_library_ranks_match_both_ends_and_the_painted_order(self):
        result = self.call()
        self.assertEqual(result["paint_order"], "reverse_rank")
        self.assertEqual((result["visible_edges"], result["padded_banks"]), (6, 4))
        self.assertIn("A\t18\t11\t8\t5", (self.inp/"totals.tsv").read_text())
        self.assertIn("B\t16\t15\t7\t7", (self.inp/"totals.tsv").read_text())
        self.assertIn("Rose\t-1\t-1\t0\tNS\t1\t4", (self.inp/"members.tsv").read_text())
        self.assertEqual(len(json.loads(self.contract.read_bytes())["parameters"]), 100)
        self.assertEqual(list(self.work.iterdir()), [self.src])
