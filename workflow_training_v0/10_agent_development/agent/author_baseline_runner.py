import base64
import datetime
import json
import os
import sys

from .skills import Skill, SkillSpec, SkillResult
from tools.controlled_command_runner import ControlledCommandRunner
from tools.hash_evidence_verifier import HashEvidenceVerifier
from tools.r_python_environment import PythonEnvironment

_MOCK_PNG_B64 = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8z8BQDw"
                 "AEhQGAhKmMIQAAAABJRU5ErkJggg==")
_MOCK_PNG = base64.b64decode(_MOCK_PNG_B64)


AUTHOR_BASELINE_RUNNER_SPEC = SkillSpec(
    name="author-baseline-runner",
    input_schema={
        "type": "object",
        "required": [],
        "properties": {
            "mock_command": {"type": "array"},
            "timeout_seconds": {"type": "number"},
            "expected_peak_memory_bytes": {"type": "number"},
        },
    },
    output_schema={
        "type": "object",
        "required": ["status", "command", "exit_code", "timed_out", "runtime_seconds",
                     "root_cause"],
        "properties": {
            "status": {"type": "string", "enum": ["rendered", "failed"]},
            "command": {"type": "string"},
            "exit_code": {"type": "number"},
            "timed_out": {"type": "boolean"},
            "runtime_seconds": {"type": "number"},
            "root_cause": {"type": "string"},
            "figure_outputs": {"type": "object"},
        },
    },
    allowed_transitions=["baseline_running", "baseline_rendered", "baseline_failed", "blocked"],
    failure_states=["baseline_failed"],
    required_evidence=["analysis/figure_code_map.json", "analysis/input_resolution_report.json",
                       "environment/environment_snapshot.json"],
    human_gate="",
)

_PRE_BASELINE_CHAIN = {
    "input_verified": "environment_setup_in_progress",
    "environment_setup_in_progress": "environment_ready",
    "environment_ready": "workload_preflight_complete",
    "workload_preflight_complete": "baseline_running",
}

REQUIRED_EVIDENCE = [
    "analysis/figure_code_map.json",
    "analysis/input_resolution_report.json",
    "environment/environment_snapshot.json",
]


def _read_json(case_dir, rel):
    with open(os.path.join(case_dir, rel), "r", encoding="utf-8") as f:
        return json.load(f)


class AuthorBaselineRunnerSkill(Skill):
    name = "author-baseline-runner"
    spec = AUTHOR_BASELINE_RUNNER_SPEC

    def _mock_command(self, params):
        cmd = params.get("mock_command")
        if cmd:
            return cmd
        return [sys.executable, "-c", "print('mock baseline rendered')"]

    def run(self, engine, params):
        params = params or {}
        if not engine.exists():
            return SkillResult(status="blocked", reason="case not bootstrapped",
                               evidence_needed=["status.json"])

        phase = engine.get_phase()
        if phase != "baseline_running":
            return SkillResult(status="blocked", reason="invalid phase for baseline run",
                               evidence_needed=["baseline_running"])

        missing = [p for p in REQUIRED_EVIDENCE
                   if not os.path.isfile(os.path.join(engine.case_dir, p))]
        if missing:
            return SkillResult(status="blocked", reason="missing required evidence",
                               evidence_needed=missing)

        code_map = _read_json(engine.case_dir, "analysis/figure_code_map.json")
        if not code_map.get("script_path"):
            return SkillResult(status="blocked", reason="missing figure_code_map.script_path",
                               evidence_needed=["figure_code_map.script_path"])
        ir = _read_json(engine.case_dir, "analysis/input_resolution_report.json")
        if not (ir.get("required_input_verified") or ir.get("verified_status")):
            return SkillResult(status="blocked", reason="input not verified",
                               evidence_needed=["input.required_input_verified"])

        baseline_dir = os.path.join(engine.case_dir, "baseline")
        os.makedirs(baseline_dir, exist_ok=True)

        timeout = params.get("timeout_seconds")
        runner = ControlledCommandRunner(timeout_seconds=timeout or None)
        run_result = runner.run(self._mock_command(params), evidence_dir=baseline_dir,
                                run_id="baseline")

        baseline_render = {
            "status": "rendered" if run_result.ok else "failed",
            "command": run_result.command,
            "exit_code": run_result.exit_code,
            "timed_out": run_result.timed_out,
            "runtime_seconds": run_result.runtime_seconds,
            "finished": datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z"),
            "root_cause": run_result.failed_reason,
        }

        evidence_paths = []
        log_evidence = []
        for p in (run_result.stdout_path, run_result.stderr_path,
                  (run_result.evidence_paths or [None])[-1]):
            if p and os.path.isfile(p):
                log_evidence.append(os.path.relpath(p, engine.case_dir))

        if run_result.ok:
            rendered_path = os.path.join(baseline_dir, "baseline_rendered.png")
            with open(rendered_path, "wb") as f:
                f.write(_MOCK_PNG)
            verifier = HashEvidenceVerifier()
            hash_ev = verifier.verify(rendered_path, evidence_dir=baseline_dir,
                                      name="baseline_rendered")
            baseline_render["figure_outputs"] = {
                "output_paths": ["baseline/baseline_rendered.png"],
                "preview_path": "baseline/baseline_rendered.png",
                "hash": {"baseline_rendered.png": {"sha256": hash_ev.sha256,
                                                   "size_bytes": hash_ev.size_bytes}},
            }
            evidence_paths.append("baseline/baseline_rendered.png")
            evidence_paths.append("baseline/baseline_rendered.evidence.json")

        env_snap = PythonEnvironment().snapshot(evidence_dir=baseline_dir,
                                                name="environment_snapshot")
        evidence_paths.append("baseline/environment_snapshot.json")

        evidence_paths = ["baseline/baseline_render.json"] + log_evidence + evidence_paths
        evidence_index = {"run_id": "baseline", "status": baseline_render["status"],
                          "evidence": evidence_paths}
        with open(os.path.join(baseline_dir, "evidence_index.json"), "w", encoding="utf-8") as f:
            json.dump(evidence_index, f, ensure_ascii=False, indent=2)
        evidence_paths.append("baseline/evidence_index.json")

        with open(os.path.join(baseline_dir, "baseline_render.json"), "w", encoding="utf-8") as f:
            json.dump(baseline_render, f, ensure_ascii=False, indent=2)

        engine.update("baseline.status", baseline_render["status"],
                      evidence_path="baseline/baseline_render.json")
        engine.update("baseline.command", baseline_render["command"],
                      evidence_path="baseline/baseline_render.json")
        engine.update("baseline.runtime_seconds", baseline_render["runtime_seconds"],
                      evidence_path="baseline/baseline_render.json")
        engine.update("baseline.evidence", evidence_paths,
                      evidence_path="baseline/evidence_index.json")
        engine.update("baseline.review_id", "review_v001",
                      evidence_path="baseline/evidence_index.json")
        if run_result.ok:
            engine.update("baseline.output_path", "baseline/baseline_rendered.png",
                          evidence_path="baseline/baseline_rendered.png")
            engine.update("baseline.preview_path", "baseline/baseline_rendered.png",
                          evidence_path="baseline/baseline_rendered.png")
        engine.record_event("baseline_run_finished",
                            {"status": baseline_render["status"]},
                            evidence_path="baseline/baseline_render.json")

        if run_result.ok:
            return SkillResult(status="ok", target="baseline_rendered",
                               mapping=baseline_render, evidence_paths=evidence_paths)
        return SkillResult(status="failed", target="baseline_failed",
                           reason=run_result.failed_reason or "baseline run failed",
                           evidence_paths=evidence_paths)
