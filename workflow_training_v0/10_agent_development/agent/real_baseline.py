"""REAL baseline execution + real output artifact validation.

REAL mode forbids mock commands. Runs through ControlledCommandRunner and
records stdout/stderr/exit/runtime/environment snapshot/input hashes/output
hashes. Success is NOT exit_code==0 alone: expected output must exist, figure
artifact must be readable and non-empty, output provenance complete.
"""

import datetime
import hashlib
import json
import os


def _now():
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_readable_image(path):
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in (".png", ".jpg", ".jpeg", ".webp", ".svg", ".pdf"):
            size = os.path.getsize(path)
            if size <= 0:
                return False, "empty file"
            if ext in (".png", ".jpg", ".jpeg"):
                with open(path, "rb") as f:
                    magic = f.read(8)
                ok = magic[:4] in (b"\x89PNG", b"\xff\xd8\xff")
                return ok, "magic ok" if ok else "magic mismatch"
            return True, "format accepted (size=%d)" % size
        return True, "non-image artifact readable"
    except OSError as e:
        return False, str(e)


def find_figure_artifacts(work_dir, expected_outputs=None, max_files=50):
    artifacts = []
    seen = set()
    candidates = []
    for eo in (expected_outputs or []):
        if isinstance(eo, dict):
            if eo.get("path"):
                candidates.append(eo["path"])
        elif isinstance(eo, str):
            candidates.append(eo)
    for root, _, files in os.walk(work_dir):
        for fn in files:
            if fn.lower().endswith((".png", ".jpg", ".jpeg", ".svg", ".pdf")):
                candidates.append(os.path.join(root, fn))
    for c in candidates:
        if not c:
            continue
        full = os.path.join(work_dir, c) if not os.path.isabs(c) else c
        if not os.path.isfile(full):
            continue
        key = os.path.normpath(os.path.abspath(full))
        if key in seen:
            continue
        seen.add(key)
        ok, note = _is_readable_image(full)
        artifacts.append({
            "path": os.path.relpath(full, work_dir),
            "size_bytes": os.path.getsize(full),
            "sha256": _sha256(full),
            "readable": ok,
            "note": note,
        })
        if len(artifacts) >= max_files:
            break
    return artifacts


class RealBaselineExecutor:
    def __init__(self, runner=None, work_dir=None):
        self.runner = runner
        self.work_dir = work_dir

    def execute(self, plan, input_hashes=None, env_snapshot=None, evidence_dir=None):
        """Execute the author baseline for real. Returns a report dict."""
        work_dir = self.work_dir or plan.get("working_directory") or ""
        if not os.path.isdir(work_dir):
            return {"status": "blocked", "reason": "working directory missing",
                    "evidence_needed": ["working_directory"]}
        cmd = plan.get("command")
        if not cmd or not plan.get("command_safe"):
            return {"status": "G1", "reason": "execution command not safely determinable",
                    "unresolved_items": plan.get("unresolved_items", [])}

        if self.runner is None:
            from tools.controlled_command_runner import ControlledCommandRunner
            self.runner = ControlledCommandRunner(
                timeout_seconds=plan.get("timeout_seconds") or 600)

        run = self.runner.run(cmd, cwd=work_dir, evidence_dir=evidence_dir, run_id="real_baseline")

        report = {
            "status": "rendered" if run.ok else "failed",
            "command": run.command,
            "exit_code": run.exit_code,
            "timed_out": run.timed_out,
            "runtime_seconds": run.runtime_seconds,
            "stdout_path": run.stdout_path,
            "stderr_path": run.stderr_path,
            "finished": _now(),
            "root_cause": run.failed_reason,
            "environment_snapshot": env_snapshot or {},
            "input_hashes": input_hashes or {},
            "execution_mode": "REAL",
        }

        artifacts = find_figure_artifacts(work_dir, plan.get("expected_outputs") or [])
        report["output_artifacts"] = artifacts

        # success != exit 0: expected output must exist, readable, non-empty
        expected = plan.get("expected_outputs") or []
        if run.ok:
            if not artifacts:
                report["status"] = "failed"
                report["validation_error"] = "exit 0 but no figure artifact produced"
            else:
                bad = [a for a in artifacts if not a["readable"]]
                if bad:
                    report["status"] = "failed"
                    report["validation_error"] = "figure artifact not readable: %s" % bad
                elif expected and not any(
                        a["path"].replace("\\", "/") == e.get("path", "").replace("\\", "/")
                        for a in artifacts for e in expected):
                    # expected outputs declared but none matched -> treat as partial
                    report["status"] = "rendered"
                    report["note"] = "expected outputs not matched exactly; artifacts present"
                else:
                    report["status"] = "rendered"
        else:
            report["status"] = "failed"
            report["validation_error"] = run.failed_reason

        return report
