"""Look for a disconnected statistical table in a single task. Diagnostics only."""
from __future__ import annotations

import csv
import io
import math
from pathlib import Path
import re

# Restrict this check to small tabular artifacts. Do not recurse into downloaded
# repositories, archives, history, prior packages, or table cells as paths.
_FOLDERS = {"prepared", "derived", "processed", "tables", "analysis", "results", "statistics"}
_NAME = re.compile(r"[A-Za-z0-9_][-A-Za-z0-9_.]{0,95}")
_DISPLAY_COLUMN = re.compile(r"[A-Za-z0-9_][-A-Za-z0-9_. +()]{0,95}")
_STATUS = re.compile(r"(?:status|(?:annotation|statistic|test|interval|estimate|label|mark)_status)", re.I)
_VISIBLE = re.compile(r"(?:(?:label|mark|text|item)_)?(?:visible|displayed|drawn|plotted|shown)", re.I)
_SUPPRESSED = re.compile(r"(?:^|[_ -])(?:crowd(?:ed|ing)?|overlap(?:ping)?|clip(?:ped|ping)?|collision|out_of_bounds)(?:$|[_ -])", re.I)
_MISSING = re.compile(r"(?:^|[_ -])(?:unavailable|omitted|missing|unknown|not[_ -](?:computed|available|shown|tested))$", re.I)
_STAT = re.compile(r"(?:p(?:(?:[._][a-z0-9]+){1,5}|adj|val(?:ue)?)?|q(?:_?value)?|fdr|"
                   r"(?:conf|ci)[._](?:low|lower|high|upper)|(?:lower|upper)[._]ci|"
                   r"signif(?:icance)?|adjusted[._]p(?:[._]?value)?)", re.I)
_LIMIT = 1 << 20


def _tables(base: Path, *, derived: bool = False, display_columns: bool = False,
            row_limit: int = 8000):
    column = _DISPLAY_COLUMN if display_columns else _NAME
    folders = [base]
    remaining, visited = 8 * _LIMIT, 0
    if derived:
        folders.extend(base / name for name in sorted(_FOLDERS))
    for folder in folders:
        if folder.resolve() != folder or not folder.is_dir():
            continue
        for path in folder.iterdir():
            visited += 1
            if visited > 384:
                return
            if (not _NAME.fullmatch(path.name) or path.suffix.lower() not in {".tsv", ".csv"}
                    or path.resolve() != path or not path.is_file()):
                continue
            size = path.stat().st_size
            if not 0 < size <= min(_LIMIT, remaining) or path.stat().st_nlink != 1:
                continue
            remaining -= size
            try:
                with path.open("rb") as f:
                    content = f.read(size + 1)
                if len(content) != size or b"\0" in content:
                    continue
                reader = csv.reader(io.StringIO(content.decode("utf-8-sig"), newline=""),
                                    delimiter="\t" if path.suffix.lower() == ".tsv" else ",", strict=True)
                fields = next(reader, [])
                if (not 2 <= len(fields) <= 40 or len(set(fields)) != len(fields)
                        or not all(column.fullmatch(k) for k in fields)):
                    continue
                rows = []
                for row in reader:
                    if len(row) != len(fields) or len(rows) >= min(20000, row_limit):
                        break
                    rows.append(row)
                else:
                    if len(rows) >= 2:
                        yield path.relative_to(base).as_posix(), fields, rows
            except (csv.Error, UnicodeError):
                continue


def _numbers(rows, i):
    try:
        return all(math.isfinite(float(row[i])) for row in rows)
    except ValueError:
        return False


def _match(output, candidate):
    """Require an unambiguous, order-independent join and a second invariant."""
    name, keys, rows = output
    path, columns, records = candidate
    if len(rows) != len(records):
        return
    common = [k for k in keys if k in columns and not _STATUS.fullmatch(k)]
    if len(common) < 2:
        return
    extras = [k for i, k in enumerate(columns)
              if k not in keys and _STAT.fullmatch(k) and _numbers(records, i)]
    if not extras:
        return
    idx = [keys.index(k) for k in common]
    id_cols = [k for k, i in zip(common, idx) if not _numbers(rows, i)
               and all(row[i].strip() and row[i].upper() not in {"NA", "NULL"} for row in rows)
               and len({row[i] for row in rows}) == len(rows)]
    if not id_cols:
        return
    right = [columns.index(k) for k in common]
    if {tuple(row[i] for i in idx) for row in rows} != {tuple(row[i] for i in right) for row in records}:
        return
    return {"output": name, "candidate_in_work": path, "rows": len(rows),
            "matching_columns": common[:6], "additional_numeric_fields": extras[:6]}


def _suppression(table) -> dict:
    """Flag measured layout losses, never intentional subsets or status text alone."""
    name, fields, rows = table
    visible = [j for j, k in enumerate(fields) if _VISIBLE.fullmatch(k)]
    status = [j for j, k in enumerate(fields) if _STATUS.fullmatch(k)]
    if len(visible) != 1 or len(status) != 1:
        return {}
    flags = [row[visible[0]].strip().casefold() for row in rows]
    if set(flags) - {"true", "false", "1", "0"}:
        return {}
    hidden = [r for r, flag in zip(rows, flags) if flag in {"false", "0"}]
    lost = sum(bool(_SUPPRESSED.search(r[status[0]])) for r in hidden)
    if not lost:
        return {}
    return {"output": name, "rows": len(rows), "visible": len(rows) - len(hidden),
            "hidden_for_layout": lost, "other_hidden": len(hidden) - lost}


def layer_evidence(package: Path) -> dict:
    """Surface explicit layout loss or a missing layer with local, matching keys."""
    try:
        package = package.absolute()
        if package.name != "package" or package.resolve() != package:
            return {}
        pending, omitted = [], []
        for table in _tables(package / "example_output"):
            _, fields, rows = table
            if len(omitted) < 3 and (loss := _suppression(table)):
                omitted.append(loss)
            if len(pending) < 6 and any(_STATUS.fullmatch(k) and all(_MISSING.search(r[i]) for r in rows)
                                        for i, k in enumerate(fields)):
                pending.append(table)
        result = {"suppressed_for_layout": omitted} if omitted else {}
        if not pending:
            return result
        matches = []
        for candidate in _tables(package.parent / "_work", derived=True):
            for output in pending:
                hit = _match(output, candidate)
                if hit:
                    matches.append(hit)
            if len(matches) >= 3:
                break
        if matches:
            result.update({
                "unavailable_layer_candidates": matches[:3],
                "scope": ("An export reports a missing layer. These local tables share identifiers and values. "
                          "A match does not establish provenance or statistical validity. Verify the source, "
                          "population, method, precision and layer mapping. Never transplant unsupported results."),
            })
        return result
    except (OSError, RuntimeError, ValueError):
        pass  # Diagnostics must never replace a real execution result.
    return {}
