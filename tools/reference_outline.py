"""Expose only chapter structure from the operator-selected manual reference."""
import hashlib
import re
from pathlib import Path, PurePosixPath
import zipfile

from bs4 import BeautifulSoup


def outline_issues(sections, outline: dict, locale: str, python: bool) -> list[str]:
    """Compare chapter names and nesting, without comparing example-specific prose."""
    titles = outline.get("chapter_titles", {}).get(locale, [])
    if not titles:
        return []
    if len(titles) != len(sections):
        return [f"Expected {len(titles)} chapter sections, found {len(sections)}."]
    issues = []
    for i, (section, title) in enumerate(zip(sections, titles), 1):
        if python:
            title = title.replace("Rmd", "Notebook").replace("main.R", "main.py").replace("plot.R", "plot.py")
        actual = " ".join(section.h1.get_text(" ", strip=True).split()) if section.h1 else ""
        if re.sub(r"^\d+\s*", "", actual) != re.sub(r"^\d+\s*", "", title):
            issues.append(f"Chapter {i} expected {title!r}.")
    expected = outline["chapters_with_subsections"][locale]
    nested = [i for i, ch in enumerate(sections, 1) if ch.select_one(".section.level2 > h2")]
    if nested != expected:
        issues.append(f"Numbered ## sections only in chapters {expected}, found {nested}. Keep other text inline.")
    return issues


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
                    "usage": "Match chapters_with_subsections exactly. Keep other headings inline. "
                             "Put the preview title in .figure-preview-inline > .figure-preview-header > h2, "
                             "outside numbered subsections. Adapt language, actual inputs and parameter groups. "
                             "Follow current Skill rules for stacked preview and chapters 13–14. "
                             "Do not use inspect_workbook on the style archive."}
    except (ValueError, OSError, RuntimeError, zipfile.BadZipFile, EOFError):
        return {}
