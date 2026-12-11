"""Per-input lifecycle resolution with multi-candidate verification.

Requirements (MUST FIX 2/3):
- each required input carries its own identified/obtained/verified lifecycle
- aggregate status is derived only from required inputs
- multiple candidates per input, ranked by composite signals (basename is only
  a discovery signal, NOT verification)
- ambiguity -> needs_human_clarification
- verifier registry: never mark VERIFIED when the verifier is unavailable
"""

import json
import os

from . import verifier_registry as vr
from .input_references import _resolve_relative

AUTHOR_INPUT_DIRS = ["source/author_code", "author_source", "sources", "source"]
PROCESSED_INPUT_DIRS = ["reconstruction/processed_input", "raw_data/processed_author_input",
                        "raw_data", "processed_input"]
EQUIVALENT_SOURCE_DIRS = ["equivalent_source", "reconstruction/recovery"]

OPTIONAL_KEYWORDS = ("optional", "not_required")


def _basename(path):
    return os.path.basename(path or "")


def _norm(path):
    return path.replace("\\", "/").lower() if path else ""


def _path_similarity(candidate_path, reference_path):
    """Similarity of candidate path to the code-referenced path."""
    cand = _norm(candidate_path)
    ref = _norm(reference_path)
    if not cand or not ref:
        return 0.0
    cand_base = _basename(cand)
    ref_base = _basename(ref)
    if cand_base and ref_base and cand_base == ref_base:
        return 1.0
    if ref_base and cand_base and (ref_base in cand_base or cand_base in ref_base):
        return 0.7
    # directory-path overlap
    cand_parts = cand.split("/")
    ref_parts = ref.split("/")
    overlap = 0
    for a, b in zip(cand_parts, ref_parts):
        if a == b:
            overlap += 1
        else:
            break
    if ref_parts:
        return min(0.6, overlap / len(ref_parts) * 0.6)
    return 0.0


def _discover_all(case_dir, reference_path, dirs):
    """Return ALL candidates for a reference path within dirs (not first match)."""
    base = _basename(reference_path or "")
    results = {}
    if not base:
        return []
    for d in dirs:
        root_dir = os.path.join(case_dir, d)
        if not os.path.isdir(root_dir):
            continue
        for root, _, files in os.walk(root_dir):
            for fn in files:
                if fn.lower() == base.lower():
                    full = os.path.normpath(os.path.join(root, fn))
                    results[os.path.realpath(full).lower()] = full
    return sorted(results.values())


def _discover_equivalent(case_dir, equivalent_source):
    if not equivalent_source:
        return []
    p = equivalent_source.get("path") or ""
    if not p:
        return []
    full = os.path.join(case_dir, p) if not os.path.isabs(p) else p
    return [full] if os.path.isfile(full) else []


def _discover_known(case_dir, known_sources):
    return [{"path": s.get("url", ""), "source_type": "public_source",
             "role": s.get("role", "figure_ready"), "identified_only": True}
            for s in (known_sources or [])]


def _rank_candidate(candidate_path, reference, provenance_rank):
    """Composite ranking signals. basename is only one signal."""
    base = _basename(candidate_path)
    ref_base = _basename((reference or {}).get("path") or "")
    signals = {
        "code_reference_match": 1.0 if (base and ref_base and base.lower() == ref_base.lower()) else 0.0,
        "basename_match": 1.0 if (base and ref_base and base.lower() == ref_base.lower()) else 0.0,
        "path_similarity": _path_similarity(candidate_path, (reference or {}).get("path", "")),
        "provenance_match": provenance_rank,
        "basename_verified": False,
        "note": "basename match is a discovery signal, not verification",
    }
    score = (signals["code_reference_match"] * 0.4
             + signals["path_similarity"] * 0.3
             + signals["provenance_match"] * 0.3)
    signals["score"] = round(score, 4)
    return signals


def _structure_snapshot(candidate_path, reference):
    """Structural/schema verification evidence for a candidate."""
    required_columns = (reference or {}).get("required_columns") or []
    required_keys = (reference or {}).get("required_keys") or []
    required_obs = (reference or {}).get("required_obs_keys") or []
    required_var = (reference or {}).get("required_var_keys") or []
    expected_format = (reference or {}).get("format") or ""
    res = vr.REGISTRY.verify(
        candidate_path,
        expected_columns=required_columns,
        required_keys=required_keys,
        required_obs_keys=required_obs,
        required_var_keys=required_var,
        delimiter_hint=(reference or {}).get("delimiter"))
    return {
        "status": res.status,
        "verifier": res.verifier,
        "size_bytes": res.size_bytes,
        "sha256": res.sha256,
        "detail": res.detail,
        "expected_format": expected_format,
    }


