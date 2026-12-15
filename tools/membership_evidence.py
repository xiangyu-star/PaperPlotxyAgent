"""Count reproducible labels and signed relationships. Never grade or alter data.

The only comparison here is between this task's plotting input, its emitted
tables and its PDF. No inference about the paper's unavailable measurements.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
import re

from tools.layer_evidence import _tables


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
    keys = [(i, name) for i, name in enumerate(fields[1:], 1) if name not in {"mark", "emphasis"}]
    if (not 2 <= len(keys) <= 12 or len({r[0] for r in rows}) != len(rows)
            or not all(r[0].strip() and r[0] == r[0].strip() for r in rows)):
        return None
    edges, marks = {}, {}
    for row in rows:
        pattern = tuple(row[i] for i, _ in keys)
        if not set(pattern) <= {"-1", "0", "1"} or not any(x != "0" for x in pattern):
            return None
        for (_, source), value in zip(keys, pattern):
            if value != "0":
                edges[row[0], source] = int(value)
        if "mark" in fields:
            mark = row[fields.index("mark")].strip()
            if mark != marks.setdefault(pattern, mark):
                return None
    return edges, marks


def _label_key(text):
    # Standard R PDF devices may represent a hyphen with a mathematical minus.
    return text.strip().replace("\u2212", "-")


def _symbol_counts(values):
    # NS, ns and N.S. differ in typography, not in the number of tests.
    # Stars must remain distinct. Do not extend this to free-form labels.
    return Counter("NS" if v[0] != "*" else v for v in values if _MARK.fullmatch(v))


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


def _summarize(edges, marks, actual, labels, export_marks=None):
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
    symbols = marks or export_marks
    if (symbols and not any(_MARK.fullmatch(v) for v in distinct)
            and all(not v or _MARK.fullmatch(v) for v in symbols.values())):
        supplied = _symbol_counts(symbols.values())
        measured = _symbol_counts(printed.elements())
        counts["input_marked_patterns" if marks else "export_marked_patterns"] = sum(supplied.values())
        counts.update(pdf_mark_strings=sum(measured.values()), mark_counts_agree=(supplied == measured))
    return counts


def membership_evidence(pdf: Path, labels: list[str]) -> dict:
    """Return bounded aggregate diagnostics only for a comparable pair of tables."""
    try:
        pdf = pdf.absolute()
        package = pdf.parent.parent
        if (pdf != package / "example_output/preview.pdf" or package.name != "package"
                or pdf.resolve(strict=True) != pdf or not pdf.is_file() or not 1 <= len(labels) <= 10000):
            return {}
        exports = [t for t in _tables(pdf.parent) if _single(t[1], _ITEMS) is not None
                   or _single(t[1], _PATTERNS) is not None]
        links = [(table, a) for table in exports if (a := _long(*table[1:]))]
        if len(links) != 1:
            return {}
        edge_table, actual = links[0]
        candidates = []
        for name, fields, rows in _tables(package / "example_input"):
            if name == "members.tsv":
                matrix = _matrix(fields, rows)
                if matrix:
                    candidates.append(matrix)
            elif edges := _long(fields, rows):
                candidates.append((edges, {}))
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
        return _summarize(edges, marks, actual, labels, export_marks)
    except (OSError, RuntimeError, TypeError, ValueError, IndexError):
        return {}
