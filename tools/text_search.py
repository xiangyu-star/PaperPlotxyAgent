"""Bounded, line-oriented search of article XML and data catalogues."""
from __future__ import annotations

import hashlib
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit


def repeated_catalogue(url: str, current: Path) -> Path | None:
    """Compare only interrupted, non-resumable HTML in the same job directory."""
    try:
        parts = urlsplit(url)
        if not any(k.lower() in {"search", "q", "query", "keyword", "keywords"} and v
                   for k, v in parse_qsl(parts.query, max_num_fields=100)):
            return None
        original = parts._replace(query="", fragment="").geturl()
        slug = hashlib.sha256(original.encode()).hexdigest()[:16]
        limit = 1024 * 1024
        for old in current.parent.glob(f".*.{slug}.part"):
            validator = old.with_suffix(".validator")
            if (old == current or not old.name.lower().endswith((f".htm.{slug}.part", f".html.{slug}.part"))
                    or old.is_symlink() or not old.is_file() or old.stat().st_size < 2 * limit
                    or validator.is_symlink() or not validator.is_file() or validator.stat().st_size):
                continue
            with old.open("rb") as before, current.open("rb") as after:
                if before.read(limit) == after.read(limit):
                    return old
    except (OSError, ValueError):
        pass  # Optional hint. A missing previous transfer must not affect a new one.
    return None


def text_hits(stream, pattern, scope, *, chunk_size=262144, overlap=4096):
    """Yield one-based Unicode coordinates, keeping context across read boundaries."""
    line_no, offset, start, shown_until, tail = 1, 0, 0, -1, ""
    while True:
        piece = stream.readline(chunk_size)
        if not piece and not tail:
            break
        final = piece.endswith("\n") or len(piece) < chunk_size
        line = tail + piece.removesuffix("\n")
        # Defer matches near an artificial end, including $ and word
        # boundaries. Retain left context for ^ and lookbehind as well.
        end = len(line) + 1 if final else len(line) - overlap
        if not final:
            scope["long_line_note"] = (
                f"Long lines searched in overlapping windows. Regex matches needing more than "
                f"{overlap} characters across a window boundary may be incomplete.")
        for match in pattern.finditer(line, start):
            if match.start() >= end:
                break
            if offset + match.start() < shown_until:
                continue
            left = max(0, min(match.start() - 90, len(line) - 260))
            shown_until = offset + left + 260
            yield {"line": line_no, "column": offset + match.start() + 1,
                   "text": line[left:left + 260]}
        if final:
            line_no += 1
            offset, start, shown_until, tail = 0, 0, -1, ""
        else:
            tail = line[-2 * overlap:]
            offset += len(line) - len(tail)
            start = overlap
