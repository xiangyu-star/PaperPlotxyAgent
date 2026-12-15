"""Project signed membership inputs onto the declared two-bank scale independently of R.

These are checks of current inputs and exported coordinates. An internally
consistent drawing can still use the wrong rule for its publication.
"""
from collections import Counter
import json
import math
from pathlib import Path


def _near(left, right):
    return math.isclose(float(left), right, rel_tol=1e-9, abs_tol=1e-6)


def _same_angle(left, right):
    return _near((float(left) - right + 180) % 360 - 180, 0)


def _project(spec, names, counts, slots, banks):
    keys = spec["source_keys"]
    if (not isinstance(keys, list) or not 2 <= len(keys) <= 12 or len(set(keys)) != len(keys)
            or set(keys) != banks.keys() or (counts and counts.keys() != banks.keys())
            or not names or names.keys() != slots.keys()):
        return {}
    columns = {k for k in next(iter(names.values()))
               if k not in {"item", "mark", "emphasis"} and not k.startswith("rank.")}
    if columns != set(keys):
        return {}
    anchor = spec.get("bearing_anchor", "center")
    controls = {row["name"]: row["default"] for row in spec["parameters"]}
    weight, short, long, angle = (controls[k] for k in ("item_weight", "source_gap", "group_gap", "bearing"))
    if (len(controls) != len(spec["parameters"]) or anchor not in ("center", "start")
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in (weight, short, long, angle))
            or not (0 < weight <= 1e7 and 0 <= short < 360 and 0 <= long < 360 and abs(angle) <= 360)):
        return {}

    # Preserve matrix order on ties. Missing membership sorts after both signs.
    rows = [[], []]
    visible = Counter()
    for item, row in names.items():
        values = [int(row[k]) for k in keys]
        signature = tuple({1: 0, -1: 1, 0: 2}[value] for value in values)
        if not any(values):
            return {}
        score = sum(values)
        rows[int(score <= 0)].append((score == 0, -abs(score), signature, item))
        visible.update((key, value) for key, value in zip(keys, values) if value)
    for group in rows:
        group.sort(key=lambda row: row[:3])
    amounts = [len(group) for group in rows]
    patterns = [len({row[2] for row in group}) for group in rows]
    groups = patterns[0] + patterns[1] + 2
    sides = ("positive", "negative")
    arcs = [[], []]
    for j, side in enumerate(sides):
        for key in (keys if not j else reversed(keys)):
            connected = visible[key, -1 if j else 1]
            total = int(counts[key][side]) if counts else connected
            if not connected <= total <= 1e12:
                return {}
            if total:
                arcs[j].append((key, total, connected))
    if not all(arcs) or not all(rows):
        return {}
    totals = [sum(entry[1] for entry in part) for part in arcs]
    remaining = 360 - long * groups - short * (len(names) + sum(map(len, arcs)) - groups)
    unit = remaining / (sum(totals) + weight * len(names))
    if not 0 < unit < 360:
        return {}
    cell = weight * unit
    spans = [total * unit + short * (len(part) - 1) for total, part in zip(totals, arcs)]
    cursor = angle - (spans[0] / 2 if anchor == "center" else 0)
    centres, good_sources, good_items = [], 0, 0
    for j, side in enumerate(sides):
        centres.append((cursor + spans[j] / 2) % 360)
        for key, total, connected in arcs[j]:
            b = banks[key]
            length = total * unit
            good_sources += (int(b[side + "_total"]) == total and int(b[side + "_visible"]) == connected
                             and _same_angle(b[side + "_start_deg"], cursor)
                             and _near(b[side + "_width_deg"], length))
            cursor += length + short
        cursor -= short
        previous = None
        for _, _, signature, item in rows[j]:
            cursor += long if previous != signature else short
            slot = slots[item]
            good_items += (_same_angle(slot["center_deg"], cursor + cell / 2) and _near(slot["width_deg"], cell))
            cursor += cell
            previous = signature
        cursor += long

    # The two half source widths cancel in a centre-to-centre comparison.
    # Each extra pattern replaces one within-pattern gap by a group gap.
    item_term = (amounts[0] - amounts[1]) * (cell + short) / 2
    group_term = (patterns[0] - patterns[1]) * (long - short) / 2
    if not _same_angle(centres[1] - centres[0], 180 + item_term + group_term):
        return {}
    result = {
        "items_by_side": amounts, "patterns_by_side": patterns, "totals_by_side": totals,
        "first_start_deg": round((centres[0] - spans[0] / 2) % 360, 5),
        "source_spans_deg": [round(x, 5) for x in spans],
        "source_centres_deg": [round(x, 5) for x in centres],
        "departure_from_180_deg": {"item_counts": round(item_term, 5), "pattern_counts": round(group_term, 5),
                                   "combined": round(item_term + group_term, 5)},
        "source_arcs": sum(map(len, arcs)), "matching_source_arcs": good_sources,
        "item_slots": len(names), "matching_item_slots": good_items,
    }
    return result


def _specification(package: Path) -> dict:
    """Read a single bounded, local contract without following links."""
    try:
        path = package / "backend_contract.json"
        if (not path.is_file() or path.resolve() != path or path.stat().st_nlink != 1
                or not 0 < path.stat().st_size <= 1024**2):
            return {}
        spec = json.loads(path.read_bytes())
        return spec if isinstance(spec, dict) else {}
    except (OSError, ValueError, RecursionError, RuntimeError):
        return {}


def primary_matrix(package: Path, fields: list[str]) -> bool:
    """Resolve duplicate input representations only for an explicit matrix contract."""
    spec = _specification(package)
    inputs = spec.get("routine_input")
    keys = spec.get("source_keys")
    if (not isinstance(keys, list) or not 2 <= len(keys) <= 12 or not all(isinstance(k, str) for k in keys)
            or not isinstance(inputs, list) or not all(isinstance(t, dict) for t in inputs)):
        return False
    candidates = [t for t in inputs if t.get("role") == "signed_membership"
                  or t.get("path") == "example_input/members.tsv"]
    columns = ["item", *keys]
    return (len(candidates) == 1 and candidates[0].get("required") is True
            and candidates[0].get("path") == "example_input/members.tsv"
            and candidates[0].get("role") == "signed_membership"
            and candidates[0].get("columns") == columns and fields[:len(columns)] == columns)


def declared_projection(package: Path, tables: dict) -> dict:
    """Read only bounded current-case data. Never send input identifiers or contract text to a critic."""
    try:
        spec = _specification(package)
        if not isinstance(spec.get("parameters"), list):
            return {}
        totals = package / "example_input/totals.tsv"
        if "totals.tsv" not in tables and (totals.is_symlink() or totals.exists()):
            return {}

        def by_id(file, key):
            rows = tables[file]
            by_name = {r[key]: r for r in rows}
            if len(by_name) != len(rows):
                raise ValueError("Ambiguous row identity")
            return by_name

        return _project(spec, by_id("members.tsv", "item"),
                        by_id("totals.tsv", "source") if "totals.tsv" in tables else {},
                        by_id("preview.items.tsv", "item"), by_id("preview.sources.tsv", "source"))
    except (OSError, TypeError, ValueError, KeyError, IndexError, RecursionError, RuntimeError, ArithmeticError):
        return {}
