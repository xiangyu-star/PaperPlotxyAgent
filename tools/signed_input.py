"""Identify a supported signed membership schema from consistent tables in one case.

Neither the name of the paper nor the filename of a table is a signal.
Integer codes other than explicit signs require an independent pattern key.
Only aggregate diagnostics leave this module.
"""
from collections import Counter
import math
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
_VISIBILITY_COUNT = re.compile(r"(?:n_)?(?:shown|visible|displayed|shared)_(?:edges|links|items|members)", re.I)
_DISPLAY_COUNTS = {"overlap", "n_overlap", "n_visible", "displayed", "n_links", "shared_links",
                   "shared_gene_links", "shared_item_links", "visible_links"}


def _one(columns, possible):
    hits = [i for i, x in enumerate(columns) if x.casefold() in possible]
    return hits[0] if len(hits) == 1 else None


def _source_counts(fields, rows, *, selected=False):
    if not 2 <= len(rows) <= 12:
        return {}
    pair = ({"positive", "up"}, {"negative", "down"})
    if selected:
        if any(k.casefold() in pair[0] | pair[1] for k in fields):
            return {}
        pair = ({"selected_up"}, {"selected_down"})
    indices = [_one(fields, options) for options in (_SOURCE, *pair)]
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
    return _describe(names, signed, keys, sources, bool(hints))


def _describe(names, signed, keys, sources, corroborated):
    totals = [Counter(column) for column in zip(*signed)]
    if any(col[1] > sources[key][0] or col[-1] > sources[key][1] for key, col in zip(keys, totals)):
        return None
    if any(not any(row) for row in signed):
        return None
    side = [int(sum(row) <= 0) for row in signed]
    if set(side) != {0, 1}:
        return None
    return names, signed, keys, {
        "input_items": len(names), "input_signed_links": sum(sum(map(abs, v)) for v in signed),
        "input_patterns": len(set(signed)), "sources": len(keys),
        "items_by_net_sign": [side.count(i) for i in (0, 1)],
        "directions_cross_checked": corroborated,
        "observed_degrees": sorted({sum(map(abs, v)) for v in signed}),
        "whole_source_counts": [sum(t) for t in zip(*sources.values())],
        "unlinked_counts": [sum(sources[k][i] - c[sgn] for k, c in zip(keys, totals))
                            for i, sgn in enumerate((1, -1))],
    }


def _side(value):
    return {"up": 1, "down": -1, "positive": 1, "negative": -1, "1": 1, "+1": 1, "-1": -1}.get(
        value.casefold())


def _long_counts(fields, rows):
    """A full and a displayed count for each named source and direction."""
    if not 4 <= len(rows) <= 24:
        return None
    visible = {k.casefold() for k in fields if _VISIBILITY_COUNT.fullmatch(k)}
    idx = [_one(fields, part) for part in ({"sign", "direction"},
           {"total", "n_total", "selected", "selected_rows", "source_total"},
           _DISPLAY_COUNTS | visible)]
    if None in idx:
        return None
    ids = [j for j, key in enumerate(fields) if key.casefold() in _SOURCE]
    if len(ids) == 1:
        return _paired_counts([ids[0], *idx], rows)
    if len(ids) == 2:
        # A second ID may name an individual signed sector. It must
        # distinguish every direction, while the actual source column
        # must pair exactly once per sign. Never choose on column order.
        for primary, alias in (ids, ids[::-1]):
            labels = [r[alias] for r in rows]
            if (len(set(labels)) != len(labels) or any(not k or k != k.strip()
                    or k.casefold() in {"na", "null"} for k in labels)):
                continue
            value = _paired_counts([primary, *idx], rows)
            if value:
                binding = {(r[primary], _side(r[idx[0]])): r[alias] for r in rows}
                return (*value, (fields[primary].casefold(), fields[alias].casefold(), binding))


def _paired_counts(idx, rows):
    counts = {}
    for row in rows:
        key, raw, whole = (row[i] for i in idx[:3])
        visible = row[idx[3]] if len(idx) == 4 else None
        sign = _side(raw)
        if (not sign or not key or key.casefold() in {"na", "null"} or key != key.strip() or (key, sign) in counts
                or not re.fullmatch("[0-9]{1,12}", whole)
                or visible is not None and (not re.fullmatch("[0-9]{1,12}", visible)
                                            or int(visible) > int(whole))):
            return None
        counts[key, sign] = int(whole), int(visible) if visible is not None else None
    keys = list(dict.fromkeys(k for k, _ in counts))
    if 2 <= len(keys) <= 12 and len(counts) == 2 * len(keys):
        return keys, counts


