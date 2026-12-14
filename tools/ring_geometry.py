"""Conservative measurements of one prominent, roughly circular plot ring.

Angles are image bearings in degrees, clockwise from the top. Measurements
describe pixels only: a gap in a coloured outer band need not be a gap in
an underlying axis, and a colour's bearing is not a plotting start angle.
"""
from __future__ import annotations

import numpy as np
from PIL import Image


def _center(ink: np.ndarray) -> tuple[float, float] | None:
    # Opposite curved edges vote for their midpoint. Self-convolution counts
    # all pairs with a given coordinate sum, without enumerating those pairs.
    # Requiring changes on both axes reduces votes from text rows and rules.
    dy, dx = np.gradient(ink)
    weight = np.clip(np.minimum(np.abs(dx), np.abs(dy)) - 6, 0, 48)
    energy = np.sum(weight ** 2)
    if not energy:
        return None
    shape = tuple(1 << (2 * n - 2).bit_length() for n in ink.shape)
    spectrum = np.fft.rfft2(weight, s=shape, axes=(0, 1))
    votes = np.fft.irfft2(spectrum ** 2, s=shape, axes=(0, 1))
    y, x = np.unravel_index(votes.argmax(), votes.shape)
    if votes[y, x] < 0.14 * energy:
        return None
    return float(x) / 2, float(y) / 2


def _ellipse(ink: np.ndarray, cx: float, cy: float, theta: np.ndarray) -> tuple[float, float, float] | None:
    """Find the outermost well-supported edge with a concentric inner edge."""
    h, w = ink.shape
    short = min(h, w)
    max_x, max_y = min(cx, w - 1 - cx), min(cy, h - 1 - cy)
    radii = np.arange(max(16, round(short * .13)), min(max_x, short * .66) + 1)
    if not radii.size or max_y < 16:
        return None
    # Form radial contrast profiles once. Each candidate samples the same
    # one-degree bearings, irrespective of the ellipse's aspect ratio.
    r = np.arange(int(short * .67) + 4)[:, None]
    sx, sy = np.sin(theta), -np.cos(theta)
    x = np.rint(cx + r * sx).astype(int).clip(0, w - 1)
    y = np.rint(cy + r * sy).astype(int).clip(0, h - 1)
    profile = ink[y, x]
    gradient = np.zeros_like(profile)
    gradient[1:-1] = profile[:-2] - profile[2:]
    outward = np.clip((gradient - 8) / 55, 0, 1)
    ratios = np.exp(np.arange(-25, 26) * .01)
    factor = 1 / np.hypot(sx, sy / ratios[:, None])
    bearings = np.arange(len(theta))
    # Keep the search bounded even for large source rasters.
    indices = np.rint(radii[:, None, None] * factor).astype(np.int32)
    indices.clip(0, len(r) - 1, out=indices)
    scores = outward[indices, bearings].mean(axis=2)
    scores[radii[:, None] * ratios > max_y + 1] = 0
    peaks = scores.max(axis=1)
    if peaks.max() < .56:
        return None
    # A thin perimeter may be weaker than a high-contrast inner track.
    padded = np.pad(peaks, 1)
    candidates = np.flatnonzero((peaks >= max(.48, .70 * peaks.max()))
                                & (peaks >= padded[:-2]) & (peaks >= padded[2:]))
    i = candidates[-1]
    j = scores[i].argmax()
    rx, ry = radii[i], radii[i] * ratios[j]
    inner = np.arange(max(3, int(rx * .15)), rx)[:, None]
    positions = np.rint(inner * factor[j]).astype(int)
    inward = np.clip((-gradient[positions, bearings] - 8) / 55, 0, 1)
    if inward.mean(axis=1).max() < .37:
        return None
    return float(rx), float(ry), float(peaks[i])


def _gaps(signal: np.ndarray) -> list[dict]:
    """Report sustained low-contrast runs, joining intervals across north."""
    missing = signal < .30 * np.median(signal)
    starts = np.flatnonzero(missing & ~np.roll(missing, 1))
    stops = np.flatnonzero(~missing & np.roll(missing, 1))
    gaps = []
    for start in starts:
        width = int(((stops - start) % 360).min())
        if width >= 6:
            gaps.append({"center_deg": float((start + (width - 1) / 2) % 360),
                         "width_deg": width})
    return sorted(gaps, key=lambda gap: -gap["width_deg"])[:6]


