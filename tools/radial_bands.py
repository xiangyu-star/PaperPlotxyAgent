"""Compare where the writing starts outside two independently fitted rims.

A long word extends farther out even when all names share a baseline. Sample
the *inner* edge of neutral ink on each cell ray. Group marks have their own
rays and tone, and never participate in the name statistic. These are optical
samples. No OCR, identifier matching or agreement of dataset size is assumed.
"""
from __future__ import annotations

import numpy as np
from PIL import Image


def _profile(rgb, center, radii, angles, spans, marks=False):
    """Distances in percent of the local projected radius, including at the seam."""
    rx, ry = radii
    cx, cy = center
    r = min(rx, ry)
    n = len(angles)
    if not (12 if marks else 40) <= n <= 1000:
        return {}
    width = np.linspace(-.32, .32, 21 if marks else 9)
    step = np.arange((.014 if marks else .005)*r, (.235 if marks else .18)*r) / r
    starts = []
    # Work in tiles, even for full-resolution pages. Do not sample clamped
    # border pixels repeatedly when a ray extends past the edge of the page.
    for i in range(0, n, 48):
        rays = angles[i:i+48, None] + spans[i:i+48, None]*width
        dx, dy = np.sin(rays), -np.cos(rays)
        dist = (1 + step) / np.hypot(dx/rx, dy/ry)[:, :, None]
        x = np.floor(cx + dist*dx[:, :, None]).astype(np.int32)
        y = np.floor(cy + dist*dy[:, :, None]).astype(np.int32)
        h, w = rgb.shape[:2]
        inside = (x >= 0) & (y >= 0) & (x < w) & (y < h)
        pixels = rgb[y.clip(0, h-1), x.clip(0, w-1)]
        light, dark = pixels.max(axis=3), pixels.min(axis=3)
        neutral = (light-dark < 22) & inside
        ink = neutral & ((light < 88) if marks else ((light >= 72) & (light < 203)))
        mass = ink.sum(axis=1)
        active = mass[:, :-1] + mass[:, 1:] >= (2 if marks else 4)
        starts.extend(np.where(active.any(axis=1), step[active.argmax(axis=1)], np.nan))
    measured = np.isfinite(starts)
    if measured.sum() < (.68 if marks else .78)*n:
        return {}
    if np.count_nonzero(np.histogram(angles[measured] % (2*np.pi), 8, (0, 2*np.pi))[0]) < 6:
        return {}
    data = np.array(starts)[measured]*100
    p10, p15, p50, p90 = np.percentile(data, [10, 15, 50, 90])
    return {"sampled": n, "measured": int(data.size),
            "start_p10_pct": round(float(p10), 2), "start_median_pct": round(float(p50), 2),
            "spread_p90_p10_pct": round(float(p90-p10), 2),
            "near_band_fraction": round(float(np.mean(data <= p15+2)), 3)}


def _measure(image, fit):
    cells = fit["positions"]
    if (not 40 <= len(cells) <= 1000 or fit["visible_divisions"]["confidence"] < .78
            or fit.get("outer_edge_support", 0) < .55 or min(image.size) < 850
            or image.width*image.height > 50_000_000):
        return {}
    radii = np.asarray(fit["radii_px_xy"], dtype=float)
    center = np.asarray(fit["center_pct_xy"], dtype=float)*image.size/100
    if (not np.isfinite([*radii, *center]).all() or not 260 <= min(radii) <= max(radii) <= 3600
            or not .8 <= radii[0]/radii[1] <= 1.25
            or np.any(radii > np.minimum(center, image.size-center))):
        return {}
    angles = np.radians([c["center_deg"] for c in cells])
    spans = np.radians([(c["end_deg"]-c["start_deg"]) % 360 for c in cells])
    if (not np.isfinite([angles, spans]).all() or np.min(spans) <= 0
            or np.median(spans)*min(radii) < 3 or np.max(spans) > .19):
        return {}
    if "A" in image.getbands() or "transparency" in image.info:
        rgba = image.convert("RGBA")
        image = Image.new("RGB", rgba.size, "white")
        image.paste(rgba, mask=rgba.getchannel("A"))
    rgb = np.asarray(image if image.mode == "RGB" else image.convert("RGB"))
    border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
    if np.mean(border.min(axis=1) > 230) < .9:
        return {}
    names = _profile(rgb, center, radii, angles, spans)
    if not names:
        return {}
    groups = np.asarray([p["group_index"] for p in cells])
    mid = np.array([np.mean(np.unwrap(angles[groups == g])) for g in np.unique(groups)])
    marks = _profile(rgb, center, radii, mid, np.full(len(mid), min(.058, 42/min(radii))), True)
    # Near-black member type can look like a mark. Require a distinct band
    # farther out than the bulk of inner strokes before reporting it.
    result = {"names": names}
    if marks and marks["start_median_pct"] > names["start_median_pct"] + 4:
        result["marks"] = marks
    return result


