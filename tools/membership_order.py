"""Carry an explicitly supplied long-table order into a signed R renderer.

No publication code is run. The native library sees integer surrogates and
weights only. The caller is responsible for identifying the final input order,
including the tie rule, padding convention and drawing order in the method.
"""
from __future__ import annotations

from collections import Counter
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import subprocess
import tempfile

from tools import membership_plot as backend
from tools.script_process import run_script


def schema():
    flags = {"type": "boolean"}
    string = {"type": "string", "minLength": 1, "maxLength": 256}
    props = {
        "table": {**string, "description": "Ordered displayed edges only. UTF-8 TSV in this case, e.g. "
                  "_work/inputs/edges.tsv or jobs/<current case>/_work/inputs/edges.tsv."},
        "item": {**string, "description": "Item column name in that table."},
        "source": {**string, "description": "Source column name."},
        "direction": {**string, "description": "Sign column name."},
        "source_levels": {"type": "array", "items": string, "minItems": 2, "maxItems": 12,
                          "description": "Original source values in the exact order of source_keys."},
        "positive": {**string, "description": "Positive direction value as written."},
        "negative": {**string, "description": "Negative direction value as written."},
        "item_ties": {"type": "string", "enum": ["members", "first_edge", "direction_then_source"],
                      "description": "For identical signatures retain matrix row order, first edge, or first "
                                     "edge after a stable positive-then-negative bank and source-level sort."},
        "link_sort": flags, "link_decreasing": flags,
        "padding": {"type": "string", "enum": ["half_remainder_self", "none"],
                    "description": "Use half_remainder_self only for trailing hidden self rows with two "
                                   "equal endpoints and self.link=2. Use none when every link is visible."},
    }
    required = list(props)
    props["source_row_order"] = {"type": "string", "enum": ["as_supplied", "character_ascending"],
        "description": "After a sort conflict, resolve from the original column type. character_ascending "
                       "stably sorts ASCII source blocks only. as_supplied keeps the verified table order. "
                       "This has no effect on source_keys. Check item_ties separately."}
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False,
            "description": "Apply a verified circlize edge order only when links paint in input order. "
                           "Requires the two existing TSVs. Updates ranks, tied row order, offsets and "
                           "link_order together. Never infers a method or changes a sign, count or mark."}


def _table(text, columns, *, source=False):
    # Package tables are literal TSV, matching the standalone R reader (quote="").
    # A separate source table may use a consistently quoted header (e.g. R fwrite).
    text = text.lstrip("\ufeff")
    quoted = source and all(re.fullmatch(r'"[^"\r\n]+"', token)
                            for token in text.partition("\n")[0].rstrip("\r").split("\t"))
    rows = csv.reader(io.StringIO(text, newline=""), delimiter="\t", strict=True,
                      quoting=csv.QUOTE_MINIMAL if quoted else csv.QUOTE_NONE)
    fields = next(rows, [])
    if (not set(columns) <= set(fields) or not 1 <= len(fields) <= 64 or len(set(fields)) != len(fields)
            or any(not x or "\0" in x for x in fields)):
        raise ValueError("Check the ordered TSV column names and the two active input headers.")
    data = []
    for r in rows:
        if (len(r) != len(fields) or len(data) >= 60000
                or any(any(c in a for c in "\0\r\n\t") for a in r)):
            raise ValueError("Invalid or oversized literal TSV.")
        data.append(dict(zip(fields, r)))
    if not data:
        raise ValueError("Expected nonempty TSVs.")
    return data


def _tsv(rows):
    text = io.StringIO(newline="")
    writer = csv.DictWriter(text, fieldnames=list(rows[0]), delimiter="\t", lineterminator="\n",
                            quoting=csv.QUOTE_NONE, quotechar=None)
    writer.writeheader()
    writer.writerows(rows)
    return text.getvalue()