def _long_edges(fields, rows, counts):
    """Require unique memberships and reconcile every source, including zero cells."""
    keys, totals = counts[:2]
    source_fields = _SOURCE
    binding, secondary = None, None
    if len(counts) == 3:
        primary, alias, binding = counts[2]
        secondary = _one(fields, {alias})
        if secondary is None or sum(k.casefold() in _SOURCE for k in fields) != 2:
            return None
        source_fields = {primary}
    idx = [_one(fields, part) for part in (_ID, source_fields, {"sign", "direction"})]
    if None in idx:
        return None
    degree = _one(fields, {"degree", "n_links", "n_sources"})
    widths = [_one(fields, {k + suffix for k in ends for suffix in ("_width", "_end_width")})
              for ends in (("source", "from"), ("item", "target", "to", "gene", "member"))]
    coded, observed = {}, Counter()
    for row in rows:
        name, source, raw = (row[i] for i in idx)
        sign = _side(raw)
        if ((source, sign) not in totals or (binding and row[secondary] != binding[source, sign])
                or not name or name != name.strip()
                or name.casefold() in {"na", "null"} or not any(c.isalpha() for c in name)):
            return None
        i = keys.index(source)
        vector = coded.setdefault(name, [0] * len(keys))
        if vector[i]:
            return None
        vector[i] = sign
        observed[source, sign] += 1
    if not 12 <= len(coded) <= 5000 or any(observed[k] != pair[1] for k, pair in totals.items()):
        return None
    whole = {k: (totals[k, 1][0], totals[k, -1][0]) for k in keys}
    values = [tuple(v) for v in coded.values()]
    result = _describe(list(coded), values, keys, whole, False)
    if not result:
        return None
    diagnostics = result[-1]
    diagnostics["matched_direction_counts"] = len(totals)
    if binding:
        diagnostics["directional_ids_cross_checked"] = len(rows)
    examples = {}
    for row in rows:
        n = sum(map(abs, coded[row[idx[0]]]))
        if degree is not None and row[degree] != str(n):
            return None
        present = [float(row[i]) for i in widths if i is not None]
        if not all(0 < v <= 1e100 for v in present):
            return None
        if len(present) != 2:
            continue
        a, b = present
        first = examples.setdefault(n, (a, b))
        if not (math.isclose(a, first[0], rel_tol=1e-8) and math.isclose(b, first[1], rel_tol=1e-8)):
            diagnostics["equal_total_item_width"] = False
    if examples and "equal_total_item_width" not in diagnostics:
        degree0, (a0, b0) = next(iter(examples.items()))
        total = degree0 * b0 / a0
        equal = (0 < total <= 1e7 and all(math.isclose(a, a0, rel_tol=1e-8)
                 and math.isclose(n * b / a, total, rel_tol=1e-8) for n, (a, b) in examples.items()))
        diagnostics["equal_total_item_width"] = equal
        if equal:
            diagnostics["input_item_weight"] = float(f"{total:.10g}")
            diagnostics["input_endpoint_examples"] = [
                {"degree": n, "source_width": a, "item_width": b} for n, (a, b) in sorted(examples.items())]
    return result


def _matrix_agreement(tables, items, sources, subset):
    """Check each identity and sign at fixed margins. None means no independent matrix."""
    matrices = [(cols, records, i) for _, cols, records in tables
                if (i := _one(cols, _ID)) is not None and sources <= set(cols)
                and cols[i] not in sources and len(records) == len(items)]
    if not matrices:
        return None
    if len(matrices) != 1:
        return False
    header, rows, idx = matrices[0]
    if items != {r[idx] for r in rows}:
        return False
    keys = [k for k in header if k in sources]
    for row in rows:
        for key in keys:
            value = row[header.index(key)]
            observed = 0 if value.casefold() in {"", "0", "na", "absent"} else _side(value)
            if observed != subset.get((row[idx], key), 0):
                return False
    return keys


def _pattern_agreement(tables, names, signs, keys):
    """Compare explicit direction vectors in ledger order, never infer an opaque code."""
    found = False
    expected = dict(zip(names, signs))
    for _, fields, rows in tables:
        item = _one(fields, _ID)
        pattern = _one(fields, {"pattern", "direction_pattern", "signature"})
        if item is None or pattern is None or len(rows) != len(names):
            continue
        parts = [row[pattern].casefold().split("_") for row in rows]
        if not any(len(v) == len(keys) and all(k in _SIGN for k in v) for v in parts):
            continue
        if found or {r[item] for r in rows} != expected.keys():
            return False
        for row, vector in zip(rows, parts):
            if tuple(_SIGN.get(k) for k in vector) != expected[row[item]]:
                return False
        found = True
    return True if found else None


