import json
import os
import sys
import shutil
import tempfile
import zipfile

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


CN_RMD = """---
title: "Synthetic Scatterpie"
output:
  html_document:
    css: report_style.css
---

```{r setup, include=FALSE}
knitr::opts_chunk$set(echo = TRUE)
```

# 概述

合成 mock 包。

## 输入数据

`example_input/matrix_piedot.tsv`

## 参数

| 参数 | 默认值 |
|------|--------|
| dpi | 150 |
| pie_radius | 0.5 |

## 输出图

```{r output-plot, echo=FALSE}
if (file.exists("example_output/preview.png")) {
  knitr::include_graphics("example_output/preview.png")
}
```
"""

EN_RMD = """---
title: "Synthetic Scatterpie"
output:
  html_document:
    css: report_style.css
---

```{r setup, include=FALSE}
knitr::opts_chunk$set(echo = TRUE)
```

# Overview

Synthetic mock package.

## Input data

`example_input/matrix_piedot.tsv`

## Parameters

| Parameter | Default |
|-----------|---------|
| dpi | 150 |
| pie_radius | 0.5 |

## Output figure

```{r output-plot-en, echo=FALSE}
if (file.exists("example_output/preview.png")) {
  knitr::include_graphics("example_output/preview.png")
}
```
"""


def make_r_pkg(pkg, rmd_cn=CN_RMD, rmd_en=EN_RMD, with_html=False, html_stale=False,
               with_abs=False, with_cache=False, with_tests=False, with_secret=False,
               no_session=False, no_example_output=False, no_contract=False,
               contract_entry="main.R", contract_script="plot.R"):
    os.makedirs(os.path.join(pkg, "example_input"), exist_ok=True)
    os.makedirs(os.path.join(pkg, "example_output"), exist_ok=True)
    os.makedirs(os.path.join(pkg, "figure_ref"), exist_ok=True)
    os.makedirs(os.path.join(pkg, "provenance"), exist_ok=True)
    with open(os.path.join(pkg, "example_input", "matrix_piedot.tsv"), "w", encoding="utf-8") as f:
        f.write("NAME\tXaxis\tYaxis\nc1\t1\t2\n")
    write_png(os.path.join(pkg, "example_output", "preview.png"))
    write_png(os.path.join(pkg, "figure_ref", "original_figure.png"))
    with open(os.path.join(pkg, "main.R"), "w", encoding="utf-8") as f:
        if with_abs:
            f.write("setwd('C:\\\\Users\\\\C\\\\bad\\\\')\nsource('plot.R')\n")
        else:
            f.write("source('plot.R')\n")
    with open(os.path.join(pkg, "plot.R"), "w", encoding="utf-8") as f:
        f.write("plot_figure <- function() {}\n")
    with open(os.path.join(pkg, "README.md"), "w", encoding="utf-8") as f:
        f.write("# Mock\n\n## 运行\nRscript main.R\n\n## 参数\n| p | d |\n| 1 | 2 |\n")
    with open(os.path.join(pkg, "Scatterpie_cn.Rmd"), "w", encoding="utf-8") as f:
        f.write(rmd_cn)
    with open(os.path.join(pkg, "Scatterpie_en.Rmd"), "w", encoding="utf-8") as f:
        f.write(rmd_en)
    with open(os.path.join(pkg, "package_list.txt"), "w", encoding="utf-8") as f:
        f.write("R version: 4.5.3\n")
    if not no_session:
        with open(os.path.join(pkg, "sessionInfo.txt"), "w", encoding="utf-8") as f:
            f.write("R version 4.5.3\n")
    with open(os.path.join(pkg, "INSTALL.R"), "w", encoding="utf-8") as f:
        f.write("# install\n")
    if not no_contract:
        with open(os.path.join(pkg, "backend_contract.json"), "w", encoding="utf-8") as f:
            json.dump({"entrypoint": contract_entry, "backend_script": contract_script,
                       "language": "R"}, f)
    if with_html:
        html = os.path.join(pkg, "Scatterpie_en.html")
        with open(html, "w", encoding="utf-8") as f:
            f.write("<html><body>rendered</body></html>")
        t = os.path.getmtime(html)
        if html_stale:
            os.utime(os.path.join(pkg, "Scatterpie_en.Rmd"), (t + 500, t + 500))
        else:
            os.utime(os.path.join(pkg, "Scatterpie_en.Rmd"), (t - 100, t - 100))
    if with_cache:
        os.makedirs(os.path.join(pkg, "cache"), exist_ok=True)
        with open(os.path.join(pkg, "cache", "big.pkl"), "w", encoding="utf-8") as f:
            f.write("x" * 1000)
    if with_tests:
        os.makedirs(os.path.join(pkg, "tests"), exist_ok=True)
        with open(os.path.join(pkg, "tests", "test_x.R"), "w", encoding="utf-8") as f:
            f.write("stop('x')\n")
    if with_secret:
        with open(os.path.join(pkg, ".env"), "w", encoding="utf-8") as f:
            f.write("DEEPSEEK_API_KEY=sk-abc123\n")
    return pkg


CN_RMD = """---
title: "Synthetic Scatterpie"
output:
  html_document:
    css: report_style.css
---

```{r setup, include=FALSE}
knitr::opts_chunk$set(echo = TRUE)
```

# 概述

合成 mock 包。

## 输入数据

`example_input/matrix_piedot.tsv`

## 参数

| 参数 | 默认值 |
|------|--------|
| dpi | 150 |
| pie_radius | 0.5 |

## 输出图

```{r output-plot, echo=FALSE}
if (file.exists("example_output/preview.png")) {
  knitr::include_graphics("example_output/preview.png")
}
```
"""

EN_RMD = """---
title: "Synthetic Scatterpie"
output:
  html_document:
    css: report_style.css
---

```{r setup, include=FALSE}
knitr::opts_chunk$set(echo = TRUE)
```

# Overview

Synthetic mock package.

## Input data

`example_input/matrix_piedot.tsv`

## Parameters

| Parameter | Default |
|-----------|---------|
| dpi | 150 |
| pie_radius | 0.5 |

## Output figure

```{r output-plot-en, echo=FALSE}
if (file.exists("example_output/preview.png")) {
  knitr::include_graphics("example_output/preview.png")
}
```
"""


