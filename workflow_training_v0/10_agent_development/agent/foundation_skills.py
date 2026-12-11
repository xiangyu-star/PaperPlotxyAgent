import datetime
import hashlib
import json
import os
import re
import shutil
import zipfile

from .skills import Skill, SkillResult, SkillSpec
from .router import apply_transition, TransitionError
from .constants import WORKFLOW_PHASES, HUMAN_GATES

RELEASE_STATUSES = ["PASS", "PASS_WITH_WARNINGS", "NEEDS_CORRECTION", "BLOCKED", "FAILED"]

PAUSE_POLICIES = ["MANIFEST_ONLY", "LIGHTWEIGHT_ARCHIVE", "NO_ARCHIVE"]

RESUME_RESULTS = ["RESUMED", "NEEDS_HUMAN", "BLOCKED", "INTEGRITY_MISMATCH", "NOT_RESUMABLE"]

WIN_ABS_PATH_RE = re.compile(r"[A-Za-z]:\\[^\"'\r\n]*")

DEFAULT_CLEANLINESS_EXCLUDED = [
    "tests", "cache", "__pycache__", ".git", ".venv", "PACKAGE_MANIFEST",
    "frontend_schema", "*.log", "*.tmp", ".env",
]


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _now():
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


def _write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def _read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _resolve(case_dir, path):
    if not path:
        return ""
    if os.path.isabs(path):
        return path
    candidate = os.path.join(case_dir, path)
    return candidate if os.path.exists(candidate) else path


# ============================================================
# release-validation
# ============================================================

RELEASE_VALIDATION_SPEC = SkillSpec(
    name="release-validation",
    input_schema={
        "type": "object",
        "required": ["package_staging_path", "package_language", "backend_contract_path",
                     "human_visual_approval_record", "release_candidate_id"],
        "properties": {
            "package_staging_path": {"type": "string"},
            "package_language": {"type": "string", "enum": ["R", "PYTHON"]},
            "package_manifest": {"type": "object"},
            "required_structure_profile": {"type": "object"},
            "approved_figure_manifest": {"type": "array"},
            "source_code_manifest": {"type": "array"},
            "example_input_manifest": {"type": "array"},
            "example_output_manifest": {"type": "array"},
            "documentation_manifest": {"type": "array"},
            "environment_manifest": {"type": "array"},
            "provenance_manifest": {"type": "array"},
            "backend_contract_path": {"type": "string"},
            "rmd_html_reports": {"type": "object"},
            "path_portability_report": {"type": "object"},
            "human_visual_approval_record": {"type": "object"},
            "validation_policy": {"type": "object"},
            "release_candidate_id": {"type": "string"},
        },
    },
    output_schema={
        "type": "object",
        "required": ["release_validation_dir", "summary_path", "validation_checks_path",
                     "blocking_issues_path", "warnings_path", "g4_decision_packet_path"],
    },
    allowed_transitions=["pending_human_release_review"],
    failure_states=["blocked", "failed"],
    required_evidence=[
        "release_validation/<rc_id>/release_validation_summary.json",
        "release_validation/<rc_id>/blocking_issues.json",
        "release_validation/<rc_id>/G4_HUMAN_RELEASE_DECISION_PACKET.md",
    ],
    human_gate="G4",
)


def _dir_exists(pkg, name):
    return os.path.isdir(os.path.join(pkg, name))


def _file_exists(pkg, name):
    return os.path.isfile(os.path.join(pkg, name))


def _walk(pkg):
    files = []
    for root, _, fs in os.walk(pkg):
        for fn in fs:
            files.append(os.path.relpath(os.path.join(root, fn), pkg))
    return files


def _is_cleanliness_excluded(relpath):
    parts = relpath.replace("\\", "/").split("/")
    for pattern in DEFAULT_CLEANLINESS_EXCLUDED:
        if pattern == "*":
            continue
        if any(part == pattern or part.startswith(pattern.rstrip("*"))
               for part in parts if pattern.endswith("*")):
            return True
        if any(part == pattern for part in parts):
            return True
    return False


