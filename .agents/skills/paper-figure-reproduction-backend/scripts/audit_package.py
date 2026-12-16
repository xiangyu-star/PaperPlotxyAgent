#!/usr/bin/env python3
"""Static release audit; it does not claim scientific or execution success."""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path


FORBIDDEN_PARTS = {
    "runtime", "__pycache__", ".pytest_cache", ".git", ".venv", "venv",
    "node_modules", "browser_profile", "user-data-dir",
}
FORBIDDEN_SUFFIXES = {".pyc", ".pyo", ".tmp", ".bak", ".zip"}
TEXT_SUFFIXES = {".md", ".py", ".r", ".rmd", ".ipynb", ".json", ".txt", ".toml", ".yaml", ".yml", ".css", ".html"}
ABSOLUTE_PATTERNS = [
    re.compile(r"[A-Za-z]:[\\/](?:Users|Documents and Settings)[\\/]", re.I),
    re.compile(r"/(?:home|Users)/[^/]+/"),
]
SECRET_PATTERNS = [
    re.compile(r"github_pat_[A-Za-z0-9_]+"),
    re.compile(r"ghp_[A-Za-z0-9]+"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
]
PLACEHOLDER = re.compile(r"__[A-Z][A-Z0-9_]+__")
# Reserved tokens in grammars bundled by R Markdown's syntax highlighter.
# Keep checking template markers, even in user scripts and data attributes.
HIGHLIGHT_TOKENS = frozenset("""
    __BITS__ __CLASS__ __COLUMN__ __DATA__ __DATE_NUM__ __DATE__ __DIR__ __END_LINE__
    __END__ __EOF__ __FILE__ __FLOAT_DAZ__ __FLOAT_ROUND__ __FLOAT__ __FUNCTION__
    __LINE__ __METHOD__ __NAMESPACE__ __OUTPUT_FORMAT__ __PASS__ __PRETTY_FUNCTION__
    __SECT__ __TIMESTAMP__ __TIME_NUM__ __TIME__ __UTC_DATE_NUM__ __UTC_DATE__
    __UTC_TIME_NUM__ __UTC_TIME__ __VENDOR__ __VERSION__
""".split())


def _unresolved_placeholder(text: str, html: bool) -> str:
    match = PLACEHOLDER.search(text)
    if not match or not html:
        return match[0] if match else ""
    start = 0
    for script in re.finditer(r"<script\b[^>]*>(.*?)</script\s*>", text, re.I | re.S):
        if "hljs" not in script[1] or "registerLanguage" not in script[1]:
            continue
        outside = PLACEHOLDER.search(text, start, script.start(1))
        if outside:
            return outside[0]
        for token in PLACEHOLDER.finditer(text, script.start(1), script.end(1)):
            if token[0] not in HIGHLIGHT_TOKENS:
                return token[0]
        start = script.end(1)
    tail = PLACEHOLDER.search(text, start)
    return tail[0] if tail else ""


RAW_HTML_LEAK_RE = re.compile(
    r"&lt;(?:table|thead|tbody|tr|td|th|button)\b|&lt;(?:span|div)\s+class=",
    re.I,
)
AGENT_JARGON_PATTERNS = [
    (re.compile(r"\b(?:NEEDS_REFINEMENT|CONVERGED_READY_FOR_RELEASE|VISUAL_REVIEW_NEEDED)\b"), "internal agent verdict/convergence token"),
    (re.compile(r"\b(?:blocking_defects|visual_audit)\b"), "internal visual critic field/folder"),
    (re.compile(r"(?:第\s*[0-9一二三四五六七八九十]+(?:[–—-][0-9一二三四五六七八九十]+)?\s*轮|\bRound[ \t]*[0-9]+(?:[–—-][0-9]+)?\b)", re.I), "internal iteration round number"),
    (re.compile(r"(?:视觉审查第|收敛状态|收敛规则|本手册阶段不验证|尚未由本手册验证|评分(?:为)?\s*[0-9]{1,3}\s*/\s*100)"), "internal visual-review score or process disclaimer"),
    (re.compile(r"\bStage\s*[1-4]\b|阶段\s*[1-4]\b"), "internal agent pipeline stage label"),
]
CONFIG_JSON_NAMES = {"default_params.json", "default_config.json", "params.json", "config.json"}


# The installed Skill also runs without the agent tree. Keep baseline extraction
# in sync with tools/pdf_text_audit.py, exercised by the shared PDF fixtures.
# Allow for PDF writers that round the two components of a text matrix.
_SAME_DIRECTION = math.cos(math.radians(0.25))


def _trace_directions(page) -> dict:
    """Recover individual baselines lost when rawdict coalesces nearby text.

    Keep rawdict's character bounds and reading order. A trace may include
    overprints or omit synthetic spaces, so never zip the two extraction APIs.
    """
    directions = {}
    try:
        for span in page.get_texttrace():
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
                if base_size and abs(baseline - base_line) > max(0.1, tolerance):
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


def _pdf_chars_obb(direction: tuple[float, float], chars: list[dict], fallback_bbox: tuple[float, float, float, float]) -> tuple[list[tuple[float, float]], tuple[float, float, float, float]]:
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
        diffs = [
            ((0.5 * (ch["bbox"][0] + ch["bbox"][2]) - ch["origin"][0]) * vx)
            + ((0.5 * (ch["bbox"][1] + ch["bbox"][3]) - ch["origin"][1]) * vy)
            for ch in valid_chars
        ]
        if (sum(diffs) / len(diffs)) > 0.0:
            vx, vy = -vx, -vy
        ordered = sorted(valid_chars, key=lambda ch: ch["origin"][0] * ux + ch["origin"][1] * uy)
        u_starts, u_ends, v_tops, v_bots = [], [], [], []
        for idx, ch in enumerate(ordered):
            c = str(ch["c"])
            ox, oy = ch["origin"]
            sz = float(ch["_size"])
            ou, ov = ox * ux + oy * uy, ox * vx + oy * vy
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
        u0, u1, v0, v1 = min(u_starts), max(u_ends), min(v_tops), max(v_bots)
        du = (u1 - u0) * 0.02
        if u1 - u0 > 2 * du:
            u0, u1 = u0 + du, u1 - du
    else:
        pts = []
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
        du, dv = (u1 - u0) * 0.04, (v1 - v0) * 0.14
        if u1 - u0 > 2 * du:
            u0, u1 = u0 + du, u1 - du
        if v1 - v0 > 2 * dv:
            v0, v1 = v0 + dv, v1 - dv
    corners = [
        (u0 * ux + v0 * vx, u0 * uy + v0 * vy),
        (u1 * ux + v0 * vx, u1 * uy + v0 * vy),
        (u1 * ux + v1 * vx, u1 * uy + v1 * vy),
        (u0 * ux + v1 * vx, u0 * uy + v1 * vy),
    ]
    xs = [c[0] for c in corners]
    ys = [c[1] for c in corners]
    return corners, (min(xs), min(ys), max(xs), max(ys))


def _sat_penetration(c1: list[tuple[float, float]], c2: list[tuple[float, float]]) -> float:
    min_pen = float("inf")
    for poly in (c1, c2):
        for i in range(4):
            p1, p2 = poly[i], poly[(i + 1) % 4]
            ex, ey = p2[0] - p1[0], p2[1] - p1[1]
            length = math.hypot(ex, ey)
            if length < 1e-6:
                continue
            ax, ay = -ey / length, ex / length
            pa = [p[0] * ax + p[1] * ay for p in c1]
            pb = [p[0] * ax + p[1] * ay for p in c2]
            pen = min(max(pa), max(pb)) - max(min(pa), min(pb))
            if pen <= 0.0:
                return 0.0
            if pen < min_pen:
                min_pen = pen
    return min_pen if min_pen < float("inf") else 0.0


def _merge_superscripts(labels: list[dict]) -> list[dict]:
    def is_marker(t: str) -> bool:
        s = t.strip()
        return s in {"NS", "ns", "n.s."} or (len(s) > 0 and set(s) <= {"*"})

    def is_numeric_tick(t: str) -> bool:
        s = t.strip()
        return len(s) >= 2 and s.lstrip("+-").replace(".", "", 1).isdigit()

    used = [False] * len(labels)
    merged: list[dict] = []
    for i, a in enumerate(labels):
        if used[i]:
            continue
        used[i] = True
        if is_marker(a["text"]):
            merged.append(a)
            continue
        group = [a]
        changed = True
        while changed:
            changed = False
            g_dir = group[0]["dir"]
            g_chars = [ch for it in group for ch in it["chars"]]
            _, g_aabb = _pdf_chars_obb(g_dir, g_chars, group[0]["bbox"])
            g_size = max(it["font_size"] for it in group)
            ux, uy = g_dir
            vx, vy = -uy, ux
            g_pts = [(g_aabb[0], g_aabb[1]), (g_aabb[2], g_aabb[1]), (g_aabb[2], g_aabb[3]), (g_aabb[0], g_aabb[3])]
            gu_min = min(p[0] * ux + p[1] * uy for p in g_pts)
            gu_max = max(p[0] * ux + p[1] * uy for p in g_pts)
            gv_mid = 0.5 * (min(p[0] * vx + p[1] * vy for p in g_pts) + max(p[0] * vx + p[1] * vy for p in g_pts))
            for j, b in enumerate(labels):
                if used[j] or is_marker(b["text"]):
                    continue
                if g_dir[0] * b["dir"][0] + g_dir[1] * b["dir"][1] < _SAME_DIRECTION:
                    continue
                smaller, larger = min(g_size, b["font_size"]), max(g_size, b["font_size"])
                small_txt = b["text"] if b["font_size"] < g_size else group[0]["text"]
                if smaller >= larger * 0.90 or len(small_txt) > 4 or is_numeric_tick(small_txt):
                    continue
                bb = b["bbox"]
                b_pts = [(bb[0], bb[1]), (bb[2], bb[1]), (bb[2], bb[3]), (bb[0], bb[3])]
                bu_min = min(p[0] * ux + p[1] * uy for p in b_pts)
                bu_max = max(p[0] * ux + p[1] * uy for p in b_pts)
                bv_mid = 0.5 * (min(p[0] * vx + p[1] * vy for p in b_pts) + max(p[0] * vx + p[1] * vy for p in b_pts))
                trail_gap = (bu_min - gu_max) if b["font_size"] < g_size else (gu_min - bu_max)
                if -0.35 * larger <= trail_gap <= 0.35 * larger and abs(bv_mid - gv_mid) <= larger * 0.65:
                    group.append(b)
                    used[j] = True
                    changed = True
        if len(group) == 1:
            merged.append(a)
        else:
            ux, uy = group[0]["dir"]
            group.sort(key=lambda it: (it["bbox"][0] + it["bbox"][2]) * 0.5 * ux + (it["bbox"][1] + it["bbox"][3]) * 0.5 * uy)
            all_chars = [ch for it in group for ch in it["chars"]]
            corners, aabb = _pdf_chars_obb(group[0]["dir"], all_chars, group[0]["bbox"])
            merged.append({
                "text": "".join(it["text"] for it in group),
                "dir": group[0]["dir"],
                "chars": all_chars,
                "corners": corners,
                "bbox": aabb,
                "font_size": round(max(it["font_size"] for it in group), 2),
            })
    return merged


def _strip_quoted_strings(line: str) -> str:
    return re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', "", line)


def _count_semicolon_crammed_lines(text: str) -> int:
    count = 0
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        code_only = _strip_quoted_strings(s).split("#", 1)[0]
        # Strip trailing semicolon; flag only lines chaining multiple statements with ';'
        code_only = code_only.rstrip().rstrip(";")
        if ";" in code_only:
            count += 1
    return count


def _body_sizes(line: dict) -> list[float]:
    """Do not score attached superscripts/subscripts as independent axis labels."""
    dx, dy = line.get("dir", (1.0, 0.0))
    result = []
    prior = None
    for span in line.get("spans", []):
        size = float(span.get("size", 0))
        text = str(span.get("text", "")).strip()
        if not text or size <= 0:
            continue
        if prior and 0.55 <= size / prior["size"] <= 0.85 and len(text) <= 6:
            x, y = span["origin"]
            px, py = prior["origin"]
            offset = abs((y - py) * dx - (x - px) * dy) / prior["size"]
            if 0.1 <= offset <= 0.65 and (span.get("flags", 0) & 1 or re.fullmatch(r"[0-9+\-−–/]+", text)):
                continue
        # R's PDF device rounds rotated matrix components to hundredths of
        # a point. Compare their reconstructed norm at the reported precision.
        result.append(round(size, 2) if dx and dy else size)
        prior = span
    return result


def _attached_symbol(line: dict, lines: list[dict]) -> bool:
    """A PDF writer may emit a modifier before its base in a separate text run."""
    spans = line.get("spans", [])
    if len(spans) != 1:
        return False
    mark = spans[0]
    text = mark["text"].strip()
    # Do not infer attachment for a detached number, word or significance mark.
    if len(text) > 6 or not re.fullmatch(r"[+−–-]+(?:/[+−–-]+)?|[+−–-][0-9]{1,3}", text):
        return False
    dx, dy = line["dir"]
    x, y = mark["origin"]
    for other in lines:
        if other is line or other["dir"] != line["dir"] or not other["spans"]:
            continue
        base = other["spans"][-1]
        size = base["size"]
        if size <= 0 or not 0.55 <= mark["size"] / size <= 0.85:
            continue
        if not any(c.isalpha() for c in base["text"]):
            continue
        px, py = base["origin"]
        rise = abs((y - py) * dx - (x - px) * dy)
        x0, y0, x1, y1 = base["bbox"]
        end = max(x0 * dx, x1 * dx) + max(y0 * dy, y1 * dy)
        gap = x * dx + y * dy - end
        if 0.2 * size <= rise <= 0.65 * size and abs(gap) <= 0.12 * size:
            return True
    return False


def _block_body_sizes(block: dict) -> list[float]:
    lines = block.get("lines", [])
    return [size for line in lines if not _attached_symbol(line, lines) for size in _body_sizes(line)]


def _output_names(required: list) -> set[str]:
    # Both basename and package-relative declarations are supported. Never
    # flatten unrelated paths such as ../preview.png or private/preview.png.
    if not isinstance(required, list):
        return set()
    return {name.replace("\\", "/").removeprefix("example_output/") for name in required
            if isinstance(name, str)}


def _audit_preview_pdf(pdf_path: Path, findings: list[dict]) -> None:
    if not pdf_path.is_file():
        return
    try:
        import pymupdf as fitz  # type: ignore
    except Exception:
        try:
            import fitz  # type: ignore
        except Exception:
            return
    try:
        with fitz.open(str(pdf_path)) as doc:
            if doc.page_count < 1:
                add(findings, "ERROR", "empty_preview_pdf", "example_output/preview.pdf", "PDF has zero pages")
                return
            page = doc[0]
            w_mm = page.rect.width * 25.4 / 72.0
            h_mm = page.rect.height * 25.4 / 72.0
            fonts = page.get_fonts(full=True)
            if any("type3" in str(f[2]).lower() for f in fonts):
                add(
                    findings,
                    "ERROR",
                    "pdf_type3_noneditable_fonts",
                    "example_output/preview.pdf",
                    "PDF uses Type 3 fonts (not live-editable in Adobe Illustrator); set matplotlib pdf.fonttype=42 or use TrueType/Helvetica PDF export",
                )
            text_dict = page.get_text("dict")
            spans = [
                s
                for b in text_dict.get("blocks", [])
                if b.get("type") == 0
                for line in b.get("lines", [])
                for s in line.get("spans", [])
                if str(s.get("text", "")).strip()
            ]
            sizes = [size for block in text_dict.get("blocks", []) for size in _block_body_sizes(block)]
            if not spans:
                add(
                    findings,
                    "WARNING",
                    "pdf_no_live_editable_text",
                    "example_output/preview.pdf",
                    "PDF contains no live editable text spans (text may have been outlined or rasterized)",
                )
            else:
                # Ultra-dense peripheral figures (>100 labels, e.g., Circos) should still match the
                # published reference's readable typography (~4.0-5.2 pt at 183 mm width); normal figures floor at 4.5 pt.
                font_floor = 4.0 if len(spans) > 100 else 4.5
                if sizes and min(sizes) < font_floor:
                    add(
                        findings,
                        "WARNING",
                        "pdf_subminimum_font_size",
                        "example_output/preview.pdf",
                        f"Smallest body text in PDF is {min(sizes):.2f} pt (< {font_floor:.1f} pt floor for {len(spans)}-label figure); compare the label size and panel scale with the published reference",
                    )
                # Deterministic rotated-OBB text collision & clipping check (ZERO overlap gate!)
                # Include the part of a label that extends past the sheet. A
                # fully off-page neighboring panel does not belong to this crop.
                flags = fitz.TEXTFLAGS_TEXT & ~getattr(fitz, "TEXT_MEDIABOX_CLIP", 0)
                flags |= getattr(fitz, "TEXT_ACCURATE_BBOXES", 0)
                raw = page.get_text("rawdict", flags=flags, clip=fitz.INFINITE_RECT())
                trace_dirs = _trace_directions(page)
                pw, ph = float(page.rect.width), float(page.rect.height)
                raw_labels: list[dict] = []
                for blk in raw.get("blocks", []):
                    if blk.get("type") != 0:
                        continue
                    for line in blk.get("lines", []):
                        if not page.rect.intersects(line["bbox"]):
                            continue
                        dx, dy = line.get("dir", (1.0, 0.0))
                        norm = math.hypot(dx, dy) or 1.0
                        direction = (dx / norm, dy / norm)
                        for chars in _baseline_runs(line, direction, trace_dirs):
                            text = "".join(char["c"] for char in chars).strip()
                            if not text:
                                continue
                            run_dir = next(char["_dir"] for char in chars if char["c"].strip())
                            corners, aabb = _pdf_chars_obb(run_dir, chars, tuple(line["bbox"]))
                            raw_labels.append({
                                "text": text,
                                "dir": run_dir,
                                "chars": chars,
                                "corners": corners,
                                "bbox": aabb,
                                "font_size": round(max(char["_size"] for char in chars), 2),
                            })
                labels = _merge_superscripts(raw_labels)
                clipped = [
                    it["text"]
                    for it in labels
                    if it["bbox"][0] < -0.5 or it["bbox"][1] < -0.5 or it["bbox"][2] > pw + 0.5 or it["bbox"][3] > ph + 0.5
                ]
                if clipped:
                    add(
                        findings,
                        "ERROR",
                        "pdf_text_label_clipped",
                        "example_output/preview.pdf",
                        f"{len(clipped)} text labels clip outside page bounds: {clipped[:6]}",
                    )
                overlaps: list[str] = []
                for i in range(len(labels)):
                    ab = labels[i]["bbox"]
                    for j in range(i + 1, len(labels)):
                        bb = labels[j]["bbox"]
                        if ab[2] <= bb[0] or bb[2] <= ab[0] or ab[3] <= bb[1] or bb[3] <= ab[1]:
                            continue
                        pen = _sat_penetration(labels[i]["corners"], labels[j]["corners"])
                        if pen >= 0.45 and _glyph_boxes_meet(labels[i], labels[j]):
                            overlaps.append(f"{labels[i]['text']}<->{labels[j]['text']}({pen:.1f}pt)")
                if overlaps:
                    add(
                        findings,
                        "ERROR",
                        "pdf_text_label_overlap",
                        "example_output/preview.pdf",
                        f"Detected {len(overlaps)} overlapping text-label pairs in preview.pdf (e.g., {', '.join(overlaps[:6])}); enlarge ring/canvas spacing or adjust label font size/offsets until 0 overlaps",
                    )
            if w_mm > 195.0 or h_mm > 255.0:
                # Estimate the consequence of fitting the whole page, without
                # changing an approved drawing or assuming a journal requirement.
                scale = min(183 / w_mm, 247 / h_mm)
                fit = {"page_mm": [round(w_mm, 1), round(h_mm, 1)], "comparison_box_mm": [183, 247],
                       "scale": round(scale, 5)}
                detail = (f"PDF is {w_mm:.1f} x {h_mm:.1f} mm. Fitting the full page in the project's "
                          f"183 x 247 mm comparison box scales it to {scale:.1%}.")
                if sizes:
                    smallest = min(sizes)
                    fit.update(smallest_body_pt=round(smallest, 2), fitted_body_pt=round(smallest * scale, 2))
                    detail += (f" Smallest measured body text would change from {smallest:.2f} pt "
                               f"to {smallest * scale:.2f} pt. Check legibility at the intended print size.")
                findings.append({"severity": "WARNING", "code": "pdf_oversized_beyond_nature_page",
                                 "path": "example_output/preview.pdf", "detail": detail, "print_fit": fit})
    except Exception as exc:
        add(findings, "WARNING", "pdf_inspection_failed", "example_output/preview.pdf", str(exc))


def add(findings: list[dict], severity: str, code: str, path: str, detail: str = "") -> None:
    findings.append({"severity": severity, "code": code, "path": path, "detail": detail})


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("package", type=Path)
    parser.add_argument("--max-file-mb", type=float, default=100.0)
    args = parser.parse_args()
    root = args.package.resolve()
    findings: list[dict] = []
    if not root.is_dir():
        add(findings, "ERROR", "missing_package", str(root))
    else:
        required = ["README.md", "backend_contract.json", "example_input", "example_output"]
        for name in required:
            if not (root / name).exists():
                add(findings, "ERROR", "missing_required", name)
        contract_path = root / "backend_contract.json"
        try:
            contract = json.loads(contract_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            contract = {}
            add(findings, "ERROR", "invalid_contract", "backend_contract.json", str(exc))
        if not (root / "source_manifest.json").exists() and not contract.get("sources"):
            add(findings, "ERROR", "missing_source_records", "backend_contract.json")
        if contract.get("delivery_profile") in {"compact", "compact_reference"}:
            if (root / "docs").exists():
                add(findings, "ERROR", "unexpected_docs", "docs")
            expected = _output_names(contract.get("required_outputs", []))
            output_dir = root / "example_output"
            actual = {p.name for p in output_dir.iterdir() if p.is_file()} if output_dir.exists() else set()
            if not expected or actual != expected:
                add(findings, "ERROR", "compact_output_set", "example_output", f"missing={sorted(expected-actual)} extra={sorted(actual-expected)}")
        mains = [p for p in (root / "main.py", root / "main.R") if p.is_file()]
        plots = [p for p in (root / "plot.py", root / "plot.R") if p.is_file()]
        if len(mains) != 1:
            add(findings, "ERROR", "entrypoint_count", ".", f"found {len(mains)}")
        if len(plots) != 1:
            add(findings, "ERROR", "backend_count", ".", f"found {len(plots)}")
        is_python = (root / "main.py").is_file() or (root / "plot.py").is_file()
        if is_python:
            cn_ipynbs = list(root.glob("*_cn.ipynb"))
            en_ipynbs = list(root.glob("*_en.ipynb"))
            if not cn_ipynbs or not en_ipynbs:
                add(findings, "ERROR", "missing_bilingual_ipynb", ".", "Python packages must include *_cn.ipynb and *_en.ipynb")
            for nb_file in cn_ipynbs + en_ipynbs:
                try:
                    nb_obj = json.loads(nb_file.read_text(encoding="utf-8"))
                    if not isinstance(nb_obj, dict) or not isinstance(nb_obj.get("cells"), list):
                        add(findings, "ERROR", "invalid_ipynb", nb_file.name, "Notebook JSON must contain a top-level 'cells' list")
                except (OSError, ValueError) as exc:
                    add(findings, "ERROR", "invalid_ipynb", nb_file.name, str(exc))
            stray_rmds = list(root.glob("*_cn.Rmd")) + list(root.glob("*_en.Rmd"))
            for rmd in stray_rmds:
                add(findings, "ERROR", "unexpected_rmd_in_python_package", rmd.name, "Use .ipynb for Python packages instead of .Rmd")
        else:
            rmd_files = list(root.glob("*_cn.Rmd")) + list(root.glob("*_en.Rmd"))
            if not list(root.glob("*_cn.Rmd")) or not list(root.glob("*_en.Rmd")):
                add(findings, "ERROR", "missing_bilingual_rmd", ".")
            for rmd_f in rmd_files:
                rmd_txt = rmd_f.read_text(encoding="utf-8", errors="replace")
                rmd_body = rmd_txt.split('<style id="omicsforge-report-reading-theme">', 1)[0]
                if ("htmltools::tags" in rmd_body or "of-parameter-panel" in rmd_body) and "results='asis'" in rmd_body.replace('"', "'"):
                    add(
                        findings,
                        "ERROR",
                        "custom_htmltools_widget_in_rmd",
                        rmd_f.name,
                        "Do not emit indented htmltools::tags widgets inside results='asis' (Pandoc escapes them into raw HTML code blocks); use standard knitr::kable() or data.frame tables matching GSEA_cn.Rmd",
                    )
        css_file = root / "report_style.css"
        if css_file.is_file():
            css_txt = css_file.read_text(encoding="utf-8", errors="replace")
            if ".figure-preview-header" not in css_txt or ".figure-preview-image" not in css_txt:
                add(
                    findings,
                    "ERROR",
                    "outdated_report_style_css",
                    "report_style.css",
                    "report_style.css is missing GSEA .figure-preview-header / .figure-preview-image rules; sync from the Skill protected template",
                )
        cn_htmls = list(root.glob("*_cn.html"))
        en_htmls = list(root.glob("*_en.html"))
        if not cn_htmls or not en_htmls:
            add(findings, "ERROR", "missing_bilingual_html", ".")
        for html_file in cn_htmls + en_htmls:
            html_text = html_file.read_text(encoding="utf-8", errors="replace")
            if "omicsforge-report-reading-theme" not in html_text:
                add(findings, "ERROR", "missing_omicsforge_theme", html_file.name, "Rendered HTML must preserve the latest OmicsForge reading theme layer")
            if ".figure-preview-header" not in html_text or ".figure-preview-image" not in html_text:
                add(findings, "ERROR", "missing_figure_preview_css", html_file.name, "Rendered HTML is missing GSEA .figure-preview-header / .figure-preview-image CSS rules")
            leaked_pre_blocks = [
                m.group(0)
                for m in re.finditer(r"<pre\b[^>]*>[\s\S]*?</pre>", html_text, re.I)
                if RAW_HTML_LEAK_RE.search(m.group(0))
                and not re.match(r"""<pre\s+class=["']sourceCode\s+(?:python|r)["']>\s*<code\b""",
                                 m.group(0), re.I)
            ]
            if leaked_pre_blocks:
                add(
                    findings,
                    "ERROR",
                    "leaked_raw_html_in_pre",
                    html_file.name,
                    f"Detected {len(leaked_pre_blocks)} <pre> code blocks containing leaked raw HTML tags (e.g., <table>/<tr>/<span>); replace custom htmltools widgets with standard knitr::kable() or Markdown tables",
                )
            if 'class="hero-note"' not in html_text and "class='hero-note'" not in html_text:
                add(findings, "ERROR", "missing_hero_note", html_file.name, "Rendered HTML must include a .hero-note callout inside Section 1 matching the PlotXY reference style")
            if 'class="hero-callout"' in html_text:
                add(findings, "ERROR", "invalid_callout_class", html_file.name, "Use class='hero-note' instead of unrecognized 'hero-callout'")
            summary_cards = html_text.count('class="summary-card"') + html_text.count("class='summary-card'")
            if 'class="summary-grid"' not in html_text or summary_cards != 4:
                add(findings, "ERROR", "missing_summary_grid", html_file.name, f"Rendered HTML must include a 4-card .summary-grid inside Section 1 (found {summary_cards} cards)")
            if not re.search(r'class=["\'][^"\']*\bfigure-preview-(?:inline|panel)\b', html_text):
                add(findings, "ERROR", "missing_figure_preview_panel", html_file.name, "Missing inline preview container in the output chapter")
            toc_items = len(re.findall(r'class="[^"]*\btocify-item\b', html_text))
            toc_subs = len(re.findall(r'class="[^"]*\btocify-subheader\b', html_text))
            # R Markdown toc_float populates .tocify-item dynamically via JS from .section.level1 / .section.level2
            sec_l1 = len(re.findall(r'class="[^"]*\bsection level1\b', html_text))
            sec_l2 = len(re.findall(r'class="[^"]*\bsection level2\b', html_text))
            eff_items = max(toc_items, sec_l1)
            eff_subs = max(toc_subs, sec_l2)
            if 'id="TOC"' not in html_text or eff_items < 10 or eff_subs < 2:
                add(findings, "ERROR", "flat_or_incomplete_toc", html_file.name, f"TOC must have >=10 sections and >=2 H2 subsections (found items={eff_items}, sublevels={eff_subs})")
            hdr_end = html_text.find('<div id="header"')
            sec1_pos = html_text.find('class="section level1"')
            if hdr_end >= 0 and sec1_pos > hdr_end and "<table" in html_text[hdr_end:sec1_pos]:
                add(findings, "ERROR", "preamble_before_section1", html_file.name, "Do not place loose tables above Section 1; put .hero-note and .summary-grid inside Section 1")
            if hdr_end >= 0 and sec1_pos > hdr_end and re.search(
                    r"""class=["'](?:author|subtitle)\b""", html_text[hdr_end:sec1_pos], re.I):
                add(findings, "ERROR", "report_byline", html_file.name, "Use the figure title and date only")
            if "|-- " in html_text or "`-- " in html_text:
                add(findings, "ERROR", "ascii_directory_tree", html_file.name, "Use Unicode box-drawing characters (├──, └──, │) in directory trees matching GSEA_cn.html, not |-- / `--")
            h1_texts = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m)).strip() for m in re.findall(r"<h1\b(?![^>]*\btitle\b)[^>]*>(.*?)</h1>", html_text, re.S | re.I)]
            if len(h1_texts) != 14:
                add(findings, "ERROR", "chapter_count", html_file.name, f"Expected 14 GSEA chapters, found {len(h1_texts)}")
            chapters = re.split(r"<h1\b(?![^>]*\btitle\b)[^>]*>", html_text, flags=re.I)[1:]
            if len(chapters) >= 8:
                chapter = chapters[7]
                if not re.search(r"""class=["'][^"']*\bfigure-preview-(?:panel|inline)\b""", chapter):
                    add(findings, "ERROR", "preview_location", html_file.name, "Place the figure preview inside chapter 8")
            if len(chapters) == 14:
                for number in (13, 14):
                    if not re.search(r"<table\b[^>]*>.*?<tbody\b[^>]*>.*?<tr\b", chapters[number-1], re.I | re.S):
                        add(findings, "ERROR", "missing_final_table", html_file.name, f"Chapter {number} requires a populated table")
                if not re.search(r"""class=["'][^"']*\bfigure-preview-inline\b""", chapters[7]):
                    add(findings, "ERROR", "framed_preview", html_file.name, "Use .figure-preview-inline for the two stacked previews")
                if len(re.findall(r"<img\b", chapters[7], re.I)) != 2:
                    add(findings, "ERROR", "preview_count", html_file.name, "Expected two images in chapter 8")
                if re.search(r"""<a\b[^>]*\bhref\s*=\s*["'](?!#)|<a\b[^>]*\bdownload\b""", "".join(chapters), re.I):
                    add(findings, "ERROR", "manual_link", html_file.name, "Keep only internal navigation links")
            joined_h1 = " | ".join(h1_texts)
            if html_file.name.endswith("_cn.html"):
                required_cn_h1 = [
                    "目的", "图形任务概述", "目录结构", "核心输入文件", "选择状态文件", "参数区",
                    "命令行接口契约", "输出文件解释", "中间结果表",
                    "运行方式", "依赖与环境", "随机性和字体", "后续整理和调用说明", "最小自查清单",
                ]
                missing_h1 = [k for k in required_cn_h1 if k not in joined_h1]
                if missing_h1:
                    add(findings, "ERROR", "nonstandard_cn_section_titles", html_file.name, f"CN H1 titles must align with PlotXY GSEA 14-chapter blueprint; missing: {missing_h1}")
            elif html_file.name.endswith("_en.html"):
                joined_low = joined_h1.lower()
                for source, canonical in (
                    ("directory layout", "directory structure"),
                    ("command-line contract", "cli contract"),
                    ("output artifacts", "output file"),
                    ("intermediate tables", "intermediate result"),
                    ("plotting task overview", "task overview"),
                ):
                    joined_low = joined_low.replace(source, canonical)
                required_en_h1 = [
                    "purpose", "task overview", "directory structure", "core input", "selection state", "parameter",
                    "cli contract", "output file", "intermediate result",
                    "how to run", "dependencies", "randomness", "integration notes", "self-check",
                ]
                missing_h1 = [k for k in required_en_h1 if k not in joined_low]
                if missing_h1:
                    add(findings, "ERROR", "nonstandard_en_section_titles", html_file.name, f"EN H1 titles must align with PlotXY GSEA 14-chapter blueprint; missing: {missing_h1}")

            # Reject internal agent process logs/round scores inside user-facing manuals
            body_only = re.sub(r"<(?:style|script)\b[^>]*>[\s\S]*?</(?:style|script)>", " ", html_text, flags=re.I)
            plain_manual = re.sub(r"<[^>]+>", " ", body_only)
            jargon_hits: list[str] = []
            for pat, label in AGENT_JARGON_PATTERNS:
                m = pat.search(plain_manual)
                if m:
                    jargon_hits.append(f"{label} ({m.group(0)!r})")
            if jargon_hits:
                add(
                    findings,
                    "ERROR",
                    "agent_process_jargon_in_manual",
                    html_file.name,
                    f"User-facing manual must follow GSEA technical style without agent iteration logs/scores; found: {'; '.join(jargon_hits[:5])}",
                )

        # Rich PlotXY parameter contract check (target 80-100 meaningful parameters)
        params_list = contract.get("parameters")
        if not isinstance(params_list, list):
            add(findings, "ERROR", "invalid_parameters", "backend_contract.json", "Expected a list of parameter definitions")
        else:
            names = [item.get("name", "").strip() for item in params_list
                     if isinstance(item, dict) and isinstance(item.get("name"), str)]
            if len(names) != len(params_list) or "" in names or len(names) != len(set(names)):
                add(findings, "ERROR", "invalid_parameter_names", "backend_contract.json", "Each parameter must have a unique, non-empty name")
            if not 80 <= len(params_list) <= 100:
                add(findings, "ERROR", "insufficient_parameter_coverage", "backend_contract.json", f"PlotXY backend must expose 80-100 meaningful user-configurable parameters across path/data/stats/layers/labels/tracks/layout/export (found {len(params_list)})")
            groups = {str(p.get("group") or "").strip() for p in params_list if isinstance(p, dict) and p.get("group")}
            if len(groups) < 5:
                add(findings, "ERROR", "insufficient_parameter_groups", "backend_contract.json", f"Parameters must be organized into >=5 semantic groups (found {sorted(groups)})")

        # Unified inner-package file naming conventions (aligned with PlotXY reference package)
        fig_ref_dir = root / "figure_ref"
        if fig_ref_dir.is_dir():
            ref_imgs = [p for p in fig_ref_dir.iterdir() if p.is_file() and p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".svg"}]
            for img in ref_imgs:
                if img.stem != "original_figure":
                    add(findings, "ERROR", "nonstandard_reference_filename", f"figure_ref/{img.name}", "Rename reference image to figure_ref/original_figure.<ext>")
        ex_in_dir = root / "example_input"
        if ex_in_dir.is_dir():
            for in_f in ex_in_dir.iterdir():
                if in_f.is_file() and in_f.name.lower() in CONFIG_JSON_NAMES:
                    add(
                        findings,
                        "ERROR",
                        "config_json_in_example_input",
                        f"example_input/{in_f.name}",
                        "example_input/ must contain ONLY genuine scientific input data and selection files (no parameter/config .json files; defaults live in main.R/main.py and backend_contract.json)",
                    )
        ex_out_dir = root / "example_output"
        if ex_out_dir.is_dir():
            for out_f in ex_out_dir.iterdir():
                if out_f.is_file() and out_f.name.startswith("preview_"):
                    add(findings, "ERROR", "nonstandard_preview_output_filename", f"example_output/{out_f.name}", "Use dot-prefixed preview.<role>.<ext> naming (e.g., preview.annotations.tsv) instead of preview_*")

        # Code readability check (forbid semicolon-crammed code-golfing in delivered scripts)
        for code_file in mains + plots:
            code_txt = code_file.read_text(encoding="utf-8", errors="replace")
            semi_lines = _count_semicolon_crammed_lines(code_txt)
            if semi_lines >= 8:
                add(
                    findings,
                    "ERROR",
                    "cramped_code_formatting",
                    code_file.name,
                    f"Found {semi_lines} lines chaining multiple statements with ';'; format scripts cleanly with one statement per line and clear section structure",
                )

        # Publication PDF artwork & Adobe Illustrator editable-text check
        _audit_preview_pdf(root / "example_output" / "preview.pdf", findings)

        for path in root.rglob("*"):
            rel = path.relative_to(root).as_posix()
            if any(part.lower() in FORBIDDEN_PARTS for part in path.parts):
                add(findings, "ERROR", "forbidden_artifact", rel)
            if not path.is_file():
                continue
            if path.suffix.lower() in FORBIDDEN_SUFFIXES:
                add(findings, "ERROR", "forbidden_suffix", rel)
            size_mb = path.stat().st_size / (1024 * 1024)
            if size_mb > args.max_file_mb:
                add(findings, "WARNING", "large_file_review", rel, f"{size_mb:.1f} MiB")
            if path.suffix.lower() not in TEXT_SUFFIXES:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            placeholder = _unresolved_placeholder(text, path.suffix.lower() == ".html")
            if placeholder:
                add(findings, "ERROR", "unresolved_placeholder", rel, placeholder[:100])
            if any(pattern.search(text) for pattern in ABSOLUTE_PATTERNS):
                add(findings, "ERROR", "absolute_path", rel)
            if any(pattern.search(text) for pattern in SECRET_PATTERNS):
                add(findings, "ERROR", "possible_secret", rel)

    passed = not any(item["severity"] == "ERROR" for item in findings)
    result = {"audit_version": "2.0.0", "package": str(root), "passed": passed, "findings": findings}
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
