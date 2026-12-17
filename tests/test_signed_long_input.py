"""Use a long membership table only when its independent margins reconcile."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch

from agent.react_tool_agent import build_default_registry
from tools.membership_evidence import membership_evidence
from tools.signed_input import layout_options, prepared_layout, signed_input


class SignedLongInputTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.work = self.root / "jobs/demo/_work"
        self.data = self.work / "stage1"
        self.data.mkdir(parents=True)
        self.counts = self.data / "x.csv"
        self.counts.write_text("source,direction,selected,n_visible\n"
                               "A,up,10,6\nA,down,9,6\nB,down,8,6\nB,up,7,6\nC,up,14,6\nC,down,5,0\n")
        self.table = self.data / "y.csv"
        self.labels = [f"Private{i}" for i in range(12)]
        self.content = "feature,source,direction,degree,source_width,target_width\n" + "".join(
            f"{key},{source},{'positive' if i < 6 else '-1'},{3 if i < 6 else 2},2,{12 if i < 6 else 18}\n"
            for i, key in enumerate(self.labels) for source in ("ABC" if i < 6 else "AB"))
        self.table.write_text(self.content)

    def test_aggregate_patterns_help_planning_but_never_attest_individual_names(self):
        self.counts.write_text("comparison,up,down\nX,7,6\nY,6,7\nZ,6,1\n")
        edges = self.content.replace(",degree,source_width,target_width", "")
        edges = edges.replace(",3,2,12", "").replace(",2,2,18", "")
        edges += "only1,A,up\nonly2,B,down\nonly3,C,down\n"
        self.table.write_text(edges)
        stats = self.data / "counts.tsv"
        original = "signature\tn_items\nup_up_up\t6\ndown_down_NA\t6\n"
        stats.write_text(original)
        def note():
            return signed_input(self.data, planning=True)
        report = note()
        self.assertEqual(report["input_items"], 12)
        self.assertEqual(report["selection_rows"], 33)
        self.assertEqual(report["input_signed_links"], 30)
        self.assertEqual(report["summary_minimum_degree"], 2)
        self.assertTrue(report["planning_only"])
        self.assertTrue(report["source_aliases_unverified"])
        self.assertFalse(report["directions_cross_checked"])
        self.assertNotIn("Private", repr(report))
        self.assertNotIn("only1", repr(report))
        self.assertIn("cannot identify aliases", layout_options(report))
        self.assertFalse(signed_input(self.data))
        for kwargs in ({"labels": self.labels}, {"painted": []}, {"rays": []},
                       {"expected_edges": {}}, {"pdf": self.table}, {"preview": self.table}):
            self.assertFalse(signed_input(self.data, planning=True, **kwargs))
        self.assertFalse(prepared_layout(self.work, "heatmap"))
        self.assertEqual(prepared_layout(self.work, "chord"), report)
        self.counts.write_text("comparison,up,down\nA,7,6\nB,6,7\nC,6,1\n")
        self.assertFalse(note()["source_aliases_unverified"])
        for text in (original.replace("down_down_NA", "down_NA_down"),
                     original.replace("down_down_NA", "down_down_unknown"),
                     original.replace("down_down_NA", "down_NA_NA"),
                     original + "up_up_up\t1\n", original.replace("\t6", "\t5")):
            stats.write_text(text)
            self.assertFalse(note())
        stats.write_text(original)
        for text in (edges + "only1,A,down\n", edges.replace("only1,A", "only1,C"),
                     edges.replace("only3,C", "NA,C"), edges.replace("only2,B,down", "only2,B,none")):
            self.table.write_text(text)
            self.assertFalse(note())
        self.table.write_text(edges)
        self.counts.write_text("comparison,up,down\nB,7,6\nA,6,7\nC,6,1\n")
        self.assertFalse(note())
        self.counts.write_text("comparison,up,down\nX,7,6\nY,6,7\nZ,6,1\n")
        (self.data / "second.tsv").write_text(original)
        self.assertFalse(note())

    def test_named_histogram_can_guide_planning_without_independent_margins(self):
        selection = "feature,source,direction\n" + "".join(
            f"{k},{source},{'up' if i < 6 else 'down'}\n"
            for i, k in enumerate(self.labels) for source in ("BAC" if i < 6 else "BA"))
        full = selection + "only1,A,up\nonly2,B,down\nonly3,C,down\n"
        self.table.write_text(full)
        summary = "C,A,B,n_members,dir\nup,up,up,6,up_up_up\nNA,down,down,6,NA_down_down\n"
        self.counts.write_text(summary)
        note = prepared_layout(self.work, "chord")
        self.assertTrue(note["source_totals_inferred"] and note["planning_only"])
        self.assertEqual((note["input_items"], note["input_signed_links"], note["selection_rows"]),
                         (12, 30, 33))
        self.assertFalse(note["directions_cross_checked"])
        self.assertNotIn("matched_direction_counts", note)
        self.assertNotIn("Private", repr(note))
        self.assertIn("Totals are inferred", layout_options(note))
        self.assertFalse(signed_input(self.data))
        self.assertFalse(signed_input(self.data, planning=True, labels=self.labels))
        self.assertFalse(prepared_layout(self.work, "scatter"))
        extra = self.data / "stat.csv"
        extra.write_text(summary.replace("dir\n", "dir,q\n").replace("_up\n", "_up,.02\n")
                         .replace("_down\n", "_down,.4\n"))
        self.assertEqual(note, prepared_layout(self.work, "chord"))
        for bad in (summary.replace("up,6", "up,5"), summary.replace("NA,down", "up,down"),
                    summary.replace("C,A,B", "A,B,C"), summary.replace("C,A,B", "A,B,X"),
                    "source,selected_up,down\nA,7,6\nB,6,7\nC,6,1\n", full):
            extra.write_text(bad)
            self.assertFalse(signed_input(self.data, planning=True), bad)
        extra.unlink()
        for bad in (selection, full + "only1,A,down\n", full.replace("only3,C,down", "only3,C,?"),
                    full.replace("only3,C,down", "only3,C,up"), full.replace("only3,C", "only3,D")):
            self.table.write_text(bad)
            self.assertFalse(signed_input(self.data, planning=True), bad)
        self.table.write_text(full)
        self.counts.write_text("dir,n_members\nup_up_up,6\nNA_down_down,6\n")
        self.assertFalse(signed_input(self.data, planning=True))

    def _write_repeated_selection(self, directory, *, ledger=True):
        directory.mkdir(exist_ok=True)
        sources = ["Axis one", "Axis+two", "Z"]
        rows = "item,dataset,direction\n" + "".join(
            f"{k},{source},{'up' if i < 6 else 'down'}\n"
            for i, k in enumerate(self.labels) for source in sources[:3 if i < 6 else 2])
        (directory / "relation.csv").write_text(
            rows + "only1,Axis one,up\nonly2,Axis+two,down\nonly3,Z,down\n")
        if ledger:
            (directory / "ledger.tsv").write_text(
                "source\tselected_up\tselected_down\nL\t7\t6\nM\t6\t7\nN\t6\t1\n")
        return ("Axis.one,Axis.two,Z,n_items,dir,replicates\n"
                "up,up,up,6,up_up_up,20\ndown,down,,6,down_down_NA,20\n")

    def test_repeated_summaries_are_only_planning_evidence(self):
        directory = self.work / "recomputed_results"
        before = self._stamps()
        trial = self._write_repeated_selection(directory)
        observed = directory / "observed.csv"
        observed.write_text(trial.replace(".one", " one").replace(".two", "+two")
                            .replace(",replicates", "").replace(",20", ""))
        (directory / "trial.csv").write_text(trial)
        full = directory / "analysis.csv"
        actual = trial.replace(",20", ",2000")
        full.write_text(actual)
        note = prepared_layout(self.work, "chord", before=before)
        self.assertEqual((note["input_items"], note["input_patterns"], note["selection_rows"]), (12, 2, 33))
        self.assertTrue(note["planning_only"] and note["source_aliases_unverified"])
        self.assertNotIn("Private", repr(note))
        self.assertNotIn("Axis", repr(note))
        self.assertNotIn("source_totals_inferred", note)
        self.assertFalse(prepared_layout(self.work, "chord", before=self._stamps()))
        self.assertFalse(prepared_layout(self.work, "heatmap", before=before))
        self.assertFalse(signed_input(directory))
        self.assertFalse(signed_input(directory, planning=True, labels=self.labels))
        for bad in (trial, actual.replace("2000", "20", 1), actual.replace("up,6", "up,5"),
                    actual.replace(",2000", ",0"), actual.replace(",2000", ",1.5"),
                    actual.replace("down,,6", "down,up,6"), actual.replace("Axis.one", "Alpha"),
                    actual.replace(",Z,", ",Axis+two,"), actual.replace(",up,up,", ",up,,"),
                    actual.replace("up_up_up", "up_up_down")):
            full.write_text(bad)
            self.assertFalse(signed_input(directory, planning=True), bad)
        full.write_text(actual)
        # A pilot with two possible draw counts is not a separate observed table.
        observed.write_text(trial.replace("replicates", "n_draws,replicates").replace(",20", ",10,20"))
        self.assertFalse(signed_input(directory, planning=True))
        observed.write_text(trial.replace(",replicates", "").replace(",20", ""))
        self.assertTrue(signed_input(directory, planning=True)["planning_only"])
        ledger = directory / "ledger.tsv"
        ledger.write_text(ledger.read_text().replace("L\t7", "L\t17"))
        self.assertFalse(signed_input(directory, planning=True))

    def _stamps(self):
        from tools.column_profile import table_stamps
        return table_stamps(self.work, panel_folders=True)

    def test_inferred_margins_require_identity_agreement_with_any_displayed_subset(self):
        self.table.unlink()
        self.counts.unlink()
        folder = self.work / "derived"
        trial = self._write_repeated_selection(folder, ledger=False)
        full = (folder / "relation.csv").read_text()
        header, *rows = full.splitlines()
        shown = "\n".join([header, *reversed(rows[:-3])]) + "\n"
        view = folder / "display.csv"
        view.write_text(shown)
        self.assertFalse(prepared_layout(self.work, "circos"))
        (folder / "counts.csv").write_text(trial)
        result = prepared_layout(self.work, "circos")
        self.assertEqual(result["subset_rows_checked"], 30)
        self.assertEqual(result["selection_rows"], 33)
        self.assertTrue(result["source_totals_inferred"] and result["planning_only"])
        self.assertFalse(result["directions_cross_checked"])
        self.assertIn("every displayed item", layout_options(result))
        self.assertNotIn("Private", repr(result))
        self.assertFalse(signed_input(folder))
        self.assertFalse(signed_input(folder, planning=True, labels=self.labels))
        for invalid in (full, shown.replace("Private6,Axis one,down", "Private0,Axis one,down"),
                        shown.replace("Private6,Axis one,down", "Private6,Axis one,up").replace(
                            "Private0,Axis one,up", "Private0,Axis one,down"),
                        shown.replace("Private0", "only1"), shown.replace("Private7,Axis one,down\n", ""),
                        shown + "only2,Axis+two,down\n"):
            view.write_text(invalid)
            self.assertFalse(prepared_layout(self.work, "chord"))
        view.write_text(shown)
        shutil.copyfile(view, folder / "another.csv")
        self.assertFalse(prepared_layout(self.work, "chord"))

    def test_margin_aliases_cannot_bypass_explicit_sign_columns(self):
        folder = self.work / "aggregated_data"
        trial = self._write_repeated_selection(folder)
        path = folder / "summary.csv"
        path.write_text(trial)
        self.assertTrue(signed_input(folder, planning=True)["source_aliases_unverified"])
        for conflict in (trial.replace("down,,6", "down,up,6"), trial.replace("Axis.one", "Axis.alt"),
                         trial.replace("Axis.one,Axis.two", "Axis.two,Axis.one")):
            path.write_text(conflict)
            self.assertFalse(signed_input(folder, planning=True))

    def test_dotted_headers_and_missing_signs_need_an_independent_explicit_direction(self):
        folder = self.work / "rebuilt"
        trial = self._write_repeated_selection(folder, ledger=False)
        f = folder / "summary.csv"
        f.write_text(trial)
        plan = signed_input(folder, planning=True)
        self.assertTrue(plan["planning_only"] and plan["source_totals_inferred"])
        self.assertEqual(plan["input_signed_links"], 30)
        self.assertFalse(signed_input(folder))
        for bad in (trial.replace("down,,6", "down,unknown,6"), trial.replace("Axis.two", "Axis.one"),
                    trial.replace("up,up,up", "up,,up"),
                    trial.replace("down_down_NA", "down_down_"), trial.replace("Axis.one", "Axis.one.1"),
                    trial.replace("n_items", "Axis one")):
            f.write_text(bad)
            self.assertFalse(signed_input(folder, planning=True), bad)
        f.write_text(trial.replace("Axis.two", "Axis.one.1"))
        data = folder / "relation.csv"
        data.write_text(data.read_text().replace("Axis+two", "Axis.one"))
        self.assertFalse(signed_input(folder, planning=True))

    def test_selection_and_display_tables_reconcile_triples_for_planning_only(self):
        totals = "comparison,selected_up,selected_down\nA,7,6\nB,6,7\nC,6,1\n"
        self.counts.write_text(totals)
        subset = "feature,source,direction\n" + "".join(
            f"{k},{source},{'up' if i < 6 else 'down'}\n"
            for i, k in enumerate(self.labels) for source in ("ABC" if i < 6 else "AB"))
        self.table.write_text(subset + "only1,A,up\nonly2,B,down\nonly3,C,down\n")
        shown = self.data / "view.csv"
        shown.write_text(subset)
        detailed = self.data / "detailed.csv"
        original = "C,A,B,n_members,dir\nup,up,up,6,up_up_up\nNA,down,down,6,down_down_NA\n"
        detailed.write_text(original)

        def hint():
            return prepared_layout(self.work, "chord")

        result = hint()
        self.assertEqual(result["selection_rows"], 33)
        self.assertEqual(result["subset_rows_checked"], 30)
        self.assertTrue(result["planning_only"])
        self.assertFalse(result["directions_cross_checked"])
        self.assertNotIn("Private", repr(result))
        self.assertFalse(signed_input(self.data))
        self.assertFalse(signed_input(self.data, planning=True, labels=self.labels))
        self.assertFalse(signed_input(self.data, planning=True, expected_edges={}))
        summary = self.data / "summary.csv"
        summary.write_text("dir,count\ndown_down_NA,6\nup_up_up,6\n")
        self.assertEqual(hint(), result)
        for invalid in (original.replace("NA,down", "up,down"),
                        original.replace("C,A,B", "C,A,X"),
                        original.replace("up,6", "up,5"),
                        summary.read_text()):
            detailed.write_text(invalid)
            self.assertFalse(hint())
        detailed.write_text(original)
        for invalid in (self.table.read_text(), subset.replace("Private0,A,up", "Private6,A,down"),
                        subset.replace("Private0,A,up", "Private0,A,down").replace(
                            "Private6,A,down", "Private6,A,up"),
                        subset.replace("Private0", "only1"), subset.replace("Private0,A,up\n", "")):
            shown.write_text(invalid)
            self.assertFalse(hint())
        shown.write_text(subset)
        for invalid in (totals.replace("selected_down", "down"), totals.replace("A,7", "A,6"),
                        totals.replace("selected_up", "selected_down")):
            self.counts.write_text(invalid)
            self.assertFalse(hint())
        self.counts.write_text(totals)
        shutil.copyfile(shown, self.data / "duplicate.csv")
        self.assertFalse(hint())

    def test_input_widths_use_both_ends_and_all_observed_degrees(self):
        report = signed_input(self.data)
        self.assertEqual(report["items_by_net_sign"], [6, 6])
        self.assertEqual(report["input_signed_links"], 30)
        self.assertEqual(report["input_patterns"], 2)
        self.assertEqual(report["whole_source_counts"], [31, 22])
        self.assertEqual(report["unlinked_counts"], [13, 10])
        self.assertEqual(report["matched_direction_counts"], 6)
        self.assertFalse(report["directions_cross_checked"])
        self.assertEqual(report["input_item_weight"], 18)
        self.assertTrue(report["equal_total_item_width"])
        self.assertEqual(report["input_endpoint_examples"],
                         [{"degree": 2, "source_width": 2, "item_width": 18},
                          {"degree": 3, "source_width": 2, "item_width": 12}])
        self.assertNotIn("Private", repr(report))
        self.assertNotIn("passed", report)
        self.assertIn("endpoint_examples", layout_options(report))

    def test_endpoint_headers_need_an_exact_independent_count_for_each_direction(self):
        source = self.counts.read_text().replace("selected,n_visible", "selected_rows,shared_item_links")
        self.counts.write_text(source)
        self.table.write_text(self.content.replace("source_width,target_width", "from_end_width,member_end_width"))
        self.assertEqual(signed_input(self.data)["input_item_weight"], 18)
        self.counts.write_text(source.replace("10,6", "10,5"))
        self.assertFalse(signed_input(self.data))
        self.counts.write_text(source.replace("shared_item_links", "all_links"))
        self.assertFalse(signed_input(self.data))

    def test_quoted_overlap_counts_and_symbolic_patterns_reconcile_item_by_item(self):
        ledger = self.counts.read_text().replace("selected,n_visible", "total,overlap")
        quoted = "\n".join("\t".join(f'"{cell}"' for cell in line.split(",")) for line in ledger.splitlines())
        self.counts.unlink()
        totals = self.data / "directional.tsv"
        totals.write_text(quoted)
        matrix = self.data / "signatures.tsv"
        original = '"feature"\t"pattern"\n' + "".join(
            f'"{label}"\t"' + ("up_up_up" if i < 6 else "down_down_NA") + '"\n'
            for i, label in enumerate(self.labels))
        matrix.write_text(original)
        info = signed_input(self.data)
        self.assertTrue(info["directions_cross_checked"])
        self.assertEqual(info["pattern_rows_checked"], 12)
        self.assertNotIn("Private", repr(info))
        self.assertIn("first appearance", layout_options(info))
        for variant in (original.replace("up_up_up", "up_down_up", 1),
                        original.replace("down_down_NA", "down_NA_down", 1),
                        original.replace("Private0", "Private6", 1),
                        original.replace("up_up_up", "up_up_missing", 1)):
            matrix.write_text(variant)
            self.assertFalse(signed_input(self.data))
        matrix.write_text(original)
        totals.write_text(quoted.replace('"10"\t"6"', '"10"\t"5"'))
        self.assertFalse(signed_input(self.data))

    def test_unknown_units_and_variable_widths_do_not_generate_a_shared_scale(self):
        for variant in (self.content.replace("2,18", "2,20"), self.content.replace("2,12", "2,6", 1),
                        self.content.replace("2,18", "3,27")):
            self.table.write_text(variant)
            result = signed_input(self.data)
            self.assertFalse(result["equal_total_item_width"])
            self.assertNotIn("input_item_weight", result)
            self.assertNotIn("input_endpoint_examples", result)
            self.assertNotIn("configure_membership_chords", layout_options(result))
        self.table.write_text("\n".join(",".join(r.split(",")[:3]) for r in self.content.splitlines()))
        report = signed_input(self.data)
        self.assertEqual(report["input_items"], 12)
        self.assertNotIn("equal_total_item_width", report)
        self.assertIn("Compute widths", layout_options(report))

    def test_a_source_and_a_direction_specific_sector_id_are_not_interchangeable(self):
        table = self.content.splitlines()
        data = ["contrast," + table[0]]
        for line in table[1:]:
            key, sign = line.split(",")[1:3]
            data.append(key + ("+" if sign == "positive" else "-") + "," + line)
        paired = "\n".join(data)
        self.table.write_text(paired)
        ledger = "source,direction,selected,shown_edges,contrast\n" + "".join(
            row + "," + row[0] + ("+" if ",up," in row else "-") + "\n"
            for row in self.counts.read_text().splitlines()[1:])
        self.counts.write_text(ledger)
        actual = signed_input(self.data)
        self.assertEqual(actual["input_signed_links"], 30)
        self.assertEqual(actual["directional_ids_cross_checked"], 30)
        self.assertNotIn("Private", repr(actual))
        self.assertNotIn("A+", repr(actual))
        self.assertFalse(actual["directions_cross_checked"])
        for content in (paired.replace("A+,", "B+,", 1), paired.replace("B-,", "B+,", 1),
                        paired.replace("contrast,", "other,"), paired.replace("contrast,", "comparison,")):
            self.table.write_text(content)
            self.assertFalse(signed_input(self.data))
        self.table.write_text(paired)
        for content in (ledger.replace("C-", "C+"), ledger.replace("A+", ""), ledger.replace("shown_edges", "edges"),
                        ledger.replace("shown_edges", "visible_edges,n_links")):
            self.counts.write_text(content)
            self.assertFalse(signed_input(self.data))

    def test_full_direction_matrix_must_agree_even_when_both_margins_are_unchanged(self):
        matrix = self.data / "directions.csv"
        initial = "member,B,C,A\n" + "".join(
            f"{k}," + ("up,up,up\n" if i < 6 else "down,,down\n") for i, k in enumerate(self.labels))
        matrix.write_text(initial)
        self.counts.write_text(self.counts.read_text().replace("n_visible", "displayed_edges"))
        report = signed_input(self.data)
        self.assertTrue(report["directions_cross_checked"])
        self.assertEqual(report["input_item_weight"], 18)
        for content in (initial.replace("Private0,up", "Private0,down").replace("Private6,down", "Private6,up"),
                        initial.replace("down,,", "down,unknown,", 1),
                        initial.replace("Private11,", "Private0,")):
            matrix.write_text(content)
            self.assertFalse(signed_input(self.data))
        matrix.write_text(initial)
        shutil.copyfile(matrix, self.data / "duplicate.csv")
        self.assertFalse(signed_input(self.data))

    def test_bad_rows_abstain_including_zero_directions_and_undefined_units(self):
        for variant in (self.content + self.content.splitlines()[1] + "\n",
                        self.content.replace("A,positive", "B,positive", 1),
                        self.content.replace(",3,2,12", ",2,2,12", 1),
                        self.content.replace("positive", "both", 1),
                        self.content.replace("2,12", "2,NaN", 1),
                        self.content.replace("2,12", "inf,12", 1),
                        self.content.replace("2,12", "0,12", 1)):
            self.table.write_text(variant)
            self.assertEqual(signed_input(self.data), {})
        self.table.write_text(self.content)
        content = self.counts.read_text()
        for variant in (content.replace("5,0", "5,1"), content.replace("C,down,5,0\n", ""),
                        content.replace("14,6", "5,6"), content.replace("A,down", "A,up")):
            self.counts.write_text(variant)
            self.assertEqual(signed_input(self.data), {})
        self.counts.write_text(content)
        shutil.copyfile(self.table, self.data / "second.csv")
        self.assertFalse(signed_input(self.data))

    def test_only_explicit_families_and_one_preparation_in_this_job(self):
        for family in ("signed_circos", "diverging-chord", "circlize", "双向弦图"):
            self.assertEqual(prepared_layout(self.work, family)["input_items"], 12)
        for family in ("embedding", "scatter", "chordate", "circosity", "circular", None):
            self.assertFalse(prepared_layout(self.work, family))
        for folder in ("repo", "stage1repo", "stage1/derived", "archive", "stage123"):
            dest = self.work / folder
            dest.mkdir()
            for path in (self.counts, self.table):
                shutil.copyfile(path, dest / path.name)
        sibling = self.root / "jobs/other/_work"
        sibling.mkdir(parents=True)
        self.assertFalse(prepared_layout(sibling, "chord"))
        self.assertTrue(prepared_layout(self.work, "chord"))
        shutil.copytree(self.data, self.work / "derived")
        self.assertFalse(prepared_layout(self.work, "chord"))

    @patch("agent.react_tool_agent.BackendSkillBridge.run_new_case")
    def test_scaffold_returns_advisory_before_an_implementation_is_written(self, run):
        skill = self.root / ".agents/skills/paper-figure-reproduction-backend"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        registry = build_default_registry(self.root, provider=Mock())
        registry.active_work = self.work
        run.return_value = dict(returncode=0, passed=True, stdout="", stderr="")

        def scaffold(language="R", family="chord"):
            return json.loads(registry.execute("scaffold_backend_case", dict(
                case_name="demo", paper="Test", doi="example", panel="Fig. 1",
                language=language, plot_family=family)))

        report = scaffold()
        self.assertIn("configure_membership_chords", report["layout_options"])
        self.assertEqual(report["prepared_input_layout"]["input_item_weight"], 18)
        self.assertNotIn("Private", repr(report))
        self.assertNotIn("layout_options", scaffold(family="dot"))
        self.assertNotIn("layout_options", scaffold(language="Python"))
        run.return_value.update(passed=False, returncode=1)
        self.assertNotIn("layout_options", scaffold())

    @patch("tools.signed_input.grid_attachment", return_value={"ordered_pattern_fits": 1})
    def test_matching_exports_keep_coverage_without_claiming_rendered_coordinates(self, attach):
        pkg = self.work.parent / "package"
        shutil.copytree(self.data, pkg / "example_input")
        out = pkg / "example_output"
        out.mkdir()
        pdf = out / "preview.pdf"
        pdf.touch()
        edges = out / "links.csv"
        edges.write_text(self.content)
        runs = [dict(text=k, dir=(1, 0), bbox=(3, -1, 9, 1)) for k in self.labels]
        result = membership_evidence(pdf, self.labels, runs=runs, center=(0, 0))
        self.assertEqual(result["conditional_grid_alignment"]["ordered_pattern_fits"], 1)
        self.assertEqual(result["input_item_weight"], 18)
        self.assertEqual(result["signed_links_matched_in_export"], 30)
        self.assertNotIn("angular_alignment", result)
        self.assertNotIn("endpoint_allocation", result)
        changed = self.content.replace("Private0,A,positive", "Private0,A,-1").replace(
            "Private6,A,-1", "Private6,A,positive")
        edges.write_text(changed)
        result = membership_evidence(pdf, self.labels, runs=runs, center=(0, 0))
        self.assertEqual(result["signed_links_matched_in_export"], 28)
        self.assertNotIn("conditional_grid_alignment", result)
        self.assertNotIn("matched_direction_counts", result)
        attach.assert_called_once()
        swapped = {(v[0], v[1]): (1 if v[2] == "positive" else -1)
                   for v in (row.split(",") for row in changed.splitlines()[1:])}
        self.assertFalse(signed_input(self.data, expected_edges=swapped))
