import os
import re

from dataclasses import dataclass, field
from typing import Dict, Any, List

from .router import apply_transition, TransitionError


@dataclass
class SkillSpec:
    name: str
    input_schema: Dict[str, Any]
    output_schema: Dict[str, Any]
    allowed_transitions: List[str]
    failure_states: List[str]
    required_evidence: List[str]
    human_gate: str = ""


@dataclass
class SkillResult:
    status: str
    target: str = ""
    mapping: Dict[str, Any] = field(default_factory=dict)
    evidence_paths: List[str] = field(default_factory=list)
    reason: str = ""
    evidence_needed: List[str] = field(default_factory=list)


class Skill:
    name = ""
    spec = None

    def run(self, engine, params):
        raise NotImplementedError("%s is a stub" % self.name)


CASE_BOOTSTRAP_SPEC = SkillSpec(
    name="case-bootstrap",
    input_schema={
        "type": "object",
        "required": ["paper_url", "figure_id", "case_metadata"],
        "properties": {
            "paper_url": {"type": "string"},
            "figure_id": {"type": "string"},
            "panel_id": {"type": "string"},
            "case_metadata": {
                "type": "object",
                "required": ["case_name", "job_id", "package_name"],
                "properties": {
                    "case_name": {"type": "string"},
                    "job_id": {"type": "string"},
                    "package_name": {"type": "string"},
                    "paper": {"type": "object"},
                    "figure": {"type": "object"},
                    "original_figure": {"type": "object"},
                },
            },
        },
    },
    output_schema={
        "type": "object",
        "required": ["case_id", "case_dir", "case_json_path", "status_path", "events_path"],
        "properties": {
            "case_id": {"type": "string"},
            "case_dir": {"type": "string"},
            "case_json_path": {"type": "string"},
            "status_path": {"type": "string"},
            "events_path": {"type": "string"},
        },
    },
    allowed_transitions=["initialized"],
    failure_states=["StateError"],
    required_evidence=["case.json", "status.json", "events.jsonl"],
    human_gate="",
)


class CaseBootstrapSkill(Skill):
    name = "case-bootstrap"
    spec = CASE_BOOTSTRAP_SPEC

    def run(self, engine, params):
        import json
        case_metadata = params.get("case_metadata") or {}
        paper_url = params.get("paper_url") or ""
        figure_id = params.get("figure_id") or ""
        panel_id = params.get("panel_id") or ""
        case_name = case_metadata.get("case_name") or ""
        job_id = case_metadata.get("job_id") or ""
        package_name = case_metadata.get("package_name") or ""

        missing = []
        if not paper_url:
            missing.append("paper_url")
        if not figure_id:
            missing.append("figure_id")
        if not case_name:
            missing.append("case_metadata.case_name")
        if not job_id:
            missing.append("case_metadata.job_id")
        if not package_name:
            missing.append("case_metadata.package_name")
        if missing:
            return SkillResult(
                status="blocked",
                reason="missing required input",
                evidence_needed=missing,
            )

        if engine.exists():
            return SkillResult(
                status="blocked",
                reason="case already exists",
                evidence_needed=["empty or non-existing case directory"],
            )

        paper = dict(case_metadata.get("paper") or {})
        paper.setdefault("url", paper_url)
        figure = dict(case_metadata.get("figure") or {})
        figure.setdefault("figure_id", figure_id)
        figure.setdefault("panel", panel_id)
        original_figure = dict(case_metadata.get("original_figure") or {})

        status = engine.create(case_name, job_id, package_name, paper=paper, figure=figure)

        cid = os.path.basename(os.path.normpath(engine.case_dir))
        case_info = {
            "case_id": cid,
            "case_name": case_name,
            "job_id": job_id,
            "package_name": package_name,
            "paper": paper,
            "figure": figure,
            "original_figure": original_figure,
            "status_path": "status.json",
            "events_path": "events.jsonl",
        }
        case_json_path = os.path.join(engine.case_dir, "case.json")
        with open(case_json_path, "w", encoding="utf-8") as f:
            json.dump(case_info, f, ensure_ascii=False, indent=2)

        engine.update("case_identity.case_id", cid, evidence_path="case.json")
        engine.update("case_identity.case_json_path", "case.json", evidence_path="case.json")
        engine.update("case_identity.status_path", "status.json", evidence_path="status.json")
        engine.update("case_identity.events_path", "events.jsonl", evidence_path="events.jsonl")
        engine.record_event("case_bootstrapped",
                            {"case_id": cid, "case_json": "case.json"},
                            evidence_path="case.json")

        return SkillResult(
            status="ok",
            target="initialized",
            mapping=case_info,
            evidence_paths=["case.json", "status.json", "events.jsonl"],
        )


