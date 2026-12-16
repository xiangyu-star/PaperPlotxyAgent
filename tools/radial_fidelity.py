"""Conservative, reference-relative diagnostics for a broad coloured radial interior."""
from __future__ import annotations

import numpy as np
from PIL import Image


_HUES = ("red", "orange", "yellow", "green", "cyan", "blue", "purple", "magenta")
_THETA = np.radians(np.arange(720) / 2)


def _families(rgb: np.ndarray) -> dict:
    """Summarise visible hues rather than counting palette entries or inferring data."""
    r, g, b = rgb.transpose(2, 0, 1)
    hue = np.degrees(np.arctan2(np.sqrt(3.) * (g - b), 2 * r - g - b)) % 360
    bins = np.digitize(hue, (16, 48, 85, 165, 195, 255, 300, 345)) % len(_HUES)
    chroma = np.ptp(rgb, axis=2)
    weight = np.where(chroma >= 40, chroma, 0.)
    total = float(weight.sum())
    if not total or np.count_nonzero(weight) < weight.size * .18:
        return {}
    result = {}
    for index, name in enumerate(_HUES):
        mass = np.where(bins == index, weight, 0.).sum(axis=0, dtype=float)
        share = float(mass.sum()) / total
        if share < .05:
            continue
        direction = (mass @ np.exp(1j * _THETA)) / mass.sum()
        result[name] = {"share": round(share, 3), "horizontal": round(float(direction.imag), 3)}
    return result


def _measure(image: Image.Image, fit: dict, reference: dict) -> dict:
    w, h = image.size
    if min(w, h) < 160 or w * h > 50_000_000:
        return {}
    scale = min(1., 1024 / max(w, h))
    width, height = round(w * scale), round(h * scale)
    short = min(width, height)
    if short < 160:
        return {}
    measured = fit.get("available") is True
    source = "fitted"
    cx, cy = (fit if measured else reference)["center_pct_xy"]
    if not measured:
        # Only project a nearly centred reference. Require independent support
        # for a circular edge around the midpoint, not the reference radius.
        if max(abs(cx - 50), abs(cy - 50)) > 2:
            return {}
        cx, cy, source = 50., 50., "frame_midpoint"
    if not (5 < cx < 95 and 5 < cy < 95):
        return {}
    cx, cy = cx * width / 100, cy * height / 100
    rx, ry = fit.get("radii_px_xy", (1, 1)) if measured else (1, 1)
    if not (rx > 0 and ry > 0 and .72 <= rx / ry <= 1.4):
        return {}
    ratio = (rx / ry) ** .5
    limit = int(min(min(cx, width - cx) / ratio, min(cy, height - cy) * ratio)) - 1
    if limit < .16 * short:
        return {}
    frame = image.convert("RGBA").resize((width, height), Image.Resampling.BILINEAR)
    canvas = Image.new("RGB", frame.size, "white")
    canvas.paste(frame, mask=frame.getchannel("A"))
    arr = np.asarray(canvas, dtype=np.float32)
    border = np.concatenate((arr[0], arr[-1], arr[:, 0], arr[:, -1]))
    if np.mean(np.ptp(border, axis=1) >= 25) > .12:
        return {}
    radial = np.arange(limit)[:, None]
    xx = np.floor(cx + radial * ratio * np.sin(_THETA)).astype(int)
    yy = np.floor(cy - radial / ratio * np.cos(_THETA)).astype(int)
    pixels = arr[yy, xx]
    mask = np.ptp(pixels, axis=2) >= 30
    # Seek a simultaneous drop across many bearings. Reject thin perimeter
    # tracks, central holes, and rectangular fields with no coherent rim.
    k = max(2, round(.005 * short))
    radii = np.arange(max(int(.1 * short), 4 * k), limit - k - 1)
    if not radii.size:
        return {}
    integral = np.r_[0., np.cumsum(mask.mean(axis=1))]
    decline = (integral[radii] - integral[radii - k] -
               integral[radii + k + 1] + integral[radii + 1]) / k
    candidates = radii[decline >= (.36 if measured else .45)]
    if not candidates.size:
        return {}
    # Prefer the strongest rim attached to a continuous interior. An outer
    # stripe can have a crisper boundary than the links beneath it.
    for radius in candidates[np.argsort(-decline[candidates - radii[0]])]:
        profile = mask[round(.22 * radius):radius].mean(axis=1)
        if profile.mean() < .36 or np.min(np.convolve(profile, np.ones(k) / k, "valid")) < .20:
            continue
        edge = mask[radius-k:radius].mean(axis=0) - mask[radius+1:radius+k+1].mean(axis=0)
        if (edge.reshape(8, -1).mean(axis=1) > .22).sum() < 5:
            continue
        families = _families(pixels[round(.23 * radius):round(.94 * radius)])
        if families:
            result = {"body_radius_pct_short_side": round(100. * int(radius) / short, 2),
                      "center_source": source, "families": families}
            if (measured and fit.get("outer_edge_support", 0) >= .55
                    and .80 <= rx / ry <= 1.25):
                result.update(rim_aspect_xy=round(rx / ry, 4),
                              horizontal_radius_pct_short_side=round(100. * int(radius) * ratio / short, 2))
            return result
    return {}


