"""Check the first field across a bounded delimited table, without returning values."""
from __future__ import annotations

from collections import Counter
import csv
import gzip
import io
import re
from pathlib import Path
import zlib


_MAX_BYTES = 24 << 20
_MAX_ROWS = 100_000
_NUMERIC = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", re.ASCII)


def first_column_profile(path: Path) -> dict:
    """Do not extrapolate the first screen of an ordered file to its full identifier space."""
    name = path.name.lower().removesuffix(".gz")
    if not name.endswith((".csv", ".tsv", ".txt", ".tab")):
        return {}
    try:
        if (path.is_symlink() or not path.is_file() or path.stat().st_size > _MAX_BYTES
                or path.stat().st_nlink != 1):
            return {}
        opener = gzip.open if path.suffix.lower() == ".gz" else open
        with opener(path, "rb") as raw:
            data = raw.read(_MAX_BYTES + 1)
        if len(data) > _MAX_BYTES or b"\0" in data:
            return {}
        text = data.decode("utf-8-sig")
        first = text.split("\n", 1)[0]
        delimiter = "\t" if "\t" in first else ","
        if delimiter not in first or (delimiter == "," and not name.endswith(".csv")):
            return {}
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        header = next(reader, [])
        if not 2 <= len(header) <= 4096:
            return {}
        classes, initial, unique = Counter(), [], set()
        n = 0
        for row in reader:
            if not row:
                continue
            n += 1
            if n > _MAX_ROWS or len(row) != len(header):
                return {}
            value = row[0].strip()
            if len(value) > 300:
                return {}
            if not value:
                classes["blank"] += 1
                continue
            kind = "numeric" if _NUMERIC.fullmatch(value) else "text"
            classes[kind] += 1
            if len(initial) < 10:
                initial.append(kind)
            unique.add(value)
        # Warn only on mixed representations. A purely numeric first column
        # may be a measurement rather than a key. No automatic conversion.
        if n < 12 or not classes["numeric"] or not classes["text"]:
            return {}
        return {"first_column_profile": {
            "rows_after_header": n, "numeric_like": classes["numeric"], "text_like": classes["text"],
            "blank": classes["blank"], "distinct_nonblank": len(unique),
            "numeric_like_in_first_ten_nonblank": initial.count("numeric"),
            "note": ("Mixed formats in column 1. A head sample may give the wrong ID type. Read keys as strings, "
                     "check the middle and end, and compare direct matches before applying any ID map. "
                     "Verify duplicates, spreadsheet conversions and failed joins separately. "
                     "Formats alone cannot identify a namespace. No values were changed.")}}
    except (csv.Error, OSError, UnicodeError, EOFError, zlib.error, ValueError, OverflowError):
        return {}