class PerInputRecord:
    def __init__(self, reference, reference_id=None):
        self.reference = reference or {}
        self.reference_id = reference_id or self.reference.get("reference_id") or ""
        self.logical_name = self.reference.get("logical_name") or \
            os.path.splitext(_basename(self.reference.get("path") or ""))[0] or "unnamed"
        self.required_by = self.reference.get("downstream_consumer") or \
            self.reference.get("source_function") or "figure"
        self.required_or_optional = self.reference.get("required_or_optional") or "required"
        self.optional = bool(self.reference.get("optional")) or \
            any(k in (self.required_or_optional or "").lower() for k in OPTIONAL_KEYWORDS)
        self.candidate_sources = []
        self.selected_candidate = None
        self.identified_status = False
        self.identified_evidence = ""
        self.obtained_status = False
        self.obtained_evidence = ""
        self.verified_status = False
        self.verified_evidence = ""
        self.verifier = ""
        self.size = 0
        self.sha256 = ""
        self.classification = "APPROXIMATE_OR_UNRESOLVED"
        self.confidence = 0.0
        self.dependencies = self.reference.get("upstream_reference_ids") or []
        self.blockers = []
        self.unresolved_items = self.reference.get("unresolved_reason") and \
            [self.reference["unresolved_reason"]] or []
        self.ambiguous = False

    def to_dict(self):
        return {
            "logical_name": self.logical_name,
            "required_by": self.required_by,
            "input_reference_id": self.reference_id,
            "required_or_optional": self.required_or_optional,
            "optional": self.optional,
            "candidate_sources": self.candidate_sources,
            "selected_candidate": self.selected_candidate,
            "identified_status": self.identified_status,
            "identified_evidence": self.identified_evidence,
            "obtained_status": self.obtained_status,
            "obtained_evidence": self.obtained_evidence,
            "verified_status": self.verified_status,
            "verified_evidence": self.verified_evidence,
            "verifier": self.verifier,
            "size": self.size,
            "sha256": self.sha256,
            "classification": self.classification,
            "confidence": self.confidence,
            "dependencies": self.dependencies,
            "blockers": self.blockers,
            "unresolved_items": self.unresolved_items,
            "ambiguous": self.ambiguous,
        }


