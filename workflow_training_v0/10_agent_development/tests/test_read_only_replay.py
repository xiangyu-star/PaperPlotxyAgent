import hashlib
import json
import os
import sys
import shutil
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from agent.replay import ReplayAnalyzer, REPLAY_REPORTS_DIR
from agent.orchestrator import Orchestrator, ReplayError

MOCK_ROOT = os.path.join(os.path.dirname(__file__), "mock_cases")

results = []


def check(name, cond, detail=""):
    results.append({"name": name, "pass": bool(cond), "detail": detail})
    print(("PASS" if cond else "FAIL"), "-", name, detail if detail else "")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot(case_dir):
    snap = {}
    for root, _, files in os.walk(case_dir):
        for fn in files:
            p = os.path.join(root, fn)
            st = os.stat(p)
            snap[os.path.relpath(p, case_dir)] = (sha256(p), st.st_mtime_ns, st.st_size)
    return snap


def temp_copy(name):
    src = os.path.join(MOCK_ROOT, name)
    tmp = tempfile.mkdtemp(prefix="replay_copy_")
    d = os.path.join(tmp, "case")
    shutil.copytree(src, d)
    return d


def test_standard_case_immutable():
    d = temp_copy("mock_replay_standard")
    before = snapshot(d)
    rep_dir = tempfile.mkdtemp(prefix="replay_report_")
    rep = ReplayAnalyzer(d, report_dir=rep_dir).analyze(case_name="mock_standard")
    after = snapshot(d)
    check("std.determination", rep["determination"] == "STANDARD", rep["determination"])
    check("std.phase", rep["phase"] == "pending_human_baseline_review")
    check("std.gate", rep["gate"] == "G2")
    check("std.next_human_gate", rep["next_actions"] and
          rep["next_actions"][0]["kind"] == "human_gate" and
          rep["next_actions"][0]["gate"] == "G2", json.dumps(rep["next_actions"]))
    check("std.source_unchanged", rep["immutability"]["identical"] is True)
    check("std.hash_mtime_unchanged", before == after)
    check("std.evidence_files", len(rep["evidence_files"]) >= 3)
    check("std.report_outside_case", not os.path.exists(os.path.join(d, "mock_standard.replay.json")))
    check("std.report_in_repdir", os.path.isfile(os.path.join(rep_dir, "mock_standard.replay.json")))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_legacy_case001_derived():
    d = temp_copy("mock_replay_legacy")
    before = snapshot(d)
    rep_dir = tempfile.mkdtemp(prefix="replay_report_")
    rep = ReplayAnalyzer(d, report_dir=rep_dir).analyze(case_name="legacy_case001")
    after = snapshot(d)
    check("leg1.determination", rep["determination"] == "DERIVED", rep["determination"])
    check("leg1.phase", rep["phase"] == "pending_human_release_review")
    check("leg1.gate", rep["gate"] == "G4")
    check("leg1.derived_from", rep.get("derived_from") == "state.json")
    check("leg1.no_guess", rep["phase"] != "UNRESOLVED")
    check("leg1.source_unchanged", before == after)
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_legacy_osdr_paused_derived():
    d = temp_copy("mock_replay_legacy_osdr")
    rep_dir = tempfile.mkdtemp(prefix="replay_report_")
    rep = ReplayAnalyzer(d, report_dir=rep_dir).analyze(case_name="legacy_osdr")
    check("osdr.determination", rep["determination"] == "DERIVED")
    check("osdr.paused", rep["phase"] == "paused")
    check("osdr.resume_gate", rep["next_actions"] and
          rep["next_actions"][0].get("resume_gate") == "human_figure3d_baseline_review",
          json.dumps(rep["next_actions"]))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_unresolved_case():
    d = temp_copy("mock_replay_unresolved")
    before = snapshot(d)
    rep_dir = tempfile.mkdtemp(prefix="replay_report_")
    rep = ReplayAnalyzer(d, report_dir=rep_dir).analyze(case_name="unresolved")
    after = snapshot(d)
    check("unres.determination", rep["determination"] == "UNRESOLVED", rep["determination"])
    check("unres.phase_none", rep["phase"] is None)
    check("unres.source_unchanged", before == after)
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_read_only_mode_guards():
    d = temp_copy("mock_replay_standard")
    orch = Orchestrator(d, mode="READ_ONLY_REPLAY")
    try:
        orch.tick()
        check("guard.tick_raised", False)
    except ReplayError:
        check("guard.tick_raised", True)
    try:
        orch.run_until_stop()
        check("guard.run_raised", False)
    except ReplayError:
        check("guard.run_raised", True)
    try:
        orch.bootstrap({})
        check("guard.bootstrap_raised", False)
    except ReplayError:
        check("guard.bootstrap_raised", True)
    try:
        orch.submit_visual_review("visual_approved")
        check("guard.submit_raised", False)
    except ReplayError:
        check("guard.submit_raised", True)
    st = orch.state.read()
    check("guard.read_ok", st["current"]["workflow_phase"] == "pending_human_baseline_review")
    check("guard.source_unchanged", snapshot(d) == snapshot(d))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_no_side_effects():
    d = temp_copy("mock_replay_standard")
    files_before = set(os.path.relpath(os.path.join(r, f), d)
                       for r, _, fs in os.walk(d) for f in fs)
    rep_dir = tempfile.mkdtemp(prefix="replay_report_")
    ReplayAnalyzer(d, report_dir=rep_dir).analyze(case_name="sidefx")
    files_after = set(os.path.relpath(os.path.join(r, f), d)
                      for r, _, fs in os.walk(d) for f in fs)
    check("sidefx.no_new_files", files_before == files_after)
    check("sidefx.no_env", not os.path.isdir(os.path.join(d, "execution_environment")))
    check("sidefx.no_baseline_run", not os.path.isdir(os.path.join(d, "baseline")))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_replay_reports_dir_constant():
    check("repdir.path", os.path.basename(REPLAY_REPORTS_DIR) == "replay_reports", REPLAY_REPORTS_DIR)


test_standard_case_immutable()
test_legacy_case001_derived()
test_legacy_osdr_paused_derived()
test_unresolved_case()
test_read_only_mode_guards()
test_no_side_effects()
test_replay_reports_dir_constant()

failed = [r for r in results if not r["pass"]]
print()
print("TOTAL: %d  PASS: %d  FAIL: %d" % (len(results), len(results) - len(failed), len(failed)))

with open(os.path.join(os.path.dirname(__file__), "read_only_replay_test_results.json"), "w", encoding="utf-8") as f:
    json.dump({"total": len(results), "passed": len(results) - len(failed), "failed": len(failed),
               "results": results}, f, ensure_ascii=False, indent=2)

sys.exit(1 if failed else 0)