def reference_radii(image: Image.Image, fit: dict) -> dict:
    """Fractions of the short side for two independently supported horizontal radii."""
    if fit.get("available") is not True or fit.get("outer_edge_support", 0) < .55:
        return {}
    measured = _measure(image, fit, fit)
    inner = measured.get("horizontal_radius_pct_short_side", 0) / 100.
    outer = fit["radii_px_xy"][0] / min(image.size)
    # A filled disc or two fits to the same band cannot distinguish an
    # interior ribbon edge from the last track. Do not supply an anchor.
    if not .22 <= inner <= .42 or not .55 <= inner / outer < .975:
        return {}
    return {"interior_horizontal_radius_fraction": round(inner, 4),
            "outer_horizontal_radius_fraction": round(outer, 4)}


def radial_fidelity(generated: Image.Image, reference: Image.Image, ring_geometry: dict) -> dict:
    """Compare measured interiors only. A missing measurement is never approval."""
    if not isinstance(ring_geometry, dict):
        return {}
    ref, gen = ring_geometry.get("reference"), ring_geometry.get("generated", {})
    if not isinstance(ref, dict) or ref.get("available") is not True or not isinstance(gen, dict):
        return {}
    try:
        before = _measure(reference, ref, ref)
        if not before:
            return {}
        after = _measure(generated, gen, ref)
    except (ValueError, TypeError, KeyError, OSError, ArithmeticError, IndexError):
        return {}
    if not after:
        return {}
    ratio = after["body_radius_pct_short_side"] / before["body_radius_pct_short_side"]
    old, new = before["families"], after["families"]
    warnings = []
    if ratio < .75:
        warnings.append("Coloured body is much smaller. Check unused track heights, margins and sector widths.")
    if len(old) >= 3 and len(new) * 2 <= len(old):
        warnings.append("Fewer distinct interior hue families. Check source-to-colour mapping and link overrides.")

    def separated(groups):
        left = sum(v["share"] for v in groups.values() if v["horizontal"] < -.35)
        right = sum(v["share"] for v in groups.values() if v["horizontal"] > .35)
        return min(left, right) >= .12

    if separated(old):
        reversed_sides = [k for k in old.keys() & new.keys()
                          if old[k]["horizontal"] * new[k]["horizontal"] < -.16]
        if len(reversed_sides) >= 2 and separated({k: old[k] for k in reversed_sides}):
            warnings.append("Major hue families switch sides. Check sector order and direction before recolouring.")
        elif not separated(new) and sum(v["share"] for v in new.values() if abs(v["horizontal"]) < .30) > .55:
            warnings.append("Left/right colour separation is lost. Check grouping and link direction.")
    return {"reference": before, "generated": after, "radius_ratio": round(ratio, 3),
            "warnings": warnings,
            "method": "Sustained interior chroma to a common radial edge. Horizontal hue moment: -1 left, +1 right. "
                      "Blending can change hue families. These are visual checks, not data or palette counts."}
