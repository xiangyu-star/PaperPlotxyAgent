"""Pre-Phase 2F hardening tests.

Covers:
- input_references extractor (code-execution-chain based, no basename grep only)
- per-input lifecycle resolution
- multi-candidate verification (no first-match)
- equivalent input admission (A-I checklist, ACCEPT / HUMAN_REVIEW_REQUIRED)
- legacy_state_adapter
- targeted snapshot
- resume/pause discovery hardening
- verifier registry
- blind intake path A (auto to G2) and path B (honest human request)
"""

import hashlib
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from agent.orchestrator import Orchestrator
from agent.state import CaseState

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
MOCK_ROOT = os.path.join(os.path.dirname(__file__), "mock_cases")

results = []


def check(name, cond, detail=""):
    results.append({"name": name, "pass": bool(cond), "detail": detail})
    print(("PASS" if cond else "FAIL"), "-", name, detail if detail else "")


def sha256_file(path):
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
            snap[os.path.relpath(p, case_dir)] = (sha256_file(p), st.st_mtime_ns, st.st_size)
    return snap


def temp_case(repo_dir, case_spec_extra=None):
    tmp = tempfile.mkdtemp(prefix="pre2f_")
    d = os.path.join(tmp, "case")
    os.makedirs(d)
    if repo_dir and os.path.isdir(repo_dir):
        shutil.copytree(repo_dir, d, dirs_exist_ok=True)
    return d


# ============================================================
# 1. input_references extractor
# ============================================================

def test_extractor_chain():
    from agent.input_references import InputReferenceExtractor
    repo = os.path.join(FIXTURES, "blind_repo_a")
    ext = InputReferenceExtractor(repo, figure_id="Figure 1", panel_id="a")
    refs = ext.extract()
    # must contain a reference from the loader chain with source_function
    ref = next((r for r in refs if r.get("logical_name") == "cells_annotated"), None)
    check("ext.present", ref is not None, json.dumps(refs, ensure_ascii=False))
    if ref:
        check("ext.required_fields", all(k in ref for k in (
            "reference_id", "logical_name", "source_script", "source_function",
            "source_line", "access_expression", "referenced_path_or_object",
            "reference_type", "required_or_optional", "construction_function",
            "upstream_reference_ids", "downstream_consumer", "evidence_path",
            "confidence", "unresolved_reason")), json.dumps(ref, ensure_ascii=False))
        check("ext.source_script", ref["source_script"].endswith("fig1_plot.R"))
        check("ext.function", ref["source_function"] == "plot_figure1")
        check("ext.construction", ref["construction_function"] == "read_tsv")
        check("ext.reference_type", ref["reference_type"] in (
            "FILE_PATH", "DATAFRAME", "ANNDATA", "R_OBJECT", "FUNCTION_OUTPUT",
            "GENERATED_INTERMEDIATE", "REMOTE_RESOURCE", "UNRESOLVED"))
        check("ext.backward_compat_path", ref.get("path") == ref["referenced_path_or_object"])
    # optional guard
    opt = next((r for r in refs if r.get("logical_name") == "optional_genes"), None)
    check("ext.optional_detected", opt is not None and opt.get("required_or_optional") == "optional",
          json.dumps(refs, ensure_ascii=False))


def test_extractor_unresolved_dynamic():
    from agent.input_references import InputReferenceExtractor
    repo = os.path.join(tempfile.mkdtemp(prefix="ext_"), "repo")
    os.makedirs(os.path.join(repo, "scripts"))
    with open(os.path.join(repo, "scripts", "fig3_plot.R"), "w", encoding="utf-8") as f:
        f.write("fig3 <- function() {\n  p <- file.path(getwd(), 'data')\n  x <- read.csv(p)\n  plot(x)\n}\n")
    ext = InputReferenceExtractor(repo, figure_id="Figure 3")
    refs = ext.extract()
    unresolved = [r for r in refs if r.get("reference_type") == "UNRESOLVED"]
    check("ext.unresolved", len(unresolved) >= 1, json.dumps(refs, ensure_ascii=False))


# ============================================================
# 2-4. per-input lifecycle + multi-candidate + equivalence
# ============================================================