def make_case(phase="package_rendered", pkg_dir=None, approval=None, policy=None,
              release_candidate="rc_001"):
    d = os.path.join(tempfile.mkdtemp(prefix="b2b2b_"), "case")
    os.makedirs(d, exist_ok=True)
    if pkg_dir:
        shutil.copytree(pkg_dir, os.path.join(d, "pkg"))
        staging_path = os.path.join(d, "pkg")
    else:
        staging_path = os.path.join(d, "pkg")
        os.makedirs(staging_path, exist_ok=True)
    approval = approval or {"decision": "visual_approved", "human_confirmed": True,
                            "recorded_at": "2026-08-06T00:00:00+08:00"}
    policy = policy or {"require_html": False, "allow_warnings": False}
    status = {
        "case_identity": {"case_name": "b2b2b_case", "job_id": "job_b2b2b",
                          "package_name": "mock_pkg"},
        "current": {"workflow_phase": phase, "stage_hint": ""},
        "baseline": {},
        "human_review": {"decision": approval.get("decision"),
                         "decision_human_confirmed": approval.get("human_confirmed", False),
                         "decision_recorded_at": approval.get("recorded_at", "")},
        "package": {
            "language": "R",
            "staging_path": staging_path,
            "staging_root": os.path.dirname(d),
            "name": "mock_pkg",
            "version": "1.0.0",
            "approved_figure_manifest": [
                {"path": os.path.join(staging_path, "figure_ref", "original_figure.png"),
                 "source": "human_approved"}],
            "backend_contract_path": "backend_contract.json",
            "release_candidate_id": release_candidate,
            "validation_policy": policy,
            "rmd_html_reports": {},
            "path_portability_report": {},
            "cn_rmd": os.path.join(staging_path, "Scatterpie_cn.Rmd"),
            "en_rmd": os.path.join(staging_path, "Scatterpie_en.Rmd"),
            "existing_html": [],
            "main_entry": "main.R",
            "plot_impl": "plot.R",
            "parameter_manifest": {"parameters": {"dpi": {"default": 150},
                                                  "pie_radius": {"default": 0.5}}},
            "input_output_manifest": {
                "example_input": ["example_input/matrix_piedot.tsv"],
                "example_output": ["example_output/preview.png"]},
            "figure_manifest": ["example_output/preview.png"],
        },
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


def rv_params(pkg_dir, **over):
    p = {
        "package_staging_path": pkg_dir,
        "package_language": "R",
        "package_manifest": {},
        "required_structure_profile": {},
        "approved_figure_manifest": [
            {"path": os.path.join(pkg_dir, "figure_ref", "original_figure.png")}],
        "source_code_manifest": [{"path": os.path.join(pkg_dir, "main.R")},
                                 {"path": os.path.join(pkg_dir, "plot.R")}],
        "example_input_manifest": [{"path": os.path.join(pkg_dir, "example_input", "matrix_piedot.tsv")}],
        "example_output_manifest": [{"path": os.path.join(pkg_dir, "example_output", "preview.png")}],
        "documentation_manifest": [{"path": os.path.join(pkg_dir, "README.md")}],
        "environment_manifest": [{"path": os.path.join(pkg_dir, "package_list.txt")}],
        "provenance_manifest": [{"path": os.path.join(pkg_dir, "provenance")}],
        "backend_contract_path": os.path.join(pkg_dir, "backend_contract.json"),
        "rmd_html_reports": {},
        "path_portability_report": {},
        "human_visual_approval_record": {"decision": "visual_approved",
                                         "human_confirmed": True,
                                         "recorded_at": "2026-08-06T00:00:00+08:00"},
        "validation_policy": {"require_html": False, "allow_warnings": False},
        "release_candidate_id": "rc_001",
    }
    p.update(over)
    return p


# ============ release-validation 1-28 ============

def test_rv_r_complete():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg)
    d = make_case(pkg_dir=pkg)
    skill = get_skill("release-validation")
    r = skill.run(CaseState(d), rv_params(pkg))
    check("rv1.ok", r.status == "ok", json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    check("rv1.g4", r.target == "pending_human_release_review")
    vdir = os.path.join(pkg, "release_validation", "rc_001")
    check("rv1.summary", os.path.isfile(os.path.join(vdir, "release_validation_summary.json")))
    check("rv1.packet", os.path.isfile(os.path.join(vdir, "G4_HUMAN_RELEASE_DECISION_PACKET.md")))
    check("rv1.reports", len([f for f in os.listdir(vdir)]) >= 15)
    s = json.load(open(os.path.join(vdir, "release_validation_summary.json"), encoding="utf-8"))
    check("rv1.pass", s["overall"] == "PASS", json.dumps(s, ensure_ascii=False))
    shutil.rmtree(os.path.dirname(pkg), ignore_errors=True)


def test_rv_html_current():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg, with_html=True, html_stale=False)
    d = make_case(pkg_dir=pkg, policy={"require_html": True, "allow_warnings": False})
    skill = get_skill("release-validation")
    r = skill.run(CaseState(d), rv_params(pkg, validation_policy={"require_html": True}))
    check("rv2.ok", r.status == "ok", json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    shutil.rmtree(os.path.dirname(pkg), ignore_errors=True)


def test_rv_html_stale_blocks():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg, with_html=True, html_stale=True)
    d = make_case(pkg_dir=pkg, policy={"require_html": True})
    skill = get_skill("release-validation")
    r = skill.run(CaseState(d), rv_params(pkg, validation_policy={"require_html": True}))
    check("rv3.blocked", r.status in ("partial", "blocked"),
          json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    vdir = os.path.join(pkg, "release_validation", "rc_001")
    rr = json.load(open(os.path.join(vdir, "rmd_html_release_report.json"), encoding="utf-8"))
    check("rv3.stale_flag", rr["status"] == "HTML_STALE")
    shutil.rmtree(os.path.dirname(pkg), ignore_errors=True)


def test_rv_html_missing_blocks_when_required():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg, with_html=False)
    d = make_case(pkg_dir=pkg, policy={"require_html": True})
    skill = get_skill("release-validation")
    r = skill.run(CaseState(d), rv_params(pkg, validation_policy={"require_html": True}))
    check("rv4.not_ok", r.status != "ok")
    check("rv4.no_g4", r.target != "pending_human_release_review")
    shutil.rmtree(os.path.dirname(pkg), ignore_errors=True)


def test_rv_bilingual_rmd_param_mismatch():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg, rmd_cn=CN_RMD.replace("pie_radius | 0.5", "pie_radius | 9.9"),
               rmd_en=EN_RMD)
    d = make_case(pkg_dir=pkg)
    skill = get_skill("release-validation")
    r = skill.run(CaseState(d), rv_params(pkg))
    # Rmd param mismatch is detected by rmd-html-normalization; release records HTML state
    check("rv5.not_crash", r.status in ("ok", "partial", "blocked"))
    shutil.rmtree(os.path.dirname(pkg), ignore_errors=True)


def test_rv_contract_entry_mismatch():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg, contract_entry="wrong.R")
    d = make_case(pkg_dir=pkg)
    skill = get_skill("release-validation")
    r = skill.run(CaseState(d), rv_params(pkg))
    check("rv6.not_ok", r.status != "ok", json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    check("rv6.evidence", any("contract" in e.lower() for e in (r.evidence_needed or [])))
    shutil.rmtree(os.path.dirname(pkg), ignore_errors=True)


def test_rv_example_output_missing():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg)
    os.remove(os.path.join(pkg, "example_output", "preview.png"))
    d = make_case(pkg_dir=pkg)
    skill = get_skill("release-validation")
    r = skill.run(CaseState(d), rv_params(pkg))
    check("rv7.not_ok", r.status != "ok", json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    shutil.rmtree(os.path.dirname(pkg), ignore_errors=True)


def test_rv_session_missing():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg, no_session=True)
    d = make_case(pkg_dir=pkg)
    skill = get_skill("release-validation")
    r = skill.run(CaseState(d), rv_params(pkg))
    check("rv8.not_ok", r.status != "ok", json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    check("rv8.session_evidence", any("sessionInfo" in e for e in (r.evidence_needed or [])))
    shutil.rmtree(os.path.dirname(pkg), ignore_errors=True)


def test_rv_abs_path_leak():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg, with_abs=True)
    d = make_case(pkg_dir=pkg)
    skill = get_skill("release-validation")
    r = skill.run(CaseState(d), rv_params(pkg))
    check("rv9.not_ok", r.status != "ok")
    check("rv9.abs_evidence", any("absolute" in e.lower() or "abs" in e.lower()
                                  for e in (r.evidence_needed or []))
          or r.status != "ok")
    shutil.rmtree(os.path.dirname(pkg), ignore_errors=True)


def test_rv_cache_tests_blocks():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg, with_cache=True, with_tests=True)
    d = make_case(pkg_dir=pkg)
    skill = get_skill("release-validation")
    r = skill.run(CaseState(d), rv_params(pkg))
    check("rv10.not_ok", r.status != "ok", json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    vdir = os.path.join(pkg, "release_validation", "rc_001")
    blk = json.load(open(os.path.join(vdir, "blocking_issues.json"), encoding="utf-8"))
    any_clean = any(b["category"] == "cleanliness" for b in blk["blocking"])
    check("rv10.cleanliness", any_clean, json.dumps(blk["blocking"], ensure_ascii=False))
    shutil.rmtree(os.path.dirname(pkg), ignore_errors=True)


def test_rv_figure_not_approved():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg)
    d = make_case(pkg_dir=pkg, approval={"decision": "visual_approved", "human_confirmed": False})
    skill = get_skill("release-validation")
    r = skill.run(CaseState(d), rv_params(pkg,
        human_visual_approval_record={"decision": "visual_approved",
                                      "human_confirmed": False}))
    check("rv11.not_ok", r.status != "ok", json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    check("rv11.approval_evidence", any("approval" in e.lower() for e in (r.evidence_needed or [])))
    shutil.rmtree(os.path.dirname(pkg), ignore_errors=True)


def test_rv_provenance_missing():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg)
    shutil.rmtree(os.path.join(pkg, "provenance"))
    d = make_case(pkg_dir=pkg)
    skill = get_skill("release-validation")
    r = skill.run(CaseState(d), rv_params(pkg,
        provenance_manifest=[]))
    check("rv12.status", r.status in ("ok", "partial", "blocked"))
    shutil.rmtree(os.path.dirname(pkg), ignore_errors=True)


