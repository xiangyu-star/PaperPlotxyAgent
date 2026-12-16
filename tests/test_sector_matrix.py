"""When rendered totals include hidden members, test displayed assignments separately."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch

from agent.react_tool_agent import build_default_registry
from tools.column_profile import table_stamps
from tools.signed_input import layout_options, prepared_layout, signed_input


class SectorMatrixTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.skill = self.root / ".agents/skills/paper-figure-reproduction-backend"
        self.skill.mkdir(parents=True)
        (self.skill / "SKILL.md").touch()
        self.work = self.root / "jobs/demo/_work"
        self.work.mkdir(parents=True)
        self.package = self.work.parent / "package"
        self.package.mkdir()
        (self.package / "main.R").touch()
        self.panel = self.work / "derived/panel2B"
        self.rows = [
            "source,direction,sector,count\nA,up,C7,30\nB,up,C9,16\nB,down,C8,10\nA,down,C2,6\n",
            "from,to,value,value2\n" + "".join(
                f"{bank},Private{i},2,{10 if i < 6 else 20}\n"
                for i in range(12) for bank in (["C7", "C9"] if i < 6 else ["C2"])),
            "gene,B,A,other\n" + "".join(
                f"Private{i}," + ("up,up,0\n" if i < 6 else "NA,down,1\n") for i in range(12))]
        self.registry = build_default_registry(self.root, provider=Mock())
        self.registry.active_work = self.work

    def write(self, folder=None):
        folder = folder or self.panel
        folder.mkdir(parents=True, exist_ok=True)
        for i, data in enumerate(self.rows):
            (folder / f"part{i}.csv").write_text(data)

    def test_three_independent_roles_and_zero_displayed_cells(self):
        self.write()
        report = signed_input(self.panel)
        self.assertEqual(report["input_items"], 12)
        self.assertEqual(report["directional_ids_cross_checked"], 18)
        self.assertEqual(report["matched_direction_counts"], 4)
        self.assertEqual(report["unlinked_counts"], [34, 10])
        self.assertTrue(report["display_counts_from_matrix"])
        self.assertTrue(report["directions_cross_checked"])
        self.assertEqual(report["input_item_weight"], 10)
        self.assertIn("bound", layout_options(report))
        self.assertNotIn("Private", repr(report))
        self.assertNotIn("C7", repr(report))
        (self.panel / "part1.csv").write_text(self.rows[1].replace(",2,10", ",2,11", 1))
        varying = signed_input(self.panel)
        self.assertFalse(varying["equal_total_item_width"])
        self.assertNotIn("configure_membership_chords", layout_options(varying))

    def test_fixed_margins_do_not_prove_signs_and_missing_evidence_abstains(self):
        self.write()
        ledger, edges, matrix = self.rows
        for i, variants in enumerate([
                [ledger.replace("C2", "C7"), ledger.replace("C2,6", "C2,5"),
                 ledger.replace("A,down", "A,up"), ledger.replace("B,down,C8,10\n", ""),
                 ledger.replace("count", "n_visible")],
                [edges.replace("C2,", "C8,", 1), edges.replace("C2,", "Unknown,", 1),
                 edges + edges.splitlines()[1] + "\n", edges.replace(",2,10", ",2,0", 1),
                 edges.replace("C7,Private0", "C2,Private0").replace("C2,Private6", "C7,Private6")],
                [matrix.replace("Private0,up,up", "Private0,up,down").replace("Private7,NA,down", "Private7,NA,up"),
                 matrix.replace("Private0", "Private9"), matrix.replace("NA,", "unknown,", 1)]]):
            path = self.panel / f"part{i}.csv"
            for variant in variants:
                path.write_text(variant)
                self.assertFalse(signed_input(self.panel), variant[:70])
            path.unlink()
            self.assertFalse(signed_input(self.panel))
            self.write()
            duplicate = self.panel / "ambiguous.csv"
            shutil.copyfile(path, duplicate)
            self.assertFalse(signed_input(self.panel))
            duplicate.unlink()

    def test_panel_scope_is_opt_in_bounded_and_one_result_per_change(self):
        for folder in ("repo/panel1", "archive/panel2", "derived/archive", "derived/panel1/figure1",
                       "stage1/derived", "prepared/plotbackup", "derived/panel_2_old"):
            self.write(self.work / folder)
        self.assertFalse(prepared_layout(self.work, "circos"))
        before = table_stamps(self.work, panel_folders=True)
        self.write()
        self.assertFalse(table_stamps(self.work))
        self.assertEqual(prepared_layout(self.work, "chords", before=before)["input_items"], 12)
        self.assertFalse(prepared_layout(self.work, "heatmap"))
        new = table_stamps(self.work, panel_folders=True)
        self.assertFalse(prepared_layout(self.work, "chords", before=new))
        self.write(self.work / "prepared/fig3")
        self.assertFalse(prepared_layout(self.work, "chords", before=before))
        self.assertTrue(prepared_layout(self.work, "chords", before=new))

    def scaffold(self, family="signed_membership_chords", lang="R"):
        with patch("agent.react_tool_agent.BackendSkillBridge.run_new_case",
                   return_value=dict(returncode=0, passed=True, stdout="", stderr="")):
            return json.loads(self.registry.execute("scaffold_backend_case", dict(
                case_name="demo", paper="Test", doi="example", panel="Figure 1",
                language=lang, plot_family=family)))

    def run_tables(self, fn, rc=0):
        script = self.registry.active_work / "prepare.py"
        script.touch()

        def run(*args, **kwargs):
            fn()
            return Mock(returncode=rc, stderr="", stdout="")

        with patch("agent.react_tool_agent.run_script", side_effect=run):
            return json.loads(self.registry.execute("run_job_script", {"script_path": str(script)}))

    def test_suggest_once_after_success_even_if_preparation_followed_scaffolding(self):
        self.assertNotIn("layout_options", self.scaffold())
        custom = self.package / "plot.R"
        custom.write_text("draw <- function() 1")
        self.assertNotIn("prepared_input_layout", self.run_tables(self.write, 1))
        self.assertNotIn("prepared_input_layout", self.run_tables(lambda: None))
        (self.panel / "part2.csv").unlink()
        result = self.run_tables(self.write)
        self.assertEqual(result["prepared_input_layout"]["input_item_weight"], 10)
        self.assertNotIn("Private", str(result))
        self.assertIn("trial_only=true", result["layout_options"])
        self.assertNotIn("empty scaffold", result["layout_options"])
        self.assertNotIn("prepared_input_layout", self.run_tables(self.write))
        self.assertEqual(custom.read_text(), "draw <- function() 1")

    def test_requires_current_r_family_and_stops_after_preview(self):
        for family, lang in (("chordate", "R"), ("chord", "Python")):
            self.scaffold(family, lang)
            self.assertNotIn("prepared_input_layout", self.run_tables(self.write))
            shutil.rmtree(self.panel)
        self.scaffold()
        sibling = self.root / "jobs/demo2/_work"
        sibling.mkdir(parents=True)
        (sibling.parent / "package").mkdir()
        (sibling.parent / "package/main.R").touch()
        self.registry.active_work = sibling
        other = self.run_tables(lambda: self.write(sibling / "prepared/panelB"))
        self.assertNotIn("prepared_input_layout", other)
        self.registry.active_work = self.work
        output = self.package / "example_output"
        output.mkdir()
        (output / "preview.pdf").write_bytes(b"existing")
        self.assertNotIn("prepared_input_layout", self.run_tables(self.write))

    def test_order_check_depends_on_a_read_and_current_call(self):
        script = self.work / "repo/source.R"
        script.parent.mkdir()
        script.write_text("chordDiagram(x, link.sort = TRUE, link.decreasing = TRUE)")
        self.assertNotIn("order_check", self.scaffold())
        self.registry.execute("read_local_file", {"file_path": str(script)})
        self.assertIn("native_order", self.scaffold()["order_check"]["advice"])
        self.assertNotIn("order_check", self.scaffold("scatter"))
        self.assertNotIn("order_check", self.scaffold(lang="Python"))
        script.write_text("chordDiagram(y)")
        self.assertNotIn("order_check", self.scaffold())
