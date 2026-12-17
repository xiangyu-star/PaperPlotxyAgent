"""Universal Rotated-OBB PDF Text Collision & Clipping Auditor for PaperPlotxyAgent.

Works across ANY R or Python scientific figure PDF (Circos, volcano, scatter, heatmap,
GSEA, multi-panel tracks, etc.) without figure-specific hardcoding:
1. Extracts every live text label from `preview.pdf` via PyMuPDF `rawdict`, merging
   adjacent inline spans (e.g., italics + superscripts such as `x` + `2` or
   `A` + `+`) into single logical labels so superscripts never false-positive
   against their own base word.
2. Computes each label's true rotated tight Oriented Bounding Box (OBB) aligned with
   the text baseline direction vector `dir`, trimming glyph-bearing whitespace.
3. Uses the Separating Axis Theorem (SAT) to detect every genuinely overlapping label
   pair and every label clipped by the PDF page boundary.
4. Optionally renders a zoomed `text_collision_grid.png` around the Top-4 worst collision
   clusters directly from the PDF/PNG so `visual_critique_figures` inspects text legibility
   and overlap instead of focusing only on interior color regions.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from tools.radial_layout import radial_capacity
from tools.radial_row_probe import probe_slots
from tools.radial_ticks import radial_tick_hints
from tools.membership_evidence import membership_evidence
from tools.text_clip import inspect_radial_ink, inspect_text_clips


def _load_font(size: int = 15) -> ImageFont.ImageFont:
    for candidate in (
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\segoeui.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _chars_obb(
    direction: tuple[float, float],
    chars: list[dict[str, Any]],
    fallback_bbox: tuple[float, float, float, float],
    trim_u: float = 0.02,
    trim_v: float = 0.14,
) -> tuple[list[tuple[float, float]], tuple[float, float, float, float]]:
    """Compute true rotation-invariant tight ink OBB corners and axis-aligned bbox.

    Uses each character's exact baseline `origin` and font `size` projected along
    baseline `u = dir` and perpendicular `v = (-uy, ux)`. This completely avoids the
    up-to-1.4x phantom thickness inflation that occurs when axis-aligned PyMuPDF
    `char["bbox"]` rectangles are projected onto rotated normals (e.g. at 45 deg).
    """
    dx, dy = direction
    norm = math.hypot(dx, dy) or 1.0
    ux, uy = dx / norm, dy / norm
    vx, vy = -uy, ux

    valid_chars = [
        ch
        for ch in chars
        if str(ch.get("c", "")).strip() and ch.get("origin") is not None and float(ch.get("_size", 0.0)) > 0.0
    ]

    if valid_chars:
        # Verify which side of baseline is "above" using actual glyph bbox centers vs origins
        diffs = []
        for ch in valid_chars:
            ox, oy = ch["origin"]
            x0, y0, x1, y1 = ch["bbox"]
            diffs.append(((0.5 * (x0 + x1) - ox) * vx) + ((0.5 * (y0 + y1) - oy) * vy))
        if (sum(diffs) / len(diffs)) > 0.0:
            vx, vy = -vx, -vy

        ordered = sorted(valid_chars, key=lambda ch: ch["origin"][0] * ux + ch["origin"][1] * uy)
        u_starts: list[float] = []
        u_ends: list[float] = []
        v_tops: list[float] = []
        v_bots: list[float] = []

        for idx, ch in enumerate(ordered):
            c = str(ch["c"])
            ox, oy = ch["origin"]
            sz = float(ch["_size"])
            ou = ox * ux + oy * uy
            ov = ox * vx + oy * vy

            u_starts.append(ou)
            if idx + 1 < len(ordered):
                next_ou = ordered[idx + 1]["origin"][0] * ux + ordered[idx + 1]["origin"][1] * uy
                if next_ou > ou + 0.05 * sz:
                    u_ends.append(next_ou)
                else:
                    adv = 0.28 if c in "ilIj1!.," else (0.76 if c in "MWm" else 0.54)
                    u_ends.append(ou + adv * sz)
            else:
                adv = 0.28 if c in "ilIj1!.," else (0.76 if c in "MWm" else 0.54)
                u_ends.append(ou + adv * sz)

            if c == "*":
                v_tops.append(ov - 0.72 * sz)
                v_bots.append(ov - 0.28 * sz)
            else:
                is_tall = c.isupper() or c.isdigit() or c in "bdfhklt!|?()[]/+-"
                is_desc = c in "gjpqy,_()"
                v_tops.append(ov - (0.70 if is_tall else 0.52) * sz)
                v_bots.append(ov + (0.18 if is_desc else 0.02) * sz)

        u0, u1 = min(u_starts), max(u_ends)
        v0, v1 = min(v_tops), max(v_bots)
        du = (u1 - u0) * trim_u
        if u1 - u0 > 2 * du:
            u0 += du
            u1 -= du
    else:
        pts: list[tuple[float, float]] = []
        if chars:
            for ch in chars:
                if not str(ch.get("c", "")).strip():
                    continue
                cx0, cy0, cx1, cy1 = ch["bbox"]
                pts.extend([(cx0, cy0), (cx1, cy0), (cx1, cy1), (cx0, cy1)])
        if not pts:
            x0, y0, x1, y1 = fallback_bbox
            pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        us = [p[0] * ux + p[1] * uy for p in pts]
        vs = [p[0] * vx + p[1] * vy for p in pts]
        u0, u1 = min(us), max(us)
        v0, v1 = min(vs), max(vs)
        du = (u1 - u0) * trim_u
        dv = (v1 - v0) * trim_v
        if u1 - u0 > 2 * du:
            u0 += du
            u1 -= du
        if v1 - v0 > 2 * dv:
            v0 += dv
            v1 -= dv

    corners = [
        (u0 * ux + v0 * vx, u0 * uy + v0 * vy),
        (u1 * ux + v0 * vx, u1 * uy + v0 * vy),
        (u1 * ux + v1 * vx, u1 * uy + v1 * vy),
        (u0 * ux + v1 * vx, u0 * uy + v1 * vy),
    ]
    xs = [c[0] for c in corners]
    ys = [c[1] for c in corners]
    return corners, (min(xs), min(ys), max(xs), max(ys))


def _sat_overlap_depth(
    c1: list[tuple[float, float]],
    c2: list[tuple[float, float]],
) -> float:
    """Return minimum separating-axis penetration depth (>0 if overlapping, 0 otherwise)."""
    min_pen = float("inf")
    for poly in (c1, c2):
        for i in range(4):
            p1, p2 = poly[i], poly[(i + 1) % 4]
            ex, ey = p2[0] - p1[0], p2[1] - p1[1]
            length = math.hypot(ex, ey)
            if length < 1e-6:
                continue
            ax, ay = -ey / length, ex / length
            p_a = [p[0] * ax + p[1] * ay for p in c1]
            p_b = [p[0] * ax + p[1] * ay for p in c2]
            pen = min(max(p_a), max(p_b)) - max(min(p_a), min(p_b))
            if pen <= 0.0:
                return 0.0
            if pen < min_pen:
                min_pen = pen
    return min_pen if min_pen < float("inf") else 0.0


def _is_annotation_marker(text: str) -> bool:
    t = text.strip()
    return t in {"NS", "ns", "n.s."} or (len(t) > 0 and set(t) <= {"*"})


def _is_numeric_tick(text: str) -> bool:
    t = text.strip()
    if len(t) < 2:
        return False
    # Pure multi-digit numbers (e.g. 500, 1000, 1500, 0.05) are axis ticks, not superscripts
    cleaned = t.lstrip("+-")
    return cleaned.replace(".", "", 1).isdigit()


# Allow for PDF writers that round the two components of a text matrix.
_SAME_DIRECTION = math.cos(math.radians(0.25))


def _isolated_paint_runs(spans):
    """Exclude adjacent style pieces of one phrase, not tightly packed rotated words.

    A title can contain an italic item followed by a superscript. Its middle
    fragment is not an independent occurrence of that item's label.
    """
    isolated, previous = [], None
    seen, joined = set(), set()
    for span in spans:
        chars = span["chars"]
        if (not chars or span.get("type") not in (0, 1) or not span.get("opacity", 0) > 0
                or not 0 < span.get("size", 0) or len(chars) > 2048):
            previous = None
            continue
        text = "".join(chr(c[0]) for c in chars).strip()
        if not text:
            continue
        direction = tuple(span["dir"])
        origin = tuple(chars[0][2])
        stamp = text, direction, origin, tuple(chars[-1][2])
        if stamp in seen:  # fill plus stroke
            continue
        seen.add(stamp)
        x, y = origin
        ux, uy = direction
        if not all(math.isfinite(v) for v in (x, y, ux, uy, *span["bbox"])):
            previous = None
            continue
        if previous:
            p, q = previous["dir"]
            if ux*p + uy*q > _SAME_DIRECTION:
                _, _, (a, b), box, *_ = previous["chars"][-1]
                em = max(previous["size"], span["size"])
                step = (x-a)*p + (y-b)*q
                shift = abs((x-a)*q - (y-b)*p)
                # Two separate radial labels can be almost collinear and
                # even touch. Require a shared baseline or a size change.
                script = min(previous["size"], span["size"]) < .9*em
                inline = (abs(ux*q - uy*p) < .0006 and shift < .015*em)
                if (0 < step <= math.hypot(box[2]-box[0], box[3]-box[1]) + .36*em
                        and (inline or (script and shift <= .74*em))):
                    joined.update((len(isolated)-1, len(isolated)))
        previous = span
        run = {"text": text, "dir": direction, "bbox": tuple(span["bbox"])}
        # Preserve measured paint properties locally. Only aggregate matches
        # against the current drawing's style map may leave the comparison.
        if span.get("type") == 0 and span.get("colorspace") in (1, 3):
            run["fill_style"] = (span.get("color"), span.get("flags"), span["size"], span.get("opacity"))
        isolated.append(run)
    return [run for i, run in enumerate(isolated) if i not in joined]


def _trace_directions(page, painted=None) -> dict:
    """Recover individual baselines lost when rawdict coalesces nearby text.

    Keep rawdict's character bounds and reading order. A trace may include
    overprints or omit synthetic spaces, so never zip the two extraction APIs.
    """
    directions = {}
    try:
        spans = page.get_texttrace()
        for span in spans:
            dx, dy = span["dir"]
            length = math.hypot(dx, dy)
            if not length:
                continue
            direction = dx / length, dy / length
            for code, _, (x, y), *_ in span["chars"]:
                key = code, round(x, 2), round(y, 2)
                if directions.setdefault(key, direction) != direction:
                    directions[key] = None  # Ambiguous overprint, use the raw line.
    except (AttributeError, RuntimeError, TypeError, ValueError, KeyError):
        return {}
    if painted is not None and 0 < len(spans) <= 10000:
        try:
            painted.extend(_isolated_paint_runs(spans))
        except (KeyError, IndexError, TypeError, ValueError, OverflowError):
            pass  # Optional evidence must not alter the geometric audit.
    return directions


def _baseline_runs(line: dict, direction: tuple[float, float], trace_dirs=None):
    """Separate neighboring labels that MuPDF grouped into one text line.

    Even a single span can contain two rotated ticks. Compare glyph origins
    along the main baseline normal, ignoring ordinary advance, font
    changes at the same height and smaller inline sub/superscripts.
    """
    run_dir = direction
    run = []
    base_size = 0.0
    base_line = 0.0
    for span in line.get("spans", []):
        size = float(span.get("size", 0.0))
        for char in span.get("chars", []):
            if char["c"].strip():
                x, y = char["origin"]
                traced = None
                if trace_dirs and len(char["c"]) == 1:
                    traced = trace_dirs.get((ord(char["c"]), round(x, 2), round(y, 2)))
                if not base_size:
                    run_dir = traced or direction
                ux, uy = run_dir
                baseline = ux * y - uy * x
                similar_size = min(size, base_size) >= 0.9 * max(size, base_size)
                # A changed angle alone can be ordinary curved lettering.
                # Require an actual step perpendicular to the baseline too.
                turned = traced and ux * traced[0] + uy * traced[1] < _SAME_DIRECTION
                tolerance = (0.2 if similar_size or turned else 0.75) * max(size, base_size)
                # A numeric tick and a larger heading can be collinear. MuPDF
                # may join their *separate* paint operations with an inferred
                # space. Extending the numeral's box over the heading and its
                # superscripts creates a false collision with a neighbouring
                # tick. Never split a literal space or a tight inline script.
                after_tick = False
                if (run and not similar_size and size > base_size and char["c"].isalpha()
                        and run[-1].get("synthetic") and run[-1]["c"].isspace()):
                    sx, sy = run[-1]["origin"]
                    after_tick = ((x - sx) * ux + (y - sy) * uy >= .4 * size
                                  and _is_numeric_tick("".join(c["c"] for c in run[:-1])))
                if base_size and (after_tick or abs(baseline - base_line) > max(0.1, tolerance)):
                    if after_tick:
                        run.pop()
                    yield run
                    run = []
                    base_size = 0.0
                    run_dir = traced or direction
                    baseline = run_dir[0] * y - run_dir[1] * x
                if size > base_size:
                    base_line, base_size = baseline, size
            run.append({**char, "_size": size, "_dir": run_dir})
    if run:
        yield run


def _glyph_boxes_meet(a: dict, b: dict) -> bool:
    """Reject empty corners of overlapping label boxes, e.g. a distant descender."""
    left = [char["bbox"] for char in a["chars"] if char["c"].strip()]
    right = [char["bbox"] for char in b["chars"] if char["c"].strip()]
    # Keep the conservative label-level verdict if glyph metrics are missing.
    if any(x0 >= x1 or y0 >= y1 for x0, y0, x1, y1 in left + right):
        return True
    return any(x0 < x3 and x2 < x1 and y0 < y3 and y2 < y1
               for x0, y0, x1, y1 in left for x2, y2, x3, y3 in right)


def _merge_inline_superscript_lines(labels: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge split plotmath/superscript lines sharing the same baseline angle and small gap.

    For example, R plotmath often emits `Area (m` and its superscript `2` (or
    `Group A` + `+`) as two separate PDF lines at the exact same rotation angle
    where the modifier is smaller (`< 0.88 * base_size`) and sits right at the tail
    of the base label. Never merges significance markers (`NS`, `*****`) or equal-size
    distinct gene labels.
    """
    if len(labels) <= 1:
        return labels
    used = [False] * len(labels)
    merged: list[dict[str, Any]] = []
    for i, a in enumerate(labels):
        if used[i]:
            continue
        if _is_annotation_marker(a["text"]):
            used[i] = True
            merged.append(a)
            continue
        group = [a]
        used[i] = True
        changed = True
        while changed:
            changed = False
            g_dir = group[0]["dir"]
            g_chars = [ch for item in group for ch in item["chars"]]
            _, g_aabb = _chars_obb(g_dir, g_chars, group[0]["bbox"], trim_u=0.0, trim_v=0.0)
            g_size = max(item["font_size"] for item in group)
            ux, uy = g_dir
            vx, vy = -uy, ux
            g_pts = [
                (g_aabb[0], g_aabb[1]),
                (g_aabb[2], g_aabb[1]),
                (g_aabb[2], g_aabb[3]),
                (g_aabb[0], g_aabb[3]),
            ]
            gu_min = min(p[0] * ux + p[1] * uy for p in g_pts)
            gu_max = max(p[0] * ux + p[1] * uy for p in g_pts)
            gv_mid = 0.5 * (
                min(p[0] * vx + p[1] * vy for p in g_pts) + max(p[0] * vx + p[1] * vy for p in g_pts)
            )
            for j, b in enumerate(labels):
                if used[j] or _is_annotation_marker(b["text"]):
                    continue
                dot = g_dir[0] * b["dir"][0] + g_dir[1] * b["dir"][1]
                if dot < _SAME_DIRECTION:
                    continue
                b_size = b["font_size"]
                # Must be a genuinely smaller superscript/subscript (or base of one)
                smaller = min(g_size, b_size)
                larger = max(g_size, b_size)
                if smaller >= larger * 0.90:
                    continue
                small_txt = b["text"] if b_size < g_size else group[0]["text"]
                if len(small_txt) > 4 or _is_numeric_tick(small_txt):
                    continue
                b_pts = [
                    (b["bbox"][0], b["bbox"][1]),
                    (b["bbox"][2], b["bbox"][1]),
                    (b["bbox"][2], b["bbox"][3]),
                    (b["bbox"][0], b["bbox"][3]),
                ]
                bu_min = min(p[0] * ux + p[1] * uy for p in b_pts)
                bu_max = max(p[0] * ux + p[1] * uy for p in b_pts)
                bv_mid = 0.5 * (
                    min(p[0] * vx + p[1] * vy for p in b_pts) + max(p[0] * vx + p[1] * vy for p in b_pts)
                )
                # Genuine superscript/subscript trails immediately at the tail of the larger base label
                if b_size < g_size:
                    trail_gap = bu_min - gu_max
                else:
                    trail_gap = gu_min - bu_max
                dv = abs(bv_mid - gv_mid)
                if -0.35 * larger <= trail_gap <= 0.35 * larger and dv <= larger * 0.65:
                    group.append(b)
                    used[j] = True
                    changed = True
        if len(group) == 1:
            merged.append(a)
        else:
            ux, uy = group[0]["dir"]
            group.sort(
                key=lambda item: (item["bbox"][0] + item["bbox"][2]) * 0.5 * ux
                + (item["bbox"][1] + item["bbox"][3]) * 0.5 * uy
            )
            all_chars = [ch for item in group for ch in item["chars"]]
            text = "".join(item["text"] for item in group)
            corners, aabb = _chars_obb(group[0]["dir"], all_chars, group[0]["bbox"])
            merged.append(
                {
                    "text": text,
                    "dir": group[0]["dir"],
                    "chars": all_chars,
                    "corners": corners,
                    "bbox": aabb,
                    "font_size": round(max(item["font_size"] for item in group), 2),
                }
            )
    return merged


