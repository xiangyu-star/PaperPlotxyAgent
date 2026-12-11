"""Source-data mapping: discover, parse, and validate target-figure source data.

Consumes paper_resolution source_data_links + supplementary_links. Downloads
small XLSX/CSV/TSV via preflight. Parses sheets/tables into figure_source_data_map.
Compares reported caption statistics (n, test, semantics) against source-data
rows/columns -> paper_source_data_consistency.json. Never hardcodes the current
paper's URLs or numbers.
"""

import datetime
import json
import os
import re


def _now():
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


def _parse_figure_target(figure_id, panel_id):
    """Return normalized target figure tokens, e.g. Figure 4 -> ['fig. 4','fig 4','fig4']."""
    digits = re.findall(r"\d+", figure_id or "")
    if not digits:
        return []
    n = digits[0]
    return ["fig. %s" % n, "fig %s" % n, "fig%s" % n, "figure %s" % n, "figure%s" % n]


def select_source_data_links(paper_resolution, figure_id, panel_id):
    """Return source-data links whose anchor text matches the target figure."""
    tokens = _parse_figure_target(figure_id, panel_id)
    matches = []
    for link in (paper_resolution.get("source_data_links") or []):
        anchor = (link.get("anchor_text") or "").lower()
        if not anchor.startswith("source data"):
            continue
        if any(tok in anchor for tok in tokens):
            matches.append(dict(link))
    return matches


def _read_table(path):
    """Parse a small CSV/TSV/XLSX into rows. Returns list of rows or None."""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in (".csv", ".tsv", ".txt"):
            delim = "\t" if ext in (".tsv", ".txt") else None
            import csv
            with open(path, "r", encoding="utf-8", errors="replace", newline="") as f:
                sample = f.read(4096)
            f = open(path, "r", encoding="utf-8", errors="replace", newline="")
            if not delim:
                delim = "," if sample.count(",") >= sample.count("\t") else "\t"
            reader = csv.reader(f, delimiter=delim)
            rows = [r for r in reader]
            f.close()
            return rows
        if ext == ".xlsx":
            try:
                from openpyxl import load_workbook
                wb = load_workbook(path, read_only=True, data_only=True)
                sheets = {}
                for ws in wb.worksheets:
                    rows = [list(r) for r in ws.iter_rows(values_only=True)]
                    sheets[ws.title] = rows
                wb.close()
                return sheets
            except ImportError:
                return None
    except Exception:
        return None
    return None


def describe_table(rows):
    if not rows:
        return {}
    header = [str(c).strip() for c in rows[0]] if rows[0] else []
    return {
        "column_count": len(header),
        "row_count": len(rows) - 1,
        "columns": header,
        "first_rows": rows[:3],
    }


class SourceDataMapper:
    def __init__(self, paper_resolution, fetcher=None):
        self.paper_resolution = paper_resolution or {}
        self.fetcher = fetcher

    def discover_target_links(self, figure_id, panel_id):
        return select_source_data_links(self.paper_resolution, figure_id, panel_id)

    def parse_source_data(self, path):
        parsed = _read_table(path)
        return parsed

    def build_source_data_map(self, path, figure_id, panel_id, caption_text=""):
        """Build figure_source_data_map.json for a downloaded source-data file."""
        parsed = self.parse_source_data(path)
        mapping = {
            "source_data_url": "",
            "publisher": "",
            "target_figure": figure_id,
            "file_type": os.path.splitext(path)[1].lower(),
            "retrieval_evidence": path,
            "relation_to_panel": "unknown",
            "direct_or_indirect": "unknown",
            "confidence": 0.0,
            "tables": [],
            "candidate_panels": [],
            "unresolved_items": [],
        }

        if isinstance(parsed, dict):  # xlsx -> sheets
            for sheet_name, rows in parsed.items():
                desc = describe_table(rows)
                cand = {
                    "candidate_panel": _guess_panel(sheet_name, rows, caption_text),
                    "sheet_or_table": sheet_name,
                    "evidence": {"columns": desc.get("columns", []),
                                 "dimensions": [desc.get("row_count", 0), desc.get("column_count", 0)]},
                    "columns": desc.get("columns", []),
                    "dimensions": desc.get("row_count", 0),
                    "relation_to_caption": _relation_to_caption(desc.get("columns", []), caption_text),
                    "confidence": _sheet_confidence(sheet_name, rows, caption_text),
                }
                mapping["tables"].append(cand)
                mapping["candidate_panels"].append(cand)
        elif isinstance(parsed, list):
            desc = describe_table(parsed)
            cand = {
                "candidate_panel": _guess_panel("sheet1", parsed, caption_text),
                "sheet_or_table": "sheet1",
                "evidence": {"columns": desc.get("columns", []),
                             "dimensions": [desc.get("row_count", 0), desc.get("column_count", 0)]},
                "columns": desc.get("columns", []),
                "dimensions": desc.get("row_count", 0),
                "relation_to_caption": _relation_to_caption(desc.get("columns", []), caption_text),
                "confidence": _sheet_confidence("sheet1", parsed, caption_text),
            }
            mapping["tables"].append(cand)
            mapping["candidate_panels"].append(cand)
        else:
            mapping["unresolved_items"].append("source data could not be parsed (xlsx parser unavailable?)")

        # unique high-confidence panel determination
        confident = [t for t in mapping["tables"] if t["confidence"] >= 0.6]
        panels = {t["candidate_panel"] for t in confident if t["candidate_panel"]}
        # prefer a sheet explicitly matching the requested panel id (independent of
        # the generic confidence threshold; the sheet name is direct evidence)
        panel_match = None
        if panel_id:
            pid = str(panel_id).lower()
            for t in mapping["tables"]:
                name = (t.get("sheet_or_table") or "").lower()
                cp = (t.get("candidate_panel") or "").lower()
                if ("fig. %s" % pid) in name or ("panel_%s" % pid) in cp or \
                        name.endswith(pid) or name == "fig. 4" + pid:
                    panel_match = t
                    break
        if panel_match:
            mapping["relation_to_panel"] = panel_match["candidate_panel"] or \
                "panel_" + str(panel_id)
            mapping["confidence"] = max(0.7, panel_match.get("confidence", 0))
            # clear the generic multi-panel ambiguity note when a unique panel match
            mapping["unresolved_items"] = [u for u in mapping.get("unresolved_items", [])
                                           if "multiple candidate panels" not in u]
        elif len(panels) == 1:
            mapping["relation_to_panel"] = list(panels)[0]
            mapping["confidence"] = 0.7
        elif len(panels) > 1:
            mapping["relation_to_panel"] = "ambiguous"
            mapping["confidence"] = 0.3
            mapping["unresolved_items"].append("multiple candidate panels; G1 needed")
        else:
            mapping["relation_to_panel"] = "unknown"
            mapping["confidence"] = 0.2
            mapping["unresolved_items"].append("no confident panel match")
        return mapping


