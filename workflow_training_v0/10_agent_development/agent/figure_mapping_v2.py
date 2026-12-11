"""Figure mapping V2: multi-evidence, source-aware mapping engine.

Levels:
  L1 direct figure evidence (figure/panel/DOI tokens in filenames+content)
  L2 caption-semantic mapping (semantic concepts across repo symbols/docs)
  L3 method-chain mapping (paper concept -> method -> repo impl -> output)
  L4 data-product mapping (source data / processed results)

Outputs figure_code_map.json with figure_plotting_code_status,
method_code_status, source_data_status, reproduction_strategy,
exact_author_figure_code, mapping_level, confidence.
"""

import datetime
import json
import os
import re


FIGURE_PLOT_CODE_STATUSES = [
    "EXACT_AUTHOR_FIGURE_CODE",
    "PARTIAL_AUTHOR_FIGURE_CODE",
    "NOT_PUBLISHED_OR_NOT_FOUND",
    "UNRESOLVED",
]

METHOD_CODE_STATUSES = ["EXACT", "PARTIAL", "NOT_PUBLISHED_OR_NOT_FOUND", "UNRESOLVED"]
SOURCE_DATA_STATUSES = [
    "DIRECT_AUTHOR_SOURCE_DATA_AVAILABLE",
    "INDIRECT_OR_PROCESSED_RESULT",
    "NOT_AVAILABLE",
    "UNRESOLVED",
]

STRATEGIES = [
    "AUTHOR_FIGURE_CODE",
    "AUTHOR_METHOD_CODE_PLUS_SOURCE_DATA",
    "AUTHOR_SOURCE_DATA_RECONSTRUCTION",
    "AUTHOR_PROCESSED_RESULT_RECONSTRUCTION",
    "HUMAN_MAPPING_REQUIRED",
]

_CAPTION_CONCEPTS = {
    "correlation": ["correlat", "r =", "spearman", "pearson", "corrcoef"],
    "scatter": ["scatter", "x axis", "y axis", "each point", "colour"],
    "significance": ["significan", "p value", "p-value", "fdr", "-log10", "q value"],
    "spatial": ["spatial", "axis", "coordinate", "d-v axis", "d-s axis", "position"],
    "regression": ["regression", "linear", "fit", "r2", "r²", "black line"],
    "enrichment": ["enrichment", "go term", "pathway", "gene ontology"],
    "expression": ["expression", "gene expression", "cosine similarity"],
    "cell_type": ["cell", "glu-neuron", "neuron", "myeloid", "astrocyte"],
}


def _read(path, max_bytes=100000):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read(max_bytes)
    except OSError:
        return ""


def _extract_caption_concepts(caption_text):
    concepts = {}
    c = (caption_text or "").lower()
    for concept, signals in _CAPTION_CONCEPTS.items():
        if any(sig in c for sig in signals):
            concepts[concept] = True
    return concepts


def _search_repo_for_concepts(repo_root, concepts, figure_tokens):
    findings = []
    for root, dirs, files in os.walk(repo_root):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", ".venv", "venv",
                                                "node_modules")]
        for fn in files:
            if fn.startswith(".") or fn.endswith(".pyc") or fn in (".gitindex", ".gitignore"):
                continue
            rel = os.path.relpath(os.path.join(root, fn), repo_root)
            if ".git" in rel.replace("\\", "/").split("/"):
                continue
            low = fn.lower()
            if any(tok in low for tok in figure_tokens):
                findings.append({"kind": "figure_token", "file": rel})
            text = _read(os.path.join(root, fn))
            low_text = text.lower()
            hit_concepts = [c for c, on in concepts.items() if on and
                            any(sig in low_text for sig in _CAPTION_CONCEPTS[c])]
            if hit_concepts:
                findings.append({"kind": "caption_semantic", "file": rel,
                                 "concepts": hit_concepts})
            if any(tok in low_text for tok in figure_tokens):
                findings.append({"kind": "figure_token_content", "file": rel})
    return findings