def _sector_matrix(tables):
    """Reconcile a directed-sector ledger, two-ended links and a separate item matrix.

    Sector identifiers are opaque. Never split them on punctuation, infer a
    direction from a suffix or count an unused sector as a missing member.
    Require a single whole graph and compare all item/source/sign triples.
    """
    ledgers, links = [], []
    for _, fields, rows in tables:
        sector = [_one(fields, keys) for keys in (
            _SOURCE, {"direction", "sign"}, {"sector", "sector_id"},
            {"count", "total", "n_total", "selected_rows", "source_total"})]
        if None not in sector:
            if any(_VISIBILITY_COUNT.fullmatch(k) or k.casefold() in _DISPLAY_COUNTS for k in fields):
                return None  # An explicit displayed margin needs its own independent check.
            ledgers.append((sector, rows))
        edge = [_one(fields, keys) for keys in (
            {"from", "from_sector"}, {"to", "target"}, {"value", "value1", "from_width"},
            {"value2", "to_width"})]
        if None not in edge:
            links.append((edge, rows))
    if len(ledgers) != 1 or len(links) != 1:
        return None
    (indices, sectors), (edge, rows) = ledgers[0], links[0]
    if not 4 <= len(sectors) <= 24:
        return None
    lookup, totals = {}, {}
    for row in sectors:
        source, raw, sector, count = (row[i] for i in indices)
        sign = _side(raw)
        if (not sign or sector in lookup or (source, sign) in totals
                or any(not x or x != x.strip() or x.casefold() in {"na", "null"} for x in (source, sector))
                or not re.fullmatch(r"[0-9]{1,12}", count)):
            return None
        lookup[sector] = source, sign
        totals[source, sign] = int(count)
    keys = list(dict.fromkeys(k for k, _ in totals))
    if len(totals) != 2*len(keys):
        return None
    pairs, mapped, displayed = {}, [], Counter()
    for row in rows:
        sector, name, a, b = (row[i] for i in edge)
        if sector not in lookup or name in lookup:
            return None
        source, sign = lookup[sector]
        if (name, source) in pairs:
            return None
        pairs[name, source] = sign
        displayed[source, sign] += 1
        mapped.append((name, source, str(sign), a, b))
    if any(displayed[k] > totals[k] for k in totals):
        return None
    if not _matrix_agreement(tables, {item for item, _ in pairs}, set(keys), pairs):
        return None
    margins = {k: (n, displayed[k]) for k, n in totals.items()}
    result = _long_edges(("item", "source", "sign", "from_width", "to_width"), mapped, (keys, margins))
    if result:
        result[-1].update(directions_cross_checked=True, directional_ids_cross_checked=len(mapped),
                          display_counts_from_matrix=True)
    return result


def _corroborated_subset(tables):
    """A signed matrix and matching subset can witness a larger selection table.

    Require the full induced set for every displayed identifier. A numerically
    similar comparison, a single edge list, or blanks alone cannot do so.
    """
    lists = []
    for _, fields, rows in tables:
        indices = [_one(fields, options) for options in (_ID, _SOURCE, {"direction", "sign"})]
        if None in indices:
            continue
        if len(lists) >= 2:
            return None
        edges = {}
        for r in rows:
            item, source, raw = (r[i] for i in indices)
            key = item, source
            side = _side(raw)
            if (key in edges or not side or any(not v or v.casefold() in {"na", "null"} or v != v.strip()
                                                for v in key)):
                return None
            edges[key] = side
        lists.append((fields, rows, edges))
    if len(lists) != 2:
        return None
    (fields, selected, subset), (_, _, full) = sorted(lists, key=lambda t: len(t[1]))
    items = {item for item, _ in subset}
    sources = {key for _, key in full}
    if (not 2 <= len(sources) <= 12 or not 12 <= len(items) <= 5000 or len(full) == len(subset)
            or subset != {k: v for k, v in full.items() if k[0] in items}):
        return None
    keys = _matrix_agreement(tables, items, sources, subset)
    if not keys:
        return None
    counts = [Counter((source, v) for (_, source), v in tab.items()) for tab in (full, subset)]
    if len(counts[0]) != 2 * len(keys):
        return None
    totals = {k: (n, counts[1][k]) for k, n in counts[0].items()}
    result = _long_edges(fields, selected, (keys, totals))
    if result:
        result[-1].update(directions_cross_checked=True, nested_selection_rows=len(full))
    return result


def _summary_patterns(histograms, margins):
    """Require one summary, optionally corroborated by its column-resolved counterpart."""
    if not 1 <= len(histograms) <= 2:
        return {}
    summaries = {}
    for (j, k), fields, groups in histograms:
        columns = [fields.index(name) for name in margins if name in fields]
        detailed = bool(columns)
        if (detailed in summaries or not 2 <= len(groups) <= 1024
                or (detailed and (len(columns) != len(margins) or j in columns or k in columns))):
            return {}
        patterns = {}
        for row in groups:
            seq = tuple(_SIGN.get(s) for s in row[j].casefold().split("_"))
            if (len(seq) != len(margins) or None in seq or seq in patterns
                    or not re.fullmatch("[1-9][0-9]{0,4}", row[k])
                    or (detailed and tuple(_SIGN.get(row[i].casefold()) for i in columns) != seq)):
                return {}
            patterns[seq] = int(row[k])
        summaries[detailed] = patterns
    if len(summaries) == 2 and summaries[False] != summaries[True]:
        return {}
    return next(iter(summaries.values()))