def _validated(work, args):
    props = schema()["properties"]
    if not isinstance(args, dict) or not set(schema()["required"]) <= args.keys() <= props.keys():
        raise ValueError("Supply all native_order fields, including the sign values and tie rule.")
    for key, value in args.items():
        rule = props[key]
        if (("enum" in rule and value not in rule["enum"])
                or (rule["type"] == "boolean" and type(value) is not bool)
                or (rule["type"] == "string" and (not isinstance(value, str) or not 0 < len(value) <= 256))):
            raise ValueError("Invalid native_order field: " + key)
    if args["positive"] == args["negative"] or len({args[k] for k in ("item", "source", "direction")}) != 3:
        raise ValueError("Specify distinct direction values and three distinct fields.")
    return _prepared_path(work, args["table"])


def _prepared_path(work, path_text):
    if not isinstance(path_text, str) or not 0 < len(path_text) <= 256 or any(c in path_text for c in ":\x00"):
        raise ValueError("Use a relative TSV path inside the current _work.")
    rel = Path(path_text.replace("\\", "/"))
    if rel.parts[:1] == ("jobs",):
        if (work.parent.parent.name != "jobs" or work.name != "_work"
                or rel.parts[:3] != ("jobs", work.parent.name, "_work")):
            raise ValueError("The edge table must belong to the current case's _work directory.")
        rel = Path(*rel.parts[3:])
    elif rel.parts[:1] == ("_work",):
        rel = Path(*rel.parts[1:])
    if (rel.anchor or not 1 <= len(rel.parts) <= 4 or ".." in rel.parts or rel.suffix.lower() != ".tsv"
            or rel.parts[0].casefold() in {"jobs", "_work", "visual_audit", "membership_trial"}
            or rel.parts[0].casefold().startswith("repo")):
        raise ValueError("Use a prepared edge TSV under _work, outside repositories and past renders.")
    path = work / rel
    if path.resolve() != path or not path.is_relative_to(work):
        raise ValueError("Redirected edge table.")
    return path


