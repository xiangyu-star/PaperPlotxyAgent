"""Bounded, read-only previews of downloaded supplementary workbooks."""
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook


def workbook_preview(path: Path, member: str = "", sheet: str = "", start_row: int = 1,
                     start_column: int = 1) -> dict:
    """Show declared dimensions and source cells, never evaluate formulas or unpack a ZIP."""
    limit = 64 * 1024 * 1024
    if member:
        if path.suffix.lower() != ".zip" or not member.lower().endswith(".xlsx"):
            raise ValueError("Specify a ZIP and the exact .xlsx member.")
        with ZipFile(path) as bundle:
            matches = [item for item in bundle.infolist() if item.filename == member]
            if len(matches) != 1 or matches[0].file_size > limit:
                raise ValueError("Missing, ambiguous or oversized workbook member.")
            with bundle.open(matches[0]) as stream:
                data = stream.read(limit + 1)
    else:
        if path.suffix.lower() != ".xlsx" or path.stat().st_size > limit:
            raise ValueError("Expected a local .xlsx up to 64 MiB.")
        data = path.read_bytes()
    if len(data) > limit:
        raise ValueError("Workbook exceeds the preview limit.")
    with ZipFile(BytesIO(data)) as parts:
        if sum(info.file_size for info in parts.infolist()) > 256 * 1024 * 1024:
            raise ValueError("Uncompressed workbook exceeds preview limit.")
    if not 1 <= start_row <= 1048576 or not 1 <= start_column <= 16384:
        raise ValueError("Invalid worksheet start cell.")
    book = load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
    try:
        sheets = {s.title: s for s in book.worksheets}
        if sheet and sheet not in sheets:
            raise ValueError("Worksheet not found. Omit sheet to list names.")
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
        return {"ok": True, "member": member, "sheet_count": len(sheets), "names": list(sheets)[:200],
                "start_row": start_row, "start_column": start_column, "previews": preview,
                "note": "Partial samples only. Dimensions are workbook metadata. Formula strings are unevaluated."}
    finally:
        book.close()