def _pattern_edges(tables, margins):
    """Reconcile a per-item signed vector with long associations and wide totals.

    The totals include items outside the drawing. Recover displayed counts from
    the vectors, then verify every identity in the edge list, including absences.
    Never choose a source column by order or match aliases by similar counts.
    """
    vectors, edges, summaries = [], [], []
    keys = list(margins)
    for _, fields, rows in tables:
        item = _one(fields, _ID)
        pattern = _one(fields, {"pattern", "signature", "direction_pattern"})
        sign = _one(fields, {"sign", "direction"})
        sources = [i for i, name in enumerate(fields) if name.casefold() in _SOURCE]
        if item is not None and sign is not None and sources:
            edges.append((fields, rows, sign, sources))
        if item is not None and pattern is not None:
            vectors.append((item, pattern, fields, rows))
        elif item is None and pattern is not None:
            options = _COUNT | {"observed"}
            count = _one(fields, options)
            if count is None and any(field.casefold() in options for field in fields):
                return None
            if count is not None:
                show = _one(fields, {"is_displayed"})
                if show is not None:
                    flags = [r[show].casefold() for r in rows]
                    if not set(flags) <= {"0", "1", "false", "true"}:
                        return None
                    rows = [r for r, flag in zip(rows, flags) if flag in {"1", "true"}]
                summaries.append(((pattern, count), fields, rows))
    if len(vectors) != 1 or len(edges) != 1:
        return None
    item, field, columns, records = vectors[0]
    if not 12 <= len(records) <= 5000 or set(columns) & set(keys):
        return None
    net = _one(columns, {"net"})
    patterns = {}
    visible = Counter()
    for row in records:
        name = row[item]
        vector = tuple(_SIGN.get(s) for s in row[field].casefold().split("_"))
        if (name in patterns or len(vector) != len(keys) or None in vector or not any(vector)
                or net is not None and row[net] != str(sum(vector))):
            return None
        patterns[name] = vector
        visible.update((key, sign) for key, sign in zip(keys, vector) if sign)
    if summaries and _summary_patterns(summaries, margins) != Counter(patterns.values()):
        return None
    totals = {(key, sign): (n, visible[key, sign]) for key, counts in margins.items()
              for sign, n in zip((1, -1), counts)}
    fields, rows, side, sources = edges[0]
    ledger = (keys, totals)
    if len(sources) == 2:
        # One column may name a direction-specific sector. Accept only an
        # explicit source + sign on every row, with a consistent delimiter.
        main = [j for j in sources if all(row[j] in margins for row in rows)]
        if len(main) != 1:
            return None
        primary, = main
        alias, = set(sources) - {primary}
        binding, separators = {}, set()
        for row in rows:
            key, label, sign = row[primary], row[alias], _side(row[side])
            rest = label[len(key):]
            if (not sign or not label.startswith(key) or len(rest) < 2 or rest[0] not in "._:|/"
                    or _side(rest[1:]) != sign or binding.setdefault((key, sign), label) != label):
                return None
            separators.add(rest[0])
        if len(separators) != 1 or len(set(binding.values())) != len(binding):
            return None
        ledger += ((fields[primary].casefold(), fields[alias].casefold(), binding),)
    result = _long_edges(fields, rows, ledger)
    if not result:
        return None
    names, signs, _, report = result
    if dict(zip(names, signs)) != patterns:
        return None
    # These counts came from the patterns. They are not a second observed ledger.
    report.pop("matched_direction_counts", None)
    report.update(directions_cross_checked=True, pattern_rows_checked=len(names),
                  display_counts_from_patterns=True)
    if summaries:
        report["pattern_counts_checked"] = len(set(signs))
    return result


def _repeated_patterns(tables):
    """Resolve signed pattern positions from complete item vectors, never row order.

    The whole-population ledger only bounds displayed counts. Require separate
    group sizes as well as a unique sign-column match across *all* items.
    Ambiguous columns, repeated edges, missing signs and inconsistent summaries
    cannot establish a mapping. No table or column names leave this check.
    """
    ledgers, links, histograms = [], [], []
    for _, fields, rows in tables:
        item, axis, sign, pattern = [_one(fields, options) for options in
            (_ID, _SOURCE, {"direction", "sign"}, {"pattern", "direction_pattern", "signature"})]
        if item is not None and axis is not None and sign is not None:
            if pattern is None:
                return None
            links.append((fields, rows, item, axis, sign, pattern))
        elif item is not None and pattern is not None:
            return None  # A second per-item description needs its own reconciliation.
        elif item is None and axis is not None and sign is not None:
            total = _one(fields, {"total", "n_total", "selected", "selected_rows", "source_total"})
            if total is None or any(_VISIBILITY_COUNT.fullmatch(k) or k.casefold() in _DISPLAY_COUNTS
                                    for k in fields):
                return None
            ledgers.append((axis, sign, total, rows))
        elif item is None and pattern is not None:
            count = _one(fields, _COUNT | {"observed"})
            if count is None:
                return None
            histograms.append(((pattern, count), fields, rows))
    if not (len(ledgers) == len(links) == 1 and histograms):
        return None
    a, s, n, rows = ledgers[0]
    if not 4 <= len(rows) <= 24:
        return None
    ledger = _paired_counts([a, s, n], rows)
    if not ledger:
        return None
    axes, whole = ledger
    fields, rows, item, axis, sign, pattern = links[0]
    patterns, actual, visible = {}, {}, Counter()
    for row in rows:
        name, source, value = row[item], row[axis], _side(row[sign])
        if (source, value) not in whole or (name, source) in actual:
            return None
        if patterns.setdefault(name, row[pattern]) != row[pattern]:
            return None
        actual[name, source] = value
        visible[source, value] += 1
    if not 12 <= len(patterns) <= 5000 or {k for _, k in actual} != set(axes):
        return None
    vectors = [tuple(_SIGN.get(t) for t in p.casefold().split("_")) for p in patterns.values()]
    if (any(len(v) != len(axes) or None in v for v in vectors)
            or len(set(patterns.values())) != len(set(vectors))
            or _summary_patterns(histograms, axes) != Counter(vectors)
            or _matrix_agreement(tables, set(patterns), set(axes), actual) is False):
        return None
    profiles = {tuple(actual.get((k, a), 0) for k in patterns): a for a in axes}
    columns = list(zip(*vectors))
    if len(profiles) != len(axes) or set(columns) != profiles.keys():
        return None
    keys = [profiles[v] for v in columns]
    totals = {k: (n, visible[k]) for k, (n, _) in whole.items()}
    result = _long_edges(fields, rows, (keys, totals))
    if result:
        report = result[-1]
        report.pop("matched_direction_counts", None)
        report.update(directions_cross_checked=True, source_order_from_pattern_signs=True,
                      pattern_rows_checked=len(patterns), pattern_counts_checked=len(set(vectors)))
    return result


