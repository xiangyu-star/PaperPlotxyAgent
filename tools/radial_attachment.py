"""Can the actual text rays point to the measured cells of the same drawing?

Without exported coordinates, identity is conditional on a structural hypothesis:
one cell per name, one contiguous arc per signed pattern and the same cyclic
reading order for names and cells. No order from a paper or a prior run is used.
"""
from collections import Counter
import math
from pathlib import Path

import numpy as np
from PIL import Image


def _ray(run, center):
    """Infer a ray from the text baseline, retaining inward-facing labels."""
    x0, y0, x1, y1 = run["bbox"]
    x, y = (x0 + x1) / 2 - center[0], (y0 + y1) / 2 - center[1]
    dx, dy = run["dir"]
    if not all(map(math.isfinite, (x, y, dx, dy))) or math.hypot(x, y) < 1:
        return None
    dot = x * dx + y * dy
    if not abs(dot) > .99 * math.hypot(x, y) * math.hypot(dx, dy):
        return None
    return (math.degrees(math.atan2(dx, -dy)) + 180 * (dot < 0)) % 360


def _alignment(positions, pattern_rays, radius):
    n = len(pattern_rays)
    if (not 24 <= n <= 3000 or len(positions) != n or not 100 <= radius <= 10000
            or len(set(v[0] for v in pattern_rays)) != n):
        return {}
    ordered = sorted(pattern_rays, key=lambda v: v[0])
    angles = np.array([a for a, _ in ordered], dtype=float)
    if not np.all((0 <= angles) & (angles < 360)):
        return {}
    signatures = [pattern for _, pattern in ordered]
    cells = sorted(positions, key=lambda row: row["center_deg"])
    groups = [row["group_index"] for row in cells]
    if (not 3 <= len(set(groups)) < n or sorted(Counter(groups).values()) !=
            sorted(Counter(signatures).values())):
        return {}
    centers = np.array([row["center_deg"] for row in cells], dtype=float)
    width = np.array([(row["end_deg"] - row["start_deg"]) % 360 for row in cells])
    spacing = np.diff(np.r_[centers, centers[0] + 360])
    pixel = math.degrees(1 / radius)
    if (not np.all((0 <= centers) & (centers < 360) & (width >= 2 * pixel) & (width < 45))
            or np.any(spacing + .05 * pixel < (width + np.roll(width, -1)) / 2)):
        return {}
    # Broad tolerance favours the candidate. Some adjacent cells may both
    # be plausible on the raster. Use an ordered one-to-one assignment.
    allowance = width / 2 + pixel
    changes = lambda ids: bytes(int(k != ids[j-1]) for j, k in enumerate(ids))
    slots, names = changes(groups), changes(signatures)
    if sum(slots) != len(set(groups)):
        return {}
    result = {"cells": n, "measured_names": n, "patterns": len(set(groups)),
              "ordered_pattern_fits": 0, "cell_tolerance_deg": round(pixel, 4)}
    # Match cyclic boundary words. If no rotation fits, there is no supported
    # unique name-to-cell correspondence. Do not make one up by nearest angle.
    doubled = names + names[:-1]
    start = doubled.find(slots)
    best = None
    while start >= 0:
        delta = np.abs((np.roll(angles, -start) - centers + 180) % 360 - 180)
        result["ordered_pattern_fits"] += 1
        score = (int((delta <= allowance).sum()), -float(np.median(delta)))
        best = score if best is None else max(best, score)
        start = doubled.find(slots, start + 1)
    if best is not None:
        result.update(best_rays_over_cells=best[0], best_median_offset_deg=round(-best[1], 4),
                      median_slot_step_deg=round(float(np.median(spacing)), 4))
    return result


def grid_attachment(preview: Path, rays: dict, names: list, signatures: list) -> dict:
    """Return aggregates only. Incomplete, ambiguous or stale-looking images abstain."""
    from tools.radial_layout import ring_evidence
    if not isinstance(preview, Path) or not isinstance(rays, dict) or len(names) != len(signatures):
        return {}
    try:
        observed = []
        for name, pattern in zip(names, signatures):
            matches = rays.get(name.replace("\u2212", "-"))
            if not matches or len(matches) != 1:
                return {}
            observed.append((matches[0], pattern))
        if (preview.resolve(strict=True) != preview or preview.stat().st_nlink != 1
                or not 0 < preview.stat().st_size <= 48 << 20):
            return {}
        with Image.open(preview, formats=["PNG"]) as image:
            if image.width * image.height > 50_000_000 or getattr(image, "n_frames", 1) != 1:
                return {}
            fit = ring_evidence(image, include_positions=True)
        if not fit.get("angular_allocation") or fit.get("visible_divisions", {}).get("confidence", 0) < .85:
            return {}
        x, y = fit["radii_px_xy"]
        if min(x, y) <= 0 or max(x, y) / min(x, y) > 1.03:
            return {}
        return _alignment(fit["positions"], observed, min(x, y))
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, IndexError, ArithmeticError,
            SyntaxError, Image.DecompressionBombError):
        return {}
