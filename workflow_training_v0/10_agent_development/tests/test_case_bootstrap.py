import json
import os
import sys
import shutil
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from agent.orchestrator import Orchestrator

MOCK_ROOT = os.path.join(os.path.dirname(__file__), "mock_cases")

results = []


def check(name, cond, detail=""):
    results.append({"name": name, "pass": bool(cond), "detail": detail})
    print(("PASS" if cond else "FAIL"), "-", name, detail if detail else "")


def load_params():
    with open(os.path.join(MOCK_ROOT, "case_bootstrap_params.json"), "r", encoding="utf-8") as f:
        return json.load(f)


def fresh_case_dir(prefix):
    return os.path.join(tempfile.mkdtemp(prefix=prefix), "case")


def test_bootstrap_creates_case():
    params = load_params()
    case_dir = fresh_case_dir("bootstrap_")
    orch = Orchestrator(case_dir)
    r = orch.bootstrap(params)

    check("bootstrap.kind", r["kind"] == "bootstrapped", json.dumps(r, ensure_ascii=False))
    check("bootstrap.phase", r["phase"] == "initialized")
    check("bootstrap.case_dir", os.path.isdir(case_dir))
    check("bootstrap.case_json", os.path.isfile(os.path.join(case_dir, "case.json")))
    check("bootstrap.status_json", os.path.isfile(os.path.join(case_dir, "status.json")))
    check("bootstrap.events_jsonl", os.path.isfile(os.path.join(case_dir, "events.jsonl")))
    check("bootstrap.evidence_paths", r["evidence_paths"] == ["case.json", "status.json", "events.jsonl"])

    st = orch.state.read()
    check("bootstrap.phase_initialized", st["current"]["workflow_phase"] == "initialized")
    check("bootstrap.paper_url", st["paper"].get("url") == params["paper_url"])
    check("bootstrap.figure_id", st["figure"].get("figure_id") == params["figure_id"])
    check("bootstrap.panel_id", st["figure"].get("panel") == params["panel_id"])
    check("bootstrap.case_identity", st["case_identity"].get("case_name") == params["case_metadata"]["case_name"])
    check("bootstrap.evidence", bool(st.get("evidence")))

    with open(os.path.join(case_dir, "case.json"), "r", encoding="utf-8") as f:
        case_info = json.load(f)
    check("bootstrap.case_json_fields", case_info.get("case_id") == "case"
          and case_info.get("status_path") == "status.json"
          and case_info.get("events_path") == "events.jsonl")

    events = orch.state.read_events()
    types = [e["event"] for e in events]
    check("bootstrap.event_created", "case_created" in types, json.dumps(types, ensure_ascii=False))
    check("bootstrap.event_bootstrapped", "case_bootstrapped" in types)
    check("bootstrap.event_field_updated", "field_updated" in types)
    check("bootstrap.evidence_in_events", any(bool(e.get("evidence_path")) for e in events))

    steps = orch.run_until_stop()
    kinds = [s["kind"] for s in steps]
    check("bootstrap.loop_starts", bool(steps) and steps[0]["kind"] == "state_only"
          and steps[0]["to"] == "intake_complete", json.dumps(kinds, ensure_ascii=False))
    st2 = orch.state.read()
    check("bootstrap.loop_phase", st2["current"]["workflow_phase"] in
          ("intake_complete", "code_mapping_in_progress", "blocked"))
    shutil.rmtree(os.path.dirname(case_dir), ignore_errors=True)


def test_bootstrap_duplicate_blocked():
    params = load_params()
    d = fresh_case_dir("bootstrap_dup_")
    orch = Orchestrator(d)
    orch.bootstrap(params)
    r2 = orch.bootstrap(params)
    check("dup.kind", r2["kind"] == "bootstrap_failed", json.dumps(r2, ensure_ascii=False))
    check("dup.reason", r2.get("reason") == "case already exists")
    check("dup.evidence", bool(r2.get("evidence_needed")))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_bootstrap_missing_input_blocked():
    orch = Orchestrator(fresh_case_dir("bootstrap_miss_"))
    r = orch.bootstrap({"paper_url": "", "figure_id": "Fig1", "case_metadata": {
        "case_name": "x", "job_id": "y", "package_name": "z"}})
    check("miss.kind", r["kind"] == "bootstrap_failed")
    check("miss.reason", r.get("reason") == "missing required input")
    check("miss.evidence", "paper_url" in (r.get("evidence_needed") or []))
    check("miss.no_dir", not orch.state.exists())


test_bootstrap_creates_case()
test_bootstrap_duplicate_blocked()
test_bootstrap_missing_input_blocked()

failed = [r for r in results if not r["pass"]]
print()
print("TOTAL: %d  PASS: %d  FAIL: %d" % (len(results), len(results) - len(failed), len(failed)))

with open(os.path.join(os.path.dirname(__file__), "case_bootstrap_test_results.json"), "w", encoding="utf-8") as f:
    json.dump({"total": len(results), "passed": len(results) - len(failed), "failed": len(failed),
               "results": results}, f, ensure_ascii=False, indent=2)

sys.exit(1 if failed else 0)
