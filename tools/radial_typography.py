"""Compare ink around two measured rims at the same display width.

These are spatial samples, not OCR, font identities, weights or point sizes.
A heading band and an ordinary letter fragment serve different purposes.
The two populations need not be measurable on the same pair of images.
"""
from __future__ import annotations

import math

import numpy as np
from PIL import Image


def _components(x, y, stride):
    """Four-connected components of a bounded sparse mask, using integer pixel keys."""
    keys = (x + stride * y).tolist()
    pending = {key: i for i, key in enumerate(keys)}
    group = np.empty(len(keys), dtype=int)
    count = 0
    while pending:
        key, i = pending.popitem()
        group[i] = count
        stack = [key]
        while stack:
            k = stack.pop()
            for neighbour in (k-1, k+1, k-stride, k+stride):
                i = pending.pop(neighbour, None)
                if i is not None:
                    group[i] = count
                    stack.append(neighbour)
        count += 1
    return group, count


def _fragments(x, y, dx, dy, shade, stride):
    """Measure near-square, neutral fragments in many different sectors.

    Reject large joined shapes, dust and black annotations. The page axes
    are projected onto the local radial and tangential unit vectors.
    """
    if not 800 <= len(x) <= 200000:
        return {}
    keep = shade >= max(.13, .39 * np.quantile(shade, .9))
    if keep.sum() < 650:
        return {}
    g, n = _components(x[keep], y[keep], stride)
    count = np.bincount(g)
    xx, yy = dx[keep], dy[keep]
    ax, ay = np.bincount(g, xx), np.bincount(g, yy)
    ray = np.arctan2(ax, -ay)
    vx, vy = np.sin(ray[g]), -np.cos(ray[g])

    def extent(sample):
        low, high = np.full(n, np.inf), np.full(n, -np.inf)
        np.minimum.at(low, g, sample)
        np.maximum.at(high, g, sample)
        return high - low + 1

    length = extent(xx * vx + yy * vy)
    height = extent(xx * vy - yy * vx)
    dark = np.zeros(n)
    np.maximum.at(dark, g, shade[keep])
    ink = np.bincount(g, shade[keep]) / (length * height)
    eligible = ((count >= 6) & (count < 190) & (height >= 4) & (height <= 23)
                & (length >= .4*height) & (length <= 1.38*height)
                & (dark >= .22) & (dark <= .84) & (ink > .04))
    counts = np.histogram(ray[eligible], bins=8, range=(-math.pi, math.pi))[0]
    if (eligible.sum() < 80 or min(counts) < 2 or np.max(counts) > .45 * eligible.sum()
            or np.quantile(height[eligible], .8) > 2 * np.quantile(height[eligible], .2)):
        return {}
    return {"samples": int(eligible.sum()),
            "tangential_px": round(float(np.median(height[eligible])), 2),
            "radial_px": round(float(np.median(length[eligible])), 2),
            "mean_darkness_in_box": round(float(np.median(ink[eligible])), 3)}


def _mass_span(values, ink):
    idx = np.argsort(values)
    cum = np.cumsum(ink[idx])
    cuts = np.interp([.03 * cum[-1], .97 * cum[-1]], cum, values[idx])
    return float(cuts[1] - cuts[0])


def _heading_bands(dx, dy, shade, center, rx, ry, width):
    """Find long, separated radial traces outside one gap, beyond the tick strip."""
    phi = math.radians(center)
    direction = math.atan2(rx * math.sin(phi), ry * math.cos(phi))
    radius = math.hypot(rx * math.sin(phi), ry * math.cos(phi))
    offset = ((np.arctan2(dx, -dy) - direction + math.pi) % math.tau - math.pi) * radius
    if len(offset) < 120 or np.ptp(offset) > 1.1 * radius * math.radians(width) * max(rx/ry, ry/rx):
        return []
    start = math.floor(offset.min()) - 2
    signal = np.bincount(np.rint(offset).astype(int)-start, weights=shade)
    smooth = np.convolve(signal, [.25, .5, .25], mode="same")
    on = smooth >= max(3., .125 * np.quantile(smooth, .95))
    left = np.flatnonzero(on & ~np.r_[False, on[:-1]])
    right = np.flatnonzero(on & ~np.r_[on[1:], False])
    found = []
    for low, high in zip(left, right):
        mask = (offset >= start + low - 1) & (offset <= start + high + 1)
        if mask.sum() < 60:
            continue
        weight = shade[mask]
        angle = direction + np.average(offset[mask], weights=weight)/radius
        vx, vy = math.sin(angle), -math.cos(angle)
        height = _mass_span(dx[mask] * vy - dy[mask] * vx, weight)
        length = _mass_span(dx[mask] * vx + dy[mask] * vy, weight)
        if 4 < height < 32 and length > max(3*height, .075*radius):
            density = .88 * float(weight.sum()) / (height*length)
            if .08 < density < .65:
                found.append((height, density))
    return found if 2 <= len(found) <= 12 else []


