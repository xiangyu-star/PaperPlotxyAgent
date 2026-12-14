"""Measure published marks in the current job, without inferring underlying samples."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re

from PIL import Image


LABEL_FIELDS = ["text_excerpt", "left", "top", "right", "bottom", "font", "size_pt",
                "color", "direction_x", "direction_y", "origin_x", "origin_y"]

_DETAIL_LIMIT = 4096
_PATH_KINDS = {"l": "line", "re": "rectangle", "qu": "quadrilateral", "c": "curve"}


def pdf_labels(page, clip=None, query=""):
    """Locate text by its full box. Clipping text extraction can silently truncate labels."""
    import pymupdf

    box = None
    if clip is not None:
        box = pymupdf.Rect(_bounds(clip, page.cropbox.width, page.cropbox.height))
    needle = query.strip().casefold()
    alternatives = [text.strip() for text in needle.split("|") if text.strip()]
    exact, partial = [], []
    for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                text = span["text"]
                if not text.strip() or (box is not None and not box.intersects(span["bbox"])):
                    continue
                folded = text.casefold()
                pos = folded.find(needle)
                rows = exact
                if pos < 0:
                    if len(alternatives) < 2:
                        continue
                    pos = min((found for term in alternatives if (found := folded.find(term)) >= 0), default=-1)
                    if pos < 0:
                        continue
                    rows = partial
                start = max(0, pos - 48)
                rows.append([text[start:start+120], *[round(c, 2) for c in span["bbox"]],
                             span["font"], round(span["size"], 2), f"#{span['color']:06x}",
                             *[round(c, 4) for c in line["dir"]], *[round(c, 4) for c in span["origin"]]])
    return exact or partial


def _bounds(clip, width, height):
    left, top, right, bottom = clip or (0, 0, width, height)
    if not (0 <= left < right <= width and 0 <= top < bottom <= height):
        raise ValueError(f"Choose a nonempty region inside {width} by {height}.")
    return left, top, right, bottom


def _hex(rgb):
    if rgb is None:
        return ""
    return "#" + "".join(f"{round(255 * v):02X}" for v in rgb)


def _clipped_line(start, end, box):
    """Intersect a directed stroke centreline with a rectangle, including axis-aligned lines."""
    dx, dy = end.x - start.x, end.y - start.y
    length = math.hypot(dx, dy)
    if not length or not math.isfinite(length) or box.is_empty:
        return None
    first, last = 0., 1.
    for coord, delta, low, high in ((start.x, dx, box.x0, box.x1), (start.y, dy, box.y0, box.y1)):
        if not delta:
            if not low <= coord <= high:
                return None
            continue
        a, b = (low - coord) / delta, (high - coord) / delta
        first, last = max(first, min(a, b)), min(last, max(a, b))
        if first >= last:  # A corner touch has no measurable length.
            return None
    return [start.x + first * dx, start.y + first * dy, start.x + last * dx, start.y + last * dy,
            round(dx / length, 8), round(dy / length, 8), int(first > 0), int(last < 1)]


def _drawing_regions(page, box, detailed):
    """Track nested PDF rectangles. Do not substitute a complex mask's bounds for its shape."""
    scopes = []
    index = 0
    for obj in page.get_drawings(extended=detailed):
        level = obj.get("level", 0)
        while scopes and scopes[-1][0] >= level:
            scopes.pop()
        region, groups = scopes[-1][1:] if scopes else (box, ())
        if obj["type"] == "clip":
            items = obj.get("items", [])
            rectangular = len(items) == 1 and items[0][0] == "re"
            clipped = region & items[0][1] if rectangular and region is not None else None
            scopes.append((level, clipped, groups))
            continue
        if obj["type"] == "group":
            alpha = obj.get("opacity", 1)
            group = (alpha, obj.get("blendmode"), obj.get("isolated"), obj.get("knockout"))
            scopes.append((level, region if alpha else None, groups + (group,)))
            continue
        yield index, obj, region, groups
        index += 1