def _encode(members, totals, ordered, spec, args):
    keys = spec["source_keys"]
    labels = args["source_levels"]
    if (not isinstance(labels, list) or not 2 <= len(labels) == len(keys) <= 12
            or not all(isinstance(s, str) and 0 < len(s) <= 256 for s in labels)
            or len(set(labels)) != len(labels) or len(set(keys)) != len(keys)
            or any(not backend._KEY.fullmatch(k) for k in keys)):
        raise ValueError("Map each original source once, in source_keys order.")
    weight = next((r["default"] for r in spec["parameters"] if r.get("name") == "item_weight"), 0)
    if type(weight) not in (float, int) or not 0 < weight <= 1e7:
        raise ValueError("Set a verified positive item_weight on the shared count scale first.")
    names = {r["item"]: i for i, r in enumerate(members)}
    sources = {s: i for i, s in enumerate(labels)}
    if (not 1 <= len(names) == len(members) <= 5000 or any(not g.strip() for g in names)
            or len(totals) != len(keys) or {r["source"] for r in totals} != set(keys)):
        raise ValueError("Check unique member and source identities in the current package.")
    n = len(keys)
    expected = {}
    for i, row in enumerate(members):
        signs = [row[k] for k in keys]
        if not set(signs) <= {"-1", "0", "1"} or not any(v != "0" for v in signs):
            raise ValueError("Check signed memberships.")
        for j, v in enumerate(signs):
            if v != "0":
                expected[i, j] = j + n * (v == "-1")
    edges = []
    direction = {args["positive"]: 0, args["negative"]: n}
    remaining = expected.copy()
    for r in ordered:
        i = names.get(r[args["item"]])
        j = sources.get(r[args["source"]])
        side = direction.get(r[args["direction"]])
        if i is None or j is None or side is None or remaining.pop((i, j), None) != j + side:
            raise ValueError("A duplicate, extra or differently signed edge was found. Preserve the verified data.")
        edges.append((i, j + side))
    if remaining:
        raise ValueError("The ordered table is missing visible edges. Supply exactly the displayed associations.")
    degree = Counter(i for i, _ in edges)
    active = Counter(s for _, s in edges)
    native = [("b"+str(s), "i"+str(i), 1, weight/degree[i]) for i, s in edges]
    counts = {r["source"]: r for r in totals}
    for s in range(n * 2):
        size = int(counts[keys[s % n]][("positive", "negative")[s // n]])
        if not active[s] <= size <= 10**12 or (size and not active[s]):
            raise ValueError("Use native layout for incompatible totals or unconnected banks.")
        extra = size - active[s]
        if extra:
            if args["padding"] != "half_remainder_self":
                raise ValueError("Unlinked counts require a verified padding convention.")
            native.append(("b"+str(s), "b"+str(s), extra/2, extra/2))
    order = range(len(members))
    if args["item_ties"] != "members":
        sequence = sorted(edges, key=lambda pair: pair[1]) if args["item_ties"] == "direction_then_source" else edges
        order = list(dict.fromkeys(i for i, _ in sequence))
    return edges, native, order


_NATIVE = '''
a <- read.delim("edges.tsv", stringsAsFactors=FALSE)
cfg <- jsonlite::read_json("flags.json")
res <- native_chord_order(a, cfg$link_sort, cfg$link_decreasing)
jsonlite::write_json(list(rank = res$links$placement_rank, paint = res$input_paint_order,
    offsets = as.list(res$leading_offsets), version = res$library_version),
    "order.json", auto_unbox = TRUE, digits = NA)
'''


def _compute(directory, skill, native, args, rscript, env):
    if not rscript:
        raise ValueError("Rscript and circlize are required to verify the native endpoint order.")
    source = backend._read(skill / "references/chord-endpoints.R", 65536)
    (directory / "prepare.R").write_text(source + "\n" + _NATIVE, encoding="utf8")
    with (directory / "edges.tsv").open("w", encoding="ascii", newline="") as out:
        writer = csv.writer(out, delimiter="\t", lineterminator="\n")
        writer.writerow(["from", "to", "value1", "value2"])
        writer.writerows(native)
    (directory / "flags.json").write_text(json.dumps({k: args[k] for k in ("link_sort", "link_decreasing")}))
    try:
        cmd = run_script([rscript, "--vanilla", "prepare.R"], cwd=str(directory), timeout=30, env=env)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Native endpoint check timed out. Nothing changed.") from exc
    if cmd.returncode:
        raise ValueError("Cannot confirm compatible ranks with installed circlize. Check the native layout. "
                         "Retain it if the ends require different priorities. Nothing changed.")
    return json.loads(backend._read(directory / "order.json", 2 << 20))


def _source_blocks(edges, n):
    blocks = []
    for _, s in edges:
        if not blocks or blocks[-1] != s % n:
            blocks.append(s % n)
        if len(blocks) > n:
            return None
    return blocks if len(set(blocks)) == len(blocks) == n else None


def _tie_delta(edges, members, keys):
    """Compare two common stable tie rules *within* each signed group, not across groups."""
    def sequence(rows):
        groups = {}
        for i in dict.fromkeys(i for i, _ in rows):
            signature = tuple(members[i][k] for k in keys)
            groups.setdefault(signature, []).append(i)
        return groups
    supplied = sequence(edges)
    by_bank = sequence(sorted(edges, key=lambda pair: pair[1]))
    return sum(a != b for sig, group in supplied.items() for a, b in zip(group, by_bank[sig]))


def apply_order(work, skill, args, rscript, env, *, trial=False, review_order=None):
    """Install layout metadata atomically only after an exact, signed join."""
    if work.name != "_work" or work.resolve(strict=True) != work:
        raise ValueError("Expected the active work directory.")
    folder = work / "membership_trial/package" if trial else work.parent / "package"
    source = _validated(work, args)
    files = ("main.R", "backend_contract.json", "plot.R", "example_input/members.tsv", "example_input/totals.tsv")
    originals = {name: backend._read(folder / name, 8 << 20) for name in files}
    profile = backend.profile_source(skill)
    if not backend.same_chord_geometry(originals["plot.R"], profile):
        raise ValueError("Apply native order before customizing plot.R outside the text layout blocks, "
                         "or keep the native method in your own code.")
    spec = json.loads(originals["backend_contract.json"])
    keys = spec["source_keys"]
    members = _table(originals[files[3]], ["item", *keys])
    totals = _table(originals[files[4]], ["source", "positive", "negative"])
    digest = sha256(source.read_bytes()).hexdigest() if source.stat().st_size <= 8 << 20 else ""
    text = backend._read(source, 8 << 20)
    try:
        ordered = _table(text, [args[k] for k in ("item", "source", "direction")], source=True)
    except csv.Error as exc:
        raise ValueError("Malformed quoting in the source edge TSV.") from exc
    edges, native, order = _encode(members, totals, ordered, spec, args)
    blocks = _source_blocks(edges, len(keys))
    choice = args.get("source_row_order")
    # Do not install conflicting ranks first and then issue a transient warning.
    # A read excerpt alone cannot establish factor levels or the caller's intent.
    if blocks and review_order and not choice:
        cue = review_order(work, args["source_levels"], blocks)
        if cue:
            return {"ok": False, "installed": False, "trial_only": trial, **cue,
                    "tie_positions_differ": _tie_delta(edges, members, keys),
                    "error": "Source row order is unresolved. No files changed. Recheck the original field "
                             "type and call native_order again with source_row_order=character_ascending "
                             "for a verified ascending character sort, or as_supplied for a verified existing "
                             "order. Keep source_levels in track order. For a separate stable sort by signed "
                             "source factor before pivoting to one row per member, check whether "
                             "item_ties=direction_then_source restores the first occurrence within each group."}
    if choice == "character_ascending":
        if not blocks or not all(level.isascii() for level in args["source_levels"]):
            raise ValueError("Use a prepared, sorted table for interleaved groups or locale-specific collation.")
        ordered = sorted(ordered, key=lambda row: row[args["source"]])
        edges, native, order = _encode(members, totals, ordered, spec, args)
        blocks = _source_blocks(edges, len(keys))
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        directory = Path(tmp)
        proof = _compute(directory, skill, native, args, rscript, env)
        n = len(keys)
        ranks = proof["rank"]
        if (not isinstance(ranks, list) or not all(type(v) is int for v in ranks)
                or sorted(ranks) != list(range(1, len(edges)+1))
                or proof["paint"] not in ("rank", "reverse_rank")):
            raise ValueError("Incomplete native priority mapping.")
        ranked = [[0]*n for _ in members]
        for (i, s), rank in zip(edges, ranks):
            ranked[i][s % n] = rank
        for row, priority in zip(members, ranked):
            for key, value in zip(keys, priority):
                row["rank."+key] = str(value)
        offsets = proof["offsets"]
        for r in totals:
            for j, side in enumerate(("positive", "negative")):
                s = keys.index(r["source"]) + j * n
                v = offsets["b"+str(s)] if int(r[side]) else 0
                if type(v) not in (float, int) or not 0 <= v <= int(r[side]):
                    raise ValueError("Invalid leading offset returned by the native layout.")
                r[side+"_offset"] = format(v, ".15g")
        pkg = directory / "package"
        pkg.mkdir()
        for name in files[:3]:
            (pkg / name).write_text(originals[name], encoding="utf8")
        backend.prepare(pkg, skill, changes={"link_order": proof["paint"]})
        updates = {name: backend._read(pkg / name) for name in files[:2]}
        updates[files[3]] = _tsv([members[i] for i in order])
        updates[files[4]] = _tsv(totals)
        if (any(backend._read(folder / name, 8 << 20) != value for name, value in originals.items())
                or text != backend._read(source, 8 << 20) or sha256(source.read_bytes()).hexdigest() != digest):
            raise ValueError("Source or renderer changed during the check. Nothing installed.")
        backend._install(folder, updates)
    return {"ok": True, "trial_only": trial, "visible_edges": len(edges), "items": len(members),
            **({"source_blocks": blocks} if blocks else {}),
            "source_row_order": choice or "as_supplied",
            "tie_positions_differ": _tie_delta(edges, members, keys),
            "effective_rows_sha256": sha256(_tsv(ordered).encode("utf8")).hexdigest(),
            "custom_text_layout_preserved": originals["plot.R"] != profile,
            "ordered_table_sha256": digest, "item_ties": args["item_ties"],
            "native_version": proof["version"], "padded_banks": len(native)-len(edges),
            "paint_order": proof["paint"], "next": "Only layout metadata and tie order were updated. "
            "Confirm the caller's edge sorting, tie and padding rules in the source. Render main.R again, "
            "verify both ends and obtain a fresh review."}
