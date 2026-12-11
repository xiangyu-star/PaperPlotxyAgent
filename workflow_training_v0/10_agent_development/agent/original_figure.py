"""Original figure input validation.

original_figure_path must be a real existing file. Placeholder strings like
"<...相关性图.png>" or "<your original figure local path>" must return
MISSING_REQUIRED_USER_INPUT immediately. Records exists/readable/dimensions/
hash and reference_scope (FULL_FIGURE vs PANEL) without guessing.
"""

import hashlib
import os
import re

_PLACEHOLDER_RE = re.compile(r"[<>]|your|本地|原图|placeholder|\.\.\.|<|>", re.I)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _looks_like_placeholder(value):
    if not value:
        return True
    stripped = value.strip()
    if stripped.startswith("<") or stripped.endswith(">"):
        return True
    if "<" in stripped or ">" in stripped:
        return True
    if stripped in ("<你的原图本地路径>", "N/A", "none", "None", ""):
        return True
    return False


def validate_original_figure(path):
    """Returns {status, ...}. status in VALID / MISSING_REQUIRED_USER_INPUT /
    NOT_FOUND / NOT_READABLE / INVALID_IMAGE."""
    if _looks_like_placeholder(path):
        return {"status": "MISSING_REQUIRED_USER_INPUT",
                "reason": "original_figure_path is a placeholder, not a real file path"}
    if not path or not isinstance(path, str):
        return {"status": "MISSING_REQUIRED_USER_INPUT",
                "reason": "original_figure_path missing"}
    if not os.path.exists(path):
        return {"status": "NOT_FOUND", "reason": "file does not exist", "path": path}
    if not os.path.isfile(path):
        return {"status": "NOT_FOUND", "reason": "path is not a file", "path": path}
    if not os.access(path, os.R_OK):
        return {"status": "NOT_READABLE", "reason": "file not readable", "path": path}
    size = os.path.getsize(path)
    if size == 0:
        return {"status": "INVALID_IMAGE", "reason": "file is empty", "path": path}
    dims = None
    fmt = ""
    try:
        from PIL import Image
        with Image.open(path) as im:
            dims = im.size
            fmt = im.format or ""
    except Exception:
        try:
            with open(path, "rb") as f:
                magic = f.read(8)
            if magic[:4] == b"\x89PNG":
                dims = None
                fmt = "PNG"
            elif magic[:4] == b"\xff\xd8\xff":
                dims = None
                fmt = "JPEG"
        except Exception:
            pass
    if dims is None and fmt not in ("PDF", "SVG"):
        # non-raster: still accept if a real binary file with a known figure ext
        ext = os.path.splitext(path)[1].lower()
        if ext not in (".png", ".jpg", ".jpeg", ".webp", ".pdf", ".svg", ".tiff", ".bmp"):
            return {"status": "INVALID_IMAGE",
                    "reason": "not a recognized figure image format", "path": path}
    return {
        "status": "VALID",
        "path": path,
        "size_bytes": size,
        "sha256": _sha256(path),
        "dimensions": dims,
        "format": fmt,
        "reference_scope": "PANEL" if _looks_like_panel(path) else "FULL_FIGURE",
    }


def _looks_like_panel(path):
    base = os.path.basename(path).lower()
    return bool(re.search(r"(panel|_c\.|_e\.|fig\d[a-z]|figure\d[a-z])", base))
