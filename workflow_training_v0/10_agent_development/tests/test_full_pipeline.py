import json
import os
import sys
import shutil
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from agent.orchestrator import Orchestrator
from agent.router import next_action, summarize

MOCK_ROOT = os.path.join(os.path.dirname(__file__), "mock_cases")

results = []


def check(name, cond, detail=""):
    results.append({"name": name, "pass": bool(cond), "detail": detail})
    print(("PASS" if cond else "FAIL"), "-", name, detail if detail else "")


def temp_copy(name):
    src = os.path.join(MOCK_ROOT, name)
    tmp = tempfile.mkdtemp(prefix="pipeline_copy_")
    d = os.path.join(tmp, "case")
    shutil.copytree(src, d)
    return d


def expected_phase_chain():
    return ["code_mapping_complete", "input_resolution_in_progress", "input_identified",
            "input_obtained", "input_verified", "environment_setup_in_progress",
            "environment_ready", "workload_preflight_complete", "baseline_running",
            "baseline_rendered", "pending_human_baseline_review"]


def assert_common_gate_checks(d, orch, steps, chain_ok):
    st = orch.state.read()
    check("full.phase_g2", st["current"]["workflow_phase"] == "pending_human_baseline_review")
    check("full.last_human_gate", steps[-1]["kind"] == "human_gate"
          and steps[-1]["gate"] == "G2")
    action = next_action(st)
    check("full.g2_not_auto", action["kind"] == "human_gate"
          and "to" not in action)
    check("full.no_visual_approved", st["human_review"].get("decision") != "visual_approved"
          and st["current"]["workflow_phase"] != "visual_approved")
    check("full.no_release_ready", st.get("release", {}).get("release_ready") is not True
          and st["current"]["workflow_phase"] != "release_ready")
    check("full.not_completed", st["current"]["workflow_phase"] != "completed")
    events = orch.state.read_events()
    phase_chain = [e["data"]["to"] for e in events if e["event"] == "phase_changed"]
    check("full.events_transitions", _subseq(chain_ok, phase_chain),
          json.dumps(phase_chain, ensure_ascii=False))
    check("full.events_every_step", len(phase_chain) >= 8)
    check("full.evidence_bound", any(e.get("evidence_path") for e in events))
    check("full.evidence_in_status", bool(st.get("evidence")))


def _subseq(needle, haystack):
    for i in range(len(haystack) - len(needle) + 1):
        if haystack[i:i + len(needle)] == needle:
            return True
    return False


def test_golden_path_full_chain_to_g2():
    d = temp_copy("mock_full_pipeline")
    orch = Orchestrator(d)
    steps = orch.run_until_stop()
    kinds = [s["kind"] for s in steps]
    check("full.kinds_ok", "skill_ok" in kinds and steps[-1]["kind"] == "human_gate",
          json.dumps(kinds, ensure_ascii=False))
    st = orch.state.read()
    check("full.baseline_output", st["baseline"].get("status") == "rendered")
    check("full.review_pack", os.path.isdir(os.path.join(d, "baseline_review", "review_v001")))
    check("full.baseline_png", os.path.isfile(os.path.join(d, "baseline", "baseline_rendered.png")))
    assert_common_gate_checks(d, orch, steps, expected_phase_chain())

    before = os.listdir(d)
    steps2 = orch.run_until_stop()
    check("full.recontinue_no_rebootstrap", orch.state.read()["current"]["workflow_phase"]
          == "pending_human_baseline_review")
    check("full.recontinue_no_new_files", set(os.listdir(d)) == set(before))
    check("full.recontinue_still_gate", steps2[-1]["kind"] == "human_gate"
          and steps2[-1]["gate"] == "G2")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_bootstrap_to_auto_attempt():
    params_path = os.path.join(MOCK_ROOT, "case_bootstrap_params.json")
    with open(params_path, "r", encoding="utf-8") as f:
        params = json.load(f)
    d = os.path.join(tempfile.mkdtemp(prefix="pipeline_boot_"), "case")
    orch = Orchestrator(d)
    r = orch.bootstrap(params)
    check("boot.bootstrap_ok", r["kind"] == "bootstrapped")
    author_code = os.path.join(d, "source", "author_code")
    os.makedirs(author_code, exist_ok=True)
    with open(os.path.join(author_code, "fig1_plot.R"), "w", encoding="utf-8") as f:
        f.write("plot_figure1 <- function() { plot(1:10) }\n")
    os.makedirs(os.path.join(d, "environment"), exist_ok=True)
    with open(os.path.join(d, "environment", "environment_snapshot.json"), "w", encoding="utf-8") as f:
        json.dump({"name": "environment_snapshot", "python_version": "3.13"}, f)
    png = bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
        "0000000d49444154789c626001000000ffff03000006000557bfabd40000000049454e44ae426082")
    with open(os.path.join(d, "original_figure.png"), "wb") as f:
        f.write(png)

    steps = orch.run_until_stop()
    kinds = [s["kind"] for s in steps]
    st = orch.state.read()
    check("boot.steps_covered", kinds[0] == "state_only" and "skill_ok" in kinds,
          json.dumps(kinds, ensure_ascii=False))
    check("boot.stops_honest", steps[-1]["kind"] == "input_blocked",
          json.dumps(steps[-1], ensure_ascii=False))
    phase_chain = [e["data"]["to"] for e in orch.state.read_events()
                   if e["event"] == "phase_changed"]
    check("boot.mapping_done", "code_mapping_complete" in phase_chain)
    check("boot.input_resolution_attempted", "input_resolution_in_progress" in phase_chain)
    check("boot.phase_input_blocked", st["current"]["workflow_phase"] == "input_blocked")
    check("boot.no_guess_verified", st["input"].get("verified_status") is not True)
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_semantics_distinct():
    d = temp_copy("mock_full_pipeline")
    orch = Orchestrator(d)
    orch.run_until_stop()
    st = orch.state.read()
    s = summarize(st)
    check("sem.not_paused", s["paused"] is False)
    check("sem.not_blocked", s["blocked"] is False)
    check("sem.not_failed", s["failed"] is False)
    check("sem.at_gate", s["gate"] == "G2")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


test_golden_path_full_chain_to_g2()
test_bootstrap_to_auto_attempt()
test_semantics_distinct()

failed = [r for r in results if not r["pass"]]
print()
print("TOTAL: %d  PASS: %d  FAIL: %d" % (len(results), len(results) - len(failed), len(failed)))

with open(os.path.join(os.path.dirname(__file__), "full_pipeline_test_results.json"), "w", encoding="utf-8") as f:
    json.dump({"total": len(results), "passed": len(results) - len(failed), "failed": len(failed),
               "results": results}, f, ensure_ascii=False, indent=2)

sys.exit(1 if failed else 0)