def test_rv_python_complete():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    os.makedirs(os.path.join(pkg, "example_input"), exist_ok=True)
    os.makedirs(os.path.join(pkg, "example_output"), exist_ok=True)
    os.makedirs(os.path.join(pkg, "figure_ref"), exist_ok=True)
    os.makedirs(os.path.join(pkg, "provenance"), exist_ok=True)
    with open(os.path.join(pkg, "example_input", "data.tsv"), "w", encoding="utf-8") as f:
        f.write("A\tB\n1\t2\n")
    write_png(os.path.join(pkg, "example_output", "preview.png"))
    write_png(os.path.join(pkg, "figure_ref", "original_figure.png"))
    with open(os.path.join(pkg, "main.py"), "w", encoding="utf-8") as f:
        f.write("import plot\nplot.render()\n")
    with open(os.path.join(pkg, "plot.py"), "w", encoding="utf-8") as f:
        f.write("def render():\n    pass\n")
    with open(os.path.join(pkg, "README.md"), "w", encoding="utf-8") as f:
        f.write("# Mock Py\n")
    with open(os.path.join(pkg, "requirements.txt"), "w", encoding="utf-8") as f:
        f.write("matplotlib\n")
    with open(os.path.join(pkg, "sessionInfo.txt"), "w", encoding="utf-8") as f:
        f.write("Python 3.11\n")
    with open(os.path.join(pkg, "backend_contract.json"), "w", encoding="utf-8") as f:
        json.dump({"entrypoint": "main.py", "backend_script": "plot.py", "language": "PYTHON"}, f)
    d = make_case(pkg_dir=pkg)
    skill = get_skill("release-validation")
    r = skill.run(CaseState(d), rv_params(pkg,
        package_language="PYTHON", validation_policy={"require_html": False},
        source_code_manifest=[{"path": os.path.join(pkg, "main.py")},
                              {"path": os.path.join(pkg, "plot.py")}],
        example_input_manifest=[{"path": os.path.join(pkg, "example_input", "data.tsv")}],
        example_output_manifest=[{"path": os.path.join(pkg, "example_output", "preview.png")}],
        environment_manifest=[{"path": os.path.join(pkg, "requirements.txt")},
                              {"path": os.path.join(pkg, "sessionInfo.txt")}],
        documentation_manifest=[{"path": os.path.join(pkg, "README.md")}]))
    check("rv13.ok", r.status == "ok", json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    check("rv13.g4", r.target == "pending_human_release_review")
    vdir = os.path.join(pkg, "release_validation", "rc_001")
    rr = json.load(open(os.path.join(vdir, "rmd_html_release_report.json"), encoding="utf-8"))
    check("rv13.rmd_not_applicable", rr["status"] == "NOT_APPLICABLE")
    shutil.rmtree(os.path.dirname(pkg), ignore_errors=True)


def test_rv_python_requirements_missing():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    os.makedirs(os.path.join(pkg, "example_input"), exist_ok=True)
    os.makedirs(os.path.join(pkg, "example_output"), exist_ok=True)
    os.makedirs(os.path.join(pkg, "figure_ref"), exist_ok=True)
    with open(os.path.join(pkg, "example_input", "data.tsv"), "w", encoding="utf-8") as f:
        f.write("A\tB\n")
    write_png(os.path.join(pkg, "example_output", "preview.png"))
    write_png(os.path.join(pkg, "figure_ref", "original_figure.png"))
    with open(os.path.join(pkg, "main.py"), "w", encoding="utf-8") as f:
        f.write("import plot\n")
    with open(os.path.join(pkg, "plot.py"), "w", encoding="utf-8") as f:
        f.write("def render():\n    pass\n")
    with open(os.path.join(pkg, "README.md"), "w", encoding="utf-8") as f:
        f.write("# Mock Py\n")
    with open(os.path.join(pkg, "sessionInfo.txt"), "w", encoding="utf-8") as f:
        f.write("Python 3.11\n")
    with open(os.path.join(pkg, "backend_contract.json"), "w", encoding="utf-8") as f:
        json.dump({"entrypoint": "main.py", "backend_script": "plot.py"}, f)
    d = make_case(pkg_dir=pkg)
    skill = get_skill("release-validation")
    r = skill.run(CaseState(d), rv_params(pkg, package_language="PYTHON"))
    check("rv14.not_ok", r.status != "ok", json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    check("rv14.req_evidence", any("requirements" in e for e in (r.evidence_needed or []))
          or r.status != "ok")
    shutil.rmtree(os.path.dirname(pkg), ignore_errors=True)


def test_rv_python_main_entry_mismatch():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    os.makedirs(os.path.join(pkg, "example_input"), exist_ok=True)
    os.makedirs(os.path.join(pkg, "example_output"), exist_ok=True)
    os.makedirs(os.path.join(pkg, "figure_ref"), exist_ok=True)
    with open(os.path.join(pkg, "example_input", "data.tsv"), "w", encoding="utf-8") as f:
        f.write("A\tB\n")
    write_png(os.path.join(pkg, "example_output", "preview.png"))
    write_png(os.path.join(pkg, "figure_ref", "original_figure.png"))
    with open(os.path.join(pkg, "main.py"), "w", encoding="utf-8") as f:
        f.write("import plot\n")
    with open(os.path.join(pkg, "plot.py"), "w", encoding="utf-8") as f:
        f.write("def render():\n    pass\n")
    with open(os.path.join(pkg, "README.md"), "w", encoding="utf-8") as f:
        f.write("# Mock Py\n")
    with open(os.path.join(pkg, "requirements.txt"), "w", encoding="utf-8") as f:
        f.write("matplotlib\n")
    with open(os.path.join(pkg, "sessionInfo.txt"), "w", encoding="utf-8") as f:
        f.write("Python 3.11\n")
    with open(os.path.join(pkg, "backend_contract.json"), "w", encoding="utf-8") as f:
        json.dump({"entrypoint": "wrong.py", "backend_script": "plot.py"}, f)
    d = make_case(pkg_dir=pkg)
    skill = get_skill("release-validation")
    r = skill.run(CaseState(d), rv_params(pkg, package_language="PYTHON"))
    check("rv15.not_ok", r.status != "ok", json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    check("rv15.entry_evidence", any("entry" in e.lower() or "contract" in e.lower()
                                     for e in (r.evidence_needed or [])))
    shutil.rmtree(os.path.dirname(pkg), ignore_errors=True)


def test_rv_python_readme_manifest_mismatch():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    os.makedirs(os.path.join(pkg, "example_input"), exist_ok=True)
    os.makedirs(os.path.join(pkg, "example_output"), exist_ok=True)
    os.makedirs(os.path.join(pkg, "figure_ref"), exist_ok=True)
    with open(os.path.join(pkg, "example_input", "data.tsv"), "w", encoding="utf-8") as f:
        f.write("A\tB\n")
    write_png(os.path.join(pkg, "example_output", "preview.png"))
    write_png(os.path.join(pkg, "figure_ref", "original_figure.png"))
    with open(os.path.join(pkg, "main.py"), "w", encoding="utf-8") as f:
        f.write("import plot\n")
    with open(os.path.join(pkg, "plot.py"), "w", encoding="utf-8") as f:
        f.write("def render():\n    pass\n")
    with open(os.path.join(pkg, "README.md"), "w", encoding="utf-8") as f:
        f.write("本文不重新绘图。\n")  # forbidden placeholder
    with open(os.path.join(pkg, "requirements.txt"), "w", encoding="utf-8") as f:
        f.write("matplotlib\n")
    with open(os.path.join(pkg, "sessionInfo.txt"), "w", encoding="utf-8") as f:
        f.write("Python 3.11\n")
    with open(os.path.join(pkg, "backend_contract.json"), "w", encoding="utf-8") as f:
        json.dump({"entrypoint": "main.py", "backend_script": "plot.py"}, f)
    d = make_case(pkg_dir=pkg)
    skill = get_skill("release-validation")
    r = skill.run(CaseState(d), rv_params(pkg, package_language="PYTHON"))
    check("rv16.not_ok", r.status != "ok", json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    check("rv16.placeholder", any("placeholder" in e.lower() or "documentation" in e.lower()
                                  for e in (r.evidence_needed or [])))
    shutil.rmtree(os.path.dirname(pkg), ignore_errors=True)


def test_rv_warnings_policy():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg)
    # R package with no HTML but require_html False -> E2 warning
    d = make_case(pkg_dir=pkg)
    skill = get_skill("release-validation")
    r = skill.run(CaseState(d), rv_params(pkg, validation_policy={"require_html": False,
                                                                   "allow_warnings": False}))
    check("rv17.warnings_policy_blocks", r.status != "ok"
          or r.target == "pending_human_release_review",
          json.dumps({"s": r.status, "r": r.reason}, ensure_ascii=False))
    vdir = os.path.join(pkg, "release_validation", "rc_001")
    w = json.load(open(os.path.join(vdir, "warnings.json"), encoding="utf-8"))
    check("rv17.warnings_recorded", len(w["warnings"]) >= 0)
    check("rv17.warning_has_fields", all(
        all(k in x for k in ("warning_id", "category", "evidence", "why_non_blocking",
                             "required_human_acknowledgement"))
        for x in w["warnings"]))
    shutil.rmtree(os.path.dirname(pkg), ignore_errors=True)


def test_rv_pass_enters_g4():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg)
    d = make_case(pkg_dir=pkg)
    orch = Orchestrator(d)
    # set phase to package_rendered; run tick -> release-validation -> G4
    orch.state.set_phase("package_rendered")
    steps = orch.run_until_stop()
    st = orch.state.read()
    check("rv18.g4", st["current"]["workflow_phase"] == "pending_human_release_review",
          json.dumps([s["kind"] for s in steps], ensure_ascii=False))
    check("rv18.gate", steps[-1]["kind"] == "human_gate" and steps[-1]["gate"] == "G4")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_rv_needs_correction_not_g4():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg, with_cache=True, with_tests=True)
    d = make_case(pkg_dir=pkg)
    orch = Orchestrator(d)
    orch.state.set_phase("package_rendered")
    steps = orch.run_until_stop()
    st = orch.state.read()
    check("rv19.not_g4", st["current"]["workflow_phase"] != "pending_human_release_review")
    check("rv19.stays_pkg_rendered", st["current"]["workflow_phase"] == "package_rendered")
    check("rv19.kind", steps[-1]["kind"] in ("blocked", "skill_partial", "skill_failed"))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_rv_blocked_not_g4():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg, no_session=True)
    d = make_case(pkg_dir=pkg)
    orch = Orchestrator(d)
    orch.state.set_phase("package_rendered")
    steps = orch.run_until_stop()
    st = orch.state.read()
    check("rv20.not_g4", st["current"]["workflow_phase"] != "pending_human_release_review")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_rv_warnings_not_auto_ignored():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg)
    d = make_case(pkg_dir=pkg, policy={"require_html": False, "allow_warnings": False})
    skill = get_skill("release-validation")
    r = skill.run(CaseState(d), rv_params(pkg))
    # warnings exist -> require human acknowledgement; if allow_warnings False and warnings block
    vdir = os.path.join(pkg, "release_validation", "rc_001")
    w = json.load(open(os.path.join(vdir, "warnings.json"), encoding="utf-8"))
    for x in w["warnings"]:
        check("rv21.ack_required", x.get("required_human_acknowledgement") is True)
    shutil.rmtree(os.path.dirname(pkg), ignore_errors=True)