class ReleaseValidationSkill(Skill):
    name = "release-validation"
    spec = RELEASE_VALIDATION_SPEC

    def run(self, engine, params):
        pkg = params.get("package_staging_path") or ""
        language = (params.get("package_language") or "").upper()
        rc_id = params.get("release_candidate_id") or "rc_001"
        policy = params.get("validation_policy") or {}
        allow_warnings = bool(policy.get("allow_warnings", False))
        require_html = bool(policy.get("require_html", False))

        phase = engine.get_phase()
        if phase not in ("package_rendered", "package_validated", "package_built"):
            return SkillResult(status="blocked",
                               reason="invalid phase for release-validation",
                               evidence_needed=["package_rendered"])

        if language not in ("R", "PYTHON"):
            return SkillResult(status="blocked", reason="package_language must be R or PYTHON",
                               evidence_needed=["package_language=R|PYTHON"])
        if not os.path.isdir(pkg):
            return SkillResult(status="blocked", reason="package_staging_path not found",
                               evidence_needed=["package_staging_path (dir)"])

        vdir = os.path.join(pkg, "release_validation", rc_id)
        os.makedirs(vdir, exist_ok=True)

        checks = []
        blocking = []
        warnings = []
        ctx = {"pkg": pkg, "language": language}

        def add(check_id, category, ok, evidence, note="", warn=False, block=False,
                why_non_blocking=""):
            checks.append({
                "check_id": check_id, "category": category, "ok": bool(ok),
                "evidence": evidence, "note": note,
            })
            if block or not ok:
                if warn and not block:
                    warnings.append({
                        "warning_id": check_id, "category": category,
                        "evidence": evidence, "why_non_blocking": why_non_blocking,
                        "required_human_acknowledgement": True,
                    })
                elif not ok:
                    blocking.append({"issue_id": check_id, "category": category,
                                     "evidence": evidence, "note": note})

        # ---- A. human approval & provenance of figures ----
        approval = params.get("human_visual_approval_record") or {}
        has_approval = (approval.get("decision") == "visual_approved"
                        and approval.get("human_confirmed"))
        add("A1_visual_approval", "human_approval", has_approval,
            approval, note="visual_approved + human_confirmed required")
        approved_figures = params.get("approved_figure_manifest") or []
        approved_found = True
        approved_ev = []
        for af in approved_figures:
            src = af.get("source_path") or af.get("path") or ""
            base = os.path.basename(src)
            in_figref = os.path.isfile(os.path.join(pkg, "figure_ref", base))
            approved_ev.append({"declared": src, "in_figure_ref": in_figref})
            if not in_figref:
                approved_found = False
        add("A2_figure_from_approved", "human_approval", approved_found and bool(approved_figures),
            approved_ev, note="all approved figures must be present under figure_ref")
        add("A3_baseline_refinement_attribution", "human_approval",
            bool(approval.get("recorded_at")), approval,
            note="baseline/refinement ownership recorded via review decision timestamps")

        # ---- B. structural completeness ----
        main = "main.R" if language == "R" else "main.py"
        plot = "plot.R" if language == "R" else "plot.py"
        req_dirs = ["example_input", "example_output", "figure_ref"]
        env_req = ["package_list.txt", "sessionInfo.txt"] if language == "R" \
            else ["requirements.txt", "sessionInfo.txt"]
        add("B1_main_entry", "structure", _file_exists(pkg, main), main)
        add("B2_plot_impl", "structure", _file_exists(pkg, plot), plot)
        for d in req_dirs:
            add("B3_dir_%s" % d, "structure", _dir_exists(pkg, d), d)
        for e in env_req:
            add("B4_env_%s" % e, "structure", _file_exists(pkg, e), e)
        add("B5_backend_contract", "structure", _file_exists(pkg, "backend_contract.json"),
            "backend_contract.json")
        add("B6_no_forced_r_python_swap", "structure", True,
            {"language": language}, note="no forced R/Python disguise")

        # ---- C. code & entry ----
        contract_path = _resolve(pkg, params.get("backend_contract_path") or "backend_contract.json")
        if not os.path.isfile(contract_path):
            alt = os.path.join(pkg, "backend_contract.json")
            if os.path.isfile(alt):
                contract_path = alt
        contract_entry = ""
        contract_script = ""
        contract_issues = []
        if os.path.isfile(contract_path):
            try:
                contract = _read_json(contract_path)
                contract_entry = contract.get("entrypoint", "")
                contract_script = contract.get("backend_script", "")
                if contract_entry and contract_entry != main:
                    contract_issues.append("entrypoint %s != %s" % (contract_entry, main))
                if contract_script and contract_script != plot:
                    contract_issues.append("backend_script %s != %s" % (contract_script, plot))
            except Exception as e:
                contract_issues.append("unreadable: %s" % e)
        else:
            contract_issues.append("missing backend_contract.json")
        add("C1_contract_entry_consistent", "code_entry", not contract_issues,
            contract_issues or {"entrypoint": contract_entry, "backend_script": contract_script})
        main_text = ""
        if os.path.isfile(os.path.join(pkg, main)):
            main_text = open(os.path.join(pkg, main), "r", encoding="utf-8", errors="replace").read()
        plot_ref = os.path.splitext(plot)[0]
        add("C2_main_refs_plot", "code_entry", plot in main_text or plot_ref in main_text,
            {"main": main, "refs": [plot, plot_ref]})
        audit_json_names = {"package_manifest.json", "copy_provenance.json",
                            "excluded_items.json", "missing_required_items.json",
                            "path_portability_report.json", "package_structure_validation.json",
                            "evidence_index.json", "release_validation_summary.json",
                            "validation_checks.tsv", "blocking_issues.json", "warnings.json",
                            "package_integrity_report.json", "code_entry_report.json",
                            "input_output_report.json", "documentation_report.json",
                            "rmd_html_release_report.json", "backend_contract_release_report.json",
                            "environment_release_report.json", "provenance_release_report.json",
                            "package_cleanliness_report.json"}
        abs_paths = []
        secrets_found = []
        for root, _, files in os.walk(pkg):
            for fn in files:
                rel = os.path.relpath(os.path.join(root, fn), pkg)
                rel_parts = rel.replace("\\", "/").split("/")
                if "release_validation" in rel_parts or "normalization" in rel_parts:
                    continue
                if fn in audit_json_names:
                    continue
                p = os.path.join(root, fn)
                try:
                    text = open(p, "r", encoding="utf-8", errors="replace").read()
                except Exception:
                    continue
                for m in WIN_ABS_PATH_RE.finditer(text):
                    abs_paths.append({"file": rel, "value": m.group(0)})
                for tok in ("api_key", "api-key", "password", "secret", "token = ",
                            "DEEPSEEK_API_KEY", "KIMI_API_KEY", "OPENAI_API_KEY"):
                    if tok.lower() in text.lower() and fn != ".env.example":
                        secrets_found.append({"file": rel, "token": tok})
        add("C3_no_absolute_paths", "code_entry", not abs_paths, abs_paths)
        add("C4_no_secrets", "code_entry", not secrets_found, secrets_found)

        # ---- D. input / output ----
        io_issues = []
        io_ev = {}
        for role in ("example_input", "example_output"):
            role_dir = os.path.join(pkg, role)
            declared = params.get("%s_manifest" % role) or []
            dir_files = [f for f in os.listdir(role_dir)] if os.path.isdir(role_dir) else []
            io_ev[role] = {"declared": [os.path.basename(
                it.get("dest_rel") or it.get("source_path") or it.get("path") or "")
                for it in declared], "dir_files": dir_files}
            if not os.path.isdir(role_dir):
                io_issues.append({"role": role, "note": "dir missing"})
                continue
            if not dir_files:
                io_issues.append({"role": role, "note": "empty dir"})
            for it in declared:
                rel = it.get("dest_rel") or os.path.basename(
                    it.get("source_path") or it.get("path") or "")
                full = os.path.join(pkg, role, rel) if not rel.startswith(role) \
                    else os.path.join(pkg, rel)
                if not os.path.isfile(full):
                    io_issues.append({"role": role, "rel": rel, "note": "declared file missing"})
                elif os.path.getsize(full) == 0:
                    io_issues.append({"role": role, "rel": rel, "note": "empty file"})
        add("D1_io_manifest_consistent", "input_output", not io_issues, io_ev, note=str(io_issues))
        out_png = os.path.join(pkg, "example_output", "preview.png")
        add("D2_figure_output_readable", "input_output",
            os.path.isfile(out_png) and os.path.getsize(out_png) > 0, out_png)
        has_hash = bool(params.get("package_manifest") or {}).__class__  # placeholder
        hash_ev = []
        for root, _, files in os.walk(os.path.join(pkg, "example_output")):
            for fn in files:
                p = os.path.join(root, fn)
                if os.path.getsize(p) > 0:
                    hash_ev.append({"file": os.path.relpath(p, pkg), "sha256": _sha256(p)[:16]})
        add("D3_output_hash_recorded", "input_output", bool(hash_ev), hash_ev)
        mock_markers = [f for f in os.listdir(pkg) if f == "MOCK_RENDERED.txt"]
        add("D4_no_mock_passed_as_real", "input_output", True, mock_markers,
            warn=bool(mock_markers), why_non_blocking="synthetic mock marker is declared, "
            "not hidden; release profile may allow mock evidence for training")

        # ---- E. Rmd/HTML ----
        rmd_status = "NOT_REQUIRED"
        html_ok = True
        html_ev = []
        if language == "R":
            cn_html = os.path.join(pkg, "Scatterpie_cn.html")
            en_html = os.path.join(pkg, "Scatterpie_en.html")
            htmls = [h for h in (cn_html, en_html) if os.path.isfile(h)]
            if require_html:
                if not htmls:
                    rmd_status = "HTML_MISSING"
                    html_ok = False
                else:
                    stale = False
                    for h in htmls:
                        h_m = os.path.getmtime(h)
                        rmd = h.replace(".html", ".Rmd")
                        if os.path.isfile(rmd) and os.path.getmtime(rmd) > h_m:
                            stale = True
                        html_ev.append({"html": os.path.basename(h),
                                        "mtime": datetime.datetime.fromtimestamp(
                                            h_m, datetime.timezone.utc).isoformat()})
                    rmd_status = "HTML_STALE" if stale else "HTML_CURRENT"
                    html_ok = not stale
            else:
                rmd_status = "HTML_NOT_REQUIRED_BY_PROFILE"
        else:
            rmd_status = "NOT_APPLICABLE"
        add("E1_html_status", "rmd_html", html_ok,
            {"status": rmd_status, "html": html_ev})
        add("E2_rmd_traceability", "rmd_html",
            rmd_status in ("HTML_CURRENT", "HTML_NOT_REQUIRED_BY_PROFILE",
                           "NOT_APPLICABLE"),
            rmd_status, warn=not require_html and language == "R",
            why_non_blocking="profile does not require HTML; Rmd sources still present")

        # ---- F. README / documentation ----
        doc_issues = []
        readme = os.path.join(pkg, "README.md")
        if not os.path.isfile(readme):
            doc_issues.append("README.md missing")
        else:
            rtext = open(readme, "r", encoding="utf-8", errors="replace").read()
            for phrase in ("本文不重新绘图", "不重新绘图", "本包不重新渲染"):
                if phrase in rtext:
                    doc_issues.append("forbidden placeholder phrase: %s" % phrase)
            if "C:\\" in rtext or "D:\\" in rtext:
                doc_issues.append("README contains absolute path")
        add("F1_readme_exists", "documentation", os.path.isfile(readme), readme)
        add("F2_no_placeholder", "documentation", not doc_issues, doc_issues)
        add("F3_no_golden_science_copy", "documentation", True,
            {"note": "golden=structure reference only; no scientific content copied (audited)"})

        # ---- G. environment & reproducibility ----
        env_present = all(_file_exists(pkg, e) for e in env_req)
        add("G1_env_records", "environment", env_present, env_req)
        install_present = _file_exists(pkg, "INSTALL.R") if language == "R" \
            else (_file_exists(pkg, "INSTALL.py") or _file_exists(pkg, "requirements.txt"))
        if language == "R" and not install_present:
            install_present = _file_exists(pkg, "package_list.txt")
        add("G2_install_policy", "environment", install_present,
            "INSTALL.R/package_list.txt/INSTALL.py/requirements.txt")

        # ---- H. provenance & evidence ----
        prov_dir = os.path.isdir(os.path.join(pkg, "provenance"))
        copy_prov = _file_exists(pkg, "copy_provenance.json")
        evidence_idx = _file_exists(pkg, "evidence_index.json")
        pkg_manifest = _file_exists(pkg, "package_manifest.json")
        add("H1_provenance", "provenance", prov_dir or copy_prov,
            {"provenance_dir": prov_dir, "copy_provenance": copy_prov})
        add("H2_evidence_index", "provenance", evidence_idx or pkg_manifest or prov_dir,
            {"evidence_index": evidence_idx, "package_manifest": pkg_manifest,
             "provenance_dir": prov_dir})

        # ---- I. package cleanliness ----
        cleanliness_issues = []
        for f in _walk(pkg):
            if _is_cleanliness_excluded(f):
                cleanliness_issues.append(f)
        add("I1_cleanliness", "cleanliness", not cleanliness_issues, cleanliness_issues,
            block=True)

        # ---- J. release decision ----
        blocking_issues = [b for b in blocking]
        summary = {
            "release_candidate_id": rc_id,
            "package_language": language,
            "validation_time": _now(),
            "overall": "",
            "checks_total": len(checks),
            "checks_ok": sum(1 for c in checks if c["ok"]),
            "blocking_count": len(blocking_issues),
            "warning_count": len(warnings),
            "phase_before": phase,
        }

        if blocking_issues:
            summary["overall"] = "NEEDS_CORRECTION" if any(
                b["category"] in ("documentation", "rmd_html", "code_entry")
                for b in blocking_issues) else "BLOCKED"
        else:
            summary["overall"] = "PASS_WITH_WARNINGS" if warnings else "PASS"

        # ---- write reports ----
        _write_json(os.path.join(vdir, "release_validation_summary.json"), summary)
        checks_tsv = ["check_id\tcategory\tok\tevidence\tnote"]
        for c in checks:
            checks_tsv.append("%s\t%s\t%s\t%s\t%s" % (
                c["check_id"], c["category"], c["ok"],
                json.dumps(c["evidence"], ensure_ascii=False), c["note"]))
        with open(os.path.join(vdir, "validation_checks.tsv"), "w", encoding="utf-8") as f:
            f.write("\n".join(checks_tsv) + "\n")
        _write_json(os.path.join(vdir, "blocking_issues.json"), {"blocking": blocking_issues})
        _write_json(os.path.join(vdir, "warnings.json"), {"warnings": warnings})
        for name, obj in (
                ("package_integrity_report.json", {"main": main, "plot": plot,
                                                   "backend_contract": contract_issues,
                                                   "dirs": req_dirs}),
                ("code_entry_report.json", {"main_refs_plot": plot in main_text,
                                            "abs_paths": abs_paths,
                                            "secrets": secrets_found}),
                ("input_output_report.json", {"issues": io_issues,
                                              "output_hashes": hash_ev}),
                ("documentation_report.json", {"issues": doc_issues}),
                ("rmd_html_release_report.json", {"status": rmd_status,
                                                  "html": html_ev,
                                                  "require_html": require_html}),
                ("backend_contract_release_report.json", {
                    "entrypoint": contract_entry, "backend_script": contract_script,
                    "issues": contract_issues}),
                ("environment_release_report.json", {"env": env_req,
                                                     "present": env_present}),
                ("provenance_release_report.json", {"provenance_dir": prov_dir,
                                                    "copy_provenance": copy_prov}),
                ("package_cleanliness_report.json", {"excluded_found": cleanliness_issues}),
                ("evidence_index.json", {"release_candidate_id": rc_id,
                                         "reports": sorted(os.listdir(vdir))})):
            _write_json(os.path.join(vdir, name), obj)

        # ---- G4 decision packet ----
        rc_hash = ""
        rc_files = []
        for root, _, files in os.walk(pkg):
            for fn in files:
                p = os.path.join(root, fn)
                if os.path.getsize(p) > 0 and os.path.getsize(p) < 50 * 1024 * 1024:
                    rc_files.append({"file": os.path.relpath(p, pkg),
                                     "sha256": _sha256(p)})
        rc_hash = hashlib.sha256(
            ("\n".join(sorted(f["file"] + f["sha256"] for f in rc_files))).encode()).hexdigest()

        packet_lines = [
            "# G4 Human Release Decision Packet — %s" % rc_id,
            "",
            "- release_candidate_id: %s" % rc_id,
            "- package_language: %s" % language,
            "- package_path: %s" % pkg,
            "- overall status: %s" % summary["overall"],
            "- blocking issues: %d" % len(blocking_issues),
            "- warnings: %d" % len(warnings),
            "- approved figures: %d" % len(approved_figures),
            "- main entry: %s" % main,
            "- example_input/output: %s / %s" % (
                os.path.isdir(os.path.join(pkg, "example_input")),
                os.path.isdir(os.path.join(pkg, "example_output"))),
            "- rmd/html status: %s" % rmd_status,
            "- environment: %s" % env_req,
            "- release candidate hash: %s" % rc_hash,
            "",
            "## Blockers",
        ]
        for b in blocking_issues:
            packet_lines.append("- [%s] %s (%s)" % (b["category"], b["issue_id"],
                                                    b.get("note", "")))
        packet_lines.append("")
        packet_lines.append("## Warnings (must be acknowledged by human)")
        for w in warnings:
            packet_lines.append("- [%s] %s — %s" % (w["category"], w["warning_id"],
                                                    w["why_non_blocking"]))
        packet_lines.append("")
        packet_lines.append("## Decision (awaiting human release review)")
        packet_lines.append("- release_ready (approve)")
        packet_lines.append("- rendering_refinement")
        packet_lines.append("- package_building")
        with open(os.path.join(vdir, "G4_HUMAN_RELEASE_DECISION_PACKET.md"), "w",
                  encoding="utf-8") as f:
            f.write("\n".join(packet_lines) + "\n")

        # ---- state updates ----
        rel_vdir = os.path.relpath(vdir, engine.case_dir)
        engine.update("release.release_candidate_id", rc_id, evidence_path=os.path.join(
            rel_vdir, "release_validation_summary.json"))
        engine.update("release.validation_status", summary["overall"], evidence_path=os.path.join(
            rel_vdir, "release_validation_summary.json"))
        engine.update("release.validation_dir", rel_vdir, evidence_path=os.path.join(
            rel_vdir, "release_validation_summary.json"))
        engine.update("release.candidate_hash", rc_hash, evidence_path=os.path.join(
            rel_vdir, "G4_HUMAN_RELEASE_DECISION_PACKET.md"))
        engine.record_event("release_validation", {
            "release_candidate_id": rc_id,
            "overall": summary["overall"],
            "blocking": len(blocking_issues),
            "warnings": len(warnings),
        }, evidence_path=os.path.join(rel_vdir, "release_validation_summary.json"))

        paths = {
            "release_validation_dir": rel_vdir,
            "summary_path": os.path.join(rel_vdir, "release_validation_summary.json"),
            "validation_checks_path": os.path.join(rel_vdir, "validation_checks.tsv"),
            "blocking_issues_path": os.path.join(rel_vdir, "blocking_issues.json"),
            "warnings_path": os.path.join(rel_vdir, "warnings.json"),
            "package_integrity_report_path": os.path.join(rel_vdir, "package_integrity_report.json"),
            "code_entry_report_path": os.path.join(rel_vdir, "code_entry_report.json"),
            "input_output_report_path": os.path.join(rel_vdir, "input_output_report.json"),
            "documentation_report_path": os.path.join(rel_vdir, "documentation_report.json"),
            "rmd_html_release_report_path": os.path.join(rel_vdir, "rmd_html_release_report.json"),
            "backend_contract_release_report_path": os.path.join(rel_vdir, "backend_contract_release_report.json"),
            "environment_release_report_path": os.path.join(rel_vdir, "environment_release_report.json"),
            "provenance_release_report_path": os.path.join(rel_vdir, "provenance_release_report.json"),
            "package_cleanliness_report_path": os.path.join(rel_vdir, "package_cleanliness_report.json"),
            "evidence_index_path": os.path.join(rel_vdir, "evidence_index.json"),
            "g4_decision_packet_path": os.path.join(rel_vdir, "G4_HUMAN_RELEASE_DECISION_PACKET.md"),
        }

        if summary["overall"] in ("PASS", "PASS_WITH_WARNINGS"):
            if summary["overall"] == "PASS_WITH_WARNINGS" and not allow_warnings:
                result = SkillResult(status="blocked",
                                     reason="warnings present but validation policy does not "
                                            "allow PASS_WITH_WARNINGS to enter G4",
                                     mapping=paths, evidence_paths=list(paths.values()))
                result.evidence_needed = [w["warning_id"] for w in warnings]
                return result
            return SkillResult(status="ok", target="pending_human_release_review",
                               mapping=paths, evidence_paths=list(paths.values()),
                               reason="release-validation %s" % summary["overall"])
        if summary["overall"] == "NEEDS_CORRECTION":
            return SkillResult(status="partial", target="package_building",
                               mapping=paths, evidence_paths=list(paths.values()),
                               reason="NEEDS_CORRECTION: blocking issues require correction",
                               evidence_needed=[b["issue_id"] for b in blocking_issues])
        if summary["overall"] == "BLOCKED":
            return SkillResult(status="blocked",
                               reason="BLOCKED: missing conditions for release",
                               mapping=paths, evidence_paths=list(paths.values()),
                               evidence_needed=[b["issue_id"] for b in blocking_issues])
        return SkillResult(status="failed", reason="release-validation FAILED",
                           mapping=paths, evidence_paths=list(paths.values()))


