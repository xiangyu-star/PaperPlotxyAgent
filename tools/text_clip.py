"""Advisory measurements of rendered PDF text inside known clip rectangles."""
from __future__ import annotations

import math
import time

import numpy as np

from tools.radial_row_probe import measure_single_row


def _label(m, text):
    """Accept one continuous baseline. A text object can hold unrelated labels."""
    raw = text.head
    if not raw or raw.next or not 0 < raw.len <= 200:
        return None
    span = m.FzTextSpan(raw)
    matrix = span.trm()
    size = math.hypot(matrix.a, matrix.b)
    if not size or raw.wmode or m.fz_font_t3_procs(span.font()):
        return None
    ux, uy = matrix.a / size, matrix.b / size
    first = span.items(0)
    chars = []
    previous = 0.
    for index in range(raw.len):
        item = span.items(index)
        if item.gid <= 0 or not 0 < item.ucs < 0x110000:
            return None
        char = chr(item.ucs)
        if not char.isprintable() or char == "\ufffd":
            return None
        dx, dy = item.x - first.x, item.y - first.y
        advance = ux * dx + uy * dy
        if abs(advance - previous) > 1.8 * size or abs(ux * dy - uy * dx) > .2 * size:
            return None
        chars.append(char)
        previous = advance
    return "".join(chars).strip()


def _mask(m, text, ctm, params, box, scale):
    """Replay only the suspect text onto an unclipped, alpha-only surface."""
    zoom = m.fz_scale(scale, scale)
    area = m.fz_round_rect(m.fz_transform_rect(m.fz_make_rect(*box), zoom))
    pix = m.fz_new_pixmap_with_bbox(m.FzColorspace(), area, m.FzSeparations(), 1)
    m.fz_clear_pixmap(pix)
    draw = m.fz_new_draw_device(zoom, pix)
    try:
        gray = m.fz_device_gray()
        m.ll_fz_fill_text(draw.m_internal, text, ctm, gray.m_internal, (0,), 1, params)
    finally:
        m.fz_close_device(draw)
    alpha = np.frombuffer(m.fz_pixmap_samples_memoryview(pix), dtype=np.uint8)
    return area, alpha.reshape(area.y1 - area.y0, area.x1 - area.x0) >= 128


def _crossings(label, clip, page_box, x, y):
    """Require visible ink inside and measurable ink lost to this edge."""
    inside_x = (clip.x0 <= x) & (x <= clip.x1)
    inside_y = (clip.y0 <= y) & (y <= clip.y1)
    if np.count_nonzero(inside_x & inside_y) < 4:
        return
    for edge, inset, distance in (
        ("left", clip.x0 - page_box.x0, clip.x0 - x[inside_y]),
        ("right", page_box.x1 - clip.x1, x[inside_y] - clip.x1),
        ("top", clip.y0 - page_box.y0, clip.y0 - y[inside_x]),
        ("bottom", page_box.y1 - clip.y1, y[inside_x] - clip.y1),
    ):
        # Page-edge clipping is handled by the separate page audit. Also
        # ignore specks and slight differences due to glyph rasterization.
        if inset > .25 and np.count_nonzero(distance > .25) >= 4:
            # Focus a proof crop on the active edge, not the middle of what
            # can be a page-sized plotting viewport. Include visible bearings.
            if edge in ("left", "right"):
                bound = clip.x0 if edge == "left" else clip.x1
                along = y[inside_y & (np.abs(x - bound) < 2)]
                if not along.size:
                    along = y[inside_y]
                focus = (bound - 1, along.min(), bound + 1, along.max())
            else:
                bound = clip.y0 if edge == "top" else clip.y1
                along = x[inside_x & (np.abs(y - bound) < 2)]
                if not along.size:
                    along = x[inside_x]
                focus = (along.min(), bound - 1, along.max(), bound + 1)
            yield {"text": label, "edge": edge, "ink_beyond_pt": round(float(distance.max()), 2),
                   "bbox_pt": [round(float(v), 3) for v in focus],
                   "clip_rect_pt": [round(v, 2) for v in clip]}