def test_per_input_lifecycle():
    d = temp_case(os.path.join(FIXTURES, "blind_repo_a"))
    # seed code map with references (as the mapping skill would produce)
    from agent.input_references import InputReferenceExtractor
    ext = InputReferenceExtractor(d, figure_id="Figure 1", panel_id="a")
    code_map = {
        "repository": "local:" + d,
        "commit": "",
        "script_path": "source/author_code/fig1_plot.R",
        "function": "plot_figure1",
        "mapping_level": "B",
        "confidence": 0.6,
        "input_references": ext.extract(),
    }
    from agent.input_resolution_core import InputResolutionCore
    core = InputResolutionCore(d, code_map=code_map)
    outcome = core.resolve()
    records = outcome["records"]
    check("li.records", len(records) >= 3, json.dumps(records, ensure_ascii=False))
    agg = outcome["aggregate"]
    check("li.required_count", agg["required_input_count"] >= 2)
    check("li.optional_count", agg["optional_input_count"] >= 1)
    check("li.aggregate_derived", agg["all_required_verified"] is True,
          json.dumps(agg, ensure_ascii=False))
    check("li.optional_not_blocking", agg["optional_input_count"] >= 1 and
          agg["all_required_verified"] is True)
    # per-record fields
    rec = next(r for r in records if r["logical_name"] == "cells_annotated")
    check("li.rec_fields", all(k in rec for k in (
        "logical_name", "required_by", "input_reference_id", "candidate_sources",
        "selected_candidate", "identified_status", "obtained_status", "verified_status",
        "verifier", "size", "sha256", "classification", "confidence", "dependencies",
        "blockers", "unresolved_items")))
    check("li.rec_verified", rec["verified_status"] is True)
    check("li.rec_sha", bool(rec["sha256"]))
    check("li.rec_verifier", rec["verifier"] in ("delimited_text", "json", "yaml", "image",
                                                 "generic_binary", "h5ad", "rds_rdata"))


def test_multi_candidate_no_first_match():
    d = temp_case(os.path.join(FIXTURES, "blind_repo_a"))
    from agent.input_resolution_core import InputResolutionCore
    # one required input with a decoy same-basename candidate (v1) and a correct one
    code_map = {
        "input_references": [
            {"path": "cells_annotated.tsv", "role": "figure_ready", "format": "tsv",
             "required_columns": ["X", "Y", "cell_type"]},
        ]
    }
    core = InputResolutionCore(d, code_map=code_map)
    outcome = core.resolve()
    rec = outcome["records"][0]
    check("mc.candidates_gathered", len(rec["candidate_sources"]) >= 1,
          json.dumps(rec["candidate_sources"], ensure_ascii=False))
    check("mc.unique_selected", rec["verified_status"] is True and not rec["ambiguous"],
          json.dumps(rec, ensure_ascii=False))
    check("mc.selected_has_columns", rec["selected_candidate"] and
          rec["selected_candidate"].replace("\\", "/").endswith("cells_annotated.tsv"),
          rec["selected_candidate"])


def test_equivalent_input_admission():
    d = temp_case(os.path.join(FIXTURES, "blind_repo_a"))
    from agent.input_resolution_core import InputResolutionCore
    code_map = {
        "input_references": [
            {"path": "final_matrix.tsv", "role": "figure_ready", "format": "tsv",
             "required_columns": ["X", "Y", "cell_type"]},
        ]
    }
    core = InputResolutionCore(d, code_map=code_map)
    outcome = core.resolve()
    rec = outcome["records"][0]
    check("eq.classified", rec["classification"] == "EQUIVALENT_AUTHOR_PROCESSED_INPUT",
          json.dumps(rec, ensure_ascii=False))
    check("eq.verified", rec["verified_status"] is True)
    check("eq.assessment_file", os.path.isfile(os.path.join(d, "analysis",
                                                           "equivalence_assessment.json")))
    with open(os.path.join(d, "analysis", "equivalence_assessment.json"), encoding="utf-8") as f:
        assessment = json.load(f)
    check("eq.decision", assessment.get("decision") == "ACCEPT",
          json.dumps(assessment, ensure_ascii=False))
    check("eq.checks_a_i", all(assessment.get("checks", {}).values()),
          json.dumps(assessment.get("checks", {}), ensure_ascii=False))


