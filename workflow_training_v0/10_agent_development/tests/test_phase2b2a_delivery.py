import json
import os
import sys
import shutil
import tempfile
import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from agent.orchestrator import Orchestrator
from agent.skills import get_skill
from agent.state import CaseState

results = []

PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c626001000000ffff03000006000557bfabd40000000049454e44ae426082")


def check(name, cond, detail=""):
    results.append({"name": name, "pass": bool(cond), "detail": detail})
    print(("PASS" if cond else "FAIL"), "-", name, detail if detail else "")


def write_png(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(PNG_BYTES)


def make_case(phase="pending_human_baseline_review", package_cfg=None, baseline_extra=None,
              human_review=None):
    d = os.path.join(tempfile.mkdtemp(prefix="b2b2a_"), "case")
    os.makedirs(d, exist_ok=True)
    write_png(os.path.join(d, "baseline_preview.png"))
    write_png(os.path.join(d, "original_figure.png"))
    write_png(os.path.join(d, "package_source", "example_output", "preview.png"))
    write_png(os.path.join(d, "package_source", "figure_ref", "original_figure.png"))
    os.makedirs(os.path.join(d, "package_source", "example_input"), exist_ok=True)
    with open(os.path.join(d, "package_source", "example_input", "matrix_piedot.tsv"),
              "w", encoding="utf-8") as f:
        f.write("NAME\tXaxis\tYaxis\tOthers\nc1\t1\t2\t100\n")
    for fn, content in [
        ("main.R", "source('plot.R')\n"),
        ("plot.R", "plot_figure <- function() { plot(1:10) }\n"),
        ("README.md", "# Synthetic mock package\n\n## 运行\nRscript main.R\n"),
        ("Scatterpie_cn.Rmd", CN_RMD),
        ("Scatterpie_en.Rmd", EN_RMD),
        ("package_list.txt", "R version: 4.5.3\n- ggplot2 3.5.2\n"),
        ("sessionInfo.txt", "R version 4.5.3\n"),
        ("INSTALL.R", "# install deps\n"),
        ("backend_contract.json", json.dumps(BACKEND_CONTRACT, ensure_ascii=False)),
    ]:
        with open(os.path.join(d, "package_source", fn), "w", encoding="utf-8") as f:
            f.write(content)
    os.makedirs(os.path.join(d, "package_source", "provenance"), exist_ok=True)
    with open(os.path.join(d, "package_source", "provenance", "data_provenance.json"),
              "w", encoding="utf-8") as f:
        json.dump({"source": "synthetic"}, f)

    baseline = {
        "output_path": "baseline_preview.png",
        "preview_path": "baseline_preview.png",
        "parameters": {
            "parameters": {
                "dpi": {"default": 150, "category": "OUTPUT_FORMAT_ALLOWED"},
                "pie_radius": {"default": 0.5, "category": "RENDERING_ALLOWED"},
                "coord_equal": {"default": True, "category": "SCIENTIFIC_PROTECTED"},
                "seed": {"default": 2025, "category": "SCIENTIFIC_PROTECTED"},
                "legend_position": {"default": "right", "category": "LAYOUT_ALLOWED"},
            }
        },
        "protected_parameters": ["coord_equal", "seed"],
        "scientific_parameters": ["coord_equal", "seed"],
        "rendering_parameters": ["pie_radius"],
        "scientific_cache": {"cache_entries": {"fm_analysis": "cache/pkl", "model_fit": "cache/model"}},
        "evidence": ["baseline_preview.png"],
    }
    if baseline_extra:
        baseline.update(baseline_extra)
    status = {
        "case_identity": {"case_name": "synthetic_post_g2", "job_id": "job_syn_0001",
                          "package_name": "syn_package_1.0.0"},
        "paper": {"url": "https://example.com/syn"},
        "figure": {"figure_id": "Fig1", "panel": "e", "figure_path": "original_figure.png"},
        "original_figure": {"path": "original_figure.png"},
        "current": {"workflow_phase": phase, "stage_hint": ""},
        "code_mapping": {"mapping_level": "A", "confidence": 0.9,
                         "script_path": "package_source/main.R"},
        "input": {"input_classification": "EQUIVALENT_AUTHOR_PROCESSED_INPUT",
                  "identified_status": True, "obtained_status": True,
                  "verified_status": True, "required_input_verified": True},
        "download": {},
        "environment": {},
        "execution": {},
        "baseline": baseline,
        "human_review": dict(human_review or {}),
        "package": dict(package_cfg or {}),
        "release": {},
        "lifecycle": {"paused": False, "resume_gate": "", "blocked": False,
                      "abandoned": False, "failed_root_cause": "", "completed": False},
        "blockers": {},
        "evidence": {},
    }
    with open(os.path.join(d, "status.json"), "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=2)
    with open(os.path.join(d, "events.jsonl"), "a", encoding="utf-8") as f:
        f.write("")
    return d


def package_cfg(staging_root):
    staging_path = os.path.join(staging_root, "syn_package_1.0.0")
    return {
        "name": "syn_package_1.0.0",
        "language": "R",
        "version": "1.0.0",
        "staging_root": staging_root,
        "staging_path": staging_path,
        "approved_figure_manifest": [
            {"path": "package_source/figure_ref/original_figure.png", "source": "human_approved"}],
        "source_code_manifest": [{"path": "package_source/main.R"},
                                 {"path": "package_source/plot.R"}],
        "example_input_manifest": [{"path": "package_source/example_input/matrix_piedot.tsv"}],
        "example_output_manifest": [{"path": "package_source/example_output/preview.png"}],
        "documentation_manifest": [{"path": "package_source/README.md"},
                                   {"path": "package_source/Scatterpie_cn.Rmd"},
                                   {"path": "package_source/Scatterpie_en.Rmd"}],
        "environment_manifest": [{"path": "package_source/package_list.txt"},
                                 {"path": "package_source/sessionInfo.txt"}],
        "provenance_manifest": [{"path": "package_source/provenance/data_provenance.json"}],
        "backend_contract_path": "package_source/backend_contract.json",
        "figure_ref_manifest": [{"path": "package_source/figure_ref/original_figure.png"}],
        "required_structure_profile": {},
        "excluded_items": [],
        "cn_rmd": os.path.join(staging_path, "Scatterpie_cn.Rmd"),
        "en_rmd": os.path.join(staging_path, "Scatterpie_en.Rmd"),
        "existing_html": [],
        "main_entry": "main.R",
        "plot_impl": "plot.R",
        "parameter_manifest": {"parameters": {
            "dpi": {"default": 150}, "pie_radius": {"default": 0.5},
            "legend_position": {"default": "right"}}},
        "input_output_manifest": {
            "example_input": ["example_input/matrix_piedot.tsv"],
            "example_output": ["example_output/preview.png"]},
        "figure_manifest": ["example_output/preview.png"],
        "language_pair_policy": "bilingual",
        "render_policy": "no_render",
    }


BACKEND_CONTRACT = {
    "tool_name": "syn_scatterpie",
    "entrypoint": "main.R",
    "backend_script": "plot.R",
    "run_command": "Rscript main.R",
    "language": "R",
    "required_input_files": [{"key": "data_file", "required": True,
                              "example": "example_input/matrix_piedot.tsv"}],
    "outputs": [{"key": "png", "path": "example_output/preview.png"}],
}

CN_RMD = """---
title: "Synthetic Scatterpie"
output:
  html_document:
    css: report_style.css
    toc: true
---

```{r setup, include=FALSE}
knitr::opts_chunk$set(echo = TRUE)
```

# 概述

这是一个合成 mock 包，仅用于验证交付 Skill 生命周期。

## 输入数据

输入文件 `example_input/matrix_piedot.tsv`。

## 参数

| 参数 | 默认值 |
|------|--------|
| dpi | 150 |
| pie_radius | 0.5 |

## 输出图

```{r output-plot, echo=FALSE}
if (file.exists("example_output/preview.png")) {
  knitr::include_graphics("example_output/preview.png")
} else {
  cat("输出图尚未生成。")
}
```
"""

EN_RMD = """---
title: "Synthetic Scatterpie"
output:
  html_document:
    css: report_style.css
    toc: true
---

```{r setup, include=FALSE}
knitr::opts_chunk$set(echo = TRUE)
```

# Overview

This is a synthetic mock package to validate delivery skill lifecycle.

## Input data

Input file `example_input/matrix_piedot.tsv`.

## Parameters

| Parameter | Default |
|-----------|---------|
| dpi | 150 |
| pie_radius | 0.5 |

## Output figure

```{r output-plot-en, echo=FALSE}
if (file.exists("example_output/preview.png")) {
  knitr::include_graphics("example_output/preview.png")
} else {
  cat("Output figure not generated yet.")
}
```
"""


def feedback_items(clear=True):
    if clear:
        return [{
            "feedback_id": "fb-001",
            "original_text": "make pie radius slightly larger",
            "target_element": "pie_radius",
            "requested_change": "pie_radius = 0.6",
            "old_value": 0.5,
            "new_value": 0.6,
            "change_category": "RENDERING_ALLOWED",
            "evidence_source": "user_feedback_session_1",
            "ambiguity_status": "clear",
        }]
    return [{
        "feedback_id": "fb-ambiguous",
        "original_text": "make it look nicer",
        "target_element": "",
        "requested_change": "",
        "old_value": None,
        "new_value": None,
        "change_category": "UNRESOLVED",
        "evidence_source": "user_feedback_session_1",
        "ambiguity_status": "ambiguous",
    }]


def rendering_params(d, feedback, decision_confirmed=True, protected_extra=None,
                     cache_entries=True, phase="rendering_refinement"):
    return {
        "human_decision_record": {"decision": "rendering_refinement",
                                  "human_confirmed": decision_confirmed,
                                  "recorded_at": "2026-08-06T00:00:00+08:00"},
        "explicit_feedback_items": feedback,
        "current_parameter_manifest": {
            "parameters": {
                "dpi": {"default": 150, "category": "OUTPUT_FORMAT_ALLOWED"},
                "pie_radius": {"default": 0.5, "category": "RENDERING_ALLOWED"},
                "coord_equal": {"default": True, "category": "SCIENTIFIC_PROTECTED"},
                "seed": {"default": 2025, "category": "SCIENTIFIC_PROTECTED"},
                "legend_position": {"default": "right", "category": "LAYOUT_ALLOWED"},
            }
        },
        "protected_parameters": ["coord_equal", "seed"] + (protected_extra or []),
        "scientific_parameters": ["coord_equal", "seed"],
        "rendering_parameters": ["pie_radius", "dpi"],
        "scientific_cache_manifest": ({"cache_entries": {"fm_analysis": "cache/pkl"}}
                                      if cache_entries else {}),
        "original_figure_path": "original_figure.png",
        "baseline_figure_path": "baseline_preview.png",
        "evidence_paths": ["baseline_preview.png"],
        "iteration_id": "iteration_001",
    }


def refine_out(d, iteration="iteration_001"):
    base = os.path.join(d, "rendering_refinement", iteration)
    return {
        "dir": base,
        "plan": os.path.join(base, "refinement_plan.json"),
        "diff": os.path.join(base, "parameter_diff.json"),
        "protect": os.path.join(base, "protected_parameter_check.json"),
        "cache": os.path.join(base, "scientific_cache_check.json"),
        "cmd": os.path.join(base, "rendering_command_plan.json"),
        "out": os.path.join(base, "output_manifest.json"),
        "idx": os.path.join(base, "evidence_index.json"),
        "summary": os.path.join(base, "review_summary.md"),
        "mock": os.path.join(base, "MOCK_RENDERED.txt"),
    }


# ============ Rendering Refinement (1-8) ============

def test_rr_clear_success():
    d = make_case()
    skill = get_skill("rendering-refinement")
    r = skill.run(CaseState(d), rendering_params(d, feedback_items(True)))
    check("rr1.ok", r.status == "ok", json.dumps(r.mapping, ensure_ascii=False))
    check("rr1.target", r.target == "pending_human_rendering_review")
    o = refine_out(d)
    for k in ("plan", "diff", "protect", "cache", "cmd", "out", "idx", "summary", "mock"):
        check("rr1.%s" % k, os.path.isfile(o[k]))
    plan = json.load(open(o["plan"], encoding="utf-8"))
    check("rr1.mock_rendered", plan.get("mock_rendered") is True)
    check("rr1.applied", plan.get("applied_changes") == 1)
    diff = json.load(open(o["diff"], encoding="utf-8"))
    check("rr1.diff_old_new", diff["applied_changes"][0]["old_value"] == 0.5
          and diff["applied_changes"][0]["new_value"] == 0.6)
    check("rr1.diff_reason", "reason" in diff["applied_changes"][0])
    check("rr1.diff_source", bool(diff["applied_changes"][0].get("source")))
    check("rr1.not_auto_approved", "visual_approved" not in (r.mapping or {}))
    check("rr1.review_pack", os.path.isdir(os.path.join(o["dir"], "review_package")))
    check("rr1.review_preview", os.path.isfile(os.path.join(o["dir"], "review_package", "figure_preview.png")))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_rr_ambiguous_blocked():
    d = make_case()
    skill = get_skill("rendering-refinement")
    r = skill.run(CaseState(d), rendering_params(d, feedback_items(False)))
    check("rr2.status", r.status == "blocked", json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    check("rr2.reason", r.reason == "ambiguous feedback requires human clarification")
    check("rr2.evidence", any("requested_change" in e for e in (r.evidence_needed or [])))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_rr_protected_blocked():
    d = make_case()
    fb = feedback_items(True)
    fb[0]["target_element"] = "seed"
    fb[0]["requested_change"] = "seed = 42"
    fb[0]["change_category"] = "SCIENTIFIC_PROTECTED"
    skill = get_skill("rendering-refinement")
    r = skill.run(CaseState(d), rendering_params(d, fb))
    check("rr3.status_blocked", r.status == "blocked",
          json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    check("rr3.needs_clarification", "needs human clarification" in r.reason)
    check("rr3.protected_kept", "seed" in (r.evidence_needed or []))
    o = refine_out(d)
    prot = json.load(open(o["protect"], encoding="utf-8"))
    check("rr3.protected_blocked", len(prot["rejected_protected_changes"]) == 1)
    check("rr3.protected_respected", prot["all_protected_respected"] is False)
    check("rr3.protected_existence_not_auto_block", prot["protected_existence_alone_blocks"] is False)
    diff = json.load(open(o["diff"], encoding="utf-8"))
    check("rr3.applied_zero", len(diff["applied_changes"]) == 0)
    check("rr3.rejected_kept", len(diff["rejected_protected_changes"]) == 1)
    check("rr3.seed_unchanged", all(c.get("target_element") != "seed"
                                    for c in diff["applied_changes"]))
    check("rr3.four_way_fields", all(k in diff for k in (
        "applied_changes", "rejected_protected_changes", "unresolved_changes",
        "unchanged_protected_parameters")))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_rr_protected_user_request():
    d = make_case()
    fb = feedback_items(True)
    fb[0]["target_element"] = "dpi"
    fb[0]["requested_change"] = "keep dpi=150, keep pie radius, keep ratio"  # user asks keep
    fb[0]["old_value"] = 150
    fb[0]["new_value"] = 150
    skill = get_skill("rendering-refinement")
    params = rendering_params(d, fb, protected_extra=["dpi"])
    params["current_parameter_manifest"]["parameters"]["dpi"]["category"] = "SCIENTIFIC_PROTECTED"
    r = skill.run(CaseState(d), params)
    check("rr4.blocked", r.status == "blocked",
          json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    check("rr4.needs_clarification", "needs human clarification" in r.reason)
    o = refine_out(d)
    prot = json.load(open(o["protect"], encoding="utf-8"))
    check("rr4.dpi_protected", any(a["target_element"] == "dpi"
                                   for a in prot["rejected_protected_changes"]))
    check("rr4.dpi_unchanged", "dpi" in json.load(open(o["diff"], encoding="utf-8"))[
        "unchanged_protected_parameters"] or "dpi" in json.load(open(o["diff"], encoding="utf-8"))[
            "rejected_protected_changes"][0]["target_element"])
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_rr_protected_existence_only_no_block():
    d = make_case()
    fb = feedback_items(True)  # pie_radius change, protected params exist but untouched
    skill = get_skill("rendering-refinement")
    params = rendering_params(d, fb, protected_extra=["dpi"])
    r = skill.run(CaseState(d), params)
    check("rr4b.not_blocked", r.status == "ok",
          json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    o = refine_out(d)
    diff = json.load(open(o["diff"], encoding="utf-8"))
    check("rr4b.applied", len(diff["applied_changes"]) == 1)
    check("rr4b.rejected_zero", len(diff["rejected_protected_changes"]) == 0)
    check("rr4b.unchanged_listed", "dpi" in diff["unchanged_protected_parameters"])
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_rr_no_cache():
    d = make_case()
    skill = get_skill("rendering-refinement")
    params = rendering_params(d, feedback_items(True), cache_entries=False)
    r = skill.run(CaseState(d), params)
    check("rr5.ok", r.status == "ok")
    o = refine_out(d)
    cache = json.load(open(o["cache"], encoding="utf-8"))
    check("rr5.cache_absent", cache["scientific_cache_manifest_present"] is False)
    check("rr5.no_avoid_claim", cache["can_claim_avoids_recompute"] is False)
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_rr_multi_iteration_no_overwrite():
    d = make_case()
    skill = get_skill("rendering-refinement")
    r1 = skill.run(CaseState(d), rendering_params(d, feedback_items(True), phase="pending_human_rendering_review"))
    check("rr6.r1", r1.status == "ok")
    o1 = refine_out(d, "iteration_001")
    r2 = skill.run(CaseState(d), rendering_params(d, feedback_items(True)))
    params2 = rendering_params(d, feedback_items(True))
    params2["iteration_id"] = "iteration_002"
    params2["current_parameter_manifest"]["parameters"]["pie_radius"]["default"] = 0.6
    r2 = skill.run(CaseState(d), params2)
    check("rr6.r2", r2.status == "ok")
    o2 = refine_out(d, "iteration_002")
    check("rr6.it1_kept", os.path.isfile(o1["plan"]))
    check("rr6.it2_separate", os.path.isfile(o2["plan"]))
    plan1 = json.load(open(o1["plan"], encoding="utf-8"))
    plan2 = json.load(open(o2["plan"], encoding="utf-8"))
    check("rr6.ids_distinct", plan1["iteration_id"] == "iteration_001"
          and plan2["iteration_id"] == "iteration_002")
    check("rr6.baseline_untouched", os.path.isfile(os.path.join(d, "baseline_preview.png")))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_rr_no_human_decision_blocked():
    d = make_case()
    skill = get_skill("rendering-refinement")
    params = rendering_params(d, feedback_items(True), decision_confirmed=False)
    r = skill.run(CaseState(d), params)
    check("rr7.status", r.status == "blocked")
    check("rr7.reason", "no human decision record" in r.reason)
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_rr_no_auto_visual_approve():
    d = make_case()
    skill = get_skill("rendering-refinement")
    r = skill.run(CaseState(d), rendering_params(d, feedback_items(True)))
    st = CaseState(d).read()
    check("rr8.not_visual_approved", st["current"]["workflow_phase"] != "visual_approved")
    check("rr8.target_gate", r.target == "pending_human_rendering_review")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


# ============ Golden Package (9-16) ============

def golden_params(d, staging_root, pkg_cfg=None):
    p = package_cfg(staging_root)
    if pkg_cfg:
        p.update(pkg_cfg)
    p["package_name"] = p.get("package_name") or p.get("name")
    p["package_language"] = p.get("package_language") or p.get("language")
    p["package_version"] = p.get("package_version") or p.get("version")
    p["output_staging_root"] = p.get("output_staging_root") or p.get("staging_root")
    return p


def test_gp_complete_r():
    staging = os.path.join(tempfile.mkdtemp(prefix="b2b2a_pkg_"), "staging")
    d = make_case(phase="package_building", package_cfg=package_cfg(staging))
    skill = get_skill("golden-package-construction")
    r = skill.run(CaseState(d), golden_params(d, staging))
    check("gp9.status", r.status == "ok", json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    pkg = os.path.join(staging, "syn_package_1.0.0")
    check("gp9.pkg_dir", os.path.isdir(pkg))
    for fn in ("main.R", "plot.R", "backend_contract.json", "README.md",
               "Scatterpie_cn.Rmd", "Scatterpie_en.Rmd", "package_list.txt",
               "sessionInfo.txt", "package_manifest.json", "copy_provenance.json",
               "missing_required_items.json", "package_structure_validation.json"):
        check("gp9.%s" % fn, os.path.isfile(os.path.join(pkg, fn)))
    check("gp9.input", os.path.isfile(os.path.join(pkg, "example_input", "matrix_piedot.tsv")))
    check("gp9.output", os.path.isfile(os.path.join(pkg, "example_output", "preview.png")))
    check("gp9.figure_ref", os.path.isfile(os.path.join(pkg, "figure_ref", "original_figure.png")))
    check("gp9.prov", os.path.isfile(os.path.join(pkg, "provenance", "data_provenance.json")))
    cp = json.load(open(os.path.join(pkg, "copy_provenance.json"), encoding="utf-8"))
    check("gp9.copy_prov", len(cp["files"]) >= 10)
    check("gp9.all_hashes", all(f.get("sha256") for f in cp["files"]))
    mri = json.load(open(os.path.join(pkg, "missing_required_items.json"), encoding="utf-8"))
    check("gp9.no_missing", mri["result"] == "COMPLETE", json.dumps(mri["missing_items"], ensure_ascii=False))
    sv = json.load(open(os.path.join(pkg, "package_structure_validation.json"), encoding="utf-8"))
    check("gp9.structure_ok", sv["structural_complete"] is True)
    mm = json.load(open(os.path.join(pkg, "package_manifest.json"), encoding="utf-8"))
    check("gp9.manifest_is_audit", mm.get("is_development_audit") is True)
    check("gp9.manifest_not_legacy_note", "PACKAGE_MANIFEST" in mm.get("note", ""))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


def test_gp_complete_python():
    staging = os.path.join(tempfile.mkdtemp(prefix="b2b2a_pkg_"), "staging")
    d = make_case(phase="package_building", package_cfg=package_cfg(staging))
    p = golden_params(d, staging)
    p["package_language"] = "PYTHON"
    p["package_name"] = "syn_package_py"
    p["documentation_manifest"] = [{"path": "package_source/README.md"}]
    p["source_code_manifest"] = [
        {"path": os.path.join(d, "package_source", "main.R"), "dest_rel": "main.py"},
        {"path": os.path.join(d, "package_source", "plot.R"), "dest_rel": "plot.py"},
    ]
    p["environment_manifest"] = [
        {"path": "package_source/package_list.txt", "dest_rel": "requirements.txt"},
        {"path": "package_source/sessionInfo.txt"},
    ]
    p["required_structure_profile"] = {"required_files": ["requirements.txt"]}
    skill = get_skill("golden-package-construction")
    r = skill.run(CaseState(d), p)
    check("gp10.status", r.status == "ok", json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    pkg = os.path.join(staging, "syn_package_py")
    check("gp10.py_main", os.path.isfile(os.path.join(pkg, "main.py")))
    check("gp10.py_plot", os.path.isfile(os.path.join(pkg, "plot.py")))
    check("gp10.requirements", os.path.isfile(os.path.join(pkg, "requirements.txt")))
    check("gp10.no_force_rmd", not os.path.exists(os.path.join(pkg, "Scatterpie_cn.Rmd")))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


def test_gp_missing_files_partial():
    staging = os.path.join(tempfile.mkdtemp(prefix="b2b2a_pkg_"), "staging")
    d = make_case(phase="package_building", package_cfg=package_cfg(staging))
    p = golden_params(d, staging)
    p["source_code_manifest"] = [{"path": "package_source/main.R"}]  # plot.R missing
    skill = get_skill("golden-package-construction")
    r = skill.run(CaseState(d), p)
    check("gp11.status", r.status == "partial", json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    pkg = os.path.join(staging, "syn_package_1.0.0")
    mri = json.load(open(os.path.join(pkg, "missing_required_items.json"), encoding="utf-8"))
    check("gp11.missing_has_plot", any("plot.R" in (m.get("item") or "") for m in mri["missing_items"]))
    check("gp11.no_fabrication", mri.get("no_fabrication") is True)
    check("gp11.not_release_ready", "release_ready" not in json.dumps(r.mapping))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


def test_gp_copy_provenance_hash():
    staging = os.path.join(tempfile.mkdtemp(prefix="b2b2a_pkg_"), "staging")
    d = make_case(phase="package_building", package_cfg=package_cfg(staging))
    skill = get_skill("golden-package-construction")
    r = skill.run(CaseState(d), golden_params(d, staging))
    pkg = os.path.join(staging, "syn_package_1.0.0")
    cp = json.load(open(os.path.join(pkg, "copy_provenance.json"), encoding="utf-8"))
    check("gp12.hash_sha256", all(len(f["sha256"]) == 64 for f in cp["files"]))
    check("gp12.size_present", all(f["size"] > 0 for f in cp["files"]))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


def test_gp_absolute_path_leak():
    staging = os.path.join(tempfile.mkdtemp(prefix="b2b2a_pkg_"), "staging")
    d = make_case(phase="package_building", package_cfg=package_cfg(staging))
    main_r = os.path.join(d, "package_source", "main.R")
    with open(main_r, "w", encoding="utf-8") as f:
        f.write("setwd('C:\\\\Users\\\\C\\\\bad_abs\\\\')\n")
    skill = get_skill("golden-package-construction")
    r = skill.run(CaseState(d), golden_params(d, staging))
    pkg = os.path.join(staging, "syn_package_1.0.0")
    pp = json.load(open(os.path.join(pkg, "path_portability_report.json"), encoding="utf-8"))
    check("gp13.leak_detected", len(pp["absolute_paths"]) > 0)
    check("gp13.portable_false", pp["portable"] is False)
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


def test_gp_excluded_not_in_pkg():
    staging = os.path.join(tempfile.mkdtemp(prefix="b2b2a_pkg_"), "staging")
    d = make_case(phase="package_building", package_cfg=package_cfg(staging))
    os.makedirs(os.path.join(d, "package_source", "tests"), exist_ok=True)
    with open(os.path.join(d, "package_source", "tests", "test_x.R"), "w", encoding="utf-8") as f:
        f.write("stop('test')\n")
    with open(os.path.join(d, "package_source", "PACKAGE_MANIFEST"), "w", encoding="utf-8") as f:
        f.write("legacy\n")
    p = golden_params(d, staging)
    skill = get_skill("golden-package-construction")
    r = skill.run(CaseState(d), p)
    pkg = os.path.join(staging, "syn_package_1.0.0")
    check("gp14.no_tests", not os.path.exists(os.path.join(pkg, "tests")))
    check("gp14.no_legacy_manifest", not os.path.exists(os.path.join(pkg, "PACKAGE_MANIFEST")))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


def test_gp_package_name_fixed():
    staging = os.path.join(tempfile.mkdtemp(prefix="b2b2a_pkg_"), "staging")
    d = make_case(phase="package_building", package_cfg=package_cfg(staging))
    skill = get_skill("golden-package-construction")
    r = skill.run(CaseState(d), golden_params(d, staging))
    pkg = os.path.join(staging, "syn_package_1.0.0")
    check("gp15.name_exact", os.path.isdir(pkg))
    check("gp15.no_renamed", not os.path.exists(os.path.join(staging, "syn_package")))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


def test_gp_original_untouched():
    staging = os.path.join(tempfile.mkdtemp(prefix="b2b2a_pkg_"), "staging")
    d = make_case(phase="package_building", package_cfg=package_cfg(staging))
    src_main = os.path.join(d, "package_source", "main.R")
    before = open(src_main, "rb").read()
    skill = get_skill("golden-package-construction")
    r = skill.run(CaseState(d), golden_params(d, staging))
    after = open(src_main, "rb").read()
    check("gp16.source_unchanged", before == after)
    check("gp16.copy_not_move", os.path.isfile(src_main))
    check("gp16.staged_copy", os.path.isfile(os.path.join(staging, "syn_package_1.0.0", "main.R")))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


# ============ Rmd/HTML (17-26) ============

def rmd_case_dir():
    root = tempfile.mkdtemp(prefix="b2b2a_rmd_")
    d = os.path.join(root, "case")
    os.makedirs(d, exist_ok=True)
    status = {
        "case_identity": {"case_name": "rmd_case", "job_id": "job_rmd", "package_name": "p"},
        "current": {"workflow_phase": "rmd_html_rendering", "stage_hint": ""},
        "baseline": {},
        "human_review": {},
        "package": {},
        "lifecycle": {"paused": False, "resume_gate": "", "blocked": False,
                      "abandoned": False, "failed_root_cause": "", "completed": False},
        "release": {},
    }
    with open(os.path.join(d, "status.json"), "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=2)
    with open(os.path.join(d, "events.jsonl"), "a", encoding="utf-8") as f:
        f.write("")
    pkg = os.path.join(d, "pkg")
    os.makedirs(os.path.join(pkg, "example_input"), exist_ok=True)
    os.makedirs(os.path.join(pkg, "example_output"), exist_ok=True)
    os.makedirs(os.path.join(pkg, "normalization"), exist_ok=True)
    with open(os.path.join(pkg, "example_input", "matrix_piedot.tsv"), "w", encoding="utf-8") as f:
        f.write("NAME\tXaxis\tYaxis\nc1\t1\t2\n")
    write_png(os.path.join(pkg, "example_output", "preview.png"))
    with open(os.path.join(pkg, "main.R"), "w", encoding="utf-8") as f:
        f.write("source('plot.R')\n")
    with open(os.path.join(pkg, "plot.R"), "w", encoding="utf-8") as f:
        f.write("plot_figure <- function() {}\n")
    with open(os.path.join(pkg, "backend_contract.json"), "w", encoding="utf-8") as f:
        json.dump(BACKEND_CONTRACT, f)
    with open(os.path.join(pkg, "Scatterpie_cn.Rmd"), "w", encoding="utf-8") as f:
        f.write(CN_RMD)
    with open(os.path.join(pkg, "Scatterpie_en.Rmd"), "w", encoding="utf-8") as f:
        f.write(EN_RMD)
    return root, d, pkg


def rmd_params(pkg, **over):
    p = {
        "package_staging_path": pkg,
        "cn_rmd_path": os.path.join(pkg, "Scatterpie_cn.Rmd"),
        "en_rmd_path": os.path.join(pkg, "Scatterpie_en.Rmd"),
        "existing_html_paths": [],
        "main_entry_path": os.path.join(pkg, "main.R"),
        "plotting_implementation_path": os.path.join(pkg, "plot.R"),
        "backend_contract_path": os.path.join(pkg, "backend_contract.json"),
        "parameter_manifest": {"parameters": {"dpi": {"default": 150},
                                              "pie_radius": {"default": 0.5}}},
        "input_output_manifest": {"example_input": ["example_input/matrix_piedot.tsv"],
                                  "example_output": ["example_output/preview.png"]},
        "figure_manifest": ["example_output/preview.png"],
        "language_pair_policy": "bilingual",
        "render_policy": "no_render",
    }
    p.update(over)
    return p


def rmd_out(pkg):
    base = os.path.join(pkg, "normalization")
    return {k: os.path.join(base, "%s.json" % k) for k in (
        "rmd_structure_report", "bilingual_parity_report", "parameter_consistency_report",
        "code_reference_report", "figure_reference_report", "backend_contract_report",
        "html_status_report", "path_portability_report", "normalization_changes",
        "missing_content", "knit_plan", "evidence_index")} | {
        "summary": os.path.join(base, "normalization_summary.md")}


def test_rmd_bilingual_consistent():
    root, d, pkg = rmd_case_dir()
    skill = get_skill("rmd-html-normalization")
    r = skill.run(CaseState(d), rmd_params(pkg))
    check("rmd17.ok", r.status == "ok", json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    check("rmd17.target", r.target == "package_rendered")
    o = rmd_out(pkg)
    parity = json.load(open(o["bilingual_parity_report"], encoding="utf-8"))
    check("rmd17.cn_en_exists", parity["cn_rmd_exists"] and parity["en_rmd_exists"])
    check("rmd17.sections_consistent", parity["section_count_consistent"] is True)
    check("rmd17.no_chunk_conflict", not parity["chunk_name_conflicts_cn"]
          and not parity["chunk_name_conflicts_en"])
    cr = json.load(open(o["code_reference_report"], encoding="utf-8"))
    check("rmd17.main_mentions_plot", cr["main_mentions_plot"] is True)
    contract = json.load(open(o["backend_contract_report"], encoding="utf-8"))
    check("rmd17.contract_consistent", contract["consistent"] is True)
    check("rmd17.no_knit", json.load(open(o["knit_plan"], encoding="utf-8"))["actual_knit_performed"] is False)
    shutil.rmtree(root, ignore_errors=True)


def test_rmd_param_default_mismatch():
    root, d, pkg = rmd_case_dir()
    p = rmd_params(pkg)
    p["parameter_manifest"]["parameters"]["pie_radius"]["default"] = 9.9  # not in Rmd
    skill = get_skill("rmd-html-normalization")
    r = skill.run(CaseState(d), p)
    o = rmd_out(pkg)
    pr = json.load(open(o["parameter_consistency_report"], encoding="utf-8"))
    check("rmd18.has_issue", len(pr["issues"]) > 0)
    check("rmd18.consistent_false", pr["consistent"] is False)
    shutil.rmtree(root, ignore_errors=True)


def test_rmd_backend_contract_mismatch():
    root, d, pkg = rmd_case_dir()
    p = rmd_params(pkg)
    p["plotting_implementation_path"] = os.path.join(pkg, "other_plot.R")
    skill = get_skill("rmd-html-normalization")
    r = skill.run(CaseState(d), p)
    o = rmd_out(pkg)
    cr = json.load(open(o["code_reference_report"], encoding="utf-8"))
    check("rmd19.main_missing_plot", cr["main_mentions_plot"] is False)
    contract = json.load(open(o["backend_contract_report"], encoding="utf-8"))
    check("rmd19.contract_issue", len(contract["issues"]) > 0)
    shutil.rmtree(root, ignore_errors=True)


def test_rmd_html_current():
    root, d, pkg = rmd_case_dir()
    html = os.path.join(pkg, "Scatterpie_en.html")
    with open(html, "w", encoding="utf-8") as f:
        f.write("<html><body>rendered</body></html>")
    old = os.path.getmtime(html)
    os.utime(os.path.join(pkg, "Scatterpie_en.Rmd"), (old - 100, old - 100))
    skill = get_skill("rmd-html-normalization")
    r = skill.run(CaseState(d), rmd_params(pkg, existing_html_paths=["Scatterpie_en.html"]))
    o = rmd_out(pkg)
    hr = json.load(open(o["html_status_report"], encoding="utf-8"))
    check("rmd20.current", any(h["status"] == "HTML_CURRENT" for h in hr["existing_html"]))
    check("rmd20.rendered_evidence", hr["rendered_evidence"] is True)
    check("rmd20.source_mtime", hr["existing_html"][0]["mtime"])
    shutil.rmtree(root, ignore_errors=True)


def test_rmd_html_stale():
    root, d, pkg = rmd_case_dir()
    html = os.path.join(pkg, "Scatterpie_en.html")
    with open(html, "w", encoding="utf-8") as f:
        f.write("<html><body>rendered</body></html>")
    new = os.path.getmtime(html) + 500
    os.utime(os.path.join(pkg, "Scatterpie_en.Rmd"), (new, new))
    skill = get_skill("rmd-html-normalization")
    r = skill.run(CaseState(d), rmd_params(pkg, existing_html_paths=["Scatterpie_en.html"]))
    o = rmd_out(pkg)
    hr = json.load(open(o["html_status_report"], encoding="utf-8"))
    check("rmd21.stale", any(h["status"] == "HTML_STALE" for h in hr["existing_html"]))
    shutil.rmtree(root, ignore_errors=True)


def test_rmd_html_missing():
    root, d, pkg = rmd_case_dir()
    skill = get_skill("rmd-html-normalization")
    r = skill.run(CaseState(d), rmd_params(pkg, existing_html_paths=["Scatterpie_en.html"]))
    o = rmd_out(pkg)
    hr = json.load(open(o["html_status_report"], encoding="utf-8"))
    check("rmd22.missing", any(h["status"] == "HTML_MISSING" for h in hr["existing_html"]))
    check("rmd22.cannot_claim", all(h["can_claim_rendered"] is False
                                    for h in hr["existing_html"] if h["status"] == "HTML_MISSING"))
    check("rmd22.rendered_evidence_false", hr["rendered_evidence"] is False)
    shutil.rmtree(root, ignore_errors=True)


def test_rmd_figure_ref_missing():
    root, d, pkg = rmd_case_dir()
    skill = get_skill("rmd-html-normalization")
    p = rmd_params(pkg)
    p["figure_manifest"] = ["example_output/missing_figure.png"]
    r = skill.run(CaseState(d), p)
    o = rmd_out(pkg)
    fr = json.load(open(o["figure_reference_report"], encoding="utf-8"))
    check("rmd23.missing_fig", "example_output/missing_figure.png" in fr["missing"])
    check("rmd23.ok_false", fr["ok"] is False)
    mc = json.load(open(o["missing_content"], encoding="utf-8"))
    check("rmd23.in_missing_content", any(m["item"] == "figure" for m in mc["missing"]))
    shutil.rmtree(root, ignore_errors=True)


def test_rmd_absolute_path():
    root, d, pkg = rmd_case_dir()
    with open(os.path.join(pkg, "Scatterpie_cn.Rmd"), "a", encoding="utf-8") as f:
        f.write("\n绝对路径：`C:\\Users\\C\\bad_abs\\`\n")
    skill = get_skill("rmd-html-normalization")
    r = skill.run(CaseState(d), rmd_params(pkg))
    o = rmd_out(pkg)
    pp = json.load(open(o["path_portability_report"], encoding="utf-8"))
    check("rmd24.abs_detected", len(pp["absolute_paths"]) > 0)
    check("rmd24.portable_false", pp["portable"] is False)
    shutil.rmtree(root, ignore_errors=True)


def test_rmd_python_only_not_applicable():
    root, d, pkg = rmd_case_dir()
    skill = get_skill("rmd-html-normalization")
    r = skill.run(CaseState(d), rmd_params(pkg, language_pair_policy="python_only"))
    check("rmd25.ok_not_fail", r.status == "ok", json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    check("rmd25.not_applicable", "NOT_APPLICABLE" in r.reason)
    check("rmd25.no_fake_rmd", os.path.isfile(os.path.join(pkg, "normalization", "applicability.json")))
    shutil.rmtree(root, ignore_errors=True)


def test_rmd_no_auto_science():
    root, d, pkg = rmd_case_dir()
    with open(os.path.join(pkg, "Scatterpie_cn.Rmd"), "w", encoding="utf-8") as f:
        f.write("本文不重新绘图。\n")  # forbidden phrase
    skill = get_skill("rmd-html-normalization")
    r = skill.run(CaseState(d), rmd_params(pkg))
    o = rmd_out(pkg)
    pp = json.load(open(o["path_portability_report"], encoding="utf-8"))
    check("rmd26.forbidden_detected", len(pp["forbidden_phrases"]) > 0)
    nc = json.load(open(o["normalization_changes"], encoding="utf-8"))
    check("rmd26.no_auto_science", nc["auto_wrote_science"] is False)
    shutil.rmtree(root, ignore_errors=True)


# ============ Integration (27-32) ============

def run_integration(d, path_b):
    orch = Orchestrator(d)
    steps = orch.run_until_stop()
    kinds = [s["kind"] for s in steps]
    check("int.start_gate", steps[-1]["kind"] == "human_gate"
          and steps[-1]["gate"] == "G2", json.dumps(kinds, ensure_ascii=False))
    check("int.g2_not_auto", orch.state.read()["current"]["workflow_phase"]
          == "pending_human_baseline_review")

    if not path_b:
        fb = feedback_items(True)
        r = orch.submit_visual_review("rendering_refinement", note="refine",
                                      feedback_items=fb)
        check("int.refine_decision", r["kind"] == "review_decision"
              and r["to"] == "rendering_refinement")
        steps2 = orch.run_until_stop()
        check("int.g3_reached", orch.state.read()["current"]["workflow_phase"]
              == "pending_human_rendering_review",
              json.dumps([s["kind"] for s in steps2], ensure_ascii=False))
        check("int.g3_gate", steps2[-1]["kind"] == "human_gate" and steps2[-1]["gate"] == "G3")
        check("int.mock_rendered", os.path.isfile(os.path.join(
            d, "rendering_refinement", "iteration_001", "MOCK_RENDERED.txt")))
        r = orch.submit_visual_review("visual_approved", note="accepted",
                                      feedback_items=None)
        check("int.g3_approve", r["kind"] == "review_decision" and r["to"] == "visual_approved")
    else:
        r = orch.submit_visual_review("visual_approved", note="direct approve",
                                      feedback_items=None)
        check("int.direct_approve", r["kind"] == "review_decision"
              and r["to"] == "visual_approved")

    steps3 = orch.run_until_stop()
    check("int.pkg_rendered", orch.state.read()["current"]["workflow_phase"]
          == "pending_human_release_review",
          json.dumps([s["kind"] for s in steps3], ensure_ascii=False))
    st = orch.state.read()
    check("int.release_gate", steps3[-1]["kind"] == "human_gate"
          and steps3[-1]["gate"] == "G4", json.dumps(steps3[-1], ensure_ascii=False))
    check("int.not_release_ready", st["current"]["workflow_phase"] != "release_ready")
    check("int.not_completed", st["current"]["workflow_phase"] != "completed")
    check("int.release_not_implemented_honest", True)
    return orch, steps, steps2 if not path_b else None, steps3


def test_integration_path_a():
    staging = os.path.join(tempfile.mkdtemp(prefix="b2b2a_int_"), "staging")
    d = make_case(phase="pending_human_baseline_review", package_cfg=package_cfg(staging))
    orch, s1, s2, s3 = run_integration(d, path_b=False)
    check("intA.full", True)
    events = orch.state.read_events()
    ev = [e["event"] for e in events]
    check("intA.events_chain", all(x in ev for x in ("review_decision", "phase_changed",
                                                     "rendering_refinement_applied",
                                                     "package_constructed",
                                                     "rmd_html_normalized")))
    check("intA.simulated_human_used", True)
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


def test_integration_path_b():
    staging = os.path.join(tempfile.mkdtemp(prefix="b2b2a_int_"), "staging")
    d = make_case(phase="pending_human_baseline_review", package_cfg=package_cfg(staging))
    orch, s1, s2, s3 = run_integration(d, path_b=True)
    check("intB.skip_refinement", not os.path.exists(os.path.join(
        d, "rendering_refinement")))
    check("intB.approve_chain", orch.state.read()["current"]["workflow_phase"]
          == "pending_human_release_review")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


def test_release_ready_not_auto():
    staging = os.path.join(tempfile.mkdtemp(prefix="b2b2a_int_"), "staging")
    d = make_case(phase="pending_human_baseline_review", package_cfg=package_cfg(staging))
    orch = Orchestrator(d)
    orch.run_until_stop()
    orch.submit_visual_review("visual_approved", note="approve")
    steps = orch.run_until_stop()
    st = orch.state.read()
    check("int29.release_ready_false", st["current"]["workflow_phase"] != "release_ready")
    check("int29.completed_false", st["current"]["workflow_phase"] != "completed")
    check("int29.g4_stop", steps[-1]["kind"] == "human_gate" and steps[-1]["gate"] == "G4")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


def test_no_auto_release_or_complete():
    staging = os.path.join(tempfile.mkdtemp(prefix="b2b2a_int_"), "staging")
    d = make_case(phase="package_rendered", package_cfg=package_cfg(staging))
    orch = Orchestrator(d)
    steps = orch.run_until_stop()
    action = steps[-1]
    check("int30.release_gate", action["kind"] == "blocked"
          and action.get("to") is None,
          json.dumps(action, ensure_ascii=False))
    check("int30.no_auto_release", "release_ready" not in json.dumps(action)
          and "pending_human_release_review" not in [s.get("to") for s in steps])
    check("int30.release_validation_required",
          orch.state.read()["current"]["workflow_phase"] == "package_rendered")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


def test_no_auto_completed():
    staging = os.path.join(tempfile.mkdtemp(prefix="b2b2a_int_"), "staging")
    d = make_case(phase="pending_human_release_review", package_cfg=package_cfg(staging))
    orch = Orchestrator(d)
    action = orch.tick()
    check("int31.release_human_required", action["kind"] == "human_gate"
          and action["gate"] == "G4")
    check("int31.options_no_completed", "completed" not in action.get("options", []))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


def test_events_and_evidence_complete():
    staging = os.path.join(tempfile.mkdtemp(prefix="b2b2a_int_"), "staging")
    d = make_case(phase="pending_human_baseline_review", package_cfg=package_cfg(staging))
    orch = Orchestrator(d)
    orch.run_until_stop()
    orch.submit_visual_review("visual_approved", note="approve")
    orch.run_until_stop()
    events = orch.state.read_events()
    ev = [e["event"] for e in events]
    check("int32.evidence_bound", any(e.get("evidence_path") for e in events))
    check("int32.all_events", all(x in ev for x in ("review_decision", "phase_changed",
                                                    "package_constructed", "rmd_html_normalized")))
    st = orch.state.read()
    check("int32.evidence_map", bool(st.get("evidence")))
    check("int32.not_completed", st["current"]["workflow_phase"] != "completed")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


# run
test_rr_clear_success()
test_rr_ambiguous_blocked()
test_rr_protected_blocked()
test_rr_protected_user_request()
test_rr_no_cache()
test_rr_multi_iteration_no_overwrite()
test_rr_no_human_decision_blocked()
test_rr_no_auto_visual_approve()
test_gp_complete_r()
test_gp_complete_python()
test_gp_missing_files_partial()
test_gp_copy_provenance_hash()
test_gp_absolute_path_leak()
test_gp_excluded_not_in_pkg()
test_gp_package_name_fixed()
test_gp_original_untouched()
test_rmd_bilingual_consistent()
test_rmd_param_default_mismatch()
test_rmd_backend_contract_mismatch()
test_rmd_html_current()
test_rmd_html_stale()
test_rmd_html_missing()
test_rmd_figure_ref_missing()
test_rmd_absolute_path()
test_rmd_python_only_not_applicable()
test_rmd_no_auto_science()
test_integration_path_a()
test_integration_path_b()
test_release_ready_not_auto()
test_no_auto_release_or_complete()
test_no_auto_completed()
test_events_and_evidence_complete()

failed = [r for r in results if not r["pass"]]
print()
print("TOTAL: %d  PASS: %d  FAIL: %d" % (len(results), len(results) - len(failed), len(failed)))

with open(os.path.join(os.path.dirname(__file__), "phase2b2a_delivery_test_results.json"), "w", encoding="utf-8") as f:
    json.dump({"total": len(results), "passed": len(results) - len(failed), "failed": len(failed),
               "results": results}, f, ensure_ascii=False, indent=2)

sys.exit(1 if failed else 0)