def _visit_text(page, fitz, visit, coverage=None) -> bool:
    """Use actual push/pop order, including nested forms. False aborts a pass."""
    m = getattr(fitz, "mupdf", None)
    if not all(hasattr(m, key) for key in ("FzDevice2", "ll_fz_path_is_rect", "FzTextSpan",
                                           "fz_pixmap_samples_memoryview", "FzErrorBase")):
        return False
    errors = (AttributeError, TypeError, ValueError, RuntimeError, OverflowError, m.FzErrorBase)

    class ClipDevice(m.FzDevice2):
        def __init__(self):
            super().__init__()
            for event in ("clip_path", "clip_stroke_path", "clip_text", "clip_stroke_text",
                          "clip_image_mask", "begin_mask", "pop_clip", "fill_text",
                          "begin_tile", "end_tile", "begin_group", "end_group"):
                getattr(self, "use_virtual_" + event)()
            self.page_box = page.rect
            self.stack = [self.page_box]
            self.complete = True
            self.cookie = m.FzCookie()

        def clip_path(self, ctx, path, even_odd, ctm, scissor):
            rect = None
            try:
                if self.stack[-1] is not None and m.ll_fz_path_is_rect(path, ctm):
                    rect = self.stack[-1] & fitz.Rect(m.ll_fz_bound_path(path, None, ctm))
            except errors:
                pass
            self.stack.append(rect)

        def unknown_clip(self, *args):
            self.stack.append(None)

        # A soft mask stays active after end_mask until the matching pop_clip.
        clip_stroke_path = clip_text = clip_stroke_text = clip_image_mask = begin_mask = unknown_clip

        def pop_clip(self, *args):
            if len(self.stack) > 1:
                self.stack.pop()

        def begin_tile(self, *args):
            self.stack.append(None)
            return 0

        def begin_group(self, *args):
            self.stack.append(self.stack[-1] if args[-1] > 0 else None)

        end_tile = end_group = pop_clip

        def fill_text(self, ctx, text, ctm, colorspace, color, alpha, params):
            clip = self.stack[-1]
            if clip is None and alpha > 0 and coverage is not None:
                coverage["complete"] = False
            if clip is None or alpha <= 0 or not self.complete:
                return
            try:
                self.complete = visit(m, text, ctm, params, clip, self.page_box) is not False
            except errors:
                self.complete = False
            if not self.complete and hasattr(self.cookie, "set_abort"):
                self.cookie.set_abort()

    try:
        device = ClipDevice()
        try:
            m.fz_run_page_contents(page.this, device, m.FzMatrix(), device.cookie)
        finally:
            m.fz_close_device(device)
        return device.complete
    except errors:
        return False


def inspect_text_clips(page, fitz, *, coverage=None) -> list[dict]:
    """Report actual text ink crossing internal edges, in displayed page points."""
    hits = []
    pixels_left = 3_000_000
    status = {"complete": True}

    def check(m, text, ctm, params, clip, page_box):
        nonlocal pixels_left
        if clip == page_box:
            return
        box = fitz.Rect(m.ll_fz_bound_text(text, None, ctm))
        if not clip.intersects(box) or clip.contains(box):
            return
        scale = 8
        pixels = (math.ceil(box.width * scale) + 2) * (math.ceil(box.height * scale) + 2)
        if len(hits) >= 16 or pixels > min(pixels_left, 750_000):
            status["complete"] = False
            return
        label = _label(m, text)
        if not label:
            status["complete"] = False
            return
        pixels_left -= pixels
        area, mask = _mask(m, text, ctm, params, box, scale)
        y, x = np.nonzero(mask)
        x, y = (x + area.x0 + .5) / scale, (y + area.y0 + .5) / scale
        for hit in _crossings(label, clip, page_box, x, y):
            if hit not in hits:
                hits.append(hit)

    success = _visit_text(page, fitz, check, status)
    if coverage is not None:
        coverage["complete"] = success and status["complete"] and len(hits) <= 16
    return hits[:16] if success else []


