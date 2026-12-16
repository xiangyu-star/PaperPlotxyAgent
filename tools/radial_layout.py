"""Evidence about a circular layout. Never infer an observation from a mark."""
from __future__ import annotations

import numpy as np
from PIL import Image

from tools.ring_geometry import inspect_ring
from tools.ring_sectors import allocation_profile, inspect_sectors
from tools.radial_fidelity import radial_fidelity
from tools.radial_typography import compare_radial_ink
from tools.radial_bands import band_comparison
from tools.arc_swatches import opening_swatches


def ring_evidence(image: Image.Image, *, include_positions=False) -> dict:
    """Abstain on ambiguous geometry, and never let an optional diagnostic stop QA."""
    try:
        if image.width * image.height > 50_000_000:
            return {}
        ring = inspect_ring(image)
        if not ring.get("available"):
            return {}
        cells = inspect_sectors(image, ring, include_positions=True)
        if cells.get("available"):
            ring["visible_divisions"] = {k: cells[k] for k in (
                "estimated_cells", "estimated_groups", "confidence") if k in cells}
            profile = allocation_profile(cells, ring["radii_px_xy"])
            if profile:
                ring["angular_allocation"] = profile
                swatches = opening_swatches(image, ring)
                if swatches:
                    ring["opening_colors"] = swatches
            if include_positions and cells.get("positions"):
                ring["positions"] = cells["positions"]
                ring["division_evidence"] = cells["evidence"]
        return ring
    except (ValueError, OSError, ArithmeticError, np.linalg.LinAlgError):
        return {}


def _interior_coverage(image: Image.Image, fit: dict) -> float | None:
    """Measure contrast in the central 40% of a fitted or projected ring radius."""
    w, h = image.size
    if min(w, h) < 100 or w * h > 50_000_000:
        return None
    scale = min(1., 640 / max(w, h))
    size = (round(w * scale), round(h * scale))
    if min(size) < 80:
        return None
    frame = image.resize(size, Image.Resampling.BILINEAR).convert("RGBA")
    rgb = Image.new("RGB", frame.size, "white")
    rgb.paste(frame, mask=frame.getchannel("A"))
    px = np.asarray(rgb, dtype=np.int16)
    border = np.concatenate((px[0], px[-1], px[:, 0], px[:, -1]))
    background = np.median(border, axis=0)
    if np.mean(np.max(np.abs(border - background), axis=1) < 15) < .75:
        return None
    x, y = (v * extent / 100 for v, extent in zip(fit["center_pct_xy"], frame.size))
    radius = .4 * min(frame.size) * fit["radius_pct_short_side"] / 100
    if radius < 8 or radius > min(x, y, frame.width - x, frame.height - y):
        return None
    yy, xx = np.ogrid[:frame.height, :frame.width]
    disk = (xx + .5 - x) ** 2 + (yy + .5 - y) ** 2 <= radius ** 2
    return round(float(np.mean(np.max(np.abs(px[disk] - background), axis=1) > 20)), 4)


def ring_comparison(generated: Image.Image, reference: Image.Image) -> dict:
    """Both fits use native rasters and report positions relative to their own canvas."""
    ref = ring_evidence(reference, include_positions=True)
    if not ref:
        return {}
    gen = ring_evidence(generated, include_positions=True)
    a = _interior_coverage(reference, ref)
    b = _interior_coverage(generated, gen or ref)
    detail = {}
    if a is not None and b is not None:
        detail["interior"] = {
            "reference_coverage": a, "generated_coverage": b,
            "center_source": "independent_fits" if gen else "reference_projected",
            "check_missing_layer": bool(a >= .2 and b < .01),
            "scope": "Foreground fraction within 40% radius. A projected location may miss a shifted ring. "
                     "Verify alignment, visible links, transparency units, clipping and layer order."}
    fits = {"reference": ref, "generated": gen or {"available": False}}
    if bands := band_comparison(generated, reference, fits):
        detail["label_bands"] = bands
    # Do not send individual coordinates to the reviewer or retain them in
    # receipts. Coordinates from one population cannot position the other.
    for fit in fits.values():
        fit.pop("positions", None)
        fit.pop("division_evidence", None)
    fidelity = radial_fidelity(generated, reference, fits)
    if fidelity:
        detail["fidelity"] = fidelity
        if ink := compare_radial_ink(generated, reference, fits):
            detail["equal_width_ink"] = ink
    return {"ring_geometry": {
        **fits, **detail,
        "scope": "Visible band gaps and estimated divisions only. Verify sector weights and source "
                 "selection independently. A division is not a sample or proof of a missing label."}}


