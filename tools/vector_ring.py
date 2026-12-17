"""Conditional ring geometry read from a one-page vector drawing.

A regular band of separately filled, equal-width cells can survive a poor
bitmap downsample. Require the full size distribution of the current signed
groups before comparing gaps. Do not infer identifiers or accept a drawing.
"""
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import math

import numpy as np

from tools.ring_sectors import allocation_profile
from tools.radial_attachment import _alignment, _ray


def _rim_vertices(radii, angles, lo, hi):
    """Allow subdivided radial edges only when they really are straight sides.

    Some vector devices tessellate the two rays as well as the two arcs.
    Check every extra vertex in path order, including a side across the
    closing seam. Do not discard interior bends or infer missing corners.
    """
    rim = np.minimum(radii - lo, hi - radii) <= .04
    if rim.all():
        return angles
    corners = np.flatnonzero(rim)
    if len(corners) < 4:
        return None
    inner = radii[corners] - lo <= .04
    if min(inner.sum(), (~inner).sum()) < 2 or (inner != np.roll(inner, 1)).sum() != 2:
        return None
    for j, start in enumerate(corners):
        end = corners[(j + 1) % len(corners)]
        count = (end - start) % len(radii)
        if count <= 1:
            continue
        indices = (start + np.arange(count + 1)) % len(radii)
        diff = np.diff(radii[indices])
        if (not (np.all(diff > 0) or np.all(diff < 0))
                or np.ptp(angles[indices]) > math.degrees(.025 / hi)):
            return None
    return angles[rim]


def _gap_classes(values, tolerance, min_short, min_long):
    """Find two populations without using the requested number of groups."""
    if len(values) < min_short + min_long:
        return None
    ordered = np.sort(values)
    i = int(np.argmax(np.diff(ordered))) + 1
    short, long = ordered[:i], ordered[i:]
    if (len(short) < min_short or len(long) < min_long or long[0] - short[-1] < 4 * tolerance
            or max(np.ptp(short), np.ptp(long)) > max(3 * tolerance, .1 * np.median(long))):
        return None
    return short, long


def _dividers(gaps, tolerance):
    """Only isolate side-dependent spacing if both arcs independently support it."""
    a, b = sorted(np.argsort(gaps)[-2:])
    sides = (gaps[a+1:b], np.r_[gaps[b+1:], gaps[:a]])
    fits = [_gap_classes(v, tolerance, 4, 2) for v in sides]
    if all(fit is not None for fit in fits):
        (small_a, large_a), (small_b, large_b) = fits
        small = np.r_[small_a, small_b]
        low = min(large_a[0], large_b[0])
        # Don't interpret arbitrary irregular gaps, or a different cell pitch
        # on each side, as two stable families of group boundaries.
        if (np.ptp(small) <= max(3*tolerance, .1*np.median(small))
                and low - small.max() >= 4*tolerance
                and max(large_a[0], large_b[0]) - min(large_a[-1], large_b[-1])
                > max(4*tolerance, .05*low)):
            return gaps > (small.max() + low) / 2, True
    fit = _gap_classes(np.sort(gaps)[:-2], tolerance, 8, 4)
    if fit is None:
        return None, False
    short, long = fit
    return gaps > (short[-1] + long[0]) / 2, False


def _band(polygons, group_sizes):
    # Each radial cell has two circular boundaries. A constant centre and
    # two tight radii must explain all its vertices, not just bounding boxes.
    centroids = np.array([pts.mean(axis=0) for pts in polygons])
    origin = np.linalg.lstsq(np.c_[2 * centroids, np.ones(len(centroids))],
                             (centroids ** 2).sum(axis=1), rcond=None)
    if origin[2] != 3:
        return None
    x, y, _ = origin[0]
    rs = np.hypot(*(centroids - [x, y]).T)
    radius = float(np.median(rs))
    if not 30 < radius <= 4000 or np.ptp(rs) > max(.06, .001 * radius):
        return None
    spans, boundaries = [], []
    for points in polygons:
        dx, dy = (points - [x, y]).T
        r = np.hypot(dx, dy)
        lo, hi = r.min(), r.max()
        if hi - lo < .08 or hi - lo > .2 * radius:
            return None
        angles = np.degrees(np.arctan2(dx, -dy))
        angles = angles[0] + (angles - angles[0] + 180) % 360 - 180
        angles = _rim_vertices(r, angles, lo, hi)
        if angles is None:
            return None
        left, right = float(angles.min()), float(angles.max())
        spans.append(((left + right) / 2 % 360, left % 360, right % 360))
        boundaries.append((lo, hi))
    if np.max(np.ptp(boundaries, axis=0)) > .08:
        return None
    spans.sort()
    centers, starts, ends = np.array(spans).T
    widths = (ends - starts) % 360
    tolerance = math.degrees(.025 / radius)
    if (np.min(widths) <= tolerance * 4 or np.max(widths) > 30
            or np.ptp(widths) > max(.02 * np.mean(widths), 2 * tolerance)):
        return None
    gaps = (np.roll(starts, -1) - ends) % 360
    if not np.isclose(np.sum(widths + gaps), 360, atol=.01):
        return None
    # Fit the gap classes without moving any boundary to make the requested
    # number of groups. The two large openings are a separate class.
    breaks, split = _dividers(gaps, tolerance)
    if breaks is None:
        return None
    group = np.roll(breaks, 1).cumsum() % int(breaks.sum())
    if sorted(Counter(group).values()) != sorted(group_sizes):
        return None
    positions = [dict(start_deg=a, end_deg=b, center_deg=c, group_index=int(g))
                 for (c, a, b), g in zip(spans, group)]
    profile = allocation_profile({"positions": positions, "confidence": 1}, [radius, radius],
                                 separate_group_gaps=split)
    if not profile:
        return None
    return positions, profile, radius, (x, y)


