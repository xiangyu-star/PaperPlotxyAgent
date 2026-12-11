"""REAL-mode start_case pipeline.

bootstrap -> paper resolution -> repository discovery -> repository acquisition
-> figure code mapping -> data-source discovery -> input resolution ->
environment planning -> preflight -> real baseline execution -> artifact
validation -> G2. Genuine ambiguity stops at G1. No synthetic fallback.

The current validation paper (Nature Figure 4c) is NOT used to implement or
test this pipeline. No validation-case repo answer is hard-coded.
"""

import json
import os

from .execution_modes import validate_mode, guard_real_no_synthetic


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def _read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def run_real_pipeline(orch, spec):
    """Orchestrate REAL mode. Returns a result dict with phase/gate/stopped_at."""
    case_dir = orch.state.case_dir
    analysis_dir = os.path.join(case_dir, "analysis")
    os.makedirs(analysis_dir, exist_ok=True)
    steps = []
    from .constants import HUMAN_GATES as _GATES

    # ---- 0. resolve original figure (local path OR auto-acquire from paper link) ----
    fig_path = spec.get("original_figure_path") or ""
    from .original_figure import validate_original_figure
    fig_check = validate_original_figure(fig_path)
    if fig_check["status"] in ("MISSING_REQUIRED_USER_INPUT", "NOT_FOUND",
                               "NOT_READABLE", "INVALID_IMAGE"):
        # REAL mode must not block purely for a missing original_figure_path when
        # the user supplied a paper figure page: auto-acquire figure_ref.
        paper_url = spec.get("paper_url", "") or ""
        if paper_url:
            from .figure_reference import acquire_figure_reference
            fig_ref = acquire_figure_reference(
                paper_url,
                figure_id=spec.get("figure_id", ""),
                panel_id=spec.get("panel_id", ""),
                case_dir=case_dir,
                evidence_dir=os.path.join(case_dir, "discovery"))
            if fig_ref.get("acquired"):
                fig_path = fig_ref["original_figure"]["path"]
                fig_check = validate_original_figure(fig_path)
                fig_check["reference_scope"] = "FULL_FIGURE"
                fig_check["acquired_from_paper_page"] = True
                fig_check["figure_ref"] = {
                    "original": fig_ref["original_figure"],
                    "panel": fig_ref.get("panel_reference"),
                    "provenance": os.path.join(case_dir, "discovery",
                                               "figure_ref_provenance.json"),
                }
                steps.append({"kind": "figure_ref_acquired", "phase": "intake_complete",
                              "reason": "original_figure_path absent; auto-acquired "
                                        "from paper figure page",
                              "figure_ref": fig_ref})
            else:
                steps.append({"kind": "blocked", "phase": "intake_complete",
                              "reason": fig_ref.get("reason")
                                        or "no original figure available",
                              "figure_validation": fig_check,
                              "figure_ref": fig_ref})
                return {"bootstrapped": True, "steps": steps,
                        "phase": "intake_complete", "gate": None,
                        "stopped_at": "blocked", "execution_mode": "REAL",
                        "reason": fig_ref.get("reason") or fig_check["reason"],
                        "figure_validation": fig_check,
                        "figure_ref": fig_ref}
        else:
            steps.append({"kind": "blocked", "phase": "intake_complete",
                          "reason": fig_check["reason"], "figure_validation": fig_check})
            return {"bootstrapped": True, "steps": steps,
                    "phase": "intake_complete", "gate": None,
                    "stopped_at": "blocked", "execution_mode": "REAL",
                    "reason": fig_check["reason"], "figure_validation": fig_check}
    # record figure validation evidence
    _write_json(os.path.join(case_dir, "input", "original_figure_validation.json"), fig_check)

    # ---- 1. bootstrap ----
    if not orch.state.exists():
        boot = orch.bootstrap({
            "paper_url": spec.get("paper_url", ""),
            "figure_id": spec.get("figure_id", ""),
            "panel_id": spec.get("panel_id", ""),
            "case_metadata": {
                "case_name": spec.get("case_name") or "real_case",
                "job_id": spec.get("job_id") or "job_" + os.path.basename(
                    os.path.normpath(case_dir)),
                "package_name": spec.get("package_name") or "paperplotxy_pkg",
                "paper": {"url": spec.get("paper_url", "")},
                "figure": {"figure_id": spec.get("figure_id", ""),
                           "panel": spec.get("panel_id", "")},
                "original_figure": {"path": fig_path,
                                    "sha256": fig_check.get("sha256", "")},
            },
        })
        if boot.get("kind") != "bootstrapped":
            return {"bootstrapped": False, "reason": boot.get("reason", "bootstrap failed")}
        steps.append({"kind": "bootstrapped", "phase": "initialized"})
        orch.state.update("original_figure.path", fig_path, evidence_path="status.json")
        orch.state.update("original_figure.sha256", fig_check.get("sha256", ""),
                          evidence_path="status.json")
        orch.state.update("original_figure.validation", fig_check,
                          evidence_path="input/original_figure_validation.json")
        orch.state.update("execution.mode", "REAL", evidence_path="status.json")

    # ---- 2. paper resolution ----
    from .real_paper_resolver import RealPaperResolver
    resolver = RealPaperResolver()
    evidence_dir = os.path.join(case_dir, "discovery")
    paper_res = resolver.resolve(spec.get("paper_url", ""), evidence_dir=evidence_dir,
                                 max_bytes=2 * 1024 * 1024)
    _write_json(os.path.join(analysis_dir, "paper_resolution.json"), paper_res)
    steps.append({"kind": "paper_resolved", "phase": "intake_complete",
                  "status": paper_res.get("status")})
    if paper_res.get("status") in ("FETCH_FAILED", "NETWORK_DISABLED"):
        orch.state.set_phase("blocked")
        orch.state.update("lifecycle.blocked", True)
        return {"bootstrapped": True, "steps": steps, "phase": "blocked", "gate": None,
                "stopped_at": "blocked", "execution_mode": "REAL",
                "reason": "paper resolution failed: %s" % paper_res.get("unresolved_items")}

    # ---- 3. repository discovery ----
    from .repository import RepositoryDiscovery
    disc = RepositoryDiscovery()
    repo_candidates = disc.discover(paper_res, evidence_dir=evidence_dir)
    _write_json(os.path.join(analysis_dir, "repository_discovery.json"), repo_candidates)
    steps.append({"kind": "repo_discovered", "phase": "intake_complete",
                  "candidate_count": repo_candidates.get("candidate_count", 0)})
    if not repo_candidates.get("candidates"):
        orch.state.set_phase("blocked")
        orch.state.update("lifecycle.blocked", True)
        return {"bootstrapped": True, "steps": steps, "phase": "blocked", "gate": None,
                "stopped_at": "blocked", "execution_mode": "REAL",
                "reason": "no repository candidates discovered"}
    if repo_candidates.get("ambiguous"):
        orch.state.set_phase("pending_author_code_and_input_review")
        return {"bootstrapped": True, "steps": steps,
                "phase": "pending_author_code_and_input_review", "gate": "G1",
                "stopped_at": "human_gate", "execution_mode": "REAL",
                "reason": "multiple strong repository candidates; G1 required",
                "repository_candidates": repo_candidates.get("candidates")}

    # ---- 4. repository acquisition ----
    from .repository import RepositoryAcquisition
    from .real_network import RealNetworkFetcher
    acq = RepositoryAcquisition(fetcher=RealNetworkFetcher(), allow_archive_fallback=True)
    source_dir = os.path.join(case_dir, "source")
    # if user supplied a local repo, use it (REAL: must be real, not fixture substitution;
    # a provided real local author repo is acceptable input; synthetic fixtures are not)
    repo_target = spec.get("known_repository_url") or ""
    if not repo_target and spec.get("repo_path"):
        if os.path.isdir(spec["repo_path"]) and not os.path.isfile(
                os.path.join(spec["repo_path"], "MOCK_RENDERED.txt")):
            repo_target = spec["repo_path"]
        else:
            return {"bootstrapped": True, "steps": steps, "phase": "blocked", "gate": None,
                    "stopped_at": "blocked", "execution_mode": "REAL",
                    "reason": "REAL mode rejects synthetic/fixture repo substitution"}
    if not repo_target:
        repo_target = repo_candidates["candidates"][0]["url"]
    acq_result = acq.acquire(repo_target, case_dir, source_dir, evidence_dir=evidence_dir)
    _write_json(os.path.join(analysis_dir, "repository_acquisition.json"),
                {"result": "ok" if acq_result.get("ok") else "failed",
                 "evidence": acq_result.get("evidence", {}),
                 "error": acq_result.get("error", "")})
    if not acq_result.get("ok"):
        orch.state.set_phase("blocked")
        orch.state.update("lifecycle.blocked", True)
        return {"bootstrapped": True, "steps": steps, "phase": "blocked", "gate": None,
                "stopped_at": "blocked", "execution_mode": "REAL",
                "reason": "repository acquisition failed: %s" % acq_result.get("error")}
    repo_root = acq_result["path"]

    # ---- 5. figure code mapping on the REAL repo ----
    orch.state.update("code_mapping.repo_path", repo_root, evidence_path="status.json")
    orch.state.update("code_mapping.commit",
                      acq_result.get("evidence", {}).get("HEAD_commit", ""),
                      evidence_path="status.json")
    orch.state.set_phase("code_mapping_in_progress")
    from .figure_mapping_v2_flow import run_figure_mapping_v2
    map_result = run_figure_mapping_v2(orch, spec, paper_res, repo_root, analysis_dir,
                                       figure_id=spec.get("figure_id", ""),
                                       panel_id=spec.get("panel_id", ""),
                                       attempt_id="mapping_attempt_001")
    steps.append({"kind": "mapping_attempted", "phase": "code_mapping_in_progress",
                  "status": map_result.get("status"), "gate": map_result.get("gate"),
                  "strategy": map_result.get("strategy")})
    if map_result.get("gate") == "G1":
        orch.state.set_phase("pending_author_code_and_input_review")
        return {"bootstrapped": True, "steps": steps,
                "phase": "pending_author_code_and_input_review", "gate": "G1",
                "stopped_at": "human_gate", "execution_mode": "REAL",
                "reason": map_result.get("reason", "mapping G1"),
                "mapping": map_result}
    if not map_result.get("ok"):
        orch.state.set_phase("blocked")
        orch.state.update("lifecycle.blocked", True)
        return {"bootstrapped": True, "steps": steps, "phase": "blocked", "gate": None,
                "stopped_at": "blocked", "execution_mode": "REAL",
                "reason": map_result.get("reason", "mapping blocked")}
    orch.state.set_phase("code_mapping_complete")

    # ---- 6. data-source discovery ----
    from .data_source_discovery import RealDataSourceDiscovery
    code_map = _read_json(os.path.join(analysis_dir, "figure_code_map.json"))
    dsd = RealDataSourceDiscovery(paper_resolution=paper_res, code_map=code_map,
                                  case_dir=case_dir)
    dsm = dsd.write_report(os.path.join(analysis_dir, "real_data_source_manifest.json"))
    steps.append({"kind": "data_sources_discovered", "phase": "code_mapping_complete",
                  "source_count": len(dsm.get("sources", []))})

    # ---- 7. input resolution on the REAL repo + REAL local files ----
    orch.state.set_phase("input_resolution_in_progress")
    from .skills import InputResolutionSkill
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

    # ---- 8. environment planning ----
    from .real_environment import EnvironmentPlanner
    env_plan = EnvironmentPlanner(repo_root, spec.get("preferred_language", "AUTO")).plan()
    _write_json(os.path.join(analysis_dir, "environment_plan.json"), env_plan)
    steps.append({"kind": "env_planned", "phase": "input_verified",
                  "language": env_plan.get("language")})

    # ---- 9. execution planning ----
    from .real_environment import ExecutionPlanner
    exe_plan = ExecutionPlanner(repo_root, env_plan.get("language", "UNKNOWN"),
                                code_map=code_map).plan()
    _write_json(os.path.join(analysis_dir, "author_execution_plan.json"), exe_plan)
    steps.append({"kind": "execution_planned", "phase": "input_verified",
                  "command_safe": exe_plan.get("command_safe")})
    if not exe_plan.get("command_safe"):
        orch.state.set_phase("pending_author_code_and_input_review")
        return {"bootstrapped": True, "steps": steps,
                "phase": "pending_author_code_and_input_review", "gate": "G1",
                "stopped_at": "human_gate", "execution_mode": "REAL",
                "reason": "safe execution command not determinable; G1",
                "unresolved_items": exe_plan.get("unresolved_items", [])}

    # ---- 10. preflight + real baseline execution ----
    orch.state.set_phase("baseline_running")
    from .real_baseline import RealBaselineExecutor
    input_hashes = _real_input_hashes(case_dir, analysis_dir)
    executor = RealBaselineExecutor(work_dir=repo_root)
    baseline_report = executor.execute(
        exe_plan, input_hashes=input_hashes,
        env_snapshot={"language": env_plan.get("language"), "isolated": True},
        evidence_dir=os.path.join(case_dir, "baseline"))
    _write_json(os.path.join(analysis_dir, "real_baseline_report.json"), baseline_report)
    steps.append({"kind": "baseline_executed", "phase": "baseline_running",
                  "status": baseline_report.get("status"),
                  "exit_code": baseline_report.get("exit_code")})

    if baseline_report.get("status") != "rendered":
        orch.state.set_phase("baseline_failed")
        return {"bootstrapped": True, "steps": steps, "phase": "baseline_failed",
                "gate": None, "stopped_at": "skill_failed", "execution_mode": "REAL",
                "reason": baseline_report.get("validation_error")
                or baseline_report.get("root_cause")}

    # ---- 11. artifact validation -> G2 ----
    orch.state.update("baseline.status", "rendered", evidence_path="analysis/real_baseline_report.json")
    orch.state.update("baseline.output_path", baseline_report["output_artifacts"][0]["path"]
                      if baseline_report.get("output_artifacts") else "",
                      evidence_path="analysis/real_baseline_report.json")
    orch.state.set_phase("baseline_rendered")
    orch.state.set_phase("pending_human_baseline_review")
    st = orch.state.read()
    return {"bootstrapped": True, "steps": steps,
            "phase": "pending_human_baseline_review", "gate": "G2",
            "stopped_at": "human_gate", "execution_mode": "REAL",
            "baseline_report": baseline_report}


def _real_input_hashes(case_dir, analysis_dir):
    hashes = {}
    report_path = os.path.join(analysis_dir, "input_resolution_report.json")
    if os.path.isfile(report_path):
        report = _read_json(report_path)
        for rec in report.get("inputs") or []:
            if rec.get("sha256") and rec.get("logical_name"):
                hashes[rec["logical_name"]] = rec["sha256"]
    return hashes
