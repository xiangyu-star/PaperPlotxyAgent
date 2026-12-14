"""Bounded, read-only previews of downloaded supplementary workbooks."""
from collections import Counter
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree

from openpyxl import load_workbook


def _missing_sheet(names, member, kind):
    """Return verified alternatives in the failed call. Never substitute another panel."""
    return {"ok": False, "format": kind, "member": member, "sheet_count": len(names),
            "names": list(names)[:200], "names_truncated": len(names) > 200, "previews": [],
            "error": "Worksheet not found. Use an exact name from this index. Do not guess aliases or "
                     "substitute an adjacent panel. If truncated, inspect the full index locally."}


def workbook_inventory(entries: list[str]) -> dict:
    """Index all direct files, even if the download receipt truncates its member list."""
    books = [s for s in entries if s.lower().endswith((".xls", ".xlsx"))
             and not Path(s).name.startswith(("._", "~$")) and "__MACOSX" not in Path(s).parts]
    suffixes = Counter(Path(s).suffix.lower()[:20] or "(none)" for s in entries)
    return {
        "workbook_count": len(books),
        "workbook_members": [name[:256] for name in books[:20]],
        "workbook_names_truncated": len(books) > 20 or any(len(n) > 256 for n in books),
        "file_types": dict(suffixes.most_common(12)),
        "workbook_hint": ("Select the exact Excel member for inspect_workbook."
                          if books else "No direct .xls/.xlsx candidates. Skip inspect_workbook for this ZIP. "
                          "This does not rule out data in other formats or sources."),
    }


def _legacy_preview(data, member, sheet, start_row, start_column):
    import xlrd
    book = xlrd.open_workbook(file_contents=data, on_demand=True, ragged_rows=True)
    try:
        names = book.sheet_names()
        if sheet and sheet not in names:
            return _missing_sheet(names, member, "xls")
        preview = []
        for name in ([sheet] if sheet else names[:6]):
            ws = book.sheet_by_name(name)
            sample = []
            for i in range(start_row - 1, min(ws.nrows, start_row + (7 if sheet else 2))):
                row = ws.row_values(i, start_column - 1, start_column + 11)
                sample.append([None if v == "" else str(v)[:80] for v in row])
            preview.append({"sheet": name, "declared_rows": ws.nrows, "declared_columns": ws.ncols,
                            "sample": sample})
            book.unload_sheet(name)
        return {"ok": True, "format": "xls", "member": member, "sheet_count": len(names),
                "names": names[:200], "start_row": start_row, "start_column": start_column,
                "previews": preview, "note": "BIFF samples use stored values. Formulas are not recalculated."}
    finally:
        book.release_resources()


def _large_workbook_index(parts, member, sheet):
    # Never decompress an oversized worksheet or its shared-string table.
    info = parts.getinfo("xl/workbook.xml")
    if info.file_size > 2 * 1024 * 1024:
        raise ValueError("Workbook index exceeds preview limit.")
    root = ElementTree.fromstring(parts.read(info))
    names = [s.get("name", "") for s in root.findall("./{*}sheets/{*}sheet")]
    if not names or (sheet and sheet not in names):
        return _missing_sheet(names, member, "xlsx")
    return {"ok": True, "format": "xlsx", "member": member, "sheet_count": len(names),
            "names": names[:200], "previews": [], "index_only": True,
            "note": "Expanded workbook exceeds 256 MiB. Sheet index only. Use a streaming script for cells."}


def workbook_preview(path: Path, member: str = "", sheet: str = "", start_row: int = 1,
                     start_column: int = 1) -> dict:
    """Show declared dimensions and source cells, never evaluate formulas or unpack a ZIP."""
    limit = 64 * 1024 * 1024
    if not member and path.suffix.lower() == ".zip":
        with ZipFile(path) as bundle:
            index = workbook_inventory([z.filename for z in bundle.infolist() if not z.is_dir()])
        return {"ok": True, "format": "zip", "index_only": True, "previews": [], **index}
    if member:
        if path.suffix.lower() != ".zip" or not member.lower().endswith((".xlsx", ".xls")):
            raise ValueError("Specify a ZIP and the exact .xls or .xlsx member.")
        with ZipFile(path) as bundle:
            matches = [item for item in bundle.infolist() if item.filename == member]
            if len(matches) != 1 or matches[0].file_size > limit:
                raise ValueError("Missing, ambiguous or oversized workbook member.")
            with bundle.open(matches[0]) as stream:
                data = stream.read(limit + 1)
    else:
        if path.suffix.lower() not in {".xlsx", ".xls"} or path.stat().st_size > limit:
            raise ValueError("Expected a local .xls or .xlsx up to 64 MiB.")
        data = path.read_bytes()
    if len(data) > limit:
        raise ValueError("Workbook exceeds the preview limit.")
    if not 1 <= start_row <= 1048576 or not 1 <= start_column <= 16384:
        raise ValueError("Invalid worksheet start cell.")
    # A legacy workbook can embed a ZIP theme. Check the outer container
    # before looking for OOXML members, regardless of the publisher's suffix.
    if data.startswith(bytes.fromhex("d0cf11e0a1b11ae1")):
        return _legacy_preview(data, member, sheet, start_row, start_column)
    if not data.startswith(b"PK\x03\x04"):
        raise ValueError("Expected an Excel binary or OOXML workbook.")
    with ZipFile(BytesIO(data)) as parts:
        if "xl/workbook.xml" not in parts.namelist():
            raise ValueError("No OOXML workbook index found.")
        if sum(info.file_size for info in parts.infolist()) > 256 * 1024 * 1024:
            return _large_workbook_index(parts, member, sheet)
    book = load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
    try:
        sheets = {s.title: s for s in book.worksheets}
        if sheet and sheet not in sheets:
            return _missing_sheet(sheets, member, "xlsx")
        names = [sheet] if sheet else list(sheets)[:6]
        preview = []
        for name in names:
            ws = sheets[name]
            rows = ws.iter_rows(min_row=start_row, min_col=start_column, values_only=True,
                                max_row=min(start_row + (7 if sheet else 2), 1048576),
                                max_col=min(start_column + 11, 16384))
            values = [[None if cell is None else str(cell)[:80] for cell in row] for row in rows]
            preview.append({"sheet": name, "declared_rows": ws.max_row,
                            "declared_columns": ws.max_column, "sample": values})
        return {"ok": True, "format": "xlsx", "member": member, "sheet_count": len(sheets), "names": list(sheets)[:200],
                "start_row": start_row, "start_column": start_column, "previews": preview,
                "note": "Partial samples only. Dimensions are workbook metadata. Formula strings are unevaluated."}
    finally:
        book.close()
