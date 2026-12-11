import json
import os
import sys
import shutil
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from agent.state import CaseState
from agent.router import parse_phase
from agent.orchestrator import Orchestrator
from agent.skills import SkillResult

MOCK_ROOT = os.path.join(os.path.dirname(__file__), "mock_cases")

results = []


class FakeFailedSkill:
    name = "figure-code-mapping"

    def run(self, engine, params):
        return SkillResult(status="failed", reason="execution error: boom")


def check(name, cond, detail=""):
    results.append({"name": name, "pass": bool(cond), "detail": detail})
    print(("PASS" if cond else "FAIL"), "-", name, detail if detail else "")


def temp_copy(name):
    src = os.path.join(MOCK_ROOT, name)
    tmp = tempfile.mkdtemp(prefix="orch_copy_")
    d = os.path.join(tmp, "case")
    shutil.copytree(src, d)
    return d


def test_normal_auto_transition():
    d = temp_copy("mock_mapping_success")
    orch = Orchestrator(d)
    steps = orch.run_until_stop()
    kinds = [s["kind"] for s in steps]

    check("loop.steps", len(steps) >= 3, json.dumps(kinds, ensure_ascii=False))
    check("loop.initialized->intake", kinds[0] == "state_only" and steps[0]["to"] == "intake_complete")
    check("loop.intake->mapping", kinds[1] == "state_only" and steps[1]["to"] == "code_mapping_in_progress")
    check("loop.skill_ok", kinds[2] == "skill_ok" and steps[2]["to"] == "code_mapping_complete")
    check("loop.continues_to_input", "input_resolution_in_progress" in
          [s.get("to") for s in steps])
    check("loop.stop_honest", kinds[-1] in ("input_blocked", "blocked", "skill_not_implemented"),
          json.dumps(kinds, ensure_ascii=False))

    st = orch.state.read()
    check("state.phase", parse_phase(st) in ("input_blocked", "blocked"),
          "got=%s" % parse_phase(st))
    cm = st.get("code_mapping", {})
    check("mapping.repository", cm.get("repository", "").startswith("https://github.com/mock/mock-figure"),
          json.dumps(cm, ensure_ascii=False))
    check("mapping.script_path", cm.get("script_path", "").endswith("fig1_plot.R"))
    check("mapping.function", cm.get("function") == "plot_figure1")
    check("mapping.level_in_range", cm.get("mapping_level") in ("B", "C"))
    check("mapping.confidence", isinstance(cm.get("confidence"), (int, float)))
    check("mapping.evidence", bool(cm.get("evidence_paths")))
    check("evidence.recorded", st["evidence"].get("code_mapping.mapping_level", "") != "")
    check("artifact.figure_code_map", os.path.isfile(os.path.join(d, "analysis", "figure_code_map.json")))


def test_missing_info_blocked():
    d = temp_copy("mock_mapping_no_code")
    orch = Orchestrator(d)
    steps = orch.run_until_stop()
    last = steps[-1]
    check("blocked.kind", last["kind"] == "blocked", json.dumps(last, ensure_ascii=False))
    check("blocked.reason", last.get("reason") == "no author repository evidence")
    check("blocked.evidence_needed", bool(last.get("evidence_needed")))
    st = orch.state.read()
    check("blocked.phase", parse_phase(st) == "blocked")
    check("blocked.lifecycle", st["lifecycle"]["blocked"] is True)
    check("blocked.blockers", st["blockers"].get("reason") == "no author repository evidence")


def test_missing_input_blocked():
    d = temp_copy("mock_mapping_missing_input")
    orch = Orchestrator(d)
    steps = orch.run_until_stop()
    last = steps[-1]
    check("missing_input.kind", last["kind"] == "blocked", json.dumps(last, ensure_ascii=False))
    check("missing_input.reason", last.get("reason") == "missing required input")


def test_gate_cannot_auto_skip():
    d = temp_copy("mock_at_gate")
    orch = Orchestrator(d)
    r = orch.tick()
    check("gate.kind", r["kind"] == "human_gate", json.dumps(r, ensure_ascii=False))
    check("gate.id", r["gate"] == "G2")
    check("gate.no_auto", "to" not in r or r.get("to") is None)
    check("gate.phase_unchanged", parse_phase(orch.state.read()) == "pending_human_baseline_review")


