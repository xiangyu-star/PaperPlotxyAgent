"""A bounded lead for missing-input decisions, never an automatic data substitution."""
from __future__ import annotations

from collections import Counter
import csv
import gzip
from hashlib import sha256
import io
import math
from pathlib import Path
import re
import zlib


_LIMIT = 16 << 20
_KEY = re.compile(r"(?:sample|specimen|subject|participant|library|run)(?:[ ._-]?(?:id|key|name|accession))?", re.I)
_SUFFIX = (".txt", ".tab", ".tsv", ".csv", ".soft")


def register_table(receipts: dict, result: dict):
    """Keep only successful download identities, not file text, URLs or query strings."""
    path, digest, size = (result.get(k) for k in ("file_path", "sha256", "size_bytes"))
    if (result.get("ok") is not True or not isinstance(path, str) or len(path) > 1024
            or not Path(path).is_absolute() or not path.lower().removesuffix(".gz").endswith(_SUFFIX)):
        return
    receipts.pop(path, None)
    if (len(receipts) < 32 and type(size) is int and 0 < size <= _LIMIT
            and isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest)):
        receipts[path] = (digest, size)


def _read(work, path, receipt, remaining):
    if (not path.is_relative_to(work) or path.resolve(strict=True) != path or not path.is_file()
            or path.stat().st_nlink != 1 or path.stat().st_size != receipt[1] or receipt[1] > remaining):
        return b""
    with path.open("rb") as f:
        raw = f.read(min(_LIMIT, remaining) + 1)
    if len(raw) != receipt[1] or sha256(raw).hexdigest() != receipt[0]:
        return b""
    if path.suffix.lower() == ".gz":
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as f:
            raw = f.read(min(_LIMIT, remaining) + 1)
    return raw


def _profile(text, filename):
    """Recognise a rectangular measurement matrix or an explicit sample index."""
    if filename.endswith(".soft"):
        # The sample title may start with a distinct library identifier.
        titles = [line.partition("=")[2].strip() for line in text.splitlines()
                  if line.startswith("!Sample_title =")]
        if 4 <= len(titles) <= 5000 and all(titles):
            return None, [Counter(titles), Counter(v.split()[0] for v in titles)]
        return None, []
    sep = "," if filename.endswith(".csv") else "\t"
    rows = csv.reader(io.StringIO(text, newline=""), delimiter=sep, strict=True)
    header = [v.strip() for v in next(rows, [])]
    if not 2 <= len(header) <= 513:
        return None, []
    keys = [i for i, item in enumerate(header) if _KEY.fullmatch(item)][:3]
    indices = [Counter() for _ in keys]
    labels = header[1:]
    numeric = (4 <= len(labels) == len(set(labels))
               and all(1 <= len(s) <= 128 and any(c.isalpha() for c in s) for s in labels))
    if not keys and not numeric:
        return None, []
    count = 0
    for row in rows:
        if not row:
            continue
        count += 1
        if count > 100000 or len(row) != len(header):
            return None, []
        if count <= 5000:
            for i, j in enumerate(keys):
                indices[i][row[j].strip()] += 1
        if numeric:
            try:
                numeric = bool(row[0].strip()) and all(math.isfinite(float(s)) for s in row[1:])
            except (OverflowError, ValueError):
                numeric = False
        if not numeric and (not keys or count > 5000):
            return None, []
    return ((labels, count) if numeric and count >= 12 else None,
            indices if 4 <= count <= 5000 else [])


def paired_samples(work: Path, receipts: dict) -> list:
    """Match all column keys to unique index entries. Return counts and paths only."""
    if len(receipts) < 2 or work.name != "_work":
        return []
    matrices, indices = [], []
    remaining = 3 * _LIMIT
    for name, receipt in sorted(receipts.items(), key=lambda x: x[1][1])[:32]:
        if remaining <= 0:
            break
        try:
            path = Path(name)
            data = _read(work, path, receipt, remaining)
            remaining -= len(data)
            if not data or len(data) > _LIMIT or remaining < 0 or b"\0" in data:
                continue
            matrix, indices_here = _profile(data.decode("utf-8-sig"), path.name.lower().removesuffix(".gz"))
            rel = path.relative_to(work).as_posix()
            if matrix:
                matrices.append((rel, *matrix))
            if indices_here:
                indices.append((rel, indices_here))
        except (csv.Error, EOFError, OSError, RuntimeError, UnicodeError, ValueError, zlib.error):
            continue
    leads = []
    for matrix, labels, rows in matrices:
        for index, candidates in indices:
            if (index != matrix and any(all(c[name] == 1 for name in labels) for c in candidates)):
                leads.append({"matrix": matrix, "sample_index": index, "numeric_rows": rows,
                              "matched_columns": len(labels)})
                break
        if len(leads) == 3:
            break
    return leads