_INK_SCALE = 16
# Per-label masks are immediately bit-packed. Bound retained mask data to
# about 18 MiB even on large print artboards with hundreds of rotated labels.
_MAX_INK_PIXELS = 144_000_000
_BIT_COUNTS = np.unpackbits(np.arange(256, dtype=np.uint8)[:, None], axis=1).sum(axis=1)


def _packed_ink(m, text, ctm, params, box, clip):
    """Align bits to a common page grid so adjacent masks can be ANDed directly."""
    area, mask = _mask(m, text, ctm, params, box, _INK_SCALE)
    if not clip.contains(box):
        x = np.arange(area.x0, area.x1) + .5
        y = np.arange(area.y0, area.y1) + .5
        mask[:, (x < clip.x0 * _INK_SCALE) | (x > clip.x1 * _INK_SCALE)] = False
        mask[(y < clip.y0 * _INK_SCALE) | (y > clip.y1 * _INK_SCALE)] = False
    if not mask.any():
        return None
    left, pad = divmod(area.x0, 8)
    if pad:
        mask = np.pad(mask, ((0, 0), (pad, 0)))
    return left, area.y0, np.packbits(mask, axis=1)


def _contacts(rows, deadline, center, *, pairs=None):
    """Sweep along x and compare only the common area of nearby masks."""
    count = 0
    examples = []
    sectors = [0] * 12
    involved = set()
    rows.sort(key=lambda row: row[0])
    bytes_left = 12_000_000
    for i, (x, y, a, label) in enumerate(rows):
        if time.monotonic() > deadline:
            return None
        for j in range(i + 1, len(rows)):
            u, v, b, other = rows[j]
            if u >= x + a.shape[1]:
                break
            top, bottom = max(y, v), min(y + a.shape[0], v + b.shape[0])
            if bottom <= top:
                continue
            width = min(x + a.shape[1] - u, b.shape[1])
            bytes_left -= width * (bottom - top)
            if bytes_left < 0:
                return None
            common = a[top-y:bottom-y, u-x:u-x+width] & b[top-v:bottom-v, :width]
            if common.any():
                pixels = int(_BIT_COUNTS[common].sum())
                count += 1
                if pairs is not None and len(pairs) < 8192:
                    pairs.append((i, j))
                # Locate only the common bytes (at most half a point of
                # horizontal padding), without unpacking the entire mask.
                cols = np.flatnonzero(common.any(axis=0))
                lines = np.flatnonzero(common.any(axis=1))
                focus = (8 * (u + cols[0]), top + lines[0],
                         8 * (u + cols[-1] + 1), top + lines[-1] + 1)
                # Include every contact, not just the eight largest examples.
                # Use the fitted centre and displayed page axes (y down).
                dx = (focus[0] + focus[2]) / (2 * _INK_SCALE) - center[0]
                dy = (focus[1] + focus[3]) / (2 * _INK_SCALE) - center[1]
                hour = math.floor(math.atan2(dx, -dy) * 6 / math.pi + .5) % 12
                sectors[hour] += 1
                involved.update((i, j))
                examples.append({"text_a": label, "text_b": other,
                                 "bbox_pt": [round(float(v) / _INK_SCALE, 4) for v in focus],
                                 "overlap_area_pt2": round(pixels / _INK_SCALE ** 2, 5)})
                examples.sort(key=lambda hit: -hit["overlap_area_pt2"])
                del examples[8:]
    spread = {"contacted_spans": len(involved),
              "contacts_by_clock": {str(h or 12): n for h, n in enumerate(sectors) if n}} if count else {}
    return count, examples, spread


