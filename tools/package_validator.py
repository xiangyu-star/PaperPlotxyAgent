import json
from pathlib import Path


class PackageValidator:
    def __init__(self):
        self.issues = []

    def validate(self, package_dir: str | Path) -> dict:
        package_dir = Path(package_dir).resolve()
        self.issues = []

        contract_path = package_dir / "backend_contract.json"
        main_r_path = package_dir / "main.R"
        plot_r_path = package_dir / "plot.R"

        self._check_exists(contract_path, "backend_contract.json", "critical")
        self._check_exists(main_r_path, "main.R", "critical")
        self._check_exists(plot_r_path, "plot.R", "critical")
        self._check_exists(package_dir / "README.md", "README.md", "major")
        self._check_exists(package_dir / "package_list.txt", "package_list.txt", "major")
        self._check_exists(package_dir / "sessionInfo.txt", "sessionInfo.txt", "minor")
        self._check_exists(package_dir / "example_input", "example_input/", "critical")
        self._check_exists(package_dir / "example_output", "example_output/", "critical")

        contract = None
        if contract_path.exists():
            contract = self._validate_contract(contract_path)

        if contract:
            self._check_contract_entrypoints(contract, package_dir)
            self._check_contract_inputs(contract, package_dir)
            self._check_contract_outputs(contract, package_dir)

        self._check_absolute_paths_in_r_files(package_dir, [main_r_path, plot_r_path])
        self._check_hardcoded_example_data_paths(package_dir)

        if contract:
            self._check_run_command_executable(main_r_path, contract)

        passed = all(
            issue["severity"] not in {"critical", "major"}
            for issue in self.issues
        )

        return {
            "passed": passed,
            "package_path": str(package_dir),
            "issues": self.issues,
        }

    def save_report(self, report: dict, output_path: Path) -> None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)

    def _check_exists(self, path: Path, name: str, severity: str) -> None:
        if not path.exists():
            self.issues.append({
                "issue_id": f"PKG-{len(self.issues) + 1:03d}",
                "category": "engineering_quality",
                "severity": severity,
                "observed": f"{name} not found",
                "expected": f"{name} should exist",
                "target_file": str(path),
                "suggested_action": f"Create {name}",
            })

    def _validate_contract(self, path: Path) -> dict | None:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            required_keys = ["tool_name", "entrypoint", "backend_script", "run_command"]
            for key in required_keys:
                if key not in data:
                    self.issues.append({
                        "issue_id": f"PKG-{len(self.issues) + 1:03d}",
                        "category": "engineering_quality",
                        "severity": "major",
                        "observed": f"backend_contract.json missing key: {key}",
                        "expected": f"backend_contract.json must contain '{key}'",
                        "target_file": str(path),
                        "suggested_action": f"Add '{key}' to backend_contract.json",
                    })
            return data
        except json.JSONDecodeError as e:
            self.issues.append({
                "issue_id": f"PKG-{len(self.issues) + 1:03d}",
                "category": "engineering_quality",
                "severity": "critical",
                "observed": f"backend_contract.json is not valid JSON: {e}",
                "expected": "Valid JSON",
                "target_file": str(path),
                "suggested_action": "Fix JSON syntax",
            })
            return None

    def _check_contract_entrypoints(self, contract: dict, package_dir: Path) -> None:
        entry = contract.get("entrypoint", "")
        if entry:
            self._check_exists(package_dir / entry, f"entrypoint: {entry}", "critical")

        backend = contract.get("backend_script", "")
        if backend:
            self._check_exists(package_dir / backend, f"backend_script: {backend}", "critical")

    def _check_contract_inputs(self, contract: dict, package_dir: Path) -> None:
        for inp in contract.get("required_input_files", []):
            example = inp.get("example", "")
            if example:
                self._check_exists(
                    package_dir / example,
                    f"required input example: {example}",
                    "critical",
                )

    def _check_contract_outputs(self, contract: dict, package_dir: Path) -> None:
        for out in contract.get("outputs", []):
            out_path = out.get("path", "")
            if out.get("required") and out_path:
                self._check_exists(
                    package_dir / out_path,
                    f"required output: {out_path}",
                    "major",
                )

    def _check_absolute_paths_in_r_files(
        self, package_dir: Path, r_files: list[Path]
    ) -> None:
        import re
        abs_path_pattern = re.compile(r'["\']([A-Za-z]:\\[^"\']+|/[^"\']+["\'])')
        for rf in r_files:
            if not rf.exists():
                continue
            with open(rf, "r", encoding="utf-8", errors="replace") as f:
                for i, line in enumerate(f, 1):
                    for m in abs_path_pattern.finditer(line):
                        if "example_" in m.group(1):
                            continue
                        self.issues.append({
                            "issue_id": f"PKG-{len(self.issues) + 1:03d}",
                            "category": "engineering_quality",
                            "severity": "major",
                            "observed": f"Absolute path in {rf.name}:{i}: {m.group(1)}",
                            "expected": "Use relative paths only",
                            "target_file": str(rf),
                            "suggested_action": "Replace with relative path",
                        })

    def _check_hardcoded_example_data_paths(self, package_dir: Path) -> None:
        pass

    def _check_run_command_executable(
        self, main_r_path: Path, contract: dict
    ) -> None:
        run_cmd = contract.get("run_command", "")
        if "Rscript" not in run_cmd:
            self.issues.append({
                "issue_id": f"PKG-{len(self.issues) + 1:03d}",
                "category": "engineering_quality",
                "severity": "minor",
                "observed": f"run_command '{run_cmd}' does not use Rscript",
                "expected": "run_command should use Rscript",
                "target_file": "",
                "suggested_action": "Update run_command to use Rscript",
            })