class InputResolutionCore:
    """Resolves all input references into per-input lifecycle records."""

    def __init__(self, case_dir, code_map=None):
        self.case_dir = case_dir
        self.code_map = code_map or {}
        self.records = []
        self.aggregate = {}
        self.ambiguities = []
        self.equivalence_assessments = []
        self._construction_for_ref = {}
        self._construction_index_cache = None

    def _references(self):
        refs = self.code_map.get("input_references") or []
        # backward compatibility: normalize legacy reference dicts
        normalized = []
        for i, r in enumerate(refs):
            item = dict(r or {})
            item.setdefault("reference_id", "ref_%03d" % (i + 1))
            item.setdefault("path", item.get("referenced_path_or_object", ""))
            item.setdefault("format", item.get("format", ""))
            item.setdefault("required_or_optional", "required")
            normalized.append(item)
        # If extractor produced UNRESOLVED-only refs, they remain UNRESOLVED (no guessing).
        return normalized

    def _construction_index(self):
        """Index deterministic construction scripts that produce a target file.

        Returns {target_rel_path: {"script": rel, "line": n, "constructor": key,
                                    "upstream_inputs": [rel_paths]}}
        """
        index = {}
        from .input_references import ScriptAnalysis, CONSTRUCTION_KEYS
        for root, _, files in os.walk(self.case_dir):
            for fn in files:
                if not fn.lower().endswith((".r", ".rmd", ".py", ".rnw", ".ipynb")):
                    continue
                p = os.path.join(root, fn)
                rel = os.path.relpath(p, self.case_dir)
                sa = ScriptAnalysis(p, "PYTHON" if fn.endswith((".py", ".ipynb")) else "R")
                sa.parse()
                for call in sa.construction_calls:
                    target = call["raw_arg"]
                    if not target:
                        continue
                    target = target.strip()
                    if len(target) >= 2 and target[0] in "\"'" and target[-1] == target[0]:
                        target = target[1:-1]
                    if not target:
                        continue
                    # upstream inputs = loader calls in the same script
                    upstream = []
                    for lc in sa.loader_calls:
                        resolved, _, _ = sa.resolve_arg(lc["raw_arg"])
                        if resolved:
                            upstream.append(_resolve_relative(resolved, rel))
                    entry = {
                        "script": rel,
                        "line": call["line"],
                        "constructor": call["constructor"],
                        "upstream_inputs": upstream,
                        "deterministic": True,
                    }
                    index[target.lower()] = entry
                    index[os.path.basename(target).lower()] = entry
        return index

    def _find_equivalent_via_construction(self, ref):
        """When a required input is missing but a deterministic construction
        script produces it, return an equivalent-source candidate."""
        path = (ref or {}).get("path") or ""
        if not path:
            return None
        index = getattr(self, "_construction_index_cache", None)
        if index is None:
            index = self._construction_index()
            self._construction_index_cache = index
        entry = index.get(path.lower())
        if entry is None:
            entry = index.get(os.path.basename(path).lower())
        if not entry:
            return None
        # replacement = the deterministic construction script itself as evidence,
        # candidate path = first upstream input if it exists on disk
        candidate = ""
        for up in entry["upstream_inputs"]:
            full = os.path.join(self.case_dir, up) if not os.path.isabs(up) else up
            if os.path.isfile(full):
                candidate = full
                break
        return {
            "candidate_path": candidate,
            "construction": entry,
        }

    def resolve(self):
        refs = self._references()
        for i, ref in enumerate(refs):
            rec = PerInputRecord(ref, reference_id=ref.get("reference_id", "ref_%03d" % (i + 1)))
            self._resolve_reference(rec, ref)
            self.records.append(rec)
        self.aggregate = self._derive_aggregate()
        return {
            "records": [r.to_dict() for r in self.records],
            "aggregate": self.aggregate,
            "ambiguities": self.ambiguities,
            "equivalence_assessments": self.equivalence_assessments,
        }

    def _resolve_reference(self, rec, ref):
        path = ref.get("path") or ""
        # gather candidates from author + processed dirs
        direct_candidates = _discover_all(self.case_dir, path, AUTHOR_INPUT_DIRS)
        processed_candidates = _discover_all(self.case_dir, path, PROCESSED_INPUT_DIRS)
        # an absolute existing path (e.g. publisher source data acquired into the
        # case workspace) is a direct author-supplied candidate, not a guess
        abs_direct = []
        if os.path.isabs(path) and os.path.isfile(path):
            abs_direct = [path]
        eq_source = ref.get("equivalent_source") or self.code_map.get("equivalent_source") or {}
        equivalent_candidates = _discover_equivalent(self.case_dir, eq_source)
        # construction-based equivalence discovery: a deterministic script
        # produces the missing target from upstream inputs
        construction = self._find_equivalent_via_construction(ref)
        if construction and not equivalent_candidates:
            cpath = construction.get("candidate_path")
            if cpath:
                equivalent_candidates.append(cpath)
                # decorate ref-level equivalent source for the assessment
                self._construction_for_ref = self._construction_for_ref or {}
                self._construction_for_ref[ref.get("reference_id", "")] = construction
        known = _discover_known(self.case_dir, ref.get("known_sources")
                                or self.code_map.get("known_sources"))

        all_candidates = []
        for c in direct_candidates:
            all_candidates.append({"path": c, "source_type": "author_repo_file",
                                   "provenance_rank": 0.9})
        for c in abs_direct:
            all_candidates.append({"path": c, "source_type": "author_processed_input",
                                   "provenance_rank": 0.95,
                                   "origin": "REAL_AUTHOR_SOURCE_DATA"})
        for c in processed_candidates:
            all_candidates.append({"path": c, "source_type": "author_processed_input",
                                   "provenance_rank": 0.85})
        for c in equivalent_candidates:
            all_candidates.append({"path": c, "source_type": "equivalent_source",
                                   "provenance_rank": 0.6})
        for k in known:
            all_candidates.append(k)

        # identify
        rec.identified_status = bool(all_candidates)
        rec.identified_evidence = "analysis/figure_code_map.json"
        if not rec.identified_status:
            rec.blockers.append({
                "reason": "no source candidate found for required input %s" % rec.logical_name,
                "evidence_needed": ["author repository", "processed input", "public source"]})
            return

        # rank local candidates (skip identified_only public sources)
        local = [c for c in all_candidates if c.get("path") and os.path.isfile(c.get("path", ""))]
        for c in local:
            signals = _rank_candidate(c["path"], ref, c["provenance_rank"])
            struct = _structure_snapshot(c["path"], ref)
            c["rank"] = signals
            c["structural_verification"] = struct
            c["basename"] = _basename(c["path"])
            c["size"] = struct["size_bytes"]
            c["sha256"] = struct["sha256"]
            c["relation_to_author_reference"] = _path_similarity(c["path"], path)
            c["verification_status"] = struct["status"]

        rec.candidate_sources = all_candidates

        # select among local candidates by composite score
        scored = [c for c in local if c.get("rank")]
        if not scored:
            # only identified_only public sources
            rec.obtained_status = False
            rec.classification = "APPROXIMATE_OR_UNRESOLVED"
            rec.unresolved_items.append("candidate is remote/public; obtain step required")
            rec.confidence = 0.3
            return

        scored.sort(key=lambda c: c["rank"]["score"], reverse=True)
        best_score = scored[0]["rank"]["score"]
        top = [c for c in scored if abs(c["rank"]["score"] - best_score) < 1e-6]

        # equivalent candidates are admitted through the formal A-I assessment,
        # not through structural first-match; if the best-ranked candidate is an
        # equivalent source, run the assessment regardless of raw verification.
        equivalent_top = [c for c in top if c.get("source_type") == "equivalent_source"]
        if equivalent_top:
            self._run_equivalence(rec, ref, equivalent_top[0], eq_source)
            return

        verified_top = [c for c in top if c.get("verification_status") == "VERIFIED"]

        if not verified_top:
            # none verified -> ambiguity / human clarification (do not pick first)
            rec.obtained_status = bool(top)
            rec.verified_status = False
            rec.classification = "APPROXIMATE_OR_UNRESOLVED"
            rec.ambiguous = True
            rec.confidence = 0.2
            rec.unresolved_items.append("no candidate passed verification (verifier may be "
                                        "unavailable or structure mismatch)")
            for c in top:
                if c.get("verification_status") != "VERIFIED":
                    rec.blockers.append({
                        "reason": "candidate not verified (%s)" % c.get("verification_status"),
                        "candidate": c["path"], "verifier": c.get("structural_verification", {}).get("verifier", "")})
            self.ambiguities.append({
                "logical_name": rec.logical_name,
                "reason": "no verified candidate",
                "candidates": [{"path": c["path"], "status": c.get("verification_status"),
                                "score": c.get("rank", {}).get("score")} for c in scored],
            })
            return

        if len(verified_top) > 1:
            # ambiguous: multiple verified candidates -> needs human clarification
            rec.obtained_status = True
            rec.verified_status = False
            rec.ambiguous = True
            rec.classification = "APPROXIMATE_OR_UNRESOLVED"
            rec.confidence = 0.3
            rec.unresolved_items.append("multiple verified candidates; cannot uniquely select")
            self.ambiguities.append({
                "logical_name": rec.logical_name,
                "reason": "multiple verified candidates with equal rank",
                "candidates": [{"path": c["path"], "score": c.get("rank", {}).get("score"),
                                "size": c.get("size"), "sha256": c.get("sha256")[:12]}
                               for c in verified_top],
            })
            return

        selected = verified_top[0]
        rec.selected_candidate = selected["path"]
        rec.obtained_status = True
        rec.obtained_evidence = os.path.relpath(selected["path"], self.case_dir) \
            if os.path.isfile(selected["path"]) else selected["path"]

        # direct/processed verification
        struct = selected["structural_verification"]
        rec.verifier = struct.get("verifier", "")
        rec.size = struct.get("size_bytes", 0)
        rec.sha256 = struct.get("sha256", "")
        if struct.get("status") == "VERIFIED":
            rec.verified_status = True
            role = ref.get("role") or ""
            rec.classification = "DIRECT_AUTHOR_PROCESSED_INPUT" if role in ("figure_ready", "") \
                else "DIRECT_AUTHOR_INPUT"
            rec.confidence = 0.9 if role in ("figure_ready", "") else 0.85
            rec.verified_evidence = os.path.relpath(selected["path"], self.case_dir)
        else:
            rec.verified_status = False
            rec.confidence = 0.3
            rec.unresolved_items.append("verification failed: %s" % struct.get("status"))
            rec.blockers.append({"reason": "verification failed",
                                 "verifier": rec.verifier,
                                 "detail": struct.get("detail", {})})
            rec.ambiguous = True

    def _run_equivalence(self, rec, ref, selected, eq_source):
        """Run the formal A-I equivalence admission for an equivalent candidate."""
        assessor = EquivalenceAssessmentForCore(self.case_dir)
        required_cols = ref.get("required_columns") or []
        eq_source_for_assessment = ref.get("equivalent_source") or eq_source
        construction = self._construction_for_ref.get(ref.get("reference_id", ""))
        if construction and not eq_source_for_assessment:
            eq_source_for_assessment = {
                "path": construction["construction"]["script"],
                "transform_evidence": [construction["construction"]["script"]],
                "deterministic": construction["construction"]["deterministic"],
                "produces": (ref or {}).get("path", ""),
            }
        assessment = assessor.run(ref, selected["path"], required_cols,
                                  eq_source=eq_source_for_assessment)
        self.equivalence_assessments.append(assessment)
        rec.verifier = selected.get("structural_verification", {}).get("verifier", "")
        rec.size = selected.get("size", 0)
        rec.sha256 = selected.get("sha256", "")
        rec.selected_candidate = selected["path"]
        rec.obtained_status = True
        rec.obtained_evidence = os.path.relpath(selected["path"], self.case_dir)
        if assessment["decision"] == "ACCEPT":
            rec.verified_status = True
            rec.classification = "EQUIVALENT_AUTHOR_PROCESSED_INPUT"
            rec.confidence = assessment["confidence"]
        else:
            rec.verified_status = False
            rec.ambiguous = True
            rec.classification = "EQUIVALENT_AUTHOR_PROCESSED_INPUT" \
                if assessment["decision"] == "HUMAN_REVIEW_REQUIRED" else "APPROXIMATE_OR_UNRESOLVED"
            rec.confidence = 0.3
            rec.unresolved_items.append("equivalence assessment decision=%s"
                                        % assessment["decision"])
            rec.blockers.append({"reason": "equivalence requires human review",
                                 "decision": assessment["decision"],
                                 "assessment_path": assessment.get("report_path", "")})
            self.ambiguities.append({
                "logical_name": rec.logical_name,
                "reason": "equivalent input requires human review",
                "decision": assessment["decision"],
            })

    def _derive_aggregate(self):
        required = [r for r in self.records if not r.optional]
        optional = [r for r in self.records if r.optional]
        if not self.records:
            # no references at all -> nothing identified/obtained/verified
            return {
                "required_input_count": 0,
                "optional_input_count": 0,
                "all_required_identified": False,
                "all_required_obtained": False,
                "all_required_verified": False,
                "identified_status": False,
                "obtained_status": False,
                "verified_status": False,
                "ambiguities": [],
                "note": "no input references; nothing to resolve",
            }
        identified = all(r.identified_status for r in required) if required else True
        obtained = all(r.obtained_status for r in required) if required else True
        verified = all(r.verified_status for r in required) if required else True
        return {
            "required_input_count": len(required),
            "optional_input_count": len(optional),
            "all_required_identified": identified,
            "all_required_obtained": obtained,
            "all_required_verified": verified,
            "identified_status": identified,
            "obtained_status": obtained,
            "verified_status": verified,
            "ambiguities": [r.logical_name for r in self.records if r.ambiguous],
        }


class EquivalenceAssessmentForCore:
    def __init__(self, case_dir):
        self.case_dir = case_dir

    def run(self, ref, repl_path, required_cols, eq_source=None):
        from .equivalence import EquivalenceAssessment
        target = {"path": ref.get("path", ""),
                  "logical_name": ref.get("logical_name", ""),
                  "required_columns": required_cols}
        eq_source = eq_source or ref.get("equivalent_source") or {}
        ev = eq_source.get("transform_evidence") or eq_source.get("conversion") or ""
        if isinstance(ev, str):
            ev = [ev] if ev else []
        elif not isinstance(ev, list):
            ev = []
        replacement = {"path": os.path.relpath(repl_path, self.case_dir),
                       "transform_evidence": ev}
        assessment = EquivalenceAssessment(self.case_dir).assess(
            target_author_input=target,
            replacement_source=replacement,
            required_columns=required_cols,
            deterministic_transform=True,
            semantic_key_fields=required_cols or None,
        )
        out_path = os.path.join(self.case_dir, "analysis", "equivalence_assessment.json")
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(assessment, f, ensure_ascii=False, indent=2)
        assessment["report_path"] = os.path.relpath(out_path, self.case_dir)
        return assessment