def _occupied_cells(positions, measured, radius):
    """Upper bound only. No identities, cyclic order or fitted group mapping required.

    Allow for R's rounded direction matrices as well as vector vertex precision.
    Count ambiguous hits in *every* possible cell to favour the candidate.
    """
    angles = np.sort([float(v) for v, _ in measured])
    if len(angles) != len(positions) or not np.all((angles >= 0) & (angles < 360)):
        return {}
    angles = np.r_[angles-360, angles, angles+360]
    tol = max(.065, math.degrees(.025/radius))
    starts = np.array([p["start_deg"] for p in positions])
    widths = (np.array([p["end_deg"] for p in positions]) - starts) % 360
    if min(widths) <= 2*tol:
        return {}
    seen = (np.searchsorted(angles, starts+widths+tol, side="right") -
            np.searchsorted(angles, starts-tol, side="left"))
    return {"cells": len(positions), "measured_names": len(measured),
            "cells_with_possible_ray": int(np.count_nonzero(seen)),
            "cells_with_multiple_rays": int(np.count_nonzero(seen > 1)),
            "allowance_deg": round(tol, 5)}


def _axis_convention(positions, measured, radius, occupied, current):
    """Try the standard compass/math conversion, only as a falsifiable diagnostic.

    Compare against the very same measured band. Require both a unique
    compatible cyclic assignment after reflection and a real loss of
    occupied slots on the page. Never feed this fit into the actual counts.
    """
    n = len(positions)
    if (not 24 <= n == len(measured) <= 3000 or not occupied
            or occupied["cells_with_possible_ray"] >= .95 * n
            or current.get("best_rays_over_cells", 0) >= .95 * n):
        return {}
    converted = [((90 - a) % 360, sign) for a, sign in measured]
    alternative = _alignment(positions, converted, min(radius / .025, 10000))
    if (alternative.get("ordered_pattern_fits") != 1 or alternative.get("best_rays_over_cells") != n
            or alternative["best_median_offset_deg"] > .15 * alternative["median_slot_step_deg"]):
        return {}
    return {"transform": "(90 - angle) modulo 360", "hypothetical_aligned": n,
            "median_error_deg": alternative["best_median_offset_deg"]}


def _net_order(measured, fit):
    """Report the clockwise net-value runs only for a unique full alignment.

    Start at the transition into the positive block, not the top of the page.
    Multiple blocks of either side do not support this comparison.
    """
    if (fit.get("ordered_pattern_fits") != 1 or fit.get("best_rays_over_cells") != len(measured)
            or not measured):
        return {}
    nets = [sum(v) for _, v in sorted(measured)]
    starts = [i for i, v in enumerate(nets) if v > 0 and nets[i-1] <= 0]
    if len(starts) != 1:
        return {}
    start, = starts
    walk = nets[start:] + nets[:start]
    levels = [v for i, v in enumerate(walk) if not i or v != walk[i-1]]
    if not 3 <= len(levels) <= 25 or len(levels) != len(set(levels)):
        return {}
    return {"clockwise_net_levels": levels}


