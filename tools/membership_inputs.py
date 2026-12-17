"""Translate a verified signed selection into the two literal renderer inputs.

The caller identifies the selection, display rule, source order, directions,
annotation evidence and final styling. No discoveries are made from the paper,
reference image, filenames or statistical thresholds.
"""
from __future__ import annotations

from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path

from tools import membership_order as order, membership_plot as backend


def schema():
    common = order.schema()["properties"]
    fields = {k: common[k] for k in ("item", "source", "direction", "source_levels", "positive", "negative")}
    string = common["item"] | {"description": "Exact column name."}
    tsv = {"type": "string", "minLength": 1, "maxLength": 256}
    fields["table"] = {**tsv, "description": "Full signed selection TSV under _work, including undisplayed items."}
    required = list(fields)
    fields["display"] = {**tsv, "description": "Displayed edge TSV, same columns. Retains its first item order."}
    fields["minimum_degree"] = {"type": "integer", "minimum": 1, "maximum": 12,
                                "description": "Only if the verified rule is membership in at least this many sources."}
    fields["patterns"] = {"type": "object", "properties": {
        "table": tsv, "count": string, "mark": string,
        "columns": {"type": "array", "items": string, "minItems": 2, "maxItems": 12,
                    "description": "Direction headers in source_levels order. Defaults to source_levels."},
        "absent": {"type": "string", "maxLength": 256, "description": "Literal missing direction, default empty."}},
        "required": ["table", "count", "mark"], "additionalProperties": False,
        "description": "One row per displayed signature, observed item count and literal annotation. No inference."}
    fields["emphasis"] = {"type": "array", "items": tsv, "maxItems": 5000,
                           "description": "Exact final displayed items after ALL source conditions, not candidates."}
    return {"type": "object", "properties": fields, "required": required, "additionalProperties": False,
            "description": "After settings, call separately to create missing members.tsv and totals.tsv from "
                           "verified long tables. Supply display, minimum_degree or both for an exact cross-check. "
                           "Never overwrites data. Verify ordering separately with native_order."}


def _strings(values, count):
    return (isinstance(values, list) and len(values) == count
            and all(isinstance(v, str) and 0 < len(v) <= 256 and v.strip()
                    and not any(c in v for c in "\r\n\t\0") for v in values)
            and len(set(values)) == count)


def _read_tsv(work, name, columns, sources):
    path = order._prepared_path(work, name)
    raw = backend._read(path, 8 << 20)
    stamp = sha256(raw.encode()).hexdigest()
    if sources.setdefault(path, stamp) != stamp:
        raise ValueError("A source TSV changed. Retry on stable inputs.")
    try:
        return order._table(raw, columns, source=True)
    except csv.Error as exc:
        raise ValueError("Check TSV quotes and row lengths.") from exc


def _members(rows, args, n):
    indices = {v: i for i, v in enumerate(args["source_levels"])}
    directions = {args["positive"]: "1", args["negative"]: "-1"}
    signs = {}
    for row in rows:
        item = row[args["item"]]
        index = indices.get(row[args["source"]])
        sign = directions.get(row[args["direction"]])
        if index is None or sign is None or not item.strip() or len(item) > 256:
            raise ValueError("Unknown source, direction or invalid item. Verify the complete field mapping.")
        if item not in signs:
            signs[item] = ["0"] * n
        if signs[item][index] != "0":
            raise ValueError("Duplicate or conflicting item/source pair. Resolve it against the method first.")
        signs[item][index] = sign
    return {key: tuple(values) for key, values in signs.items()}


def _annotations(work, args, counts, sources):
    spec = args["patterns"]
    rules = schema()["properties"]["patterns"]
    if (not isinstance(spec, dict) or not set(rules["required"]) <= spec.keys() <= rules["properties"].keys()):
        raise ValueError("Provide the pattern table, observed count and final mark fields.")
    headers = spec.get("columns", args["source_levels"])
    n = len(args["source_levels"])
    if not _strings(headers, n) or not _strings([*headers, spec["count"], spec["mark"]], n + 2):
        raise ValueError("Use distinct direction, count and mark columns in source order.")
    absent = spec.get("absent", "")
    if not isinstance(absent, str) or len(absent) > 256 or absent in (args["positive"], args["negative"]):
        raise ValueError("Specify a distinct literal absent value.")
    decode = {args["positive"]: "1", args["negative"]: "-1", absent: "0"}
    marks = {}
    for row in _read_tsv(work, spec["table"], [*headers, spec["count"], spec["mark"]], sources):
        sig = tuple(decode.get(row[col]) for col in headers)
        if sig not in counts or sig in marks:
            raise ValueError("Unexpected or repeated direction pattern. Check ordered columns and absence values.")
        if row[spec["count"]] != str(counts[sig]):
            raise ValueError("Pattern count must equal all displayed items with this signature, not degree or edges.")
        mark = row[spec["mark"]]
        if len(mark) > 80:
            raise ValueError("Literal marks are limited to 80 characters.")
        marks[sig] = mark
    if marks.keys() != counts.keys():
        raise ValueError("Supply exactly one annotation row per displayed direction pattern.")
    return marks


