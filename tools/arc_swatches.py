"""Read local colour order independently of the size or position of a ring opening."""
import math

import numpy as np
from PIL import Image


def _runs(indices):
    return [v for v in np.split(indices, np.flatnonzero(np.diff(indices) > 1) + 1) if len(v)]


def _swatches(pixels, pitch):
    # Discard antialiased edges and narrow runs. A sustained change can also
    # mark adjacent fills with no white separator.
    chroma = np.ptp(pixels, axis=1)
    valid = (chroma >= 45) & (pixels.min(axis=1) <= 190)
    swatches = []
    for block in _runs(np.flatnonzero(valid)):
        first = 0
        for end in range(1, len(block) + 1):
            if end != len(block) and np.max(np.abs(pixels[block[end]] - pixels[block[end - 1]])) <= 32:
                continue
            run = block[first:end]
            first = end
            if len(run) * pitch < 2.5 or len(run) < 3:
                continue
            color = np.median(pixels[run], axis=0)
            if np.quantile(np.max(np.abs(pixels[run] - color), axis=1), .8) > 20:
                continue
            if swatches and np.max(np.abs(color - swatches[-1][0])) < 24:
                swatches[-1][1] += len(run)
            else:
                swatches.append([color, len(run)])
    if not 2 <= len(swatches) <= 12 or sum(v[1] for v in swatches) < .46 * len(pixels):
        return []
    return ["#%02X%02X%02X" % tuple(np.rint(rgb).astype(int)) for rgb, _ in swatches]


def _sample(image, centre, radii, angle, width):
    cx, cy = centre
    rx, ry = radii
    scale = min(rx, ry)
    extent = scale * math.radians(width)
    if extent < 38 or not 4 <= width <= 95:
        return {}
    steps = min(900, max(90, int(extent * 1.6)))
    theta = np.radians(np.linspace(angle - width * .49, angle + width * .49, steps))
    radial = np.linspace(.72, 1.025, 230)[:, None]
    x = np.floor(cx + rx * radial * np.sin(theta)).astype(int)
    y = np.floor(cy - ry * radial * np.cos(theta)).astype(int)
    if x.min() < 0 or y.min() < 0 or x.max() >= image.width or y.max() >= image.height:
        return {}
    # Restrict conversion to the sampled rectangle, even for high-DPI pages.
    left, top = int(x.min()), int(y.min())
    crop = image.crop((left, top, int(x.max()) + 1, int(y.max()) + 1)).convert("RGBA")
    frame = Image.new("RGB", crop.size, "white")
    frame.paste(crop, mask=crop.getchannel("A"))
    pixels = np.asarray(frame, dtype=np.int16)[y - top, x - left]
    coverage = ((np.ptp(pixels, axis=2) >= 45) & (pixels.min(axis=2) <= 190)).mean(axis=1)
    bands = _runs(np.flatnonzero(coverage >= .54))
    candidates = []
    for band in bands:
        start, stop = band[0], band[-1]
        thickness = radial[stop, 0] - radial[start, 0]
        if (start == 0 or stop == len(radial) - 1 or thickness * scale < 3 or thickness > .09
                or len(band) < 3):
            continue
        core = band[len(band)//5:len(band)-len(band)//5]
        mid = np.median(pixels[core], axis=0)
        colors = _swatches(mid, extent / steps)
        if colors:
            candidates.append((float(thickness * coverage[core].mean()), colors))
    candidates.sort(reverse=True)
    if not candidates or (len(candidates) > 1 and candidates[1][0] > .65 * candidates[0][0]):
        return {}
    return {"center_deg": round(angle, 2), "clockwise_swatches": candidates[0][1]}


def opening_swatches(image, ring):
    """Report approximate pixel samples only where both measured breaks contain a clear band."""
    profile = ring.get("angular_allocation") or {}
    if not profile or min(image.size) < 320 or image.width * image.height > 50_000_000:
        return []
    try:
        a, w = profile["break_centres_deg"], profile["break_widths_deg"]
        if (len(a) != 2 or len(w) != 2 or not all(0 <= x < 360 for x in a)
                or not all(4 <= x <= 95 for x in w) or abs((a[0] - a[1] + 180) % 360 - 180) < 110):
            return []
        xy = [v * k / 100 for v, k in zip(ring["center_pct_xy"], image.size)]
        radii = ring["radii_px_xy"]
        if len(radii) != 2 or not all(90 < r <= max(image.size) for r in radii):
            return []
        both = [_sample(image, xy, radii, centre, span) for centre, span in zip(a, w)]
        return both if all(both) else []
    except (IndexError, KeyError, TypeError, ValueError, ArithmeticError, OSError):
        return []
