"""Measure published marks in the current job, without inferring underlying samples."""
from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path
import re

from PIL import Image


LABEL_FIELDS = ["text_excerpt", "left", "top", "right", "bottom", "font", "size_pt",
                "color", "direction_x", "direction_y", "origin_x", "origin_y"]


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


def _pdf_region(path, page_number, clip):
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
        paths = []
        for index, obj in enumerate(page.get_drawings()):
            rect = obj["rect"]
            # Lines can have zero width or height. Retain their original endpoints.
            if rect.x1 < box.x0 or rect.y1 < box.y0 or rect.x0 > box.x1 or rect.y0 > box.y1:
                continue
            paths.append([index, *rect, _hex(obj.get("stroke") or obj.get("color")),
                          _hex(obj.get("fill")), obj.get("width"), len(obj["items"])])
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


def measure_panel(work: Path, path: Path, *, page=1, clip=None, colour="", tolerance=12, background=""):
    work = work.resolve()
    path = path.resolve()
    relative = path.relative_to(work)
    if any(part in {".git", "visual_audit", "panel_measurements"} for part in relative.parts):
        raise ValueError("Select the original downloaded figure or paper.")
    if not path.is_file() or path.stat().st_size > 256 * 1024**2:
        raise ValueError("Select a local paper or figure up to 256 MiB.")
    if any(value and not re.fullmatch(r"#[0-9a-fA-F]{6}", value) for value in (colour, background)) or not 0 <= tolerance <= 64:
        raise ValueError("Supply a #RRGGBB colour and a 0–64 per-channel tolerance.")
    if path.suffix.lower() == ".pdf":
        image, info, paths, labels, images = _pdf_region(path, page, clip)
    else:
        if page != 1:
            raise ValueError("Specify a page only for PDF input.")
        image, info, paths, labels, images = _raster_region(path, clip)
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
    output = {}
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
