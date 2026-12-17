"""Count reproducible labels and signed relationships. Never grade or alter data.

The only comparison here is between this task's plotting input, its emitted
tables and its PDF. No inference about the paper's unavailable measurements.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import math
from pathlib import Path
import re

from tools.layer_evidence import _tables
from tools.membership_layout_check import _specification, declared_projection, primary_matrix
from tools.membership_paths import ribbon_evidence
from tools.radial_attachment import _ray
from tools.signed_input import paint_counts, signed_input


_ITEMS = {"item", "member", "feature", "gene", "gene_symbol", "symbol", "item_id"}
_SOURCES = {"source", "set", "dataset", "contrast", "comparison"}
_DIRECTIONS = {"direction", "sign"}
_PATTERNS = {"pattern", "pattern_id", "signature_id", "combination_id"}
_SYMBOLS = {"mark", "label", "significance", "significance_label", "symbol_label"}
_SIGNS = {"1": 1, "+1": 1, "up": 1, "positive": 1, "-1": -1, "down": -1, "negative": -1}
_MARK = re.compile(r"(?:\*{1,8}|NS|N\.S\.)", re.I)


def _single(fields, names):
    matches = [i for i, key in enumerate(fields) if key.casefold() in names]
    return matches[0] if len(matches) == 1 else None


def _long(fields, rows):
    keys = [_single(fields, choices) for choices in (_ITEMS, _SOURCES, _DIRECTIONS)]
    if None in keys:
        return None
    edges = {}
    for row in rows:
        item, source, direction = (row[i].strip() for i in keys)
        sign = _SIGNS.get(direction.casefold())
        if (not item or not source or not sign or (item, source) in edges
                or item.upper() in {"NA", "NULL"} or source.upper() in {"NA", "NULL"}):
            return None
        edges[item, source] = sign
    return edges


def _matrix(fields, rows):
    """Only use the explicit signed matrix interface. Never guess zero vs unknown."""
    if not fields or fields[0] != "item":
        return None
    keys = [(i, name) for i, name in enumerate(fields[1:], 1)
            if name not in {"mark", "emphasis"} and not name.startswith("rank.")]
    ranks = {name[5:]: i for i, name in enumerate(fields) if name.startswith("rank.")}
    if ranks and ranks.keys() != {key for _, key in keys}:
        return None
    if (not 2 <= len(keys) <= 12 or len({r[0] for r in rows}) != len(rows)
            or not all(r[0].strip() and r[0] == r[0].strip() for r in rows)):
        return None
    edges, marks, used = {}, {}, set()
    for row in rows:
        pattern = tuple(row[i] for i, _ in keys)
        if not set(pattern) <= {"-1", "0", "1"} or not any(x != "0" for x in pattern):
            return None
        for (_, source), value in zip(keys, pattern):
            if ranks:
                raw = row[ranks[source]]
                if not re.fullmatch("[0-9]{1,16}", raw):
                    return None
                rank = int(raw)
                if (rank > 0) != (value != "0") or rank >= 2**53 or (rank and rank in used):
                    return None
                used.add(rank)
            if value != "0":
                edges[row[0], source] = int(value)
        if "mark" in fields:
            mark = row[fields.index("mark")].strip()
            signature = frozenset((source, int(value)) for (_, source), value in zip(keys, pattern) if value != "0")
            if mark != marks.setdefault(signature, mark):
                return None
    return edges, marks


def _active_inputs(package, tables):
    """The R reader uses named source columns, even in a wider analysis table."""
    for i, (name, fields, rows) in enumerate(tables):
        if name != "members.tsv" or not primary_matrix(package, fields):
            continue
        sources = _specification(package).get("source_keys", [])
        if (not sources or set(sources) & {"item", "mark", "emphasis"}
                or any(key.startswith("rank.") for key in sources)):
            break
        active = {"item", "mark", "emphasis", *sources}
        # Never drop a partial or unexpected set of endpoint priority fields.
        keep = [j for j, key in enumerate(fields) if key in active or key.startswith("rank.")]
        extra = len(fields) - len(keep)
        if extra:
            tables[i] = name, [fields[j] for j in keep], [[r[j] for j in keep] for r in rows]
        return True, extra
    return False, 0


def _label_key(text):
    # Standard R PDF devices may represent a hyphen with a mathematical minus.
    return text.strip().replace("\u2212", "-")


def _signed_styles(inputs, edges, painted):
    """Cross-tabulate observed word styles with signed edges and explicit flags.

    A native renderer may carry a wider matrix, signed emphasis or no formal
    backend profile. Require the full matrix to agree with the matching edge
    tables. Never infer eligibility from a column's shape, the sign of a sum
    or a glyph colour. Return counts only, with no text, IDs or source names.
    """
    matrices = [(fields, rows) for name, fields, rows in inputs if name == "members.tsv"]
    if len(matrices) != 1 or not painted or not edges:
        return {}
    fields, rows = matrices[0]
    axes = {source for _, source in edges}
    if (len(set(fields)) != len(fields) or not 2 <= len(axes) <= 12
            or not {"item", "emphasis", *axes} <= set(fields)
            or axes & {"item", "emphasis", "highlight_candidate", "emphasis_candidate"}):
        return {}
    flags = {"highlight_candidate", "emphasis_candidate"} & set(fields)
    if len(flags) > 1:
        return {}
    flag = next(iter(flags), None)
    expected = {item for item, _ in edges}
    if len(expected) != len(rows) or len({_label_key(k) for k in expected}) != len(rows):
        return {}
    bindings = {}
    for record in rows:
        row = dict(zip(fields, record))
        key = row["item"]
        values = {s: row[s] for s in axes}
        if (key not in expected or key in bindings or row["emphasis"] not in ("-1", "0", "1")
                or flag and row[flag] not in ("0", "1")
                or any(v not in ("-1", "0", "1") or int(v) != edges.get((key, s), 0)
                       for s, v in values.items())):
            return {}
        signs = set(values.values()) - {"0"}
        cls = "mixed" if len(signs) == 2 else "positive" if "1" in signs else "negative"
        bindings[key] = cls, int(row[flag]) if flag else None, int(row["emphasis"] != "0")
    return _observed_styles(bindings, painted, bool(flag))


def _observed_styles(bindings, painted, flag):
    """Bind a declared role to exactly one painted name, including its actual ink."""
    visible = defaultdict(list)
    for run in painted:
        visible[_label_key(run["text"])].append(run.get("fill_style"))
    observed = Counter()
    for key, (cls, candidate, marked) in bindings.items():
        appearances = visible.get(_label_key(key))
        if not appearances or len(appearances) != 1 or not appearances[0]:
            return {}
        rgb, mask, _, alpha = appearances[0]
        if (not isinstance(rgb, (tuple, list)) or len(rgb) not in (1, 3)
                or not all(type(v) in (int, float) and 0 <= v <= 1 for v in rgb)
                or type(mask) is not int or type(alpha) not in (int, float) or not .999 <= alpha <= 1):
            return {}
        color = bytes(round(v * 255) for v in rgb)
        color = (color * 3 if len(color) == 1 else color).hex()
        observed[cls, candidate, marked, color, bool(mask & 16), bool(mask & 2)] += 1
    if len(observed) > 18 or not any(row[1] or row[2] for row in observed):
        return {}
    return {"checked": len(bindings), "has_candidate_field": flag,
            "classes": [{"signs": cls, **({"candidate": candidate} if flag else {}),
                         "emphasis": marked, "rgb": "#" + color,
                         "bold": bold, "italic": italic, "count": size}
                        for (cls, candidate, marked, color, bold, italic), size in sorted(observed.items())]}


def _member_export(inputs, exports, painted):
    """Compare a repeated input pattern with a unique, per-member style export.

    Call only after signed_input reconciles the complete repeated vectors,
    counts and links. This does not claim an independent rendered-edge table.
    """
    patterns = {"pattern", "signature", "direction_pattern"}
    candidates = {"highlight_candidate", "emphasis_candidate"}
    flags = {"true": 1, "false": 0, "1": 1, "0": 0}

    def find(tables, selectors):
        options = []
        for _, fields, rows in tables:
            indices = [_single(fields, names) for names in selectors]
            if None not in indices:
                options.append((indices, fields, rows))
        return options

    source = find(inputs, (_ITEMS, _SOURCES, _DIRECTIONS, patterns, candidates))
    result = find(exports, (_ITEMS, patterns, candidates, {"highlight", "emphasis"}))
    if len(source) != 1 or len(result) != 1:
        return {}
    (item, _, sign, pattern, flag), _, edges = source[0]
    declared, signed = {}, defaultdict(list)
    for row in edges:
        k = row[item]
        entry = row[pattern], flags.get(row[flag].casefold())
        if entry[1] is None or declared.setdefault(k, entry) != entry:
            return {}
        signed[k].append(_SIGNS[row[sign].casefold()])
    (item, pattern, flag, marked), fields, rows = result[0]
    if len(rows) != len(declared) or len({_label_key(k) for k in declared}) != len(rows):
        return {}
    degree = _single(fields, {"degree", "n_links", "n_sources"})
    net = _single(fields, {"net", "balance"})
    bindings = {}
    for row in rows:
        key, candidate, active = row[item], flags.get(row[flag].casefold()), flags.get(row[marked].casefold())
        if (key in bindings or active is None or declared.get(key) != (row[pattern], candidate)
                or degree is not None and row[degree] != str(len(signed[key]))
                or net is not None and row[net] != str(sum(signed[key]))):
            return {}
        signs = set(signed[key])
        cls = "mixed" if len(signs) == 2 else "positive" if 1 in signs else "negative"
        bindings[key] = cls, candidate, active
    profile = _observed_styles(bindings, painted, True)
    if profile:
        profile["basis"] = "input_patterns_and_member_export"
    return profile


def unbound_style_fields(package: Path, tables=None) -> dict:
    """Locate unused columns by shape. Their meaning is for the planner to verify.

    An auxiliary selection flag may precede another source-defined filter.
    Never rename it, treat it as a final style, or send its values to review.
    """
    try:
        spec = _specification(package)
        if tables is None:
            tables = _tables(package / "example_input")
        fields, rows = next((f, r) for name, f, r in tables if name == "members.tsv")
        if not primary_matrix(package, fields):
            return {}
        keys = spec["source_keys"]
        binding, = (r for r in spec["routine_input"] if r.get("role") == "signed_membership")
        optional = binding["optional_columns"]
        expected = {"emphasis", "mark", *("rank." + key for key in keys)}
        if (not isinstance(optional, list) or len(optional) != len(expected) or set(optional) != expected
                or len(set(keys)) != len(keys) or set(keys) & {"item", *expected}):
            return {}
        p = {r["name"]: r["default"] for r in spec["parameters"]}
        if len(p) != len(spec["parameters"]):
            return {}
        flags = ("emphasis" not in fields and p.get("emphasize") is True
                 and p.get("label_mode") in ("all", "fit", "emphasis"))
        symbols = "mark" not in fields and p.get("show_marks") is True
        if not (flags or symbols):
            return {}
        bound = {"item", *keys, *expected}
        columns = [i for i, name in enumerate(fields) if name in bound]
        if (len(columns) == len(fields) or any(k.startswith("rank.") and k not in expected for k in fields)
                or not _matrix([fields[i] for i in columns], [[r[i] for i in columns] for r in rows])):
            return {}
        result = {}
        for j, key in enumerate(fields):
            if key in bound:
                continue
            values = [r[j] for r in rows]
            if flags and set(values) == {"0", "1"}:
                result.setdefault("emphasis", []).append({"column_1based": j + 1, "ones": values.count("1")})
            if symbols and any(values) and all(not v or _MARK.fullmatch(v) for v in values):
                groups = {}
                for row, value in zip(rows, values):
                    signature = tuple(row[1:1 + len(keys)])
                    if groups.setdefault(signature, value) != value:
                        break
                else:
                    if len(groups) >= 2:
                        result.setdefault("mark", []).append({"column_1based": j + 1,
                                                             "marked_groups": sum(bool(v) for v in groups.values())})
        return {role: matches[0] for role, matches in result.items() if len(matches) == 1}
    except (OSError, ValueError, TypeError, KeyError, IndexError, StopIteration, RuntimeError, RecursionError):
        return {}


def _label_styles(package, inputs, painted):
    """Check unique PDF fills against the *current* matrix and default style map.

    Membership may differ from the paper. Positive, negative and mixed refer
    to all nonzero signs on one row, never the sign of a row sum.
    """
    fields, records = next((f, r) for name, f, r in inputs if name == "members.tsv")
    spec = _specification(package)
    p = {r["name"]: r["default"] for r in spec["parameters"]}
    if len(p) != len(spec["parameters"]) or type(p["emphasize"]) is not bool:
        return {}
    names = defaultdict(list)
    for run in painted:
        names[_label_key(run["text"])].append(run.get("fill_style"))
    counts, by_class = Counter(), Counter()
    for record in records:
        row = dict(zip(fields, record))
        high = row.get("emphasis", "0")
        if high not in ("0", "1"):
            return {}
        signs = {row[k] for k in spec["source_keys"]} - {"0"}
        if p["emphasize"] and high == "1":
            category = {"1": "positive", "-1": "negative"}[next(iter(signs))] if len(signs) == 1 else "mixed"
            prefix, color = "accent", p[category + "_accent"]
        else:
            category, prefix, color = "ordinary", "item", p["item_color"]
        candidates = names.get(_label_key(row["item"]))
        if not candidates or len(candidates) != 1 or not candidates[0]:
            continue
        rgb, flags, size, opacity = candidates[0]
        if (not isinstance(rgb, (tuple, list)) or len(rgb) not in (1, 3)
                or not all(type(c) in (float, int) and 0 <= c <= 1 for c in rgb)
                or type(flags) is not int or not re.fullmatch(r"#[0-9a-fA-F]{6}", color)):
            continue
        actual = bytes(round(c * 255) for c in rgb)
        if len(actual) == 1:
            actual *= 3
        # PyMuPDF reports italic and bold with bits 1 and 4. Font flags
        # describe the embedded face, not a judgement about appearance.
        face = {1: 0, 2: 16, 3: 2, 4: 18}[p[prefix + "_face"]]
        by_class[category] += 1
        counts["rgb"] += actual == bytes.fromhex(color[1:])
        counts["opaque"] += opacity >= .999
        counts["face_flags"] += (flags & 18) == face
        counts["size"] += abs(size - p[prefix + "_pt"]) <= .03
    if not by_class:
        return {}
    return {"unique_labels_checked": sum(by_class.values()), "checked_by_class": dict(by_class),
            "matching_defaults": dict(counts)}


def _endpoint_evidence(exports, inputs, edge_table, package):
    """Check the two ends as separate intervals, using only explicit exported coordinates."""
    _, fields, rows = edge_table
    if not {"source", "sign", "item", "source_start", "source_start_deg", "source_width_deg",
            "target_start_deg", "target_width_deg"} <= set(fields):
        return {}
    tables = {name: [dict(zip(keys, row)) for row in records] for name, keys, records in exports + inputs
              if name in {"preview.items.tsv", "preview.sources.tsv", "totals.tsv", "members.tsv"}}
    slots = {r["item"]: r for r in tables["preview.items.tsv"]}
    banks = {r["source"]: r for r in tables["preview.sources.tsv"]}
    counts = {r["source"]: r for r in tables.get("totals.tsv", [])}
    if (len(slots) != len(tables["preview.items.tsv"]) or len(banks) != len(tables["preview.sources.tsv"])
            or len(counts) != len(tables.get("totals.tsv", [])) or (counts and banks.keys() != counts.keys())):
        return {}
    names = {r["item"]: r for r in tables.get("members.tsv", [])}
    ranked = bool(names) and all("rank." + key in next(iter(names.values())) for key in banks)
    sources, targets = defaultdict(list), defaultdict(list)
    units = []
    for values in rows:
        row = dict(zip(fields, values))
        side = {"1": "positive", "-1": "negative"}[row["sign"]]
        source, item = row["source"], row["item"]
        slot = slots[item]
        start, unit, angle, at, width = (float(row[k]) for k in (
            "source_start", "source_width_deg", "source_start_deg", "target_start_deg", "target_width_deg"))
        if not (math.isfinite(start) and 0 < unit <= 360 and 0 < width <= 360
                and 0 <= angle < 360 and 0 <= at < 360):
            return {}
        priority = int(names[item]["rank." + source]) if ranked else 0
        sources[source, side].append((start, unit, angle, priority))
        offset = (at - float(slot["center_deg"]) + 180) % 360 - 180 + float(slot["width_deg"]) / 2
        targets[item].append((offset, width, priority))
        units.append(unit)
    if slots.keys() != targets.keys():
        return {}

    def ascending(entries):
        return all(a[-1] < b[-1] for a, b in zip(entries, entries[1:]))

    def close(x, y):
        return math.isclose(x, y, rel_tol=1e-8, abs_tol=1e-6)

    matched, ordered = 0, 0
    reserve = Counter()
    largest_shift = 0.
    for (key, side), entries in sources.items():
        bank, row = banks[key], counts.get(key, {})
        total = int(row[side]) if counts else len(entries)
        pad = float(row.get(side + "_offset", "0"))
        origin = float(bank[side + "_start_deg"])
        step = float(bank[side + "_width_deg"]) / total
        entries.sort()
        ordered += ascending(entries)
        consistent = (int(bank[side + "_total"]) == total and int(bank[side + "_visible"]) == len(entries)
                      and 0 <= pad <= total - len(entries) and close(float(bank[side + "_offset"]), pad)
                      and all(close(a, pad + n) and close(w, step)
                              and close((b - origin - step * a + 180) % 360 - 180, 0)
                              for n, (a, w, b, _) in enumerate(entries)))
        matched += consistent
        if consistent and total > len(entries):
            after = total - len(entries) - pad
            reserve["balanced" if close(pad, after) else "trailing_only" if close(pad, 0)
                    else "leading_only" if close(after, 0) else "asymmetric"] += 1
            largest_shift = max(largest_shift, abs(pad - after) * step / 2)
    tiled, priority_ok, weights = 0, 0, []
    for key, entries in targets.items():
        entries.sort()
        priority_ok += ascending(entries)
        total = float(slots[key]["width_deg"])
        if not 0 < total < 180:
            return {}
        step = total / len(entries)
        tiled += all(close(start, j * step) and close(width, step) for j, (start, width, _) in enumerate(entries))
        weights.append(total / units[0])
    result = {"source_arcs_with_links": len(sources), "consistent_source_arcs": matched,
              "item_slots": len(slots), "equally_tiled_item_slots": tiled}
    if ranked:
        result.update(source_arcs_in_supplied_order=ordered, item_slots_in_supplied_order=priority_ok)
    if reserve and matched == len(sources):
        result["unlinked_space"] = {**reserve, "largest_visible_midpoint_shift_deg": round(largest_shift, 5)}
    if projection := declared_projection(package, tables):
        result["declared_layout"] = projection
    if (matched == len(sources) and tiled == len(slots) and math.isclose(min(units), max(units), rel_tol=1e-7)
            and math.isclose(min(weights), max(weights), rel_tol=1e-7)):
        result["item_total_in_source_units"] = round(weights[0], 7)
        result["per_edge_by_degree"] = {str(n): round(weights[0] / n, 7)
                                        for n in sorted({len(v) for v in targets.values()})}
    return result


def _symbol_counts(values):
    # NS, ns and N.S. differ in typography, not in the number of tests.
    # Stars must remain distinct. Do not extend this to free-form labels.
    return Counter("NS" if v[0] != "*" else v for v in values if _MARK.fullmatch(v))


def _display_mark_check(package, labels):
    """Compare an explicit per-group display column present in both input and output.

    An identical copy is a declaration, not independent scientific support.
    Do not deduce cutoffs or recipient groups from the rendered counts.
    """
    def declared(folder):
        tables = [(fields, rows) for _, fields, rows in _tables(folder, display_columns=True)
                  if "display_mark" in fields]
        if len(tables) != 1:
            return {}
        fields, rows = tables[0]
        key = _single(fields, _PATTERNS | {"signature", "direction_pattern", "dir", "group_id"})
        if key is None or not 2 <= len(rows) <= 1024 or _single(fields, _ITEMS) is not None:
            return {}
        col = fields.index("display_mark")
        groups = {}
        for row in rows:
            ident, mark = row[key].strip(), row[col].strip()
            if not ident or ident in groups or not _MARK.fullmatch(mark):
                return {}
            groups[ident] = mark
        return groups

    entries = declared(package / "example_output")
    if not entries or entries != declared(package / "example_input"):
        return {}
    supplied = _symbol_counts(entries.values())
    observed = _symbol_counts(v.strip() for v in labels)
    if (sum(observed.values()) != len(entries) or observed == supplied
            or not any("*" in s for s in observed)):
        return {}
    return {"display_mark_check": {"groups": len(entries), "supplied": dict(supplied),
            "pdf": dict(observed), "different_bins_at_least": sum((supplied - observed).values()),
            "check": "输入与导出表的 display_mark 相同，PDF 独立标记总数相同但分档不同。核对实际绘图调用是否绕过了显示列、重新计算了分档，或另有图例。保留原始统计值，逐组检查再决定。"}}


def _export_marks(edge_table, edges, exports):
    """Join an explicit pattern label export only via unambiguous signed groups.

    Many renderers preserve the input long form and write the annotations in
    a separate summary. Do not infer cutoffs from p-values or count repeated
    per-member strings as independent tests.
    """
    _, fields, rows = edge_table
    item = _single(fields, _ITEMS)
    pattern = _single(fields, _PATTERNS)
    if item is None or pattern is None:
        return {}
    by_item = {}
    for row in rows:
        key, group = row[item].strip(), row[pattern].strip()
        if not group or group != by_item.setdefault(key, group):
            return {}
    signatures = defaultdict(set)
    for (key, source), sign in edges.items():
        signatures[key].add((source, sign))
    by_group = {}
    for key, current in signatures.items():
        if by_group.setdefault(by_item[key], current) != current:
            return {}
    if len({frozenset(v) for v in by_group.values()}) != len(by_group):
        return {}
    sizes = Counter(by_item.values())
    options = []
    for name, keys, records in exports:
        if name == edge_table[0] or len(records) != len(sizes) or fields[pattern] not in keys:
            continue
        label = _single(keys, _SYMBOLS)
        if label is None or _single(keys, _PATTERNS) is None:
            continue
        ident = keys.index(fields[pattern])
        marks = {r[ident].strip(): r[label].strip() for r in records}
        if marks.keys() != sizes.keys() or not all(not m or _MARK.fullmatch(m) for m in marks.values()):
            continue
        counts = [keys.index(k) for k in ("n_items", "n_members", "n_overlap") if k in keys]
        if any(r[i].strip() != str(sizes[r[ident].strip()]) for r in records for i in counts):
            continue
        options.append(marks)
    return options[0] if len(options) == 1 else {}


def _summarize(edges, marks, actual, labels, export_marks=None, painted=None):
    items = defaultdict(set)
    for (item, source), sign in edges.items():
        items[item].add((source, sign))
    if not 12 <= len(items) <= 8000 or not 2 <= len({s for _, s in edges}) <= 64:
        return {}
    distinct = {_label_key(name) for name in items}
    if len(distinct) != len(items) or not all(any(c.isalpha() for c in key) for key in distinct):
        return {}
    printed = Counter(_label_key(v) for v in labels)
    counts = {"input_items": len(items), "input_signed_links": len(edges),
              "input_patterns": len({frozenset(v) for v in items.values()}),
              "names_matched_in_pdf": len(distinct & printed.keys()),
              "exported_signed_links": len(actual),
              "signed_links_matched_in_export": sum(actual.get(k) == v for k, v in edges.items())}
    counts.update(paint_counts(distinct, painted))
    symbols = marks or export_marks
    if (symbols and not any(_MARK.fullmatch(v) for v in distinct)
            and all(not v or _MARK.fullmatch(v) for v in symbols.values())):
        supplied = _symbol_counts(symbols.values())
        measured = _symbol_counts(printed.elements())
        counts["input_marked_patterns" if marks else "export_marked_patterns"] = sum(supplied.values())
        counts.update(pdf_mark_strings=sum(measured.values()), mark_counts_agree=(supplied == measured))
    return counts


def _angular_evidence(exports, edges, marks, runs, center):
    """Test baselines against this renderer's exported slots, never paper pixels.

    Only accept the explicitly named angular schema. A matching label can
    also occur in a heading, so count unique occupied slots, not occurrences.
    """
    table = next(((fields, rows) for name, fields, rows in exports if name == "preview.items.tsv"), None)
    if not table or not {"item", "center_deg", "width_deg"} <= set(table[0]):
        return {}
    fields, rows = table
    # A projected ring has circular data coordinates and elliptical page
    # coordinates. The physical text baseline must point back to its own cell.
    aspect = 1.
    for file, columns, rows_out in exports:
        if file == "preview.sources.tsv" and "body_aspect" in columns:
            values = {float(v[columns.index("body_aspect")]) for v in rows_out}
            if len(values) != 1:
                return {}
            aspect = values.pop()
            if not .8 <= aspect <= 1.25:
                return {}
    item, angle, width = (fields.index(k) for k in ("item", "center_deg", "width_deg"))
    by_name = defaultdict(set)
    for (name, source), sign in edges.items():
        by_name[name].add((source, sign))
    if len(rows) != len(by_name) or {r[item] for r in rows} != by_name.keys():
        return {}
    slots = {_label_key(r[item]): (float(r[angle]), float(r[width]), frozenset(by_name[r[item]]))
             for r in rows}
    if (len(slots) != len(rows) or any(not (0 <= a < 360 and 0 < w < 180) for a, w, _ in slots.values())
            or any(_MARK.fullmatch(key) for key in slots)):
        return {}
    # Cut the circular list on a group boundary, so a group can straddle north.
    ring = sorted(slots.values(), key=lambda row: row[0])
    for i, (a, w, _) in enumerate(ring):
        last, other, _ = ring[i - 1]
        if (a - last) % 360 < (w + other) / 2 - 1e-6:
            return {}
    seam = next((i for i, (_, _, group) in enumerate(ring) if group != ring[i - 1][2]), None)
    intervals = {}
    if seam is not None and marks:
        ordered = ring[seam:] + ring[:seam]
        for i, (a, w, group) in enumerate(ordered):
            if i and group == ordered[i - 1][2]:
                intervals[group][1] = (a + w / 2) % 360
            elif group in intervals:
                intervals.clear()  # A repeated, disconnected group is ambiguous.
                break
            else:
                intervals[group] = [(a - w / 2) % 360, (a + w / 2) % 360]
    names, aligned = set(), set()
    rays = []
    for run in runs:
        key = _label_key(run["text"])
        bearing = _ray(run, center)
        if bearing is None:
            continue
        if aspect != 1.:
            a = math.radians(bearing)
            bearing = math.degrees(math.atan2(math.sin(a), aspect * math.cos(a))) % 360
        if key in slots:
            names.add(key)
            a, w, _ = slots[key]
            if abs((bearing - a + 180) % 360 - 180) <= w / 2 + 1e-4:
                aligned.add(key)
        elif _MARK.fullmatch(key):
            rays.append((key, bearing))
    result = {"name_rays_measured": len(names), "name_rays_in_own_slot": len(aligned)}
    if (intervals and intervals.keys() == marks.keys() and len(rays) * len(intervals) <= 2_000_000
            and all(not v or _MARK.fullmatch(v) for v in marks.values())):
        located = defaultdict(list)
        for key, bearing in rays:
            here = [sig for sig, (start, end) in intervals.items()
                    if (bearing - start) % 360 <= (end - start) % 360]
            if len(here) == 1:
                located[here[0]].append(key)
        result.update(mark_rays_measured=len(rays), marked_groups_in_place=sum(
            bool(v) and _symbol_counts(located[group]) == _symbol_counts([v])
            for group, v in marks.items()))
    return result


def _input_coverage(pdf, labels, runs, center, expected_edges=None, painted=None):
    rays = defaultdict(list)
    if runs and center is not None:
        for run in runs:
            if (bearing := _ray(run, center)) is not None:
                rays[_label_key(run["text"])].append(bearing)
    return signed_input(pdf.parent.parent / "example_input", labels, rays=rays, pdf=pdf,
                        preview=pdf.with_suffix(".png"), expected_edges=expected_edges, painted=painted)


def membership_evidence(pdf: Path, labels: list[str], *, runs=None, center=None, painted=None) -> dict:
    """Return bounded aggregate diagnostics only for a comparable pair of tables."""
    try:
        pdf = pdf.absolute()
        package = pdf.parent.parent
        if (pdf != package / "example_output/preview.pdf" or package.name != "package"
                or pdf.resolve(strict=True) != pdf or not pdf.is_file() or not 1 <= len(labels) <= 10000):
            return {}
        exports = [t for t in _tables(pdf.parent) if _single(t[1], _ITEMS) is not None
                   or _single(t[1], _PATTERNS) is not None or t[0] == "preview.sources.tsv"]
        links = [(table, a) for table in exports if (a := _long(*table[1:]))]
        if not links:
            # Copied result matrices do not attest to rendered edges. We can
            # still measure names on the page against a corroborated input.
            summary = _input_coverage(pdf, labels, runs, center, painted=painted)
            summary.update(_display_mark_check(package, labels))
            if summary.get("source_order_from_pattern_signs") and painted:
                try:
                    source = _tables(package / "example_input", display_columns=True, row_limit=20000)
                    profile = _member_export(source, exports, painted)
                except (KeyError, TypeError, ValueError, IndexError, ArithmeticError):
                    profile = {}
                if profile:
                    summary["signed_label_styles"] = profile
            return summary
        if len(links) != 1:
            return {}
        edge_table, actual = links[0]
        candidates = []
        matrix = None
        inputs = list(_tables(package / "example_input"))
        original_inputs = inputs.copy()
        bound_matrix, extra = _active_inputs(package, inputs)
        for name, fields, rows in inputs:
            if name == "members.tsv":
                matrix = _matrix(fields, rows)
                if matrix:
                    candidates.append(matrix)
            elif edges := _long(fields, rows):
                candidates.append((edges, {}))
        # A derivation table and the active matrix may describe the very same
        # edges. Only the contract identifies which table drives the plot and
        # carries its ranks and marks. Do not let an exact auxiliary copy hide
        # a changed direction or missing edge in the required input.
        if bound_matrix:
            if not matrix:
                return {}
            candidates = [matrix]
        # A package may contain both a selection universe and the plotted
        # subset. Use an exact match, never the closest of several options.
        exact = [(edges, marks) for edges, marks in candidates if edges == actual]
        matches = exact or candidates
        if len(matches) != 1:
            return {}
        edges, marks = matches[0]
        if not exact:
            # Report a mismatch only for strongly overlapping identifiers.
            # Do not associate unrelated source tables with a drawing.
            common = len(edges.keys() & actual.keys())
            if common < .8 * max(len(edges), len(actual)):
                return {}
        export_marks = _export_marks(edge_table, actual, exports) if exact and not marks else {}
        summary = _summarize(edges, marks, actual, labels, export_marks, painted)
        if summary and exact and painted:
            try:
                profile = _signed_styles(original_inputs, edges, painted)
            except (KeyError, ValueError, IndexError, TypeError, ArithmeticError):
                profile = {}
            if profile:
                summary["signed_label_styles"] = profile
        if summary and extra:
            summary["non_rendering_columns_in_matrix"] = extra
            if exact and (unused := unbound_style_fields(package, original_inputs)):
                summary["unbound_style_candidates"] = unused
        if summary and exact and bound_matrix and painted:
            try:
                styles = _label_styles(package, inputs, painted)
            except (OSError, TypeError, ValueError, KeyError, IndexError, ArithmeticError, StopIteration):
                styles = {}
            if styles:
                summary["pdf_label_styles"] = styles
        if summary and exact:
            try:
                ends = _endpoint_evidence(exports, inputs, edge_table, package)
            except (KeyError, TypeError, ValueError, IndexError, ArithmeticError):
                ends = {}
            if ends:
                summary["endpoint_allocation"] = ends
                paths = ribbon_evidence(pdf, edge_table)
                if paths:
                    summary["pdf_ribbons"] = paths
        if summary and exact:
            try:
                check = _angular_evidence(exports, edges, marks, runs, center) if runs and center is not None else {}
            except (KeyError, TypeError, ValueError, IndexError, ArithmeticError):
                check = {}
            if check:
                summary["angular_alignment"] = check
                if painted:
                    trace = _angular_evidence(exports, edges, marks, painted, center)
                    if trace and trace != check:
                        summary["painted_angular_alignment"] = trace
            else:
                # A matching long edge export need not include slot angles.
                # It must not suppress the independent PNG-to-PDF check.
                extra = _input_coverage(pdf, labels, runs, center, expected_edges=edges, painted=painted)
                for name in ("conditional_grid_alignment", "matched_direction_counts", "equal_total_item_width",
                             "input_item_weight", "input_endpoint_examples", "nested_selection_rows",
                             "directional_ids_cross_checked", "directions_cross_checked", "display_counts_from_matrix",
                             "pdf_cell_allocation", "items_by_net_sign", "whole_source_counts"):
                    if name in extra:
                        summary[name] = extra[name]
        return summary
    except (OSError, RuntimeError, TypeError, ValueError, IndexError):
        return {}