def test_event_record_complete():
    d = temp_copy("mock_mapping_success")
    orch = Orchestrator(d)
    orch.run_until_stop()
    events = orch.state.read_events()
    kinds = [e["event"] for e in events]
    check("events.case_created", "case_created" in kinds)
    check("events.phase_changed", kinds.count("phase_changed") >= 3)
    check("events.field_updated", "field_updated" in kinds)
    phase_events = [e for e in events if e["event"] == "phase_changed"]
    chain = [e["data"]["to"] for e in phase_events]
    check("events.chain", chain[:3] == ["intake_complete", "code_mapping_in_progress", "code_mapping_complete"],
          json.dumps(chain, ensure_ascii=False))
    check("events.monotonic_seq", all(events[i]["seq"] < events[i + 1]["seq"] for i in range(len(events) - 1)))
    ev = [e for e in events if e["event"] == "field_updated" and e.get("evidence_path")]
    check("events.evidence_present", len(ev) > 0)


def test_skill_failed_transition():
    d = temp_copy("mock_mapping_no_code")
    orch = Orchestrator(d, skill_factory=lambda n: FakeFailedSkill())
    r = orch.tick()
    check("failed.kind", r["kind"] == "skill_failed", json.dumps(r, ensure_ascii=False))
    check("failed.to", r.get("to") == "code_mapping_failed")
    check("failed.reason", r.get("reason") == "execution error: boom")
    check("failed.phase", parse_phase(orch.state.read()) == "code_mapping_failed")


def test_weak_mapping_routes_to_g1():
    d = temp_copy("mock_mapping_weak")
    orch = Orchestrator(d)
    r = orch.tick()
    check("weak.kind", r["kind"] == "human_gate", json.dumps(r, ensure_ascii=False))
    check("weak.gate", r.get("gate") == "G1")
    check("weak.phase", parse_phase(orch.state.read()) == "pending_author_code_and_input_review")


def test_strong_mapping_continues():
    d = temp_copy("mock_mapping_strong")
    orch = Orchestrator(d)
    r = orch.tick()
    check("strong.kind", r["kind"] == "state_only", json.dumps(r, ensure_ascii=False))
    check("strong.to", r.get("to") == "input_resolution_in_progress")


def test_blocked_unblock():
    d = temp_copy("mock_mapping_no_code")
    orch = Orchestrator(d)
    steps = orch.run_until_stop()
    check("unblock.blocked_first", steps[-1]["kind"] == "blocked")
    check("unblock.records_from_phase", steps[-1].get("from_phase") == "code_mapping_in_progress")
    r = orch.unblock()
    check("unblock.kind", r["kind"] == "unblocked", json.dumps(r, ensure_ascii=False))
    check("unblock.to", r.get("to") == "code_mapping_in_progress")
    st = orch.state.read()
    check("unblock.phase", parse_phase(st) == "code_mapping_in_progress")
    check("unblock.lifecycle", st["lifecycle"]["blocked"] is False)
    check("unblock.blockers_kept", "code_mapping_in_progress" == (st["blockers"].get("from_phase") or ""))


test_normal_auto_transition()
test_missing_info_blocked()
test_missing_input_blocked()
test_gate_cannot_auto_skip()
test_event_record_complete()
test_skill_failed_transition()
test_weak_mapping_routes_to_g1()
test_strong_mapping_continues()
test_blocked_unblock()

failed = [r for r in results if not r["pass"]]
print()
print("TOTAL: %d  PASS: %d  FAIL: %d" % (len(results), len(results) - len(failed), len(failed)))

with open(os.path.join(os.path.dirname(__file__), "orchestrator_test_results.json"), "w", encoding="utf-8") as f:
    json.dump({"total": len(results), "passed": len(results) - len(failed), "failed": len(failed),
               "results": results}, f, ensure_ascii=False, indent=2)

sys.exit(1 if failed else 0)
