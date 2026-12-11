import json
import os
import subprocess
import time
from pathlib import Path


class RRunner:
    def __init__(self, rscript_path: str = "Rscript"):
        self.rscript_path = rscript_path

    def run_script(
        self,
        script_path: str | Path,
        args: list[str] | None = None,
        working_directory: str | Path | None = None,
        timeout_seconds: int = 600,
    ) -> dict:
        script_path = Path(script_path).resolve()
        if not script_path.exists():
            return {
                "success": False,
                "exit_code": -1,
                "command": [self.rscript_path, str(script_path), *(args or [])],
                "working_directory": str(working_directory or script_path.parent),
                "stdout_path": "",
                "stderr_path": "",
                "generated_files": [],
                "duration_seconds": 0,
                "error": f"Script not found: {script_path}",
            }

        workdir = Path(working_directory or script_path.parent).resolve()
        before_files = set(self._walk_files(workdir))

        cmd = [self.rscript_path, str(script_path)]
        if args:
            cmd.extend(args)

        stdout_path = workdir / "_run_stdout.log"
        stderr_path = workdir / "_run_stderr.log"

        start = time.time()
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(workdir),
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
            duration = time.time() - start

            with open(stdout_path, "w", encoding="utf-8") as f:
                f.write(proc.stdout)
            with open(stderr_path, "w", encoding="utf-8") as f:
                f.write(proc.stderr)

            after_files = set(self._walk_files(workdir))
            generated = sorted(after_files - before_files)

            return {
                "success": proc.returncode == 0,
                "exit_code": proc.returncode,
                "command": cmd,
                "working_directory": str(workdir),
                "stdout_path": str(stdout_path),
                "stderr_path": str(stderr_path),
                "generated_files": generated,
                "duration_seconds": round(duration, 2),
                "error": proc.stderr.strip() if proc.returncode != 0 else None,
            }

        except subprocess.TimeoutExpired:
            duration = time.time() - start
            return {
                "success": False,
                "exit_code": -1,
                "command": cmd,
                "working_directory": str(workdir),
                "stdout_path": "",
                "stderr_path": "",
                "generated_files": [],
                "duration_seconds": round(duration, 2),
                "error": f"Script timed out after {timeout_seconds}s",
            }
        except FileNotFoundError:
            return {
                "success": False,
                "exit_code": -1,
                "command": cmd,
                "working_directory": str(workdir),
                "stdout_path": "",
                "stderr_path": "",
                "generated_files": [],
                "duration_seconds": 0,
                "error": f"Rscript not found at '{self.rscript_path}'. Is R installed and in PATH?",
            }
        except Exception as e:
            duration = time.time() - start
            return {
                "success": False,
                "exit_code": -1,
                "command": cmd,
                "working_directory": str(workdir),
                "stdout_path": "",
                "stderr_path": "",
                "generated_files": [],
                "duration_seconds": round(duration, 2),
                "error": str(e),
            }

    def save_run_report(self, report: dict, output_path: Path) -> None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)

    def _walk_files(self, directory: Path) -> set[str]:
        result = set()
        if not directory.exists():
            return result
        for f in directory.rglob("*"):
            if f.is_file():
                result.add(str(f.resolve()))
        return result
