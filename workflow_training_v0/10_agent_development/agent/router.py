from .constants import (
    WORKFLOW_PHASES,
    HUMAN_GATES,
    TERMINAL_STATES,
    TRANSITIONS,
    AUTO_TRANSITIONS,
    HUMAN_TRANSITIONS,
    THRESHOLDS,
)


class TransitionError(Exception):
    pass


AUTO_TARGET = {
    "initialized": "intake_complete",
    "intake_complete": "code_mapping_in_progress",
    "code_mapping_in_progress": "code_mapping_complete",
    "code_mapping_complete": "input_resolution_in_progress",
    "input_resolution_in_progress": "input_identified",
    "input_identified": "input_obtained",
    "input_obtained": "input_verified",
    "input_verified": "environment_setup_in_progress",
    "environment_setup_in_progress": "environment_ready",
    "environment_ready": "workload_preflight_complete",
    "workload_preflight_complete": "baseline_running",
    "baseline_running": "baseline_rendered",
    "baseline_rendered": "pending_human_baseline_review",
    "rendering_refinement": "pending_human_rendering_review",
    "visual_approved": "package_building",
    "package_building": "package_built",
    "package_built": "rmd_html_rendering",
    "rmd_html_rendering": "package_rendered",
    "package_rendered": "pending_human_release_review",
    "package_validated": "pending_human_release_review",
    "release_ready": "completed",
}


def parse_phase(status):
    phase = status.get("current", {}).get("workflow_phase")
    if phase not in WORKFLOW_PHASES:
        raise TransitionError("unknown or missing workflow_phase: %r" % phase)
    return phase


def transition_type(from_phase, to_phase):
    if (from_phase, to_phase) in HUMAN_TRANSITIONS:
        return "human"
    if (from_phase, to_phase) in AUTO_TRANSITIONS:
        return "auto"
    return "illegal"


def allowed_next(phase):
    return list(TRANSITIONS.get(phase, []))


def can_transition(from_phase, to_phase):
    return transition_type(from_phase, to_phase) != "illegal"


def next_action(status):
    phase = parse_phase(status)
    lifecycle = status.get("lifecycle", {})

    if lifecycle.get("paused"):
        return {
            "kind": "paused",
            "phase": phase,
            "resume_gate": lifecycle.get("resume_gate") or phase,
            "note": "paused is a state; resume is an action that returns to resume_gate",
        }

    if phase in TERMINAL_STATES:
        return {"kind": "terminal", "phase": phase}

    if phase == "blocked":
        blockers = status.get("blockers") or {}
        return {
            "kind": "blocked",
            "phase": phase,
            "options": ["abandoned", "unblock"],
            "from_phase": blockers.get("from_phase", ""),
            "note": "await human decision: abandon, or unblock (action returns to from_phase)",
        }

    if phase == "input_blocked":
        return {
            "kind": "input_blocked",
            "phase": phase,
            "options": ["blocked", "abandoned"],
            "note": "nearest sufficient input unavailable; await human decision",
        }

    if phase in HUMAN_GATES:
        return {
            "kind": "human_gate",
            "phase": phase,
            "gate": HUMAN_GATES[phase],
            "options": allowed_next(phase),
            "note": "agent must stop and wait for user feedback; must not auto-advance",
        }

    if phase == "failed":
        retries = status.get("execution", {}).get("retry_count", 0)
        return {
            "kind": "failed",
            "phase": phase,
            "retry_count": retries,
            "retry_allowed": retries < THRESHOLDS["auto_retry_limit"],
            "options": allowed_next(phase),
            "note": "record root cause; auto-retry within limit, else await human",
        }

    if phase == "input_identified" and status.get("input", {}).get("blocked"):
        return {
            "kind": "blocked_pending",
            "phase": phase,
            "note": "nearest sufficient input unavailable or over threshold",
        }

    target = AUTO_TARGET.get(phase)
    if target is None:
        return {
            "kind": "stalled",
            "phase": phase,
            "options": allowed_next(phase),
            "note": "no automatic next step; require human decision",
        }
    return {"kind": "auto", "phase": phase, "to": target}


def require_transition(from_phase, to_phase, human_confirmed=False):
    ttype = transition_type(from_phase, to_phase)
    if ttype == "illegal":
        raise TransitionError("illegal transition %s -> %s" % (from_phase, to_phase))
    if ttype == "human" and not human_confirmed:
        raise TransitionError(
            "transition %s -> %s requires human confirmation (gate %s)"
            % (from_phase, to_phase, HUMAN_GATES.get(from_phase, "?"))
        )
    return ttype


def apply_transition(engine, to_phase, human_confirmed=False, evidence_path=None, updated_by="agent"):
    status = engine.read()
    from_phase = parse_phase(status)
    if engine.read()["lifecycle"].get("paused"):
        raise TransitionError("case is paused; must resume first")
    require_transition(from_phase, to_phase, human_confirmed=human_confirmed)
    if to_phase == "completed":
        release = status.get("release", {})
        if not release.get("release_ready"):
            raise TransitionError("release_ready must be user-confirmed before completed")
        if not release.get("final_audit_path"):
            raise TransitionError("final audit evidence required before completed")
    engine.set_phase(to_phase, evidence_path=evidence_path, updated_by=updated_by)
    if to_phase == "blocked":
        engine.update("lifecycle.blocked", True, evidence_path=evidence_path, updated_by=updated_by)
    if to_phase == "abandoned":
        engine.update("lifecycle.abandoned", True, evidence_path=evidence_path, updated_by=updated_by)
    if to_phase == "completed":
        engine.update("lifecycle.completed", True, evidence_path=evidence_path, updated_by=updated_by)
    if from_phase in HUMAN_GATES:
        engine.update("human_review.last_gate", HUMAN_GATES[from_phase],
                      evidence_path=evidence_path, updated_by=updated_by)
    return to_phase


def is_paused(status):
    return bool(status.get("lifecycle", {}).get("paused"))


def is_failed(status):
    return parse_phase(status) == "failed"


def summarize(status):
    phase = parse_phase(status)
    lifecycle = status.get("lifecycle", {})
    gate = HUMAN_GATES.get(phase)
    return {
        "phase": phase,
        "gate": gate,
        "paused": lifecycle.get("paused", False),
        "blocked": lifecycle.get("blocked", False),
        "abandoned": lifecycle.get("abandoned", False),
        "failed": phase == "failed",
        "completed": lifecycle.get("completed", False),
        "resume_gate": lifecycle.get("resume_gate", ""),
    }
