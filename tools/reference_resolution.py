"""Identify likely duplicates of a downloaded source illustration at different sizes."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import numpy as np
from PIL import Image


def resolution_choices(work: Path, downloads: dict[Path, str]) -> list[dict]:
    """Hints for the planner only. Never choose a publication version or rewrite the crop."""
    if len(downloads) < 2:
        return []
    root = work.resolve()
    candidates = []
    remaining = 64 << 20
    for path, digest in list(downloads.items())[:12]:
        try:
            if (not path.is_relative_to(root) or path.resolve(strict=True) != path or not path.is_file()
                    or path.suffix.lower() not in {".png", ".jpg", ".jpeg"}):
                continue
            size = path.stat().st_size
            if not 0 < size <= min(remaining, 24 << 20):
                continue
            remaining -= size
            if sha256(path.read_bytes()).hexdigest() != digest:
                continue
            with Image.open(path, formats=["PNG", "JPEG"]) as im:
                width, height = im.size
                if (width * height > 32_000_000 or min(width, height) < 160
                        or getattr(im, "n_frames", 1) != 1):
                    continue
                im.draft("RGB", (384, 384))
                small = im.convert("RGBA").resize((96, 96), Image.Resampling.BOX)
                bg = Image.new("RGB", small.size, "white")
                bg.paste(small, mask=small.getchannel("A"))
                signature = np.asarray(bg, dtype=np.float32).ravel()
                if float(signature.std()) >= 8:
                    candidates.append((width, height, path.relative_to(root).as_posix(), signature))
        except (OSError, ValueError, RuntimeError, Image.DecompressionBombError):
            continue
    result = []
    candidates.sort(key=lambda item: -item[0])
    for i, (w, h, name, large) in enumerate(candidates):
        for sw, sh, other, small in candidates[i + 1:]:
            if w < 1.5 * sw or abs(w * sh / (h * sw) - 1) > .015:
                continue
            if float(np.abs(large - small).mean()) > 5 or np.corrcoef(large, small)[0, 1] < .985:
                continue
            result.append({"larger": name, "larger_px": [w, h], "smaller": other, "smaller_px": [sw, sh]})
            break
        if len(result) == 3:
            break
    return result
