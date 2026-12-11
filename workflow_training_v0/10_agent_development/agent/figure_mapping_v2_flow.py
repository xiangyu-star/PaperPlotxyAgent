"""V2 figure mapping flow: source-data-aware mapping with attempt preservation.

Used by the REAL pipeline for the initial mapping and by the continuation path
when a human issues RETRY_MAPPING_AFTER_MAPPING_ENGINE_HOTFIX at G1.
"""

import json
import os


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def _read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _resolve_analysis_dir(case_dir):
    return os.path.join(case_dir, "analysis")


def _target_caption(paper_res, figure_id, panel_id):
    """Return caption text for the target figure from paper evidence if available."""
    # figure page may carry caption; here we surface any anchor text describing
    # the figure (not a hardcoded value).
    for c in (paper_res.get("data_source_candidates") or []):
        anchor = (c.get("anchor_text") or "").lower()
        fig = figure_id.lower()
        if anchor.startswith(("fig.", "figure")) and fig.replace(" ", "") in \
                anchor.replace(" ", ""):
            return c.get("anchor_text", "")
    return ""


def run_figure_mapping_v2(orch, spec, paper_res, repo_root, analysis_dir,
                          figure_id="", panel_id="", attempt_id="mapping_attempt_001",
                          caption_text=""):
    """Run V2 mapping. Returns dict with ok/gate/status/strategy/reason."""
    case_dir = orch.state.case_dir
    mapping_dir = os.path.join(case_dir, "mapping_attempts", attempt_id)
    os.makedirs(mapping_dir, exist_ok=True)

    # repository role
    from .repository_role import RepositoryRoleAssessment
    role = RepositoryRoleAssessment(repo_root).assess()
    _write_json(os.path.join(mapping_dir, "repository_role_assessment.json"), role)

    # source data discovery + acquisition (small files only)
    from .source_data_mapping import SourceDataMapper, ConsistencyChecker
    from .real_network import RealNetworkFetcher
    mapper = SourceDataMapper(paper_res, fetcher=RealNetworkFetcher())
    source_links = mapper.discover_target_links(figure_id, panel_id)
    source_data_path = ""
    source_data_map = {}
    consistency = {}

    if source_links:
        link = source_links[0]
        # preflight + small fetch
        dl = _acquire_small_source_data(link.get("url", ""), case_dir)
        if dl.get("ok"):
            source_data_path = dl["path"]
            source_data_map = mapper.build_source_data_map(
                source_data_path, figure_id, panel_id, caption_text)
            _write_json(os.path.join(mapping_dir, "figure_source_data_map.json"),
                        source_data_map)
            # consistency vs caption
            checker = ConsistencyChecker(caption_text=caption_text,
                                         figure_id=figure_id, panel_id=panel_id)
            consistency = checker.check(source_data_map)
            _write_json(os.path.join(mapping_dir, "paper_source_data_consistency.json"),
                        consistency)
        else:
            source_data_map = {"tables": [], "unresolved_items": [dl.get("error", "dl failed")],
                               "relation_to_panel": "unknown", "confidence": 0.0}
            _write_json(os.path.join(mapping_dir, "figure_source_data_map.json"),
                        source_data_map)

    # V2 mapping
    from .figure_mapping_v2 import FigureMappingV2
    mapper_v2 = FigureMappingV2(repo_root, paper_resolution=paper_res,
                                figure_id=figure_id, panel_id=panel_id,
                                caption_text=caption_text,
                                source_data_map=source_data_map,
                                source_data_path=source_data_path,
                                consistency=consistency)
    result = mapper_v2.run()
    result["source_data_links_found"] = [l.get("url", "") for l in source_links]
    _write_json(os.path.join(mapping_dir, "figure_code_map.json"), result)
    # canonical analysis/figure_code_map.json so downstream input-resolution works
    _write_json(os.path.join(analysis_dir, "figure_code_map.json"), result)

    # decision
    strategy = result.get("reproduction_strategy")
    if strategy == "HUMAN_MAPPING_REQUIRED":
        return {"ok": False, "gate": "G1", "status": "G1",
                "strategy": strategy,
                "reason": "mapping evidence insufficient; G1",
                "mapping": result, "mapping_dir": mapping_dir}
    if strategy in ("AUTHOR_FIGURE_CODE", "AUTHOR_METHOD_CODE_PLUS_SOURCE_DATA",
                    "AUTHOR_SOURCE_DATA_RECONSTRUCTION",
                    "AUTHOR_PROCESSED_RESULT_RECONSTRUCTION"):
        return {"ok": True, "gate": None, "status": "ok",
                "strategy": strategy, "mapping": result,
                "mapping_dir": mapping_dir,
                "source_data_path": source_data_path,
                "source_data_map": source_data_map,
                "consistency": consistency}
    return {"ok": False, "gate": "G1", "status": "G1",
            "strategy": "HUMAN_MAPPING_REQUIRED",
            "reason": "no valid reproduction strategy; G1",
            "mapping": result, "mapping_dir": mapping_dir}


def _acquire_small_source_data(url, case_dir):
    """Download a small source-data file (xlsx/csv/tsv) with preflight."""
    if not url or not url.startswith("http"):
        return {"ok": False, "error": "no http source-data url"}
    from .real_network import RealNetworkFetcher
    fetcher = RealNetworkFetcher()
    evidence_dir = os.path.join(case_dir, "discovery")
    res = fetcher.fetch(url, "source_data", evidence_dir=evidence_dir,
                        max_bytes=100 * 1024 * 1024)
    if not res.ok or not res.body:
        return {"ok": False, "error": res.error or "empty body"}
    # persist under analysis/source_data
    ext = os.path.splitext(url.split("?")[0])[1].lower()
    out_dir = os.path.join(case_dir, "analysis", "source_data")
    os.makedirs(out_dir, exist_ok=True)
    name = "source_data" + (ext or ".bin")
    path = os.path.join(out_dir, name)
    with open(path, "wb") as f:
        f.write(res.body)
    return {"ok": True, "path": path, "sha256": res.sha256,
            "content_type": res.content_type, "size": len(res.body)}


def continue_mapping_from_g1(orch, spec, paper_res, repo_root, analysis_dir,
                             figure_id="", panel_id="", caption_text=""):
    """Human action RETRY_MAPPING_AFTER_MAPPING_ENGINE_HOTFIX.

    Returns to code_mapping_in_progress legally and runs mapping_attempt_002,
    preserving mapping_attempt_001.
    """
    from .router import apply_transition
    # legal return from G1 to code_mapping_in_progress
    apply_transition(orch.state, "code_mapping_in_progress", human_confirmed=True)
    return run_figure_mapping_v2(orch, spec, paper_res, repo_root, analysis_dir,
                                 figure_id=figure_id, panel_id=panel_id,
                                 attempt_id="mapping_attempt_002",
                                 caption_text=caption_text)