FIGURE_CODE_MAPPING_SPEC = SkillSpec(
    name="figure-code-mapping",
    input_schema={
        "type": "object",
        "required": ["paper_url", "figure_id", "panel_id"],
        "properties": {
            "paper_url": {"type": "string"},
            "figure_id": {"type": "string"},
            "panel_id": {"type": "string"},
        },
    },
    output_schema={
        "type": "object",
        "required": ["repository", "commit", "script_path", "function",
                     "mapping_level", "evidence_paths", "confidence"],
        "properties": {
            "repository": {"type": "string"},
            "commit": {"type": "string"},
            "script_path": {"type": "string"},
            "function": {"type": "string"},
            "mapping_level": {"type": "string", "enum": ["A", "A-", "B", "C"]},
            "evidence_paths": {"type": "array", "items": {"type": "string"}},
            "confidence": {"type": "number"},
        },
    },
    allowed_transitions=["code_mapping_complete", "code_mapping_failed"],
    failure_states=["code_mapping_failed"],
    required_evidence=["analysis/figure_code_map.json", "analysis/figure_code_map.md"],
    human_gate="",
)


AUTHOR_CODE_DIR_NAMES = ["author_code", "source", "sources", "author_source"]
SCRIPT_EXT = {".r", ".rmd", ".py", ".ipynb", ".rnw"}


def _figure_tokens(figure_id):
    digits = re.findall(r"\d+", figure_id or "")
    if not digits:
        return []
    n = digits[0]
    return ["fig%s" % n, "figure%s" % n, "fig_%s" % n, "figure_%s" % n, "fig%s_" % n]


def _find_author_code_dir(case_dir):
    for name in AUTHOR_CODE_DIR_NAMES:
        p = os.path.join(case_dir, name)
        if os.path.isdir(p):
            return p
    return None


def _find_candidates(code_root, tokens):
    hits = []
    for root, dirs, files in os.walk(code_root):
        for fn in files:
            ext = os.path.splitext(fn)[1].lower()
            if ext not in SCRIPT_EXT:
                continue
            base = os.path.basename(fn).lower()
            if any(tok in base for tok in tokens):
                hits.append(os.path.join(root, fn))
    return sorted(hits)


