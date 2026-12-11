import json
import os

from .state import CaseState, StateError
from .router import next_action, apply_transition, parse_phase, allowed_next, TransitionError
from .skills import get_skill, SkillResult
from .constants import MAPPING_AUTO_CONTINUE_LEVELS, MAPPING_CONFIDENCE_THRESHOLD


def _now_orchestrator():
    import datetime
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


SKILL_FOR = {
    ("code_mapping_in_progress", "code_mapping_complete"): "figure-code-mapping",
    ("code_mapping_in_progress", "code_mapping_failed"): "figure-code-mapping",
    ("code_mapping_in_progress", "blocked"): "figure-code-mapping",
    ("input_resolution_in_progress", "input_identified"): "figure-input-resolution",
    ("input_resolution_in_progress", "pending_author_code_and_input_review"): "figure-input-resolution",
    ("baseline_rendered", "pending_human_baseline_review"): "human-visual-review-handoff",
    ("baseline_running", "baseline_rendered"): "author-baseline-runner",
    ("baseline_running", "baseline_failed"): "author-baseline-runner",
    ("rendering_refinement", "pending_human_rendering_review"): "rendering-refinement",
    ("package_building", "package_built"): "golden-package-construction",
    ("rmd_html_rendering", "package_rendered"): "rmd-html-normalization",
    ("package_rendered", "pending_human_release_review"): "release-validation",
    ("package_validated", "pending_human_release_review"): "release-validation",
}

PURE_STATE_TRANSITIONS = {
    ("initialized", "intake_complete"),
    ("intake_complete", "code_mapping_in_progress"),
    ("code_mapping_complete", "input_resolution_in_progress"),
    ("input_verified", "environment_setup_in_progress"),
    ("environment_setup_in_progress", "environment_ready"),
    ("environment_ready", "workload_preflight_complete"),
    ("workload_preflight_complete", "baseline_running"),
    ("visual_approved", "package_building"),
    ("package_built", "rmd_html_rendering"),
}

HUMAN_GATE_KINDS = ("human_gate", "paused", "blocked", "terminal", "failed", "stalled",
                    "blocked_pending", "input_blocked")

MODES = ("NORMAL", "MOCK", "READ_ONLY_REPLAY", "REAL")


class ReplayError(Exception):
    pass


BLOCKED_FALLBACK = {"baseline_running": "baseline_failed"}


