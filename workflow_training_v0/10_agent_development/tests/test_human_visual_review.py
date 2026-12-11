import json
import os
import sys
import shutil
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from agent.orchestrator import Orchestrator
from agent.skills import get_skill

MOCK_ROOT = os.path.join(os.path.dirname(__file__), "mock_cases")

results = []


def check(name, cond, detail=""):
    results.append({"name": name, "pass": bool(cond), "detail": detail})
    print(("PASS" if cond else "FAIL"), "-", name, detail if detail else "")


def temp_copy(name):
    src = os.path.join(MOCK_ROOT, name)
    tmp = tempfile.mkdtemp(prefix="rev_copy_")
    d = os.path.join(tmp, "case")
    shutil.copytree(src, d)
    return d


def review_params(case_dir):
    return {
        "baseline_preview": os.path.join(case_dir, "baseline_preview.png"),
        "original_figure": os.path.join(case_dir, "original_figure.png"),
        "metadata": {"case_name": "mock_baseline_rendered", "figure_id": "Fig1e",
                     "baseline": {"renderer": "mock", "dpi": 150}},
        "parameters": {"seed": 2025, "device": "ragg::agg_png"},
        "evidence": ["baseline_preview.png", "analysis/figure_code_map.json"],
        "review_id": "review_v001",
    }


def pack_paths(case_dir):
    base = os.path.join(case_dir, "baseline_review", "review_v001")
    return {
        "dir": base,
        "preview": os.path.join(base, "figure_preview.png"),
        "orig": os.path.join(base, "original_figure.png"),
        "metadata": os.path.join(base, "metadata.json"),
        "params": os.path.join(base, "parameters.json"),
        "summary": os.path.join(base, "review_summary.md"),
        "evidence_index": os.path.join(base, "evidence_index.json"),
    }