def _bands(colors: np.ndarray, theta: np.ndarray) -> list[dict]:
    """Group observed hues and report only spatially concentrated groups."""
    # Project away the neutral component. Pairwise cosine similarity selects
    # hues from this image, independent of the palette or its brightness.
    vectors = colors - colors.mean(axis=1, keepdims=True)
    vectors /= np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1)
    similar = vectors @ vectors.T >= np.cos(np.deg2rad(30))
    visible = np.ptp(colors, axis=1) >= 20
    bands = []
    for _ in range(4):
        counts = (similar & visible).sum(axis=1)
        members = similar[np.argmax(counts * visible)] & visible
        if members.sum() < 30:
            break
        visible[members] = False
        direction = np.exp(1j * theta[members]).mean()
        if abs(direction) >= .55:
            bands.append({
                "center_deg": round(float(np.angle(direction, deg=True)), 1) % 360,
                "coverage_deg": int(members.sum()),
                "mean_rgb": np.rint(colors[members].mean(axis=0)).astype(int).tolist(),
                "concentration": round(float(abs(direction)), 3),
            })
    return bands


def inspect_ring(image: Image.Image) -> dict:
    """Estimate a dominant ring from a native PIL image, without mutating it.

    Coordinates are percentages of the original width and height, measured
    from the top left. The scalar radius is the equal-area radius of the two
    fitted semi-axes. Small, cropped or weakly supported rings may abstain.
    """
    absent = {"available": False, "center_pct_xy": None, "radius_px": None,
              "radius_pct_short_side": None}
    width, height = image.size
    scale = min(1., 512 / max(width, height, 1))
    w, h = round(width * scale), round(height * scale)
    if min(w, h) < 48:
        return absent
    sample = image
    if image.mode not in ("RGB", "L", "RGBA") or "transparency" in image.info:
        sample = image.convert("RGBA")
    sample = sample.resize((w, h), Image.Resampling.BILINEAR)
    if sample.mode == "RGBA":
        background = Image.new("RGB", (w, h), "white")
        background.paste(sample, mask=sample.getchannel("A"))
        sample = background
    rgb = np.asarray(sample.convert("RGB"), dtype=np.float32)
    border = np.concatenate((rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]))
    ink = np.max(np.abs(rgb - np.median(border, axis=0)), axis=2)
    center = _center(ink)
    if center is None:
        return absent
    cx, cy = center
    theta = np.deg2rad(np.arange(360))
    fit = _ellipse(ink, cx, cy, theta)
    if fit is None:
        return absent
    rx, ry, support = fit
    # Sample a narrow strip inside the measured perimeter. Contrast is a
    # fallback for monochrome drawings where colour gaps have no meaning.
    r = 1 / np.hypot(np.sin(theta) / rx, np.cos(theta) / ry)
    strip = r + np.arange(-max(2, round(.02 * rx)), 2)[:, None]
    x = np.rint(cx + strip * np.sin(theta)).astype(int).clip(0, w - 1)
    y = np.rint(cy - strip * np.cos(theta)).astype(int).clip(0, h - 1)
    pixels = rgb[y, x]
    # A saturated canvas must not fill the openings in a coloured trace.
    chroma = np.minimum(np.ptp(pixels, axis=2), ink[y, x])
    colored = np.median(chroma.max(axis=0)) >= 25
    signal = chroma.max(axis=0) if colored else ink[y, x].max(axis=0)
    colors = pixels[chroma.argmax(axis=0), np.arange(360)]
    colors[chroma.max(axis=0) < 20] = 0

    center_pct = [(cx + .5) * 100 / w, (cy + .5) * 100 / h]
    axes = [rx * width / w, ry * height / h]
    radius = (axes[0] * axes[1]) ** .5
    return {
        "available": True,
        "center_pct_xy": [round(c, 2) for c in center_pct],
        "center_offset_pct_xy": [round(c - 50, 2) for c in center_pct],
        "radii_px_xy": [round(a, 1) for a in axes],
        "radius_px": round(radius, 1),
        "radius_pct_short_side": round(100 * radius / min(width, height), 2),
        "outer_edge_support": round(support, 3),
        "angle_convention": "degrees clockwise from top",
        "gap_signal": "chromatic" if colored else "contrast",
        "outer_band_gaps": _gaps(signal),
        "color_bands": _bands(colors, theta) if colored else [],
    }