class FigureMappingV2:
    def __init__(self, repo_root, paper_resolution=None, figure_id="", panel_id="",
                 caption_text="", source_data_map=None, source_data_path=None,
                 consistency=None):
        self.repo_root = repo_root
        self.paper = paper_resolution or {}
        self.figure_id = figure_id
        self.panel_id = panel_id
        self.caption = caption_text
        self.source_data_map = source_data_map or {}
        self.source_data_path = source_data_path
        self.consistency = consistency or {}

    def run(self):
        from .repository_role import RepositoryRoleAssessment
        role = RepositoryRoleAssessment(self.repo_root).assess()
        figure_tokens = _extract_figure_tokens(self.figure_id)
        findings = _search_repo_for_concepts(self.repo_root,
                                             _extract_caption_concepts(self.caption),
                                             figure_tokens)

        # direct figure code (L1): exact author plotting script
        exact_scripts = [f["file"] for f in findings if f["kind"] == "figure_token"]
        semantic_files = [f["file"] for f in findings if f["kind"] == "caption_semantic"]

        figure_plotting_status = "NOT_PUBLISHED_OR_NOT_FOUND"
        method_code_status = "NOT_PUBLISHED_OR_NOT_FOUND"
        if role["role"] in ("METHOD_IMPLEMENTATION_REPOSITORY", "MIXED_REPOSITORY"):
            method_code_status = "EXACT" if role["evidence"]["method_module_count"] > 0 else "PARTIAL"

        if exact_scripts:
            figure_plotting_status = "EXACT_AUTHOR_FIGURE_CODE"
        elif semantic_files:
            figure_plotting_status = "PARTIAL_AUTHOR_FIGURE_CODE"

        source_data_status = "NOT_AVAILABLE"
        source_data_available = False
        if self.source_data_map.get("tables"):
            source_data_available = True
            source_data_status = "DIRECT_AUTHOR_SOURCE_DATA_AVAILABLE" \
                if self.source_data_map.get("confidence", 0) >= 0.5 \
                else "INDIRECT_OR_PROCESSED_RESULT"

        exact_figure_code = figure_plotting_status == "EXACT_AUTHOR_FIGURE_CODE"

        # reproduction strategy selection
        strategy = self._select_strategy(
            exact_figure_code, figure_plotting_status, method_code_status,
            source_data_available, self.consistency.get("result"),
            source_data_status)

        mapping_level = self._mapping_level(
            exact_figure_code, figure_plotting_status, strategy,
            source_data_available, self.consistency.get("result"))

        return {
            "strategy_version": "SEMANTIC_SOURCE_AWARE_MAPPING_V2",
            "figure_id": self.figure_id,
            "panel_id": self.panel_id,
            "repository_role": role["role"],
            "repository_role_confidence": role["confidence"],
            "figure_plotting_code_status": figure_plotting_status,
            "method_code_status": method_code_status,
            "source_data_status": source_data_status,
            "exact_author_figure_code": exact_figure_code,
            "reproduction_strategy": strategy,
            "mapping_level": mapping_level,
            "confidence": self._confidence(strategy, exact_figure_code, source_data_available),
            "caption_concepts": _extract_caption_concepts(self.caption),
            "input_references": self._input_references_from_source_data(),
            "evidence": {
                "figure_token_scripts": exact_scripts[:20],
                "caption_semantic_files": semantic_files[:20],
                "source_data_tables": len(self.source_data_map.get("tables", [])),
                "source_data_panel": self.source_data_map.get("relation_to_panel", ""),
                "source_data_consistency": self.consistency.get("result", "UNRESOLVED"),
                "repository_role": role["role"],
            },
            "source_data": {
                "path": self.source_data_path,
                "map": self.source_data_map,
                "consistency": self.consistency,
            },
            "unresolved_items": [],
        }

    def _input_references_from_source_data(self):
        """Expose the publisher source data as an input reference when available."""
        if not self.source_data_path:
            return []
        table = None
        pid = str(self.panel_id or "").lower()
        for t in (self.source_data_map or {}).get("tables", []):
            name = (t.get("sheet_or_table") or "").lower()
            cp = (t.get("candidate_panel") or "").lower()
            if ("fig. %s" % pid) in name or ("panel_%s" % pid) in cp or name.endswith(pid):
                table = t
                break
        if table is None and (self.source_data_map or {}).get("tables"):
            table = (self.source_data_map or {})["tables"][0]
        base = os.path.basename(self.source_data_path)
        ref = {
            "reference_id": "source_data_" + str(self.panel_id or "fig"),
            "logical_name": "source_data_%s" % str(self.panel_id or "fig"),
            "source_script": "",
            "source_function": "",
            "source_line": 0,
            "access_expression": "publisher source data",
            "referenced_path_or_object": self.source_data_path,
            "reference_type": "FILE_PATH",
            "required_or_optional": "required",
            "construction_function": "publisher_source_data",
            "upstream_reference_ids": [],
            "downstream_consumer": "figure_%s%s" % (self.figure_id, self.panel_id or ""),
            "evidence_path": "mapping_attempts",
            "confidence": (table or {}).get("confidence", 0.5),
            "unresolved_reason": "",
            "path": self.source_data_path,
            "role": "figure_ready",
            "format": os.path.splitext(base)[1].lstrip(".").lower(),
            "required_columns": (table or {}).get("columns", []) or [],
            "origin": "REAL_AUTHOR_SOURCE_DATA",
        }
        return [ref]

    def _select_strategy(self, exact_figure_code, fig_status, method_status,
                         source_data_available, consistency, source_data_status):
        if exact_figure_code:
            return "AUTHOR_FIGURE_CODE"
        if method_status in ("EXACT", "PARTIAL") and source_data_available:
            if consistency in ("PASS", "PASS_WITH_WARNINGS"):
                return "AUTHOR_METHOD_CODE_PLUS_SOURCE_DATA"
        if source_data_available and source_data_status == "DIRECT_AUTHOR_SOURCE_DATA_AVAILABLE":
            if consistency in ("PASS", "PASS_WITH_WARNINGS"):
                return "AUTHOR_SOURCE_DATA_RECONSTRUCTION"
        if source_data_available and consistency == "PASS":
            return "AUTHOR_PROCESSED_RESULT_RECONSTRUCTION"
        return "HUMAN_MAPPING_REQUIRED"

    def _mapping_level(self, exact_figure_code, fig_status, strategy, sd_avail, consistency):
        if exact_figure_code:
            return "A"
        if strategy in ("AUTHOR_METHOD_CODE_PLUS_SOURCE_DATA",
                        "AUTHOR_SOURCE_DATA_RECONSTRUCTION"):
            return "B" if sd_avail else "C"
        if strategy == "AUTHOR_PROCESSED_RESULT_RECONSTRUCTION":
            return "B"
        return "C"

    def _confidence(self, strategy, exact_figure_code, sd_avail):
        if exact_figure_code:
            return 0.9
        if strategy == "AUTHOR_SOURCE_DATA_RECONSTRUCTION":
            return 0.7 if sd_avail else 0.4
        if strategy == "AUTHOR_METHOD_CODE_PLUS_SOURCE_DATA":
            return 0.7
        if strategy == "AUTHOR_PROCESSED_RESULT_RECONSTRUCTION":
            return 0.6
        return 0.3


def _extract_figure_tokens(figure_id):
    digits = re.findall(r"\d+", figure_id or "")
    if not digits:
        return []
    n = digits[0]
    return ["fig%s" % n, "fig_%s" % n, "figure%s" % n, "figure_%s" % n,
            "fig. %s" % n, "figure %s" % n, "fig%s" % n]
