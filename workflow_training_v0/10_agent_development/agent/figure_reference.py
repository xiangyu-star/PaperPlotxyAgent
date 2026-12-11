"""Auto-acquire a figure reference when original_figure_path is not provided.

REAL-mode should not block purely because the user gave a paper figure page URL
instead of a local original_figure_path. This module downloads the full figure
from the paper figure page into case/figure_ref/, saves it as
figure_ref/original_figure.<ext>, and (when a target panel is known) crops the
panel to figure_ref/panel_<panel>_reference.<ext> using the panel grid layout
from the page when determinable, otherwise keeps the full figure and records
reference_scope=FULL_FIGURE with a note.

All downloads are recorded in figure_ref/provenance.json with URL + sha256 +
size + dimensions so the G2/G3 reviewer can compare against a real reference.
"""

import datetime
import hashlib
import json
import os
import re

def _now():
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _http_get(url, timeout=60):
    import requests
    headers = {
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/120.0.0.0 Safari/537.36"),
        "Accept": "text/html,application/xhtml+xml,image/*,*/*;q=0.8",
    }
    r = requests.get(url, headers=headers, timeout=timeout)
    r.raise_for_status()
    return r


def _image_from_html(html, figure_hint):
    """Find the best <img> on a paper figure page for the given figure."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    fig = re.sub(r"\s+", "", str(figure_hint or "").lower())
    candidates = []
    for img in soup.find_all("img"):
        src = img.get("src", "") or ""
        alt = img.get("alt", "") or ""
        if not src.lower().endswith((".jpg", ".jpeg", ".png", ".gif", ".webp")):
            continue
        joined = re.sub(r"\s+", "", (alt + " " + src).lower())
        score = 0
        if "figure" in joined or "fig" in joined:
            score += 1
        if fig and (fig in joined):
            score += 3
        if "table" in joined.lower():
            score -= 2
        # prefer the large/original media URLs
        if "media.springernature.com" in src:
            score += 1
        candidates.append((score, src, alt))
    candidates.sort(key=lambda x: -x[0])
    return candidates


def _crop_panel(img, panel_grid, panel_id):
    """Crop a panel from a full-figure PIL image using a grid description.

    panel_grid: {rows, cols, panel_bbox: {panel_id: [row, col]}} (0-indexed).
    Falls back to the full image when the layout is not resolvable.
    """
    pid = str(panel_id or "").lower()
    rows = int(panel_grid.get("rows", 1) or 1)
    cols = int(panel_grid.get("cols", 1) or 1)
    bbox = panel_grid.get("panel_bbox", {})
    pos = None
    for key, value in bbox.items():
        if str(key).lower() == pid:
            pos = value
            break
    if pos is None:
        # heuristic: a..z -> sequential row-major position
        if re.fullmatch(r"[a-z]", pid):
            idx = ord(pid) - ord("a")
            if 0 <= idx < rows * cols:
                pos = [idx // cols, idx % cols]
    if pos is None:
        return None, "panel layout for %r not determinable" % pid
    w = img.width // cols
    h = img.height // rows
    row, col = int(pos[0]), int(pos[1])
    box = (col * w, row * h, (col + 1) * w, (row + 1) * h)
    return img.crop(box), "grid crop rows=%d cols=%d pos=[%d,%d]" % (rows, cols, row, col)


def acquire_figure_reference(paper_url, figure_id, panel_id, case_dir,
                             evidence_dir=None, max_bytes=30 * 1024 * 1024):
    """Acquire the original figure (and panel crop) into case_dir/figure_ref/.

    Returns a dict describing the reference files + provenance.
    """
    ref_dir = os.path.join(case_dir, "figure_ref")
    os.makedirs(ref_dir, exist_ok=True)
    base_url = paper_url or ""
    figure_page = base_url
    if figure_id and re.search(r"/figures/\d+$", base_url) is None:
        num = re.search(r"(\d+)$", figure_id)
        if num:
            figure_page = base_url.rstrip("/") + "/figures/" + num.group(1)

    result = {
        "acquired": False,
        "reason": "",
        "figure_page_url": figure_page,
        "files": [],
    }

    html = None
    try:
        html = _http_get(figure_page).text
    except Exception as e:
        result["reason"] = "figure page fetch failed: %s" % e
        return result

    picks = _image_from_html(html, figure_id or "figure")
    if not picks:
        result["reason"] = "no figure image found on %s" % figure_page
        return result

    score, url, alt = picks[0]
    if not url.startswith(("http://", "https://")):
        url = url if url.startswith("//") else "https://www.nature.com" + url
        url = url if url.startswith("//") else "https:" + url if url.startswith("//") else url
    if url.startswith("//"):
        url = "https:" + url

    ext = ".png"
    lower = url.lower()
    for e in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
        if e in lower:
            ext = ".png" if e in (".png", ".jpg", ".jpeg") else ext
            break

    dest = os.path.join(ref_dir, "original_figure" + ext)
    try:
        data = _http_get(url, timeout=120).content
    except Exception as e:
        result["reason"] = "figure download failed: %s" % e
        return result
    if len(data) > max_bytes:
        result["reason"] = "figure too large: %d bytes" % len(data)
        return result
    with open(dest, "wb") as f:
        f.write(data)

    dims = None
    fmt = ""
    try:
        from PIL import Image
        with Image.open(dest) as im:
            dims = list(im.size)
            fmt = im.format or ""
    except Exception:
        pass

    result["acquired"] = True
    result["figure_page_url"] = figure_page
    result["original_figure"] = {
        "path": dest,
        "url": url,
        "size_bytes": len(data),
        "sha256": _sha256(dest),
        "dimensions": dims,
        "format": fmt,
        "reference_scope": "FULL_FIGURE",
        "alt_text": alt,
    }
    result["files"].append(dest)

    # panel crop
    panel_ref = None
    if panel_id:
        grid = _panel_grid_from_html(html)
        try:
            from PIL import Image as _PIL
            with _PIL.open(dest) as img:
                img = img.convert("RGB")
                crop, note = _crop_panel(img, grid, panel_id)
            if crop is not None:
                p_ext = ".png"
                p_dest = os.path.join(ref_dir, "panel_%s_reference%s"
                                      % (panel_id.lower(), p_ext))
                crop.save(p_dest)
                panel_ref = {
                    "path": p_dest,
                    "source": dest,
                    "method": note,
                    "size_bytes": os.path.getsize(p_dest),
                    "sha256": _sha256(p_dest),
                    "dimensions": list(crop.size),
                    "format": "PNG",
                    "reference_scope": "PANEL",
                }
                result["files"].append(p_dest)
                result["panel_crop_note"] = note
        except Exception:
            panel_ref = None
    result["panel_reference"] = panel_ref
    result["acquired_at"] = _now()
    result["method"] = "REAL_HTTP_FROM_PAPER_FIGURE_PAGE"

    provenance = {
        "figure_page_url": figure_page,
        "original_figure_url": url,
        "original_figure": result["original_figure"],
        "panel_reference": panel_ref,
        "retrieved_at": result["acquired_at"],
    }
    os.makedirs(evidence_dir or ref_dir, exist_ok=True)
    with open(os.path.join(evidence_dir or ref_dir, "figure_ref_provenance.json"),
              "w", encoding="utf-8") as f:
        json.dump(provenance, f, ensure_ascii=False, indent=2)
    return result


def _panel_grid_from_html(html):
    """Best-effort detection of the panel grid from a figure page.

    Looks for figure panel navigation/captions listing panel ids and figure
    dimension hints. Returns {rows, cols, panel_bbox} with a guess; the crop
    helper falls back safely when the guess is unusable.
    """
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)
    grid = {"rows": 1, "cols": 1, "panel_bbox": {}}
    m = re.search(r"(\d+)[\s]*x[\s]*(\d+)", text[:4000], re.I)
    if m:
        grid["rows"] = int(m.group(2))
        grid["cols"] = int(m.group(1))
    return grid