def _measure(image, fit, width):
    allocation = fit["angular_allocation"]
    angles, spans = allocation["break_centres_deg"], allocation["break_widths_deg"]
    if (fit.get("outer_edge_support", 0) < .55 or len(angles) != 2 or len(spans) != 2
            or not all(4 <= s <= 65 for s in spans)):
        return {}
    size = (width, round(width*image.height/image.width))
    cx, cy = np.array(fit["center_pct_xy"])*size/100
    rx, ry = np.array(fit["radii_px_xy"])*size/image.size
    if not (.8 <= rx/ry <= 1.25 and min(rx, ry) >= .25*width):
        return {}
    scaled = image.resize(size, Image.Resampling.LANCZOS).convert("RGBA")
    frame = Image.new("RGB", size, "white")
    frame.paste(scaled, mask=scaled.getchannel("A"))
    rgb = np.asarray(frame, dtype=np.uint8)
    border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
    if np.mean(border.min(axis=1) > 240) < .9:
        return {}
    mask = (np.ptp(rgb, axis=2) < 24) & (rgb.sum(axis=2, dtype=np.uint16) < 3*231)
    if not 800 <= mask.sum() < .42*mask.size:
        return {}
    y, x = np.nonzero(mask)
    dx, dy = x+.5-cx, y+.5-cy
    r = np.hypot(dx/rx, dy/ry)
    theta = np.degrees(np.arctan2(dx/rx, -dy/ry))
    shade = 1 - rgb[y, x].mean(axis=1)/255
    regular = (r > 1.008) & (r < 1.185)
    headings = []
    for center, span in zip(angles, spans):
        diff = np.abs((theta - center + 180) % 360 - 180)
        regular &= diff > span/2 + 1.5
        region = (r > 1.075) & (r < 1.40) & (diff < span/2) & (shade > .15)
        headings.append(_heading_bands(dx[region], dy[region], shade[region], center, rx, ry, span))
    result = {}
    if all(headings):
        h, d = np.asarray(headings[0]+headings[1]).T
        if np.quantile(h, .9) < 1.55*np.quantile(h, .1):
            result["opening_bands"] = {"traces_per_side": list(map(len, headings)),
                                       "tangential_px": round(float(np.median(h)), 2),
                                       "darkness_density": round(float(np.median(d)), 3)}
    fragments = _fragments(x[regular], y[regular], dx[regular], dy[regular], shade[regular], width+2)
    if fragments:
        # Project the spacing of neighbouring rim rays onto the direction
        # perpendicular to a name. On an ellipse the median over bearings
        # is rx*ry / hypot(rx, ry) * sqrt(2), before multiplying by the
        # angular spacing. This is a rim estimate, not an individual slot.
        step = allocation.get("mean_cell_pitch_deg")
        sides = allocation.get("cells_per_side")
        if (type(step) in (int, float) and .1 <= step <= 15 and isinstance(sides, list)
                and len(sides) == 2 and all(type(v) is int and 4 <= v <= 1000 for v in sides)
                and 130 <= step * sum(sides) <= 360 - sum(spans) + 1):
            pitch = math.radians(step) * rx * ry * math.sqrt(2) / math.hypot(rx, ry)
            if 2 <= pitch <= 100:
                fragments["rim_pitch_px"] = round(float(pitch), 2)
        result["outer_gray_fragments"] = fragments
    return result


def compare_radial_ink(generated, reference, fits):
    """Return independent paired samples. A missing or ambiguous measurement is not a score."""
    try:
        images = {"generated": generated, "reference": reference}
        if any(not fit.get("angular_allocation") for fit in fits.values()):
            return {}
        if any(not .65 <= img.width/img.height <= 1.45 or min(img.size) < 900
               or img.width*img.height > 50_000_000 for img in images.values()):
            return {}
        width = min(generated.width, reference.width, 1600)
        a, b = (_measure(img, fits[k], width) for k, img in images.items())
        common = a.keys() & b.keys()
        if ("opening_bands" in common and
                a["opening_bands"]["traces_per_side"] != b["opening_bands"]["traces_per_side"]):
            common.remove("opening_bands")
        if not common:
            return {}
        detail = {}
        if "outer_gray_fragments" in common:
            first, second = a["outer_gray_fragments"], b["outer_gray_fragments"]
            if first.get("rim_pitch_px") and second.get("rim_pitch_px"):
                pitch = first["rim_pitch_px"] / second["rim_pitch_px"]
                height = first["tangential_px"] / second["tangential_px"]
                detail["outer_spacing"] = {"pitch_ratio": round(pitch, 3),
                                           "height_ratio": round(height, 3),
                                           "height_relative_to_pitch": round(height / pitch, 3)}
        return {"display_width_px": width,
                **detail,
                **{k: {"generated": a[k], "reference": b[k]} for k in sorted(common)}}
    except (KeyError, ValueError, ArithmeticError, AttributeError, OSError, IndexError, TypeError):
        return {}
