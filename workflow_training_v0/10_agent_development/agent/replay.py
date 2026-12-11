import datetime
import hashlib
import json
import os

from .router import next_action, parse_phase, TransitionError
from .constants import HUMAN_GATES

REPLAY_REPORTS_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "replay_reports")

EVIDENCE_GLOBS = [
    "case.json", "status.json", "state.json", "events.jsonl", "overnight_status.json",
    "analysis/*.json", "discovery/*.json", "input/*.json", "baseline/*.json",
    "baseline/*.log", "environment/*.json",
]


class ReplayAnalyzer:
    """READ_ONLY replay: derives the standard state of a (possibly historical) case.

    Reads case.json / status.json / state.json / logs / evidence only.
    Never writes into the case dir; reports go to replay_reports/.
    """

    def __init__(self, case_dir, report_dir=None):
        self.case_dir = case_dir
        self.report_dir = report_dir or REPLAY_REPORTS_DIR

    @staticmethod
    def _sha256_file(path):
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    @staticmethod
    def _file_snapshot(case_dir):
        snap = {}
        for root, _, files in os.walk(case_dir):
            for fn in files:
                p = os.path.join(root, fn)
                st = os.stat(p)
                snap[os.path.relpath(p, case_dir)] = {
                    "sha256": ReplayAnalyzer._sha256_file(p),
                    "mtime_ns": st.st_mtime_ns,
                    "size": st.st_size,
                }
        return snap

    def _collect_evidence(self):
        entries = []
        for pattern in EVIDENCE_GLOBS:
            base, _, tail = pattern.partition("/")
            if tail:
                path = os.path.join(self.case_dir, base)
                if not os.path.isdir(path):
                    continue
                for fn in sorted(os.listdir(path)):
                    if _matches(fn, tail):
                        p = os.path.join(path, fn)
                        entries.append(self._entry(p))
            else:
                p = os.path.join(self.case_dir, pattern)
                entries.append(self._entry(p))
        return [e for e in entries if e is not None]

    def _entry(self, path):
        if not os.path.isfile(path):
            return None
        st = os.stat(path)
        return {"path": os.path.relpath(path, self.case_dir),
                "exists": True, "size_bytes": st.st_size,
                "sha256": self._sha256_file(path)}

    def _action_to_list(self, action):
        kind = action["kind"]
        if kind == "human_gate":
            return [{"kind": "human_gate", "gate": action.get("gate"),
                     "phase": action.get("phase"), "options": action.get("options")}]
        if kind == "auto":
            return [{"kind": "auto", "from": action.get("phase"), "to": action.get("to")}]
        return [{"kind": kind, "phase": action.get("phase"),
                 "options": action.get("options"), "note": action.get("note")}]

    def _next_actions_for_phase(self, phase, extra=None):
        synthetic = {"current": {"workflow_phase": phase},
                     "lifecycle": extra or {}, "input": {}, "execution": {}}
        try:
            return self._action_to_list(next_action(synthetic))
        except Exception:
            return [{"kind": "unknown", "phase": phase,
                     "note": "could not compute next action for derived phase"}]

    def _derive_from_legacy_state(self):
        from .legacy_state_adapter import LegacyStateAdapter
        adapter = LegacyStateAdapter(self.case_dir)
        view = adapter.canonical_view()
        phase = view.get("phase")
        gate = view.get("gate")
        if view.get("determination") == "UNRESOLVED" or phase == "UNRESOLVED":
            return {"determination": "UNRESOLVED", "phase": None, "gate": None,
                    "next_actions": [], "notes": view.get("notes") or []}
        if view.get("paused"):
            return {"determination": "DERIVED", "phase": "paused", "gate": None,
                    "next_actions": [{"kind": "paused", "phase": "paused",
                                      "resume_gate": view.get("resume_gate", "")}],
                    "notes": view.get("notes") or []}
        return {"determination": "DERIVED", "phase": phase, "gate": gate,
                "next_actions": self._next_actions_for_phase(phase),
                "notes": view.get("notes") or []}

    def analyze(self, case_name="case", note=""):
        status_path = os.path.join(self.case_dir, "status.json")
        state_path = os.path.join(self.case_dir, "state.json")
        has_status = os.path.isfile(status_path)
        has_state = os.path.isfile(state_path)

        before = self._file_snapshot(self.case_dir)
        result = {
            "case_name": case_name,
            "case_dir": self.case_dir,
            "source_present": {"status.json": has_status, "state.json": has_state},
            "determination": None,
            "phase": None,
            "gate": None,
            "next_actions": [],
            "notes": [],
            "evidence_files": self._collect_evidence(),
            "note": note,
            "analyzed_at": datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z"),
        }

        if has_status:
            try:
                with open(status_path, "r", encoding="utf-8") as f:
                    status = json.load(f)
                phase = parse_phase(status)
                result["determination"] = "STANDARD"
                result["phase"] = phase
                result["gate"] = HUMAN_GATES.get(phase)
                result["next_actions"] = self._action_to_list(next_action(status))
            except (TransitionError, ValueError, json.JSONDecodeError) as e:
                result["determination"] = "UNRESOLVED"
                result["notes"].append("status.json unreadable/unknown: %s" % e)
        elif has_state:
            derived = self._derive_from_legacy_state()
            result["determination"] = derived["determination"]
            result["phase"] = derived["phase"]
            result["gate"] = derived["gate"]
            result["next_actions"] = derived["next_actions"]
            result["notes"] = derived["notes"]
            result["derived_from"] = "state.json"
        else:
            result["determination"] = "UNRESOLVED"
            result["notes"].append("no status.json and no state.json; cannot determine state")

        after = self._file_snapshot(self.case_dir)
        result["immutability"] = {
            "before_identical": before == after,
            "identical": before == after,
            "source_unchanged": before == after,
        }

        os.makedirs(self.report_dir, exist_ok=True)
        report_path = os.path.join(self.report_dir, "%s.replay.json" % case_name)
        with open(report_path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        result["report_path"] = report_path
        return result


def _matches(filename, pattern):
    if pattern == "*":
        return True
    if "*" in pattern:
        head, _, tail = pattern.partition("*")
        return filename.startswith(head) and filename.endswith(tail)
    return filename == pattern