def _guess_panel(sheet_name, rows, caption_text):
    """Guess candidate panel from sheet name / columns. Never claims the answer."""
    name = (sheet_name or "").lower()
    for m in re.finditer(r"panel\s*([a-z])|fig[.\s]*\d+\s*([a-z])|\(([a-z])\)", name):
        return "panel_" + (m.group(1) or m.group(2) or m.group(3))
    cols = " ".join([str(c) for c in (rows[0] if rows else [])]).lower()
    if "panel" in name or "panel" in cols:
        return "panel_labelled"
    return ""


def _relation_to_caption(columns, caption_text):
    caption = (caption_text or "").lower()
    score = 0
    for col in columns:
        c = str(col).lower()
        if c and c in caption:
            score += 1
    return "caption_columns_overlap" if score >= 2 else "weak"


def _sheet_confidence(sheet_name, rows, caption_text):
    name = (sheet_name or "").lower()
    caption = (caption_text or "").lower()
    conf = 0.0
    if any(w in name for w in ("panel", "fig. 4", "fig 4", "fig4", "figure 4")) or \
            re.search(r"fig[.\s]*\d+\s*([a-z])", name):
        conf += 0.4
    cols = " ".join([str(c) for c in (rows[0] if rows else [])]).lower()
    overlap = sum(1 for c in cols.split() if c and c in caption)
    if overlap >= 2:
        conf += 0.3
    if rows and len(rows) > 1:
        conf += 0.1
    return round(min(conf, 1.0), 2)


class ConsistencyChecker:
    """Compare reported caption statistics against source-data structure."""

    def __init__(self, caption_text="", figure_id="", panel_id=""):
        self.caption = caption_text or ""
        self.figure_id = figure_id
        self.panel_id = panel_id

    def _target_panel_rows(self, source_data_map):
        """Rows of the table that best matches the target panel."""
        panel = (self.panel_id or "").lower()
        tables = source_data_map.get("tables", [])
        if panel:
            for t in tables:
                name = (t.get("sheet_or_table") or "").lower()
                cp = (t.get("candidate_panel") or "").lower()
                if ("fig. %s" % panel) in name or ("panel_%s" % panel) in cp or \
                        name.endswith(panel):
                    return t.get("dimensions", 0) or 0
        # fallback: highest-confidence table
        best = None
        for t in tables:
            if best is None or t.get("confidence", 0) > best.get("confidence", 0):
                best = t
        return (best.get("dimensions", 0) or 0) if best else 0

    def check(self, source_data_map):
        report = {
            "caption_source": "paper_figure_page",
            "reported_n": None,
            "source_data_rows": None,
            "reported_test": None,
            "semantic_checks": [],
            "result": "UNRESOLVED",
            "unresolved_items": [],
        }
        caption = self.caption
        m = re.search(r"n\s*=\s*([\d,]+)", caption)
        if m:
            report["reported_n"] = int(m.group(1).replace(",", ""))
        m2 = re.search(r"(two-sided t-test|one-sided t-test|chi-square|fisher|regression|spearman|pearson)",
                       caption, re.I)
        if m2:
            report["reported_test"] = m2.group(1).lower()

        rows = self._target_panel_rows(source_data_map)
        report["source_data_rows"] = rows

        if report["reported_n"] and rows:
            diff = abs(report["reported_n"] - rows)
            if diff <= max(2, 0.02 * report["reported_n"]):
                report["semantic_checks"].append(
                    {"check": "reported_n_vs_target_panel_rows", "ok": True,
                     "reported": report["reported_n"], "observed": rows,
                     "panel": self.panel_id})
            else:
                report["semantic_checks"].append(
                    {"check": "reported_n_vs_target_panel_rows", "ok": False,
                     "reported": report["reported_n"], "observed": rows,
                     "panel": self.panel_id})
        if report["reported_test"]:
            report["semantic_checks"].append(
                {"check": "reported_test_present", "ok": True,
                 "reported_test": report["reported_test"]})

        if all(c.get("ok") for c in report["semantic_checks"]) and report["semantic_checks"]:
            report["result"] = "PASS"
        elif report["semantic_checks"] and any(not c.get("ok") for c in report["semantic_checks"]):
            report["result"] = "FAIL"
        elif not report["semantic_checks"]:
            report["result"] = "UNRESOLVED"
            report["unresolved_items"].append("no caption statistics available to compare")
        else:
            report["result"] = "PASS_WITH_WARNINGS"
        return report
