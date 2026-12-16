"""Locate a crop in the task's original figure for visual QA."""
from hashlib import sha256
from io import BytesIO
import math
from pathlib import Path
import re
from statistics import median

import numpy as np
from PIL import Image, ImageChops, ImageDraw


def print_scale(panel_width: int, full_width: int) -> dict:
    """Conditional estimates only. The actual page placement takes precedence."""
    ratio = panel_width / full_width
    return {"width_fraction": round(ratio, 5),
            "if_full_width_89_mm": round(89 * ratio, 2),
            "if_full_width_183_mm": round(183 * ratio, 2)}


def _unique_pdf_labels(page, bounds, masked=None):
    """Match whole, visible, single-size lines. Do not turn clipped words into labels."""
    import pymupdf

    rotation = page.rotation_matrix
    labels = {}
    for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]:
        for line in block.get("lines", []):
            box = pymupdf.Rect(line["bbox"]) * rotation
            if not bounds.contains(box) or box.is_empty or (masked and masked.intersects(box)):
                continue
            spans = line["spans"]
            text = " ".join("".join(s["text"] for s in spans).split())
            if (not text or len(text) > 120 or not any(c.isalnum() for c in text)
                    or re.fullmatch(r"[A-Za-z]\.?|\([A-Za-z]\)", text)
                    or any(s.get("alpha", 255) <= 0 or not s.get("char_flags", 24) & 24 for s in spans)):
                continue
            sizes = [s["size"] for s in spans if s["text"].strip()]
            if not all(math.isfinite(v) and v > 0 for v in sizes) or max(sizes) - min(sizes) > .01:
                labels[text] = None
                continue
            dx, dy = line["dir"]
            direction = (dx * rotation.a + dy * rotation.c, dx * rotation.b + dy * rotation.d)
            size = sizes[0]
            if text in labels:
                # Overprinting the same label for emphasis is common in journal PDFs.
                prev = labels[text]
                if (prev and abs(prev[0] - size) <= .01 and prev[1] == direction
                        and all(abs(a - b) <= .1 for a, b in zip(prev[2], box))):
                    continue
                labels[text] = None
            else:
                labels[text] = size, direction, box
    return {name: row for name, row in labels.items() if row}