def _individual_spans(m, text):
    """Replay each PDF text span with its own font and exact glyph placements.

    Cairo can combine an entire arc of differently rotated labels in one
    fill_text. Never detach nodes or mutate a borrowed MuPDF display list.
    Keep the new text alive while the caller uses its low-level handle.
    """
    raw = text.head
    if not raw or not raw.next:
        yield text
        return
    remaining = 1600
    while raw:
        if remaining <= 0 or not 0 < raw.len <= 200:
            raise ValueError("Text span exceeds the bounded glyph inspection budget.")
        remaining -= 1
        source = m.FzTextSpan(raw)
        trm = source.trm()
        font = source.font()
        part = m.fz_new_text()
        for index in range(raw.len):
            item = source.items(index)
            if item.gid <= 0 or not 0 < item.ucs < 0x110000:
                raise ValueError("Unmapped PDF glyph.")
            origin = m.fz_make_matrix(trm.a, trm.b, trm.c, trm.d, item.x, item.y)
            m.fz_show_glyph(part, font, origin, item.gid, item.ucs, raw.wmode,
                            raw.bidi_level, raw.markup_dir, raw.language)
        yield part.m_internal
        raw = raw.next


def inspect_radial_ink(page, fitz, center_pt_xy, *, row_probe=None) -> dict:
    """Count intersections of independently rendered radial label strokes.

    The center must be in displayed page points. A contact requires both label
    masks to cover at least half of the same 1/16 pt pixel. This is advisory
    evidence only. Unsupported or incomplete passes never return a partial count.
    """
    absent = {"available": False, "contact_count": None, "examples": []}
    try:
        cx, cy = map(float, center_pt_xy)
        if not (0 <= cx <= page.rect.width and 0 <= cy <= page.rect.height):
            return absent
    except (TypeError, AttributeError, ValueError, OverflowError):
        return absent

    deadline = time.monotonic() + 2.
    rows = []
    seen = set()
    pixels_left = _MAX_INK_PIXELS

    def collect_one(m, text, ctm, params, clip):
        nonlocal pixels_left
        if time.monotonic() > deadline or len(seen) >= 1600:
            return False
        if not text.head or text.head.next:
            return
        box = fitz.Rect(m.ll_fz_bound_text(text, None, ctm))
        if not clip.intersects(box):
            return
        matrix = m.ll_fz_concat(text.head.trm, ctm)
        size = math.hypot(matrix.a, matrix.b)
        dx, dy = (box.x0 + box.x1) / 2 - cx, (box.y0 + box.y1) / 2 - cy
        radius = math.hypot(dx, dy)
        # Allow inward and outward baselines, within ten degrees of radial.
        if (not size or radius < 3 * size or
                abs(matrix.a * dy - matrix.b * dx) > math.sin(math.radians(10)) * size * radius):
            return
        label = _label(m, text)
        key = label, tuple(round(c, 3) for c in box)
        if not label or key in seen:
            return
        seen.add(key)
        pixels = (math.ceil(box.width * _INK_SCALE) + 2) * (math.ceil(box.height * _INK_SCALE) + 2)
        if pixels > min(1_500_000, pixels_left):
            return False
        pixels_left -= pixels
        packed = _packed_ink(m, text, ctm, params, box, clip)
        if packed is not None:
            rows.append((*packed, label))

    def collect(m, text, ctm, params, clip, page_box):
        for part in _individual_spans(m, text):
            if collect_one(m, part, ctm, params, clip) is False:
                return False

    if not _visit_text(page, fitz, collect) or len(rows) < 2:
        return absent
    hits = _contacts(rows, deadline, (cx, cy))
    if hits is None:
        return absent
    count, examples, spread = hits
    # Report the hypothetical count separately. It must not enter the
    # contacts, examples or approval check for the actual page.
    if row_probe and not count:
        scenario = measure_single_row(rows, row_probe, _INK_SCALE, _contacts)
        if scenario:
            spread["one_row_probe"] = scenario
    return {"available": True, "label_count": len(rows), "contact_count": count,
            "examples": examples, **spread}