def suggest_text_move(label: dict, labels: list[dict], width: float, height: float) -> dict | None:
    """Find a short individual move clear of all other text boxes and page edges.

    This is guidance only. It cannot account for non-text artwork or replace a
    rendered comparison. Coordinates are points from the upper-left PDF corner.
    """
    x0, y0, x1, y1 = label["bbox"]
    radius = min(24.0, max(4.0, label["font_size"] * 2))
    margin = 0.25
    reach = radius + math.sqrt(2) * margin + 0.01
    nearby = [other for other in labels if other is not label and
              other["bbox"][0] <= x1 + reach and other["bbox"][2] >= x0 - reach and
              other["bbox"][1] <= y1 + reach and other["bbox"][3] >= y0 - reach]
    ux, uy = label["dir"]
    directions = [(ux, uy), (-uy, ux), (1, 0), (0, 1)]
    directions += [(math.cos(i * math.pi / 12), math.sin(i * math.pi / 12)) for i in range(1, 12)]
    # Inflate the candidate rectangle slightly to keep ink from touching.
    corners = label["corners"]
    center = ((x0 + x1) / 2, (y0 + y1) / 2)
    # The optical box trims side bearings, which can hide several points at
    # the end of a long line. A move must also clear the measured page ink.
    overhang = label.get("edge_depths_pt", {})
    min_dx = overhang["left"] + margin if "left" in overhang else -radius
    max_dx = -overhang["right"] - margin if "right" in overhang else radius
    min_dy = overhang["top"] + margin if "top" in overhang else -radius
    max_dy = -overhang["bottom"] - margin if "bottom" in overhang else radius
    expanded = []
    for x, y in corners:
        a, b = x - center[0], y - center[1]
        forward = math.copysign(margin, a * ux + b * uy)
        normal = math.copysign(margin, -a * uy + b * ux)
        expanded.append((x + forward * ux - normal * uy, y + forward * uy + normal * ux))
    for step in range(1, int(radius * 4) + 1):
        for vx, vy in directions:
            for distance in (step / 4, -step / 4):
                dx, dy = round(vx * distance, 2), round(vy * distance, 2)
                if not (min_dx <= dx <= max_dx and min_dy <= dy <= max_dy):
                    continue
                moved = [(x + dx, y + dy) for x, y in expanded]
                if not all(0 <= x <= width and 0 <= y <= height for x, y in moved):
                    continue
                if any(_sat_overlap_depth(moved, other["corners"]) > 0 for other in nearby):
                    continue
                return {"label": label["text"], "dx_pt": dx, "dy_pt": dy,
                        "anchor_pt": [round(v, 2) for v in center]}
    return None


