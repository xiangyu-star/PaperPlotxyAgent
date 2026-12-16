"""A coded matrix is evidence only when the same task corroborates its meaning."""
from pathlib import Path
from unittest.mock import patch, Mock
import json
import tempfile
import unittest

from agent.react_tool_agent import build_default_registry
from agent.revision_memory import RevisionMemory
from tools.layer_evidence import _tables
from tools.membership_evidence import membership_evidence
from tools.signed_input import signed_input


class SignedInputTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.case = self.root / "jobs/demo"
        self.package = self.case / "package"
        self.data = self.package / "example_input"
        self.data.mkdir(parents=True)
        self.matrix = self.data / "features.tsv"
        self.groups = self.data / "table.csv"
        self.counts = self.data / "totals.tsv"
        self.body = "feature\tSource A\tType B+\tpattern_id\n" + "".join(
            f"Private{i}\t{a}\t{b}\t{k}\n" for i, (a, b, k) in enumerate(
                [(2, 2, 7)]*8 + [(1, 1, 4)]*8 + [(0, 2, 8)]*4))
        self.matrix.write_text(self.body, encoding="utf8")
        self.groups.write_text("pattern_id,direction_pattern,count\n7,up_up,8\n4,down_down,8\n8,NA_up,4\n")
        self.counts.write_text("source\tup\tdown\nType B+\t13\t10\nSource A\t10\t10\n")

    def test_codebook_is_derived_instead_of_guessed_and_does_not_leak_values(self):
        result = signed_input(self.data)
        self.assertEqual(result["items_by_net_sign"], [12, 8])
        self.assertEqual(result["observed_degrees"], [1, 2])
        self.assertEqual(result["whole_source_counts"], [23, 20])
        self.assertEqual(result["unlinked_counts"], [3, 4])
        self.assertTrue(result["directions_cross_checked"])
        self.assertNotIn("Source A", str(result))
        self.assertNotIn("Private", str(result))
        self.assertNotIn(self.matrix.name, [entry[0] for entry in _tables(self.data)])
        self.assertNotIn("verdict", result)
        self.assertEqual(signed_input(self.case / "_work"), {})

    def test_copy_of_inputs_does_not_verify_link_geometry_or_drawing_coverage(self):
        out = self.package / "example_output"
        out.mkdir()
        (out / "copied.tsv").write_text(self.body)
        pdf = out / "preview.pdf"
        pdf.touch()
        result = membership_evidence(pdf, ["Private0", "Private0", "Private2", "Private1a", "NS"],
                                     painted=[{"text": f"Private{i}"} for i in range(20)])
        self.assertEqual(result["names_matched_in_pdf"], 2)
        self.assertEqual(result["names_matched_in_paint_runs"], 20)
        self.assertNotIn("Private", repr(result))
        self.assertEqual(result["input_signed_links"], 36)
        self.assertFalse(result["link_coordinates_checked"])
        self.assertNotIn("exported_signed_links", result)
        self.assertNotIn("mark_counts_agree", result)

    def test_ambiguous_keys_counts_or_sources_suppress_diagnostic(self):
        original = self.groups.read_bytes()
        for invalid in (b"", original.replace(b"NA_up", b"NA_down"), original.replace(b"up_up,8", b"up_up,4"),
                        original.replace(b"down_down", b"up_up"), original.replace(b"7,up_up", b"3,up_up")):
            self.groups.write_bytes(invalid)
            self.assertFalse(signed_input(self.data))
        self.groups.write_bytes(original)
        alt = self.data / "second.tsv"
        alt.write_bytes(self.matrix.read_bytes())
        self.assertFalse(signed_input(self.data))
        alt.unlink()
        self.matrix.write_text(self.body.replace("Private7\t", "Private8\t"))
        self.assertFalse(signed_input(self.data))
        self.matrix.write_text(self.body)
        self.counts.write_text("source\tup\tdown\nType B+\t11\t10\nSource A\t10\t10\n")
        self.assertFalse(signed_input(self.data))

    def test_direct_signs_need_no_recoding_but_still_require_a_counts_table(self):
        self.groups.unlink()
        def signs(t):
            return {"2": "1", "1": "-1", "0": "0"}.get(t,t)
        content = "\n".join("\t".join(signs(v) for v in line.split("\t")[:-1])
                            for line in self.body.splitlines())
        self.matrix.write_text(content)
        self.assertFalse(signed_input(self.data)["directions_cross_checked"])
        self.matrix.write_text(content.replace("-1", "2"))
        self.assertFalse(signed_input(self.data))
        self.counts.unlink()
        self.matrix.write_text(content)
        self.assertFalse(signed_input(self.data))

    def test_larger_selection_requires_complete_displayed_pairs_and_an_independent_matrix(self):
        from tools.signed_input import layout_options
        self.counts.unlink()
        items = [("up", "up")] * 7 + [("down", "down")] * 6 + [("", "down")] * 2
        wide = "feature\tSource A\tType B+\n" + "".join(
            f"Unit{i}\t{a}\t{b}\n" for i, (a, b) in enumerate(items))
        header = "source\tfeature\tdirection\n"
        long = header + "".join(f"{key}\tUnit{i}\t{v}\n" for i, signs in enumerate(items)
                                for key, v in zip(("Source A", "Type B+"), signs) if v)
        # The larger table can exceed the ordinary annotation scan limit.
        all_rows = long + "".join(f"Type B+\tOther{j}\tup\n" for j in range(8100))
        self.matrix.write_text(wide)
        subset = self.data / "visible.tsv"
        subset.write_text(long)
        self.assertFalse(signed_input(self.data))
        self.counts.write_text(all_rows)
        report = signed_input(self.data)
        self.assertEqual(report["nested_selection_rows"], 8128)
        self.assertEqual(report["input_signed_links"], 28)
        self.assertEqual(report["items_by_net_sign"], [7, 8])
        self.assertTrue(report["directions_cross_checked"])
        self.assertIn("Confirm", layout_options(report))
        self.assertNotIn("Other", str(report))
        for content in (long, all_rows.replace("Unit4\tup", "Unit4\tdown", 1),
                        all_rows + "Source A\tUnit14\tup\n", all_rows + "Source A\tUnit0\tup\n"):
            self.counts.write_text(content)
            self.assertFalse(signed_input(self.data))
        self.counts.write_text(all_rows)
        for content in (wide.replace("\t\tdown", "\tunknown\tdown"),
                        wide.replace("Unit1\tup", "Unit1\tdown"), wide.replace("Unit1\t", "Unit2\t")):
            self.matrix.write_text(content)
            self.assertFalse(signed_input(self.data))
        self.matrix.write_text(wide)
        other = self.data / "ambiguous.tsv"
        other.write_text(long)
        self.assertFalse(signed_input(self.data))

    def test_current_input_only_is_profiled_after_a_script_writes_it(self):
        library = self.root / ".agents/skills/paper-figure-reproduction-backend"
        library.mkdir(parents=True)
        (library / "SKILL.md").touch()
        registry = build_default_registry(self.root, provider=Mock())
        work = self.case / "_work"
        work.mkdir()
        registry.active_work = work
        (self.package / "main.R").touch()
        script = work / "test.py"
        script.touch()
        self.matrix.unlink()

        def execute():
            return json.loads(registry.execute("run_job_script", {"script_path": str(script)}))

        def create(*args, **kwargs):
            self.matrix.write_text(self.body)
            return Mock(returncode=0, stderr="", stdout="")

        with patch("agent.react_tool_agent.run_script", side_effect=create) as run:
            result = execute()
            self.assertEqual(result["input_layout"]["input_items"], 20)
            self.assertIn("configure_membership_chords", result["layout_options"])
            self.assertNotIn("Private", str(result))
            run.side_effect = None
            run.return_value = Mock(returncode=0, stderr="", stdout="")
            self.assertNotIn("input_layout", execute())

    def _split_inputs(self, qualified=True):
        # Two sources with equal counts. A swap of identities is invisible
        # to both the total and the combination histogram.
        self.counts.write_text("contrast\tpositive\tnegative\nArea.B\t15\t12\nNorth\t15\t12\n")
        pats = ["up_down"]*3 + ["down_up"]*3 + ["up_up"]*5 + ["down_down"]*4 + ["NA_up"]
        self.matrix.write_text("item_id\tsignature\n" + "".join(
            f"Private{i}\t{v}\n" for i, v in enumerate(pats)))
        self.groups.write_text("signature,observed\nup_down,3\ndown_up,3\nup_up,5\ndown_down,4\nNA_up,1\n")
        edge = self.data / "relationships.tsv"
        header = ("source\t" if qualified else "") + "feature\tcontrast\tsign\n"
        body = [((f"{s}.{v}\t" if qualified else "") + f"Private{i}\t{s}\t{1 if v=='up' else -1}\n")
                for i, pattern in enumerate(pats)
                for s, v in zip(("Area.B", "North"), pattern.split("_")) if v != "NA"]
        edge.write_text(header + "".join(reversed(body)))
        return edge

    def test_long_edges_with_wide_totals_and_explicit_signed_patterns(self):
        for qualified in (True, False):
            edge = self._split_inputs(qualified)
            result = signed_input(self.data, planning=True)
            self.assertEqual(result, signed_input(self.data))
            self.assertEqual(result["input_items"], 16)
            self.assertEqual(result["pattern_rows_checked"], 16)
            self.assertEqual(result["pattern_counts_checked"], 5)
            self.assertTrue(result["display_counts_from_patterns"])
            self.assertEqual(result["input_signed_links"], 31)
            self.assertEqual(result["unlinked_counts"], [13, 10])
            self.assertNotIn("matched_direction_counts", result)
            self.assertEqual(result.get("directional_ids_cross_checked"), 31 if qualified else None)
            self.assertNotIn("Private", repr(result))
            self.assertNotIn("Area.B", repr(result))
            self.assertFalse(signed_input(self.data, expected_edges={}))
            self.groups.unlink()
            self.assertEqual(signed_input(self.data)["pattern_rows_checked"], 16)
            self.matrix.unlink()
            self.assertFalse(signed_input(self.data))
            self.assertTrue(edge.is_file())

    def test_direction_alias_ambiguity_or_individual_disagreement_suppress_coverage(self):
        edge = self._split_inputs()
        original = edge.read_text()
        swap = original.replace("Private0\t", "Swap\t").replace("Private3\t", "Private0\t")
        for value in (swap.replace("Swap\t", "Private3\t"),
                      original.replace("Area.B.up", "North.up", 1),
                      original.replace("Area.B.up", "Area.B.down", 1),
                      original.replace("North.up", "North_up", 1),
                      original.replace("North.down", "Other", 1),
                      original.replace("North.up", "North", 1),
                      original.replace("Private1\t", "Private0\t", 1),
                      original + original.splitlines(keepends=True)[2],
                      original.replace("Private15", "Private33")):
            edge.write_text(value)
            self.assertFalse(signed_input(self.data), value[:70])
        edge.write_text(original)
        for path, terms in [(self.matrix, [("NA_up","up_NA"), ("up_up","up_0"), ("Private4","Private3")]),
                            (self.groups, [("up_down,3","up_down,4"), ("down_down","up_up")]),
                            (self.counts, [("Area.B\t15","Area.B\t1"), ("Area.B","North")])]:
            original = path.read_text()
            for a, b in terms:
                path.write_text(original.replace(a,b,1))
                self.assertFalse(signed_input(self.data))
            path.write_text(original)
        for f in (edge, self.matrix, self.groups, self.counts):
            second = self.data / ("copy" + f.suffix)
            second.write_bytes(f.read_bytes())
            self.assertFalse(signed_input(self.data))
            second.unlink()
        self.assertTrue(signed_input(self.data))

    def test_pattern_check_uses_only_explicit_eligible_groups_and_the_declared_net(self):
        self._split_inputs()
        orig = self.matrix.read_text()
        values = orig.splitlines()
        self.matrix.write_text(values[0]+"\tnet\n"+"".join(
            f"{row}\t{row.count('up')-row.count('down')}\n" for row in values[1:]))
        histogram = self.groups.read_text().splitlines()
        shown = histogram[0]+",is_displayed\n"+"".join(row+",1\n" for row in histogram[1:])
        self.groups.write_text(shown+"up_NA,14,0\n")
        self.assertEqual(signed_input(self.data)["pattern_counts_checked"], 5)
        for row in ("up_NA,14,1", "up_NA,14,?", "up_NA,14,"):
            self.groups.write_text(shown+row+"\n")
            self.assertFalse(signed_input(self.data))
        self.groups.write_text(shown)
        self.matrix.write_text(self.matrix.read_text().replace("up_up\t2", "up_up\t1", 1))
        self.assertFalse(signed_input(self.data))

    def test_only_a_congested_first_radial_preview_suggests_an_alternative(self):
        memory = RevisionMemory()
        result = dict(ok=True, pdf_preflight=dict(total_labels=150, collision_count=40, clipped_count=0,
            available=True, membership_coverage={"link_coordinates_checked": False},
            radial_capacity={"tight_neighbors_if_one_row": 75}))
        self.assertIn("trial_only",memory.preflight_hint(result))
        self.assertFalse(memory.preflight_hint(result))
        result["pdf_preflight"]["collision_count"] = 0
        self.assertFalse(RevisionMemory().preflight_hint(result))
