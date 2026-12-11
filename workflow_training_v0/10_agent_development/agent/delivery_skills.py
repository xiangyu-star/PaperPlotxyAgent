import datetime
import hashlib
import json
import os
import re
import shutil

from .skills import Skill, SkillResult, SkillSpec
from .router import apply_transition, TransitionError

PARAM_CATEGORIES = [
    "SCIENTIFIC_PROTECTED",
    "RENDERING_ALLOWED",
    "LAYOUT_ALLOWED",
    "OUTPUT_FORMAT_ALLOWED",
    "UNRESOLVED",
]

CHANGE_CATEGORIES = [
    "RENDERING_ALLOWED",
    "LAYOUT_ALLOWED",
    "OUTPUT_FORMAT_ALLOWED",
    "SCIENTIFIC_PROTECTED",
    "UNRESOLVED",
]

MOCK_RENDERED_MARKER = "MOCK_RENDERED"

WIN_ABS_PATH_RE = re.compile(r"[A-Za-z]:\\[^\"'\r\n]*")

FORBIDDEN_DELIVERY_PHRASES = [
    "本文不重新绘图",
    "本包不重新绘图",
    "不重新绘图",
    "本包不重新渲染",
    "不重新渲染图片",
    "no rerender",
    "this package does not replot",
]

