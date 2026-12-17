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
_KEY_NAME = re.compile(r"(?:(?:gene|protein|item|feature|entity|sample|subject|member|target|tracking|transcript)[._ -]?)?"
                       r"(?:id|identifier|symbol|name|key|label)|gene|feature|member|item", re.I)
_WORK_TABLES = re.compile(r"(?:stage|step|phase)[0-9]{1,2}|(?:(?:stage|step|phase)[0-9]+[-_])?"
                          r"(?:analysis|data|derived|prepared|preparation|processed|reconstructed|reconstruction|results|statistics|layers|"
                          r"tables|intermediate|inputs|normalized|rebuilt|recomputed|aggregated|fitted|summaries)"
                          r"(?:[-_](?:data|tables|inputs|layers|results))?", re.I)
_PANEL_TABLES = re.compile(r"(?:figure|fig|panel|part|plot|block|group|table|layer)[-_]?"
                           r"(?:[0-9]{1,5}[a-z]{0,3}|[a-z]{1,2}[0-9]{0,5})", re.I | re.ASCII)


_GTF_ATTRIBUTE = re.compile(r'(?:^|;)\s*(gene_id|gene_name|gene_symbol|transcript_id)\s+"([^"]{1,300})"')


def _feature_profile(path: Path) -> dict:
    """Summarise complete records from a bounded prefix, without returning identifiers."""
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
            return {}
        opener = gzip.open if path.suffix.lower() == ".gz" else open
        with opener(path, "rb") as stream:
            prefix = stream.read(256 << 10)
        lines = prefix.split(b"\n")[:-1]
        rows, paired, different, names = 0, 0, 0, Counter()
        for raw in lines:
            if not raw or raw.startswith(b"#"):
                continue
            cols = raw.decode("utf-8").split("\t")
            if len(cols) != 9 or not cols[3].isdigit() or not cols[4].isdigit():
                return {}
            fields = dict(_GTF_ATTRIBUTE.findall(cols[-1]))
            names.update(fields.keys())
            rows += 1
            identifier = fields.get("gene_id")
            label = fields.get("gene_name") or fields.get("gene_symbol")
            if identifier and label:
                paired += 1
                different += int(identifier != label)
            if rows >= 512:
                break
        if not rows or not names:
            return {}
        return {"annotation_sample": {
            "format": "GTF", "prefix_rows": rows, "attribute_rows": dict(names),
            "id_name_pairs": paired, "distinct_id_and_name": different,
            "note": "Sample only. Verify the actual ID and name fields and the full join coverage. "
                    "A filename or a name field that repeats the ID does not confirm a mapping."}}
    except (OSError, ValueError, EOFError, zlib.error):
        return {}


def first_column_profile(path: Path) -> dict:
    """Do not extrapolate the first screen of an ordered file to its full identifier space."""
    name = path.name.lower().removesuffix(".gz")
    if name.endswith(".gtf"):
        return _feature_profile(path)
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
        last = None
        adjacent = 0
        counter = bool(_KEY_NAME.fullmatch(header[0].strip()))
        for row in reader:
            if not row:
                continue
            n += 1
            if n > _MAX_ROWS or len(row) != len(header):
                return {}
            value = row[0].strip()
            if len(value) > 300:
                return {}
            if counter:
                if not re.fullmatch(r"0|[1-9][0-9]{0,8}", value):
                    counter = False
                else:
                    index = int(value)
                    counter = index in (0, 1) if last is None else index > last
                    adjacent += int(last is not None and index == last + 1)
                    last = index
            if not value:
                classes["blank"] += 1
                continue
            kind = "numeric" if _NUMERIC.fullmatch(value) else "text"
            classes[kind] += 1
            if len(initial) < 10:
                initial.append(kind)
            unique.add(value)
        if n < 12:
            return {}
        profile = {
            "rows_after_header": n, "numeric_like": classes["numeric"], "text_like": classes["text"],
            "blank": classes["blank"], "distinct_nonblank": len(unique),
            "numeric_like_in_first_ten_nonblank": initial.count("numeric"),
        }
        notes = []
        if classes["numeric"] and classes["text"]:
            notes.append("Mixed formats in column 1. A head sample may give the wrong ID type. Read keys as "
                         "strings, check the middle and end, and compare direct matches before applying any ID map. "
                         "Verify duplicates, spreadsheet conversions and failed joins separately.")
        if not header[0].strip() and classes["text"] and len(unique) >= .8*n:
            profile["blank_first_header"] = True
            notes.append("The header has an empty first cell, but data rows contain a populated field there. "
                         "Check the first physical column against the intended keys. R rownames and a pandas "
                         "RangeIndex may just be automatic row numbers. Compare before and after reading.")
        # A numeric column alone is uninformative. Require a key-like header,
        # a near-complete ascending counter and enough consecutive increments.
        if counter and n >= 64 and last <= 1.35*n and adjacent >= .85*(n-1):
            profile.update(resembles_row_index=True, unit_increments=adjacent)
            notes.append("A named key column resembles an automatic row index. Verify that the imported keys "
                         "come from the source field, including any unnamed first field. Check the actual "
                         "mapping and join coverage per input before deriving statistics or drawing.")
        if not notes:
            return {}
        profile["note"] = " ".join(notes) + " Formats alone cannot identify a namespace. No values were changed."
        return {"first_column_profile": profile}
    except (csv.Error, OSError, UnicodeError, EOFError, zlib.error, ValueError, OverflowError):
        return {}


