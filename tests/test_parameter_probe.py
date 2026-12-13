import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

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

    def test_unknown_keys_and_equal_settings_do_not_run_code(self):
        run = Mock()
        for changes in ({"wrong": 1}, {"ignored": 1.0}, {}):
            self.assertFalse(probe_parameters(self.case, changes, {}, run, same_default)["ok"])
        run.assert_not_called()

    def test_unstable_r_baseline_aborts_before_attributing_changes(self):
        from PIL import Image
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