def test_handoff_via_orchestrator():
    d = temp_copy("mock_baseline_rendered")
    orch = Orchestrator(d)
    steps = orch.run_until_stop()
    last = steps[-1]
    check("orch.kind", last["kind"] == "human_gate", json.dumps(last, ensure_ascii=False))
    check("orch.gate", last.get("gate") == "G2")
    check("orch.phase", last.get("phase") == "pending_human_baseline_review")
    st = orch.state.read()
    check("orch.phase_status", st["current"]["workflow_phase"] == "pending_human_baseline_review")
    check("orch.awaiting", st["human_review"].get("awaiting") == "user_feedback")
    p = pack_paths(d)
    check("orch.pack_dir", os.path.isdir(p["dir"]))
    check("orch.preview", os.path.isfile(p["preview"]))
    check("orch.orig_copy", os.path.isfile(p["orig"]))
    check("orch.metadata", os.path.isfile(p["metadata"]))
    check("orch.params", os.path.isfile(p["params"]))
    check("orch.summary", os.path.isfile(p["summary"]))
    check("orch.evidence_index", os.path.isfile(p["evidence_index"]))
    events = orch.state.read_events()
    check("orch.event_pack", any(e["event"] == "review_pack_created" for e in events))
    check("orch.evidence", bool(st.get("evidence")))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_direct_skill_run():
    d = temp_copy("mock_baseline_rendered")
    from agent.state import CaseState
    skill = get_skill("human-visual-review-handoff")
    result = skill.run(CaseState(d), review_params(d))
    check("direct.ok", result.status == "ok", json.dumps(result.mapping, ensure_ascii=False))
    check("direct.target", result.target == "pending_human_baseline_review")
    check("direct.evidence_paths", len(result.evidence_paths) == 5)
    p = pack_paths(d)
    for f in ("preview", "orig", "metadata", "params", "summary", "evidence_index"):
        check("direct.%s" % f, os.path.isfile(p[f]))
    with open(p["metadata"], "r", encoding="utf-8") as f:
        meta = json.load(f)
    check("direct.metadata_fields", meta.get("figure_id") == "Fig1e")
    with open(p["params"], "r", encoding="utf-8") as f:
        params = json.load(f)
    check("direct.params_fields", params.get("seed") == 2025)
    with open(p["evidence_index"], "r", encoding="utf-8") as f:
        idx = json.load(f)
    check("direct.evidence_index_fields", len(idx.get("evidence", [])) == 2)
    with open(p["summary"], "r", encoding="utf-8") as f:
        summary = f.read()
    check("direct.summary_has_options",
          all(opt in summary for opt in ("visual_approved", "rendering_refinement",
                                         "rejected", "blocked")))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_decision_visual_approved():
    d = temp_copy("mock_baseline_rendered")
    orch = Orchestrator(d)
    orch.run_until_stop()
    r = orch.submit_visual_review("visual_approved", note="looks good")
    check("approve.kind", r["kind"] == "review_decision", json.dumps(r, ensure_ascii=False))
    check("approve.phase", orch.state.read()["current"]["workflow_phase"] == "visual_approved")
    st = orch.state.read()
    check("approve.decision", st["human_review"].get("decision") == "visual_approved")
    events = orch.state.read_events()
    check("approve.event", any(e["event"] == "review_decision" for e in events))
    check("approve.event_gate", any(e["event"] == "field_updated"
                                    and e["data"].get("field") == "human_review.last_gate"
                                    for e in events))
    with open(pack_paths(d)["summary"], "r", encoding="utf-8") as f:
        summary = f.read()
    check("approve.summary", "visual_approved" in summary)
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_decision_rendering_refinement():
    d = temp_copy("mock_baseline_rendered")
    orch = Orchestrator(d)
    orch.run_until_stop()
    r = orch.submit_visual_review("rendering_refinement", note="increase dpi")
    check("refine.kind", r["kind"] == "review_decision")
    check("refine.phase", orch.state.read()["current"]["workflow_phase"] == "rendering_refinement")
    check("refine.decision", orch.state.read()["human_review"].get("decision") == "rendering_refinement")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_decision_rejected():
    d = temp_copy("mock_baseline_rendered")
    orch = Orchestrator(d)
    orch.run_until_stop()
    r = orch.submit_visual_review("rejected", note="wrong figure")
    check("reject.kind", r["kind"] == "review_decision", json.dumps(r, ensure_ascii=False))
    check("reject.stays_g2", orch.state.read()["current"]["workflow_phase"] == "pending_human_baseline_review")
    check("reject.decision", orch.state.read()["human_review"].get("decision") == "rejected")
    events = orch.state.read_events()
    check("reject.event", any(e["event"] == "review_decision" for e in events))
    with open(pack_paths(d)["summary"], "r", encoding="utf-8") as f:
        summary = f.read()
    check("reject.summary", "rejected" in summary)
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_decision_blocked():
    d = temp_copy("mock_baseline_rendered")
    orch = Orchestrator(d)
    orch.run_until_stop()
    r = orch.submit_visual_review("blocked", note="need evidence")
    check("block.kind", r["kind"] == "review_decision")
    check("block.stays_g2", orch.state.read()["current"]["workflow_phase"] == "pending_human_baseline_review")
    check("block.decision", orch.state.read()["human_review"].get("decision") == "blocked")
    events = orch.state.read_events()
    check("block.event", any(e["event"] == "review_decision" and e["data"].get("decision") == "blocked"
                            for e in events))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_missing_input_blocked():
    from agent.state import CaseState
    d = temp_copy("mock_baseline_rendered")
    skill = get_skill("human-visual-review-handoff")
    result = skill.run(CaseState(d), {"baseline_preview": "", "original_figure": ""})
    check("miss.status", result.status == "blocked")
    check("miss.reason", result.reason == "missing required input")
    check("miss.evidence", "baseline_preview (file)" in (result.evidence_needed or []))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_wrong_phase_blocked():
    from agent.state import CaseState
    d = temp_copy("mock_initialized")
    skill = get_skill("human-visual-review-handoff")
    result = skill.run(CaseState(d), review_params(d))
    check("phase.status", result.status == "blocked")
    check("phase.evidence", "baseline_rendered" in (result.evidence_needed or []))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_unknown_decision_blocked():
    d = temp_copy("mock_baseline_rendered")
    orch = Orchestrator(d)
    orch.run_until_stop()
    r = orch.submit_visual_review("unknown_choice")
    check("unknown.kind", r["kind"] == "review_failed")
    check("unknown.reason", r.get("reason") == "unknown review decision")
    check("unknown.evidence", sorted(r.get("evidence_needed") or []) == sorted(
        ["visual_approved", "rendering_refinement", "rejected", "blocked"]))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


test_handoff_via_orchestrator()
test_direct_skill_run()
test_decision_visual_approved()
test_decision_rendering_refinement()
test_decision_rejected()
test_decision_blocked()
test_missing_input_blocked()
test_wrong_phase_blocked()
test_unknown_decision_blocked()

failed = [r for r in results if not r["pass"]]
print()
print("TOTAL: %d  PASS: %d  FAIL: %d" % (len(results), len(results) - len(failed), len(failed)))

with open(os.path.join(os.path.dirname(__file__), "human_visual_review_test_results.json"), "w", encoding="utf-8") as f:
    json.dump({"total": len(results), "passed": len(results) - len(failed), "failed": len(failed),
               "results": results}, f, ensure_ascii=False, indent=2)

sys.exit(1 if failed else 0)
