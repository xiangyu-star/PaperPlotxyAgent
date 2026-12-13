"""Bounded, line-oriented search of article XML and data catalogues."""
from __future__ import annotations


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