def _stroke_candidates(page) -> list:
    """Short isolated strokes only. Some PDF backends encode straight leaders as cubic paths."""
    candidates = []
    if not hasattr(page, "get_cdrawings"):
        return candidates
    for drawing in page.get_cdrawings():
        if drawing["type"] != "s" or len(drawing["items"]) != 1:
            continue
        item = drawing["items"][0]
        if item[0] not in {"l", "c"}:
            continue
        (x, y), (u, v) = item[1], item[-1]
        length = math.hypot(u-x, v-y)
        if not 2 < length < 120:
            continue
        if any(abs((a-x)*(v-y) - (b-y)*(u-x)) > 0.1*length for a, b in item[2:-1]):
            continue
        candidates.append(((x, y), (u, v)))
        if len(candidates) >= 3000:
            break
    return candidates


def _stroke_label_hints(labels, strokes):
    """Advisory only. A stroke may be hidden below a text mask or intentionally placed."""
    hits = []
    if not strokes:
        return hits
    for label in labels:
        x0, y0, x1, y1 = label["bbox"]
        ux, uy = label["dir"]
        axes = []
        for dx, dy in ((ux, uy), (-uy, ux)):
            projected = [x*dx + y*dy for x, y in label["corners"]]
            axes.append((dx, dy, min(projected)+0.35, max(projected)-0.35))
        for a, b in strokes:
            if (max(a[0], b[0]) <= x0 or min(a[0], b[0]) >= x1
                    or max(a[1], b[1]) <= y0 or min(a[1], b[1]) >= y1):
                continue
            start, end = 0.0, 1.0
            for dx, dy, low, high in axes:
                val = a[0]*dx + a[1]*dy
                delta = (b[0]-a[0])*dx + (b[1]-a[1])*dy
                if low >= high or (abs(delta) < 1e-7 and not low < val < high):
                    end = 0
                    break
                if abs(delta) >= 1e-7:
                    lo, hi = sorted(((low-val)/delta, (high-val)/delta))
                    start, end = max(start, lo), min(end, hi)
            if (end-start)*math.dist(a, b) > 0.9:
                hits.append({"text": label["text"][:100], "endpoints_pt": [
                    [round(x, 2), round(y, 2)] for x, y in (a, b)]})
                break
        if len(hits) == 8:
            break
    return hits


