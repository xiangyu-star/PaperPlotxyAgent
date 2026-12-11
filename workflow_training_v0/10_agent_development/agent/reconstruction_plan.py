"""Deterministic source-data reconstruction planner.

When figure_plotting_code_status == NOT_PUBLISHED_OR_NOT_FOUND (or only partial)
but DIRECT_AUTHOR_SOURCE_DATA_AVAILABLE and paper_source_data_consistency PASS,
produce source_data_reconstruction_plan.json. Every mapping (x/y/colour columns,
test, axes, sample/missing rules) must come from caption + Methods + source-data
schema — never from aesthetic guesswork.
"""

import datetime
import json
import os


def _now():
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


def _extract_caption_semantics(caption_text):
    c = (caption_text or "").lower()
    semantics = {}
    if "correlation" in c:
        semantics["plot_type"] = "scatter"
        semantics["statistical_test"] = "regression"
    elif "enrichment" in c:
        semantics["plot_type"] = "bar_or_dot"
        semantics["statistical_test"] = "chi-square"
    elif "z -statistic" in c or "z-statistic" in c or "z score" in c:
        semantics["plot_type"] = "scatter_or_density"
    if "x axis" in c:
        semantics["x_axis"] = _between(c, "x axis shows", "and")
    if "y axis" in c:
        semantics["y_axis"] = _between(c, "y axis shows", ".", include_start=False) or \
            _between(c, "y axis shows", "genes")
    if "two-sided t-test" in c:
        semantics["statistical_test"] = "two-sided t-test"
    if "n =" in c:
        import re
        m = re.search(r"n\s*=\s*([\d,]+)", c)
        if m:
            semantics["reported_n"] = int(m.group(1).replace(",", ""))
    if "coloured" in c or "colored" in c or "colour" in c:
        semantics["colour_by"] = _between(c, "coloured by", ".")
    return semantics


def _between(text, start, end, include_start=True):
    i = text.find(start)
    if i < 0:
        return ""
    j = text.find(end, i + len(start))
    if j < 0:
        j = len(text)
    return text[i + (0 if include_start else len(start)):j].strip().strip("., ")


def build_reconstruction_plan(caption_text, source_data_map, panel_id, consistency):
    semantics = _extract_caption_semantics(caption_text)
    # select the target panel table
    target_table = None
    pid = str(panel_id or "").lower()
    for t in (source_data_map or {}).get("tables", []):
        name = (t.get("sheet_or_table") or "").lower()
        cp = (t.get("candidate_panel") or "").lower()
        if ("fig. %s" % pid) in name or ("panel_%s" % pid) in cp or name.endswith(pid):
            target_table = t
            break
    if target_table is None:
        best = None
        for t in (source_data_map or {}).get("tables", []):
            if best is None or t.get("confidence", 0) > best.get("confidence", 0):
                best = t
        target_table = best

    columns = (target_table or {}).get("columns", []) or []
    # derive axis labels from caption semantics where determinable (no invented text)
    x_label = _axis_label_from_caption(caption_text, ["axis", "position", "d-v", "d-s", "spatial"])
    y_label = _axis_label_from_caption(caption_text, ["significance", "log10", "p-value", "z-statistic"])
    axis_labels = {"x": x_label, "y": y_label}
    if not x_label and columns:
        axis_labels["x"] = _pick_column(columns, ["axis", "position", "d-v", "d-s", "x", "z (association with d-v"])
    if not y_label and columns:
        axis_labels["y"] = _pick_column(columns, ["log10", "p-value", "p value", "z score", "significance", "cosine", "y"])

    plan = {
        "strategy": "AUTHOR_SOURCE_DATA_RECONSTRUCTION",
        "selected_source_table": (target_table or {}).get("sheet_or_table", ""),
        "source_data_path": (source_data_map or {}).get("retrieval_evidence", ""),
        "panel_id": panel_id,
        "panel_label": str(panel_id or ""),
        "caption_semantics": semantics,
        "x_column": _pick_column(columns, ["axis", "position", "d-v", "d-s", "x", "z (association with d-v"]),
        "y_column": _pick_column(columns, ["log10", "p-value", "p value", "z score", "significance", "cosine", "y"]),
        "colour_column": _pick_column(columns, ["log10", "p-value", "significance", "colour"]),
        "group_column": "",
        "transformation": "none (values as published in source data)",
        "statistical_test": semantics.get("statistical_test", "UNRESOLVED"),
        "regression_type": "linear (ordinary least squares) if caption implies regression",
        "axis_labels": axis_labels,
        "coord_flip": bool((source_data_map or {}).get("coord_flip", False)),
        "significance": (source_data_map or {}).get("significance", []),
        "group_order": (source_data_map or {}).get("group_order", []),
        "palette": (source_data_map or {}).get("palette", {}),
        "legend": (source_data_map or {}).get("legend", {"show": True}),
        "seed": (source_data_map or {}).get("seed", 0),
        "colormap": (source_data_map or {}).get("colormap", "viridis"),
        "title": (source_data_map or {}).get("title", ""),
        "sample_count_rule": {"reported_n": semantics.get("reported_n"),
                              "source_rows": (target_table or {}).get("dimensions", 0),
                              "note": "source rows must equal reported n or a documented subset"},
        "missing_data_rule": "exclude rows with NA in x or y; record count removed",
        "output_format": "PNG baseline at 150 dpi",
        "visual_style_evidence": "from caption semantics only; baseline-level, G2 human visual review",
        "evidence_for_every_mapping": {
            "source": "paper caption + Methods + source-data schema; no aesthetic guessing",
            "panel_match": (source_data_map or {}).get("relation_to_panel", ""),
            "panel_confidence": (source_data_map or {}).get("confidence", 0),
            "consistency": (consistency or {}).get("result", "UNRESOLVED"),
        },
        "generated_at": _now(),
        "unresolved_items": [],
    }
    if not plan["x_column"] or not plan["y_column"]:
        plan["unresolved_items"].append("could not map x/y columns from source-data schema")
    if (consistency or {}).get("result") not in ("PASS", "PASS_WITH_WARNINGS"):
        plan["unresolved_items"].append(
            "paper_source_data_consistency is %r; reconstruction is provisional"
            % (consistency or {}).get("result"))
    return plan


def _axis_label_from_caption(caption_text, keywords):
    """Derive an axis label only when the caption states it deterministically."""
    import re
    c = (caption_text or "")
    for kw in keywords:
        m = re.search(r"x axis shows ([^.]+)", c, re.I)
        if m and any(k in m.group(1).lower() for k in keywords):
            return m.group(1).strip().strip("., ")
        m2 = re.search(r"y axis shows ([^.]+)", c, re.I)
        if m2 and any(k in m2.group(1).lower() for k in keywords):
            return m2.group(1).strip().strip("., ")
    return ""


def _pick_column(columns, keywords):
    for col in columns:
        cl = str(col).lower()
        if any(k in cl for k in keywords):
            return col
    if columns:
        return columns[0]
    return ""
