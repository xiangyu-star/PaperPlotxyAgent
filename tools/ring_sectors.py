"""Estimate repeated cells in a fitted annulus from visible separators only.

The counts describe a band of similar fills, never labels, data identities or
the population behind a chart. Abstain when profiles disagree or lack detail.
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np
from PIL import Image


def _measure(mask: np.ndarray, circumference: float, include_positions: bool):
    """Measure circular runs, including a possible cell crossing the top."""
    starts = np.flatnonzero(mask & ~np.roll(mask, 1))
    if len(starts) < 12 or mask.mean() < .35:
        return None
    stops = np.flatnonzero(~mask & np.roll(mask, 1))
    if stops[0] < starts[0]:
        stops = np.roll(stops, -1)
    widths = (stops - starts) % len(mask)
    gaps = (np.roll(starts, -1) - stops) % len(mask)
    cell, gap = np.median(widths), np.median(gaps)
    # Oversampling cannot supply evidence for cells below raster resolution.
    if cell * circumference / len(mask) < 2.3 or gap < 2:
        return None
    error = np.abs(widths / cell - 1)
    if error.max() > .55 or np.quantile(error, .95) > .28:
        return None
    # Require recurring fine separators. Wide interruptions may be blank
    # gaps or other colours. Their meaning cannot be inferred from pixels.
    wide = gaps > max(2.3 * gap, gap + 3)
    if wide.mean() > .40 or np.quantile(np.abs(gaps[~wide] - gap), .95) > max(2, .5 * gap):
        return None
    # The first group starts at the first clockwise cell after a wide gap.
    # A uniformly divided ring has one group and no privileged boundary.
    indices = np.sort((np.flatnonzero(wide) + 1) % len(starts))
    if not len(indices):
        indices = np.array([0])
    start = float(starts[indices[0]] / len(mask))
    # Within one source pixel of north a boundary may jitter across zero.
    # Align these circularly equivalent profiles before comparing them.
    if starts[indices[-1]] >= len(mask) * (1 - 1 / circumference):
        indices = np.r_[indices[-1] - len(starts), indices[:-1]]
        start = 0.
    counts = tuple(np.diff(np.r_[indices, indices[0] + len(starts)]).tolist())
    # A transition lies halfway between two samples. Preserve both observed
    # edges, including the cell that may cross the angular seam.
    edges = None
    if include_positions:
        edges = np.roll(np.column_stack((starts, stops)), -int(indices[0]), axis=0) - .5
    return (counts, float(error.mean()), start, float(cell), float(gap)), edges


def _cell_positions(edges, counts, n, rx, ry):
    """Return the consensus bearings, or no positions if any cell is ambiguous."""
    # Profiles with the same counts may start on opposite sides of north.
    # Pick a representative starting edge using circular distance, then
    # reindex only when the rotation preserves the measured group pattern.
    def delta(values):
        return (values + n / 2) % n - n / 2

    anchors = np.array([profile[0, 0] for profile in edges])
    reference = edges[np.abs(delta(anchors[:, None] - anchors)).sum(axis=1).argmin()]
    boundaries = np.zeros(len(reference), dtype=bool)
    boundaries[np.cumsum((0,) + counts[:-1])] = True
    aligned = []
    for profile in edges:
        offset = int(np.abs(delta(profile[:, 0] - reference[0, 0])).argmin())
        if len(counts) > 1 and not np.array_equal(np.roll(boundaries, -offset), boundaries):
            continue
        aligned.append(reference + delta(np.roll(profile, -offset, axis=0) - reference))

    # Measure every edge separately. Extrapolating even a well-fitted pitch
    # would accumulate angular error around a long track.
    consensus = np.median(aligned, axis=0)
    starts, ends = consensus.T
    widths = (ends - starts) % n
    pitch = (np.roll(starts, -1) - starts) % n
    if not np.isclose(pitch.sum(), n) or np.any(widths >= pitch) or np.any(widths <= 0):
        return []
    tolerance = np.maximum(1., .30 * widths[:, None])
    support = (np.abs(aligned - consensus) <= tolerance).sum(axis=0)
    if np.any(support < .7 * len(edges)):
        return []

    angles = np.column_stack((starts, starts + widths / 2, ends)) * (2 * np.pi / n)
    bearings = np.degrees(np.arctan2(rx * np.sin(angles), ry * np.cos(angles)))
    rows = []
    for group, size in enumerate(counts, 1):
        for offset in range(1, size + 1):
            start, center, end = np.round(bearings[len(rows)], 3) % 360
            rows.append({"cell_index": len(rows) + 1, "group_index": group,
                         "index_in_group": offset, "start_deg": float(start),
                         "center_deg": float(center), "end_deg": float(end)})
    return rows


def allocation_profile(cells: dict, radii: list, *, separate_group_gaps=False) -> dict:
    """Compare two large breaks to an equal-cell angular allocation.

    This is a conditional measurement of the drawing, never an inference
    about data identity or whether the author anchored a break explicitly.
    Distances are measured in the unstretched circle to avoid ellipse bias.
    Only a vector caller that has resolved two tight side-specific gap
    populations may request the separate spacing term.
    """
    positions = cells.get("positions")
    if not positions or len(positions) < 24 or cells.get("confidence", 0) < .8:
        return {}
    rx, ry = radii
    angles = np.radians([[x["start_deg"], x["end_deg"]] for x in positions])
    start, end = np.degrees(np.arctan2(ry * np.sin(angles), rx * np.cos(angles))).T % 360
    width = (end - start) % 360
    groups = np.array([x["group_index"] for x in positions])
    after_group = groups != np.roll(groups, -1)
    gaps = (np.roll(start, -1) - end) % 360
    if (after_group.sum() < 6 or (~after_group).sum() < 8 or np.any(width <= 0)
            or not np.isclose((width + gaps).sum(), 360, atol=.02)):
        return {}
    ranked = np.argsort(-gaps)
    a, b, third = ranked[:3]
    if not (after_group[a] and after_group[b] and gaps[b] >= max(4., 2.5 * gaps[third])):
        return {}
    centres = (end + gaps / 2) % 360
    # Report the first break closest to north, not the widest of two
    # nearly equal breaks, which can switch order with antialiasing.
    if abs((centres[b] + 180) % 360 - 180) < abs((centres[a] + 180) % 360 - 180):
        a, b = b, a
    observed = (centres[b] - centres[a]) % 360 - 180
    if abs(observed) > 65:
        return {}
    interior = after_group.copy()
    interior[[a, b]] = False
    step = float(width.mean() + gaps[~after_group].mean())
    extra = float(gaps[interior].mean() - gaps[~after_group].mean())
    if extra <= 0 or (not separate_group_gaps and
                      np.quantile(gaps[interior], .9) > 1.5 * np.quantile(gaps[interior], .1)):
        return {}
    idx = np.arange(len(groups))
    along = (idx - a - 1) % len(groups) < (b - a) % len(groups)
    counts = [int(mask.sum()) for mask in (along, ~along)]
    blocks = [int(after_group[mask].sum()) for mask in (along, ~along)]
    if min(counts) < 6 or min(blocks) < 2:
        return {}
    # Half the difference between the two occupied spans equals the
    # separation of the two break centres minus half a revolution.
    cell_term = .5 * (counts[0] - counts[1]) * step
    block_term = .5 * (blocks[0] - blocks[1]) * extra
    predicted = cell_term + block_term
    spacing = {}
    if separate_group_gaps:
        # Replace all interior separators by their pooled mean, preserving
        # their total span. Only the allocation of that span changes. Keep
        # residual_deg relative to the common-spacing model for all callers.
        left, right = (gaps[interior & m] for m in (along, ~along))
        if min(len(left), len(right)) < 2:
            return {}
        pooled = float(gaps[interior].mean())
        effect = .5 * float((left - pooled).sum() - (right - pooled).sum())
        spacing = {"group_gap_by_side_deg": [round(float(x.mean()), 3) for x in (left, right)],
                   "unequal_spacing_term_deg": round(effect, 2),
                   "residual_after_spacing_deg": round(float(observed - predicted - effect), 2)}
    return {
        **spacing,
        "break_centres_deg": [round(float(centres[i]), 2) % 360 for i in (a, b)],
        # The unoccupied interval in this band contains any adjacent
        # separators. It need not equal the painted width on a source band.
        "break_widths_deg": [round(float(gaps[i]), 3) for i in (a, b)],
        "median_cell_width_deg": round(float(np.median(width)), 3),
        "median_inner_gap_deg": round(float(np.median(gaps[~after_group])), 3),
        "median_group_gap_deg": round(float(np.median(gaps[interior])), 3),
        "mean_cell_pitch_deg": round(step, 3),
        "cells_per_side": counts, "groups_per_side": blocks,
        "observed_offset_from_opposite_deg": round(float(observed), 2),
        "equal_pitch_prediction_deg": round(predicted, 2),
        "cell_count_term_deg": round(cell_term, 2), "group_gap_term_deg": round(block_term, 2),
        "residual_deg": round(float(observed - predicted), 2),
        "scope": "Clockwise from top in the unstretched ring. First side follows the first break. "
                 "Break widths include flanking spaces on the measured band. The residual tests centre "
                 "separation only. It cannot validate endpoint weights, break widths or item identities.",
    }


def inspect_sectors(image: Image.Image, geometry: dict, *, include_positions=False) -> dict:
    """Inspect a PIL image and the corresponding result from inspect_ring.

    Confidence describes agreement of pixel measurements, not statistical
    confidence. The fitted ellipse is sampled at equal *parametric* angles
    so a stretched image still has equal-width cells in its source frame.

    With include_positions, report 1-based cell and group indices and image
    bearings clockwise from north in [0, 360). Rows follow the group sequence.
    A cell crossing north has start_deg > end_deg. Inconsistent boundaries
    suppress the position list without invalidating the aggregate estimates.
    """
    absent = {"available": False, "confidence": 0.0}
    if include_positions:
        absent["positions"] = []
    if not geometry or not geometry.get("available"):
        return {**absent, "reason": "no_fitted_ring"}
    w, h = image.size
    try:
        x_pct, y_pct = map(float, geometry["center_pct_xy"])
        cx, cy = x_pct * w / 100 - .5, y_pct * h / 100 - .5
        rx, ry = map(float, geometry["radii_px_xy"])
    except (KeyError, TypeError, ValueError):
        return {**absent, "reason": "invalid_geometry"}
    if (not np.isfinite([cx, cy, rx, ry]).all() or min(rx, ry) < 36
            or rx > min(cx + 1, w - cx) or ry > min(cy + 1, h - cy)):
        return {**absent, "reason": "cropped_or_small_ring"}

    if "A" in image.getbands() or "transparency" in image.info:
        rgba = image.convert("RGBA")
        image = Image.new("RGB", image.size, "white")
        image.paste(rgba, mask=rgba.getchannel("A"))
    rgb = np.asarray(image if image.mode == "RGB" else image.convert("RGB"))
    rim = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
    background = np.median(rim, axis=0).astype(np.float32)
    radius = (rx * ry) ** .5
    n = int(np.clip(6 * np.pi * radius, 1024, 16384))
    theta = np.arange(n) * (2 * np.pi / n)
    dx, dy = rx * np.sin(theta), -ry * np.cos(theta)
    votes = defaultdict(list)
    edge_profiles = defaultdict(list)
    for fraction in np.arange(.50, 1.017, .008):
        # Average across several radii to suppress JPEG noise and aliasing.
        strip = np.linspace(fraction - .008, fraction + .008, 9)[:, None]
        x = np.rint(cx + dx * strip).astype(np.int32).clip(0, w - 1)
        y = np.rint(cy + dy * strip).astype(np.int32).clip(0, h - 1)
        pixels = rgb[y, x].mean(axis=0, dtype=np.float32)
        contrast = np.max(np.abs(pixels - background), axis=1)
        if np.count_nonzero(contrast >= 18) < .35 * n:
            continue
        # Use the darker or lighter foreground half to estimate the fill,
        # so fine antialiased separators cannot shift it toward the canvas.
        fill = np.median(pixels[contrast >= np.median(contrast)], axis=0)
        strength = np.max(np.abs(fill - background))
        if strength < 18:
            continue
        distance = np.max(np.abs(pixels - fill), axis=1) / strength
        distance = (np.roll(distance, 1) + 2 * distance + np.roll(distance, -1)) / 4
        for threshold in (.25, .32, .40):
            result = _measure(distance < threshold, 2 * np.pi * radius * fraction, include_positions)
            if result is not None:
                (counts, error, start, width, gap), edges = result
                votes[counts].append((fraction, threshold, error, start, width, gap))
                if include_positions:
                    edge_profiles[counts].append(edges)

    # Demand reproducibility of the entire group sequence, not just the sum.
    supported = []
    for counts, observations in votes.items():
        profiles = np.array(observations)
        radii = np.unique(profiles[:, 0])
        thresholds = np.unique(profiles[:, 1])
        if len(radii) >= 3 and len(thresholds) >= 2:
            supported.append((len(observations), counts, profiles))
    if not supported:
        return {**absent, "reason": "no_stable_cell_pattern"}
    supported.sort(key=lambda item: item[0], reverse=True)
    support, counts, profiles = supported[0]
    if len(supported) > 1 and supported[1][0] >= .6 * support:
        return {**absent, "reason": "competing_cell_patterns"}

    fraction, _, error, start, width, gap = np.median(profiles, axis=0)
    bearing = np.degrees(np.arctan2(rx * np.sin(2 * np.pi * start), ry * np.cos(2 * np.pi * start)))
    report = {
        "available": True,
        "confidence": round(float((1 - error) * min(.99, .75 + .025 * support)), 3),
        "estimated_cells": sum(counts),
        "estimated_groups": len(counts),
        "group_counts": list(counts),
        "first_group_start_deg": round(float(bearing), 2) % 360 if len(counts) > 1 else None,
        "evidence": {
            "radius_fraction": round(float(fraction), 3),
            "matching_radii": len(np.unique(profiles[:, 0])),
            "matching_thresholds": len(np.unique(profiles[:, 1])),
            "mean_relative_width_error": round(float(error), 3),
            "median_cell_deg_unstretched": round(float(360 * width / n), 3),
            "median_separator_deg_unstretched": round(float(360 * gap / n), 3),
        },
    }
    if include_positions:
        report["positions"] = _cell_positions(edge_profiles[counts], counts, n, rx, ry)
        if not report["positions"]:
            report["position_reason"] = "inconsistent_boundaries"
    return report