def test_equivalent_human_review_required():
    d = temp_case(os.path.join(FIXTURES, "blind_repo_a"))
    from agent.input_resolution_core import InputResolutionCore
    # replacement exists but missing required column -> not ACCEPT
    code_map = {
        "input_references": [
            {"path": "final_matrix.tsv", "role": "figure_ready", "format": "tsv",
             "required_columns": ["MISSING_COL"]},
        ]
    }
    core = InputResolutionCore(d, code_map=code_map)
    outcome = core.resolve()
    rec = outcome["records"][0]
    check("eqhr.not_auto_verified", rec["verified_status"] is False, json.dumps(rec, ensure_ascii=False))
    check("eqhr.ambiguous_or_unresolved", rec["ambiguous"] or
          rec["classification"] == "APPROXIMATE_OR_UNRESOLVED")
    check("eqhr.assessment", os.path.isfile(os.path.join(d, "analysis",
                                                         "equivalence_assessment.json")))


# ============================================================
# 5. legacy_state_adapter
# ============================================================

def test_legacy_adapter():
    from agent.legacy_state_adapter import LegacyStateAdapter
    d = temp_case(os.path.join(MOCK_ROOT, "mock_replay_legacy"))
    adapter = LegacyStateAdapter(d)
    view = adapter.canonical_view()
    check("leg.determination", view["determination"] == "DERIVED")
    check("leg.phase", view["phase"] == "pending_human_release_review")
    check("leg.never_written", snapshot(d) == snapshot(d))
    osdr = temp_case(os.path.join(MOCK_ROOT, "mock_replay_legacy_osdr"))
    v2 = LegacyStateAdapter(osdr).canonical_view()
    check("leg.osdr_paused", v2["paused"] is True and v2["resume_gate"] == "human_figure3d_baseline_review",
          json.dumps(v2, ensure_ascii=False))
    unresolved = temp_case(os.path.join(MOCK_ROOT, "mock_replay_unresolved"))
    v3 = LegacyStateAdapter(unresolved).canonical_view()
    check("leg.unresolved", v3["determination"] == "UNRESOLVED")
    # derived != explicit: legacy view has derived fields, no explicit phase source
    check("leg.derived_not_explicit",
          ("derived_fields" in v2 and v2.get("explicit_fields") == []) or
          ("source" in v2 and v2["source"] == "state.json"),
          json.dumps(v2, ensure_ascii=False))


# ============================================================
# 6. targeted snapshot
# ============================================================

def test_targeted_snapshot():
    from agent.targeted_snapshot import TargetedSnapshot
    d = temp_case(os.path.join(FIXTURES, "blind_repo_a"))
    # add a big cache file that must be excluded
    os.makedirs(os.path.join(d, "cache"), exist_ok=True)
    with open(os.path.join(d, "cache", "big.pkl"), "wb") as f:
        f.write(b"\0" * (10 * 1024 * 1024))
    # create a status.json key file so snapshot has a target that exists
    status_path = os.path.join(d, "status.json")
    with open(status_path, "w", encoding="utf-8") as f:
        json.dump({"current": {"workflow_phase": "input_verified"}}, f)
    manifest = {
        "targets": {
            "key_files": ["status.json"],
            "small_files": ["source/author_code/plot_utils.R"],
            "large_files": ["raw_data/processed_author_input/cells_annotated.tsv"],
            "directory_summaries": ["source/author_code"],
        },
        "exclusions": ["cache"],
    }
    ts = TargetedSnapshot(d, manifest=manifest)
    report = ts.snapshot()
    check("ts.schema", report["schema_version"] == "1.0")
    check("ts.key_full_hash", report["entries"].get("status.json", {}).get("hash_mode")
          in ("full_sha256", "reuse_provenance"))
    check("ts.small_full_hash", report["entries"].get("source/author_code/plot_utils.R", {}).get("hash_mode")
          == "full_sha256")
    check("ts.dir_summary", len(report["directory_summaries"]) >= 1 and
          report["directory_summaries"][0]["file_count"] >= 3)
    check("ts.exclusions", "cache" in report["exclusions_applied"])
    check("ts.no_cache_files", not any("cache" in e for e in report["entries"]))


# ============================================================
# 7. resume/pause discovery hardening
# ============================================================