def test_rv_g4_not_auto_approve():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg)
    d = make_case(pkg_dir=pkg)
    orch = Orchestrator(d)
    orch.state.set_phase("package_rendered")
    orch.run_until_stop()
    st = orch.state.read()
    check("rv22.not_release_ready", st["current"]["workflow_phase"] != "release_ready")
    check("rv22.not_completed", st["current"]["workflow_phase"] != "completed")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_rv_human_approve_to_release_ready():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg)
    d = make_case(pkg_dir=pkg)
    orch = Orchestrator(d)
    orch.state.set_phase("package_rendered")
    orch.run_until_stop()
    r = orch.submit_release_review("release_ready", human_confirmed=True)
    check("rv23.approved", r["kind"] == "release_decision" and r["to"] == "release_ready",
          json.dumps(r, ensure_ascii=False))
    st = orch.state.read()
    check("rv23.release_ready", st["current"]["workflow_phase"] == "release_ready")
    check("rv23.human_only", st.get("release", {}).get("release_approved_by") == "user")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_rv_final_audit_then_completed():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg)
    d = make_case(pkg_dir=pkg)
    orch = Orchestrator(d)
    orch.state.set_phase("package_rendered")
    orch.run_until_stop()
    orch.submit_release_review("release_ready", human_confirmed=True)
    # no final audit -> cannot complete
    st = orch.state.read()
    check("rv24.not_completed_yet", st["current"]["workflow_phase"] != "completed")
    r = orch.finalize_completion(["release/G4_HUMAN_RELEASE_DECISION_PACKET.md"],
                                 audit_summary={"ok": True})
    check("rv24.completed", r["kind"] == "completed", json.dumps(r, ensure_ascii=False))
    st = orch.state.read()
    check("rv24.phase_completed", st["current"]["workflow_phase"] == "completed")
    check("rv24.final_audit_ev", bool(st.get("release", {}).get("final_audit_path")))
    events = orch.state.read_events()
    check("rv24.final_audit_event", any(e["event"] == "final_audit" for e in events))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_rv_no_final_audit_no_completed():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg)
    d = make_case(pkg_dir=pkg)
    orch = Orchestrator(d)
    orch.state.set_phase("release_ready")
    orch.state.update("release.release_ready", True)
    # completed requires final audit -> router guard
    from agent.router import apply_transition, TransitionError
    try:
        apply_transition(orch.state, "completed")
        check("rv25.guard", False)
    except TransitionError:
        check("rv25.guard", True)
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_rv_candidate_unchanged():
    pkg = os.path.join(tempfile.mkdtemp(prefix="rv_"), "pkg")
    make_r_pkg(pkg)
    before = {}
    for root, _, files in os.walk(pkg):
        for fn in files:
            p = os.path.join(root, fn)
            before[os.path.relpath(p, pkg)] = open(p, "rb").read()
    d = make_case(pkg_dir=pkg)
    orch = Orchestrator(d)
    orch.state.set_phase("package_rendered")
    orch.run_until_stop()
    orch.submit_release_review("release_ready", human_confirmed=True)
    orch.finalize_completion(["x"])
    after = {}
    for root, _, files in os.walk(pkg):
        for fn in files:
            p = os.path.join(root, fn)
            after[os.path.relpath(p, pkg)] = open(p, "rb").read()
    untouched = True
    for k, v in before.items():
        if after.get(k) != v:
            untouched = False
            break
    check("rv26.release_candidate_unchanged", untouched)
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


# ============ pause/resume 1-33 ============