def _overlaps(rect, region):
    # A horizontal or vertical stroke has a zero-area bounding box.
    return rect.x1 >= region.x0 and rect.y1 >= region.y0 and rect.x0 <= region.x1 and rect.y0 <= region.y1


def _pdf_drawings(page, box, info, tables):
    """Preserve the bounds table. Only a subregion gets bounded, per-stroke measurements."""
    detailed = tables is not None and box != page.rect
    paths, kinds, lines, contexts = [], [], [], []
    skipped = 0
    for index, obj, region, groups in _drawing_regions(page, box, detailed):
        rect = obj["rect"]
        if not _overlaps(rect, box):
            continue
        items = obj["items"]
        paths.append([index, *rect, _hex(obj.get("stroke") or obj.get("color")),
                      _hex(obj.get("fill")), obj.get("width"), len(items)])
        if not detailed:
            continue
        if region is None:
            skipped += 1
            continue
        if region.is_empty or not _overlaps(rect, region):
            continue
        opacity = obj.get("stroke_opacity")
        if not opacity and not obj.get("fill_opacity"):
            continue
        if groups and len(contexts) <= _DETAIL_LIMIT:
            # Only grouped paths have rows. Keep the path's own alpha in its original table.
            contexts.append([index, *(json.dumps(values, separators=(",", ":")) for values in zip(*groups))])
        if len(kinds) <= _DETAIL_LIMIT:
            types = {item[0] for item in items}
            kind = _PATH_KINDS.get(next(iter(types)), "other") if len(types) == 1 else "mixed"
            if kind == "line" and len(items) > 1:
                kind = "multiple_lines"
            kinds.append([index, kind, opacity, obj.get("fill_opacity")])
        if obj["type"] not in {"s", "fs"} or not opacity or len(lines) > _DETAIL_LIMIT:
            continue
        for item in items:
            if item[0] != "l":
                continue
            segment = _clipped_line(item[1], item[2], region)
            if segment is not None:
                lines.append([index, *segment, opacity])
                if len(lines) > _DETAIL_LIMIT:
                    break
    if detailed:
        info["stroke_measurement"] = {
            "limit_per_table": _DETAIL_LIMIT, "skipped_masked_paths": skipped,
            "truncated": [name for name, data in (("path_types", kinds), ("line_segments", lines),
                                                  ("path_groups", contexts))
                          if len(data) > _DETAIL_LIMIT],
            "note": "Join drawing_index to vector_marks for object bounds and style. Only explicit straight "
                    "stroke centrelines are clipped to the region and rectangular PDF clips. Direction follows "
                    "path order only. Clipped ends are intersections. Opacity is per path. Dashes, overpainting "
                    "and compositing may change visible ink. Verify against the preview before assigning meaning. "
                    "Use a smaller clip for truncated tables."}
        if contexts:
            tables["path_groups"] = (["drawing_index", "group_opacities", "blend_modes", "isolated", "knockout"],
                                     contexts[:_DETAIL_LIMIT])
            info["stroke_measurement"]["note"] += (
                " path_groups lists grouped paths only. Join by drawing_index. Its JSON arrays run from outer"
                " to inner groups. Group opacity applies to the composited group. A path's opacity or a product"
                " of alphas cannot establish pixel intensity under overlap, masks, knockout or non-normal"
                " blending. Check the rendered preview before inferring visible tones.")
        if kinds:
            tables["path_types"] = (["drawing_index", "kind", "stroke_opacity", "fill_opacity"], kinds[:_DETAIL_LIMIT])
        if lines:
            tables["line_segments"] = (["drawing_index", "start_x_pt", "start_y_pt", "end_x_pt", "end_y_pt",
                                        "direction_x", "direction_y", "start_clipped", "end_clipped", "stroke_opacity"],
                                       lines[:_DETAIL_LIMIT])
    elif paths and tables is not None:
        info["stroke_measurement"] = {"note": "Select a PDF subregion with clip for path types and straight stroke endpoints."}
    return paths


