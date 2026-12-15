"""Identify a supported signed membership schema from consistent tables in one case.

Neither the name of the paper nor the filename of a table is a signal.
Integer codes other than explicit signs require an independent pattern key.
Only aggregate diagnostics leave this module.
"""
from collections import Counter
from pathlib import Path
import re

from tools.layer_evidence import _tables
from tools.radial_attachment import grid_attachment


_ID = {"item", "gene_symbol", "symbol", "feature", "member", "item_id", "gene"}
_SOURCE = {"dataset", "source", "contrast", "comparison", "set"}
_PATTERN = {"pattern_code", "pattern_id", "combination_id", "group_id", "signature_id"}
_COUNT = {"n_overlap", "n_members", "n_items", "count", "size"}
_SIGN = {"up": 1, "down": -1, "na": 0, "positive": 1, "negative": -1, "absent": 0}
_DIRECT = {"-1": -1, "0": 0, "1": 1}


def _one(columns, possible):
    hits = [i for i, x in enumerate(columns) if x.casefold() in possible]
    return hits[0] if len(hits) == 1 else None


def _source_counts(fields, rows):
    if not 2 <= len(rows) <= 12:
        return {}
    indices = [_one(fields, options) for options in (_SOURCE, {"positive", "up"}, {"negative", "down"})]
    if None in indices:
        return {}
    totals = {}
    for row in rows:
        source, a, b = (row[i] for i in indices)
        if (not source or source in totals or not re.fullmatch(r"[0-9]{1,12}", a)
                or not re.fullmatch(r"[0-9]{1,12}", b)):
            return {}
        totals[source] = (int(a), int(b))
    return totals


def _pattern_key(fields, rows, name, n):
    indices = [_one(fields, options) for options in
               ({name.casefold()}, {"dir", "direction_pattern", "direction", "signature"}, _COUNT)]
    if None in indices or len(set(indices)) != 3:
        return {}
    groups = {}
    for row in rows:
        key, direction, count = (row[i] for i in indices)
        parts = direction.casefold().split("_")
        if (not key or key in groups or len(parts) != n or not all(p in _SIGN for p in parts)
                or not re.fullmatch(r"[1-9][0-9]{0,6}", count)):
            return {}
        groups[key] = (tuple(_SIGN[p] for p in parts), int(count))
    return groups


def _directions(fields, records, sources, tables):
    item = _one(fields, _ID)
    group = _one(fields, _PATTERN)
    if item is None or not 12 <= len(records) <= 5000:
        return None
    indices = [i for i, field in enumerate(fields) if field in sources]
    if len(indices) != len(sources) or item in indices or group in indices:
        return None
    keys = [fields[i] for i in indices]
    names = [r[item] for r in records]
    if (len(set(names)) != len(names) or any(not k or k.strip() != k or k.casefold() in {"na", "null"}
            or not any(ch.isalpha() for ch in k) for k in names)):
        return None
    raw = [tuple(row[i] for i in indices) for row in records]
    values = {v for row in raw for v in row}
    if not values <= {"0", "1", "2", "-1"} or not 2 <= len(values) <= 3:
        return None
    hints = {}
    if group is not None:
        counts = Counter(row[group] for row in records)
        valid = [mapping for _, cols, rows in tables
                 if (mapping := _pattern_key(cols, rows, fields[group], len(keys)))
                 and {k: v[1] for k, v in mapping.items()} == counts]
        if len(valid) != 1:
            return None
        hints = valid[0]
    if values <= _DIRECT.keys() and {"1", "-1"} <= values:
        mapping = _DIRECT
    elif hints:
        # Derive the codebook from every aligned pattern component. Do not
        # guess which code means absent, or rely on its numeric magnitude.
        mapping = {}
        for codes, row in zip(raw, records):
            for code, sign in zip(codes, hints[row[group]][0]):
                if mapping.setdefault(code, sign) != sign:
                    return None
        if len(set(mapping.values())) != len(mapping):
            return None
    else:
        return None
    signed = [tuple(mapping[v] for v in row) for row in raw]
    if hints and any(s != hints[row[group]][0] for s, row in zip(signed, records)):
        return None
    if hints and len(set(signed)) != len(hints):
        return None
    totals = [Counter(column) for column in zip(*signed)]
    if any(col[1] > sources[key][0] or col[-1] > sources[key][1] for key, col in zip(keys, totals)):
        return None
    if any(not any(row) for row in signed):
        return None
    side = [int(sum(row) <= 0) for row in signed]
    if set(side) != {0, 1}:
        return None
    return names, signed, {
        "input_items": len(records), "input_signed_links": sum(sum(map(abs, v)) for v in signed),
        "input_patterns": len(set(signed)), "sources": len(keys),
        "items_by_net_sign": [side.count(i) for i in (0, 1)],
        "directions_cross_checked": bool(hints),
        "observed_degrees": sorted({sum(map(abs, v)) for v in signed}),
        "whole_source_counts": [sum(t) for t in zip(*sources.values())],
        "unlinked_counts": [sum(sources[k][i]-c[sgn] for k,c in zip(keys,totals))
                            for i,sgn in enumerate((1,-1))],
    }


def signed_input(folder: Path, labels=None, *, rays=None, preview=None) -> dict:
    """Abstain on multiple candidate tables or ambiguous directional coding."""
    try:
        tables = list(_tables(folder, display_columns=True))
        counts = [v for _, fields, rows in tables if (v := _source_counts(fields, rows))]
        if len(counts) != 1:
            return {}
        candidates = [result for _, fields, rows in tables
                      if (result := _directions(fields, rows, counts[0], tables))]
        if len(candidates) != 1:
            return {}
        names, signs, diagnostics = candidates[0]
        if labels is not None:
            identifiers = {k.replace("\u2212", "-") for k in names}
            if len(identifiers) != len(names):
                return {}
            printed = {k.strip().replace("\u2212", "-") for k in labels}
            diagnostics.update(names_matched_in_pdf=len(identifiers & printed),
                               link_coordinates_checked=False)
            if rays and identifiers <= printed:
                if placement := grid_attachment(preview, rays, names, signs):
                    diagnostics["conditional_grid_alignment"] = placement
        return diagnostics
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, IndexError):
        return {}
