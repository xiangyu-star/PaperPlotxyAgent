import json
import os
import datetime

from .constants import WORKFLOW_PHASES


def _now():
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


class StateError(Exception):
    pass


def empty_status(case_name, job_id, package_name):
    return {
        "case_identity": {
            "case_name": case_name,
            "job_id": job_id,
            "package_name": package_name,
        },
        "paper": {},
        "figure": {},
        "original_figure": {},
        "current": {"workflow_phase": "initialized", "stage_hint": ""},
        "code_mapping": {},
        "input": {},
        "download": {},
        "environment": {},
        "execution": {},
        "baseline": {},
        "human_review": {},
        "package": {},
        "release": {},
        "lifecycle": {
            "paused": False,
            "resume_gate": "",
            "blocked": False,
            "abandoned": False,
            "failed_root_cause": "",
            "completed": False,
        },
        "blockers": {},
        "evidence": {},
    }


class CaseState:
    def __init__(self, case_dir):
        self.case_dir = case_dir
        self.status_path = os.path.join(case_dir, "status.json")
        self.events_path = os.path.join(case_dir, "events.jsonl")

    def exists(self):
        return os.path.isfile(self.status_path)

    def create(self, case_name, job_id, package_name, paper=None, figure=None):
        if self.exists():
            raise StateError("case already exists: %s" % self.case_dir)
        os.makedirs(self.case_dir, exist_ok=True)
        status = empty_status(case_name, job_id, package_name)
        if paper:
            status["paper"] = paper
        if figure:
            status["figure"] = figure
        self.write_status(status)
        self.record_event("case_created", {
            "case_name": case_name,
            "job_id": job_id,
            "package_name": package_name,
        })
        return status

    def read(self):
        if not self.exists():
            raise StateError("no status.json in %s" % self.case_dir)
        with open(self.status_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def write_status(self, status):
        tmp = self.status_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(status, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.status_path)

    def get_phase(self):
        return self.read()["current"]["workflow_phase"]

    def set_phase(self, phase, evidence_path=None, updated_by="agent", stage_hint=""):
        if phase not in WORKFLOW_PHASES:
            raise StateError("unknown phase: %s" % phase)
        status = self.read()
        old = status["current"]["workflow_phase"]
        status["current"]["workflow_phase"] = phase
        if stage_hint:
            status["current"]["stage_hint"] = stage_hint
        self.write_status(status)
        self.record_event("phase_changed", {
            "from": old,
            "to": phase,
        }, evidence_path=evidence_path, updated_by=updated_by)
        return status

    def update(self, field, value, evidence_path=None, updated_by="agent", confidence="HIGH"):
        status = self.read()
        top, _, key = field.partition(".")
        if top not in status:
            raise StateError("unknown top-level field: %s" % top)
        if key:
            status.setdefault(top, {})
            if not isinstance(status[top], dict):
                raise StateError("not a dict field: %s" % field)
            status[top][key] = value
        else:
            status[top] = value
        if evidence_path:
            status.setdefault("evidence", {})[field] = evidence_path
        self.write_status(status)
        self.record_event("field_updated", {
            "field": field,
            "value": value,
            "confidence": confidence,
        }, evidence_path=evidence_path, updated_by=updated_by)
        return status

    def attach_evidence(self, field, evidence_path, updated_by="agent"):
        return self.update(field + ".", None, evidence_path=evidence_path, updated_by=updated_by)

    def record_event(self, event_type, data=None, evidence_path=None, updated_by="agent"):
        event = {
            "seq": self._next_seq(),
            "ts": _now(),
            "event": event_type,
            "phase": self.get_phase() if self.exists() else None,
            "data": data or {},
            "evidence_path": evidence_path,
            "updated_by": updated_by,
        }
        with open(self.events_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
        return event

    def read_events(self):
        if not os.path.isfile(self.events_path):
            return []
        with open(self.events_path, "r", encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def _next_seq(self):
        events = self.read_events()
        if not events:
            return 1
        return events[-1]["seq"] + 1

    def pause(self, resume_gate, evidence_path=None):
        status = self.read()
        status["lifecycle"]["paused"] = True
        status["lifecycle"]["resume_gate"] = resume_gate
        self.write_status(status)
        self.record_event("paused", {"resume_gate": resume_gate},
                          evidence_path=evidence_path, updated_by="agent")
        return status

    def resume(self, evidence_path=None):
        status = self.read()
        if not status["lifecycle"].get("paused"):
            raise StateError("case is not paused")
        resume_gate = status["lifecycle"].get("resume_gate") or status["current"]["workflow_phase"]
        status["lifecycle"]["paused"] = False
        self.write_status(status)
        self.record_event("resumed", {"to": resume_gate},
                          evidence_path=evidence_path, updated_by="agent")
        return status, resume_gate

    def unblock(self, evidence_path=None):
        status = self.read()
        if not status["lifecycle"].get("blocked"):
            raise StateError("case is not blocked")
        from_phase = (status.get("blockers") or {}).get("from_phase")
        if not from_phase:
            from_phase = status["current"]["workflow_phase"]
        self.update("lifecycle.blocked", False)
        self.set_phase(from_phase, evidence_path=evidence_path)
        self.record_event("unblocked", {"to": from_phase},
                          evidence_path=evidence_path, updated_by="agent")
        return self.read(), from_phase