def _pdf_region(path, page_number, clip, tables=None):
    import pymupdf

    with pymupdf.open(path) as doc:
        if not 1 <= page_number <= len(doc):
            raise ValueError(f"Choose page 1 through {len(doc)}.")
        page = doc[page_number - 1]
        page.set_rotation(0)
        box = pymupdf.Rect(_bounds(clip, page.rect.width, page.rect.height))
        scale = min(4, 2400 / max(box.width, box.height))
        if scale < 0.1:
            raise ValueError("Choose a smaller PDF region.")
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=box, alpha=False)
        image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        info = {"page": page_number, "unit": "pt", "region": list(box),
                "origin": [pix.x / scale, pix.y / scale], "units_per_pixel": 1 / scale}
        labels = pdf_labels(page, list(box))
        images = [[item["xref"], *item["bbox"], item["width"], item["height"], *item["transform"]]
                  for item in page.get_image_info(xrefs=True) if box.intersects(item["bbox"])]
        paths = _pdf_drawings(page, box, info, tables)
        return image, info, paths, labels, images


def _raster_region(path, clip):
    with Image.open(path, formats=["PNG", "JPEG"]) as source:
        if source.width * source.height > 50_000_000:
            raise ValueError("Use an image up to 50 megapixels.")
        region = _bounds(clip, source.width, source.height)
        if not all(float(n).is_integer() for n in region):
            raise ValueError("Use whole pixel boundaries for raster images.")
        crop = source.crop(tuple(map(int, region))).convert("RGBA")
        image = Image.new("RGB", crop.size, "white")
        image.paste(crop, mask=crop.getchannel("A"))
    return image, {"unit": "px", "region": list(region), "origin": list(region[:2]),
                   "units_per_pixel": 1}, [], [], []


def _colour_runs(image, info, rgb, tolerance):
    """Return distinct vertical runs, preserving gaps, crossings and repeated bands."""
    import numpy as np

    left, top = info["origin"]
    step = info["units_per_pixel"]
    pixels = np.asarray(image)
    target = bytes.fromhex(rgb[1:])
    mask = np.ones((image.height, image.width), dtype=bool)
    for index, value in enumerate(target):
        mask &= np.abs(pixels[:, :, index].astype("int16") - value) <= tolerance
    for x, column in enumerate(mask.T):
        bounds = np.flatnonzero(np.diff(column, prepend=False, append=False))
        for start, end in bounds.reshape(-1, 2):
            yield left + (x + 0.5) * step, top + start * step, top + end * step


def _row_contrast(image, info, background, tolerance):
    """Measure ink loss from a proposed background cutoff, independently per scanline."""
    import numpy as np

    rgb = np.array(list(bytes.fromhex(background[1:])), dtype=np.int16)
    top = info["origin"][1]
    step = info["units_per_pixel"]
    for y, row in enumerate(np.asarray(image)):
        distance = np.abs(row - rgb).max(axis=1)
        changed = distance[distance > 0]
        if not changed.size:
            continue
        retained = int((changed > tolerance).sum())
        quantiles = np.percentile(changed, [10, 50, 90])
        yield [top + (y + 0.5) * step, len(changed), retained, round(1 - retained / len(changed), 5),
               *[round(float(value), 2) for value in quantiles]]


def _ink_grid(image, info, background, tolerance, bins):
    """Summarize an axis-aligned data crop without exporting its pixels or inventing samples."""
    import numpy as np

    nx, ny = bins
    xs = np.arange(nx + 1) * image.width // nx
    ys = np.arange(ny + 1) * image.height // ny
    rgb = np.array(list(bytes.fromhex(background[1:])), dtype=np.int16)
    left, top = info["origin"]
    step = info["units_per_pixel"]
    for y0, y1 in zip(ys, ys[1:]):
        # Iterate strips to bound temporary arrays for large publication images.
        ink = np.zeros(image.width, dtype=np.int64)
        kept = np.zeros_like(ink)
        for start in range(y0, y1, 32):
            strip = image.crop((0, int(start), image.width, int(min(start + 32, y1))))
            distance = np.abs(np.asarray(strip) - rgb).max(axis=2)
            ink += distance.sum(axis=0)
            kept += (distance > tolerance).sum(axis=0)
        for x0, x1 in zip(xs, xs[1:]):
            area = int((x1 - x0) * (y1 - y0))
            yield (left + step * x0, top + step * y0, left + step * x1, top + step * y1,
                   area, round(float(ink[x0:x1].sum()) / area, 6),
                   round(float(kept[x0:x1].sum()) / area, 6))