def table_stamps(work: Path, *, panel_folders=False) -> dict:
    """Track only direct work tables and shallow prepared data in this job."""
    stamps = {}
    try:
        if work.name != "_work" or work.resolve() != work or not work.is_dir():
            return stamps
        folders = [work, work.parent / "package" / "example_input"]
        checked = 0
        for folder in folders:
            if not folder.is_dir() or folder.resolve() != folder:
                continue
            for p in folder.iterdir():
                checked += 1
                if checked > 512:
                    return stamps
                if folder == work and len(folders) < 22 and _WORK_TABLES.fullmatch(p.name):
                    folders.append(p)
                    continue
                if (panel_folders and folder.parent == work and len(folders) < 22
                        and _PANEL_TABLES.fullmatch(p.name)):
                    folders.append(p)
                    continue
                if (p.suffix.lower() not in {".csv", ".tsv", ".tab", ".txt"} or p.resolve() != p
                        or not p.is_file() or len(p.name) > 160):
                    continue
                stat = p.stat()
                if stat.st_nlink == 1 and 0 < stat.st_size <= _MAX_BYTES:
                    stamps[p] = stat.st_size, stat.st_mtime_ns
    except (OSError, RuntimeError, ValueError):
        pass
    return stamps


def changed_key_profiles(work: Path, before: dict) -> list:
    """Flag misleading ID prefixes or possible row indices. Never disclose values."""
    remaining = _MAX_BYTES
    findings = []
    after = table_stamps(work)
    changed = [p for p in after if before.get(p) != after[p]]
    for path in sorted(changed, key=lambda p: after[p][1], reverse=True)[:16]:
        if after[path][0] > remaining or len(findings) >= 4:
            continue
        remaining -= after[path][0]
        try:
            # Most updates are ordinary numeric, text or multi-column exports.
            # Sample the header and first record before parsing the whole file.
            with path.open(encoding="utf-8-sig", newline="") as stream:
                head = stream.read(8192)
            reader = csv.reader(io.StringIO(head), delimiter="\t" if "\t" in head.split("\n", 1)[0] else ",")
            header, first = next(reader, []), next(reader, [])
            if (not header or not _KEY_NAME.fullmatch(header[0].strip())
                    or not first or not _NUMERIC.fullmatch(first[0].strip())):
                continue
            # The first screen can look entirely numeric in a table of
            # mostly text identifiers. Do not guess their namespace.
            if first[0].strip() not in {"0", "1"}:
                prefix = (next(reader, []) for _ in range(9))
                if not all(row and _NUMERIC.fullmatch(row[0].strip()) for row in prefix):
                    continue
            data = first_column_profile(path).get("first_column_profile", {})
            misleading = (data.get("numeric_like_in_first_ten_nonblank") == 10
                          and data.get("text_like", 0) >= max(50, .8 * data.get("rows_after_header", 0)))
            if data.get("resembles_row_index") or misleading:
                findings.append({"table": path.relative_to(work.parent).as_posix(), **data})
        except (csv.Error, UnicodeError, OSError, ValueError):
            continue
    return findings