def _partition_hint(tables):
    """Check a proposed membership subset against one full table per source.

    Source partitions may be selected or truncated. Their lengths are a
    planning hypothesis, never an observation about the author's margins.
    Require a separate matrix, complete direction vectors and a histogram.
    """
    other, full, axes, totals = [], {}, set(), Counter()
    for name, fields, rows in tables:
        ids = [_one(fields, options) for options in (_ID, _SOURCE, {"direction", "sign"})]
        if None in ids:
            if ids[0] is None and ids[1] is not None and ids[2] is not None:
                return {}
            other.append((name, fields, rows))
            continue
        item, axis, side = ids
        keys = {r[axis] for r in rows}
        if len(keys) != 1:
            other.append((name, fields, rows))
            continue
        key, = keys
        if (key in axes or len(axes) >= 12 or not key or key != key.strip()
                or key.casefold() in {"na", "null"} or len(full) + len(rows) > 50000):
            return {}
        axes.add(key)
        for row in rows:
            k, value = row[item], _side(row[side])
            if (not value or not k or k != k.strip() or k.casefold() in {"na", "null"} or (k, key) in full):
                return {}
            full[k, key] = value
            totals[key, value] += 1
    if not 2 <= len(axes) <= 12 or len(totals) != 2 * len(axes):
        return {}
    ledger = [[k, str(sign), str(n)] for (k, sign), n in totals.items()]
    candidate = _repeated_patterns([*other, ("", ["source", "sign", "total"], ledger)])
    if not candidate:
        return {}
    names, signs, keys, report = candidate
    degree = min(report["observed_degrees"])
    if degree < 2 or len(full) <= report["input_signed_links"]:
        return {}
    counts = Counter(k for k, _ in full)
    selected = {edge: sign for edge, sign in full.items() if counts[edge[0]] >= degree}
    shown = {(k, a): v for k, vector in zip(names, signs) for a, v in zip(keys, vector) if v}
    if selected != shown or not _matrix_agreement(other, set(names), axes, shown):
        return {}
    return {**report, "planning_only": True, "source_partition_tables": len(keys),
            "summary_minimum_degree": degree, "selection_rows": len(full), "subset_rows_checked": len(shown)}


def _selection_hint(tables, margins):
    """Recognize a full signed selection and a histogram, for planning only.

    A histogram does not identify individual members or authenticate source
    aliases. Never return names, inferred links or evidence for a visual pass.
    """
    lists, histograms = [], []
    for _, fields, rows in tables:
        edge = [_one(fields, options) for options in (_ID, _SOURCE, {"direction", "sign"})]
        summary = [_one(fields, options) for options in
                   ({"pattern", "dir", "signature", "direction_pattern"}, _COUNT)]
        if None not in edge:
            lists.append((edge, fields, rows))
        if None not in summary and not any(k.casefold() in _ID for k in fields):
            histograms.append((summary, fields, rows))
    if not 1 <= len(lists) <= 2:
        return {}
    patterns = _summary_patterns(histograms, margins)
    if not patterns:
        return {}
    threshold = min(sum(map(abs, v)) for v in patterns)
    if threshold < 2:
        return {}
    lists.sort(key=lambda entry: len(entry[2]), reverse=True)
    (item, source, side), fields, rows = lists[0]
    vectors, totals = {}, Counter()
    for row in rows:
        member, key, sign = row[item], row[source], _side(row[side])
        if not sign or any(not v or v != v.strip() or v.casefold() in {"na", "null"} for v in (member, key)):
            return {}
        vector = vectors.setdefault(member, {})
        if key in vector:
            return {}
        vector[key] = sign
        totals[key, sign] += 1
    sources = {k for k, _ in totals}
    if len(sources) != len(margins) or len(totals) != 2 * len(sources):
        return {}
    # When labels differ, only compare uniquely compatible margins. Report
    # the uncertainty to the planner. Do not supply a mapping to the renderer.
    keys = []
    for name, pair in margins.items():
        matches = [s for s in sources if (totals[s, 1], totals[s, -1]) == pair
                   and (s == name or (s not in margins and name not in sources))]
        if len(matches) != 1 or matches[0] in keys:
            return {}
        keys.append(matches[0])
    if keys != list(margins):
        # A histogram can be keyed by the source names, while the ledger
        # uses short aliases. Do not treat actual sign columns as absent.
        for _, header, records in histograms:
            if any(k in header for k in margins):
                continue  # Already checked by _summary_patterns.
            if any(k in header or re.sub(r"[^A-Za-z0-9_.]", ".", k) in header for k in keys):
                checked = _named_histogram(("", header, records), sources)
                if not checked or checked[0] != keys:
                    return {}
    selected = {m for m, v in vectors.items() if len(v) >= threshold}
    if (not 12 <= len(selected) <= 5000 or len(selected) == len(vectors)
            or Counter(tuple(vectors[m].get(s, 0) for s in keys) for m in selected) != patterns):
        return {}
    subset = [r for r in rows if r[item] in selected]
    visible = Counter((r[source], _side(r[side])) for r in subset)
    ledger = {pair: (total, visible[pair]) for pair, total in totals.items()}
    result = _long_edges(fields, subset, (keys, ledger))
    if not result:
        return {}
    if len(lists) == 2:
        # Totals and histograms can stay unchanged after two members swap signs.
        # Compare every displayed triple, including the identity of the member.
        (i, j, k), columns, shown = lists[1]
        if (len(shown) != len(subset) or not _long_edges(columns, shown, (keys, ledger))
                or any(r[i] not in selected or vectors[r[i]].get(r[j]) != _side(r[k]) for r in shown)):
            return {}
        result[-1]["subset_rows_checked"] = len(shown)
    return {**result[-1], "planning_only": True, "summary_minimum_degree": threshold,
            "selection_rows": len(rows), "source_aliases_unverified": keys != list(margins)}