def _convert(work, keys, args, sources):
    rules = schema()
    if not isinstance(args, dict) or not set(rules["required"]) <= args.keys() <= rules["properties"].keys():
        raise ValueError("Specify the full selection and direction mapping for prepare_inputs.")
    n = len(keys)
    columns = [args[k] for k in ("item", "source", "direction")]
    if (not _strings(columns, 3) or not _strings(args["source_levels"], n)
            or not _strings([args["positive"], args["negative"]], 2)):
        raise ValueError("Check the three columns, distinct direction values and source_levels in source_keys order.")
    if "display" not in args and "minimum_degree" not in args:
        raise ValueError("Supply a displayed edge table or a verified minimum_degree. Use 1 only for all items.")
    def relation(path):
        return _members(_read_tsv(work, path, columns, sources), args, n)

    full = relation(args["table"])
    if {i for row in full.values() for i, v in enumerate(row) if v != "0"} != set(range(n)):
        raise ValueError("Every declared source must occur in the full selection.")
    shown = None
    if "minimum_degree" in args:
        d = args["minimum_degree"]
        if type(d) is not int or not 1 <= d <= n:
            raise ValueError("Use an integer minimum_degree from 1 to the number of sources.")
        shown = {key: row for key, row in full.items() if n - row.count("0") >= d}
    if "display" in args:
        subset = relation(args["display"])
        if any(full.get(k) != v for k, v in subset.items()):
            raise ValueError("Displayed rows must retain every selected source and sign for each displayed item.")
        if shown is not None and shown != subset:
            raise ValueError("Displayed item set differs from the stated minimum_degree. Recheck selection.")
        shown = subset
    if not 1 <= len(shown) <= 5000:
        raise ValueError("Expected 1–5000 displayed items.")
    counts = Counter(shown.values())
    marks = _annotations(work, args, counts, sources) if "patterns" in args else {}
    emphasis = args.get("emphasis", [])
    if (not isinstance(emphasis, list) or len(emphasis) > len(shown)
            or not _strings(emphasis, len(emphasis)) or not set(emphasis) <= shown.keys()):
        raise ValueError("Supply unique final emphasis items from the display, after source-specific filters.")
    selected = set(emphasis)
    mixed = sum("1" in shown[k] and "-1" in shown[k] for k in selected)
    rows = []
    for item, sig in shown.items():
        row = {"item": item, **dict(zip(keys, sig))}
        if "emphasis" in args:
            row["emphasis"] = int(item in selected)
        if marks:
            row["mark"] = marks[sig]
        rows.append(row)
    totals = [{"source": k, "positive": sum(row[i] == "1" for row in full.values()),
               "negative": sum(row[i] == "-1" for row in full.values())} for i, k in enumerate(keys)]
    return {"members.tsv": order._tsv(rows), "totals.tsv": order._tsv(totals)}, {
        "selection_edges": sum(r["positive"] + r["negative"] for r in totals),
        "items": len(shown), "visible_edges": sum(n - r.count("0") for r in shown.values()),
        "patterns": len(counts), "patterns_joined": len(marks), "source_totals": totals,
        "emphasized": len(selected), "emphasized_mixed": mixed}


def prepare_inputs(work: Path, skill: Path, args, *, trial=False):
    """Stage both tables together only on a compatible, unpopulated or identical profile."""
    if work.name != "_work" or work.resolve(strict=True) != work:
        raise ValueError("Expected the active case work directory.")
    folder = work / "membership_trial/package" if trial else work.parent / "package"
    inp = folder / "example_input"
    if not inp.is_dir() or inp.resolve() != inp:
        raise ValueError("Initialize this renderer with settings first.")
    contract = folder / "backend_contract.json"
    spec = backend._read(contract)
    keys = json.loads(spec).get("source_keys")
    if (not isinstance(keys, list) or not backend.same_chord_geometry(
            backend._read(folder / "plot.R"), backend.profile_source(skill))):
        raise ValueError("Initialize settings first. For customized geometry, keep existing inputs and use trial_only.")
    backend._vector("source_keys", keys, len(keys))
    sources = {}
    tables, report = _convert(work, keys, args, sources)
    updates = {}
    for name, value in tables.items():
        path = inp / name
        if path.exists() or path.is_symlink():
            if backend._read(path, 8 << 20) != value:
                raise ValueError(f"Existing {name} differs. No changes. Preserve the original and reconcile explicitly.")
        else:
            updates[name] = value.encode("utf8")
    if (backend._read(contract) != spec or any(sha256(backend._read(p, 8 << 20).encode()).hexdigest() != h
                                               for p, h in sources.items())):
        raise ValueError("Inputs changed during preparation. No tables installed.")
    if updates:
        backend._install(inp, updates)
    return {"ok": True, "trial_only": trial, "created": sorted(updates), **report,
            "next": "Counts and joins checked only. Confirm final styles (including mixed directions), source "
                    "totals, row/tie order, padding and end widths. Use native_order for a verified compatible "
                    "circlize call. Render, compare and review separately."}