def reference_bands(image, fit):
    """Detect candidate rows before drawing. The generated image is not needed."""
    try:
        bands = _measure(image, fit)
        return {key: {"reference": a,
                      "reference_compact": (a["near_band_fraction"] >= .9
                                            and a["spread_p90_p10_pct"] <= 2
                                            and a["start_p10_pct"] > 1)}
                for key, a in bands.items()}
    except (TypeError, AttributeError, OSError, ValueError, IndexError, KeyError, ArithmeticError):
        return {}


def band_comparison(generated, reference, fits):
    """Only flag a pronounced split when the reference supplies a compact band."""
    try:
        result = reference_bands(reference, fits["reference"])
        if not result or not fits["generated"].get("positions"):
            return result
        gen = _measure(generated, fits["generated"])
        for key, sample in result.items():
            if key not in gen:
                continue
            b = gen[key]
            split = b["near_band_fraction"] < .76 and b["spread_p90_p10_pct"] > 4
            sample.update(generated=b, check_split=bool(sample["reference_compact"] and split))
        return result
    except (TypeError, AttributeError, OSError, ValueError, IndexError, KeyError, ArithmeticError):
        return {}


def row_guidance(metrics) -> str:
    """Carry a measured reference row into both critique and revision.

    This can be known before the generated grid is measurable. It gives a
    layout constraint to verify in the crops, never a score or a new defect.
    """
    geometry = metrics.get("ring_geometry") if isinstance(metrics, dict) else None
    bands = geometry.get("label_bands") if isinstance(geometry, dict) else None
    if not isinstance(bands, dict):
        return ""

    def compact(role):
        sample = bands.get(role)
        return (isinstance(sample, dict) and sample.get("reference_compact") is True
                and isinstance(sample.get("reference"), dict) and bool(sample["reference"]))

    if not compact("names"):
        return ""
    note = ("Reference name starts form one row. Confirm in the crops, then keep a shared rim inset. "
            "Fit glyphs within their own cells. Do not stagger names or move individual names outward.")
    if compact("marks"):
        note += " Keep group marks on a separate common outer row."
    return note


def band_defect(bands, audit):
    """A raster discrepancy needs independent, fully measured PDF evidence.

    A hypothetical collision on another layout cannot excuse a real split,
    and an uncertain reference or a different dataset alone cannot fail a page.
    """
    if not isinstance(bands, dict) or not audit.get("available"):
        return {}
    try:
        coverage = audit["membership_coverage"]
        count = coverage["input_items"]
        if not (40 <= count == coverage["angular_alignment"]["name_rays_in_own_slot"]
                and .95*count <= bands["names"]["generated"]["sampled"] <= 1.05*count):
            return {}
        probe = audit["radial_capacity"].get("one_row_probe", {})
        roles = []
        if (bands["names"]["check_split"] and probe.get("names") == count
                and probe.get("current_outward_p90_pt", 0) >= 4
                and probe.get("current_names_within_1pt_of_baseline", count) < .8*count):
            roles.append("names")
        marks = coverage.get("input_marked_patterns", 0)
        if (bands.get("marks", {}).get("check_split") and marks >= 12
                and coverage["angular_alignment"].get("marked_groups_in_place") == marks
                and bands["marks"]["generated"]["sampled"] == marks == probe.get("marks_measured")
                and probe.get("mark_spread_p90_p10_pt", 0) >= 5
                and coverage.get("mark_counts_agree") and bands["names"]["reference_compact"]):
            roles.append("marks")
        if not roles:
            return {}
        def evidence(side):
            return ", ".join(
                f"{role}: {bands[role][side]['spread_p90_p10_pct']}% of rim radius" for role in roles)
        return {"id": "V_RADIAL_BANDS", "priority": "high", "region": "outer label bands",
                "category": "labels_and_typography", "roles": roles,
                "reference_observation": "Compact inner edges (P90 minus P10). " + evidence("reference"),
                "generated_observation": "Uneven start distances despite valid slot bearings. " + evidence("generated"),
                "fix_instruction": "Match the reference row structure. Fit all names to a common rim inset, "
                                   "and align group symbols on their own outer band. Check real ink at full size. "
                                   "Keep the input, visible names, group assignments, order and readable type."}
    except (KeyError, TypeError, AttributeError, ArithmeticError):
        return {}