def _projected_anchors(mid, normal, width, height, original_residual):
    """Recover a centre when axes scale anchor positions but not text angles.

    With y scale s and a baseline normal (u, v), a label midpoint satisfies
    s*u*(x-cx) + v*(y-cy) = 0. Fit s*cx, cy and s simultaneously. Use this
    only to find the ring. All ink and distances stay in actual page units.
    """
    n = len(mid)
    if n < 48:
        return None
    base = np.median(mid, axis=0)
    u, v = ((mid - base) * normal).T
    design = np.column_stack((normal, -u))
    mask = np.ones(n, dtype=bool)
    for _ in range(4):
        coefficients, _, rank, _ = np.linalg.lstsq(design[mask], v[mask], rcond=None)
        a, b, scale = coefficients
        if rank < 3 or not .8 <= scale <= 1.25 or abs(scale - 1) < .02:
            return None
        err = np.abs(design @ coefficients - v) / np.hypot(scale * normal[:, 0], normal[:, 1])
        mask = err <= max(.5, 3 * np.median(err[mask]))
        if mask.sum() < max(48, .7 * n):
            return None
    center = base + [a / scale, b]
    if not (0 < center[0] < width and 0 < center[1] < height):
        return None
    xy = mid - center
    radial = np.linalg.norm(xy, axis=1)
    radius = np.median(radial[mask])
    if (radius < .12 * min(width, height) or np.median(err) > .006 * radius
            or np.median(err) >= .4 * np.median(original_residual)):
        return None
    good = (np.abs(radial - radius) < .20 * radius) & (err < .012 * radius)
    if good.sum() < max(48, .7 * n):
        return None
    return center, xy, good, float(scale)


def radial_capacity(labels: list[dict], hits: dict, width: float, height: float) -> dict:
    """Infer a radial text ring from live PDF boxes, without assuming a centred plot.

    The centre minimises perpendicular distance to the baselines. Require
    broad angular coverage, a narrow radial band and consistent directions.
    Compare one-row clearance with measured tangential text height. Only
    observed collisions, never a capacity estimate, can flag actual crowding.
    """
    n = len(labels)
    if not 24 <= n <= 10000 or min(width, height) <= 0:
        return {}
    corners = np.asarray([a["corners"] for a in labels], dtype=float)
    dirs = np.asarray([a["dir"] for a in labels], dtype=float)
    if not (np.isfinite(corners).all() and np.isfinite(dirs).all()):
        return {}
    norm = np.hypot(*dirs.T)
    if (norm < 1e-8).any():
        return {}
    dirs /= norm[:, None]
    normal = dirs[:, ::-1] * [-1, 1]
    mid = corners.mean(axis=1)
    offset = (mid * normal).sum(axis=1)
    mask = np.ones(n, dtype=bool)
    for _ in range(4):
        if mask.sum() < max(24, n * .55):
            return {}
        origin, _, rank, singular = np.linalg.lstsq(normal[mask], offset[mask], rcond=None)
        if rank < 2 or singular[1] < .35 * singular[0]:
            return {}
        residual = np.abs(normal @ origin - offset)
        mask = residual <= max(.5, 3 * np.median(residual[mask]))
    if not (0 < origin[0] < width and 0 < origin[1] < height):
        return {}
    xy = mid - origin
    radii = np.hypot(*xy.T)
    if mask.sum() < 24:
        return {}
    radius = np.median(radii[mask])
    if radius < .12 * min(width, height):
        return {}
    # The robust fit may temporarily exclude letters with descenders. Re-test
    # every box against the final centre instead of losing those labels.
    mask = (np.abs(radii - radius) < radius * .20) & (residual < .012 * radius)
    projection = None
    if mask.sum() < max(24, n * .55):
        projected = _projected_anchors(mid, normal, width, height, residual)
        if projected is None:
            return {}
        origin, xy, mask, projection = projected
    bearing = np.arctan2(xy[:, 0], -xy[:, 1]) % (2 * np.pi)
    if np.unique(np.floor(bearing[mask] * 6 / np.pi)).size < 9:
        return {}
    idx = np.flatnonzero(mask)
    idx = idx[np.argsort(bearing[idx])]
    theta = bearing[idx]
    # Include the neighbour across the zero-degree seam. A tall label needs
    # clearance from both neighbours, even if it is the only bold one.
    gaps = np.diff(np.r_[theta, theta[0] + 2 * np.pi])
    band = np.ptp((corners[idx] * normal[idx, None, :]).sum(axis=2), axis=1)
    edge = np.linalg.norm(corners[idx] - origin, axis=2).min(axis=1)
    separation = 2 * np.sin(gaps / 2) * np.minimum(edge, np.roll(edge, -1))
    demand = (band + np.roll(band, -1)) / 2
    tight = (separation < demand) & (gaps < np.pi)
    affected = sum(bool(hits.get(id(labels[i]))) for i in idx)
    result = {
        "center_pt_xy": np.round(origin, 2).tolist(),
        "radial_labels": len(idx), "labels_with_collisions": affected,
        "median_inner_radius_pt": round(float(np.median(edge)), 2),
        "median_neighbor_pitch_pt": round(float(np.median(separation)), 2),
        "median_text_height_pt": round(float(np.median(band)), 2),
        "tight_neighbors_if_one_row": int(tight.sum()),
        "systemic_crowding": bool(affected >= .2 * len(idx) and tight.mean() >= .2),
    }
    if projection is not None:
        result["estimated_anchor_scale_yx"] = round(projection, 4)
    if result["systemic_crowding"]:
        result["next_check"] = ("Verify input population, weights, group boundaries and unused sector spans first. "
                                "For the same labels, fit measured widths on fixed bearings. Use "
                                "get_skill_guidance(stage='radial_layout') for the solver. Do not drop labels.")
    return result