def _named_histogram(table, axes):
    """Resolve only unambiguous source columns for a planning hint.

    Some R exports replace punctuation with dots, and write a missing
    direction as an empty cell. Require a separate, explicit pattern token
    for every cell. Do not change the table, infer arbitrary aliases, or
    apply these conveniences to the evidence used for accepting a plot.
    """
    name, fields, rows = table
    pattern = _one(fields, {"pattern", "dir", "signature", "direction_pattern"})
    if pattern is None or not 2 <= len(rows) <= 1024:
        return None
    matches = {}
    for axis in axes:
        if not 1 <= len(axis) <= 96:
            return None
        candidates = {axis}
        if re.fullmatch(r"[A-Za-z_.][-A-Za-z0-9_. +()]*", axis):
            candidates.add(re.sub(r"[^A-Za-z0-9_.]", ".", axis))
        indices = [i for i, key in enumerate(fields) if key in candidates]
        if len(indices) != 1 or indices[0] in matches or indices[0] == pattern:
            return None
        matches[indices[0]] = axis
    indices = sorted(matches)
    columns = [matches.get(i, k) for i, k in enumerate(fields)]
    resolved = []
    for row in rows:
        parts = row[pattern].casefold().split("_")
        if len(parts) != len(indices):
            return None
        cells = list(row)
        for i, part in zip(indices, parts):
            if cells[i] == "" and part in {"na", "absent"}:
                cells[i] = part
            if part not in _SIGN or _SIGN.get(cells[i].casefold()) != _SIGN[part]:
                return None
        resolved.append(cells)
    return [matches[i] for i in indices], (name, columns, resolved)


def _named_selection_plan(tables, ledger=None):
    """Cross-check repeated observed counts before suggesting a layout.

    A pilot and a full randomization can repeat an observed histogram. Their
    simulated statistics are never compared or used to select a final table.
    """
    relation, summaries = [], []
    for table in tables:
        _, fields, rows = table
        aliases = {name.casefold() for name in fields}
        if aliases & _SOURCE:
            if not aliases & _ID and aliases & {"up", "down", "positive", "negative",
                                                "selected_up", "selected_down", "direction", "sign"}:
                if not ledger or not any(_source_counts(fields, rows, selected=s) == ledger for s in (True, False)):
                    return {}  # Do not override a malformed or conflicting margin ledger.
            if aliases & _ID and aliases & {"direction", "sign"}:
                relation.append(table)
        if not aliases & _ID and aliases & {"pattern", "dir", "signature", "direction_pattern"}:
            summaries.append(table)
    if not 1 <= len(relation) <= 2 or not 1 <= len(summaries) <= 4:
        return {}
    # Derive possible margins only from the larger selection. A second
    # relation must agree on every displayed item, source and direction.
    relation.sort(key=lambda t: len(t[2]), reverse=True)
    if len(relation) == 2 and len(relation[0][2]) == len(relation[1][2]):
        return {}
    _, fields, rows = relation[0]
    source, side = _one(fields, _SOURCE), _one(fields, {"direction", "sign"})
    if source is None or side is None:
        return {}
    totals = Counter((r[source], _side(r[side])) for r in rows)
    axes = {name for name, _ in totals}
    if not 2 <= len(axes) <= 12 or not all(totals[key, i] for key in axes for i in (1, -1)):
        return {}
    matched, report = None, None
    repetitions = set()
    for table in summaries:
        resolved = _named_histogram(table, axes)
        if not resolved:
            return {}
        order, normalized = resolved
        if len(summaries) > 2 or ledger:
            # Multiple indistinguishable copies are ambiguous. Allow at most
            # one observed table and one per distinct, positive draw count.
            _, header, values = normalized
            draw_fields = {"replicates", "n_perm", "n_draws", "permutations"}
            indices = [i for i, key in enumerate(header) if key.casefold() in draw_fields]
            if len(indices) > 1:
                return {}
            reps = None
            if indices:
                j = indices[0]
                reps = values[0][j]
                if not re.fullmatch(r"[1-9][0-9]{0,8}", reps) or any(r[j] != reps for r in values):
                    return {}
            if reps in repetitions:
                return {}
            repetitions.add(reps)
        margins = {key: (totals[key, 1], totals[key, -1]) for key in order}
        if matched is not None and matched != order:
            return {}
        matched = order
        # Count and permutation tables may carry the same source columns.
        # Each must independently match every bin in the same order.
        result = _selection_hint([*relation, normalized], margins)
        if not result or (report and result != report):
            return {}
        report = result
    if ledger:
        if len(ledger) != len(matched):
            return {}
        for (key, pair), axis in zip(ledger.items(), matched):
            if margins[axis] != pair or (key != axis and
                    (key in axes or axis in ledger or list(margins.values()).count(pair) != 1)):
                return {}
        return {**report, "source_aliases_unverified": list(ledger) != matched}
    report.pop("matched_direction_counts", None)
    return {**report, "source_totals_inferred": True}


