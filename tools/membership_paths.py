"""Measure vector ribbon endpoints and traces against their signed-membership export.

This check is conditional on the declared device, coordinate and fill conventions.
It cannot infer the intended scientific mapping, reconstruct a hidden dataset,
or certify that a later layer has not obscured a path.
"""
from __future__ import annotations

from collections import defaultdict
import math
from pathlib import Path
import re

from tools.membership_layout_check import _specification


# Cairo records positions on a 1/256 point grid, then serializes the PDF.
# Compare points in physical units rather than relaxing a narrow sector by
# a user-chosen number of degrees. Skip positions below device resolution.
_TOL = .0042
_BIN = 4 * _TOL
_STEPS = 80  # signed-profile.R samples each side at 81 knots, including both ends.


def _point(angle, center, radius, aspect=1.):
    a = math.radians(angle)
    return center[0] + radius * math.sin(a), center[1] - radius * math.cos(a) / aspect


def _slot(point):
    return tuple(math.floor(c / _BIN) for c in point)


def _quadratic_trace(vertices, start, end, center, aspect, tension):
    """Check the renderer's sampled curve in page units. None means unresolved.

    Before the device projection, the endpoints are at the same radius. The
    control point lies on their perpendicular bisector, so projection onto
    the chord recovers the parameter t without a search over all knots.
    """
    origin = complex(*center)
    a, b = complex(*start) - origin, complex(*end) - origin
    delta = b - a
    dx, dy = delta.real, delta.imag * aspect
    length2 = dx * dx + dy * dy
    if length2 <= (2 * _TOL * max(1., aspect) * _STEPS) ** 2:
        return None
    control = (a + b) * (tension - .5)

    def knot(k):
        t = k / _STEPS
        return origin + (1 - t) ** 2 * a + 2 * (1 - t) * t * control + t * t * b

    previous = None
    last = -1
    for v in vertices:
        point = complex(*v)
        rel = point - origin - a
        idx = round(_STEPS * (rel.real * dx + rel.imag * aspect * dy) / length2)
        if not last < idx <= _STEPS or (previous is None and idx != 0) or abs(point - knot(idx)) > _TOL:
            return False
        # Cairo can discard points on straight portions. A chord that cuts
        # across the true curve must not count as the same sampled boundary.
        if idx > last + 1:
            segment = point - previous
            if not segment:
                return None
            for k in range(last + 1, idx):
                offset = knot(k) - previous
                t = min(1., max(0., (offset / segment).real))
                if abs(offset - t * segment) > _TOL:
                    return False
        last, previous = idx, point
    return last == _STEPS


def _paint_index(rows, keys, setting):
    if setting == "target":
        return list(range(len(rows)))
    if setting == "reverse":
        return list(reversed(range(len(rows))))
    if setting in ("rank", "reverse_rank"):
        ranks = [int(row["placement_rank"]) for row in rows]
        if len(set(ranks)) != len(rows) or min(ranks) <= 0:
            return None
        return sorted(range(len(rows)), key=ranks.__getitem__, reverse=setting == "reverse_rank")
    if setting == "source":
        return sorted(range(len(rows)), key=lambda i: (
            rows[i]["sign"] == "-1", keys.index(rows[i]["source"]), float(rows[i]["source_start"])))
    if setting == "narrow_last":
        # Tiny differences are lost in TSV serialization. Do not infer the
        # relative order of two nominally equal widths.
        return None
    return None