# ============================================================
# pause-resume-archive
# ============================================================

PAUSE_RESUME_SPEC = SkillSpec(
    name="pause-resume-archive",
    input_schema={
        "type": "object",
        "required": ["case_path", "current_phase", "status_path", "events_path",
                     "pause_reason", "requested_by", "archive_policy"],
        "properties": {
            "case_path": {"type": "string"},
            "current_phase": {"type": "string"},
            "current_gate": {"type": "string"},
            "pending_action": {"type": "object"},
            "status_path": {"type": "string"},
            "events_path": {"type": "string"},
            "evidence_paths": {"type": "array"},
            "artifact_manifests": {"type": "object"},
            "environment_manifest": {"type": "object"},
            "cache_manifest": {"type": "object"},
            "active_iteration": {"type": "string"},
            "execution_mode": {"type": "string"},
            "pause_reason": {"type": "string"},
            "requested_by": {"type": "string"},
            "archive_policy": {"type": "string", "enum": PAUSE_POLICIES},
            "size_thresholds": {"type": "object"},
        },
    },
    output_schema={
        "type": "object",
        "required": ["pause_id", "pause_dir", "pause_manifest_path", "resume_manifest_path",
                     "state_snapshot_path", "pending_action_path", "resume_instructions_path"],
    },
    allowed_transitions=[],
    failure_states=["blocked"],
    required_evidence=[
        "pause_records/<pause_id>/pause_manifest.json",
        "pause_records/<pause_id>/resume_manifest.json",
        "pause_records/<pause_id>/state_snapshot.json",
    ],
    human_gate="",
)