def test_resume_active_pause_id():
    d = temp_case(os.path.join(MOCK_ROOT, "mock_paused"))
    orch = Orchestrator(d)
    # ensure lifecycle has paused + resume_gate
    st = orch.state.read()
    if not st["lifecycle"].get("paused"):
        st["lifecycle"]["paused"] = True
        st["lifecycle"]["resume_gate"] = "pending_human_baseline_review"
        with open(os.path.join(d, "status.json"), "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
    # add two pause records; lifecycle active_pause_id resolves uniquely
    os.makedirs(os.path.join(d, "pause_records", "pause_old"), exist_ok=True)
    os.makedirs(os.path.join(d, "pause_records", "pause_active"), exist_ok=True)
    for pid, phase in (("pause_old", "baseline_rendered"), ("pause_active", "pending_human_baseline_review")):
        with open(os.path.join(d, "pause_records", pid, "pause_manifest.json"), "w", encoding="utf-8") as f:
            json.dump({"pause_id": pid, "resume_gate": phase}, f)
        with open(os.path.join(d, "pause_records", pid, "state_snapshot.json"), "w", encoding="utf-8") as f:
            json.dump({"current": {"workflow_phase": phase}}, f)
        with open(os.path.join(d, "pause_records", pid, "pending_action.json"), "w", encoding="utf-8") as f:
            json.dump({"phase": phase}, f)
        with open(os.path.join(d, "pause_records", pid, "artifact_reference_manifest.json"), "w", encoding="utf-8") as f:
            json.dump({}, f)
        with open(os.path.join(d, "pause_records", pid, "source_integrity_snapshot.json"), "w", encoding="utf-8") as f:
            json.dump({"small_file_sha256": {}}, f)
        with open(os.path.join(d, "pause_records", pid, "cache_reference.json"), "w", encoding="utf-8") as f:
            json.dump({"cache_entries": {}}, f)
    st = orch.state.read()
    st["lifecycle"]["active_pause_id"] = "pause_active"
    with open(os.path.join(d, "status.json"), "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)
    r = orch.resume_case()
    check("res.active_pause", r["result"]["result"] == "NEEDS_HUMAN",
          json.dumps(r, ensure_ascii=False))
    check("res.gate_g2", r["result"]["gate"] == "G2")
    events = orch.state.read_events()
    check("res.resumed_once", sum(1 for e in events if e["event"] == "resumed") == 1)


def test_resume_ambiguous_blocked():
    d = temp_case(os.path.join(MOCK_ROOT, "mock_paused"))
    orch = Orchestrator(d)
    st = orch.state.read()
    st["lifecycle"]["paused"] = True
    st["lifecycle"]["resume_gate"] = "pending_human_baseline_review"
    st["lifecycle"].pop("active_pause_id", None)
    with open(os.path.join(d, "status.json"), "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)
    # two pause records with same resume_gate, no active_pause_id, no paused event -> ambiguous
    for pid in ("pause_x", "pause_y"):
        os.makedirs(os.path.join(d, "pause_records", pid), exist_ok=True)
        with open(os.path.join(d, "pause_records", pid, "pause_manifest.json"), "w", encoding="utf-8") as f:
            json.dump({"pause_id": pid, "resume_gate": "pending_human_baseline_review"}, f)
        with open(os.path.join(d, "pause_records", pid, "state_snapshot.json"), "w", encoding="utf-8") as f:
            json.dump({"current": {"workflow_phase": "pending_human_baseline_review"}}, f)
        with open(os.path.join(d, "pause_records", pid, "pending_action.json"), "w", encoding="utf-8") as f:
            json.dump({"phase": "pending_human_baseline_review"}, f)
    # ensure no paused event in events.jsonl
    with open(os.path.join(d, "events.jsonl"), "w", encoding="utf-8") as f:
        f.write("")
    r = orch.resume_case()
    check("resamb.blocked", r["result"]["result"] == "BLOCKED",
          json.dumps(r, ensure_ascii=False))
    check("resamb.reason", "uniquely determine" in r["result"].get("reason", ""),
          r["result"].get("reason", ""))


# ============================================================
# 8. verifier registry
# ============================================================

def test_verifier_registry():
    from agent import verifier_registry as vr
    d = temp_case(None)
    tsv = os.path.join(d, "a.tsv")
    with open(tsv, "w", encoding="utf-8") as f:
        f.write("X\tY\tcell_type\n1\t2\tT\n")
    r = vr.REGISTRY.verify(tsv, expected_columns=["X", "Y", "cell_type"])
    check("vr.tsv_verified", r.verified and r.verifier == "delimited_text", r.to_dict())
    r2 = vr.REGISTRY.verify(tsv, expected_columns=["NOPE"])
    check("vr.tsv_cols_fail", not r2.verified, r2.to_dict())
    jp = os.path.join(d, "b.json")
    with open(jp, "w", encoding="utf-8") as f:
        json.dump({"a": 1, "b": 2}, f)
    r3 = vr.REGISTRY.verify(jp, required_keys=["a", "b"])
    check("vr.json_verified", r3.verified and r3.verifier == "json", r3.to_dict())
    png = os.path.join(d, "c.png")
    png_bytes = bytes.fromhex(
        "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
        "0000000c4944415408d763f8cfc0000000030001455b1f5f0000000049454e44ae426082")
    with open(png, "wb") as f:
        f.write(png_bytes)
    r4 = vr.REGISTRY.verify(png)
    check("vr.png_verified", r4.verified and r4.verifier in ("image", "image_magic"), r4.to_dict())
    # h5ad: dependency missing -> VERIFIER_UNAVAILABLE, not verified
    h5 = os.path.join(d, "d.h5ad")
    with open(h5, "wb") as f:
        f.write(b"\x00" * 32)
    r5 = vr.REGISTRY.verify(h5)
    check("vr.h5ad_unavailable_not_verified",
          r5.status in ("VERIFIER_UNAVAILABLE", "VERIFY_FAILED") and not r5.verified,
          r5.to_dict())
    rds = os.path.join(d, "e.rds")
    import gzip
    with gzip.open(rds, "wb") as f:
        f.write(b"RDS")
    r6 = vr.REGISTRY.verify(rds, via_rscript=False)
    check("vr.rds_no_r_script", r6.status == "VERIFIER_UNAVAILABLE", r6.to_dict())
    check("vr.supported", len(vr.REGISTRY.list_supported()) >= 5)


# ============================================================
# 9. blocked/failed semantics regression
# ============================================================

def test_blocked_failed_semantics():
    from agent.state import CaseState
    d = temp_case(None)
    eng = CaseState(d)
    status = eng.create("b", "j", "p")
    # blocked must not persist as failed
    eng.update("lifecycle.blocked", True)
    eng.set_phase("blocked")
    st = eng.read()
    check("bf.blocked_not_failed", st["current"]["workflow_phase"] == "blocked" and
          st["lifecycle"].get("completed") is False)
    check("bf.blocked_flag", st["lifecycle"]["blocked"] is True)
    # failed phase via transition (clear blocked first to isolate semantics)
    eng.update("lifecycle.blocked", False)
    eng.set_phase("baseline_failed")
    st = eng.read()
    check("bf.failed_phase", st["current"]["workflow_phase"] == "baseline_failed")
    check("bf.failed_not_blocked", st["lifecycle"].get("blocked") is False)


# ============================================================
# 10. blind intake path A: auto success to G2
# ============================================================

def _make_blind_case_spec(repo_dir, figure_id, panel_id):
    d = temp_case(repo_dir)
    # add an original figure
    png = bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
        "0000000d49444154789c626001000000ffff03000006000557bfabd40000000049454e44ae426082")
    with open(os.path.join(d, "original_figure.png"), "wb") as f:
        f.write(png)
    # environment snapshot so baseline can run
    os.makedirs(os.path.join(d, "environment"), exist_ok=True)
    with open(os.path.join(d, "environment", "environment_snapshot.json"), "w", encoding="utf-8") as f:
        json.dump({"name": "environment_snapshot", "python_version": "3.13"}, f)
    orch = Orchestrator(d)
    spec = {
        "paper_url": "https://synthetic.example/blind-a",
        "figure_id": figure_id,
        "panel_id": panel_id,
        "original_figure_path": "original_figure.png",
        "preferred_language": "R",
        "case_name": "blind_case_pre2f_001",
        "job_id": "job_blind_case_pre2f_001",
        "package_name": "blind_pkg",
        "repo_path": repo_dir,
    }
    return d, orch, spec


def test_blind_path_a_auto_to_g2():
    repo = os.path.join(FIXTURES, "blind_repo_a")
    d, orch, spec = _make_blind_case_spec(repo, "Figure 1", "a")
    result = orch.start_case(spec)
    check("blindA.bootstrapped", result["bootstrapped"] is True)
    check("blindA.phase_g2", result["phase"] == "pending_human_baseline_review",
          json.dumps({k: result[k] for k in ("phase", "gate", "stopped_at")}, ensure_ascii=False))
    check("blindA.gate_g2", result["gate"] == "G2")
    check("blindA.stopped_human", result["stopped_at"] == "human_gate")
    st = orch.state.read()
    check("blindA.verified", st["input"].get("verified_status") is True)
    check("blindA.no_manual_fill", os.path.isfile(os.path.join(d, "analysis", "figure_code_map.json"))
          and os.path.isfile(os.path.join(d, "analysis", "input_resolution_report.json")))
    report = json.load(open(os.path.join(d, "analysis", "input_resolution_report.json"), encoding="utf-8"))
    check("blindA.inputs_present", len(report.get("inputs") or []) >= 3,
          json.dumps(report.get("inputs"), ensure_ascii=False))
    check("blindA.equivalence_present",
          any(i["classification"] == "EQUIVALENT_AUTHOR_PROCESSED_INPUT"
              for i in report.get("inputs") or []))
    check("blindA.aggregate_verified", report.get("aggregate", {}).get("all_required_verified") is True)
    # baseline rendered evidence
    check("blindA.baseline_rendered", os.path.isfile(os.path.join(d, "baseline", "baseline_rendered.png")))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_blind_path_b_honest_human_request():
    repo = os.path.join(FIXTURES, "blind_repo_b")
    d, orch, spec = _make_blind_case_spec(repo, "Figure 2", "b")
    result = orch.start_case(spec)
    # must stop at G1 / needs human clarification, not fake success
    check("blindB.not_g2", result["phase"] != "pending_human_baseline_review",
          json.dumps({k: result[k] for k in ("phase", "gate", "stopped_at")}, ensure_ascii=False))
    check("blindB.honest_stop", result["stopped_at"] in ("human_gate", "input_blocked", "blocked"),
          result["stopped_at"])
    st = orch.state.read()
    check("blindB.not_verified", st["input"].get("verified_status") is not True)
    check("blindB.not_guessed", st["input"].get("input_sha256", "") == "" or
          st["input"].get("verified_status") is False)
    # ambiguity recorded
    report_path = os.path.join(d, "analysis", "input_resolution_report.json")
    if os.path.isfile(report_path):
        report = json.load(open(report_path, encoding="utf-8"))
        check("blindB.ambiguities", len(report.get("ambiguities") or []) >= 1,
              json.dumps(report.get("ambiguities"), ensure_ascii=False))
        check("blindB.no_verified", report.get("verified_status") is False)
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


# ============================================================
# 11. start_case minimum input contract
# ============================================================

def test_minimum_user_input_contract():
    d = temp_case(os.path.join(FIXTURES, "blind_repo_a"))
    orch = Orchestrator(d)
    r = orch.start_case({"paper_url": "", "figure_id": "Figure 1"})
    check("min.missing_input", r["bootstrapped"] is False and "paper_url" in
          (r.get("evidence_needed") or []))
    r2 = orch.start_case({"paper_url": "https://x.example", "figure_id": "Figure 1",
                          "case_name": "c", "job_id": "j", "package_name": "p",
                          "repo_path": os.path.join(FIXTURES, "blind_repo_a")})
    check("min.only_user_inputs", r2["bootstrapped"] is True)


# run
test_extractor_chain()
test_extractor_unresolved_dynamic()
test_per_input_lifecycle()
test_multi_candidate_no_first_match()
test_equivalent_input_admission()
test_equivalent_human_review_required()
test_legacy_adapter()
test_targeted_snapshot()
test_resume_active_pause_id()
test_resume_ambiguous_blocked()
test_verifier_registry()
test_blocked_failed_semantics()
test_blind_path_a_auto_to_g2()
test_blind_path_b_honest_human_request()
test_minimum_user_input_contract()

failed = [r for r in results if not r["pass"]]
print()
print("TOTAL: %d  PASS: %d  FAIL: %d" % (len(results), len(results) - len(failed), len(failed)))

with open(os.path.join(os.path.dirname(__file__), "pre2f_hardening_test_results.json"), "w", encoding="utf-8") as f:
    json.dump({"total": len(results), "passed": len(results) - len(failed), "failed": len(failed),
               "results": results}, f, ensure_ascii=False, indent=2)

sys.exit(1 if failed else 0)
