"""Find an exact raster crop within a task's original figure for visual QA."""
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw


def print_scale(panel_width: int, full_width: int) -> dict:
    """Conditional estimates only. The actual page placement takes precedence."""
    ratio = panel_width / full_width
    return {"width_fraction": round(ratio, 5),
            "if_full_width_89_mm": round(89 * ratio, 2),
            "if_full_width_183_mm": round(183 * ratio, 2)}


def _match(parent: Image.Image, panel: Image.Image):
    """Anchor on a non-blank row, then require a unique full pixel match."""
    w, h = panel.size
    best, anchor = 0, None
    for y in range(0, h, max(1, h // 29)):
        row = panel.crop((0, y, w, y + 1))
        variety = len(row.getcolors(w))
        if variety > best:
            best, anchor = variety, (y, row.tobytes())
    if best < 2:
        return None
    y, needle = anchor
    data = parent.tobytes()
    found = None
    start = 0
    for _ in range(64):
        pos = data.find(needle, start)
        if pos < 0:
            return found
        start = pos + 1
        if pos % 3:
            continue
        line, left = divmod(pos // 3, parent.width)
        top = line - y
        if top < 0 or top + h > parent.height or left + w > parent.width:
            continue
        box = (left, top, left+w, top+h)
        if ImageChops.difference(parent.crop(box), panel).getbbox() is None:
            if found is not None:
                return None
            found = box
    return None


def source_context(work: Path, reference: Path, dest: Path) -> dict:
    """Show margins outside a verified crop. Never modify either input."""
    work = work.resolve()
    with Image.open(reference) as image:
        if image.width * image.height > 12_000_000 or min(image.size) < 24:
            return {}
        panel = image.convert("RGB")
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
    for path in sorted(files, key=lambda p: (len(p.parts), str(p)))[:80]:
        try:
            with Image.open(path) as image:
                pixels = image.width * image.height
                if (pixels > min(remaining, 24_000_000) or image.size == panel.size
                        or image.width < panel.width or image.height < panel.height):
                    continue
                remaining -= pixels
                parent = image.convert("RGB")
            box = _match(parent, panel)
            if not box:
                continue
            l, t, r, b = box
            dx, dy = max(48, panel.width//4), max(48, panel.height//4)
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
            return {"source": path.relative_to(work).as_posix(), "crop_xyxy": list(box),
                    "source_size": list(parent.size), "context": str(dest),
                    "scale_estimates": print_scale(panel.width, parent.width)}
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
    return {}