def _ring_tables(image, info, output, fractions):
    """Report visible boundaries and optional within-cell colours, never guessed categories."""
    from tools.radial_layout import ring_evidence
    if fractions is not None and (
            not isinstance(fractions, list) or not 1 <= len(fractions) <= 12
            or not all(type(x) in (float, int) and .1 <= x <= 1.1 for x in fractions)
            or len(set(fractions)) != len(fractions)):
        raise ValueError("Choose 1 to 12 distinct track radii from 0.1 to 1.1 times the fitted outer radius.")
    ring = ring_evidence(image, include_positions=True)
    positions = ring.pop("positions", [])
    if ring:
        info["ring_geometry"] = ring
        info["ring_scope"] = ("Measured on this crop, clockwise from top. Angles may cross zero. "
                              "Check the original selection and sector widths. Gaps and divisions are "
                              "display features only. They cannot identify observations or significance.")
    if fractions:
        info["ring_tracks"] = fractions
        if not positions:
            info["ring_track_note"] = "No stable cell boundaries in this crop. No track readings returned."
    if not positions:
        return
    fields = ["cell_index", "group_index", "index_in_group", "start_deg", "center_deg", "end_deg"]
    output["ring_cells"] = (fields, ([cell[k] for k in fields] for cell in positions))
    if not fractions:
        return
    import numpy as np

    cx, cy = (pct * size / 100 for pct, size in zip(ring["center_pct_xy"], image.size))
    rx, ry = ring["radii_px_xy"]
    step = info["units_per_pixel"]
    left, top = info["origin"]
    pixels = np.asarray(image)
    rows = []
    for cell in positions:
        theta = math.radians(cell["center_deg"])
        ux, uy = math.sin(theta), -math.cos(theta)
        rim = 1 / math.hypot(ux / rx, uy / ry)
        for fraction in fractions:
            x, y = cx + ux * rim * fraction, cy + uy * rim * fraction
            ix, iy = math.floor(x), math.floor(y)
            if not (1 <= ix < image.width - 1 and 1 <= iy < image.height - 1):
                continue
            patch = pixels[iy-1:iy+2, ix-1:ix+2]
            rgb = np.median(patch, axis=(0, 1)).astype(int)
            spread = int(np.max(np.ptp(patch, axis=(0, 1))))
            rows.append([cell["cell_index"], fraction, round(left + step*x, 4), round(top + step*y, 4),
                         "#%02X%02X%02X" % tuple(rgb), spread])
    info["ring_track_note"] = (
        "Use only calibrated track midlines. Join on cell_index. Coordinates use source units. RGB is "
        "the median of a 3x3 pixel patch. Large channel range can indicate an edge or mixed colours. "
        "Off-canvas patches are omitted. Verify the legend, track order and ambiguous cells before use.")
    output["ring_samples"] = (["cell_index", "radius_fraction", "source_x", "source_y",
                               "median_rgb", "max_channel_range"], rows)