def _page_text(page, fitz, *, raw):
    """Keep a partial line intact, including characters wholly beyond the page."""
    flags = fitz.TEXTFLAGS_TEXT & ~getattr(fitz, "TEXT_MEDIABOX_CLIP", 0)
    if raw:
        flags |= getattr(fitz, "TEXT_ACCURATE_BBOXES", 0)
    data = page.get_text("rawdict" if raw else "dict", flags=flags, clip=fitz.INFINITE_RECT())
    # Ignore standalone off-page labels (e.g. neighboring cropped panels).
    for block in data["blocks"]:
        if "lines" in block:
            block["lines"] = [line for line in block["lines"] if page.rect.intersects(line["bbox"])]
    return data


def _edge_ink(page, raw, fitz, *, nearby=None) -> dict:
    """Test just the glyph outlines that can cross an edge within box tolerance.

    Text boxes include blank bearings. Rendering a narrow strip of only the
    suspect glyph avoids counting a nearby axis, photo or full-bleed background.
    No document scripts, images or external references are copied to the strip.
    """
    w, h = page.rect.width, page.rect.height
    # Keep the half point immediately inside the page for a tie-break between
    # equally clean trials. A narrow positive margin is not a clipping error.
    inset = .5 if nearby is not None else 0.
    candidates = {}
    for block in raw.get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                for ch in span.get("chars", []):
                    x0, y0, x1, y1 = ch["bbox"]
                    if not ch["c"].strip() or min(x0, y0, w-x1, h-y1) > max(.1, inset):
                        continue
                    origin = tuple(round(v, 2) for v in ch["origin"])
                    candidates[origin] = (x0, y0, x1, y1)
    if not candidates:
        return {}
    svg = page.get_svg_image(text_as_path=True)
    outlines = dict(re.findall(r'<path id="(font_\w+)" d="([MmLlHhVvCcSsQqTtAaZz0-9eE.,+ \n-]+)"', svg))
    hits = {}
    for key, matrix in re.findall(
            r'<use data-text="[^"]*" xlink:href="#(font_\w+)" transform="matrix\(([0-9eE.,+ -]+)\)"', svg):
        values = matrix.replace(",", " ").split()
        if len(values) != 6 or key not in outlines:
            continue
        origin = tuple(round(float(v), 2) for v in values[-2:])
        if origin not in candidates:
            continue
        x0, y0, x1, y1 = candidates[origin]
        width, height = min(64., x1-x0+2), min(64., y1-y0+2)
        for edge, gap in (("left", x0), ("right", w-x1), ("top", y0), ("bottom", h-y1)):
            if gap > max(.1, inset):
                continue
            # A one-point strip misses entire leading or trailing glyphs.
            depth_pt = min(64, max(1, math.ceil(1 - gap)))
            if edge in {"left", "right"}:
                x, y = (-depth_pt if edge == "left" else w-inset), y0-1
                dx, dy = depth_pt+inset, height
            else:
                x, y = x0-1, (-depth_pt if edge == "top" else h-inset)
                dx, dy = width, depth_pt+inset
            strip = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{dx}" height="{dy}" '
                     f'viewBox="{x} {y} {dx} {dy}"><path d="{outlines[key]}" '
                     f'transform="matrix({matrix})"/></svg>')
            scale = 32
            with fitz.open(stream=strip.encode(), filetype="svg") as doc:
                pix = doc[0].get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=True)
            alpha = Image.frombytes("RGBA", (pix.width, pix.height), pix.samples).getchannel("A")
            box = alpha.point(lambda v: 255 if v >= 128 else 0).getbbox()
            if box:
                depth = {"left": pix.width-box[0], "right": box[2],
                         "top": pix.height-box[1], "bottom": box[3]}[edge] - int(inset * scale)
                if depth >= 2:
                    hits.setdefault(origin, {})[edge] = round(depth / scale, 3)
                elif nearby is not None:
                    margin = max(0., round(-depth / scale, 3))
                    nearby[edge] = min(nearby.get(edge, inset), margin)
    return hits