def _measure(rows, spec, page):
    p = {entry["name"]: entry["default"] for entry in spec["parameters"]}
    keys = spec["source_keys"]
    if (not isinstance(keys, list) or len(set(keys)) != len(keys) or not 2 <= len(keys) <= 12
            or p["show_links"] is not True or not .01 <= p["link_opacity"] <= 1
            or not .1 <= p["body_radius"] <= .46 or page.rotation
            or any(row["link_drawn"] != "TRUE" for row in rows)):
        return {}
    center = (page.rect.width / 2 + p["center_x_pt"], page.rect.height / 2 - p["center_y_pt"])
    radius = min(page.rect.width, page.rect.height) * p["body_radius"]
    aspect = p.get("body_aspect", 1.)
    if not (50 <= radius <= 4000 and all(math.isfinite(v) for v in center)
            and type(aspect) in (int, float) and .8 <= aspect <= 1.25):
        return {}
    # Undo only the known coordinate mapping for identifying boundary vertices.
    # Actual endpoints are still compared in physical page points.
    def radial_distance(point):
        return math.hypot(point[0] - center[0], (point[1] - center[1]) * aspect)
    radial_tol = _TOL * max(1., aspect)
    ends, colors, bins = [], [], defaultdict(list)
    for i, row in enumerate(rows):
        sign = {"1": "positive", "-1": "negative"}[row["sign"]]
        col = p[sign + "_colors"][keys.index(row["source"])]
        if not re.fullmatch("#[a-fA-F0-9]{6}", col):
            return {}
        colors.append(bytes.fromhex(col[1:]))
        a, w, b, v = (float(row[k + "_deg"]) for k in
                      ("source_fill_start", "source_fill_width", "target_fill_start", "target_fill_width"))
        if not (0 <= a < 360 and 0 <= b < 360 and 0 < w < 180 and 0 < v < 180):
            return {}
        pts = [_point(t, center, radius, aspect) for t in (a, b + v, b, a + w)]
        if min(math.dist(pts[0], pts[3]), math.dist(pts[1], pts[2])) <= 2 * _TOL:
            return {}
        ends.append(pts)
        bins[_slot(pts[2])].append(i)
    if max(map(len, bins.values())) > 8:
        return {}
    paint = _paint_index(rows, keys, p["link_order"])
    seen, sequence = set(), []
    endpoints = color = alpha = 0
    tension = p.get("link_tension")
    measure_shape = type(tension) in (int, float) and 0 <= tension <= 1
    sides = shape_matches = 0
    # The compact renderer traces a filled polygon from source start to
    # target end, target start and source end. Four boundary coordinates and
    # at least one interior vertex distinguish a link from an outer band.
    count = 0
    for shape in page.get_cdrawings():
        if shape["type"] not in {"f", "fs"} or not 5 <= len(shape["items"]) <= 256:
            continue
        lines = shape["items"]
        if any(s[0] != "l" for s in lines) or abs(radial_distance(lines[0][1]) - radius) > radial_tol:
            continue
        radii = [radial_distance(s[1]) for s in lines]
        if min(radii) >= radius - .02 or max(radii) > radius + radial_tol:
            continue
        rim = [j for j, r in enumerate(radii) if abs(r - radius) <= radial_tol]
        if len(rim) != 4:
            continue
        pts = [lines[j][1] for j in rim]
        count += 1
        x, y = _slot(pts[2])
        candidates = [i for xx in range(x - 1, x + 2) for yy in range(y - 1, y + 2)
                      for i in bins.get((xx, yy), ()) if math.dist(ends[i][2], pts[2]) <= _TOL
                      and math.dist(ends[i][1], pts[1]) <= _TOL]
        if len(candidates) != 1 or candidates[0] in seen:
            continue
        i = candidates[0]
        seen.add(i)
        sequence.append(i)
        matched = all(math.dist(x, y) <= _TOL for x, y in zip(ends[i], pts))
        endpoints += matched
        if (measure_shape and matched and rim[0] == 0 and rim[2] == rim[1] + 1
                and rim[3] == len(lines) - 1 and all(u[2] == v[1] for u, v in zip(lines, lines[1:]))):
            for k in (0, 2):
                vertices = (s[1] for s in lines[rim[k]:rim[k + 1] + 1])
                exact = _quadratic_trace(vertices, ends[i][k], ends[i][k + 1], center, aspect, tension)
                if exact is not None:
                    sides += 1
                    shape_matches += exact
        color += bytes(round(c * 255) for c in shape["fill"]) == colors[i]
        alpha += abs(shape["fill_opacity"] - p["link_opacity"]) <= .004
    # A raster, an unrelated renderer, a shifted override or ambiguous
    # boundaries do not justify a claim that missing matches are lost data.
    if len(seen) < .8 * max(count, len(rows)):
        return {}
    result = {"exported": len(rows), "boundary_paths": count, "unique_target_intervals": len(seen),
              "both_ends_match": endpoints, "source_color_matches_default": color,
              "opacity_matches_default": alpha}
    if paint is not None and count == len(rows) == len(seen):
        result["paint_positions_match_default"] = sum(i == j for i, j in zip(sequence, paint))
    if sides:
        result["curve_sides_checked"] = sides
        result["curve_sides_match_default"] = shape_matches
    return result


def ribbon_evidence(pdf: Path, edge_table) -> dict:
    """Report aggregate facts only for the explicit angular export and current PDF."""
    try:
        name, fields, rows = edge_table
        if (name != "preview.links.tsv" or not 2 <= len(rows) <= 5000
                or not {"source_fill_start_deg", "target_fill_start_deg", "link_drawn"} <= set(fields)
                or len(set(fields)) != len(fields) or rows[0][fields.index("link_drawn")] != "TRUE"
                or pdf.resolve(strict=True) != pdf or not 0 < pdf.stat().st_size <= 24 << 20):
            return {}
        spec = _specification(pdf.parent.parent)
        if not spec.get("source_keys") or not spec.get("parameters"):
            return {}
        import pymupdf
        with pymupdf.open(pdf) as doc:
            if doc.page_count == 1:
                return _measure([dict(zip(fields, row)) for row in rows], spec, doc[0])
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, IndexError,
            AttributeError, ArithmeticError, ImportError):
        pass
    return {}
