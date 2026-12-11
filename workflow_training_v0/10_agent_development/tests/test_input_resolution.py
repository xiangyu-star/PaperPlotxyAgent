import json
import os
import sys
import shutil
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from agent.state import CaseState
from agent.router import parse_phase, apply_transition
from agent.orchestrator import Orchestrator

MOCK_ROOT = os.path.join(os.path.dirname(__file__), "mock_cases")

results = []


def check(name, cond, detail=""):
    results.append({"name": name, "pass": bool(cond), "detail": detail})
    print(("PASS" if cond else "FAIL"), "-", name, detail if detail else "")


def temp_copy(name):
    src = os.path.join(MOCK_ROOT, name)
    tmp = tempfile.mkdtemp(prefix="inp_copy_")
    d = os.path.join(tmp, "case")
    shutil.copytree(src, d)
    return d


def _subseq(needle, haystack):
    for i in range(len(haystack) - len(needle) + 1):
        if haystack[i:i + len(needle)] == needle:
            return True
    return False


def assert_full_input_chain(name, expected_class):
    d = temp_copy(name)
    orch = Orchestrator(d)
    steps = orch.run_until_stop()
    kinds = [s["kind"] for s in steps]
    check("%s.steps" % name, "skill_ok" in kinds and kinds[-1] == "blocked",
          json.dumps(kinds, ensure_ascii=False))
    st = orch.state.read()
    check("%s.phase" % name, parse_phase(st) == "baseline_failed", "got=%s" % parse_phase(st))
    check("%s.class" % name, st["input"].get("input_classification") == expected_class,
          "got=%s" % st["input"].get("input_classification"))
    check("%s.identified" % name, st["input"].get("identified_status") is True)
    check("%s.obtained" % name, st["input"].get("obtained_status") is True)
    check("%s.verified" % name, st["input"].get("verified_status") is True)
    check("%s.required_verified" % name, st["input"].get("required_input_verified") is True)
    check("%s.sha" % name, bool(st["input"].get("input_sha256")))
    check("%s.evidence" % name, bool(st["evidence"]))
    check("%s.report" % name, os.path.isfile(os.path.join(d, "analysis", "input_resolution_report.json")))
    events = orch.state.read_events()
    kinds2 = [e["event"] for e in events]
    chain = [e["data"]["to"] for e in events if e["event"] == "phase_changed"]
    check("%s.input_chain_present" % name,
          _subseq(["input_identified", "input_obtained", "input_verified"], chain),
          json.dumps(chain, ensure_ascii=False))
    check("%s.blocked_reason" % name,
          (st.get("blockers") or {}).get("reason") == "missing required evidence",
          json.dumps(st.get("blockers"), ensure_ascii=False))
    check("%s.blocked_from_phase" % name,
          (st.get("blockers") or {}).get("from_phase") == "baseline_running")
    check("%s.event_field_updated" % name, "field_updated" in kinds2)


def test_direct_author_input():
    assert_full_input_chain("mock_input_direct", "DIRECT_AUTHOR_INPUT")


def test_author_processed_input():
    assert_full_input_chain("mock_input_processed", "DIRECT_AUTHOR_PROCESSED_INPUT")


def test_equivalent_processed_input():
    assert_full_input_chain("mock_input_equivalent", "EQUIVALENT_AUTHOR_PROCESSED_INPUT")


def test_missing_data_blocked():
    d = temp_copy("mock_input_missing")
    orch = Orchestrator(d)
    steps = orch.run_until_stop()
    kinds = [s["kind"] for s in steps]
    check("missing.steps", kinds == ["skill_ok", "state_only", "input_blocked"],
          json.dumps(kinds, ensure_ascii=False))
    check("missing.phase_input_blocked", parse_phase(orch.state.read()) == "input_blocked",
          "got=%s" % parse_phase(orch.state.read()))
    st = orch.state.read()
    check("missing.identified_false", st["input"].get("identified_status") is False)
    apply_transition(orch.state, "blocked", human_confirmed=True)
    check("missing.phase_blocked", parse_phase(orch.state.read()) == "blocked")
    check("missing.lifecycle_blocked", orch.state.read()["lifecycle"]["blocked"] is True)


def test_uncertain_input_human_gate():
    d = temp_copy("mock_input_uncertain")
    orch = Orchestrator(d)
    steps = orch.run_until_stop()
    first = steps[0]
    check("uncertain.steps", len(steps) == 1, json.dumps(steps, ensure_ascii=False))
    check("uncertain.kind", first["kind"] == "human_gate", json.dumps(first, ensure_ascii=False))
    check("uncertain.gate", first.get("gate") == "G1")
    check("uncertain.phase", parse_phase(orch.state.read()) == "pending_author_code_and_input_review")
    st = orch.state.read()
    check("uncertain.class", st["input"].get("input_classification") == "APPROXIMATE_OR_UNRESOLVED")
    check("uncertain.identified_true", st["input"].get("identified_status") is True)
    check("uncertain.not_verified", st["input"].get("verified_status") is False)


def test_state_engine_rules():
    from agent.router import transition_type
    check("rule.input_res->G1", transition_type("input_resolution_in_progress",
                                                "pending_author_code_and_input_review") == "auto")
    check("rule.input_obtained->blocked", transition_type("input_obtained", "blocked") == "auto")
    check("rule.input_blocked->blocked_human", transition_type("input_blocked", "blocked") == "human")


test_direct_author_input()
test_author_processed_input()
test_equivalent_processed_input()
test_missing_data_blocked()
test_uncertain_input_human_gate()
test_state_engine_rules()

failed = [r for r in results if not r["pass"]]
print()
print("TOTAL: %d  PASS: %d  FAIL: %d" % (len(results), len(results) - len(failed), len(failed)))

with open(os.path.join(os.path.dirname(__file__), "input_resolution_test_results.json"), "w", encoding="utf-8") as f:
    json.dump({"total": len(results), "passed": len(results) - len(failed), "failed": len(failed),
               "results": results}, f, ensure_ascii=False, indent=2)

sys.exit(1 if failed else 0)
