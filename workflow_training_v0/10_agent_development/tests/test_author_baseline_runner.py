import json
import os
import sys
import shutil
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from agent.state import CaseState
from agent.orchestrator import Orchestrator
from agent.skills import get_skill

MOCK_ROOT = os.path.join(os.path.dirname(__file__), "mock_cases")

results = []


def check(name, cond, detail=""):
    results.append({"name": name, "pass": bool(cond), "detail": detail})
    print(("PASS" if cond else "FAIL"), "-", name, detail if detail else "")


def temp_copy(name):
    src = os.path.join(MOCK_ROOT, name)
    tmp = tempfile.mkdtemp(prefix="br_copy_")
    d = os.path.join(tmp, "case")
    shutil.copytree(src, d)
    return d


def set_phase(d, phase):
    with open(os.path.join(d, "status.json"), "r", encoding="utf-8") as f:
        st = json.load(f)
    st["current"]["workflow_phase"] = phase
    with open(os.path.join(d, "status.json"), "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)


def set_mock_command(d, command):
    with open(os.path.join(d, "status.json"), "r", encoding="utf-8") as f:
        st = json.load(f)
    st.setdefault("baseline", {})["mock_command"] = command
    with open(os.path.join(d, "status.json"), "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)


def baseline_evidence(d):
    base = os.path.join(d, "baseline")
    return {
        "render_json": os.path.join(base, "baseline_render.json"),
        "rendered_png": os.path.join(base, "baseline_rendered.png"),
        "render_hash": os.path.join(base, "baseline_rendered.evidence.json"),
        "stdout_log": os.path.join(base, "baseline.stdout.log"),
        "run_json": os.path.join(base, "baseline.run.json"),
        "env_snapshot": os.path.join(base, "environment_snapshot.json"),
        "evidence_index": os.path.join(base, "evidence_index.json"),
    }


def test_orchestrator_full_to_g2():
    d = temp_copy("mock_baseline_running")
    orch = Orchestrator(d)
    steps = orch.run_until_stop()
    last = steps[-1]
    kinds = [s["kind"] for s in steps]
    check("full.kinds", kinds[0] == "skill_ok" and last["kind"] == "human_gate",
          json.dumps(kinds, ensure_ascii=False))
    check("full.gate", last.get("gate") == "G2")
    check("full.phase", orch.state.read()["current"]["workflow_phase"] == "pending_human_baseline_review")
    ev = baseline_evidence(d)
    check("full.render_json", os.path.isfile(ev["render_json"]))
    check("full.rendered_png", os.path.isfile(ev["rendered_png"]))
    check("full.evidence_index", os.path.isfile(ev["evidence_index"]))
    check("full.review_pack", os.path.isdir(os.path.join(d, "baseline_review", "review_v001")))
    with open(ev["render_json"], "r", encoding="utf-8") as f:
        rep = json.load(f)
    check("full.status_rendered", rep.get("status") == "rendered")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_direct_normal_run():
    d = temp_copy("mock_baseline_running")
    skill = get_skill("author-baseline-runner")
    result = skill.run(CaseState(d), {})
    check("direct.ok", result.status == "ok", json.dumps(result.mapping, ensure_ascii=False))
    check("direct.target", result.target == "baseline_rendered")
    check("direct.evidence_paths", len(result.evidence_paths) >= 6)
    ev = baseline_evidence(d)
    for k, path in ev.items():
        check("direct.%s" % k, os.path.isfile(path))
    with open(ev["render_json"], "r", encoding="utf-8") as f:
        rep = json.load(f)
    check("direct.render_status", rep.get("status") == "rendered")
    check("direct.render_exit0", rep.get("exit_code") == 0)
    check("direct.render_fig_outputs", bool(rep.get("figure_outputs")))
    with open(ev["stdout_log"], "r", encoding="utf-8") as f:
        check("direct.stdout", "mock baseline rendered" in f.read())
    with open(ev["env_snapshot"], "r", encoding="utf-8") as f:
        snap = json.load(f)
    check("direct.env_snapshot", bool(snap.get("python_version")))
    with open(ev["evidence_index"], "r", encoding="utf-8") as f:
        idx = json.load(f)
    check("direct.evidence_list", len(idx.get("evidence", [])) >= 6)
    check("direct.evidence_recorded", bool(orch_state_evidence(d)))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def orch_state_evidence(d):
    with open(os.path.join(d, "status.json"), "r", encoding="utf-8") as f:
        st = json.load(f)
    return st.get("evidence") or {}


def test_skill_rejects_pre_baseline_phase():
    d = temp_copy("mock_baseline_running")
    set_phase(d, "input_verified")
    skill = get_skill("author-baseline-runner")
    result = skill.run(CaseState(d), {})
    check("prebaseline.status", result.status == "blocked")
    check("prebaseline.evidence", "baseline_running" in (result.evidence_needed or []))
    st = json.load(open(os.path.join(d, "status.json"), "r", encoding="utf-8"))
    check("prebaseline.phase_unchanged", st["current"]["workflow_phase"] == "input_verified")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_orchestrator_routes_input_verified_to_g2():
    d = temp_copy("mock_baseline_running")
    set_phase(d, "input_verified")
    orch = Orchestrator(d)
    steps = orch.run_until_stop()
    last = steps[-1]
    kinds = [s["kind"] for s in steps]
    check("route.kinds", kinds[0] == "state_only" and last["kind"] == "human_gate",
          json.dumps(kinds, ensure_ascii=False))
    check("route.gate", last.get("gate") == "G2")
    check("route.phase", orch.state.read()["current"]["workflow_phase"] == "pending_human_baseline_review")
    check("route.baseline_rendered", os.path.isfile(os.path.join(d, "baseline", "baseline_rendered.png")))
    check("route.review_pack", os.path.isdir(os.path.join(d, "baseline_review", "review_v001")))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_missing_evidence_blocked():
    d = temp_copy("mock_baseline_running")
    os.remove(os.path.join(d, "analysis", "figure_code_map.json"))
    skill = get_skill("author-baseline-runner")
    result = skill.run(CaseState(d), {})
    check("miss.status", result.status == "blocked")
    check("miss.reason", result.reason == "missing required evidence", result.reason)
    check("miss.evidence", "analysis/figure_code_map.json" in (result.evidence_needed or []))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_command_failure_baseline_failed():
    d = temp_copy("mock_baseline_running")
    set_mock_command(d, [sys.executable, "-c",
                         "import sys; print('boom', file=sys.stderr); sys.exit(2)"])
    orch = Orchestrator(d)
    steps = orch.run_until_stop()
    last = steps[-1]
    check("fail.kind", last["kind"] == "skill_failed", json.dumps(last, ensure_ascii=False))
    check("fail.to", last.get("to") == "baseline_failed")
    check("fail.phase", orch.state.read()["current"]["workflow_phase"] == "baseline_failed")
    with open(os.path.join(d, "baseline", "baseline_render.json"), "r", encoding="utf-8") as f:
        rep = json.load(f)
    check("fail.render_status", rep.get("status") == "failed")
    check("fail.exit_code", rep.get("exit_code") == 2)
    check("fail.root_cause", "exit_code" in (rep.get("root_cause") or ""))
    check("fail.no_output", not os.path.isfile(os.path.join(d, "baseline", "baseline_rendered.png")))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_direct_command_failure():
    d = temp_copy("mock_baseline_running")
    skill = get_skill("author-baseline-runner")
    result = skill.run(CaseState(d), {"mock_command": [sys.executable, "-c",
                        "import sys; sys.exit(1)"]})
    check("dfail.status", result.status == "failed")
    check("dfail.target", result.target == "baseline_failed")
    check("dfail.reason", "exit_code" in (result.reason or ""), result.reason)
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_invalid_phase_blocked():
    d = temp_copy("mock_baseline_running")
    set_phase(d, "code_mapping_complete")
    skill = get_skill("author-baseline-runner")
    result = skill.run(CaseState(d), {})
    check("phase.status", result.status == "blocked")
    check("phase.evidence", "baseline_running" in (result.evidence_needed or []))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


test_orchestrator_full_to_g2()
test_direct_normal_run()
test_skill_rejects_pre_baseline_phase()
test_orchestrator_routes_input_verified_to_g2()
test_missing_evidence_blocked()
test_command_failure_baseline_failed()
test_direct_command_failure()
test_invalid_phase_blocked()

failed = [r for r in results if not r["pass"]]
print()
print("TOTAL: %d  PASS: %d  FAIL: %d" % (len(results), len(results) - len(failed), len(failed)))

with open(os.path.join(os.path.dirname(__file__), "author_baseline_runner_test_results.json"), "w", encoding="utf-8") as f:
    json.dump({"total": len(results), "passed": len(results) - len(failed), "failed": len(failed),
               "results": results}, f, ensure_ascii=False, indent=2)

sys.exit(1 if failed else 0)