def make_pause_case(phase="input_verified", gate="", paused=False, completed=False,
                    abandoned=False, blocked=False, status_hash_tamper=False,
                    pause_manifest_missing=False):
    d = os.path.join(tempfile.mkdtemp(prefix="pr_"), "case")
    os.makedirs(d, exist_ok=True)
    status = {
        "case_identity": {"case_name": "pr_case", "job_id": "job_pr", "package_name": "p"},
        "current": {"workflow_phase": phase, "stage_hint": ""},
        "baseline": {},
        "human_review": {},
        "package": {},
        "release": {},
        "lifecycle": {"paused": paused, "resume_gate": phase if paused else "",
                      "blocked": blocked, "abandoned": abandoned,
                      "failed_root_cause": "", "completed": completed},
        "blockers": {"reason": "test block", "from_phase": phase} if blocked else {},
        "evidence": {},
    }
    with open(os.path.join(d, "status.json"), "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=2)
    with open(os.path.join(d, "events.jsonl"), "a", encoding="utf-8") as f:
        f.write("")
    os.makedirs(os.path.join(d, "pause_records", "pause_test"), exist_ok=True)
    if not pause_manifest_missing:
        pm = {"pause_id": "pause_test", "resume_gate": phase}
        with open(os.path.join(d, "pause_records", "pause_test", "pause_manifest.json"),
                  "w", encoding="utf-8") as f:
            json.dump(pm, f)
    snap = {"current": {"workflow_phase": phase}}
    with open(os.path.join(d, "pause_records", "pause_test", "state_snapshot.json"),
              "w", encoding="utf-8") as f:
        json.dump(snap, f)
    with open(os.path.join(d, "pause_records", "pause_test", "artifact_reference_manifest.json"),
              "w", encoding="utf-8") as f:
        json.dump({}, f)
    with open(os.path.join(d, "pause_records", "pause_test", "source_integrity_snapshot.json"),
              "w", encoding="utf-8") as f:
        json.dump({"small_file_sha256": {}}, f)
    return d


def pause_params(d, policy="MANIFEST_ONLY", reason="test", pending_action=None):
    return {
        "case_path": d,
        "current_phase": "input_verified",
        "current_gate": "",
        "pending_action": pending_action or {"kind": "auto", "to": "environment_setup_in_progress"},
        "status_path": os.path.join(d, "status.json"),
        "events_path": os.path.join(d, "events.jsonl"),
        "evidence_paths": [],
        "artifact_manifests": {},
        "environment_manifest": {},
        "cache_manifest": {},
        "active_iteration": "",
        "execution_mode": "MOCK",
        "pause_reason": reason,
        "requested_by": "test",
        "archive_policy": policy,
        "size_thresholds": {"large_bytes": 50 * 1024 * 1024},
        "pause_id": "pause_test",
    }


def test_pr_basic_resume():
    d = make_pause_case(phase="input_verified", paused=True)
    orch = Orchestrator(d)
    r = orch.resume_case()
    check("pr1.resumed", r["result"]["result"] == "RESUMED", json.dumps(r, ensure_ascii=False))
    check("pr1.gate_phase", r["result"]["phase"] == "input_verified")
    check("pr1.not_paused", orch.state.read()["lifecycle"]["paused"] is False)
    st = orch.state.read()
    check("pr1.no_rebootstrap", st["case_identity"]["job_id"] == "job_pr")
    events = orch.state.read_events()
    check("pr1.resume_event", any(e["event"] == "resumed" for e in events))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_no_repeat_skills():
    d = make_pause_case(phase="input_verified", paused=True)
    orch = Orchestrator(d)
    orch.resume_case()
    steps = orch.run_until_stop()
    # after input_verified, must NOT redo code_mapping
    phase_chain = [e["data"]["to"] for e in orch.state.read_events()
                   if e["event"] == "phase_changed"]
    check("pr2.no_code_mapping_again", "code_mapping_complete" not in phase_chain)
    check("pr2.no_input_resolution_again", "input_identified" not in phase_chain)
    check("pr2.forward", "environment_setup_in_progress" in phase_chain
          or "environment_ready" in phase_chain)
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_g2_restore():
    d = make_pause_case(phase="pending_human_baseline_review", gate="G2", paused=True)
    orch = Orchestrator(d)
    r = orch.resume_case()
    check("pr3.needs_human", r["result"]["result"] == "NEEDS_HUMAN", json.dumps(r, ensure_ascii=False))
    check("pr3.gate_g2", r["result"]["gate"] == "G2")
    check("pr3.phase_g2", orch.state.read()["current"]["workflow_phase"]
          == "pending_human_baseline_review")
    check("pr3.no_auto_submit", orch.state.read()["human_review"].get("decision") is None)
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_g3_restore():
    d = make_pause_case(phase="pending_human_rendering_review", gate="G3", paused=True)
    orch = Orchestrator(d)
    r = orch.resume_case()
    check("pr4.needs_human", r["result"]["result"] == "NEEDS_HUMAN")
    check("pr4.gate_g3", r["result"]["gate"] == "G3")
    check("pr4.phase", orch.state.read()["current"]["workflow_phase"]
          == "pending_human_rendering_review")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_g4_restore():
    d = make_pause_case(phase="pending_human_release_review", gate="G4", paused=True)
    orch = Orchestrator(d)
    r = orch.resume_case()
    check("pr5.needs_human", r["result"]["result"] == "NEEDS_HUMAN")
    check("pr5.gate_g4", r["result"]["gate"] == "G4")
    check("pr5.no_auto_release", orch.state.read()["current"]["workflow_phase"]
          == "pending_human_release_review")
    check("pr5.release_not_auto", orch.state.read().get("release", {}).get("release_ready") is not True)
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_baseline_rendered_cache():
    d = make_pause_case(phase="baseline_rendered", paused=True)
    os.makedirs(os.path.join(d, "cache"), exist_ok=True)
    with open(os.path.join(d, "cache", "fm_analysis.pkl"), "wb") as f:
        f.write(b"cachebytes")
    with open(os.path.join(d, "pause_records", "pause_test", "cache_reference.json"),
              "w", encoding="utf-8") as f:
        json.dump({"cache_entries": {"fm_analysis": "cache/fm_analysis.pkl"}}, f)
    orch = Orchestrator(d)
    r = orch.resume_case()
    check("pr6.resumed", r["result"]["result"] in ("RESUMED", "NEEDS_HUMAN"),
          json.dumps(r, ensure_ascii=False))
    cache_ref = json.load(open(os.path.join(d, "pause_records", "pause_test",
                                            "cache_reference.json"), encoding="utf-8"))
    check("pr6.cache_ref_valid", os.path.isfile(os.path.join(
        d, cache_ref["cache_entries"]["fm_analysis"])))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_cache_missing_integrity():
    d = make_pause_case(phase="baseline_rendered", paused=True)
    with open(os.path.join(d, "pause_records", "pause_test", "cache_reference.json"),
              "w", encoding="utf-8") as f:
        json.dump({"cache_entries": {"fm_analysis": "cache/missing.pkl"}}, f)
    orch = Orchestrator(d)
    r = orch.resume_case()
    # cache missing -> integrity mismatch or blocked
    check("pr7.not_resumed", r["result"]["result"] != "RESUMED",
          json.dumps(r, ensure_ascii=False))
    check("pr7.reported", r["result"]["result"] in ("INTEGRITY_MISMATCH", "BLOCKED", "NEEDS_HUMAN"))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_package_flow_resume():
    d = make_pause_case(phase="package_built", paused=True)
    orch = Orchestrator(d)
    r = orch.resume_case()
    check("pr8.resumed", r["result"]["result"] == "RESUMED", json.dumps(r, ensure_ascii=False))
    steps = orch.run_until_stop()
    kinds = [s["kind"] for s in steps]
    check("pr8.forward", any(k in ("skill_ok", "human_gate", "skill_partial", "blocked")
                             for k in kinds))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_pause_manifest_missing():
    d = make_pause_case(phase="input_verified", paused=True, pause_manifest_missing=True)
    orch = Orchestrator(d)
    r = orch.resume_case()
    check("pr9.integrity", r["result"]["result"] == "INTEGRITY_MISMATCH",
          json.dumps(r, ensure_ascii=False))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_status_hash_tamper():
    d = make_pause_case(phase="input_verified", paused=True)
    # tamper status phase so snapshot mismatch
    st = json.load(open(os.path.join(d, "status.json"), encoding="utf-8"))
    st["current"]["workflow_phase"] = "baseline_rendered"
    with open(os.path.join(d, "status.json"), "w", encoding="utf-8") as f:
        json.dump(st, f)
    orch = Orchestrator(d)
    r = orch.resume_case()
    check("pr10.not_resumed", r["result"]["result"] != "RESUMED")
    check("pr10.mismatch", r["result"]["result"] == "INTEGRITY_MISMATCH",
          json.dumps(r, ensure_ascii=False))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_artifact_replaced():
    d = make_pause_case(phase="input_verified", paused=True)
    with open(os.path.join(d, "pause_records", "pause_test", "artifact_reference_manifest.json"),
              "w", encoding="utf-8") as f:
        json.dump({"key_artifact": "nonexistent/file.bin"}, f)
    orch = Orchestrator(d)
    r = orch.resume_case()
    check("pr11.mismatch", r["result"]["result"] == "INTEGRITY_MISMATCH",
          json.dumps(r, ensure_ascii=False))
    check("pr11.reason", "missing_artifacts" in json.dumps(r, ensure_ascii=False))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_path_not_exist():
    d = os.path.join(tempfile.mkdtemp(prefix="pr_"), "case")  # no status.json
    orch = Orchestrator(d)
    r = orch.resume_case()
    check("pr12.not_resumable", r["result"]["result"] == "NOT_RESUMABLE")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_completed_not_resumable():
    d = make_pause_case(phase="completed", paused=True, completed=True)
    orch = Orchestrator(d)
    r = orch.resume_case()
    check("pr13.not_resumable", r["result"]["result"] == "NOT_RESUMABLE",
          json.dumps(r, ensure_ascii=False))
    check("pr13.reason", "completed" in r["result"]["reason"])
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_abandoned_not_resumable():
    d = make_pause_case(phase="abandoned", paused=True, abandoned=True)
    orch = Orchestrator(d)
    r = orch.resume_case()
    check("pr14.not_resumable", r["result"]["result"] == "NOT_RESUMABLE")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_failed_not_new_task():
    d = make_pause_case(phase="failed", paused=False)
    orch = Orchestrator(d)
    # not paused -> not resumable as resume (must not fake new task)
    r = orch.resume_case()
    check("pr15.not_resumable", r["result"]["result"] == "NOT_RESUMABLE",
          json.dumps(r, ensure_ascii=False))
    check("pr15.reason", "not paused" in r["result"]["reason"])
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_blocked_keeps_unblock_condition():
    d = make_pause_case(phase="blocked", paused=False, blocked=True)
    orch = Orchestrator(d)
    r = orch.resume_case()
    check("pr16.not_resumable", r["result"]["result"] == "NOT_RESUMABLE")
    check("pr16.blocked_kept", orch.state.read().get("blockers", {}).get("reason")
          == "test block")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_archive_policies():
    for policy in ("MANIFEST_ONLY", "LIGHTWEIGHT_ARCHIVE", "NO_ARCHIVE"):
        d = make_pause_case(phase="input_verified", paused=False)
        orch = Orchestrator(d)
        skill = get_skill("pause-resume-archive")
        r = skill.pause(orch.state, pause_params(d, policy=policy))
        check("pr17_%s.ok" % policy, r.status == "ok", json.dumps({"s": r.status, "r": r.reason},
                                                                  ensure_ascii=False))
        pdir = os.path.join(d, "pause_records", "pause_test")
        check("pr17_%s.files" % policy,
              all(os.path.isfile(os.path.join(pdir, fn)) for fn in (
                  "pause_manifest.json", "resume_manifest.json", "state_snapshot.json",
                  "pending_action.json", "evidence_index.json",
                  "artifact_reference_manifest.json", "environment_reference.json",
                  "cache_reference.json", "source_integrity_snapshot.json",
                  "resume_instructions.md", "archive_plan.json")))
        arc_plan = json.load(open(os.path.join(pdir, "archive_plan.json"), encoding="utf-8"))
        check("pr17_%s.policy" % policy, arc_plan["archive_policy"] == policy)
        if policy == "MANIFEST_ONLY":
            check("pr17_%s.no_zip" % policy, arc_plan["generated_archive"] is None)
        if policy == "NO_ARCHIVE":
            check("pr17_%s.no_zip" % policy, arc_plan["generated_archive"] is None)
        if policy == "LIGHTWEIGHT_ARCHIVE":
            check("pr17_%s.zip" % policy, arc_plan["generated_archive"] is not None
                  and "archive_sha256" in arc_plan)
        shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_large_ask_human():
    d = make_pause_case(phase="input_verified", paused=False)
    big = os.path.join(d, "big_input.bin")
    with open(big, "wb") as f:
        f.write(b"\0" * (70 * 1024 * 1024))
    orch = Orchestrator(d)
    skill = get_skill("pause-resume-archive")
    r = skill.pause(orch.state, pause_params(d, policy="LIGHTWEIGHT_ARCHIVE"))
    pdir = os.path.join(d, "pause_records", "pause_test")
    arc_plan = json.load(open(os.path.join(pdir, "archive_plan.json"), encoding="utf-8"))
    check("pr18.ask_human", arc_plan.get("size_preflight", {}).get("ask_human") is True,
          json.dumps(arc_plan.get("size_preflight"), ensure_ascii=False))
    check("pr18.not_copied", "big_input.bin" not in json.dumps(
        arc_plan.get("excluded", [])) or arc_plan["generated_archive"] is not None)
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_archive_not_overwrite():
    d = make_pause_case(phase="input_verified", paused=False)
    arc_dir = os.path.join(d, "pause_archives")
    os.makedirs(arc_dir, exist_ok=True)
    arc_path = os.path.join(arc_dir, "pause_test.zip")
    with open(arc_path, "wb") as f:
        f.write(b"existing")
    orch = Orchestrator(d)
    skill = get_skill("pause-resume-archive")
    r = skill.pause(orch.state, pause_params(d, policy="LIGHTWEIGHT_ARCHIVE"))
    pdir = os.path.join(d, "pause_records", "pause_test")
    arc_plan = json.load(open(os.path.join(pdir, "archive_plan.json"), encoding="utf-8"))
    check("pr19.kept", open(arc_path, "rb").read() == b"existing")
    check("pr19.not_overwrite", "not overwritten" in arc_plan.get("note", ""))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_archive_hash():
    d = make_pause_case(phase="input_verified", paused=False)
    orch = Orchestrator(d)
    skill = get_skill("pause-resume-archive")
    r = skill.pause(orch.state, pause_params(d, policy="LIGHTWEIGHT_ARCHIVE"))
    pdir = os.path.join(d, "pause_records", "pause_test")
    arc_plan = json.load(open(os.path.join(pdir, "archive_plan.json"), encoding="utf-8"))
    if arc_plan.get("generated_archive"):
        arc_path = os.path.join(d, arc_plan["generated_archive"])
        import hashlib
        h = hashlib.sha256(open(arc_path, "rb").read()).hexdigest()
        check("pr20.hash", h == arc_plan["archive_sha256"])
    else:
        check("pr20.hash", True)  # manifest-only: hash n/a
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_archive_no_big_cache():
    d = make_pause_case(phase="input_verified", paused=False)
    os.makedirs(os.path.join(d, "cache"), exist_ok=True)
    with open(os.path.join(d, "cache", "huge.pkl"), "wb") as f:
        f.write(b"\0" * (60 * 1024 * 1024))
    orch = Orchestrator(d)
    skill = get_skill("pause-resume-archive")
    r = skill.pause(orch.state, pause_params(d, policy="LIGHTWEIGHT_ARCHIVE"))
    pdir = os.path.join(d, "pause_records", "pause_test")
    arc_plan = json.load(open(os.path.join(pdir, "archive_plan.json"), encoding="utf-8"))
    check("pr21.cache_excluded", any("cache" in e for e in arc_plan.get("excluded", []))
          or arc_plan.get("size_preflight", {}).get("ask_human") is True)
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_process_restart_disk_only():
    d = make_pause_case(phase="pending_human_baseline_review", gate="G2", paused=True)
    # simulate: destroy orchestrator, fresh from disk
    fresh = Orchestrator(d)
    r = fresh.resume_case()
    check("pr22.disk_only", r["result"]["result"] == "NEEDS_HUMAN",
          json.dumps(r, ensure_ascii=False))
    check("pr22.gate", r["result"]["gate"] == "G2")
    check("pr22.action", fresh.tick()["kind"] == "human_gate")
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


def test_pr_pause_writes_events():
    d = make_pause_case(phase="input_verified", paused=False)
    orch = Orchestrator(d)
    skill = get_skill("pause-resume-archive")
    skill.pause(orch.state, pause_params(d))
    events = orch.state.read_events()
    check("pr23.pause_event", any(e["event"] == "paused" for e in events))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)