class Orchestrator:
    def __init__(self, case_dir, skill_factory=get_skill, mode="MOCK"):
        if mode not in MODES:
            raise ValueError("unknown mode: %s (allowed %s)" % (mode, MODES))
        self.mode = mode
        self.state = CaseState(case_dir)
        self.skill_factory = skill_factory

    def _guard_write(self):
        if self.mode == "READ_ONLY_REPLAY":
            raise ReplayError(
                "READ_ONLY_REPLAY cannot mutate case state or run skills; "
                "use ReplayAnalyzer for read-only analysis")

    def _build_params(self, status, skill_name):
        if skill_name == "figure-code-mapping":
            paper = status.get("paper") or {}
            figure = status.get("figure") or {}
            return {
                "paper_url": paper.get("url") or paper.get("doi") or "",
                "figure_id": figure.get("figure_id") or "",
                "panel_id": figure.get("panel") or "",
            }
        if skill_name == "human-visual-review-handoff":
            baseline = status.get("baseline") or {}
            figure = status.get("figure") or {}
            orig = status.get("original_figure") or {}
            return {
                "baseline_preview": baseline.get("output_path") or baseline.get("preview_path") or "",
                "original_figure": orig.get("path") or figure.get("figure_path")
                                   or figure.get("url") or "",
                "metadata": baseline.get("metadata") or {},
                "parameters": baseline.get("parameters") or {},
                "evidence": baseline.get("evidence") or [],
                "review_id": baseline.get("review_id") or "review_v001",
            }
        if skill_name == "author-baseline-runner":
            baseline = status.get("baseline") or {}
            return {
                "mock_command": baseline.get("mock_command"),
                "timeout_seconds": baseline.get("timeout_seconds"),
                "expected_peak_memory_bytes": baseline.get("expected_peak_memory_bytes"),
            }
        if skill_name == "rendering-refinement":
            human_review = status.get("human_review") or {}
            baseline = status.get("baseline") or {}
            return {
                "human_decision_record": {
                    "decision": human_review.get("decision"),
                    "human_confirmed": human_review.get("decision_human_confirmed", False),
                    "recorded_at": human_review.get("decision_recorded_at", ""),
                    "note": human_review.get("note", ""),
                },
                "explicit_feedback_items": human_review.get("feedback_items") or [],
                "current_parameter_manifest": baseline.get("parameters") or {},
                "protected_parameters": (baseline.get("protected_parameters") or [])
                                        + (human_review.get("protected_parameters") or []),
                "scientific_parameters": baseline.get("scientific_parameters") or [],
                "rendering_parameters": baseline.get("rendering_parameters") or [],
                "scientific_cache_manifest": baseline.get("scientific_cache") or {},
                "original_figure_path": (status.get("original_figure") or {}).get("path", ""),
                "baseline_figure_path": baseline.get("output_path")
                                        or baseline.get("preview_path") or "",
                "evidence_paths": baseline.get("evidence") or [],
                "iteration_id": human_review.get("rendering_iteration") or "iteration_001",
            }
        if skill_name == "golden-package-construction":
            identity = status.get("case_identity") or {}
            pkg = status.get("package") or {}
            return {
                "package_name": pkg.get("name") or identity.get("package_name") or "",
                "package_language": pkg.get("language") or "R",
                "package_version": pkg.get("version") or "1.0.0",
                "source_case_path": self.state.case_dir,
                "approved_figure_manifest": pkg.get("approved_figure_manifest") or [],
                "source_code_manifest": pkg.get("source_code_manifest") or [],
                "example_input_manifest": pkg.get("example_input_manifest") or [],
                "example_output_manifest": pkg.get("example_output_manifest") or [],
                "documentation_manifest": pkg.get("documentation_manifest") or [],
                "environment_manifest": pkg.get("environment_manifest") or [],
                "provenance_manifest": pkg.get("provenance_manifest") or [],
                "backend_contract_path": pkg.get("backend_contract_path") or "",
                "figure_ref_manifest": pkg.get("figure_ref_manifest") or [],
                "required_structure_profile": pkg.get("required_structure_profile") or {},
                "excluded_items": pkg.get("excluded_items") or [],
                "output_staging_root": pkg.get("staging_root") or "",
            }
        if skill_name == "rmd-html-normalization":
            pkg = status.get("package") or {}
            return {
                "package_staging_path": pkg.get("staging_path") or pkg.get("path") or "",
                "cn_rmd_path": pkg.get("cn_rmd") or "",
                "en_rmd_path": pkg.get("en_rmd") or "",
                "existing_html_paths": pkg.get("existing_html") or [],
                "main_entry_path": pkg.get("main_entry") or "main.R",
                "plotting_implementation_path": pkg.get("plot_impl") or "plot.R",
                "backend_contract_path": pkg.get("backend_contract_path") or "backend_contract.json",
                "parameter_manifest": pkg.get("parameter_manifest") or {},
                "input_output_manifest": pkg.get("input_output_manifest") or {},
                "figure_manifest": pkg.get("figure_manifest") or [],
                "language_pair_policy": pkg.get("language_pair_policy") or "bilingual",
                "render_policy": pkg.get("render_policy") or "no_render",
            }
        if skill_name == "release-validation":
            pkg = status.get("package") or {}
            human_review = status.get("human_review") or {}
            return {
                "package_staging_path": pkg.get("staging_path") or pkg.get("path") or "",
                "package_language": pkg.get("language") or "R",
                "package_manifest": pkg.get("package_manifest") or {},
                "required_structure_profile": pkg.get("required_structure_profile") or {},
                "approved_figure_manifest": pkg.get("approved_figure_manifest") or [],
                "source_code_manifest": pkg.get("source_code_manifest") or [],
                "example_input_manifest": pkg.get("example_input_manifest") or [],
                "example_output_manifest": pkg.get("example_output_manifest") or [],
                "documentation_manifest": pkg.get("documentation_manifest") or [],
                "environment_manifest": pkg.get("environment_manifest") or [],
                "provenance_manifest": pkg.get("provenance_manifest") or [],
                "backend_contract_path": pkg.get("backend_contract_path") or "backend_contract.json",
                "rmd_html_reports": pkg.get("rmd_html_reports") or {},
                "path_portability_report": pkg.get("path_portability_report") or {},
                "human_visual_approval_record": {
                    "decision": human_review.get("decision"),
                    "human_confirmed": human_review.get("decision_human_confirmed", False),
                    "recorded_at": human_review.get("decision_recorded_at", ""),
                },
                "validation_policy": pkg.get("validation_policy") or {"require_html": False},
                "release_candidate_id": pkg.get("release_candidate_id") or "rc_001",
            }
        return {}

    def tick(self):
        self._guard_write()
        status = self.state.read()
        action = next_action(status)
        kind = action["kind"]
        phase = action["phase"]

        if kind in HUMAN_GATE_KINDS:
            return action

        to = action["to"]

        if phase == "code_mapping_complete" and to == "input_resolution_in_progress":
            route = self._mapping_route(status)
            if route == "g1":
                apply_transition(self.state, "pending_author_code_and_input_review")
                return {
                    "kind": "human_gate",
                    "gate": "G1",
                    "phase": "pending_author_code_and_input_review",
                    "options": allowed_next("pending_author_code_and_input_review"),
                    "note": "mapping quality below threshold; awaiting human code/input review",
                }

        if phase == "input_identified" and to == "input_obtained":
            return self._advance_input_identified(status)
        if phase == "input_obtained" and to == "input_verified":
            return self._advance_input_obtained(status)

        key = (phase, to)
        skill_name = SKILL_FOR.get(key)
        if skill_name is None:
            if key in PURE_STATE_TRANSITIONS:
                self.state.set_phase(to)
                return {"kind": "state_only", "from": phase, "to": to}
            return {"kind": "skill_not_implemented", "phase": phase, "to": to}

        skill = self.skill_factory(skill_name)
        params = self._build_params(status, skill_name)
        result = skill.run(self.state, params)

        if result.status == "blocked":
            blocked_phase = self._handle_blocked(result, phase)
            return {
                "kind": "blocked",
                "phase": blocked_phase,
                "reason": result.reason,
                "evidence_needed": result.evidence_needed,
                "from_phase": phase,
            }

        if result.status == "partial":
            return {
                "kind": "skill_partial",
                "phase": phase,
                "skill": skill_name,
                "reason": result.reason,
                "evidence_needed": result.evidence_needed,
                "mapping": result.mapping,
                "evidence_paths": result.evidence_paths,
                "note": "partial result; state NOT advanced; awaiting human decision on missing items",
            }

        if result.status == "failed":
            evidence = result.evidence_paths[0] if result.evidence_paths else None
            to = result.target or "code_mapping_failed"
            apply_transition(self.state, to, evidence_path=evidence)
            return {
                "kind": "skill_failed",
                "skill": skill_name,
                "to": to,
                "reason": result.reason,
            }

        if result.status == "ok":
            target = result.target or to
            evidence = result.evidence_paths[0] if result.evidence_paths else None
            if target == "pending_author_code_and_input_review":
                apply_transition(self.state, target, evidence_path=evidence)
                return {
                    "kind": "human_gate",
                    "gate": "G1",
                    "phase": target,
                    "options": allowed_next(target),
                    "note": "input classification uncertain; awaiting human code/input review",
                }
            if target == "pending_human_baseline_review":
                apply_transition(self.state, target, evidence_path=evidence)
                return {
                    "kind": "human_gate",
                    "gate": "G2",
                    "phase": target,
                    "options": allowed_next(target),
                    "note": "baseline rendered; awaiting human visual review",
                }
            apply_transition(self.state, target, evidence_path=evidence)
            if result.mapping and skill_name == "figure-code-mapping":
                for field, val in result.mapping.items():
                    self.state.update("code_mapping.%s" % field, val, evidence_path=evidence)
            return {
                "kind": "skill_ok",
                "skill": skill_name,
                "to": target,
                "mapping": result.mapping,
                "evidence_paths": result.evidence_paths,
            }

        return {"kind": "stalled", "phase": phase, "note": "skill returned unknown status"}

    def _mapping_route(self, status):
        cm = status.get("code_mapping") or {}
        level = cm.get("mapping_level")
        confidence = cm.get("confidence", 0.0)
        if level not in MAPPING_AUTO_CONTINUE_LEVELS:
            return "g1"
        if isinstance(confidence, (int, float)) and confidence < MAPPING_CONFIDENCE_THRESHOLD:
            return "g1"
        return "continue"

    def _advance_input_identified(self, status):
        inp = status.get("input") or {}
        if inp.get("obtained_status"):
            self.state.set_phase("input_obtained")
            return {"kind": "state_only", "from": "input_identified", "to": "input_obtained"}
        if not inp.get("identified_status"):
            self.state.set_phase("input_blocked")
            return {"kind": "state_only", "from": "input_identified", "to": "input_blocked"}
        return {"kind": "stalled", "phase": "input_identified",
                "note": "input identified but not obtained"}

    def _advance_input_obtained(self, status):
        inp = status.get("input") or {}
        if inp.get("verified_status"):
            self.state.set_phase("input_verified")
            return {"kind": "state_only", "from": "input_obtained", "to": "input_verified"}
        apply_transition(self.state, "blocked")
        self.state.update("lifecycle.blocked", True)
        self.state.update("blockers", {
            "reason": "input verification failed (structural check)",
            "evidence_needed": ["input_object_audit", "structural check"],
        })
        self.state.record_event("blocked", {"reason": "input verification failed"})
        return {"kind": "blocked", "phase": "blocked", "reason": "input verification failed"}

    def _handle_blocked(self, result, phase_before):
        try:
            apply_transition(self.state, "blocked")
            self.state.update("lifecycle.blocked", True)
            blocked_phase = "blocked"
        except TransitionError:
            fallback = BLOCKED_FALLBACK.get(phase_before)
            if fallback:
                apply_transition(self.state, fallback)
                blocked_phase = fallback
            else:
                blocked_phase = phase_before
        self.state.update("blockers", {
            "reason": result.reason,
            "evidence_needed": result.evidence_needed,
            "from_phase": phase_before,
        })
        self.state.record_event(
            "blocked",
            {"reason": result.reason, "evidence_needed": result.evidence_needed,
             "from_phase": phase_before},
        )
        return blocked_phase

    def unblock(self, evidence_path=None):
        self._guard_write()
        status, from_phase = self.state.unblock(evidence_path=evidence_path)
        return {"kind": "unblocked", "to": from_phase}

    def submit_visual_review(self, decision, note="", human_confirmed=True, feedback_items=None):
        self._guard_write()
        skill = self.skill_factory("human-visual-review-handoff")
        result = skill.submit_decision(self.state, decision, note=note,
                                       human_confirmed=human_confirmed,
                                       feedback_items=feedback_items)
        if result.status == "ok":
            return {"kind": "review_decision", "decision": decision, "to": result.target,
                    "phase": result.target, "mapping": result.mapping}
        return {"kind": "review_failed", "status": result.status, "reason": result.reason,
                "evidence_needed": result.evidence_needed}

    def bootstrap(self, params):
        self._guard_write()
        skill = self.skill_factory("case-bootstrap")
        result = skill.run(self.state, params)
        if result.status == "ok":
            return {
                "kind": "bootstrapped",
                "phase": result.target,
                "mapping": result.mapping,
                "evidence_paths": result.evidence_paths,
            }
        return {
            "kind": "bootstrap_failed",
            "status": result.status,
            "reason": result.reason,
            "evidence_needed": result.evidence_needed,
        }

    def submit_release_review(self, decision, note="", human_confirmed=True, actor="user"):
        self._guard_write()
        decision = (decision or "").strip()
        status = self.state.read()
        if status["current"]["workflow_phase"] != "pending_human_release_review":
            return {"kind": "release_review_failed", "reason": "not at G4 release review",
                    "evidence_needed": ["pending_human_release_review"]}
        if decision not in allowed_next("pending_human_release_review"):
            return {"kind": "release_review_failed", "reason": "unknown release decision",
                    "evidence_needed": ["release_ready", "rendering_refinement", "package_building"]}
        evidence = (status.get("release") or {}).get("validation_dir") or ""
        if not evidence:
            return {"kind": "release_review_failed",
                    "reason": "release-validation evidence required before G4 decision",
                    "evidence_needed": ["release.validation_dir"]}
        if decision == "release_ready":
            self.state.update("release.release_ready", True, evidence_path=evidence)
            self.state.update("release.release_approved_by", actor, evidence_path=evidence)
        self.state.update("human_review.decision_human_confirmed", bool(human_confirmed),
                          evidence_path=evidence)
        self.state.update("human_review.decision_recorded_at", _now_orchestrator(),
                          evidence_path=evidence)
        self.state.record_event("release_review_decision",
                                {"decision": decision, "actor": actor, "note": note},
                                evidence_path=evidence)
        try:
            apply_transition(self.state, decision, human_confirmed=human_confirmed,
                             evidence_path=evidence)
        except TransitionError as e:
            return {"kind": "release_review_failed", "reason": "transition rejected: %s" % e,
                    "evidence_needed": ["human_confirmed=True", "release.validation_dir"]}
        return {"kind": "release_decision", "decision": decision, "to": decision}

    def finalize_completion(self, final_audit_evidence, audit_summary=None):
        self._guard_write()
        status = self.state.read()
        if status["current"]["workflow_phase"] != "release_ready":
            return {"kind": "finalize_failed",
                    "reason": "completed requires release_ready first",
                    "evidence_needed": ["release_ready"]}
        if not status.get("release", {}).get("release_ready"):
            return {"kind": "finalize_failed", "reason": "release_ready not confirmed",
                    "evidence_needed": ["release.release_ready=true"]}
        audit_path = os.path.join(self.state.case_dir, "release",
                                  "final_audit_%s.json" % _now_orchestrator().replace(":", ""))
        os.makedirs(os.path.dirname(audit_path), exist_ok=True)
        audit = {
            "final_audit_at": _now_orchestrator(),
            "evidence": final_audit_evidence,
            "summary": audit_summary or {},
            "release_candidate": (status.get("release") or {}).get("release_candidate_id", ""),
            "candidate_hash": (status.get("release") or {}).get("candidate_hash", ""),
        }
        with open(audit_path, "w", encoding="utf-8") as f:
            json.dump(audit, f, ensure_ascii=False, indent=2)
        rel_audit = os.path.relpath(audit_path, self.state.case_dir)
        self.state.update("release.final_audit_path", rel_audit, evidence_path=rel_audit)
        self.state.record_event("final_audit", {"audit_path": rel_audit},
                                evidence_path=rel_audit)
        apply_transition(self.state, "completed", evidence_path=rel_audit)
        return {"kind": "completed", "phase": "completed", "audit_path": rel_audit}

    def pause_case(self, params):
        self._guard_write()
        skill = self.skill_factory("pause-resume-archive")
        result = skill.pause(self.state, params)
        if result.status == "ok":
            return {"kind": "paused", "phase": "paused", "mapping": result.mapping,
                    "evidence_paths": result.evidence_paths}
        return {"kind": "pause_failed", "status": result.status, "reason": result.reason,
                "evidence_needed": result.evidence_needed}

    def resume_case(self, resume_evidence=None):
        self._guard_write()
        skill = self.skill_factory("pause-resume-archive")
        result = skill.resume(self.state, resume_evidence=resume_evidence)
        return {"kind": "resume_result", "result": result}

    def run_until_stop(self, max_steps=50):
        steps = []
        for _ in range(max_steps):
            r = self.tick()
            steps.append(r)
            if r["kind"] not in ("auto", "state_only", "skill_ok"):
                break
        return steps

    def start_case(self, case_spec, max_steps=50):
        """Unified single-entry creation + auto-advance to the first human gate.

        case_spec: {
            "paper_url": str,
            "figure_id": str,
            "panel_id": str (optional),
            "original_figure_path": str (optional),
            "preferred_language": str (optional),
            "execution_mode": "MOCK"|"READ_ONLY_REPLAY"|"REAL" (optional, default MOCK),
            "case_name": str (optional),
            "job_id": str (optional),
            "package_name": str (optional),
            "repo_path": str (optional),  # local author repo (dev/training only; REAL disallows fixture substitution)
            "known_repository_url": str (optional),
            "notes": str (optional),
        }
        Returns {"bootstrapped": bool, "steps": [...], "phase": str, "gate": str|None,
                 "stopped_at": "human_gate"|"input_blocked"|"blocked"|..., "execution_mode": str}.
        """
        self._guard_write()
        spec = dict(case_spec or {})
        execution_mode = (spec.get("execution_mode") or "MOCK").upper()
        from .execution_modes import validate_mode
        execution_mode = validate_mode(execution_mode)

        missing = []
        if not spec.get("paper_url"):
            missing.append("paper_url")
        if not spec.get("figure_id"):
            missing.append("figure_id")
        if missing:
            return {"bootstrapped": False,
                    "reason": "missing required user input",
                    "evidence_needed": missing}

        if execution_mode == "REAL":
            return self._start_case_real(spec)

        if not self.state.exists():
            boot = self.bootstrap({
                "paper_url": spec.get("paper_url", ""),
                "figure_id": spec.get("figure_id", ""),
                "panel_id": spec.get("panel_id", ""),
                "case_metadata": {
                    "case_name": spec.get("case_name") or "pre2f_case",
                    "job_id": spec.get("job_id") or "job_" + os.path.basename(
                        os.path.normpath(self.state.case_dir)),
                    "package_name": spec.get("package_name") or "paperplotxy_pkg",
                    "paper": {"url": spec.get("paper_url", "")},
                    "figure": {"figure_id": spec.get("figure_id", ""),
                               "panel": spec.get("panel_id", "")},
                    "original_figure": {"path": spec.get("original_figure_path", "")},
                },
            })
            if boot.get("kind") != "bootstrapped":
                return {"bootstrapped": False, "reason": boot.get("reason", "bootstrap failed")}
            if spec.get("original_figure_path"):
                self.state.update("original_figure.path", spec.get("original_figure_path", ""),
                                  evidence_path="status.json")
            if spec.get("repo_path"):
                self.state.update("code_mapping.repo_path", spec.get("repo_path"),
                                  evidence_path="status.json")
            if spec.get("known_repository_url"):
                self.state.update("code_mapping.repo_url", spec.get("known_repository_url"),
                                  evidence_path="status.json")
            if spec.get("notes"):
                self.state.update("case_identity.notes", spec.get("notes"),
                                  evidence_path="status.json")

        steps = self.run_until_stop(max_steps=max_steps)
        st = self.state.read()
        phase = st["current"]["workflow_phase"]
        from .constants import HUMAN_GATES as _GATES
        return {
            "bootstrapped": True,
            "steps": steps,
            "phase": phase,
            "gate": _GATES.get(phase),
            "stopped_at": steps[-1]["kind"] if steps else "no_step",
            "paused": bool(st.get("lifecycle", {}).get("paused")),
            "completed": bool(st.get("lifecycle", {}).get("completed")),
            "execution_mode": execution_mode,
        }

    def _start_case_real(self, spec):
        """REAL mode pipeline: no synthetic fallback; stop at first human gate."""
        from .real_pipeline import run_real_pipeline
        return run_real_pipeline(self, spec)