def _find_function(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    for m in re.finditer(r"^([A-Za-z_][A-Za-z0-9_.]*)\s*(?:<-|=)\s*function\s*\(", text, re.M):
        return m.group(1)
    for m in re.finditer(r"^def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", text, re.M):
        return m.group(1)
    return ""


class FigureCodeMappingSkill(Skill):
    name = "figure-code-mapping"
    spec = FIGURE_CODE_MAPPING_SPEC

    def run(self, engine, params):
        paper_url = params.get("paper_url") or ""
        figure_id = params.get("figure_id") or ""
        panel_id = params.get("panel_id") or ""

        missing = []
        if not paper_url:
            missing.append("paper.url")
        if not figure_id:
            missing.append("figure.figure_id")
        if missing:
            return SkillResult(
                status="blocked",
                reason="missing required input",
                evidence_needed=missing,
            )

        status = engine.read()
        repo_hint = (status.get("code_mapping") or {}).get("repo_url") or ""
        commit_hint = (status.get("code_mapping") or {}).get("commit") or ""

        code_root = params.get("repo_path") or _find_author_code_dir(engine.case_dir)
        if not code_root and not repo_hint:
            return SkillResult(
                status="blocked",
                reason="no author repository evidence",
                evidence_needed=["author repository clone", "repository_scan.json", "figure_code_map.json"],
            )

        tokens = _figure_tokens(figure_id)
        try:
            candidates = _find_candidates(code_root, tokens) if code_root and tokens else []
        except Exception as e:
            return SkillResult(status="failed", reason="execution error while scanning author code: %s" % e)

        if not candidates:
            return SkillResult(
                status="blocked",
                reason="no figure-matched script in author code",
                evidence_needed=["figure-to-code mapping evidence", "figure_code_map.json"],
            )

        script_path = candidates[0]
        rel = os.path.relpath(script_path, engine.case_dir)
        try:
            function = _find_function(script_path)
        except Exception as e:
            return SkillResult(status="failed", reason="execution error while parsing script: %s" % e)

        if function:
            mapping_level = "B"
            confidence = 0.6
        else:
            mapping_level = "C"
            confidence = 0.35

        mapping = {
            "repository": repo_hint or ("local:" + code_root),
            "commit": commit_hint,
            "script_path": rel,
            "function": function,
            "mapping_level": mapping_level,
            "evidence_paths": [rel],
            "confidence": confidence,
        }

        # ---- input_references via static code analysis (Figure -> plotting ->
        #      data consumer -> loader/construction -> input reference) ----
        try:
            from .input_references import InputReferenceExtractor
            extractor = InputReferenceExtractor(
                code_root or engine.case_dir,
                figure_id=figure_id,
                panel_id=panel_id,
                script_path=script_path)
            refs = extractor.extract()
            mapping["input_references"] = refs
        except Exception as e:
            mapping["input_references"] = []
            mapping["input_reference_extraction_error"] = str(e)

        analysis_dir = os.path.join(engine.case_dir, "analysis")
        os.makedirs(analysis_dir, exist_ok=True)
        map_path = os.path.join(analysis_dir, "figure_code_map.json")
        with open(map_path, "w", encoding="utf-8") as f:
            import json
            json.dump(mapping, f, ensure_ascii=False, indent=2)

        return SkillResult(
            status="ok",
            target="code_mapping_complete",
            mapping=mapping,
            evidence_paths=[os.path.relpath(map_path, engine.case_dir)],
        )


INPUT_RESOLUTION_SPEC = SkillSpec(
    name="figure-input-resolution",
    input_schema={
        "type": "object",
        "required": ["figure_code_map"],
        "properties": {
            "figure_code_map": {"type": "object"},
        },
    },
    output_schema={
        "type": "object",
        "required": ["required_files", "required_formats", "source_candidates",
                     "source_type", "input_classification", "identified_status",
                     "obtained_status", "verified_status", "blockers",
                     "evidence_paths", "confidence"],
        "properties": {
            "required_files": {"type": "array", "items": {"type": "string"}},
            "required_formats": {"type": "array", "items": {"type": "string"}},
            "source_candidates": {"type": "array"},
            "source_type": {"type": "string"},
            "input_classification": {"type": "string", "enum": [
                "DIRECT_AUTHOR_INPUT", "DIRECT_AUTHOR_PROCESSED_INPUT",
                "EQUIVALENT_AUTHOR_PROCESSED_INPUT", "APPROXIMATE_OR_UNRESOLVED"]},
            "identified_status": {"type": "boolean"},
            "obtained_status": {"type": "boolean"},
            "verified_status": {"type": "boolean"},
            "blockers": {"type": "array"},
            "evidence_paths": {"type": "array", "items": {"type": "string"}},
            "confidence": {"type": "number"},
        },
    },
    allowed_transitions=["input_identified", "pending_author_code_and_input_review", "input_blocked"],
    failure_states=["blocked"],
    required_evidence=["analysis/figure_code_map.json", "analysis/input_resolution_report.json"],
    human_gate="",
)


AUTHOR_INPUT_DIRS = ["source/author_code", "author_source", "sources", "source"]
PROCESSED_INPUT_DIRS = ["reconstruction/processed_input", "raw_data/processed_author_input",
                        "raw_data", "processed_input"]
FOUND_ROLE_ORDER = ["figure_ready", "raw"]
CONFIDENCE_BY_CLASS = {
    "DIRECT_AUTHOR_PROCESSED_INPUT": 0.9,
    "DIRECT_AUTHOR_INPUT": 0.85,
    "EQUIVALENT_AUTHOR_PROCESSED_INPUT": 0.7,
    "APPROXIMATE_OR_UNRESOLVED": 0.3,
}


def _sha256(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _find_in_dirs(case_dir, dirs, basename):
    for d in dirs:
        p = os.path.join(case_dir, d)
        if not os.path.isdir(p):
            continue
        for root, _, files in os.walk(p):
            for fn in files:
                if fn.lower() == basename.lower():
                    return os.path.join(root, fn)
    return None


def _aggregate_classification(records):
    """Aggregate classification across per-input records."""
    if not records:
        return "APPROXIMATE_OR_UNRESOLVED"
    if any(r.get("ambiguous") for r in records):
        return "APPROXIMATE_OR_UNRESOLVED"
    priority = ["EQUIVALENT_AUTHOR_PROCESSED_INPUT", "DIRECT_AUTHOR_PROCESSED_INPUT",
                "DIRECT_AUTHOR_INPUT", "APPROXIMATE_OR_UNRESOLVED"]
    chosen = "APPROXIMATE_OR_UNRESOLVED"
    for r in records:
        cls = r.get("classification") or "APPROXIMATE_OR_UNRESOLVED"
        if priority.index(cls) < priority.index(chosen):
            chosen = cls
    return chosen


def _aggregate_source_type(records):
    for r in records:
        for c in r.get("candidate_sources") or []:
            st = c.get("source_type") or ""
            if st and st != "public_source":
                return st
    for r in records:
        for c in r.get("candidate_sources") or []:
            if c.get("source_type"):
                return c["source_type"]
    return ""


def _aggregate_confidence(records):
    if not records:
        return 0.3
    confs = [r.get("confidence") or 0.0 for r in records if not r.get("optional")]
    if not confs:
        confs = [r.get("confidence") or 0.0 for r in records]
    return round(sum(confs) / len(confs), 3) if confs else 0.3


def _structure_ok(path, required_columns):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        header = f.readline().strip()
    if not header:
        return False
    cols = [c.strip().strip('"').strip("'") for c in header.split("\t")]
    if required_columns and not all(c in cols for c in required_columns):
        return False
    return True


class InputResolutionSkill(Skill):
    name = "figure-input-resolution"
    spec = INPUT_RESOLUTION_SPEC

    def run(self, engine, params):
        map_path = os.path.join(engine.case_dir, "analysis", "figure_code_map.json")
        if not os.path.isfile(map_path):
            return SkillResult(
                status="blocked",
                reason="figure_code_map.json not found",
                evidence_needed=["analysis/figure_code_map.json"],
            )
        import json
        with open(map_path, "r", encoding="utf-8") as f:
            code_map = json.load(f)

        from .input_resolution_core import InputResolutionCore
        core = InputResolutionCore(engine.case_dir, code_map=code_map)
        outcome = core.resolve()
        records = outcome["records"]
        aggregate = outcome["aggregate"]
        ambiguities = outcome["ambiguities"]
        eq_assessments = outcome["equivalence_assessments"]

        # aggregate status derived from required inputs only
        identified_status = aggregate["all_required_identified"]
        obtained_status = aggregate["all_required_obtained"]
        verified_status = aggregate["all_required_verified"]

        classification = _aggregate_classification(records)
        blockers = []
        for r in records:
            for b in r.get("blockers") or []:
                blockers.append(dict(b, logical_name=r["logical_name"]))
        if not identified_status and not records:
            blockers.append({"reason": "no source candidate found",
                             "evidence_needed": ["author repository", "processed input", "public source"]})

        evidence_paths = []
        for r in records:
            if r.get("selected_candidate") and os.path.isfile(r["selected_candidate"]):
                evidence_paths.append(os.path.relpath(r["selected_candidate"], engine.case_dir))
            if r.get("verified_evidence") and os.path.isfile(os.path.join(engine.case_dir, r["verified_evidence"])):
                ep = r["verified_evidence"]
                if ep not in evidence_paths:
                    evidence_paths.append(ep)

        required_files = [r["logical_name"] or os.path.basename(
            r.get("selected_candidate") or "") for r in records]
        required_formats = sorted({os.path.splitext(r["selected_candidate"])[1].lstrip(".")
                                   for r in records if r.get("selected_candidate")})

        report = {
            "required_files": required_files,
            "required_formats": required_formats,
            "source_candidates": [
                {"path": c["path"], "source_type": c.get("source_type", ""),
                 "role": "", "rank": c.get("rank", {}), "verified": c.get("verification_status", "")}
                for r in records for c in r.get("candidate_sources") or []
            ],
            "source_type": _aggregate_source_type(records),
            "input_classification": classification,
            "identified_status": identified_status,
            "obtained_status": obtained_status,
            "verified_status": verified_status,
            "required_input_verified": verified_status,
            "blockers": blockers,
            "evidence_paths": evidence_paths,
            "confidence": _aggregate_confidence(records),
            "inputs": records,
            "aggregate": aggregate,
            "ambiguities": ambiguities,
            "equivalence_assessments": eq_assessments,
            "basename_note": "basename_match is a discovery signal, NOT verification",
        }

        analysis_dir = os.path.join(engine.case_dir, "analysis")
        os.makedirs(analysis_dir, exist_ok=True)
        report_path = os.path.join(analysis_dir, "input_resolution_report.json")
        with open(report_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        rel_report = os.path.relpath(report_path, engine.case_dir)

        engine.update("input.input_classification", classification, evidence_path=rel_report)
        engine.update("input.identified_status", identified_status, evidence_path=rel_report)
        engine.update("input.obtained_status", obtained_status, evidence_path=rel_report)
        engine.update("input.verified_status", verified_status, evidence_path=rel_report)
        engine.update("input.required_input_verified", verified_status, evidence_path=rel_report)
        engine.update("input.input_records", records, evidence_path=rel_report)
        engine.update("input.aggregate", aggregate, evidence_path=rel_report)
        engine.update("input.ambiguities", ambiguities, evidence_path=rel_report)
        sha = next((r["sha256"] for r in records if r.get("sha256")), "")
        if sha:
            engine.update("input.input_sha256", sha, evidence_path=rel_report)
        eq_path = next((a.get("report_path") for a in eq_assessments), "")
        if eq_path:
            engine.update("input.equivalence_assessment_path", eq_path, evidence_path=rel_report)

        needs_human = bool(ambiguities) or (classification == "APPROXIMATE_OR_UNRESOLVED"
                                            and identified_status)
        if needs_human:
            return SkillResult(status="ok", target="pending_author_code_and_input_review",
                               mapping=report, evidence_paths=[rel_report],
                               reason="ambiguous input resolution; awaiting human clarification")
        if not identified_status:
            return SkillResult(status="ok", target="input_identified",
                               mapping=report, evidence_paths=[rel_report])
        return SkillResult(status="ok", target="input_identified",
                           mapping=report, evidence_paths=[rel_report])


HUMAN_VISUAL_REVIEW_HANDOFF_SPEC = SkillSpec(
    name="human-visual-review-handoff",
    input_schema={
        "type": "object",
        "required": ["baseline_preview", "original_figure"],
        "properties": {
            "baseline_preview": {"type": "string"},
            "original_figure": {"type": "string"},
            "metadata": {"type": "object"},
            "parameters": {"type": "object"},
            "evidence": {"type": "array", "items": {"type": "string"}},
            "review_id": {"type": "string"},
        },
    },
    output_schema={
        "type": "object",
        "required": ["review_id", "review_pack_path", "figure_preview", "original_figure_copy",
                     "metadata_path", "parameters_path", "review_summary_path",
                     "evidence_index_path", "awaiting"],
        "properties": {
            "review_id": {"type": "string"},
            "review_pack_path": {"type": "string"},
            "figure_preview": {"type": "string"},
            "original_figure_copy": {"type": "string"},
            "metadata_path": {"type": "string"},
            "parameters_path": {"type": "string"},
            "review_summary_path": {"type": "string"},
            "evidence_index_path": {"type": "string"},
            "awaiting": {"type": "string", "enum": ["user_feedback"]},
        },
    },
    allowed_transitions=["pending_human_baseline_review", "visual_approved", "rendering_refinement"],
    failure_states=["blocked"],
    required_evidence=[
        "baseline_review/<review_id>/figure_preview.png",
        "baseline_review/<review_id>/original_figure.png",
        "baseline_review/<review_id>/metadata.json",
        "baseline_review/<review_id>/parameters.json",
        "baseline_review/<review_id>/review_summary.md",
        "baseline_review/<review_id>/evidence_index.json",
    ],
    human_gate="G2",
)

REVIEW_DECISIONS = ("visual_approved", "rendering_refinement", "rejected", "blocked")


def _resolve(case_dir, path):
    if not path:
        return ""
    if os.path.isabs(path):
        return path
    candidate = os.path.join(case_dir, path)
    return candidate if os.path.exists(candidate) else path


def _rel_or_abs(case_dir, path):
    if not path:
        return ""
    try:
        return os.path.relpath(path, case_dir)
    except ValueError:
        return path


def _copy_into(case_dir, src, dst):
    src = _resolve(case_dir, src)
    if not os.path.isfile(src):
        return False
    import shutil
    shutil.copyfile(src, dst)
    return True


def _build_review_summary(case_dir, review_id, metadata, parameters, evidence,
                          baseline_preview, original_figure):
    import json
    lines = []
    lines.append("# Visual Review — %s" % review_id)
    lines.append("")
    lines.append("- case: %s" % os.path.basename(os.path.normpath(case_dir)))
    lines.append("- original figure: %s" % _rel_or_abs(case_dir, original_figure))
    lines.append("- baseline preview: %s" % _rel_or_abs(case_dir, baseline_preview))
    lines.append("")
    lines.append("## Metadata")
    lines.append("```json")
    lines.append(json.dumps(metadata, ensure_ascii=False, indent=2))
    lines.append("```")
    lines.append("")
    lines.append("## Parameters")
    lines.append("```json")
    lines.append(json.dumps(parameters, ensure_ascii=False, indent=2))
    lines.append("```")
    lines.append("")
    lines.append("## Decision (awaiting user feedback)")
    lines.append("- visual_approved")
    lines.append("- rendering_refinement")
    lines.append("- rejected")
    lines.append("- blocked")
    lines.append("")
    lines.append("## Evidence")
    for e in evidence or []:
        lines.append("- %s" % _rel_or_abs(case_dir, e))
    return "\n".join(lines) + "\n"


def _append_decision(summary_path, decision, note):
    import datetime
    ts = datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")
    try:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write("\n## Decision (%s)\n" % ts)
            f.write("- decision: %s\n" % decision)
            if note:
                f.write("- note: %s\n" % note)
    except OSError:
        pass


def _now():
    import datetime
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


class HumanVisualReviewHandoffSkill(Skill):
    name = "human-visual-review-handoff"
    spec = HUMAN_VISUAL_REVIEW_HANDOFF_SPEC

    def run(self, engine, params):
        import json
        baseline_preview = _resolve(engine.case_dir, params.get("baseline_preview") or "")
        original_figure = _resolve(engine.case_dir, params.get("original_figure") or "")
        metadata = params.get("metadata") or {}
        parameters = params.get("parameters") or {}
        evidence = params.get("evidence") or []
        review_id = params.get("review_id") or "review_v001"

        if not engine.exists():
            return SkillResult(status="blocked", reason="case not bootstrapped",
                               evidence_needed=["status.json"])

        phase = engine.get_phase()
        if phase not in ("baseline_rendered", "pending_human_baseline_review"):
            return SkillResult(status="blocked",
                               reason="invalid phase for visual review handoff",
                               evidence_needed=["baseline_rendered"])

        missing = []
        if not os.path.isfile(baseline_preview):
            missing.append("baseline_preview (file)")
        if not os.path.isfile(original_figure):
            missing.append("original_figure (file)")
        if missing:
            return SkillResult(status="blocked", reason="missing required input",
                               evidence_needed=missing)

        pack_dir = os.path.join(engine.case_dir, "baseline_review", review_id)
        os.makedirs(pack_dir, exist_ok=True)

        preview_path = os.path.join(pack_dir, "figure_preview.png")
        if not _copy_into(engine.case_dir, baseline_preview, preview_path):
            return SkillResult(status="blocked", reason="baseline preview unavailable",
                               evidence_needed=["baseline_preview (file)"])
        original_copy = os.path.join(pack_dir, "original_figure.png")
        _copy_into(engine.case_dir, original_figure, original_copy)

        metadata_path = os.path.join(pack_dir, "metadata.json")
        with open(metadata_path, "w", encoding="utf-8") as f:
            json.dump(metadata, f, ensure_ascii=False, indent=2)

        parameters_path = os.path.join(pack_dir, "parameters.json")
        with open(parameters_path, "w", encoding="utf-8") as f:
            json.dump(parameters, f, ensure_ascii=False, indent=2)

        evidence_index_path = os.path.join(pack_dir, "evidence_index.json")
        evidence_index = {
            "review_id": review_id,
            "baseline_preview": _rel_or_abs(engine.case_dir, baseline_preview),
            "original_figure": _rel_or_abs(engine.case_dir, original_figure),
            "evidence": [{"path": _rel_or_abs(engine.case_dir, e), "type": "source"}
                         for e in (evidence or [])],
        }
        with open(evidence_index_path, "w", encoding="utf-8") as f:
            json.dump(evidence_index, f, ensure_ascii=False, indent=2)

        summary_path = os.path.join(pack_dir, "review_summary.md")
        with open(summary_path, "w", encoding="utf-8") as f:
            f.write(_build_review_summary(engine.case_dir, review_id, metadata, parameters,
                                          evidence, baseline_preview, original_figure))

        pack = {
            "review_id": review_id,
            "review_pack_path": os.path.relpath(pack_dir, engine.case_dir),
            "figure_preview": os.path.relpath(preview_path, engine.case_dir),
            "original_figure_copy": os.path.relpath(original_copy, engine.case_dir),
            "metadata_path": os.path.relpath(metadata_path, engine.case_dir),
            "parameters_path": os.path.relpath(parameters_path, engine.case_dir),
            "review_summary_path": os.path.relpath(summary_path, engine.case_dir),
            "evidence_index_path": os.path.relpath(evidence_index_path, engine.case_dir),
            "awaiting": "user_feedback",
        }
        rel_pack = pack["review_pack_path"]
        rel_summary = pack["review_summary_path"]

        engine.update("human_review.review_id", review_id, evidence_path=rel_pack)
        engine.update("human_review.review_pack_path", rel_pack, evidence_path=rel_pack)
        engine.update("human_review.review_summary_path", rel_summary, evidence_path=rel_summary)
        engine.update("human_review.baseline_preview", pack["figure_preview"],
                      evidence_path=pack["figure_preview"])
        engine.update("human_review.original_figure", _rel_or_abs(engine.case_dir, original_figure),
                      evidence_path=pack["evidence_index_path"])
        engine.update("human_review.awaiting", "user_feedback", evidence_path=rel_pack)
        engine.record_event("review_pack_created",
                            {"review_id": review_id, "review_pack": rel_pack},
                            evidence_path=rel_pack)

        return SkillResult(
            status="ok",
            target="pending_human_baseline_review",
            mapping=pack,
            evidence_paths=[pack["figure_preview"], pack["metadata_path"],
                            pack["parameters_path"], pack["review_summary_path"],
                            pack["evidence_index_path"]],
        )

    def submit_decision(self, engine, decision, note="", human_confirmed=True,
                        feedback_items=None):
        decision = (decision or "").strip()
        if decision not in REVIEW_DECISIONS:
            return SkillResult(status="blocked", reason="unknown review decision",
                               evidence_needed=list(REVIEW_DECISIONS))
        if not engine.exists():
            return SkillResult(status="blocked", reason="case not bootstrapped",
                               evidence_needed=["status.json"])
        status = engine.read()
        phase = status["current"]["workflow_phase"]
        if phase not in ("pending_human_baseline_review", "pending_human_rendering_review"):
            return SkillResult(status="blocked", reason="not awaiting visual review",
                               evidence_needed=["pending_human_baseline_review",
                                                "pending_human_rendering_review"])

        review_id = (status.get("human_review") or {}).get("review_id") or "review_v001"
        if phase == "pending_human_rendering_review":
            iter_id = (status.get("human_review") or {}).get("rendering_iteration") or "iteration_001"
            summary_rel = os.path.join("rendering_refinement", iter_id, "review_summary.md")
        else:
            summary_rel = (status.get("human_review") or {}).get("review_summary_path") or \
                os.path.join("baseline_review", review_id, "review_summary.md")

        engine.update("human_review.decision", decision, evidence_path=summary_rel)
        if note:
            engine.update("human_review.note", note, evidence_path=summary_rel)
        if feedback_items:
            engine.update("human_review.feedback_items", feedback_items, evidence_path=summary_rel)
        engine.update("human_review.decision_human_confirmed", bool(human_confirmed),
                      evidence_path=summary_rel)
        engine.update("human_review.decision_recorded_at", _now(), evidence_path=summary_rel)
        engine.record_event("review_decision", {"decision": decision, "note": note},
                            evidence_path=summary_rel)
        _append_decision(os.path.join(engine.case_dir, summary_rel), decision, note)

        if decision in ("visual_approved", "rendering_refinement"):
            try:
                apply_transition(engine, decision, human_confirmed=human_confirmed,
                                 evidence_path=summary_rel)
            except TransitionError as e:
                return SkillResult(status="blocked", reason="transition rejected: %s" % e,
                                   evidence_needed=["human_confirmed=True"])
            return SkillResult(status="ok", target=decision,
                               mapping={"decision": decision, "note": note,
                                        "feedback_items": feedback_items or []})

        return SkillResult(status="ok", target="pending_human_baseline_review",
                           mapping={"decision": decision, "note": note,
                                    "awaiting": "user_feedback",
                                    "note2": "rejected/blocked recorded; frozen G2 defines no "
                                             "transition, case remains awaiting"})


SKILLS = {
    "case-bootstrap": CaseBootstrapSkill,
    "figure-code-mapping": FigureCodeMappingSkill,
    "figure-input-resolution": InputResolutionSkill,
    "human-visual-review-handoff": HumanVisualReviewHandoffSkill,
}


def get_skill(name):
    cls = SKILLS.get(name)
    if cls is None:
        try:
            from .delivery_skills import DELIVERY_SKILLS
            from .foundation_skills import FOUNDATION_SKILLS
        except Exception:
            DELIVERY_SKILLS = {}
            FOUNDATION_SKILLS = {}
        cls = DELIVERY_SKILLS.get(name) or FOUNDATION_SKILLS.get(name)
        if cls is None:
            raise KeyError("unknown skill: %s" % name)
    return cls()


from .author_baseline_runner import AuthorBaselineRunnerSkill  # noqa: E402
SKILLS["author-baseline-runner"] = AuthorBaselineRunnerSkill