DEFAULT_EXCLUDED = [
    "tests",
    "cache",
    "__pycache__",
    ".git",
    ".venv",
    "PACKAGE_MANIFEST",
    "frontend_schema",
    "*.log",
    "*.tmp",
    ".env",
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


def _rel(case_dir, path):
    if not path:
        return ""
    try:
        return os.path.relpath(path, case_dir)
    except ValueError:
        return path


# ============================================================
# rendering-refinement
# ============================================================

RENDERING_REFINEMENT_SPEC = SkillSpec(
    name="rendering-refinement",
    input_schema={
        "type": "object",
        "required": ["human_decision_record", "explicit_feedback_items",
                     "current_parameter_manifest", "protected_parameters",
                     "scientific_parameters", "rendering_parameters",
                     "scientific_cache_manifest", "baseline_output_manifest",
                     "baseline_figure_path", "iteration_id"],
        "properties": {
            "case_path": {"type": "string"},
            "baseline_output_manifest": {"type": "object"},
            "human_decision_record": {"type": "object"},
            "explicit_feedback_items": {"type": "array"},
            "current_parameter_manifest": {"type": "object"},
            "protected_parameters": {"type": "array", "items": {"type": "string"}},
            "scientific_parameters": {"type": "array", "items": {"type": "string"}},
            "rendering_parameters": {"type": "array", "items": {"type": "string"}},
            "scientific_cache_manifest": {"type": "object"},
            "original_figure_path": {"type": "string"},
            "baseline_figure_path": {"type": "string"},
            "evidence_paths": {"type": "array", "items": {"type": "string"}},
            "iteration_id": {"type": "string"},
        },
    },
    output_schema={
        "type": "object",
        "required": ["refinement_dir", "refinement_plan_path", "parameter_diff_path",
                     "protected_parameter_check_path", "scientific_cache_check_path",
                     "rendering_command_plan_path", "output_manifest_path",
                     "evidence_index_path", "review_summary_path", "review_package_dir"],
    },
    allowed_transitions=["pending_human_rendering_review"],
    failure_states=["blocked"],
    required_evidence=[
        "rendering_refinement/<iteration_id>/refinement_plan.json",
        "rendering_refinement/<iteration_id>/parameter_diff.json",
        "rendering_refinement/<iteration_id>/protected_parameter_check.json",
        "rendering_refinement/<iteration_id>/scientific_cache_check.json",
        "rendering_refinement/<iteration_id>/rendering_command_plan.json",
        "rendering_refinement/<iteration_id>/output_manifest.json",
        "rendering_refinement/<iteration_id>/review_summary.md",
    ],
    human_gate="G3",
)


def _categorize_param(name, manifest, protected, scientific, rendering):
    if name in protected:
        return "SCIENTIFIC_PROTECTED"
    if name in scientific:
        return "SCIENTIFIC_PROTECTED"
    if name in rendering:
        return "RENDERING_ALLOWED"
    cat = (manifest.get("parameters") or {}).get(name, {}).get("category", "UNRESOLVED")
    if cat in PARAM_CATEGORIES:
        return cat
    return "UNRESOLVED"


def _feedback_resolution(feedback):
    req = (feedback.get("requested_change") or "").strip()
    ambiguity = feedback.get("ambiguity_status") or ""
    if ambiguity in ("ambiguous", "unresolved"):
        return "ambiguous"
    if not req:
        return "missing_request"
    return "clear"


class RenderingRefinementSkill(Skill):
    name = "rendering-refinement"
    spec = RENDERING_REFINEMENT_SPEC

    def run(self, engine, params):
        iteration_id = params.get("iteration_id") or "iteration_001"
        baseline_figure = _resolve(engine.case_dir, params.get("baseline_figure_path") or "")
        original_figure = _resolve(engine.case_dir, params.get("original_figure_path") or "")
        protected = params.get("protected_parameters") or []
        scientific = params.get("scientific_parameters") or []
        rendering = params.get("rendering_parameters") or []
        feedback_items = params.get("explicit_feedback_items") or []
        manifest = params.get("current_parameter_manifest") or {}
        cache_manifest = params.get("scientific_cache_manifest") or {}
        decision = params.get("human_decision_record") or {}
        evidence_paths = params.get("evidence_paths") or []

        phase = engine.get_phase()
        if phase not in ("pending_human_baseline_review", "pending_human_rendering_review",
                         "rendering_refinement"):
            return SkillResult(status="blocked",
                               reason="invalid phase for rendering-refinement",
                               evidence_needed=["pending_human_baseline_review",
                                                "pending_human_rendering_review"])

        if not decision.get("human_confirmed"):
            return SkillResult(status="blocked", reason="no human decision record",
                               evidence_needed=["human_decision_record.human_confirmed=true"])

        ambiguous = []
        for fb in feedback_items:
            if _feedback_resolution(fb) != "clear":
                ambiguous.append({
                    "feedback_id": fb.get("feedback_id", "?"),
                    "original_text": fb.get("original_text", ""),
                    "ambiguity_status": fb.get("ambiguity_status", "unresolved"),
                })
        if ambiguous:
            return SkillResult(status="blocked",
                               reason="ambiguous feedback requires human clarification",
                               evidence_needed=["explicit_feedback_items[].requested_change",
                                                "explicit_feedback_items[].ambiguity_status=clear"])

        ref_dir = os.path.join(engine.case_dir, "rendering_refinement", iteration_id)
        review_dir = os.path.join(ref_dir, "review_package")
        os.makedirs(review_dir, exist_ok=True)

        # --- parameter diff: four-way classification ---
        applied_changes = []
        rejected_protected_changes = []
        unresolved_changes = []
        targeted_params = set()
        for fb in feedback_items:
            target = fb.get("target_element") or ""
            req_change = fb.get("requested_change") or ""
            old_value = fb.get("old_value")
            new_value = fb.get("new_value")
            category = fb.get("change_category") or "UNRESOLVED"
            fb_id = fb.get("feedback_id") or "?"
            if target:
                targeted_params.add(target)
            resolved_cat = _categorize_param(target, manifest, protected, scientific, rendering)
            if category == "SCIENTIFIC_PROTECTED" or resolved_cat == "SCIENTIFIC_PROTECTED":
                rejected_protected_changes.append({
                    "feedback_id": fb_id, "target_element": target,
                    "requested_change": req_change, "old_value": old_value,
                    "new_value": new_value,
                    "reason": "attempted modification of a scientific/protected parameter rejected",
                    "source": fb.get("evidence_source", ""),
                    "original_text": fb.get("original_text", ""),
                    "ambiguity_status": fb.get("ambiguity_status", "clear"),
                })
                continue
            if category in ("RENDERING_ALLOWED", "LAYOUT_ALLOWED", "OUTPUT_FORMAT_ALLOWED"):
                effective = category
            elif resolved_cat in ("RENDERING_ALLOWED", "LAYOUT_ALLOWED", "OUTPUT_FORMAT_ALLOWED"):
                effective = resolved_cat
            else:
                unresolved_changes.append({
                    "feedback_id": fb_id, "target_element": target,
                    "requested_change": req_change, "old_value": old_value,
                    "new_value": new_value,
                    "reason": "unresolved category; cannot determine allow/deny",
                    "source": fb.get("evidence_source", ""),
                    "original_text": fb.get("original_text", ""),
                    "ambiguity_status": fb.get("ambiguity_status", "clear"),
                })
                continue
            applied_changes.append({
                "feedback_id": fb_id,
                "target_element": target,
                "requested_change": req_change,
                "old_value": old_value,
                "new_value": new_value,
                "change_category": effective,
                "evidence_source": fb.get("evidence_source", ""),
                "source": fb.get("evidence_source", ""),
                "ambiguity_status": fb.get("ambiguity_status", "clear"),
                "original_text": fb.get("original_text", ""),
                "reason": "explicit human-approved rendering/layout/output parameter change",
                "applied": True,
            })

        unchanged_protected = sorted(
            {p for p in (list(protected) + list(scientific)) if p not in targeted_params})

        parameter_diff = {
            "iteration_id": iteration_id,
            "applied_changes": applied_changes,
            "rejected_protected_changes": rejected_protected_changes,
            "unresolved_changes": unresolved_changes,
            "unchanged_protected_parameters": unchanged_protected,
            "counts": {
                "applied_changes": len(applied_changes),
                "rejected_protected_changes": len(rejected_protected_changes),
                "unresolved_changes": len(unresolved_changes),
                "unchanged_protected_parameters": len(unchanged_protected),
            },
        }

        needs_clarification = bool(rejected_protected_changes) or bool(unresolved_changes)

        # --- protected parameter check ---
        protected_check = {
            "protected_parameters": protected,
            "scientific_parameters": scientific,
            "protected_existence_alone_blocks": False,
            "rejected_protected_changes": rejected_protected_changes,
            "all_protected_respected": len(rejected_protected_changes) == 0,
            "result": "PASS" if not rejected_protected_changes
                      else "NEEDS_HUMAN_CLARIFICATION",
        }

        # --- scientific cache check ---
        cache_present = bool(cache_manifest) and bool(cache_manifest.get("cache_entries"))
        cache_check = {
            "scientific_cache_manifest_present": bool(cache_manifest),
            "cache_entries": list((cache_manifest.get("cache_entries") or {}).keys())
                              if cache_manifest else [],
            "can_claim_avoids_recompute": cache_present,
            "note": ("cached scientific results declared; refinement does not rerun "
                     "scientific computation" if cache_present
                     else "no scientific cache manifest; cannot claim recompute avoided"),
        }

        # --- refinement plan ---
        plan = {
            "iteration_id": iteration_id,
            "case": os.path.basename(os.path.normpath(engine.case_dir)),
            "created_at": _now(),
            "basis_decision": {
                "decision": decision.get("decision"),
                "human_confirmed": decision.get("human_confirmed"),
                "recorded_at": decision.get("recorded_at", ""),
            },
            "feedback_count": len(feedback_items),
            "applied_changes": len(applied_changes),
            "rejected_protected_changes": len(rejected_protected_changes),
            "unresolved_changes": len(unresolved_changes),
            "unchanged_protected_parameters": unchanged_protected,
            "parameters": manifest,
            "protected_parameters": protected,
            "scientific_parameters": scientific,
            "rendering_parameters": rendering,
            "applied_diffs": applied_changes,
            "mock_rendered": True,
        }

        # --- rendering command plan (MOCK only) ---
        command_plan = {
            "iteration_id": iteration_id,
            "renderer": "synthetic_mock_renderer",
            "mock_rendered": True,
            "real_command": None,
            "commands": [],
            "note": "No real render command executed. MOCK_RENDERED: fixture/copy used to "
                    "validate artifact lifecycle only.",
        }

        # --- mock render output ---
        preview_out = os.path.join(review_dir, "figure_preview.png")
        baseline_used = ""
        if os.path.isfile(baseline_figure):
            shutil.copyfile(baseline_figure, preview_out)
            baseline_used = _rel(engine.case_dir, baseline_figure)
        original_copy = os.path.join(review_dir, "original_figure.png")
        if os.path.isfile(original_figure):
            shutil.copyfile(original_figure, original_copy)

        with open(os.path.join(ref_dir, "MOCK_RENDERED.txt"), "w", encoding="utf-8") as f:
            f.write(MOCK_RENDERED_MARKER + "\n")
            f.write("iteration_id=%s\n" % iteration_id)

        # --- output manifest ---
        output_files = [
            "refinement_plan.json",
            "parameter_diff.json",
            "protected_parameter_check.json",
            "scientific_cache_check.json",
            "rendering_command_plan.json",
            "output_manifest.json",
            "evidence_index.json",
            "review_summary.md",
            "review_package/figure_preview.png",
            "MOCK_RENDERED.txt",
        ]
        output_manifest = {
            "iteration_id": iteration_id,
            "mock_rendered": True,
            "output_dir": os.path.relpath(ref_dir, engine.case_dir),
            "files": [{
                "path": f,
                "exists": os.path.exists(os.path.join(ref_dir, f))
                         or os.path.exists(os.path.join(engine.case_dir, "rendering_refinement",
                                                        iteration_id, f)),
            } for f in output_files],
            "baseline_used": baseline_used,
            "original_figure_copy": _rel(engine.case_dir, original_copy) if os.path.isfile(original_copy) else "",
        }

        rel = lambda p: os.path.relpath(p, engine.case_dir)  # noqa: E731
        rel_ref = rel(ref_dir)
        paths = {
            "refinement_dir": rel_ref,
            "refinement_plan_path": rel(os.path.join(ref_dir, "refinement_plan.json")),
            "parameter_diff_path": rel(os.path.join(ref_dir, "parameter_diff.json")),
            "protected_parameter_check_path": rel(os.path.join(ref_dir, "protected_parameter_check.json")),
            "scientific_cache_check_path": rel(os.path.join(ref_dir, "scientific_cache_check.json")),
            "rendering_command_plan_path": rel(os.path.join(ref_dir, "rendering_command_plan.json")),
            "output_manifest_path": rel(os.path.join(ref_dir, "output_manifest.json")),
            "evidence_index_path": rel(os.path.join(ref_dir, "evidence_index.json")),
            "review_summary_path": rel(os.path.join(ref_dir, "review_summary.md")),
            "review_package_dir": rel(review_dir),
        }

        # --- write artifacts ---
        _write_json(os.path.join(ref_dir, "refinement_plan.json"), plan)
        _write_json(os.path.join(ref_dir, "parameter_diff.json"), parameter_diff)
        _write_json(os.path.join(ref_dir, "protected_parameter_check.json"), protected_check)
        _write_json(os.path.join(ref_dir, "scientific_cache_check.json"), cache_check)
        _write_json(os.path.join(ref_dir, "rendering_command_plan.json"), command_plan)
        _write_json(os.path.join(ref_dir, "output_manifest.json"), output_manifest)
        _write_json(os.path.join(ref_dir, "evidence_index.json"), {
            "iteration_id": iteration_id,
            "baseline_figure": baseline_used,
            "original_figure": _rel(engine.case_dir, original_figure) if original_figure else "",
            "evidence": [{"path": _rel(engine.case_dir, e), "type": "source"}
                         for e in evidence_paths],
        })

        summary_lines = [
            "# Rendering Refinement Review — %s" % iteration_id,
            "",
            "- case: %s" % os.path.basename(os.path.normpath(engine.case_dir)),
            "- decision basis: %s (human_confirmed=%s)" % (
                decision.get("decision", ""), decision.get("human_confirmed", "")),
            "- applied changes: %d" % len(applied_changes),
            "- rejected protected changes: %d" % len(rejected_protected_changes),
            "- unresolved changes: %d" % len(unresolved_changes),
            "- scientific cache declared: %s" % cache_check["can_claim_avoids_recompute"],
            "- render mode: MOCK_RENDERED (no real render command executed)",
            "",
            "## Applied Changes (old -> new)",
        ]
        for d in applied_changes:
            summary_lines.append("- [%s] %s: %r -> %r (%s)" % (
                d["feedback_id"], d["target_element"], d["old_value"], d["new_value"],
                d["change_category"]))
        if rejected_protected_changes:
            summary_lines.append("")
            summary_lines.append("## Rejected Protected Changes (needs human clarification)")
            for p in rejected_protected_changes:
                summary_lines.append("- [REJECTED] %s -> %r (%s)" % (
                    p["target_element"], p.get("new_value"), p["reason"]))
        if unresolved_changes:
            summary_lines.append("")
            summary_lines.append("## Unresolved Changes")
            for p in unresolved_changes:
                summary_lines.append("- [UNRESOLVED] %s -> %r (%s)" % (
                    p["target_element"], p.get("new_value"), p["reason"]))
        summary_lines.append("")
        summary_lines.append("## Decision (awaiting human rendering review)")
        summary_lines.append("- visual_approved")
        summary_lines.append("- rendering_refinement")
        with open(os.path.join(ref_dir, "review_summary.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(summary_lines) + "\n")

        # --- state updates ---
        engine.update("human_review.rendering_iteration", iteration_id,
                      evidence_path=paths["refinement_plan_path"])
        engine.update("human_review.rendering_refinement_pending", True,
                      evidence_path=paths["review_summary_path"])
        engine.update("package.mock_rendered", True, evidence_path=paths["output_manifest_path"])
        engine.record_event("rendering_refinement_applied", {
            "iteration_id": iteration_id,
            "changes": len(applied_changes),
            "rejected_protected_changes": len(rejected_protected_changes),
            "unresolved_changes": len(unresolved_changes),
            "mock_rendered": True,
        }, evidence_path=paths["refinement_plan_path"])

        if needs_clarification:
            result = SkillResult(status="blocked",
                                 reason="request touches protected or unresolved parameters; "
                                        "needs human clarification",
                                 mapping=paths, evidence_paths=list(paths.values()))
            result.evidence_needed = (
                [c["target_element"] for c in rejected_protected_changes]
                + [c["target_element"] for c in unresolved_changes])
            return result

        result = SkillResult(status="ok", target="pending_human_rendering_review",
                             mapping=paths, evidence_paths=list(paths.values()))
        result.reason = "MOCK_RENDERED: rendering changes planned and staged for human review; " \
                        "no real render executed"
        return result


# ============================================================
# golden-package-construction
# ============================================================

GOLDEN_PACKAGE_SPEC = SkillSpec(
    name="golden-package-construction",
    input_schema={
        "type": "object",
        "required": ["package_name", "package_language", "package_version",
                     "source_case_path", "approved_figure_manifest",
                     "backend_contract_path", "output_staging_root"],
        "properties": {
            "package_name": {"type": "string"},
            "package_language": {"type": "string", "enum": ["R", "PYTHON"]},
            "package_version": {"type": "string"},
            "source_case_path": {"type": "string"},
            "approved_figure_manifest": {"type": "array"},
            "source_code_manifest": {"type": "array"},
            "example_input_manifest": {"type": "array"},
            "example_output_manifest": {"type": "array"},
            "documentation_manifest": {"type": "array"},
            "environment_manifest": {"type": "array"},
            "provenance_manifest": {"type": "array"},
            "backend_contract_path": {"type": "string"},
            "figure_ref_manifest": {"type": "array"},
            "required_structure_profile": {"type": "object"},
            "excluded_items": {"type": "array", "items": {"type": "string"}},
            "output_staging_root": {"type": "string"},
        },
    },
    output_schema={
        "type": "object",
        "required": ["package_path", "package_manifest_path", "copy_provenance_path",
                     "excluded_items_path", "missing_required_items_path",
                     "path_portability_report_path", "package_structure_validation_path",
                     "evidence_index_path"],
    },
    allowed_transitions=["package_built"],
    failure_states=["blocked"],
    required_evidence=[
        "<package_name>/package_manifest.json",
        "<package_name>/copy_provenance.json",
        "<package_name>/missing_required_items.json",
        "<package_name>/package_structure_validation.json",
    ],
    human_gate="",
)


R_REQUIRED = [
    "main.R", "plot.R", "backend_contract.json",
    "example_input", "example_output", "figure_ref",
    "package_list.txt", "sessionInfo.txt",
]
PY_REQUIRED = [
    "main.py", "plot.py", "backend_contract.json",
    "example_input", "example_output", "figure_ref",
    "requirements.txt", "sessionInfo.txt",
]
RMD_FILES = ("README.md", "README_cn.md", "README_en.md", "INSTALL.R", "INSTALL.py")
PROVENANCE_FILES = ("provenance", "evidence")


class GoldenPackageConstructionSkill(Skill):
    name = "golden-package-construction"
    spec = GOLDEN_PACKAGE_SPEC

    def run(self, engine, params):
        package_name = params.get("package_name") or ""
        language = (params.get("package_language") or "").upper()
        version = params.get("package_version") or ""
        staging_root = params.get("output_staging_root") or ""
        excluded = list(DEFAULT_EXCLUDED) + list(params.get("excluded_items") or [])
        source_case = params.get("source_case_path") or engine.case_dir

        phase = engine.get_phase()
        if phase not in ("visual_approved", "package_building", "pending_human_rendering_review"):
            return SkillResult(status="blocked",
                               reason="invalid phase for package construction",
                               evidence_needed=["visual_approved"])

        if language not in ("R", "PYTHON"):
            return SkillResult(status="blocked", reason="package_language must be R or PYTHON",
                               evidence_needed=["package_language=R|PYTHON"])
        if not package_name:
            return SkillResult(status="blocked", reason="package_name required",
                               evidence_needed=["package_name"])
        if not staging_root:
            return SkillResult(status="blocked", reason="output_staging_root required",
                               evidence_needed=["output_staging_root"])

        approved_figures = params.get("approved_figure_manifest") or []
        if not approved_figures:
            return SkillResult(status="blocked",
                               reason="no approved figure manifest; package must be built from "
                                      "human-approved output only",
                               evidence_needed=["approved_figure_manifest"])

        pkg_dir = os.path.join(staging_root, package_name)
        if os.path.exists(pkg_dir):
            return SkillResult(status="blocked",
                               reason="staging package dir already exists; refusing to overwrite",
                               evidence_needed=["non-existing staging package dir"])

        os.makedirs(pkg_dir, exist_ok=True)

        def _stage(manifest, target_subdir, required_roles=()):
            copied = []
            for item in manifest or []:
                src = item.get("source_path") or item.get("path") or ""
                rel = item.get("dest_rel") or os.path.basename(src)
                if _is_excluded(rel, excluded):
                    continue
                src_abs = _resolve(source_case, src) if not os.path.isabs(src) else src
                if not os.path.isfile(src_abs):
                    continue
                dst = os.path.join(pkg_dir, target_subdir, rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src_abs, dst)
                copied.append({
                    "source": src_abs,
                    "dest": os.path.relpath(dst, pkg_dir),
                    "sha256": _sha256(dst),
                    "size": os.path.getsize(dst),
                })
            return copied

        copy_provenance = {
            "package": package_name,
            "language": language,
            "version": version,
            "created_at": _now(),
            "staged_from": source_case,
            "files": [],
        }

        figure_dir = os.path.join(pkg_dir, "figure_ref")
        os.makedirs(figure_dir, exist_ok=True)
        for item in approved_figures:
            src = item.get("source_path") or item.get("path") or ""
            if not src:
                continue
            src_abs = _resolve(source_case, src) if not os.path.isabs(src) else src
            if not os.path.isfile(src_abs):
                continue
            dst = os.path.join(figure_dir, os.path.basename(src))
            shutil.copy2(src_abs, dst)
            copy_provenance["files"].append({
                "source": src_abs, "dest": os.path.relpath(dst, pkg_dir),
                "sha256": _sha256(dst), "size": os.path.getsize(dst),
            })

        for label, manifest_key, sub in (
                ("source_code", "source_code_manifest", "."),
                ("example_input", "example_input_manifest", "example_input"),
                ("example_output", "example_output_manifest", "example_output"),
                ("documentation", "documentation_manifest", "."),
                ("environment", "environment_manifest", "."),
                ("provenance", "provenance_manifest", "provenance")):
            copy_provenance["files"].extend(_stage(params.get(manifest_key) or [], sub))

        backend_contract_src = _resolve(source_case, params.get("backend_contract_path") or "")
        if os.path.isfile(backend_contract_src):
            dst = os.path.join(pkg_dir, "backend_contract.json")
            shutil.copy2(backend_contract_src, dst)
            copy_provenance["files"].append({
                "source": backend_contract_src, "dest": "backend_contract.json",
                "sha256": _sha256(dst), "size": os.path.getsize(dst),
            })

        # --- package manifest (development audit artifact, NOT legacy PACKAGE_MANIFEST) ---
        package_manifest = {
            "package_name": package_name,
            "package_language": language,
            "package_version": version,
            "package_path": os.path.relpath(pkg_dir, staging_root),
            "built_from": "human_approved_output",
            "created_at": _now(),
            "is_development_audit": True,
            "note": "This package_manifest.json is a development audit artifact produced by "
                    "golden-package-construction. It is NOT the legacy PACKAGE_MANIFEST file that "
                    "was intentionally excluded from final submission packages (C-002). The two "
                    "must not be confused.",
            "excluded_items": excluded,
        }

        # --- structure validation ---
        required = R_REQUIRED if language == "R" else PY_REQUIRED
        profile = params.get("required_structure_profile") or {}
        extra_required = profile.get("required_files") or []
        missing = []
        present_required = {}
        for req in required:
            present = os.path.exists(os.path.join(pkg_dir, req))
            present_required[req] = present
            if not present:
                missing.append({"item": req, "category": "required_structure",
                                "note": "required by package structure profile"})
        for req in extra_required:
            present = os.path.exists(os.path.join(pkg_dir, req))
            present_required[req] = present
            if not present:
                missing.append({"item": req, "category": "profile_required",
                                "note": "required by required_structure_profile"})

        rmd_count = sum(1 for f in os.listdir(pkg_dir) if f.endswith(".Rmd"))
        advisory = []
        if language == "R" and rmd_count == 0:
            missing.append({"item": "*_cn.Rmd / *_en.Rmd", "category": "bilingual_rmd",
                            "note": "R package should carry bilingual Rmd (or explicit exclusion)"})
        if language == "PYTHON" and rmd_count == 0:
            advisory.append({"item": "*_cn.Rmd / *_en.Rmd", "category": "bilingual_rmd",
                             "note": "Python package: Rmd optional per language policy; "
                                     "recorded as advisory only, not a structural miss"})

        structure_validation = {
            "language": language,
            "present_required": present_required,
            "missing": missing,
            "advisory": advisory,
            "structural_complete": len(missing) == 0,
            "result": "PASS" if not missing else "PARTIAL",
        }

        # --- excluded items report ---
        excluded_report = {
            "excluded_patterns": excluded,
            "excluded_files": [],
            "note": "No source files were moved or modified; excluded patterns are applied during "
                    "copy/stage decisions and reported here.",
        }

        # --- path portability ---
        portability = {"absolute_paths": [], "user_specific": [], "portable": True}
        for root, _, files in os.walk(pkg_dir):
            for fn in files:
                p = os.path.join(root, fn)
                try:
                    text = open(p, "r", encoding="utf-8", errors="replace").read()
                except Exception:
                    continue
                for m in WIN_ABS_PATH_RE.finditer(text):
                    portability["absolute_paths"].append({
                        "file": os.path.relpath(p, pkg_dir), "value": m.group(0)})
                if "C:\\Users" in text or "/home/" in text:
                    portability["user_specific"].append(os.path.relpath(p, pkg_dir))
        if portability["absolute_paths"] or portability["user_specific"]:
            portability["portable"] = False

        # --- missing required items ---
        missing_report = {
            "package": package_name,
            "missing_items": missing,
            "no_fabrication": True,
            "policy": "missing items are NOT fabricated with empty/placeholder files; "
                      "returned as PARTIAL/blocked for human decision",
            "result": "PARTIAL" if missing else "COMPLETE",
        }

        # --- write audit artifacts ---
        audit_files = {
            "package_manifest.json": package_manifest,
            "copy_provenance.json": copy_provenance,
            "excluded_items.json": excluded_report,
            "missing_required_items.json": missing_report,
            "path_portability_report.json": portability,
            "package_structure_validation.json": structure_validation,
            "evidence_index.json": {
                "package": package_name,
                "staged_from": source_case,
                "approved_figure_manifest": [{
                    "path": i.get("path") or i.get("source_path", ""),
                    "source": i.get("source", ""),
                } for i in approved_figures],
                "backend_contract": params.get("backend_contract_path", ""),
                "copy_provenance_entries": len(copy_provenance["files"]),
            },
        }
        for fn, obj in audit_files.items():
            _write_json(os.path.join(pkg_dir, fn), obj)

        rel_pkg = os.path.relpath(pkg_dir, engine.case_dir) if pkg_dir.startswith(engine.case_dir) \
            else pkg_dir
        out_paths = {
            "package_path": rel_pkg,
            "package_manifest_path": os.path.join(rel_pkg, "package_manifest.json"),
            "copy_provenance_path": os.path.join(rel_pkg, "copy_provenance.json"),
            "excluded_items_path": os.path.join(rel_pkg, "excluded_items.json"),
            "missing_required_items_path": os.path.join(rel_pkg, "missing_required_items.json"),
            "path_portability_report_path": os.path.join(rel_pkg, "path_portability_report.json"),
            "package_structure_validation_path": os.path.join(rel_pkg, "package_structure_validation.json"),
            "evidence_index_path": os.path.join(rel_pkg, "evidence_index.json"),
        }

        engine.update("package.name", package_name, evidence_path=out_paths["package_manifest_path"])
        engine.update("package.language", language, evidence_path=out_paths["package_manifest_path"])
        engine.update("package.version", version, evidence_path=out_paths["package_manifest_path"])
        engine.update("package.path", rel_pkg, evidence_path=out_paths["package_manifest_path"])
        engine.update("package.structural_complete", structure_validation["structural_complete"],
                      evidence_path=out_paths["package_structure_validation_path"])
        engine.record_event("package_constructed", {
            "package_name": package_name, "language": language,
            "structural_complete": structure_validation["structural_complete"],
            "missing": [m["item"] for m in missing],
        }, evidence_path=out_paths["package_manifest_path"])

        result = SkillResult(status="ok", target="package_built",
                             mapping=out_paths, evidence_paths=list(out_paths.values()))
        if missing:
            result.status = "partial"
            result.reason = "package staged with missing required items; no fabrication performed"
            result.evidence_needed = [m["item"] for m in missing]
        return result


def _is_excluded(relpath, excluded):
    parts = relpath.replace("\\", "/").split("/")
    for pattern in excluded:
        if pattern in ("*",):
            continue
        if any(part == pattern or part.endswith(pattern.lstrip("*"))
               for part in parts):
            return True
        if pattern.endswith("*") and pattern != "*":
            stem = pattern.rstrip("*")
            if any(part.startswith(stem) for part in parts):
                return True
    return False


# ============================================================
# rmd-html-normalization
# ============================================================

RMD_HTML_SPEC = SkillSpec(
    name="rmd-html-normalization",
    input_schema={
        "type": "object",
        "required": ["package_staging_path", "cn_rmd_path", "en_rmd_path",
                     "main_entry_path", "plotting_implementation_path",
                     "backend_contract_path", "parameter_manifest"],
        "properties": {
            "package_staging_path": {"type": "string"},
            "cn_rmd_path": {"type": "string"},
            "en_rmd_path": {"type": "string"},
            "existing_html_paths": {"type": "array", "items": {"type": "string"}},
            "main_entry_path": {"type": "string"},
            "plotting_implementation_path": {"type": "string"},
            "backend_contract_path": {"type": "string"},
            "parameter_manifest": {"type": "object"},
            "input_output_manifest": {"type": "object"},
            "figure_manifest": {"type": "array", "items": {"type": "string"}},
            "language_pair_policy": {"type": "string"},
            "render_policy": {"type": "string"},
        },
    },
    output_schema={
        "type": "object",
        "required": ["rmd_structure_report_path", "bilingual_parity_report_path",
                     "parameter_consistency_report_path", "code_reference_report_path",
                     "figure_reference_report_path", "backend_contract_report_path",
                     "html_status_report_path", "path_portability_report_path",
                     "normalization_changes_path", "missing_content_path",
                     "knit_plan_path", "evidence_index_path", "normalization_summary_path"],
    },
    allowed_transitions=["package_rendered"],
    failure_states=["blocked"],
    required_evidence=[
        "<pkg>/normalization/rmd_structure_report.json",
        "<pkg>/normalization/bilingual_parity_report.json",
        "<pkg>/normalization/normalization_summary.md",
    ],
    human_gate="",
)

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
CHUNK_NAME_RE = re.compile(r"```\{r\s+([A-Za-z0-9_.-]+)")


class RmdHtmlNormalizationSkill(Skill):
    name = "rmd-html-normalization"
    spec = RMD_HTML_SPEC

    def run(self, engine, params):
        package_dir = params.get("package_staging_path") or ""
        cn_rmd = params.get("cn_rmd_path") or ""
        en_rmd = params.get("en_rmd_path") or ""
        html_paths = params.get("existing_html_paths") or []
        main_entry = params.get("main_entry_path") or "main.R"
        plot_impl = params.get("plotting_implementation_path") or "plot.R"
        contract_path = params.get("backend_contract_path") or "backend_contract.json"
        param_manifest = params.get("parameter_manifest") or {}
        input_output = params.get("input_output_manifest") or {}
        figure_manifest = params.get("figure_manifest") or []
        render_policy = params.get("render_policy") or "no_render"
        language_pair = params.get("language_pair_policy") or "bilingual"

        phase = engine.get_phase()
        if phase not in ("package_built", "rmd_html_rendering", "package_rendered"):
            return SkillResult(status="blocked", reason="invalid phase for rmd-html-normalization",
                               evidence_needed=["package_built"])

        if language_pair == "python_only":
            return self._not_applicable(engine, package_dir, "PYTHON_ONLY")

        def _abs(p):
            if os.path.isabs(p):
                return p
            return os.path.join(package_dir, p)

        cn_abs, en_abs = _abs(cn_rmd), _abs(en_rmd)
        cn_ok, en_ok = os.path.isfile(cn_abs), os.path.isfile(en_abs)
        if not cn_ok and not en_ok:
            return self._not_applicable(engine, package_dir, "NO_RMD")

        def _headings(path):
            out = []
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                for i, line in enumerate(f, 1):
                    m = HEADING_RE.match(line)
                    if m:
                        out.append({"level": len(m.group(1)), "text": m.group(2).strip(),
                                    "line": i})
            return out

        def _chunks(path):
            out = []
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
            for m in CHUNK_NAME_RE.finditer(text):
                out.append({"name": m.group(1), "pos": m.start()})
            return out

        def _param_tables(path):
            found = []
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if "parameter" in line.lower() and "|" in line:
                        found.append(line.strip())
            return found

        cn_head = _headings(cn_abs) if cn_ok else []
        en_head = _headings(en_abs) if en_ok else []
        cn_chunks = _chunks(cn_abs) if cn_ok else []
        en_chunks = _chunks(en_abs) if en_ok else []

        # bilingual structure parity
        cn_title = [h for h in cn_head if h["level"] == 1]
        en_title = [h for h in en_head if h["level"] == 1]
        cn_l2 = [h["text"] for h in cn_head if h["level"] >= 2]
        en_l2 = [h["text"] for h in en_head if h["level"] >= 2]
        parity = {
            "cn_rmd_exists": cn_ok,
            "en_rmd_exists": en_ok,
            "cn_heading_count": len(cn_head),
            "en_heading_count": len(en_head),
            "cn_section_labels": cn_l2,
            "en_section_labels": en_l2,
            "level1_consistent": len(cn_title) == len(en_title) and len(cn_title) >= 1,
            "section_count_consistent": len(cn_l2) == len(en_l2),
            "chunk_name_conflicts_cn": _chunk_conflicts(cn_chunks),
            "chunk_name_conflicts_en": _chunk_conflicts(en_chunks),
            "chunk_names_cn": [c["name"] for c in cn_chunks],
            "chunk_names_en": [c["name"] for c in en_chunks],
        }

        # parameter consistency vs manifest
        param_issues = []
        declared = param_manifest.get("parameters") or {}
        for name, spec in declared.items():
            default = spec.get("default")
            for label, path, ok in (("cn", cn_abs, cn_ok), ("en", en_abs, en_ok)):
                if not ok:
                    continue
                text = open(path, "r", encoding="utf-8", errors="replace").read()
                if str(default) not in text and default is not None:
                    param_issues.append({
                        "parameter": name, "lang": label, "default": default,
                        "issue": "declared default not found in Rmd text"})
        param_report = {
            "declared_parameters": list(declared.keys()),
            "issues": param_issues,
            "consistent": len(param_issues) == 0,
        }

        # code reference: main_entry references plot_impl
        code_ref = {"main_entry": main_entry, "plot_impl": plot_impl,
                    "main_mentions_plot": False, "issues": []}
        main_abs = _abs(main_entry)
        if os.path.isfile(main_abs):
            text = open(main_abs, "r", encoding="utf-8", errors="replace").read()
            code_ref["main_mentions_plot"] = os.path.basename(plot_impl) in text
        else:
            code_ref["issues"].append("main entry file missing: %s" % main_entry)
        if not code_ref["main_mentions_plot"]:
            code_ref["issues"].append("main entry does not reference plotting implementation %s"
                                      % os.path.basename(plot_impl))

        # figure reference paths exist
        fig_issues = []
        for fp in figure_manifest:
            if not os.path.exists(_abs(fp)):
                fig_issues.append(fp)
        figure_report = {"figure_paths": figure_manifest, "missing": fig_issues,
                         "ok": len(fig_issues) == 0}

        # example_input/output paths exist
        io_issues = []
        for role, paths in (("example_input", input_output.get("example_input") or []),
                            ("example_output", input_output.get("example_output") or [])):
            for p in paths:
                if not os.path.exists(_abs(p)):
                    io_issues.append({"role": role, "path": p})
        input_output_ok = len(io_issues) == 0

        # backend contract vs actual entry
        contract_issues = []
        contract_entry = ""
        contract_script = ""
        if os.path.isfile(_abs(contract_path)):
            try:
                contract = _read_json(_abs(contract_path))
                contract_entry = contract.get("entrypoint", "")
                contract_script = contract.get("backend_script", "")
                if contract_entry and contract_entry != os.path.basename(main_entry):
                    contract_issues.append("contract entrypoint %s != %s" % (
                        contract_entry, os.path.basename(main_entry)))
                if contract_script and contract_script != os.path.basename(plot_impl):
                    contract_issues.append("contract backend_script %s != %s" % (
                        contract_script, os.path.basename(plot_impl)))
            except Exception as e:
                contract_issues.append("backend_contract unreadable: %s" % e)
        else:
            contract_issues.append("backend_contract.json missing")
        contract_report = {
            "contract_entrypoint": contract_entry,
            "contract_backend_script": contract_script,
            "main_entry": os.path.basename(main_entry),
            "plot_impl": os.path.basename(plot_impl),
            "issues": contract_issues,
            "consistent": len(contract_issues) == 0,
        }

        # html status
        html_status = []
        for hp in html_paths:
            h_abs = _abs(hp)
            if not os.path.isfile(h_abs):
                html_status.append({"html": hp, "status": "HTML_MISSING",
                                    "can_claim_rendered": False})
                continue
            h_mtime = os.path.getmtime(h_abs)
            rmds = [p for p in (cn_abs, en_abs) if os.path.isfile(p)]
            stale = any(os.path.getmtime(p) > h_mtime for p in rmds)
            html_status.append({
                "html": hp, "status": "HTML_STALE" if stale else "HTML_CURRENT",
                "mtime": datetime.datetime.fromtimestamp(h_mtime,
                                                          datetime.timezone.utc).isoformat(),
                "source_rmd": [os.path.basename(p) for p in rmds],
                "can_claim_rendered": True,
            })
        rendered_claimed = any(h["status"] in ("HTML_CURRENT", "HTML_STALE")
                               for h in html_status)
        html_report = {
            "existing_html": html_status,
            "rendered_evidence": rendered_claimed,
            "html_missing_count": sum(1 for h in html_status
                                      if h["status"] == "HTML_MISSING"),
        }

        # path portability + forbidden phrases + absolute paths in Rmd
        portability_issues = []
        forbidden_found = []
        for label, path, ok in (("cn", cn_abs, cn_ok), ("en", en_abs, en_ok)):
            if not ok:
                continue
            text = open(path, "r", encoding="utf-8", errors="replace").read()
            for m in WIN_ABS_PATH_RE.finditer(text):
                portability_issues.append({"file": os.path.basename(path), "lang": label,
                                           "value": m.group(0), "issue": "absolute path"})
            for phrase in FORBIDDEN_DELIVERY_PHRASES:
                if phrase in text:
                    forbidden_found.append({"file": os.path.basename(path), "lang": label,
                                            "phrase": phrase,
                                            "issue": "explicitly-forbidden delivery phrase"})
        portability = {
            "absolute_paths": portability_issues,
            "forbidden_phrases": forbidden_found,
            "portable": len(portability_issues) == 0 and len(forbidden_found) == 0,
        }

        # missing content / normalization changes
        missing_content = []
        if not cn_ok:
            missing_content.append({"item": "cn_rmd", "path": cn_rmd})
        if not en_ok:
            missing_content.append({"item": "en_rmd", "path": en_rmd})
        missing_content += [{"item": "figure", "path": p} for p in fig_issues]
        missing_content += [{"item": "io", "role": i["role"], "path": i["path"]}
                            for i in io_issues]

        normalization_changes = []
        if not code_ref["main_mentions_plot"]:
            normalization_changes.append({
                "file": main_entry, "issue": "plot_impl reference",
                "fixable": False, "fixed": False,
                "note": "requires human/code author correction, not auto-normalized"})

        # knit plan (recorded, not executed)
        knit_plan = {
            "policy": render_policy,
            "actual_knit_performed": False,
            "plan": [
                {"file": os.path.basename(cn_rmd), "render_command": "rmarkdown::render(...)",
                 "output_html": os.path.basename(cn_rmd).replace(".Rmd", ".html")},
                {"file": os.path.basename(en_rmd), "render_command": "rmarkdown::render(...)",
                 "output_html": os.path.basename(en_rmd).replace(".Rmd", ".html")},
            ],
            "note": "Knit plan recorded only; no real Rmd was knitted this round.",
        }

        # write reports under <pkg>/normalization
        norm_dir = os.path.join(package_dir, "normalization")
        os.makedirs(norm_dir, exist_ok=True)
        reports = {
            "rmd_structure_report.json": {
                "cn_rmd": cn_rmd, "en_rmd": en_rmd,
                "cn_headings": cn_head, "en_headings": en_head,
                "cn_chunk_count": len(cn_chunks), "en_chunk_count": len(en_chunks),
            },
            "bilingual_parity_report.json": parity,
            "parameter_consistency_report.json": param_report,
            "code_reference_report.json": code_ref,
            "figure_reference_report.json": figure_report,
            "backend_contract_report.json": contract_report,
            "html_status_report.json": html_report,
            "path_portability_report.json": portability,
            "normalization_changes.json": {
                "changes": normalization_changes,
                "auto_wrote_science": False,
                "note": "deterministic fixes only; no scientific conclusions auto-written"},
            "missing_content.json": {
                "missing": missing_content,
                "no_fabrication": True,
                "html_missing_cannot_claim_rendered": any(
                    h["status"] == "HTML_MISSING" for h in html_status)},
            "knit_plan.json": knit_plan,
            "evidence_index.json": {
                "package": os.path.basename(os.path.normpath(package_dir)),
                "rmds": [cn_rmd, en_rmd],
                "htmls": html_paths,
                "contract": contract_path,
                "normalized_at": _now(),
            },
        }
        for fn, obj in reports.items():
            _write_json(os.path.join(norm_dir, fn), obj)

        summary = [
            "# Rmd/HTML Normalization Summary",
            "",
            "- package: %s" % os.path.basename(os.path.normpath(package_dir)),
            "- cn_rmd: %s (%s)" % (cn_rmd, "present" if cn_ok else "missing"),
            "- en_rmd: %s (%s)" % (en_rmd, "present" if en_ok else "missing"),
            "- bilingual sections consistent: %s" % parity["section_count_consistent"],
            "- parameter consistency: %s" % param_report["consistent"],
            "- code reference ok: %s" % code_ref["main_mentions_plot"],
            "- backend contract consistent: %s" % contract_report["consistent"],
            "- html rendered evidence: %s" % rendered_claimed,
            "- portability ok: %s" % portability["portable"],
            "- knit performed: NO (plan only)",
            "",
            "## Issues",
        ]
        for it in (param_issues + contract_issues + fig_issues + portability_issues
                   + forbidden_found):
            summary.append("- %s" % json.dumps(it, ensure_ascii=False))
        for mc in missing_content:
            summary.append("- MISSING %s" % json.dumps(mc, ensure_ascii=False))
        with open(os.path.join(norm_dir, "normalization_summary.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(summary) + "\n")

        paths_out = {
            "rmd_structure_report_path": os.path.join("normalization", "rmd_structure_report.json"),
            "bilingual_parity_report_path": os.path.join("normalization", "bilingual_parity_report.json"),
            "parameter_consistency_report_path": os.path.join("normalization", "parameter_consistency_report.json"),
            "code_reference_report_path": os.path.join("normalization", "code_reference_report.json"),
            "figure_reference_report_path": os.path.join("normalization", "figure_reference_report.json"),
            "backend_contract_report_path": os.path.join("normalization", "backend_contract_report.json"),
            "html_status_report_path": os.path.join("normalization", "html_status_report.json"),
            "path_portability_report_path": os.path.join("normalization", "path_portability_report.json"),
            "normalization_changes_path": os.path.join("normalization", "normalization_changes.json"),
            "missing_content_path": os.path.join("normalization", "missing_content.json"),
            "knit_plan_path": os.path.join("normalization", "knit_plan.json"),
            "evidence_index_path": os.path.join("normalization", "evidence_index.json"),
            "normalization_summary_path": os.path.join("normalization", "normalization_summary.md"),
        }

        engine.update("package.normalization_dir", "normalization",
                      evidence_path=paths_out["normalization_summary_path"])
        engine.update("package.rmd_rendered_evidence", rendered_claimed,
                      evidence_path=paths_out["html_status_report_path"])
        engine.record_event("rmd_html_normalized", {
            "bilingual_consistent": parity["section_count_consistent"],
            "contract_consistent": contract_report["consistent"],
            "html_rendered_evidence": rendered_claimed,
            "knit_performed": False,
        }, evidence_path=paths_out["normalization_summary_path"])

        result = SkillResult(status="ok", target="package_rendered",
                             mapping=paths_out, evidence_paths=list(paths_out.values()))
        if missing_content:
            result.status = "partial"
            result.reason = "normalization reports generated with missing items; no fabrication"
            result.evidence_needed = [m["item"] for m in missing_content]
        return result

    def _not_applicable(self, engine, package_dir, mode):
        rel = "normalization"
        norm_dir = os.path.join(package_dir, rel)
        os.makedirs(norm_dir, exist_ok=True)
        note = {
            "applicability": "NOT_APPLICABLE",
            "mode": mode,
            "note": "Python-only package or no Rmd present; rmd-html-normalization not applicable. "
                    "No fake Rmd generated. No failure reported.",
            "recorded_at": _now(),
        }
        _write_json(os.path.join(norm_dir, "applicability.json"), note)
        paths_out = {
            "rmd_structure_report_path": os.path.join(rel, "applicability.json"),
            "bilingual_parity_report_path": os.path.join(rel, "applicability.json"),
            "parameter_consistency_report_path": os.path.join(rel, "applicability.json"),
            "code_reference_report_path": os.path.join(rel, "applicability.json"),
            "figure_reference_report_path": os.path.join(rel, "applicability.json"),
            "backend_contract_report_path": os.path.join(rel, "applicability.json"),
            "html_status_report_path": os.path.join(rel, "applicability.json"),
            "path_portability_report_path": os.path.join(rel, "applicability.json"),
            "normalization_changes_path": os.path.join(rel, "applicability.json"),
            "missing_content_path": os.path.join(rel, "applicability.json"),
            "knit_plan_path": os.path.join(rel, "applicability.json"),
            "evidence_index_path": os.path.join(rel, "applicability.json"),
            "normalization_summary_path": os.path.join(rel, "normalization_summary.md"),
        }
        with open(os.path.join(norm_dir, "normalization_summary.md"), "w", encoding="utf-8") as f:
            f.write("# Normalization Summary\n\n- applicability: NOT_APPLICABLE (%s)\n" % mode)
        engine.record_event("rmd_html_normalization_not_applicable", {"mode": mode},
                            evidence_path=os.path.join(rel, "applicability.json"))
        result = SkillResult(status="ok", target="package_rendered",
                             mapping=paths_out, evidence_paths=list(paths_out.values()))
        result.reason = "NOT_APPLICABLE for Python-only / no-Rmd package"
        return result


def _chunk_conflicts(chunks):
    seen = {}
    dup = []
    for c in chunks:
        if c["name"] in seen:
            dup.append(c["name"])
        seen[c["name"]] = True
    return dup


DELIVERY_SKILLS = {
    "rendering-refinement": RenderingRefinementSkill,
    "golden-package-construction": GoldenPackageConstructionSkill,
    "rmd-html-normalization": RmdHtmlNormalizationSkill,
}