def equal_width_typography(work: Path, context: dict, generated_pdf: Path) -> dict:
    """Advisory measurements for a pixel-located source_context and a single-page plot."""
    import pymupdf

    if not isinstance(context, dict) or not generated_pdf:
        return {}
    try:
        work = Path(work).resolve()
        relative = Path(context["source"])
        if relative.anchor or ".." in relative.parts:
            return {}
        source, output = work / relative, Path(generated_pdf)
        if (not source.resolve().is_relative_to(work)
                or any(p.suffix.lower() != ".pdf" or p.is_symlink() or not p.is_file()
                       for p in (source, output))):
            return {}
        number = context["page"]
        crop = pymupdf.Rect(context["crop_pt"])
        if (type(number) is not int or number < 1 or crop.is_empty or crop.is_infinite
                or not all(math.isfinite(v) for v in crop)):
            return {}
        masked = None
        if context.get("white_edge_change_xyxy"):
            # Mask coordinates are local to the rendered panel, in pixels.
            pixels = pymupdf.Rect(context["crop_xyxy"])
            local = pymupdf.Rect(0, 0, pixels.width, pixels.height)
            masked = pymupdf.Rect(context["white_edge_change_xyxy"]) * local.torect(crop)
        with pymupdf.open(source) as paper, pymupdf.open(output) as plot:
            if (not paper.is_pdf or not plot.is_pdf or paper.needs_pass or plot.needs_pass
                    or number > len(paper) or len(plot) != 1):
                return {}
            page, preview = paper[number - 1], plot[0]
            # Rendering rounds out to the next pixel at the right and bottom.
            if not (page.rect + (0, 0, 1, 1)).contains(crop) or preview.rect.is_empty:
                return {}
            original = _unique_pdf_labels(page, crop, masked)
            generated = _unique_pdf_labels(preview, preview.rect)
            width = preview.rect.width
    except (AssertionError, KeyError, OSError, RuntimeError, TypeError, ValueError, IndexError, OverflowError):
        return {}

    pairs = []
    for text in original.keys() & generated.keys():
        ref, (x, y), _ = original[text]
        got, (u, v), _ = generated[text]
        if x * u + y * v > .999:
            pairs.append(((got / width) / (ref / crop.width), text, ref, got))
    if not pairs:
        return {}
    pairs.sort()
    ratio = median(row[0] for row in pairs)
    # Keep headings and annotations visible even if one size dominates the labels.
    indices = {0, len(pairs) // 2, len(pairs) - 1}
    styles = {(round(pairs[i][2], 2), round(pairs[i][3], 2)) for i in indices}
    for i, (_, _, ref, got) in enumerate(pairs):
        style = round(ref, 2), round(got, 2)
        if len(indices) < 6 and style not in styles:
            indices.add(i)
            styles.add(style)
    examples = []
    for i in sorted(indices):
        value, label, ref, got = pairs[i]
        examples.append({"label": label, "reference_pt": round(ref, 3), "generated_pt": round(got, 3),
                         "ratio": round(value, 4), "if_same_canvas_font_pt": round(got / value, 3)})
    return {
        "source_page": number, "source_crop_pt": list(crop), "generated_width_pt": round(width, 3),
        "unique_matches": len(pairs), "median_ratio": round(ratio, 4),
        "ratio_range": [round(pairs[0][0], 4), round(pairs[-1][0], 4)], "examples": examples,
        "if_same_fonts_canvas_width_mm": round(width * ratio * 25.4 / 72, 2),
        "note": "Generated / reference PDF font size at equal displayed width (full generated page "
                "vs verified reference crop). Above 1 means larger generated text. Only for a common "
                "scale error, keep fonts fixed and multiply both canvas dimensions by the ratio, "
                "or keep the canvas fixed and divide fonts by it. Check sparse or mixed matches "
                "locally. Margins, glyph shape, weight, outlined and raster text require visual review.",
    }


def _match(parent: Image.Image, panel: Image.Image, rerender=None):
    """Anchor on a non-blank row, then require a unique full pixel match."""
    w, h = panel.size
    anchors = []
    for y in range(0, h, max(1, h // 29)):
        row = panel.crop((0, y, w, y + 1))
        variety = len(row.getcolors(w))
        if variety >= 2:
            anchors.append((variety, y, row.tobytes()))
    if not anchors:
        return None
    anchors.sort(reverse=True)
    data = parent.tobytes()
    possible = None
    for _, y, needle in anchors[:4]:
        start = 0
        row_boxes = set()
        for _ in range(64):
            pos = data.find(needle, start)
            if pos < 0:
                break
            start = pos + 1
            if pos % 3:
                continue
            line, left = divmod(pos // 3, parent.width)
            top = line - y
            if top < 0 or top + h > parent.height or left + w > parent.width:
                continue
            row_boxes.add((left, top, left+w, top+h))
        else:
            continue
        if row_boxes:
            possible = row_boxes if possible is None else possible & row_boxes
    if not possible or len(possible) > 8:
        return None
    found = None
    for box in possible:
        identical = ImageChops.difference(parent.crop(box), panel).getbbox() is None
        if not identical and rerender:
            # MuPDF can antialias strokes differently at a clip's edge. Require
            # exact equality after rendering just the candidate rectangle.
            clipped = rerender(box)
            identical = clipped.size == panel.size and ImageChops.difference(clipped, panel).getbbox() is None
        if identical:
            if found is not None:
                return None
            found = box
    return found


def _registered_image(path, digest):
    """Use the very bytes we hashed. A workspace copy alone is not a receipt."""
    if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
        return None
    meta = path.stat()
    if path.resolve() != path or meta.st_nlink != 1 or not 0 < meta.st_size <= 32 * 1024**2:
        return None
    with path.open("rb") as stream:
        raw = stream.read(meta.st_size + 1)
    if len(raw) == meta.st_size and sha256(raw).hexdigest() == digest:
        return BytesIO(raw)
    return None


def _match_raster(parent, panel, *, verified):
    """Permit one small, wholly white corner only on authenticated source bytes."""
    changes = {}

    def inspect(box):
        crop = parent.crop(box)
        delta = _white_edge_change(crop, panel)
        if delta:
            x0, y0, x1, y1 = delta
            if (min(x1, panel.width - x0) <= .10 * panel.width
                    and min(y1, panel.height - y0) <= .10 * panel.height
                    and panel.crop(delta).getextrema() == ((255, 255),) * 3):
                changes[box] = delta
                return panel
        return crop

    bounds = _match(parent, panel, inspect if verified else None)
    return bounds, changes.get(bounds)


def _raster_corner_candidate(panel):
    """Flag an isolated dark shape for inspection. Pixels cannot identify a letter."""
    w, h = panel.size
    short = min(w, h)
    if short < 180:
        return None
    side = min(180, math.ceil(.10 * short))
    a = np.asarray(panel.crop((0, 0, side, side)).convert("RGB"))
    y, x = np.nonzero(a.min(axis=2) < 165)
    if len(x) < 12:
        return None
    l, t, r, b = int(x.min()), int(y.min()), int(x.max()) + 1, int(y.max()) + 1
    size = max(r-l, b-t)
    if (min(r-l, b-t) < 4 or size > side*.55 or max(l, t) > size
            or not .25 <= (r-l)/(b-t) <= 1.45 or r+size//2 > side or b+size//2 > side
            or np.ptp(a, axis=2).max() > 40 or a.min() > 95
            or not .12 < len(x)/((r-l)*(b-t)) < .84):
        return None
    # Include nearby compression artifacts when the remaining margin is
    # completely white. Otherwise give no bounds for editing a raster.
    y, x = np.nonzero(a.min(axis=2) < 255)
    right, bottom = int(x.max()) + 1, int(y.max()) + 1
    if right > r+8 or bottom > b+8 or max(right, bottom) >= side-1:
        return None
    return {"local_xyxy": [0, 0, right, bottom], "kind": "unidentified_raster_ink",
            "note": "Check visually against the wider source. Only remove a confirmed standalone panel tag. "
                    "Never remove scientific text, a data symbol or an uncertain mark. Coordinates are "
                    "crop-local pixels, right and bottom exclusive. Preserve every other pixel."}


def source_context(work: Path, reference: Path, dest: Path, pdf_pages=(), raster_sources=None) -> dict:
    """Show margins outside a verified crop. Never modify either input."""
    work = work.resolve()
    with Image.open(reference) as image:
        if image.width * image.height > 12_000_000 or min(image.size) < 24:
            return {}
        dpi = image.info.get("dpi")
        scale_hint = None
        if (isinstance(dpi, (tuple, list)) and len(dpi) >= 2
                and all(isinstance(v, (int, float)) and 72 <= v <= 1201 for v in dpi[:2])
                and abs(dpi[0] - dpi[1]) < 0.5):
            scale_hint = round(dpi[0]) / 72
        panel = image.convert("RGB")
    if pdf_pages:
        context = _from_pdf(work, panel, dest, pdf_pages, scale_hint)
        if context:
            return context
    remaining = 70_000_000
    files = []
    for path in work.rglob("*"):
        if (path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".tif", ".tiff"}
                or "visual_audit" in path.relative_to(work).parts or path.is_symlink()
                or not path.is_file() or not path.resolve().is_relative_to(work)):
            continue
        files.append(path)
        if len(files) == 256:
            break
    registered = raster_sources if isinstance(raster_sources, dict) else {}
    for path in sorted(files, key=lambda p: (p not in registered, len(p.parts), str(p)))[:80]:
        try:
            verified = _registered_image(path, registered.get(path))
            with Image.open(verified if verified is not None else path) as image:
                pixels = image.width * image.height
                if (pixels > min(remaining, 24_000_000) or image.size == panel.size
                        or image.width < panel.width or image.height < panel.height):
                    continue
                remaining -= pixels
                parent = image.convert("RGB")
            box, change = _match_raster(parent, panel, verified=verified is not None)
            if not box:
                continue
            candidate = _raster_corner_candidate(panel) if verified is not None and not change else None
            return {**_margin_image(parent, box, dest), "source": path.relative_to(work).as_posix(),
                    **({"panel_letter_candidate": candidate} if candidate else {}),
                    **({"white_edge_change_xyxy": change} if change else {}),
                    "scale_estimates": print_scale(panel.width, parent.width),
                    "outside_ink": _outside_raster_ink(parent, box)}
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
    return {}


def _outside_raster_ink(parent, box):
    """Locate text-like dark ink along the middle of a verified raster margin."""
    left, top, right, bottom = box
    dx = max(8, min(80, round((right - left) * .10)))
    dy = max(8, min(80, round((bottom - top) * .10)))
    pad_x = round((right - left) * .15)
    pad_y = round((bottom - top) * .15)
    strips = {
        "left": (max(0, left - dx), top + pad_y, left, bottom - pad_y),
        "right": (right, top + pad_y, min(parent.width, right + dx), bottom - pad_y),
        "top": (left + pad_x, max(0, top - dy), right - pad_x, top),
        "bottom": (left + pad_x, bottom, right - pad_x, min(parent.height, bottom + dy)),
    }
    found = []
    for edge, (x0, y0, x1, y1) in strips.items():
        if x1 - x0 < 3 or y1 - y0 < 3:
            continue
        rgb = np.asarray(parent.crop((x0, y0, x1, y1)))
        bright = rgb.max(axis=2)
        ink = (bright < 205) & (bright - rgb.min(axis=2) < 38)
        vertical = edge in ("left", "right")
        if not vertical:
            ink = ink.T
        columns = np.flatnonzero(ink.any(axis=0))
        runs = np.split(columns, np.flatnonzero(np.diff(columns) > 1) + 1)
        for run in runs:
            if len(run) < 3:
                continue
            cross_start, cross_end = int(run[0]), int(run[-1]) + 1
            if (edge in {"left", "top"} and cross_start == 0
                    or edge in {"right", "bottom"} and cross_end == ink.shape[1]):
                continue
            band = ink[:, cross_start:cross_end]
            active = band.any(axis=1)
            occupied = np.flatnonzero(active)
            start, end = int(occupied[0]), int(occupied[-1]) + 1
            if (start < 2 or end > len(active) - 2 or end - start < max(14, 2.5 * len(run))
                    or np.count_nonzero(np.diff(active[start:end])) < 4
                    or not .05 <= band[start:end].mean() <= .60):
                continue
            if vertical:
                bounds = [x0 + cross_start, y0 + start, x0 + cross_end, y0 + end]
            else:
                bounds = [x0 + start, y0 + cross_start, x0 + end, y0 + cross_end]
            found.append({"edge": edge, "bbox_px": bounds})
    return found[:8]


def _outside_pdf_text(page, clip):
    """Find nearby, edge-aligned text without deciding which panel owns it."""
    from pymupdf import Rect, TEXTFLAGS_DICT, TEXT_PRESERVE_IMAGES

    found = []
    for block in page.get_text("dict", flags=TEXTFLAGS_DICT & ~TEXT_PRESERVE_IMAGES)["blocks"]:
        for line in block.get("lines", []):
            phrase = " ".join("".join(span["text"] for span in line["spans"]).split())
            if sum(char.isalpha() for char in phrase) < 2:
                continue
            word = Rect(line["bbox"]) * page.rotation_matrix
            if word.width <= 0 or word.height <= 0 or word.intersects(clip):
                continue
            if word.height >= 1.4 * word.width:
                start, end = clip.y0, clip.y1
                along_start, along_end = word.y0, word.y1
                candidates = (("left", clip.x0 - word.x1), ("right", word.x0 - clip.x1))
                max_gap = min(2.5 * word.width, .12 * clip.width)
            elif word.width >= 1.4 * word.height:
                start, end = clip.x0, clip.x1
                along_start, along_end = word.x0, word.x1
                candidates = (("top", clip.y0 - word.y1), ("bottom", word.y0 - clip.y1))
                max_gap = min(2.5 * word.height, .12 * clip.height)
            else:
                continue
            center = (along_start + along_end) / 2
            pad = (end - start) * .20
            if not (start <= along_start and along_end <= end and start + pad <= center <= end - pad):
                continue
            for edge, gap in candidates:
                if 0 <= gap <= max_gap:
                    found.append({"edge": edge, "text": phrase[:100],
                                  "bbox_pt": [round(v, 2) for v in word], "gap_pt": round(gap, 2)})
    return sorted(found, key=lambda item: item["gap_pt"])[:8]

def _margin_image(parent, box, dest):
    l, t, r, b = box
    dx, dy = max(48, (r-l)//4), max(48, (b-t)//4)
    x, y = max(0, l-dx), max(0, t-dy)
    region = parent.crop((x, y, min(parent.width, r+dx), min(parent.height, b+dy)))
    # Keep all source pixels intact. Indicate the crop limits on a separate margin.
    region.thumbnail((1600, 1600))
    sx = region.width / (min(parent.width, r+dx) - x)
    sy = region.height / (min(parent.height, b+dy) - y)
    canvas = Image.new("RGB", (region.width+24, region.height+24), "#eef1f6")
    canvas.paste(region, (12, 12))
    draw = ImageDraw.Draw(canvas)
    for xp in (l, r):
        xx = 12 + round((xp-x)*sx)
        for yy in (0, canvas.height-12):
            draw.line((xx, yy, xx, yy+11), "#d00080", width=3)
    for yp in (t, b):
        yy = 12 + round((yp-y)*sy)
        for xx in (0, canvas.width-12):
            draw.line((xx, yy, xx+11, yy), "#d00080", width=3)
    dest.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(dest)
    return {"crop_xyxy": list(box), "source_size": list(parent.size), "context": str(dest)}


def _corner_letter(page, scale, bounds, rendered):
    """Locate a possible isolated panel tag. Never modify a publication image."""
    from pymupdf import Rect, TEXTFLAGS_TEXT

    x0, y0 = bounds[:2]
    width, height = rendered.size
    corner = Rect(x0 / scale, y0 / scale, (x0 + width * .15) / scale, (y0 + height * .18) / scale)
    rotation = page.rotation_matrix
    candidates = []
    nearby = []
    for block in page.get_text("dict", flags=TEXTFLAGS_TEXT)["blocks"]:
        for line in block.get("lines", []):
            rect = Rect(line["bbox"]) * rotation
            if not rect.intersects(corner):
                continue
            text = "".join(span["text"] for span in line["spans"]).strip()
            dx, dy = line["dir"]
            horizontal = dx * rotation.a + dy * rotation.c > .999
            visible = all(span.get("alpha", 255) > 0 and span.get("char_flags", 24) & 24
                          for span in line["spans"])
            # A separate PDF word can be the first word of an axis title.
            # Require the whole line to consist of one decorated or bare letter.
            if (horizontal and visible and re.fullmatch(r"[A-Za-z]\.?|\([A-Za-z]\)", text)
                    and corner.contains(rect) and 3 <= rect.height <= 28 and rect.width <= 26
                    and max(rect.x0 - corner.x0, rect.y0 - corner.y0) <= rect.height):
                candidates.append((text, rect))
            elif text:
                nearby.append(rect)
    if not candidates:
        return None
    text, first = candidates[0]
    rect = Rect(first)
    for other, box in candidates[1:]:
        # Printed bold letters can be stroked twice with a subpixel offset.
        if other != text or any(abs(a - b) * scale > 1 for a, b in zip(first, box)):
            return None
        rect |= box
    guard = rect + (-1, -1, 1, 1)
    if any(guard.intersects(box) for box in nearby):
        return None
    if any(kind in {"fill-path", "stroke-path"} and guard.intersects(Rect(box))
           for kind, box in page.get_bboxlog()):
        return None
    # A blank moat excludes lettering touching a rule or another mark. Use
    # actual nonwhite pixels so the coordinates never include surrounding ink.
    left = max(0, math.floor(guard.x0 * scale) - x0)
    top = max(0, math.floor(guard.y0 * scale) - y0)
    right = min(width, math.ceil(guard.x1 * scale) - x0)
    bottom = min(height, math.ceil(guard.y1 * scale) - y0)
    patch = np.asarray(rendered.crop((left, top, right, bottom)))
    rows, cols = np.nonzero(patch.min(axis=2) < 255)
    if not len(rows) or patch.min() > 150 or (patch.max(axis=2) - patch.min(axis=2)).max() > 40:
        return None
    l, t = left + int(cols.min()), top + int(rows.min())
    r, b = left + int(cols.max()) + 1, top + int(rows.max()) + 1
    if (min(l - left, t - top, right - r, bottom - b) < 1
            or r - l < max(2, .30 * rect.width * scale) or b - t < max(3, .30 * rect.height * scale)
            or (b - t) * (r - l) > width * height * .008):
        return None
    return {"letter": text.strip("()."), "text": text, "local_xyxy": [l, t, r, b],
            "pixmap_xyxy": [x0 + l, y0 + t, x0 + r, y0 + b],
            "note": "Verify the isolated corner tag against the original. Never erase plot labels. "
                    "Use local_xyxy for a cropped PIL image. On the original clipped PyMuPDF pixmap "
                    "use pixmap_xyxy directly for set_rect (already includes pix.x and pix.y). "
                    "Bounds exclude the right and bottom edges."}


def _omitted_letter(page, scale, bounds, rendered, panel):
    """Recognize only a complete white-out of the isolated tag, pixel-exact elsewhere."""
    if rendered.size != panel.size:
        return None
    delta = ImageChops.difference(rendered, panel).getbbox()
    if not delta or delta[2] > panel.width * .15 or delta[3] > panel.height * .18:
        return None
    candidate = _corner_letter(page, scale, bounds, rendered)
    if (candidate and candidate["local_xyxy"] == list(delta)
            and panel.crop(delta).getextrema() == ((255, 255),) * 3):
        return candidate["letter"]
    return None


def _white_edge_change(rendered, panel):
    """Locate a masked corner for review. Never certify the removed content."""
    if panel.size != rendered.size:
        return None
    delta = ImageChops.difference(rendered, panel)
    box = delta.getbbox()
    if not box:
        return None
    x0, y0, x1, y1 = box
    w, h = panel.size
    # Require an actual margin edit, a small corner and a strict pixel match
    # everywhere else. Interior changes and near-matches are not candidates.
    left, top = x0 < w-x1, y0 < h-y1
    cw, ch = (x1 if left else w-x0), (y1 if top else h-y0)
    if (min(x1-x0, y1-y0) < 4 or cw > w*.5 or ch > h*.5 or cw*ch > w*h*.10
            or min(x0, w-x1, y0, h-y1) > 1):
        return None
    # E.g. a stepped white cutout that follows a neighboring legend. For each
    # changed row the whole run to the same outer edge must be pure white.
    for y in range(y0, y1):
        row = delta.crop((x0, y, x1, y+1)).getbbox()
        if row:
            run = (0, y, x0+row[2], y+1) if left else (x0+row[0], y, w, y+1)
            if panel.crop(run).getextrema() != ((255, 255),) * 3:
                return None
    return list(box)


def _from_pdf(work, panel, dest, pdf_pages, scale_hint):
    """Verify a rendered clip against recently inspected pages of this task."""
    import pymupdf
    remaining = 75_000_000
    for path, number in list(pdf_pages)[-3:][::-1]:
        path = path.resolve()
        if not path.is_relative_to(work) or not path.is_file():
            continue
        try:
            with pymupdf.open(path) as doc:
                if not 1 <= number <= len(doc):
                    continue
                page = doc[number-1]
                scales = [4, 3, 2, 300/72, 5, 6, 1]
                if scale_hint:
                    scales.insert(0, scale_hint)
                for scale in dict.fromkeys(scales):
                    width, height = page.rect.width * scale, page.rect.height * scale
                    if (width+1 < panel.width or height+1 < panel.height
                            or width*height > min(remaining, 22_000_000)):
                        continue
                    remaining -= width * height
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                    parent = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                    del pix
                    omissions = {}
                    edge_changes = {}
                    def render_clip(bounds):
                        clip = pymupdf.Rect([v/scale for v in bounds])
                        exact = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=clip, alpha=False)
                        rendered = Image.frombytes("RGB", (exact.width, exact.height), exact.samples)
                        tag = _omitted_letter(page, scale, bounds, rendered, panel)
                        if tag:
                            omissions[bounds] = tag
                            # Only recognise the position. The wider context always uses the intact page.
                            return panel
                        change = _white_edge_change(rendered, panel)
                        if change:
                            edge_changes[bounds] = change
                            return panel
                        return rendered
                    box = _match(parent, panel, rerender=render_clip)
                    if not box:
                        del parent
                        continue
                    rect = pymupdf.Rect([v/scale for v in box])
                    clipped = []
                    for item in page.get_text("words"):
                        word = pymupdf.Rect(item[:4]) * page.rotation_matrix
                        exposed = (word & rect).get_area() / max(word.get_area(), 1e-8)
                        clip = word & rect
                        fraction = (clip.width / max(word.width, 1e-8) if word.width >= word.height
                                    else clip.height / max(word.height, 1e-8))
                        if .15 < exposed < .85 and .15 < fraction < .85 and len(item[4]) >= 3:
                            clipped.append({"word": item[4][:64], "bbox_pt": [round(x, 2) for x in word]})
                    mm = 25.4 / 72
                    candidate = None
                    if box not in omissions and box not in edge_changes:
                        candidate = _corner_letter(page, scale, box, panel)
                    return {**_margin_image(parent, box, dest),
                            "source": path.relative_to(work).as_posix(), "page": number,
                            **({"omitted_panel_letter": omissions[box]} if box in omissions else {}),
                            **({"panel_letter_candidate": candidate} if candidate else {}),
                            **({"white_edge_change_xyxy": edge_changes[box]} if box in edge_changes else {}),
                            "crop_pt": [round(x, 2) for x in rect],
                            "scale_estimates": {"placed_width_mm": round(rect.width*mm, 2),
                                                "placed_height_mm": round(rect.height*mm, 2)},
                            "boundary_words": clipped[:12], "outside_text": _outside_pdf_text(page, rect)}
        except (OSError, RuntimeError, ValueError):
            continue
    return {}