def _print_fit(width_pt, height_pt, sizes):
    """Show how common live label sizes would change if the whole page were fitted."""
    width, height = width_pt * 25.4 / 72, height_pt * 25.4 / 72
    if min(width, height) <= 0 or not sizes:
        return {}
    scale = min(183 / width, 247 / height)
    if scale >= .999:
        return {}
    return {"page_mm": [round(width, 1), round(height, 1)], "comparison_box_mm": [183, 247],
            "scale": round(scale, 5),
            "common_label_sizes": [{"native_pt": pt, "fitted_pt": round(pt * scale, 2), "count": count}
                                   for pt, count in sizes.most_common(4)]}


def audit_pdf_text_collisions(
    pdf_path: str | Path,
    min_penetration_pt: float = 0.45,
    clip_tolerance_pt: float = 0.5,
) -> dict[str, Any]:
    """Audit live vector text labels in `pdf_path` for OBB overlaps and page clipping."""
    pdf_p = Path(pdf_path).resolve()
    if not pdf_p.is_file():
        return {"ok": False, "available": False, "error": f"PDF not found: {pdf_p}"}

    try:
        import pymupdf as fitz  # type: ignore
    except Exception:
        try:
            import fitz  # type: ignore
        except Exception:
            return {"ok": False, "available": False, "error": "PyMuPDF (pymupdf/fitz) not installed"}

    with fitz.open(str(pdf_p)) as doc:
        if doc.page_count < 1:
            return {"ok": False, "available": True, "error": "PDF has zero pages"}
        page = doc[0]
        pw, ph = float(page.rect.width), float(page.rect.height)
        raw = _page_text(page, fitz, raw=True)
        painted = []
        trace_dirs = _trace_directions(page, painted)
        clip_coverage = {}
        internal_clips = inspect_text_clips(page, fitz, coverage=clip_coverage)
        near_edges = {}
        try:
            edge_ink = _edge_ink(page, raw, fitz, nearby=near_edges)
        except (RuntimeError, ValueError, AttributeError):
            edge_ink = {}
            near_edges.clear()
        try:
            strokes = _stroke_candidates(page)
        except (RuntimeError, ValueError):
            strokes = []

    raw_labels: list[dict[str, Any]] = []
    for block in raw.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            dx, dy = line.get("dir", (1.0, 0.0))
            norm = math.hypot(dx, dy) or 1.0
            direction = (dx / norm, dy / norm)
            for chars in _baseline_runs(line, direction, trace_dirs):
                text = "".join(char["c"] for char in chars).strip()
                if not text:
                    continue
                run_dir = next(char["_dir"] for char in chars if char["c"].strip())
                corners, aabb = _chars_obb(run_dir, chars, tuple(line["bbox"]))
                raw_labels.append({
                    "text": text,
                    "dir": run_dir,
                    "chars": chars,
                    "corners": corners,
                    "bbox": aabb,
                    "font_size": round(max(char["_size"] for char in chars), 2),
                })

    labels = _merge_inline_superscript_lines(raw_labels)

    affected = {}
    clipped: list[dict[str, Any]] = []
    for item in labels:
        x0, y0, x1, y1 = item["bbox"]
        depths = {}
        for char in item["chars"]:
            origin = tuple(round(v, 2) for v in char["origin"])
            for edge, depth in edge_ink.get(origin, {}).items():
                depths[edge] = max(depth, depths.get(edge, 0))
        outside = {}
        if depths:
            item["edge_depths_pt"] = depths
            edge = max(depths, key=depths.get)
            outside = {"edge": edge, "ink_beyond_pt": depths[edge], "edge_depths_pt": depths}
        if (
            outside or x0 < -clip_tolerance_pt
            or y0 < -clip_tolerance_pt
            or x1 > pw + clip_tolerance_pt
            or y1 > ph + clip_tolerance_pt
        ):
            affected[id(item)] = item
            clipped.append(
                {
                    "text": item["text"],
                    "font_size": item["font_size"],
                    **outside,
                    "bbox_norm": [round(x0 / pw, 4), round(y0 / ph, 4), round(x1 / pw, 4), round(y1 / ph, 4)],
                }
            )

    collisions: list[dict[str, Any]] = []
    hits = Counter()
    n = len(labels)
    for i in range(n):
        a = labels[i]
        ab = a["bbox"]
        for j in range(i + 1, n):
            b = labels[j]
            bb = b["bbox"]
            if ab[2] <= bb[0] or bb[2] <= ab[0] or ab[3] <= bb[1] or bb[3] <= ab[1]:
                continue
            pen = _sat_overlap_depth(a["corners"], b["corners"])
            if pen >= min_penetration_pt and _glyph_boxes_meet(a, b):
                affected[id(a)] = a
                affected[id(b)] = b
                hits[id(a)] += 1
                hits[id(b)] += 1
                ux0 = min(ab[0], bb[0])
                uy0 = min(ab[1], bb[1])
                ux1 = max(ab[2], bb[2])
                uy1 = max(ab[3], bb[3])
                collisions.append(
                    {
                        "label_a": a["text"],
                        "label_b": b["text"],
                        "size_a_pt": a["font_size"],
                        "size_b_pt": b["font_size"],
                        "penetration_pt": round(pen, 2),
                        "center_norm": [
                            round(((ux0 + ux1) * 0.5) / pw, 4),
                            round(((uy0 + uy1) * 0.5) / ph, 4),
                        ],
                        "bbox_pt": [round(ux0, 2), round(uy0, 2), round(ux1, 2), round(uy1, 2)],
                    }
                )

    collisions.sort(key=lambda c: c["penetration_pt"], reverse=True)
    sizes = Counter(item["font_size"] for item in labels)
    print_fit = _print_fit(pw, ph, sizes)
    # A single misplaced title can cover an entire column. Preserve distinct
    # anchors for repeated labels and expose the page margins even if a local
    # move within the search radius is impossible.
    shared = {}
    for key, count in hits.most_common(8):
        if count < 2:
            break
        item = affected[key]
        x0, y0, x1, y1 = item["bbox"]
        shared[key] = {
            "label": item["text"],
            "anchor_pt": [round((x0 + x1) / 2, 2), round((y0 + y1) / 2, 2)],
            "collision_count": count,
            "page_clearance_pt": {"left": round(x0, 2), "right": round(pw - x1, 2),
                                  "top": round(y0, 2), "bottom": round(ph - y1, 2)},
        }
    capacity = radial_capacity(labels, hits, pw, ph)
    # Tangential titles and crowded labels can defeat a common baseline fit.
    # A separate vector-cell check can still distinguish spacing from data.
    oblique = sum(min(abs(v) for v in item["dir"]) > .04 for item in labels)
    matching = (membership_evidence(pdf_p, [item["text"] for item in labels],
                                    runs=labels, center=capacity.get("center_pt_xy"), painted=painted)
                if capacity or oblique >= 24 else {})
    if capacity and len(collisions) <= 12:
        # A cheap broad-phase pass has already located the ring. Only inspect
        # actual ink when isolated descender contacts could change the diagnosis.
        try:
            with fitz.open(str(pdf_p)) as document:
                ticks = radial_tick_hints(document[0], fitz, capacity.get("center_pt_xy"))
                if ticks:
                    capacity["numeric_track_hints"] = ticks
                probe = probe_slots(pdf_p, matching, pw, ph) if not collisions and not clipped else {}
                capacity["ink"] = inspect_radial_ink(document[0], fitz, capacity["center_pt_xy"], row_probe=probe)
                ink = capacity["ink"]
                scenario = ink.pop("one_row_probe", {})
                if ink.get("available") and ink["label_count"] < capacity["radial_labels"]:
                    ink["partial_coverage"] = True
                elif scenario:
                    capacity["one_row_probe"] = scenario
        except (OSError, RuntimeError, ValueError, IndexError):
            capacity["ink"] = {"available": False, "contact_count": None, "examples": []}
    moves = []
    for key in sorted(affected, key=lambda key: hits[key], reverse=True)[:8]:
        move = suggest_text_move(affected[key], labels, pw, ph)
        if move:
            moves.append({**shared.get(key, {}), **move})
    return {
        "ok": True,
        "available": True,
        "pdf": str(pdf_p),
        "page_size_pt": [round(pw, 2), round(ph, 2)],
        "page_size_mm": [round(pw * 25.4 / 72.0, 2), round(ph * 25.4 / 72.0, 2)],
        **({"print_fit": print_fit} if print_fit else {}),
        "total_labels": len(labels),
        "label_sizes_pt": [{"pt": value, "count": count} for value, count in sorted(sizes.items())],
        "collision_count": len(collisions),
        "clipped_count": len(clipped),
        **({"near_edge_ink_pt": near_edges} if near_edges and not clipped else {}),
        "internal_clip_check_complete": clip_coverage["complete"],
        **({"internal_clip_warnings": internal_clips} if internal_clips else {}),
        "clipped_labels": clipped[:15],
        "top_collisions": collisions[:25],
        "all_collisions": collisions,
        "stroke_label_hints": _stroke_label_hints(labels, strokes),
        "shared_anchors": list(shared.values()),
        "candidate_moves": moves,
        **({"membership_coverage": matching} if matching else {}),
        **({"radial_capacity": capacity} if capacity else {}),
    }


