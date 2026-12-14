"""Bounded, data-only comparison of a public download and an active routine input."""
from collections import Counter, defaultdict
import csv
import gzip
import hashlib
import io
from pathlib import Path
import re
import zlib


_LIMIT = 4 << 20
_FIELDS = {"source", "input", "key", "columns", "order", "rank"}
_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,12})?")
_PRIVATE = re.compile(
    r"patient|person|donor|subject|participant|sample|barcode|accession|identif|name|address|phone|"
    r"mail|birth|date|location|postal|surname|medicalrecord|gender|ethnic|diagnos|comment|note|"
    r"(?:^|[_.-])(?:id|index|key|code|age|sex|race|dob|mrn|zip|ssn)(?:$|[_.-])", re.I)
_SCOPE = ("Full tables match in stored order after UTF-8 BOM and empty/NA normalization. "
          "Rank uses distinct numeric keys, not verified plot order. "
          "Check row mapping and layer logic independently. No release authorization.")


def _file(root, name, downloads=None):
    if (not isinstance(name, str) or not 1 <= len(name) <= 240 or "\\" in name or ":" in name
            or any(part in ("", ".", "..") for part in name.split("/"))
            or not name.lower().endswith((".csv", ".tsv", ".csv.gz", ".tsv.gz"))):
        raise ValueError
    path = root / name
    if (path.resolve(strict=True) != path or not path.is_file()
            or path.stat().st_nlink != 1 or path.stat().st_size > _LIMIT):
        raise ValueError
    with path.open("rb") as stream:
        data = stream.read(_LIMIT + 1)
    digest = hashlib.sha256(data).hexdigest()
    if len(data) > _LIMIT or (downloads is not None and downloads.get(path) != digest):
        raise ValueError
    fmt = name.lower()
    if fmt.endswith(".gz"):
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
            data = stream.read(_LIMIT + 1)
        fmt = fmt[:-3]
    if len(data) > _LIMIT or b"\0" in data:
        raise ValueError
    text = data.decode("utf-8-sig")
    if any(len(line) > 32768 for line in io.StringIO(text, newline="")):
        raise ValueError
    return digest, csv.reader(io.StringIO(text, newline=""), delimiter="\t" if fmt.endswith(".tsv") else ",",
                              strict=True)


def _cell(value):
    if value in ("", "NA"):
        return None
    if _NUMBER.fullmatch(value):
        return float(value) if "." in value else int(value)
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_+.-]{0,15}", value):
        raise ValueError
    return value


def build_witness(case: Path, query: dict, downloads: dict) -> dict:
    """No planner prose, paths, key values, unselected columns or arbitrary error messages."""
    if not isinstance(query, dict) or set(query) != _FIELDS or not isinstance(downloads, dict):
        return {"ok": False, "error": "invalid_query"}
    cols, key, order, rank = (query[k] for k in ("columns", "key", "order", "rank"))
    if (type(rank) is not int or rank < 1 or order not in ("asc", "desc") or not isinstance(key, str)
            or not isinstance(cols, list) or not 1 <= len(cols) <= 4
            or any(not isinstance(c, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,39}", c)
                   or _PRIVATE.search(c) for c in cols)
            or len({c.casefold() for c in [key, *cols]}) != len(cols) + 1):
        return {"ok": False, "error": "invalid_query"}
    try:
        root = Path(case).absolute()
        src_hash, src = _file(root / "_work", query["source"], downloads)
        in_hash, rows = _file(root / "package/example_input", query["input"])
        header = next(src)
        if (not 2 <= len(header) <= 64 or not all(header) or len(set(header)) != len(header)
                or header != next(rows)):
            raise ValueError
        ki, *ci = [header.index(c) for c in [key, *cols]]
        groups = defaultdict(Counter)
        categories = [defaultdict(set) for c in cols]
        seen = [False] * len(cols)
        total = 0
        for total, row in enumerate(src, 1):
            if total > 25000 or total * len(header) > 300000 or len(row) != len(header):
                raise ValueError
            if [None if s in ("", "NA") else s for s in row] != [
                    None if s in ("", "NA") else s for s in next(rows)]:
                return {"ok": False, "error": "table_mismatch"}
            if not re.fullmatch(r"-?(?:0|[1-9][0-9]{0,17})", row[ki]) or row[ki] == "-0":
                raise ValueError
            ident = int(row[ki])
            values = tuple(_cell(row[j]) for j in ci)
            for i, val in enumerate(values):
                seen[i] |= val is not None and val != ident
                if isinstance(val, str):
                    categories[i][val].add(ident)
                    if len(categories[i]) > 16:
                        raise ValueError
            groups[ident][values] += 1
        if next(rows, None) is not None or len(groups) < max(2, rank) or not all(seen):
            raise ValueError
        selected = groups[sorted(groups, reverse=order == "desc")[rank - 1]]
        if len(selected) > 12 or any(len(ids) < 2 for d in categories for ids in d.values()):
            raise ValueError
        return {"ok": True, "source_sha256": src_hash, "input_sha256": in_hash, "rows": total,
                "groups": len(groups), "order": order, "rank": rank, "columns": cols,
                "counts": [{"values": list(v), "count": n} for v, n in selected.items()], "scope": _SCOPE}
    except (OSError, RuntimeError, StopIteration, ValueError, EOFError, csv.Error, zlib.error):
        return {"ok": False, "error": "unverified_or_unsupported_table"}


def current_witness(case: Path, record: dict) -> bool:
    """Invalidate a verdict if either of the two compared tables has changed."""
    if not isinstance(record, dict) or record.get("ok") is not True:
        return False
    try:
        for base, role in (("_work", "source"), ("package/example_input", "input")):
            digest, _ = _file(Path(case).absolute() / base, record.get(role + "_file"))
            if digest != record.get(role + "_sha256"):
                return False
    except (OSError, RuntimeError, ValueError, EOFError, csv.Error, zlib.error):
        return False
    return True
