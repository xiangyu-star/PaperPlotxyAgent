"""Evidence about a circular layout. Never infer an observation from a mark."""
from __future__ import annotations

import numpy as np
from PIL import Image

from tools.ring_geometry import inspect_ring
from tools.ring_sectors import inspect_sectors


def ring_evidence(image: Image.Image) -> dict:
    """Abstain on ambiguous geometry, and never let an optional diagnostic stop QA."""
    try:
        if image.width * image.height > 50_000_000:
            return {}
        ring = inspect_ring(image)
        if not ring.get("available"):
            return {}
        cells = inspect_sectors(image, ring)
        if cells.get("available"):
            ring["visible_divisions"] = {k: cells[k] for k in (
                "estimated_cells", "estimated_groups", "confidence") if k in cells}
        return ring
    except (ValueError, OSError, ArithmeticError, np.linalg.LinAlgError):
        return {}


def ring_comparison(generated: Image.Image, reference: Image.Image) -> dict:
    """Both fits use native rasters and report positions relative to their own canvas."""
    ref = ring_evidence(reference)
    if not ref:
        return {}
    return {"ring_geometry": {
        "reference": ref, "generated": ring_evidence(generated) or {"available": False},
        "scope": "Visible band gaps and estimated divisions only. Verify sector weights and source "
                 "selection independently. A division is not a sample or proof of a missing label."}}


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
    if mask.sum() < max(24, n * .55):
        return {}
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
    if result["systemic_crowding"]:
        result["next_check"] = ("Verify input population, weights, group boundaries and unused sector spans first. "
                                "For the same labels, fit measured widths on fixed bearings. Use "
                                "get_skill_guidance(stage='radial_layout') for the solver. Do not drop labels.")
    return result
