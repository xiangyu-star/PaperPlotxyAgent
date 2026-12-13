"""Expose only chapter structure from the operator-selected manual reference."""
import hashlib
from pathlib import Path, PurePosixPath
import zipfile

from bs4 import BeautifulSoup


def reference_outline(reference: str) -> dict:
    """No extraction, script execution, inputs, report prose or subject-specific subheadings."""
    if not reference or Path(reference).suffix.lower() != ".zip":
        return {}
    try:
        with zipfile.ZipFile(reference) as archive:
            files = [p for p in archive.infolist() if "__MACOSX" not in p.filename]
            style, = [p for p in files if PurePosixPath(p.filename).name == "report_style.css"]
            if style.file_size > 512_000:
                return {}
            root = PurePosixPath(style.filename).parent
            titles = {}
            nested = {}
            for lang in ("cn", "en"):
                page, = [p for p in files if p.filename.endswith(f"_{lang}.html")
                         and PurePosixPath(p.filename).parent == root]
                if page.file_size > 12_000_000:
                    return {}
                doc = BeautifulSoup(archive.read(page), "html.parser", from_encoding="utf-8")
                chapters = doc.select(".section.level1")
                if len(chapters) != 14 or any(ch.h1 is None for ch in chapters):
                    return {}
                titles[lang] = [" ".join(ch.h1.get_text(" ", strip=True).split())[:120] for ch in chapters]
                nested[lang] = [i for i, ch in enumerate(chapters, 1) if ch.select_one(".section.level2 > h2")]
                if lang == "cn":
                    blocks = [name for name in ("hero-note", "summary-grid", "figure-preview-panel")
                              if doc.select_one("." + name)]
            return {"chapter_titles": titles, "chapters_with_subsections": nested,
                    "layout_classes": blocks, "css_sha256": hashlib.sha256(archive.read(style)).hexdigest(),
                    "usage": "Reference structure only. Adapt language, actual inputs and parameter groups. "
                             "Follow current Skill rules for stacked preview and chapters 13–14. "
                             "Do not use inspect_workbook on the style archive."}
    except (ValueError, OSError, RuntimeError, zipfile.BadZipFile, EOFError):
        return {}