def paint_counts(identifiers, painted):
    """Count whole draw operations only. This does not imply readable or correctly located text."""
    if not painted or len(painted) > 10000:
        return {}
    values = Counter(r["text"].strip().replace("\u2212", "-") for r in painted)
    return {"names_matched_in_paint_runs": len(identifiers & values.keys()),
            "names_repeated_in_paint_runs": sum(values[k] > 1 for k in identifiers)}


def signed_input(folder: Path, labels=None, *, rays=None, preview=None, pdf=None, expected_edges=None,
                 painted=None, planning=False) -> dict:
    """Abstain on multiple candidate tables or ambiguous directional coding."""
    try:
        tables = list(_tables(folder, display_columns=True, row_limit=20000))
        counts = [v for _, fields, rows in tables if (v := _source_counts(fields, rows))]
        long_counts = [v for _, fields, rows in tables if (v := _long_counts(fields, rows))]
        if len(counts) + len(long_counts) > 1:
            return {}
        if counts:
            candidates = [result for _, fields, rows in tables
                          if (result := _directions(fields, rows, counts[0], tables))]
            if not candidates and (decoded := _pattern_edges(tables, counts[0])):
                candidates.append(decoded)
        elif long_counts:
            candidates = [result for _, fields, rows in tables
                          if (result := _long_edges(fields, rows, long_counts[0]))]
        else:
            candidates = [v for v in (_corroborated_subset(tables), _sector_matrix(tables),
                                      _repeated_patterns(tables)) if v]
        if (planning and not candidates and not long_counts
                and all(arg is None for arg in (labels, rays, preview, pdf, expected_edges, painted))):
            margins = counts + [v for _, fields, rows in tables
                                if (v := _source_counts(fields, rows, selected=True))]
            if not margins:
                return _partition_hint(tables) or _named_selection_plan(tables)
            if len(margins) == 1:
                return _selection_hint(tables, margins[0]) or _named_selection_plan(tables, margins[0])
            return {}
        if len(candidates) != 1:
            return {}
        names, signs, keys, diagnostics = candidates[0]
        if long_counts or expected_edges is not None:
            # Equal dimensions and matching margins cannot rule out an item
            # swap. Require the exact signed relation before attaching evidence.
            observed = {(item, source): sign for item, vector in zip(names, signs)
                        for source, sign in zip(keys, vector) if sign}
            if expected_edges is not None and observed != expected_edges:
                return {}
            if long_counts:
                corroborated = _matrix_agreement(tables, set(names), set(keys), observed)
                patterns = _pattern_agreement(tables, names, signs, keys)
                if corroborated is False or patterns is False:
                    return {}
                diagnostics["directions_cross_checked"] = bool(corroborated or patterns)
                if patterns:
                    diagnostics["pattern_rows_checked"] = len(names)
        if labels is not None:
            identifiers = {k.replace("\u2212", "-") for k in names}
            if len(identifiers) != len(names):
                return {}
            printed = {k.strip().replace("\u2212", "-") for k in labels}
            diagnostics.update(paint_counts(identifiers, painted))
            diagnostics.update(names_matched_in_pdf=len(identifiers & printed),
                               link_coordinates_checked=False)
            if pdf is not None:
                from tools.vector_ring import vector_allocation
                allocation = vector_allocation(pdf, names, signs, rays, painted=painted)
                if allocation:
                    diagnostics["pdf_cell_allocation"] = allocation
            if (rays and identifiers <= printed
                    and not diagnostics.get("pdf_cell_allocation", {}).get("conditional_name_alignment")):
                if placement := grid_attachment(preview, rays, names, signs):
                    diagnostics["conditional_grid_alignment"] = placement
        return diagnostics
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, IndexError, ArithmeticError):
        return {}


def chord_family(family: str) -> bool:
    return isinstance(family, str) and bool(re.search(
        r"(?<![A-Za-z])(?:circos|chords?|chorddiagram|circlize)(?![A-Za-z])|弦图", family, re.I))