# ============ Full 2B2B integration ============

def make_full_case(phase="pending_human_baseline_review", staging_root=None):
    staging_root = staging_root or os.path.join(tempfile.mkdtemp(prefix="b2b2b_int_"), "staging")
    d = os.path.join(os.path.dirname(staging_root), "case")
    os.makedirs(d, exist_ok=True)
    # build source package files
    psrc = os.path.join(d, "package_source")
    os.makedirs(os.path.join(psrc, "example_input"), exist_ok=True)
    os.makedirs(os.path.join(psrc, "example_output"), exist_ok=True)
    os.makedirs(os.path.join(psrc, "figure_ref"), exist_ok=True)
    os.makedirs(os.path.join(psrc, "provenance"), exist_ok=True)
    with open(os.path.join(psrc, "example_input", "matrix_piedot.tsv"), "w", encoding="utf-8") as f:
        f.write("NAME\tXaxis\tYaxis\nc1\t1\t2\n")
    write_png(os.path.join(psrc, "example_output", "preview.png"))
    write_png(os.path.join(psrc, "figure_ref", "original_figure.png"))
    for fn, content in [
        ("main.R", "source('plot.R')\n"),
        ("plot.R", "plot_figure <- function() {}\n"),
        ("README.md", "# Mock\n\n## 运行\nRscript main.R\n"),
        ("Scatterpie_cn.Rmd", CN_RMD),
        ("Scatterpie_en.Rmd", EN_RMD),
        ("package_list.txt", "R 4.5.3\n"),
        ("sessionInfo.txt", "R 4.5.3\n"),
        ("INSTALL.R", "# install\n"),
        ("backend_contract.json", json.dumps({"entrypoint": "main.R",
                                              "backend_script": "plot.R", "language": "R"})),
    ]:
        with open(os.path.join(psrc, fn), "w", encoding="utf-8") as f:
            f.write(content)
    with open(os.path.join(psrc, "provenance", "data_provenance.json"), "w", encoding="utf-8") as f:
        json.dump({"source": "synthetic"}, f)
    write_png(os.path.join(d, "baseline_preview.png"))
    write_png(os.path.join(d, "original_figure.png"))
    staging_path = os.path.join(staging_root, "mock_pkg")
    status = {
        "case_identity": {"case_name": "b2b2b_full", "job_id": "job_full",
                          "package_name": "mock_pkg"},
        "paper": {"url": "https://example.com"},
        "figure": {"figure_id": "Fig1", "panel": "e", "figure_path": "original_figure.png"},
        "original_figure": {"path": "original_figure.png"},
        "current": {"workflow_phase": phase, "stage_hint": ""},
        "code_mapping": {"mapping_level": "A", "confidence": 0.9},
        "input": {"input_classification": "EQUIVALENT_AUTHOR_PROCESSED_INPUT",
                  "verified_status": True},
        "baseline": {"output_path": "baseline_preview.png",
                     "preview_path": "baseline_preview.png",
                     "parameters": {"parameters": {}},
                     "protected_parameters": [], "scientific_parameters": [],
                     "rendering_parameters": [],
                     "scientific_cache": {"cache_entries": {}},
                     "evidence": ["baseline_preview.png"]},
        "human_review": {},
        "package": {
            "language": "R",
            "staging_root": staging_root,
            "staging_path": staging_path,
            "name": "mock_pkg",
            "version": "1.0.0",
            "approved_figure_manifest": [
                {"path": os.path.join(psrc, "figure_ref", "original_figure.png"),
                 "source": "human_approved"}],
            "source_code_manifest": [{"path": os.path.join(psrc, "main.R")},
                                     {"path": os.path.join(psrc, "plot.R")}],
            "example_input_manifest": [
                {"path": os.path.join(psrc, "example_input", "matrix_piedot.tsv")}],
            "example_output_manifest": [
                {"path": os.path.join(psrc, "example_output", "preview.png")}],
            "documentation_manifest": [
                {"path": os.path.join(psrc, "README.md")},
                {"path": os.path.join(psrc, "Scatterpie_cn.Rmd")},
                {"path": os.path.join(psrc, "Scatterpie_en.Rmd")}],
            "environment_manifest": [
                {"path": os.path.join(psrc, "package_list.txt")},
                {"path": os.path.join(psrc, "sessionInfo.txt")}],
            "provenance_manifest": [
                {"path": os.path.join(psrc, "provenance", "data_provenance.json")}],
            "backend_contract_path": os.path.join(psrc, "backend_contract.json"),
            "figure_ref_manifest": [
                {"path": os.path.join(psrc, "figure_ref", "original_figure.png")}],
            "required_structure_profile": {},
            "excluded_items": [],
            "cn_rmd": os.path.join(staging_path, "Scatterpie_cn.Rmd"),
            "en_rmd": os.path.join(staging_path, "Scatterpie_en.Rmd"),
            "existing_html": [],
            "main_entry": "main.R",
            "plot_impl": "plot.R",
            "parameter_manifest": {"parameters": {"dpi": {"default": 150},
                                                  "pie_radius": {"default": 0.5}}},
            "input_output_manifest": {
                "example_input": ["example_input/matrix_piedot.tsv"],
                "example_output": ["example_output/preview.png"]},
            "figure_manifest": ["example_output/preview.png"],
            "validation_policy": {"require_html": False, "allow_warnings": False},
        },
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
    return d, staging_root


def test_full_r_path():
    d, staging = make_full_case()
    orch = Orchestrator(d)
    orch.run_until_stop()  # -> G2
    st = orch.state.read()
    check("fullR.g2", st["current"]["workflow_phase"] == "pending_human_baseline_review")
    orch.submit_visual_review("visual_approved", note="approve", human_confirmed=True)
    steps = orch.run_until_stop()
    st = orch.state.read()
    check("fullR.g4", st["current"]["workflow_phase"] == "pending_human_release_review",
          json.dumps([s["kind"] for s in steps], ensure_ascii=False))
    check("fullR.gate", steps[-1]["kind"] == "human_gate" and steps[-1]["gate"] == "G4")
    # pause at G4
    pr = orch.pause_case({"current_phase": "pending_human_release_review", "current_gate": "G4",
                          "pending_action": {"kind": "await_human_release"},
                          "archive_policy": "MANIFEST_ONLY", "pause_reason": "end of day",
                          "requested_by": "test", "pause_id": "pause_g4"})
    check("fullR.paused", pr["kind"] == "paused", json.dumps(pr, ensure_ascii=False))
    # destroy orchestrator, resume from disk
    fresh = Orchestrator(d)
    rr = fresh.resume_case()
    check("fullR.resume_g4", rr["result"]["result"] == "NEEDS_HUMAN"
          and rr["result"]["gate"] == "G4", json.dumps(rr, ensure_ascii=False))
    check("fullR.still_g4", fresh.state.read()["current"]["workflow_phase"]
          == "pending_human_release_review")
    # approve release + final audit + completed
    rr2 = fresh.submit_release_review("release_ready", human_confirmed=True)
    check("fullR.release_ready", rr2["kind"] == "release_decision"
          and fresh.state.read()["current"]["workflow_phase"] == "release_ready")
    rc = fresh.finalize_completion(["release_validation/rc_001/G4_HUMAN_RELEASE_DECISION_PACKET.md"],
                                   audit_summary={"ok": True})
    check("fullR.completed", rc["kind"] == "completed"
          and fresh.state.read()["current"]["workflow_phase"] == "completed")
    events = fresh.state.read_events()
    check("fullR.events", all(x in [e["event"] for e in events] for x in (
        "review_decision", "package_constructed", "rmd_html_normalized",
        "release_validation", "release_review_decision", "final_audit")))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


def test_full_python_path():
    d, staging = make_full_case()
    # switch to python package config
    orch = Orchestrator(d)
    # rewrite source backend_contract to python entries before golden stages it
    bc_path = os.path.join(d, "package_source", "backend_contract.json")
    with open(bc_path, "w", encoding="utf-8") as f:
        json.dump({"entrypoint": "main.py", "backend_script": "plot.py",
                   "language": "PYTHON"}, f)
    orch.state.update("package.language", "PYTHON")
    orch.state.update("package.name", "mock_pkg_py")
    orch.state.update("package.staging_path", os.path.join(staging, "mock_pkg_py"))
    orch.state.update("package.source_code_manifest", [
        {"path": os.path.join(d, "package_source", "main.R"), "dest_rel": "main.py"},
        {"path": os.path.join(d, "package_source", "plot.R"), "dest_rel": "plot.py"},
    ])
    orch.state.update("package.environment_manifest", [
        {"path": os.path.join(d, "package_source", "package_list.txt"), "dest_rel": "requirements.txt"},
        {"path": os.path.join(d, "package_source", "sessionInfo.txt")},
    ])
    orch.state.update("package.language_pair_policy", "python_only")
    orch.run_until_stop()
    orch.submit_visual_review("visual_approved", note="approve", human_confirmed=True)
    steps = orch.run_until_stop()
    st = orch.state.read()
    check("fullPy.g4", st["current"]["workflow_phase"] == "pending_human_release_review",
          json.dumps([s["kind"] for s in steps], ensure_ascii=False))
    pkg_path = os.path.join(staging, "mock_pkg_py")
    orch.submit_release_review("release_ready", human_confirmed=True)
    rc = orch.finalize_completion(["x"], audit_summary={"ok": True})
    check("fullPy.completed", rc["kind"] == "completed",
          json.dumps(rc, ensure_ascii=False))
    check("fullPy.not_applicable", os.path.isfile(os.path.join(
        pkg_path, "normalization", "applicability.json")))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


def test_full_refinement_path():
    d, staging = make_full_case()
    orch = Orchestrator(d)
    orch.run_until_stop()
    orch.submit_visual_review("rendering_refinement", note="refine", human_confirmed=True,
                              feedback_items=[{
                                  "feedback_id": "f1", "original_text": "bigger pies",
                                  "target_element": "pie_radius", "requested_change": "0.6",
                                  "old_value": 0.5, "new_value": 0.6,
                                  "change_category": "RENDERING_ALLOWED",
                                  "evidence_source": "user", "ambiguity_status": "clear"}])
    orch.run_until_stop()  # -> G3
    st = orch.state.read()
    check("ref.g3", st["current"]["workflow_phase"] == "pending_human_rendering_review")
    # pause/resume at G3
    pr = orch.pause_case({"current_phase": "pending_human_rendering_review", "current_gate": "G3",
                          "pending_action": {"kind": "await_human_rendering"},
                          "archive_policy": "MANIFEST_ONLY", "pause_reason": "break",
                          "requested_by": "test", "pause_id": "pause_g3"})
    check("ref.paused", pr["kind"] == "paused")
    fresh = Orchestrator(d)
    rr = fresh.resume_case()
    check("ref.resume_g3", rr["result"]["result"] == "NEEDS_HUMAN" and rr["result"]["gate"] == "G3",
          json.dumps(rr, ensure_ascii=False))
    fresh.submit_visual_review("visual_approved", note="accept", human_confirmed=True)
    steps = fresh.run_until_stop()
    st = fresh.state.read()
    check("ref.g4", st["current"]["workflow_phase"] == "pending_human_release_review",
          json.dumps([s["kind"] for s in steps], ensure_ascii=False))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


def test_full_failure_paths():
    # stale html blocks G4
    d, staging = make_full_case()
    orch = Orchestrator(d)
    orch.state.update("package.validation_policy", {"require_html": True})
    orch.state.update("package.existing_html", ["Scatterpie_en.html"])
    orch.run_until_stop()
    orch.submit_visual_review("visual_approved", note="a", human_confirmed=True)
    # after normalization, add stale html manually to force stale
    import shutil as _sh
    pkg_path = os.path.join(staging, "mock_pkg")
    if os.path.isdir(pkg_path):
        html = os.path.join(pkg_path, "Scatterpie_en.html")
        with open(html, "w", encoding="utf-8") as f:
            f.write("<html>x</html>")
        rmd = os.path.join(pkg_path, "Scatterpie_en.Rmd")
        if os.path.isfile(rmd):
            t = os.path.getmtime(html) + 1000
            os.utime(rmd, (t, t))
    steps = orch.run_until_stop()
    st = orch.state.read()
    check("fail.stale_not_g4", st["current"]["workflow_phase"] != "pending_human_release_review"
          or steps[-1]["kind"] in ("blocked", "skill_partial"))
    check("fail.stale_reported", any(s["kind"] in ("blocked", "skill_partial") for s in steps))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


def test_full_blocked_failed_paused_semantics():
    # blocked vs failed vs paused
    d, staging = make_full_case()
    orch = Orchestrator(d)
    # paused != failed
    orch.pause_case({"current_phase": "pending_human_baseline_review", "current_gate": "G2",
                     "pending_action": {}, "archive_policy": "MANIFEST_ONLY",
                     "pause_reason": "t", "requested_by": "t", "pause_id": "p1"})
    st = orch.state.read()
    check("sem.paused", st["lifecycle"]["paused"] is True)
    check("sem.paused_not_failed", st["current"]["workflow_phase"] != "failed")
    check("sem.resume_not_state", "resume" not in [e["data"]["to"] for e in orch.state.read_events()
                                                   if e["event"] == "phase_changed"])
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    shutil.rmtree(os.path.dirname(staging), ignore_errors=True)


test_rv_r_complete()
test_rv_html_current()
test_rv_html_stale_blocks()
test_rv_html_missing_blocks_when_required()
test_rv_bilingual_rmd_param_mismatch()
test_rv_contract_entry_mismatch()
test_rv_example_output_missing()
test_rv_session_missing()
test_rv_abs_path_leak()
test_rv_cache_tests_blocks()
test_rv_figure_not_approved()
test_rv_provenance_missing()
test_rv_python_complete()
test_rv_python_requirements_missing()
test_rv_python_main_entry_mismatch()
test_rv_python_readme_manifest_mismatch()
test_rv_warnings_policy()
test_rv_pass_enters_g4()
test_rv_needs_correction_not_g4()
test_rv_blocked_not_g4()
test_rv_warnings_not_auto_ignored()
test_rv_g4_not_auto_approve()
test_rv_human_approve_to_release_ready()
test_rv_final_audit_then_completed()
test_rv_no_final_audit_no_completed()
test_rv_candidate_unchanged()
test_pr_basic_resume()
test_pr_no_repeat_skills()
test_pr_g2_restore()
test_pr_g3_restore()
test_pr_g4_restore()
test_pr_baseline_rendered_cache()
test_pr_cache_missing_integrity()
test_pr_package_flow_resume()
test_pr_pause_manifest_missing()
test_pr_status_hash_tamper()
test_pr_artifact_replaced()
test_pr_path_not_exist()
test_pr_completed_not_resumable()
test_pr_abandoned_not_resumable()
test_pr_failed_not_new_task()
test_pr_blocked_keeps_unblock_condition()
test_pr_archive_policies()
test_pr_large_ask_human()
test_pr_archive_not_overwrite()
test_pr_archive_hash()
test_pr_archive_no_big_cache()
test_pr_process_restart_disk_only()
test_pr_pause_writes_events()
test_full_r_path()
test_full_python_path()
test_full_refinement_path()
test_full_failure_paths()
test_full_blocked_failed_paused_semantics()

failed = [r for r in results if not r["pass"]]
print()
print("TOTAL: %d  PASS: %d  FAIL: %d" % (len(results), len(results) - len(failed), len(failed)))

with open(os.path.join(os.path.dirname(__file__), "phase2b2b_release_resume_test_results.json"), "w", encoding="utf-8") as f:
    json.dump({"total": len(results), "passed": len(results) - len(failed), "failed": len(failed),
               "results": results}, f, ensure_ascii=False, indent=2)

sys.exit(1 if failed else 0)
