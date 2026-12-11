"""legacy_state_adapter: canonical derived view over legacy case state.

Supports status.json (canonical) and state.json (legacy), plus legacy
paused/resume field forms. The adapter is READ-ONLY: it never writes back to
historical files. derived != explicit; uncertain values are UNRESOLVED.
"""

import json
import os


LEGACY_PHASE_MAP = {
    "pending_human_complete_figure_review": ("pending_human_release_review", "G4"),
    "pending_human_python_baseline_review": ("pending_human_baseline_review", "G2"),
    "pending_human_baseline_review": ("pending_human_baseline_review", "G2"),
    "pending_human_release_review": ("pending_human_release_review", "G4"),
    "pending_author_code_and_input_review": ("pending_author_code_and_input_review", "G1"),
    "baseline_rendered": ("pending_human_baseline_review", "G2"),
    "completed": ("completed", None),
    "abandoned": ("abandoned", None),
    "blocked": ("blocked", None),
    "failed": ("failed", None),
    "paused": ("paused", None),
}

UNRESOLVED = "UNRESOLVED"


class LegacyAdapterError(Exception):
    pass


def _get(obj, *keys, default=""):
    cur = obj
    for k in keys:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(k)
        if cur is None:
            return default
    return cur


def _is_paused(legacy):
    return bool(_get(legacy, "status") == "paused"
                or _get(legacy, "phase") == "paused"
                or _get(legacy, "paused") is True)


class LegacyStateAdapter:
    """Read-only adapter producing a canonical derived view."""

    def __init__(self, case_dir):
        self.case_dir = case_dir
        self.status_path = os.path.join(case_dir, "status.json")
        self.state_path = os.path.join(case_dir, "state.json")
        self.adapter_evidence = []

    def has_canonical(self):
        return os.path.isfile(self.status_path)

    def has_legacy(self):
        return os.path.isfile(self.state_path)

    def _derive_phase(self, legacy):
        paused = _is_paused(legacy)
        if paused:
            resume_gate = _get(legacy, "resume_gate") or _get(legacy, "resume_from_node")
            return "paused", None, resume_gate, ["legacy paused form derived"]
        status_val = _get(legacy, "status") or _get(legacy, "workflow_phase") or \
            _get(legacy, "phase")
        if not status_val:
            return UNRESOLVED, None, "", ["no status/phase field in state.json"]
        if status_val not in LEGACY_PHASE_MAP:
            return UNRESOLVED, None, "", [
                "no compatibility mapping for legacy status %r" % status_val]
        phase, gate = LEGACY_PHASE_MAP[status_val]
        return phase, gate, "", ["legacy status %r derived to phase %r" % (status_val, phase)]

    def canonical_view(self):
        """Returns the canonical derived view. Never writes to disk."""
        view = {
            "determination": None,
            "phase": None,
            "gate": None,
            "paused": False,
            "resume_gate": "",
            "lifecycle": {},
            "notes": [],
            "source": None,
            "explicit_fields": [],
            "derived_fields": [],
            "unresolved_items": [],
        }
        if self.has_canonical():
            try:
                with open(self.status_path, "r", encoding="utf-8") as f:
                    status = json.load(f)
            except (json.JSONDecodeError, OSError) as e:
                view["determination"] = "UNRESOLVED"
                view["notes"].append("status.json unreadable: %s" % e)
                return view
            phase = _get(status, "current", "workflow_phase")
            lifecycle = status.get("lifecycle") or {}
            view["determination"] = "STANDARD"
            view["phase"] = phase
            view["paused"] = bool(lifecycle.get("paused"))
            view["resume_gate"] = lifecycle.get("resume_gate") or ""
            view["gate"] = None if phase not in LEGACY_PHASE_MAP else LEGACY_PHASE_MAP[phase][1]
            from .constants import HUMAN_GATES
            view["gate"] = HUMAN_GATES.get(phase)
            view["lifecycle"] = lifecycle
            view["source"] = "status.json"
            view["explicit_fields"] = ["current.workflow_phase", "lifecycle.paused",
                                       "lifecycle.resume_gate", "lifecycle.completed"]
            if phase == UNRESOLVED:
                view["determination"] = "UNRESOLVED"
            return view
        if self.has_legacy():
            try:
                with open(self.state_path, "r", encoding="utf-8") as f:
                    legacy = json.load(f)
            except (json.JSONDecodeError, OSError) as e:
                view["determination"] = "UNRESOLVED"
                view["notes"].append("state.json unreadable: %s" % e)
                return view
            phase, gate, resume_gate, notes = self._derive_phase(legacy)
            view["determination"] = "DERIVED"
            view["phase"] = phase
            view["gate"] = gate
            view["paused"] = phase == "paused"
            view["resume_gate"] = resume_gate
            view["notes"] = notes
            view["source"] = "state.json"
            view["derived_fields"] = ["phase", "gate", "paused", "resume_gate"]
            if phase == UNRESOLVED:
                view["determination"] = "UNRESOLVED"
                view["unresolved_items"].append("phase")
            return view
        view["determination"] = "UNRESOLVED"
        view["notes"].append("no status.json and no state.json; cannot determine state")
        view["unresolved_items"].append("phase")
        return view

    def read_canonical_status(self):
        """Return canonical status if present, else None. Never fabricates."""
        if self.has_canonical():
            with open(self.status_path, "r", encoding="utf-8") as f:
                return json.load(f)
        return None

    def record_evidence(self, out_dir):
        os.makedirs(out_dir, exist_ok=True)
        ev = {
            "case_dir": self.case_dir,
            "status_json_present": self.has_canonical(),
            "state_json_present": self.has_legacy(),
            "view": self.canonical_view(),
            "note": "adapter evidence; historical files never written back",
        }
        path = os.path.join(out_dir, "legacy_adapter_evidence.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(ev, f, ensure_ascii=False, indent=2)
        self.adapter_evidence = [path]
        return path


def derive_legacy_view(case_dir):
    return LegacyStateAdapter(case_dir).canonical_view()