def _text_layout_key(page):
    """Compare measured characters and poses, without retaining any label strings."""
    from hashlib import sha256

    try:
        glyphs = []
        for run in page.get_texttrace():
            if run["type"] not in (0, 1) or run["opacity"] <= 0 or not page.rect.intersects(run["bbox"]):
                continue
            if len(glyphs) + len(run["chars"]) > 30000:
                return None
            family = re.sub(r"^[A-Z]{6}\+", "", run["font"])
            style = (family, run["flags"], round(run["size"], 3),
                     tuple(round(x, 5) for x in run["dir"]))
            for code, _, origin, _ in run["chars"]:
                if code in (-1, 65533):
                    return None
                glyphs.append((code, tuple(round(v, 2) for v in origin), style))
        if not glyphs:
            return None
        return sha256(repr((tuple(page.rect), sorted(glyphs))).encode("utf8")).digest()
    except (ArithmeticError, AttributeError, KeyError, RuntimeError, TypeError, ValueError):
        return None


def compare_label_layouts(baseline: Path, candidates: list[Path]) -> dict:
    """Rank local variants of the same PDF. This is not a visual release gate."""
    from collections import Counter
    from statistics import median
    import pymupdf
    from tools.vector_ring import occupancy_summary
    from tools.radial_trial_compare import baseline_context, placement_comparison
    from tools.signed_input import signed_input

    def profile(path):
        with pymupdf.open(path) as doc:
            if doc.page_count != 1:
                raise ValueError("Layout comparison requires one page per PDF.")
            page = doc[0]
            spans = [span for block in _page_text(page, pymupdf, raw=False)["blocks"]
                     for line in block.get("lines", []) for span in line.get("spans", [])
                     if span["text"].strip()]
            chars = Counter(c for span in spans for c in span["text"] if not c.isspace())
            size = median(span["size"] for span in spans) if spans else 0
            return chars, size, tuple(round(x, 1) for x in page.rect), _text_layout_key(page)

    if not 1 <= len(candidates) <= 12:
        raise ValueError("Compare one to twelve candidate layouts.")
    chars, size, page, baseline_key = profile(baseline)
    if not chars:
        raise ValueError("Baseline has no selectable text. Keep text as text for this diagnostic.")
    base_audit = audit_pdf_text_collisions(baseline)
    if not base_audit.get("ok"):
        raise ValueError("Baseline PDF audit unavailable.")
    base_total = base_audit["collision_count"] + base_audit["clipped_count"]

    def warnings(audit):
        ring = audit.get("radial_capacity", {})
        ink = ring.get("ink", {})
        measured = ink.get("label_count") if ink.get("available") else None
        expected = ring.get("radial_labels")
        return {**({"near_edge_ink_pt": audit["near_edge_ink_pt"]} if audit.get("near_edge_ink_pt") else {}),
                "internal_clip_warnings": len(audit.get("internal_clip_warnings", [])),
                "internal_clip_check_complete": audit.get("internal_clip_check_complete", False),
                "radial_ink_labels": measured, "radial_labels": expected,
                "radial_ink_contacts": ink.get("contact_count") if measured else None}

    original = warnings(base_audit)
    active = baseline.absolute()
    spacing = baseline_context(active, base_audit)
    package = active.parent.parent
    grid = occupancy_summary(base_audit.get("membership_coverage"))
    if (not grid or active != package / "example_output/preview.pdf" or package.name != "package"
            or active.resolve() != active):
        grid = {}

    def same_grid(candidate):
        """Check temporary PDFs against the *same* input; never read their sidecars."""
        if not grid:
            return {}
        try:
            target = candidate.absolute()
            if (target.resolve(strict=True) != target or not target.is_relative_to(package.parent / "_work")
                    or target.stat().st_nlink != 1 or target.stat().st_size > 16 << 20):
                return {}
            with pymupdf.open(target) as doc:
                painted = []
                _trace_directions(doc[0], painted)
            if not painted:
                return {}
            trial = signed_input(package / "example_input", [r["text"] for r in painted],
                                 pdf=target, painted=painted)
            match = occupancy_summary(trial)
            if (not match or match["grid_id"] != grid["grid_id"]
                    or match["cells_measured"] != grid["cells_measured"]):
                return {}
            return {"cells_measured": grid["cells_measured"],
                    "possible_radial_slots": match["possible_radial_slots"],
                    "baseline_possible_radial_slots": grid["possible_radial_slots"]}
        except (OSError, ValueError, RuntimeError, TypeError, KeyError):
            return {}

    # Compare like with like. An active report can use line extraction, but
    # independent proof PDFs are measured from isolated paint operations.
    if grid and grid["ray_basis"] != "paint_runs":
        with pymupdf.open(active) as doc:
            runs = []
            _trace_directions(doc[0], runs)
        from_spans = occupancy_summary(signed_input(package / "example_input", [r["text"] for r in runs],
                                                   pdf=active, painted=runs)) if runs else {}
        grid = from_spans if from_spans.get("grid_id") == grid["grid_id"] else {}
    results = []
    designs = {baseline_key: "baseline"} if baseline_key else {}
    for index, path in enumerate(candidates):
        try:
            observed, font, extent, key = profile(path)
            audit = audit_pdf_text_collisions(path)
            if not audit.get("ok"):
                raise ValueError("PDF audit unavailable")
            removed, added = chars - observed, observed - chars
            missing = sum(removed.values())
            collisions = audit["collision_count"]
            clipped = audit["clipped_count"]
            repeated = {}
            if key:
                if key in designs:
                    repeated = {"same_measured_text_as": designs[key]}
                else:
                    designs[key] = index
            results.append({
                "candidate": index, "file": path.name, "collisions": collisions, "clipped": clipped,
                **repeated,
                **warnings(audit),
                **(same_grid(path) if not missing and extent == page else {}),
                **(placement_comparison(spacing, path, audit) if not missing and not added and extent == page else {}),
                "missing_glyphs": missing, "extra_glyphs": sum(added.values()),
                "removed_characters": dict(removed.most_common(12)),
                "added_characters": dict(added.most_common(12)),
                "median_pt": round(font, 2), "same_canvas": extent == page,
                "comparable": not missing and extent == page and font >= size * .9,
                "examples": [[c["label_a"], c["label_b"]] for c in audit["top_collisions"][:3]],
                "clipped_labels": [x["text"] for x in audit["clipped_labels"][:3]],
                "shared_anchors": audit["shared_anchors"][:3],
                "moves_right_down_pt": audit["candidate_moves"][:2],
            })
        except (ValueError, RuntimeError, OSError, KeyError) as exc:
            results.append({"candidate": index, "file": path.name, "comparable": False,
                            "error_type": type(exc).__name__})
    # A lower sum can hide a new crop or trade a clipped label for a collision.
    # Keep all candidates visible, but only recommend a strict improvement.
    def improves(row):
        if not row["comparable"]:
            return False
        if row.get("possible_radial_slots", 0) < row.get("baseline_possible_radial_slots", 0):
            return False
        old_ink, new_ink = original["radial_ink_contacts"], row["radial_ink_contacts"]
        if old_ink is not None and (new_ink is None or new_ink > old_ink):
            return False
        # A different clip or unsupported text run can hide a contact without
        # moving any ink. Compare both absolute coverage and the ring fraction.
        if old_ink is not None:
            measured, prior = row["radial_ink_labels"], original["radial_ink_labels"]
            expected, prior_expected = row["radial_labels"], original["radial_labels"]
            if (measured < prior or not expected or not prior_expected
                    or min(measured, expected) * prior_expected < min(prior, prior_expected) * expected):
                return False
        if row["internal_clip_warnings"] > original["internal_clip_warnings"]:
            return False
        if ((original["internal_clip_warnings"] or original["internal_clip_check_complete"])
                and not row["internal_clip_check_complete"]):
            return False
        return (row["collisions"] + row["clipped"] < base_total
                or row.get("closer_at_same_style") is True
                or (old_ink is not None and new_ink < old_ink and measured >= expected)
                or (row["internal_clip_check_complete"]
                    and row["internal_clip_warnings"] < original["internal_clip_warnings"]))

    eligible = [r for r in results if improves(r)
                and r["collisions"] <= base_audit["collision_count"]
                and r["clipped"] <= base_audit["clipped_count"]]
    best = min(eligible, key=lambda r: (r["collisions"] + r["clipped"], r["clipped"],
                                        r["internal_clip_warnings"], r["radial_ink_contacts"] is None,
                                        r["radial_ink_contacts"] or 0,
                                        r.get("outward_p90_pt", math.inf),
                                        abs(r["median_pt"] - size),
                                        -min(r.get("near_edge_ink_pt", {}).values(), default=.5)), default=None)
    # A proof can outrank every other proof and still contain many defects.
    # Surface this before the per-file list, which may be truncated for context.
    summary = {}
    action = ("No strict improvement without regressions. Keep the baseline and inspect "
              "local glyph bounds, spacing and rotation before another trial.")
    if best:
        remaining = {k: best[k] for k in ("collisions", "clipped", "internal_clip_warnings",
                                           "radial_ink_contacts") if best.get(k)}
        if remaining:
            summary["best_remaining"] = remaining
            action = ("The best local proof is a partial improvement. Check the remaining contacts or "
                      "clipping in the proof and refine the affected layer before a full render and review.")
        else:
            action = ("Check coverage and apply the improved settings to source. Redraw all layers and "
                      "run visual_critique_figures. This comparison cannot approve a release.")
    repeated = [r["candidate"] for r in results if "same_measured_text_as" in r]
    if repeated:
        summary["repeated_text_layouts"] = repeated
        action += (" Some variants repeat measured glyph origins, orientations, type and size. "
                   "Check limits, device rounding or ineffective overrides before repeating this sweep. "
                   "Colour and non-text layers may differ.")
    return {"ok": True, "best_index": best["candidate"] if best else None, **summary,
            "next_action": action, "results": results,
            "baseline_warnings": original,
            "baseline_median_pt": round(size, 2), "baseline_issues": base_total,
            "baseline_collisions": base_audit["collision_count"], "baseline_clipped": base_audit["clipped_count"],
            "note": "Zero-based input index. Character deltas show up to 12 types per direction. "
                    "Check sign, case, decimal and exponent changes against the source before choosing a layout. "
                    "Possible radial slots count cells reached by any name ray on unchanged grids. "
                    "Fewer occupied cells are not recommended. Inspect leaders and mark associations. "
                    "Glyph counts alone cannot establish label identity. "
                    "Reduced measurement coverage is not evidence of better spacing. "
                    + ("Near-edge ink is within 0.5 pt of the page, not necessarily clipped. "
                       "Prefer a little space in a tie. " if any(r.get("near_edge_ink_pt") for r in results) else "")
                    + ("Where measured, outward_p90_pt is extra ink distance from each cell on unchanged vector "
                       "geometry. Compare type separately. " if spacing else "")
                    + "Check label identity, order, plot size and readability against the original. "
                    + ("Keep the baseline until a better layout is measured." if not best else
                       "The ranking only compares the submitted proofs.")}