def measure_panel(work: Path, path: Path, *, page=1, clip=None, colour="", tolerance=12, background="",
                  profile_bins=None, ring_tracks=None):
    work = work.resolve()
    path = path.resolve()
    relative = path.relative_to(work)
    if any(part in {".git", "visual_audit", "panel_measurements"} for part in relative.parts):
        raise ValueError("Select the original downloaded figure or paper.")
    if not path.is_file() or path.stat().st_size > 256 * 1024**2:
        raise ValueError("Select a local paper or figure up to 256 MiB.")
    if any(value and not re.fullmatch(r"#[0-9a-fA-F]{6}", value) for value in (colour, background)) or not 0 <= tolerance <= 64:
        raise ValueError("Supply a #RRGGBB colour and a 0–64 per-channel tolerance.")
    output = {}
    if path.suffix.lower() == ".pdf":
        image, info, paths, labels, images = _pdf_region(path, page, clip, output)
    else:
        if page != 1:
            raise ValueError("Specify a page only for PDF input.")
        image, info, paths, labels, images = _raster_region(path, clip)
    _ring_tables(image, info, output, ring_tracks)
    if profile_bins is not None:
        if (not background or clip is None or not isinstance(profile_bins, list) or len(profile_bins) != 2
                or any(type(n) is not int or not 1 <= n <= 160 for n in profile_bins)
                or math.prod(profile_bins) > 4096):
            raise ValueError("Provide a data clip, background and [columns, rows] in 1–160, up to 4096 bins.")
        dx, dy = image.width // profile_bins[0], image.height // profile_bins[1]
        if min(dx, dy) < 2 or dx * dy < 16:
            raise ValueError("Choose coarser bins. Each must span at least 2 pixels per side and 16 pixels in area.")
        info.update(profile_bins=profile_bins, ink_note=(
            "Mean max-channel contrast (0–255) includes faint ink. Coverage is the fraction above tolerance. "
            "Background, labels, guides and other marks affect both. Exclude them or record this uncertainty. "
            "These display measurements cannot recover individual points, counts or probabilities."))
        output["ink_profile"] = (["left", "top", "right", "bottom", "area_px", "mean_contrast", "coverage"],
                                 _ink_grid(image, info, background, tolerance, profile_bins))
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    info.update(source=relative.as_posix(), sha256=digest.hexdigest(), colour=colour.upper(), tolerance=tolerance,
                coordinate_system="top-left origin, right and down positive, unrotated PDF",
                interpretation="Published marks only. Runs are pixel boundaries, not observations or sample counts.")
    if background:
        info.update(background=background.upper(),
                    contrast_note="Max channel distance from the specified background. Fractions include noise. "
                                  "Compare scanlines inside the data region before discarding faint marks.")
    key = hashlib.sha256(json.dumps(info, sort_keys=True).encode()).hexdigest()[:16]
    folder = work / "panel_measurements" / key
    if folder.resolve() != folder:
        raise ValueError("Invalid measurement folder.")
    folder.mkdir(parents=True, exist_ok=True)
    if paths:
        output["vector_marks"] = (["drawing_index", "left", "top", "right", "bottom", "stroke", "fill",
                                   "width_pt", "segments"], paths)
    if labels:
        output["label_positions"] = (LABEL_FIELDS, labels)
    if images:
        output["image_placements"] = (["xref", "left", "top", "right", "bottom", "width_px", "height_px",
                                       "a", "b", "c", "d", "e", "f"], images)
        info["image_transform"] = "Map native pixel edges with u=x/width_px, v=y/height_px to (a*u+c*v+e, b*u+d*v+f) pt."
    if background:
        output["row_contrast"] = (["y_center", "nonbackground_px", "retained_px", "discarded_fraction",
                                   "contrast_p10", "contrast_p50", "contrast_p90"],
                                  _row_contrast(image, info, background, tolerance))
    if colour:
        output["colour_runs"] = (["x_center", "y_start", "y_end_exclusive"],
                                 _colour_runs(image, info, colour, tolerance))
    for name, (fields, rows) in output.items():
        dest = folder / f"{name}.tsv"
        count = 0
        if dest.is_symlink():
            raise ValueError("Invalid measurement file.")
        with dest.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            writer.writerow(fields)
            for row in rows:
                writer.writerow(row)
                count += 1
        info[name] = {"path": dest.relative_to(work).as_posix(), "rows": count}
    image.thumbnail((1450, 1450), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=94, subsampling=0)
    manifest = folder / "measurement.json"
    if manifest.is_symlink():
        raise ValueError("Invalid measurement record.")
    manifest.write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, **info, "manifest": manifest.relative_to(work).as_posix()}, buffer
