"""Spot a radial number displaced onto a coloured track. Advisory evidence only."""
from __future__ import annotations

import math
import re
from statistics import median


def _coloured_fraction(page, fitz, span):
    """Sample the final page, so masks, clipping and overpainting are respected."""
    box = fitz.Rect(span["bbox"])
    if box.is_empty or max(box.width, box.height) > 160 or not page.rect.contains(box):
        return None
    # Use small local crops, not a full-page bitmap at text resolution.
    scale = min(6, max(2, 22 / span["size"]))
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=box, alpha=False,
                          colorspace=fitz.csRGB, annots=False)
    dx, dy = span["dir"]
    pixels = pix.samples_mv
    total = coloured = 0
    for ch in span["chars"]:
        x0, y0, x1, y1 = ch[3]
        cx, cy = (x0+x1)/2, (y0+y1)/2
        for t in (-.12, 0, .12):
            for u in (-.28, -.14, 0, .14, .28):
                x = int((cx + (dx*t-dy*u)*span["size"])*scale)-pix.x
                y = int((cy + (dy*t+dx*u)*span["size"])*scale)-pix.y
                if 0 <= x < pix.width and 0 <= y < pix.height:
                    i = y*pix.stride + 3*x
                    rgb = pixels[i:i+3]
                    total += 1
                    coloured += max(rgb)-min(rgb) >= 48
    return coloured/total if total >= 12 else None


def radial_tick_hints(page, fitz, center) -> dict:
    """Look for local exceptions to a shared row of neutral numeric labels.

    A number over colour can be intentional. Require a repeated value on the
    usual baseline and another distinct numeric level. Do not propose offsets,
    infer data, or change a collision count or a verdict.
    """
    try:
        if page.rotation or not center or len(center) != 2:
            return {}
        cx, cy = center
        numbers = []
        for run in page.get_texttrace():
            chars = run["chars"]
            if (not 1 <= len(chars) <= 12 or run.get("type") != 0 or run.get("opacity", 0) < .8
                    or not 2 <= run["size"] <= 30 or run.get("colorspace") not in (1, 3)):
                continue
            colour = run["color"]
            if not colour or max(colour)-min(colour) > .08 or max(colour) > .6:
                continue
            text = "".join(chr(ch[0]) for ch in chars)
            if not re.fullmatch(r"[+−-]?[0-9]+(?:[.][0-9]+)?", text):
                continue
            dx, dy = run["dir"]
            points = [((ch[3][0]+ch[3][2])/2-cx, (ch[3][1]+ch[3][3])/2-cy) for ch in chars]
            if any(abs(x*dy-y*dx) > max(2*run["size"], .04*math.hypot(x, y)) for x, y in points):
                continue
            radius = min(math.hypot(x, y) for x, y in points)
            if .15*min(page.rect.width, page.rect.height) < radius and math.isfinite(radius):
                numbers.append((text, radius, run))
            if len(numbers) > 256:
                return {}
        if len(numbers) < 6:
            return {}
        size = median(span["size"] for _, _, span in numbers)
        row = [(k, r, s) for k, r, s in numbers if abs(s["size"]-size) <= .06*size]
        if len(row) < 6:
            return {}
        normal = median(r for _, r, _ in row)
        near = [k for k, r, _ in row if abs(r-normal) <= .65*size]
        if len(near) < .7*len(row) or len(set(near)) < 2:
            return {}
        inside = [(k, r, span) for k, r, span in row if k in near and normal-r > 1.25*size]
        if not 1 <= len(inside) <= min(6, .3*len(row)):
            return {}
        hits = []
        for text, r, span in inside:
            fraction = _coloured_fraction(page, fitz, span)
            if fraction is None or fraction < .25:
                continue
            x0, y0, x1, y1 = span["bbox"]
            hits.append(dict(value=text, center_pt=[round((x0+x1)/2, 2), round((y0+y1)/2, 2)],
                             inward_pt=round(normal-r, 2), coloured_fraction=round(fraction, 2)))
        if hits:
            return {"observed": len(row), "near_common_row": len(near), "examples": hits,
                    "check": "Inspect these inward numeric labels against the published axis. "
                             "Coloured pixels occur within their glyph areas. If unintended, keep ticks off "
                             "the coloured track and preserve the scale anchors. This is not an overlap verdict."}
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, RuntimeError, ArithmeticError):
        pass
    return {}
