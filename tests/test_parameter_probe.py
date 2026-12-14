import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from agent.react_tool_agent import build_default_registry, same_default
from tools.parameter_probe import probe_parameters


class ProbeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        skill = root / ".agents/skills/paper-figure-reproduction-backend"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        self.case = root / "jobs/test"
        self.work = self.case / "_work"
        self.work.mkdir(parents=True)
        self.pkg = self.case / "package"
        (self.pkg / "example_input").mkdir(parents=True)
        (self.pkg / "main.py").touch()
        self.script = self.pkg / "plot.py"
        self.script.write_text(
            "import json,sys\nfrom pathlib import Path\nfrom PIL import Image\n"
            "p=json.loads(Path(sys.argv[2]).read_bytes())\n"
            "v=p.get('shade',20) if p.get('visible') else 0\n"
            "assert not Path('example_output/preview.png').exists()\n"
            "Path('example_output').mkdir(exist_ok=True)\n"
            "Image.new('RGB',(4,4),(v,5,7)).save('example_output/preview.png')\n")
        (self.pkg / "backend_contract.json").write_text(json.dumps({"parameters": [
            {"name": k, "default": v} for k, v in dict(shade=20, visible=False, ignored=1).items()]}))
        self.registry = build_default_registry(root)
        self.registry.active_work = self.work

    def timed_probe(self, durations, changes):
        """Model a single serial runner that respects each requested timeout."""
        params = [{"name": name, "default": 0} for name in changes]
        (self.pkg / "backend_contract.json").write_text(json.dumps({"parameters": params}))
        clock = 0
        timeouts = []

        def run(script_path, timeout_seconds, **kwargs):
            nonlocal clock
            duration = durations[len(timeouts)]
            timeouts.append(timeout_seconds)
            clock += min(duration, timeout_seconds)
            if duration > timeout_seconds:
                return {"ok": False, "failure_kind": "timeout"}
            root = Path(script_path).parent
            values = json.loads((root.parent / "_work/overrides.json").read_bytes())
            output = root / "example_output"
            output.mkdir()
            shade = 0 if "ignored" in values else sum(values.values())
            Image.new("RGB", (4, 4), (shade, 0, 0)).save(output / "preview.png")
            return {"ok": True}

        with patch("tools.parameter_probe.time.monotonic", side_effect=lambda: clock):
            result = probe_parameters(self.case, changes, {}, run, same_default)
        self.assertEqual(list(self.work.iterdir()), [])
        return result, timeouts

    def test_slow_baselines_leave_room_for_four_independent_overrides(self):
        result, timeouts = self.timed_probe([38, 38, 35, 38, 37, 39],
                                           {"fill": 1, "line": 2, "size": 3, "weight": 4})
        self.assertTrue(result["ok"])
        self.assertEqual(len(timeouts), 6)
        self.assertEqual(result["timing"]["elapsed_seconds"], 225)
        self.assertEqual(result["retry_names"], [])

    def test_timeout_is_distinct_from_no_effect_and_unstarted_tail(self):
        result, timeouts = self.timed_probe([90, 90, 66, 70, 300],
                                           {"ignored": 1, "valid": 2, "slow": 3, "late": 4})
        self.assertEqual(result["status"], {"ignored": "unchanged", "valid": "image_changed",
                                            "slow": "timeout", "late": "not_run"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["retry_names"], ["slow", "late"])
        self.assertEqual(timeouts[-1], 104)
        self.assertEqual(result["timing"]["elapsed_seconds"], result["timing"]["batch_limit_seconds"])

    def test_hung_change_does_not_starve_following_checks(self):
        result, timeouts = self.timed_probe([10, 10, 150, 11, 11], {"slow": 1, "line": 2, "size": 3})
        self.assertEqual(result["status"], {"slow": "timeout", "line": "image_changed", "size": "image_changed"})
        self.assertEqual(result["retry_names"], ["slow"])
        retry, longer = self.timed_probe([10, 10, 150], {"slow": 1})
        self.assertGreater(longer[2], timeouts[2])
        self.assertTrue(retry["ok"])

    def test_skips_a_final_render_if_less_than_a_baseline_window_remains(self):
        result, timeouts = self.timed_probe([100, 100, 80, 80], {"first": 1, "second": 2, "late": 3})
        self.assertEqual(len(timeouts), 4)
        self.assertEqual(result["status"]["late"], "not_run")
        self.assertEqual(result["retry_names"], ["late"])

    def test_baseline_timeout_does_not_attribute_a_failure_to_an_override(self):
        result, timeouts = self.timed_probe([20, 999], {"test": 1, "default": 0})
        self.assertEqual(len(timeouts), 2)
        self.assertEqual(result["failure_kind"], "baseline_timeout")
        self.assertEqual(result["status"], {"test": "not_run", "default": "same_as_baseline"})

    def test_context_is_held_constant_and_existing_output_is_untouched(self):
        output = self.pkg / "example_output/preview.png"
        output.parent.mkdir()
        output.write_bytes(b"original")
        result = json.loads(self.registry.execute("probe_plot_parameters", {
            "context": {"visible": True}, "changes": {"shade": 40, "visible": True, "ignored": 2}}))
        self.assertEqual(result["status"], {"shade": "image_changed", "visible": "same_as_baseline",
                                            "ignored": "unchanged"})
        self.assertFalse(result["ok"])
        self.assertEqual(output.read_bytes(), b"original")
        self.assertEqual(list(self.work.iterdir()), [])

    def test_success_reuse_is_bound_to_each_input_and_cleared_on_reset(self):
        from agent.react_tool_agent import ReActToolAgent

        data = self.pkg / "example_input/data.csv"
        data.write_bytes(b"one")
        params = {"changes": {"shade": 40}, "context": {"visible": True}}

        def measure():
            return json.loads(self.registry.execute("probe_plot_parameters", params))

        first = measure()
        self.assertTrue(first["ok"], first)
        with patch("tools.parameter_probe._pixels", side_effect=AssertionError("render repeated")):
            self.assertEqual(measure(), {**first, "reused_probe": True})
        data.write_bytes(b"two")  # Same name and size.
        self.assertNotIn("reused_probe", measure())
        for name in ("main.py", "plot.py", "backend_contract.json"):
            path = self.pkg / name
            path.write_bytes(path.read_bytes() + b"\n")
            current = measure()
            self.assertTrue(current["ok"], current)
            self.assertNotIn("reused_probe", current)
        params["context"]["ignored"] = 2
        self.assertNotIn("reused_probe", measure())
        self.assertTrue(measure()["reused_probe"])
        agent = ReActToolAgent(provider=Mock(), registry=self.registry, project_root=self.case.parents[1])
        agent.reset()
        self.assertFalse(self.registry.probe_receipts)

    def test_failed_or_partial_measurement_never_poison_the_cache(self):
        cache = {}
        run = Mock(return_value={"ok": False, "failure_kind": "timeout"})
        for _ in range(2):
            result = probe_parameters(self.case, {"shade": 40}, {"visible": True}, run, same_default, cache=cache)
            self.assertEqual(result["failure_kind"], "baseline_timeout")
        self.assertEqual(run.call_count, 2)
        self.assertFalse(cache)
        args = {"changes": {"shade": 40, "ignored": 2}, "context": {"visible": True}}
        self.assertFalse(json.loads(self.registry.execute("probe_plot_parameters", args))["ok"])
        self.assertFalse(self.registry.probe_receipts)

    def test_unknown_keys_and_equal_settings_do_not_run_code(self):
        run = Mock()
        for changes in ({"wrong": 1}, {"ignored": 1.0}, {}):
            self.assertFalse(probe_parameters(self.case, changes, {}, run, same_default)["ok"])
        run.assert_not_called()

    def test_unstable_r_baseline_aborts_before_attributing_changes(self):
        for stem in ("main", "plot"):
            (self.pkg / f"{stem}.py").rename(self.pkg / f"{stem}.R")
        runs = []
        def run(script_path, language, **kwargs):
            self.assertEqual(language, "r")
            runs.append(script_path)
            output = Path(script_path).parent / "example_output"
            output.mkdir()
            Image.new("RGB", (4, 4), (len(runs), 0, 0)).save(output / "preview.png")
            return {"ok": True}
        result = probe_parameters(self.case, {"shade": 30}, {}, run, same_default)
        self.assertIn("Unstable", result["error"])
        self.assertEqual(len(runs), 2)
        self.assertEqual(list(self.work.iterdir()), [])
