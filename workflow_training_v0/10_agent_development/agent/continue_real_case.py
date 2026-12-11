"""Continue a REAL case from G1 after RETRY_MAPPING_AFTER_MAPPING_ENGINE_HOTFIX.

Preserves mapping_attempt_001, runs mapping_attempt_002 (V2), then continues:
code_mapping_complete -> input resolution -> data acquisition -> environment
planning -> execution planning -> source-data reconstruction baseline -> G2.
Stops at the next real human gate.
"""

import json
import os


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def _read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def continue_case_after_mapping_hotfix(orch, spec, paper_res, repo_root, analysis_dir,
                                       figure_id="", panel_id="", caption_text=""):
    """Run mapping_attempt_002 and continue to the next human gate."""
    from .figure_mapping_v2_flow import run_figure_mapping_v2
    case_dir = orch.state.case_dir

    # ensure we are at code_mapping_in_progress (legal return from G1)
    phase = orch.state.get_phase()
    if phase == "pending_author_code_and_input_review":
        from .router import apply_transition
        apply_transition(orch.state, "code_mapping_in_progress", human_confirmed=True)

    result = run_figure_mapping_v2(orch, spec, paper_res, repo_root, analysis_dir,
                                   figure_id=figure_id, panel_id=panel_id,
                                   attempt_id="mapping_attempt_002",
                                   caption_text=caption_text)
    mapping = result.get("mapping", {})
    steps = [{"kind": "mapping_attempt_002", "status": result.get("status"),
              "strategy": mapping.get("reproduction_strategy"),
              "mapping_level": mapping.get("mapping_level")}]

    if result.get("gate") == "G1" or not result.get("ok"):
        orch.state.set_phase("pending_author_code_and_input_review")
        return {"bootstrapped": True, "steps": steps,
                "phase": "pending_author_code_and_input_review", "gate": "G1",
                "stopped_at": "human_gate", "execution_mode": "REAL",
                "reason": result.get("reason", "mapping G1"),
                "mapping": mapping}

    # mapping sufficient -> code_mapping_complete
    orch.state.set_phase("code_mapping_complete")

    # ---- input resolution against the real repo + source data ----
    from .skills import InputResolutionSkill
    orch.state.set_phase("input_resolution_in_progress")
    ir_skill = InputResolutionSkill()
    ir_result = ir_skill.run(orch.state, {})
    steps.append({"kind": "input_resolution_attempted", "phase": "input_resolution_in_progress",
                  "status": ir_result.status, "target": ir_result.target})
    if ir_result.status == "blocked":
        orch.state.set_phase("blocked")
        orch.state.update("lifecycle.blocked", True)
        return {"bootstrapped": True, "steps": steps, "phase": "blocked", "gate": None,
                "stopped_at": "blocked", "execution_mode": "REAL",
                "reason": ir_result.reason, "evidence_needed": ir_result.evidence_needed}
    if ir_result.target == "pending_author_code_and_input_review":
        orch.state.set_phase("pending_author_code_and_input_review")
        return {"bootstrapped": True, "steps": steps,
                "phase": "pending_author_code_and_input_review", "gate": "G1",
                "stopped_at": "human_gate", "execution_mode": "REAL",
                "reason": "input resolution ambiguous / needs clarification",
                "ambiguities": _read_json(os.path.join(analysis_dir,
                                                       "input_resolution_report.json"))
                .get("ambiguities", [])}
    orch.state.set_phase("input_verified")

    # ---- environment + execution planning (metadata-level, no install) ----
    from .real_environment import EnvironmentPlanner, ExecutionPlanner
    env_plan = EnvironmentPlanner(repo_root, spec.get("preferred_language", "AUTO")).plan()
    _write_json(os.path.join(analysis_dir, "environment_plan.json"), env_plan)
    steps.append({"kind": "env_planned", "phase": "input_verified",
                  "language": env_plan.get("language")})

    code_map = _read_json(os.path.join(analysis_dir, "figure_code_map.json"))
    exe_plan = ExecutionPlanner(repo_root, env_plan.get("language", "UNKNOWN"),
                                code_map=code_map).plan()
    _write_json(os.path.join(analysis_dir, "author_execution_plan.json"), exe_plan)
    steps.append({"kind": "execution_planned", "phase": "input_verified",
                  "command_safe": exe_plan.get("command_safe")})

    # ---- source-data reconstruction plan (since strategy is source-data based) ----
    source_data_path = result.get("source_data_path", "")
    source_data_map = result.get("source_data_map", {})
    consistency = result.get("consistency", {})
    from .reconstruction_plan import build_reconstruction_plan
    recon_plan = build_reconstruction_plan(caption_text, source_data_map, panel_id,
                                           consistency)
    _write_json(os.path.join(analysis_dir, "source_data_reconstruction_plan.json"),
                recon_plan)
    steps.append({"kind": "reconstruction_planned",
                  "strategy": recon_plan.get("strategy"),
                  "unresolved": recon_plan.get("unresolved_items", [])})

    if not recon_plan.get("x_column") or not recon_plan.get("y_column") or \
            recon_plan.get("unresolved_items"):
        orch.state.set_phase("pending_author_code_and_input_review")
        return {"bootstrapped": True, "steps": steps,
                "phase": "pending_author_code_and_input_review", "gate": "G1",
                "stopped_at": "human_gate", "execution_mode": "REAL",
                "reason": "source-data reconstruction plan unresolved; G1",
                "reconstruction_plan": recon_plan}

    # ---- source-data reconstruction baseline (REAL, deterministic, no author code) ----
    orch.state.set_phase("baseline_running")
    from .reconstruction_baseline import SourceDataReconstructionBaseline
    baseline_dir = os.path.join(case_dir, "baseline")
    renderer = SourceDataReconstructionBaseline(source_data_path, recon_plan,
                                                out_dir=baseline_dir)
    baseline_report = renderer.render()
    _write_json(os.path.join(analysis_dir, "real_baseline_report.json"), baseline_report)
    steps.append({"kind": "baseline_executed", "phase": "baseline_running",
                  "status": baseline_report.get("status"),
                  "baseline_origin": baseline_report.get("baseline_origin")})

    if baseline_report.get("status") != "rendered":
        orch.state.set_phase("baseline_failed")
        return {"bootstrapped": True, "steps": steps, "phase": "baseline_failed",
                "gate": None, "stopped_at": "skill_failed", "execution_mode": "REAL",
                "reason": baseline_report.get("reason") or baseline_report.get("validation_error")}

    orch.state.update("baseline.status", "rendered",
                      evidence_path="analysis/real_baseline_report.json")
    orch.state.update("baseline.output_path", baseline_report.get("output_path", ""),
                      evidence_path="analysis/real_baseline_report.json")
    orch.state.update("baseline.baseline_origin",
                      baseline_report.get("baseline_origin", ""),
                      evidence_path="analysis/real_baseline_report.json")
    orch.state.update("baseline.exact_author_figure_code",
                      baseline_report.get("exact_author_figure_code", False),
                      evidence_path="analysis/real_baseline_report.json")
    orch.state.set_phase("baseline_rendered")
    orch.state.set_phase("pending_human_baseline_review")
    return {
        "bootstrapped": True, "steps": steps,
        "phase": "pending_human_baseline_review", "gate": "G2",
        "stopped_at": "human_gate", "execution_mode": "REAL",
        "mapping": mapping,
        "baseline_report": baseline_report,
        "reconstruction_plan": recon_plan,
        "baseline_origin": baseline_report.get("baseline_origin"),
        "exact_author_figure_code": baseline_report.get("exact_author_figure_code", False),
    }
