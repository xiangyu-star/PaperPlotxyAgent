"""An optional pre-drawing sketch stays inside the active work directory."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from agent import layout_plan
from agent.react_tool_agent import build_default_registry


class LayoutPlanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        skill = self.root / ".agents/skills/paper-figure-reproduction-backend"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        self.work = self.root / "jobs/demo/_work"
        self.work.mkdir(parents=True)
        self.plan = dict(panels="两列共用图例", order="top down", layers="grey under blue",
                         anchors=["tick spacing 10 pt", "first row at y=0.12"])
        self.registry = build_default_registry(self.root, provider=Mock())
        self.registry.active_work = self.work
        self.dest = self.work / "layout_plan.json"

    def scaffold(self, **kw):
        return json.loads(self.registry.execute("scaffold_backend_case", dict(
            case_name="demo", paper="Title", doi="example", panel="Fig 1", language="R",
            plot_family="points", **kw)))

    @patch("agent.react_tool_agent.BackendSkillBridge.run_new_case")
    def test_reference_preservation_is_opted_in_only_for_this_active_destination(self, run):
        run.return_value = dict(returncode=0, passed=True, stdout="", stderr="")
        self.scaffold()
        self.assertNotIn("--preserve-reference", run.call_args.args[0])
        (self.work.parent / "package").mkdir()
        self.scaffold()
        self.assertIn("--preserve-reference", run.call_args.args[0])
        self.registry.active_work = None
        self.scaffold()
        self.assertNotIn("--preserve-reference", run.call_args.args[0])

    @patch("agent.react_tool_agent.BackendSkillBridge.run_new_case")
    def test_layout_notes_preserve_both_canonical_manual_names(self, run):
        run.return_value = dict(returncode=0, passed=True, stdout="", stderr="")
        for lang, ext in (("R", ".Rmd"), ("Python", ".ipynb")):
            args = dict(case_name="demo", paper="Title", doi="example", panel="Fig 1",
                        language=lang, plot_family="points")
            def make(**kw):
                return json.loads(self.registry.execute("scaffold_backend_case", {**args, **kw}))
            ordinary = make()
            for plan in (self.plan, {"anchors": []}):
                with self.subTest(language=lang, valid=plan == self.plan):
                    result = make(layout_plan=plan)
                    for key in ("plot_family", "manual_stem", "report_sources"):
                        self.assertEqual(result[key], ordinary[key])
                    self.assertEqual(result["report_sources"],
                                     [result["manual_stem"] + "_" + k + ext for k in ("cn", "en")])
                    self.assertIn("layout_plan" if plan == self.plan else "layout_plan_warning", result)

    @patch("agent.react_tool_agent.BackendSkillBridge.run_new_case")
    def test_single_call_no_delivery_file_or_evaluator_context(self, run):
        run.return_value = dict(returncode=0, passed=True, stdout="", stderr="")
        result = self.scaffold(layout_plan=self.plan)
        self.assertEqual(result["anchor_count"], 2)
        self.assertEqual(json.loads(self.dest.read_bytes()), self.plan)
        self.assertFalse((self.work.parent/"package/layout_plan.json").exists())
        self.assertNotIn(self.plan["layers"], str(run.call_args))
        self.assertEqual(run.call_count, 1)
        self.assertNotIn("layout_plan", self.scaffold())
        self.assertEqual(json.loads(self.dest.read_bytes()), self.plan)

    @patch("agent.react_tool_agent.BackendSkillBridge.run_new_case")
    def test_scope_errors_and_legacy_call(self, run):
        run.return_value = dict(returncode=1, passed=False, stdout="", stderr="failed")
        self.assertFalse(self.scaffold(layout_plan=self.plan)["passed"])
        run.return_value = dict(returncode=0, passed=True, stdout="", stderr="")
        result = self.scaffold(layout_plan={"anchors": []})
        self.assertTrue(result["passed"])
        self.assertIn("layout_plan_warning", result)
        self.registry.active_work = None
        self.assertTrue(self.scaffold(layout_plan=self.plan)["passed"])
        self.assertFalse(self.dest.exists())

    def test_bounded_description(self):
        for invalid in [{}, {"other": "x"}, {"panels": " "}, {"layers": 9}, {"order": "a" * 221},
                        {"anchors": ["x", "y"] * 2}, {"anchors": ["x", " x "]},
                        {"anchors": ["x", {}]}, {"anchors": ["a" * 161, "y"]}]:
            with self.subTest(fields=invalid), self.assertRaises(ValueError):
                layout_plan.normalize({**self.plan, **invalid} if invalid else {})

    def test_generated_image_has_a_distinct_diagnostic_route(self):
        self.registry.allow_published_geometry = True
        result = json.loads(self.registry.execute("measure_published_panel", {
            "file_path": "jobs/demo/package/example_output/preview.png"}))
        self.assertFalse(result["ok"])
        self.assertIn("visual_compare_figures", result["next_action"])
        self.assertFalse((self.work / "panel_measurements").exists())

    def test_warn_for_multi_entry_wrapper_before_it_overwrites_default(self):
        def save(text, append=False, path="demo/_work/run.py"):
            return json.loads(self.registry.execute("write_job_file", {
                "rel_path": path, "content": text, "append": append}))
        main = "import subprocess\nsubprocess.run(['Rscript', 'main.R'])\n"
        cli = "subprocess.run(['Rscript', 'plot.R', '--config', 'args.json'])\n"
        self.assertNotIn("replay_hint", save(main))
        self.assertIn("isolated copies", save(cli, append=True)["replay_hint"])
        self.assertEqual((self.work / "run.py").read_text(), main + cli)
        self.assertNotIn("replay_hint", save("s = 'main.py plot.py --config'"))
        self.assertNotIn("replay_hint", save(main + cli, path="demo/package/main.py"))
        self.assertIn("replay_hint", save('system2("python", "main.py")\n'
                                         'system2("python", c("plot.py", "--config", "x"))',
                                         path="demo/_work/run.R"))

    def test_targeted_repair_is_unique_atomic_and_preserves_other_bytes(self):
        script = self.work / "plot.R"
        script.write_bytes("标题\r\ninvalid <- 'aaa'\r\n有效\r\n".encode())
        def change(old, text, **kwargs):
            return json.loads(self.registry.execute("write_job_file", {
                "rel_path": str(script), "content": text, "replace_once": old, **kwargs}))
        before = script.read_bytes()
        for raw in ["", "aa", "missing", "  ", 0]:
            self.assertFalse(change(raw, "replacement")["ok"])
        self.assertFalse(change("invalid", "ok", append=True)["ok"])
        self.assertFalse(change("invalid", "invalid")["ok"])
        with patch("agent.react_tool_agent.os.replace", side_effect=OSError("write failure")):
            self.assertIn("error", change("invalid", "ok"))
        self.assertEqual(list(self.work.iterdir()), [script])
        self.assertEqual(script.read_bytes(), before)
        self.assertTrue(change("invalid", "ok")["replaced_once"])
        self.assertEqual(script.read_bytes(), before.replace(b"invalid", b"ok"))
        self.assertFalse(change("invalid", "another")["ok"])