def render_text_collision_grid(
    pdf_path: str | Path,
    audit_result: dict[str, Any],
    output_path: str | Path,
    max_panels: int = 4,
) -> str | None:
    """Render a 2x2 zoomed inspection sheet of the worst text-collision/clipping clusters."""
    collisions = audit_result.get("all_collisions") or []
    clipped = audit_result.get("clipped_labels") or []
    ink = audit_result.get("radial_capacity", {}).get("ink", {}).get("examples", [])
    internal = audit_result.get("internal_clip_warnings", [])
    if not any((collisions, clipped, ink, internal)) or max_panels < 1:
        return None

    try:
        import pymupdf as fitz  # type: ignore
    except Exception:
        try:
            import fitz  # type: ignore
        except Exception:
            return None

    pdf_p = Path(pdf_path).resolve()
    out_p = Path(output_path).resolve()
    out_p.parent.mkdir(parents=True, exist_ok=True)

    with fitz.open(str(pdf_p)) as doc:
        page = doc[0]
        pw, ph = float(page.rect.width), float(page.rect.height)

    # Include both kinds of advisory evidence before filling remaining slots
    # with conventional overlaps. Never let a viewport outline hide the ink.
    clusters: list[dict[str, Any]] = []
    from itertools import zip_longest
    detail_limit = max(1, max_panels - int(bool(collisions)) - int(bool(clipped)))
    for pair in zip_longest(ink, internal):
        for ex in pair:
            if not ex or not ex.get("bbox_pt") or len(clusters) >= detail_limit:
                continue
            bx0, by0, bx1, by1 = ex["bbox_pt"]
            cx, cy = (bx0 + bx1) / (2 * pw), (by0 + by1) / (2 * ph)
            if any(math.hypot(cx - c["cx"], cy - c["cy"]) < .04 for c in clusters):
                continue
            title = (f"CHECK CLIP: {ex['text'][:22]} ({ex['edge']})" if "edge" in ex else
                     f"CHECK INK: {ex['text_a'][:15]} / {ex['text_b'][:15]}")
            clusters.append({"cx": cx, "cy": cy, "title": title,
                             "boxes_pt": [ex["bbox_pt"]], "detail": True})
    for col in collisions:
        if len(clusters) >= max_panels - int(bool(clipped) and max_panels > 1):
            break
        cx, cy = col["center_norm"]
        if all(math.hypot(cx - c["cx"], cy - c["cy"]) >= 0.18 for c in clusters):
            clusters.append(
                {
                    "cx": cx,
                    "cy": cy,
                    "title": f"OVERLAP: {col['label_a'][:14]} <-> {col['label_b'][:14]} ({col['penetration_pt']}pt)",
                    "boxes_pt": [col["bbox_pt"]],
                }
            )
        else:
            # Attach to nearest cluster for red highlighting
            nearest = min(clusters, key=lambda c: math.hypot(cx - c["cx"], cy - c["cy"]))
            if not nearest.get("detail") and len(nearest["boxes_pt"]) < 12:
                nearest["boxes_pt"].append(col["bbox_pt"])
        if len(clusters) >= max_panels:
            break

    for cl in clipped:
        if len(clusters) >= max_panels:
            break
        bx0, by0, bx1, by1 = cl["bbox_norm"]
        cx, cy = (bx0 + bx1) * 0.5, (by0 + by1) * 0.5
        if all(math.hypot(cx - c["cx"], cy - c["cy"]) >= 0.18 for c in clusters):
            clusters.append(
                {
                    "cx": cx,
                    "cy": cy,
                    "title": f"CLIPPED: {cl['text'][:20]} ({cl['font_size']}pt)",
                    "boxes_pt": [[bx0 * pw, by0 * ph, bx1 * pw, by1 * ph]],
                }
            )

    if not clusters:
        return None

    tile_w, tile_h = 520, 420
    banner_h = 34
    font_hdr = _load_font(15)

    tiles: list[Image.Image] = []
    for idx, cl in enumerate(clusters, 1):
        # Render directly from vector data. The ordinary 216 DPI overview
        # cannot resolve a descender contact smaller than one display pixel.
        aspect = tile_w / tile_h
        a, b, u, v = cl["boxes_pt"][0]
        minimum = 28 if cl.get("detail") else min(.26 * pw, .21 * ph * aspect)
        width = min(pw, ph * aspect, max(minimum, (u-a) + 14, (v-b + 12) * aspect))
        height = width / aspect
        x0 = max(0., min(pw - width, cl["cx"] * pw - width / 2))
        y0 = max(0., min(ph - height, cl["cy"] * ph - height / 2))
        scale = min(32., 1.5 * tile_w / width)
        with fitz.open(str(pdf_p)) as doc:
            pix = doc[0].get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False,
                                    clip=fitz.Rect(x0, y0, x0+width, y0+height))
            sub = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        draw_sub = ImageDraw.Draw(sub)
        for bx0, by0, bx1, by1 in cl["boxes_pt"]:
            rx0, ry0 = bx0 * scale - pix.x, by0 * scale - pix.y
            rx1, ry1 = bx1 * scale - pix.x, by1 * scale - pix.y
            margin = max(7, scale * .75) if cl.get("detail") else 3
            draw_sub.rectangle([rx0 - margin, ry0 - margin, rx1 + margin, ry1 + margin],
                               outline=(220, 38, 38), width=2)
        sub = sub.resize((tile_w, tile_h), Image.Resampling.LANCZOS)
        panel = Image.new("RGB", (tile_w, tile_h + banner_h), (255, 255, 255))
        dp = ImageDraw.Draw(panel)
        dp.rectangle([0, 0, tile_w, banner_h], fill=(153, 27, 27))
        dp.text((10, 8), f"T{idx} | {cl['title']}", fill=(255, 255, 255), font=font_hdr)
        panel.paste(sub, (0, banner_h))
        tiles.append(panel)

    cols = 2 if len(tiles) > 1 else 1
    rows = (len(tiles) + cols - 1) // cols
    pad = 14
    pw_t, ph_t = tiles[0].size
    grid = Image.new("RGB", (cols * pw_t + (cols + 1) * pad, rows * ph_t + (rows + 1) * pad), (241, 245, 249))
    for i, t in enumerate(tiles):
        r, c = divmod(i, cols)
        grid.paste(t, (pad + c * (pw_t + pad), pad + r * (ph_t + pad)))
    grid.save(out_p)
    return str(out_p)