def vector_allocation(pdf: Path, names, signatures, rays, *, painted=None) -> dict:
    """Measure separation and alignment, abstaining on uncertain or multiple bands."""
    if not isinstance(pdf, Path) or not 24 <= len(names) == len(signatures) <= 3000:
        return {}
    try:
        if (pdf.resolve(strict=True) != pdf or pdf.stat().st_nlink != 1
                or not 0 < pdf.stat().st_size <= 16 << 20):
            return {}
        import pymupdf
        by_style = defaultdict(list)
        with pymupdf.open(pdf) as doc:
            if doc.page_count != 1:
                return {}
            for path in doc[0].get_cdrawings():
                parts = path["items"]
                if (path["type"] not in ("f", "fs") or not 3 <= len(parts) <= 100
                        or any(row[0] != "l" for row in parts) or path["fill_opacity"] < .2):
                    continue
                style = (path["fill"], path["fill_opacity"])
                by_style[style].append(parts)
        frequency = Counter(signatures)
        match = None
        for shapes in by_style.values():
            if len(shapes) != len(names):
                continue
            polygons = [np.asarray([line[1] for line in lines] +
                                   ([lines[-1][2]] if lines[0][1] != lines[-1][2] else [])) for lines in shapes]
            located = _band(polygons, frequency.values())
            if located:
                if match:
                    return {}
                match = located
        if not match:
            return {}
        positions, profile, radius, center = match
        counts = [sum(n for sig, n in frequency.items() if (sum(sig) > 0) == side) for side in (True, False)]
        groups = [sum((sum(sig) > 0) == side for sig in frequency) for side in (True, False)]
        if profile["cells_per_side"] == counts and profile["groups_per_side"] == groups:
            assignment = "positive_first"
        elif profile["cells_per_side"] == counts[::-1] and profile["groups_per_side"] == groups[::-1]:
            assignment = "nonpositive_first"
        else:
            assignment = "different_partition"
        if counts == counts[::-1] and groups == groups[::-1] and assignment != "different_partition":
            assignment = "symmetric"
        report = {k: v for k, v in profile.items() if k in (
            "break_centres_deg", "cells_per_side", "groups_per_side", "observed_offset_from_opposite_deg",
            "cell_count_term_deg", "group_gap_term_deg", "residual_deg", "median_inner_gap_deg",
            "median_group_gap_deg", "group_gap_by_side_deg", "unequal_spacing_term_deg",
            "residual_after_spacing_deg")}
        report["count_partition"] = assignment
        # For same-drawing layout trials only. Do not compare occupancy
        # across different grids, including a changed absolute rotation.
        fingerprint = [(round(p["start_deg"], 4), round(p["end_deg"], 4)) for p in positions]
        report["grid_id"] = sha256(repr(fingerprint).encode("ascii")).hexdigest()[:20]
        identifiers = [v.replace("\u2212", "-") for v in names]
        if len(set(identifiers)) != len(names):
            return report
        # Treat each extraction as a whole. Do not combine partial readings
        # or choose the more flattering result when both are measurable.
        basis = "pdf_lines"
        if painted and not (rays and all(len(rays.get(k, ())) == 1 for k in identifiers)):
            rays = defaultdict(list)
            basis = "paint_runs"
            for run in painted:
                if (angle := _ray(run, center)) is not None:
                    rays[run["text"].replace("\u2212", "-")].append(angle)
        if rays and all(len(rays.get(k, ())) == 1 for k in identifiers):
            measured = [(rays[k][0], sig) for k, sig in zip(identifiers, signatures)]
            if occupancy := _occupied_cells(positions, measured, radius):
                report["radial_occupancy"] = {"text_basis": basis, **occupancy}
            fit = _alignment(positions, measured, min(radius / .025, 10000))
            if fit:
                report["conditional_name_alignment"] = {"text_basis": basis, **fit}
                report.update(_net_order(measured, fit))
            if hint := _axis_convention(positions, measured, radius, occupancy, fit):
                report["angle_convention_probe"] = hint
        return report
    except (OSError, KeyError, RuntimeError, ImportError, AttributeError, TypeError, ValueError, IndexError,
            ArithmeticError, np.linalg.LinAlgError):
        return {}


def occupancy_summary(match):
    """Comparable full measurements only, never convert missing evidence into zero."""
    if not isinstance(match, dict):
        return {}
    layout = match.get("pdf_cell_allocation")
    if not isinstance(layout, dict):
        return {}
    evidence = layout.get("radial_occupancy")
    key = layout.get("grid_id")
    if (not isinstance(evidence, dict) or not isinstance(key, str) or len(key) != 20
            or any(ch not in "0123456789abcdef" for ch in key)):
        return {}
    n, measured, covered = (evidence.get(k) for k in ("cells", "measured_names", "cells_with_possible_ray"))
    total = match.get("input_items")
    basis = evidence.get("text_basis")
    if (not all(type(i) is int for i in (n, measured, covered, total))
            or not 24 <= n == measured == total <= 3000 or not 0 <= covered <= n
            or basis not in ("pdf_lines", "paint_runs")):
        return {}
    return {"grid_id": key, "cells_measured": n, "possible_radial_slots": covered, "ray_basis": basis}