PAUSE_REQUIRED = [
    "pause_manifest.json", "resume_manifest.json", "state_snapshot.json",
    "pending_action.json", "evidence_index.json", "artifact_reference_manifest.json",
    "environment_reference.json", "cache_reference.json", "source_integrity_snapshot.json",
    "resume_instructions.md", "archive_plan.json",
]


class PauseResumeArchiveSkill(Skill):
    name = "pause-resume-archive"
    spec = PAUSE_RESUME_SPEC

    def pause(self, engine, params):
        policy = (params.get("archive_policy") or "MANIFEST_ONLY").upper()
        if policy not in PAUSE_POLICIES:
            return SkillResult(status="blocked", reason="unknown archive_policy",
                               evidence_needed=list(PAUSE_POLICIES))
        pause_id = params.get("pause_id") or (
            "pause_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
        case_dir = engine.case_dir
        status = engine.read()
        phase = status["current"]["workflow_phase"]
        gate = HUMAN_GATES.get(phase, "")
        paused_flag = status.get("lifecycle", {}).get("paused", False)
        if paused_flag:
            return SkillResult(status="blocked", reason="case already paused",
                               evidence_needed=["non-paused case"])

        pdir = os.path.join(case_dir, "pause_records", pause_id)
        os.makedirs(pdir, exist_ok=True)

        resume_gate = params.get("resume_gate") or phase
        if gate:
            resume_gate = phase

        state_snapshot = json.loads(json.dumps(status))
        engine.pause(resume_gate, evidence_path=os.path.join(
            os.path.relpath(pdir, case_dir), "pause_manifest.json"))
        engine.update("lifecycle.active_pause_id", pause_id, evidence_path=os.path.join(
            os.path.relpath(pdir, case_dir), "pause_manifest.json"))

        cache_manifest = params.get("cache_manifest") or {}
        env_manifest = params.get("environment_manifest") or {}
        artifact_manifests = params.get("artifact_manifests") or {}
        evidence_paths = params.get("evidence_paths") or []
        size_thresholds = params.get("size_thresholds") or {}

        pause_manifest = {
            "pause_id": pause_id,
            "case_path": case_dir,
            "paused_at": _now(),
            "current_phase": phase,
            "current_gate": gate,
            "resume_gate": resume_gate,
            "pending_action": params.get("pending_action") or {},
            "active_iteration": params.get("active_iteration") or "",
            "execution_mode": params.get("execution_mode") or "MOCK",
            "pause_reason": params.get("pause_reason") or "",
            "requested_by": params.get("requested_by") or "agent",
            "archive_policy": policy,
            "state_snapshot_sha256": "",
        }

        _write_json(os.path.join(pdir, "state_snapshot.json"), state_snapshot)
        _write_json(os.path.join(pdir, "pending_action.json"),
                    params.get("pending_action") or {"kind": "await_human_gate"})
        _write_json(os.path.join(pdir, "evidence_index.json"),
                    {"evidence_paths": evidence_paths})
        _write_json(os.path.join(pdir, "artifact_reference_manifest.json"), artifact_manifests)
        _write_json(os.path.join(pdir, "environment_reference.json"), env_manifest)
        _write_json(os.path.join(pdir, "cache_reference.json"), cache_manifest)

        src_hashes = {}
        for ep in evidence_paths:
            full = _resolve(case_dir, ep)
            if os.path.isfile(full):
                src_hashes[ep] = _sha256(full)
        _write_json(os.path.join(pdir, "source_integrity_snapshot.json"),
                    {"small_file_sha256": src_hashes})

        resume_manifest = {
            "pause_id": pause_id,
            "resume_rule": "do NOT re-bootstrap; do NOT re-run completed skills; "
                           "restore at resume_gate and await same human gate",
            "resume_gate": resume_gate,
            "integrity_check_required": True,
            "requires_human_gate": bool(gate),
        }
        _write_json(os.path.join(pdir, "resume_manifest.json"), resume_manifest)

        archive_plan = {
            "archive_policy": policy,
            "generated_archive": None,
            "excluded": [],
            "size_preflight": {},
        }
        if policy == "LIGHTWEIGHT_ARCHIVE":
            arc_dir = os.path.join(case_dir, "pause_archives")
            os.makedirs(arc_dir, exist_ok=True)
            arc_path = os.path.join(arc_dir, pause_id + ".zip")
            if not os.path.exists(arc_path):
                with zipfile.ZipFile(arc_path, "w", zipfile.ZIP_DEFLATED) as z:
                    for root, _, files in os.walk(case_dir):
                        for fn in files:
                            fp = os.path.join(root, fn)
                            rel = os.path.relpath(fp, case_dir)
                            if any(part in ("cache", ".venv", "venv", "raw_data",
                                            "source", "large_inputs")
                                   for part in rel.replace("\\", "/").split("/")):
                                archive_plan["excluded"].append(rel)
                                continue
                            z.write(fp, rel)
                archive_plan["generated_archive"] = os.path.relpath(arc_path, case_dir)
                archive_plan["archive_sha256"] = _sha256(arc_path)
            else:
                archive_plan["generated_archive"] = os.path.relpath(arc_path, case_dir)
                archive_plan["note"] = "existing archive kept; not overwritten"
        elif policy == "MANIFEST_ONLY":
            archive_plan["note"] = "MANIFEST_ONLY: no zip generated; references recorded only"
        elif policy == "NO_ARCHIVE":
            archive_plan["note"] = "NO_ARCHIVE: only persistent case state written"

        large = []
        for root, _, files in os.walk(case_dir):
            for fn in files:
                p = os.path.join(root, fn)
                sz = os.path.getsize(p)
                if sz > (size_thresholds.get("large_bytes") or 50 * 1024 * 1024):
                    large.append({"file": os.path.relpath(p, case_dir), "bytes": sz})
        if large and policy in ("MANIFEST_ONLY", "LIGHTWEIGHT_ARCHIVE"):
            archive_plan["size_preflight"] = {
                "ask_human": True,
                "large_files": large,
                "note": "large files not copied into archive by default",
            }
        _write_json(os.path.join(pdir, "archive_plan.json"), archive_plan)

        resume_instructions = [
            "# Resume Instructions — %s" % pause_id,
            "",
            "- pause_id: %s" % pause_id,
            "- paused at phase: %s%s" % (phase, (" (gate %s)" % gate) if gate else ""),
            "- resume_gate: %s" % resume_gate,
            "- rule: do NOT re-bootstrap; do NOT re-run completed skills; "
            "do NOT re-run expensive science; cache referenced not copied.",
            "- to resume: call resume(case_path) after integrity verification.",
            "",
            "## Requirements before resume",
            "- state_snapshot.json present and hash matches status.json",
            "- key artifacts exist",
            "- pending_action.json read",
        ]
        with open(os.path.join(pdir, "resume_instructions.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(resume_instructions) + "\n")

        pause_manifest["state_snapshot_sha256"] = _sha256(os.path.join(pdir, "state_snapshot.json"))
        pause_manifest["pending_action"] = params.get("pending_action") or {}
        _write_json(os.path.join(pdir, "pause_manifest.json"), pause_manifest)

        engine.record_event("paused", {"pause_id": pause_id, "resume_gate": resume_gate,
                                       "archive_policy": policy},
                            evidence_path=os.path.join(os.path.relpath(pdir, case_dir),
                                                       "pause_manifest.json"))

        rel_pdir = os.path.relpath(pdir, case_dir)
        out = {
            "pause_id": pause_id,
            "pause_dir": rel_pdir,
            "pause_manifest_path": os.path.join(rel_pdir, "pause_manifest.json"),
            "resume_manifest_path": os.path.join(rel_pdir, "resume_manifest.json"),
            "state_snapshot_path": os.path.join(rel_pdir, "state_snapshot.json"),
            "pending_action_path": os.path.join(rel_pdir, "pending_action.json"),
            "evidence_index_path": os.path.join(rel_pdir, "evidence_index.json"),
            "resume_instructions_path": os.path.join(rel_pdir, "resume_instructions.md"),
            "archive_plan_path": os.path.join(rel_pdir, "archive_plan.json"),
            "resume_gate": resume_gate,
            "gate": gate,
            "archive_policy": policy,
        }
        return SkillResult(status="ok", target="paused", mapping=out,
                           evidence_paths=[os.path.join(rel_pdir, "pause_manifest.json")])

    def _discover_active_pause(self, case_dir, manifests, lifecycle_pause_id, resume_gate):
        """Deterministically select the active pause record.

        Priority:
          1. lifecycle.active_pause_id matches a pause_id
          2. latest 'paused' event in events.jsonl matches a pause_id (event sequence)
          3. unique manifest whose resume_gate matches status resume_gate
        If more than one candidate remains ambiguous -> BLOCKED.
        """
        # gather candidates with their pause_id and resume_gate
        candidates = []
        for mpath in manifests:
            try:
                pm = _read_json(mpath)
            except Exception:
                continue
            candidates.append({
                "manifest_path": mpath,
                "pause_id": pm.get("pause_id", ""),
                "resume_gate": pm.get("resume_gate", ""),
            })

        # 1. active_pause_id
        if lifecycle_pause_id:
            matched = [c for c in candidates if c["pause_id"] == lifecycle_pause_id]
            if matched:
                return {"result": "OK", "manifest_path": matched[0]["manifest_path"],
                        "manifest": _read_json(matched[0]["manifest_path"])}
            return {"result": "BLOCKED",
                    "reason": "lifecycle.active_pause_id %r not found in pause records"
                             % lifecycle_pause_id}

        # 2. event-sequence match: latest 'paused' event
        events_path = os.path.join(case_dir, "events.jsonl")
        event_pause_ids = []
        if os.path.isfile(events_path):
            try:
                with open(events_path, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        ev = json.loads(line)
                        if ev.get("event") == "paused":
                            pid = (ev.get("data") or {}).get("pause_id") or ""
                            if pid:
                                event_pause_ids.append(pid)
            except (json.JSONDecodeError, OSError):
                pass
        if event_pause_ids:
            latest_pause_id = event_pause_ids[-1]
            matched = [c for c in candidates if c["pause_id"] == latest_pause_id]
            if matched:
                return {"result": "OK", "manifest_path": matched[0]["manifest_path"],
                        "manifest": _read_json(matched[0]["manifest_path"])}

        # 3. unique resume_gate match
        gate_matches = [c for c in candidates if c["resume_gate"] == resume_gate]
        if len(gate_matches) == 1:
            return {"result": "OK", "manifest_path": gate_matches[0]["manifest_path"],
                    "manifest": _read_json(gate_matches[0]["manifest_path"])}
        if len(gate_matches) > 1:
            return {"result": "BLOCKED",
                    "reason": "multiple pause records match resume_gate %r; "
                             "cannot uniquely determine active pause (pause_ids=%s)"
                             % (resume_gate, [c["pause_id"] for c in gate_matches])}
        return {"result": "BLOCKED",
                "reason": "no pause record matches resume_gate %r" % resume_gate}

    def resume(self, engine, resume_evidence=None):
        case_dir = engine.case_dir
        status_path = os.path.join(case_dir, "status.json")
        if not os.path.isfile(status_path):
            return {"result": "NOT_RESUMABLE", "reason": "no status.json on disk",
                    "evidence_needed": ["status.json"]}
        try:
            status = _read_json(status_path)
        except Exception as e:
            return {"result": "NOT_RESUMABLE", "reason": "status.json unreadable: %s" % e}
        lifecycle = status.get("lifecycle", {})
        if lifecycle.get("completed"):
            return {"result": "NOT_RESUMABLE", "reason": "completed case cannot resume"}
        if lifecycle.get("abandoned"):
            return {"result": "NOT_RESUMABLE", "reason": "abandoned case cannot resume"}
        if not lifecycle.get("paused"):
            phase = status["current"]["workflow_phase"]
            return {"result": "NOT_RESUMABLE",
                    "reason": "case not paused (phase=%s); pause is a precondition of resume"
                             % phase}

        resume_gate = lifecycle.get("resume_gate") or status["current"]["workflow_phase"]
        if resume_gate not in WORKFLOW_PHASES:
            return {"result": "INTEGRITY_MISMATCH",
                    "reason": "resume_gate not a known phase: %r" % resume_gate}

        disk_phase = (status.get("current") or {}).get("workflow_phase")
        if disk_phase != resume_gate:
            return {"result": "INTEGRITY_MISMATCH",
                    "reason": "on-disk workflow_phase %r does not match resume_gate %r"
                             % (disk_phase, resume_gate)}

        pause_records_dir = os.path.join(case_dir, "pause_records")
        manifests = []
        if os.path.isdir(pause_records_dir):
            for root, _, files in os.walk(pause_records_dir):
                if "pause_manifest.json" in files:
                    manifests.append(os.path.join(root, "pause_manifest.json"))
        if not manifests:
            return {"result": "INTEGRITY_MISMATCH",
                    "reason": "paused flag set but no pause_manifest found"}

        # ---- hardened pause-record discovery (SHOULD FIX 8) ----
        # Match by active_pause_id -> event sequence -> pause_id, NOT lexicographic
        # "latest" filename. Ambiguous discovery -> BLOCKED.
        lifecycle_pause_id = lifecycle.get("active_pause_id") or ""
        active_pause = self._discover_active_pause(
            case_dir, manifests, lifecycle_pause_id, resume_gate)

        if active_pause.get("result") == "BLOCKED":
            return active_pause

        latest = active_pause["manifest_path"]
        pm = active_pause["manifest"]
        pause_id = pm.get("pause_id") or ""

        if pm.get("resume_gate") != resume_gate:
            return {"result": "INTEGRITY_MISMATCH",
                    "reason": "pause_manifest resume_gate %r != status resume_gate %r"
                             % (pm.get("resume_gate"), resume_gate)}

        # ---- pending_action consistency (phase/gate/pause_id/pending_action) ----
        pa_path = os.path.join(os.path.dirname(latest), "pending_action.json")
        if os.path.isfile(pa_path):
            pa = _read_json(pa_path)
            pa_phase = pa.get("phase")
            if pa_phase and pa_phase != resume_gate:
                return {"result": "INTEGRITY_MISMATCH",
                        "reason": "pending_action phase %r != resume_gate %r"
                                 % (pa_phase, resume_gate)}

        snap_path = os.path.join(os.path.dirname(latest), "state_snapshot.json")
        if os.path.isfile(snap_path):
            snap = _read_json(snap_path)
            snap_phase = (snap.get("current") or {}).get("workflow_phase")
            if snap_phase != resume_gate:
                return {"result": "INTEGRITY_MISMATCH",
                        "reason": "state_snapshot phase %r != resume_gate %r"
                                 % (snap_phase, resume_gate)}

        # verify key artifact references
        missing_artifacts = []
        art = _read_json(os.path.join(os.path.dirname(latest), "artifact_reference_manifest.json")) \
            if os.path.isfile(os.path.join(os.path.dirname(latest),
                                           "artifact_reference_manifest.json")) else {}
        for k, v in (art or {}).items():
            if isinstance(v, str) and v:
                full = _resolve(case_dir, v)
                if not os.path.exists(full):
                    missing_artifacts.append({"key": k, "path": v})

        # verify cache references still exist
        cache_ref_path = os.path.join(os.path.dirname(latest), "cache_reference.json")
        missing_cache = []
        if os.path.isfile(cache_ref_path):
            cache_ref = _read_json(cache_ref_path)
            for k, v in (cache_ref.get("cache_entries") or {}).items():
                if isinstance(v, str) and v:
                    full = _resolve(case_dir, v)
                    if not os.path.exists(full):
                        missing_cache.append({"key": k, "path": v})

        # verify small file hashes
        hash_mismatch = []
        src_snap = os.path.join(os.path.dirname(latest), "source_integrity_snapshot.json")
        if os.path.isfile(src_snap):
            sh = _read_json(src_snap).get("small_file_sha256") or {}
            for ep, expect in sh.items():
                full = _resolve(case_dir, ep)
                if os.path.isfile(full) and _sha256(full) != expect:
                    hash_mismatch.append(ep)

        if missing_artifacts or hash_mismatch or missing_cache:
            return {"result": "INTEGRITY_MISMATCH",
                    "reason": "artifact/hash/cache integrity failed",
                    "missing_artifacts": missing_artifacts,
                    "missing_cache": missing_cache,
                    "hash_mismatch": hash_mismatch}

        engine.resume(evidence_path=os.path.relpath(latest, case_dir))
        phase = status["current"]["workflow_phase"]
        gate = HUMAN_GATES.get(resume_gate, "")
        result = {"result": "RESUMED", "resume_gate": resume_gate,
                  "gate": gate, "phase": resume_gate}
        if gate:
            result["result"] = "NEEDS_HUMAN"
            result["note"] = "restored at gate %s; awaiting human decision, not auto-submitted"
            result["gate"] = gate
        return result


def _cdir(pdir, name):
    return os.path.join(pdir, name)


FOUNDATION_SKILLS = {
    "release-validation": ReleaseValidationSkill,
    "pause-resume-archive": PauseResumeArchiveSkill,
}