def prepared_layout(work: Path, family: str, *, before=None, after=None) -> dict:
    """Offer a compatible first implementation before custom backend work starts.

    Limit this to the current job's direct derivation folders. File names and
    memberships stay local. No chart family is inferred from tables alone.
    """
    from tools.column_profile import table_stamps
    if not chord_family(family):
        return {}
    stamps = table_stamps(work, panel_folders=True) if after is None else after
    files = [p for p in stamps if p.is_relative_to(work) and p.suffix.lower() in {".tsv", ".csv"}]
    changed = {p.parent for p in files if before is None or before.get(p) != stamps[p]}
    folders = Counter(p.parent for p in files)
    suitable = [p for p, number in folders.items() if number >= 2 and p in changed]
    if not 1 <= len(suitable) <= 6:
        return {}
    options = [report for folder in suitable if (report := signed_input(folder, planning=True))]
    if len(options) != 1:
        return {}
    return options[0]


def layout_options(report: dict, *, trial_only=False) -> str:
    """A table-based capability hint, never an author method or review result."""
    if report.get("equal_total_item_width") is False:
        return ("The declared endpoints do not share a single equal-item scale. Verify the width units "
                "against the source and retain the applicable variable-width renderer. Do not average weights.")
    detail = ("input_endpoint_examples are per-edge pairs from the current tables, not the paper. Compare them "
              "with the author's final call before using settings.endpoint_examples. "
              if report.get("input_endpoint_examples") else
              "Compute widths at each observed degree from the author's final call. ")
    basis = ("Each displayed association reconciles with a matrix and a strictly larger selection table. "
             "Confirm the larger table supplies the source counts. "
             if report.get("nested_selection_rows") else "The signed memberships and source counts reconcile. ")
    if report.get("display_counts_from_matrix"):
        basis = ("The sector IDs and displayed signs agree between the edge table and the item matrix. "
                 "The supplied sector totals bound these counts. Verify the totals against the selection rule. ")
    if report.get("source_order_from_pattern_signs"):
        basis = ("Every direction-pattern column uniquely matches the same named source across all items. "
                 "Pattern counts agree, and displayed counts fit the supplied totals. Ledger order can differ "
                 "from pattern order. Match source names by their full signed vectors, including absences. "
                 "Confirm the author’s factor levels, group ranking, tie order and signed style exclusions. ")
    elif report.get("pattern_rows_checked"):
        basis = ("The per-item direction vectors match every edge in the order of first appearance in "
                 "the totals table, including absent links. Preserve that track order, not the edge sort. "
                 "Keep the long inputs in _work, then prepare the two literal TSVs for the renderer. ")
    if report.get("source_partition_tables"):
        basis = ("Planning hypothesis only. The separate source tables reproduce every displayed relation "
                 "at the observed degree threshold. The independent matrix and pattern counts agree. "
                 "Verify which selection or truncation produced those tables before using their row counts "
                 "as source totals. Do not substitute counts from only the displayed subset. Match each "
                 "source to its complete sign vector. Matrix, pattern and painting order may differ. ")
    elif report.get("source_totals_inferred"):
        basis = ("Planning only. The named direction columns, pattern labels and frequencies agree "
                 "with the full long table at the reported minimum degree. Totals are inferred, not "
                 "independently supplied. Confirm that the table contains the complete selection, "
                 "including rows below the display threshold. Check source order, within-group ties "
                 "and conditional highlights against the observed code. Do not use counts from the "
                 "visible subset for source totals. ")
        if report.get("subset_rows_checked"):
            basis += ("The smaller relation agrees on every displayed item, source and sign. "
                      "Its row order and styles still need verification. ")
    elif report.get("planning_only"):
        basis = ("Planning hypothesis only. The complete selection agrees with the supplied positive and "
                 "negative margins. Its entire subset at the reported minimum degree reproduces the pattern "
                 "histogram. Verify the inclusion rule, group eligibility, identities and order against the "
                 "source before preparing the two renderer tables. Keep the full counts for the source banks. ")
        if report.get("source_aliases_unverified"):
            basis += "Some source names differ. Numerical margins alone cannot identify aliases. Verify them first. "
    first = ("Keep the current implementation. For comparison use only "
             "configure_membership_chords(settings=..., trial_only=true) in the separate trial. "
             if trial_only else
             "On the empty scaffold, first render a full candidate with "
             "configure_membership_chords(settings=...) before hand-writing the controls. ")
    return (basis + "This does not establish the chart type. "
            + detail + "For two source banks and equal total item widths, check compatibility. " + first +
            "It includes editable R functions, 100 controls, fixed-angle label packing, both endpoint tables "
            "and exports. With verified long TSVs, call prepare_inputs separately to create members.tsv "
            "and totals.tsv from the entire selection plus the displayed subset. Read radial_layout for "
            "the input format. Before the first render compare the "
            "source call's visible row order, unused counts, tie rules and painting order with the tables. "
            "When the original uses circlize with compatible sorting, apply native_order to a verified "
            "ordered edge table after preparing inputs. A different member count can change the arc lengths "
            "and separation without changing the plotting rule. Match final typography and colors against "
            "the publication. If the author "
            "layout requires a different encoding, preserve it and check name-to-cell angles separately.")
