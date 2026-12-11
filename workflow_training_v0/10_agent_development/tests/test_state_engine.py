import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from agent.state import CaseState, StateError
from agent.router import (
    next_action, parse_phase, transition_type, can_transition,
    require_transition, apply_transition, is_paused, is_failed, summarize,
)
from agent.skills import get_skill

MOCK_ROOT = os.path.join(os.path.dirname(__file__), "mock_cases")

results = []


def check(name, cond, detail=""):
    results.append({"name": name, "pass": bool(cond), "detail": detail})
    print(("PASS" if cond else "FAIL"), "-", name, detail if detail else "")


def load_mock(name):
    return CaseState(os.path.join(MOCK_ROOT, name))


def temp_copy(name):
    src = os.path.join(MOCK_ROOT, name)
    tmp = tempfile.mkdtemp(prefix="mock_copy_")
    import shutil
    d = os.path.join(tmp, "case")
    shutil.copytree(src, d)
    return CaseState(d)


def test_identify_stage():
    for name, expected in [
        ("mock_initialized", "initialized"),
        ("mock_at_gate", "pending_human_baseline_review"),
        ("mock_paused", "pending_human_baseline_review"),
        ("mock_blocked", "blocked"),
        ("mock_failed", "failed"),
        ("mock_release_ready", "release_ready"),
    ]:
        cs = load_mock(name)
        got = parse_phase(cs.read())
        check("identify[%s]=%s" % (name, expected), got == expected, "got=%s" % got)


def test_next_step():
    cs = load_mock("mock_initialized")
    a = next_action(cs.read())
    check("next[initialized].kind=auto", a["kind"] == "auto", json.dumps(a, ensure_ascii=False))
    check("next[initialized].to=intake_complete", a.get("to") == "intake_complete", json.dumps(a, ensure_ascii=False))

    cs = load_mock("mock_release_ready")
    a = next_action(cs.read())
    check("next[release_ready].to=completed", a.get("to") == "completed", json.dumps(a, ensure_ascii=False))


def test_gate_stop():
    cs = load_mock("mock_at_gate")
    a = next_action(cs.read())
    check("gate[G2].kind=human_gate", a["kind"] == "human_gate", json.dumps(a, ensure_ascii=False))
    check("gate[G2].gate=G2", a.get("gate") == "G2", json.dumps(a, ensure_ascii=False))
    check("gate[G2].options", set(a.get("options", [])) == {"visual_approved", "rendering_refinement"})
    check("gate[G2].not_auto", a["kind"] != "auto")

    g1 = temp_copy("mock_at_gate")
    try:
        apply_transition(g1, "visual_approved", human_confirmed=False)
        check("gate[G2].human_transition_rejected_without_confirm", False, "should raise")
    except Exception:
        check("gate[G2].human_transition_rejected_without_confirm", True, "require_transition raised")

    g1b = temp_copy("mock_at_gate")
    apply_transition(g1b, "visual_approved", human_confirmed=True)
    check("gate[G2].human_transition_ok_with_confirm", g1b.get_phase() == "visual_approved")


def test_paused_handling():
    cs = load_mock("mock_paused")
    a = next_action(cs.read())
    check("paused.kind=paused", a["kind"] == "paused", json.dumps(a, ensure_ascii=False))
    check("paused.resume_gate", a.get("resume_gate") == "pending_human_baseline_review")
    check("paused.not_failed", not is_failed(cs.read()), "paused != failed")
    check("paused.is_paused", is_paused(cs.read()))


def test_resume_not_restart():
    src = os.path.join(MOCK_ROOT, "mock_paused", "status.json")
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, "case")
        os.makedirs(d)
        with open(src, "r", encoding="utf-8") as f:
            st = json.load(f)
        with open(os.path.join(d, "status.json"), "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False)
        cs = CaseState(d)
        status, resume_gate = cs.resume()
        check("resume.returns_resume_gate", resume_gate == "pending_human_baseline_review",
              "got=%s" % resume_gate)
        check("resume.not_initialized", resume_gate != "initialized",
              "resume must not restart to initialized")
        check("resume.paused_cleared", cs.read()["lifecycle"]["paused"] is False)


def test_transition_rules():
    check("auto:initialized->intake_complete", transition_type("initialized", "intake_complete") == "auto")
    check("human:G2->visual_approved", transition_type("pending_human_baseline_review", "visual_approved") == "human")
    check("illegal:visual_approved->initialized", transition_type("visual_approved", "initialized") == "illegal")
    check("illegal:completed->release_ready", not can_transition("completed", "release_ready"))
    try:
        require_transition("initialized", "intake_complete")
        check("require:auto_ok", True)
    except Exception:
        check("require:auto_ok", False)
    try:
        require_transition("pending_human_baseline_review", "visual_approved")
        check("require:human_needs_confirm", False)
    except Exception:
        check("require:human_needs_confirm", True)


def test_evidence_attach():
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, "case")
        cs = CaseState(d)
        cs.create("ev", "ev_job", "ev_pkg")
        cs.update("input.required_input_verified", True, evidence_path="analysis/input_object_audit.json")
        st = cs.read()
        check("evidence.attached", st["evidence"].get("input.required_input_verified") == "analysis/input_object_audit.json")
        ev = cs.read_events()
        check("event.recorded", any(e["event"] == "field_updated" for e in ev))
        check("event.has_evidence", all(e.get("evidence_path") is not None or e["event"] != "field_updated" for e in ev))


def test_skills_exist():
    for name in ["case-bootstrap", "figure-code-mapping", "human-visual-review-handoff"]:
        skill = get_skill(name)
        check("skill[%s].exists" % name, skill.spec is not None)
        check("skill[%s].input_schema" % name, bool(skill.spec.input_schema))
        check("skill[%s].output_schema" % name, bool(skill.spec.output_schema))
        check("skill[%s].allowed_transitions" % name, bool(skill.spec.allowed_transitions))
        check("skill[%s].failure_states" % name, bool(skill.spec.failure_states))
        check("skill[%s].required_evidence" % name, bool(skill.spec.required_evidence))


def test_summary():
    cs = load_mock("mock_paused")
    s = summarize(cs.read())
    check("summary.paused", s["paused"] is True and s["failed"] is False)
    cs2 = load_mock("mock_at_gate")
    s2 = summarize(cs2.read())
    check("summary.gate_G2", s2["gate"] == "G2")


test_identify_stage()
test_next_step()
test_gate_stop()
test_paused_handling()
test_resume_not_restart()
test_transition_rules()
test_evidence_attach()
test_skills_exist()
test_summary()

failed = [r for r in results if not r["pass"]]
print()
print("TOTAL: %d  PASS: %d  FAIL: %d" % (len(results), len(results) - len(failed), len(failed)))

with open(os.path.join(os.path.dirname(__file__), "v0_test_results.json"), "w", encoding="utf-8") as f:
    json.dump({"total": len(results), "passed": len(results) - len(failed), "failed": len(failed),
               "results": results}, f, ensure_ascii=False, indent=2)

sys.exit(1 if failed else 0)
