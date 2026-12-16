"""Expose only chapter structure from the operator-selected manual reference."""
import hashlib
import json
import re
from pathlib import Path, PurePosixPath
import zipfile

from bs4 import BeautifulSoup


def report_title_issue(title: str) -> str:
    """Use the same title content rule as the standalone offline Skill audit."""
    rule = (Path(__file__).resolve().parents[1] / ".agents/skills/paper-figure-reproduction-backend"
            / "assets/protected-template/report-title.json")
    if not rule.is_file():
        return ""  # An external skill may still check it at release.
    policy = json.loads(rule.read_bytes())
    return policy["message"] if re.search(policy["reject"], title, re.I) else ""


def compact_names(family: str) -> tuple[str, str]:
    """Keep the public chart name separate from an internal renderer description."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}", family):
        return family, family  # let the scaffold reject invalid path components
    words = re.split(r"[_-]+", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", family).lower())
    tokens = set(words)
    if (tokens & {"circos", "circlize", "chord", "chords", "chorddiagram"}
            and tokens <= {"circos", "circlize", "chord", "chords", "chorddiagram", "diagram", "plot",
                           "direction", "directional", "signed", "membership", "overlap", "overlapping",
                           "bidirectional", "two", "sided", "set", "sets", "circular", "gene", "genes",
                           "differential", "expression", "deg", "degs", "multi", "track", "tracks"}):
        return "circos", "Circos"
    capitals = {"go", "gsea", "wnt", "pca", "rna", "dna", "umap", "kegg", "fdr", "atac", "snp"}
    return "_".join(words), "".join(s.upper() if s in capitals else s.capitalize() for s in words)


def parameter_table_issues(section, contract: Path, locale: str) -> list[str]:
    """Check the switcher's structured rows together before the interactive browser audit."""
    tables = section.select("pre[data-parameter-rows]")
    if not tables:
        return []  # Other renderers may construct the table at browser runtime.
    try:
        spec = json.loads(contract.read_bytes())["parameters"]
        expected = {item["name"]: item for item in spec}
        rows = [row for table in tables for row in json.loads(table["data-parameter-rows"])]
        if not all(isinstance(row, list) and len(row) == 3 and all(isinstance(v, str) for v in row)
                   for row in rows):
            return ["Use three strings per data-parameter-rows entry: name, displayed default, meaning."]
    except (ValueError, OSError, KeyError, TypeError, RecursionError):
        return ["Cannot read the chapter 6 row JSON or backend_contract.json."]
    seen, wrong_keys, defaults, meanings = set(), set(), set(), set()
    field = "meaning_cn" if locale == "cn" else "meaning"
    for key, value, meaning in rows:
        if key in seen or key not in expected:
            wrong_keys.add(key)
            continue
        seen.add(key)
        item = expected[key]
        default = item.get("default")
        try:
            if isinstance(default, bool):
                matches = value == str(default).upper()
            elif isinstance(default, str):
                matches = value == (default or '""')
            elif isinstance(default, (int, float)):
                matches = float(value) == default
            else:
                matches = json.loads(value) == default
        except (ValueError, OverflowError, RecursionError):
            matches = False
        if not matches:
            defaults.add(key)
        if not meaning or meaning != item.get(field):
            meanings.add(key)
    findings = [("missing", expected.keys() - seen), ("duplicate/unknown", wrong_keys),
                ('wrong defaults (empty string displays as "", preserve line breaks)', defaults),
                (f"wrong {field}", meanings)]
    return [f"Chapter 6 {label}: " + ", ".join(sorted(keys)[:8]) for label, keys in findings if keys]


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
                    "manual_roles": {"show_example_and_output": [3, 4, 5, 8, 9, 11, 13],
                                     "hide_table_construction": [2, 6, "7.1", "7.2", 14],
                                     "8": "Output listing followed by a frameless reproduction above the reference.",
                                     "13": "One integration table, a short contract read and its output.",
                                     "14": "Only one computed results table. No introduction, QA log or code."},
                    "usage": "Match chapters_with_subsections exactly. Keep other headings inline. "
                             "Put the preview title in .figure-preview-inline > .figure-preview-header > h2, "
                             "outside numbered subsections. Adapt language, actual inputs and parameter groups. "
                             "Follow current Skill rules for stacked preview and chapters 13–14. "
                             "Do not use inspect_workbook on the style archive."}
    except (ValueError, OSError, RuntimeError, zipfile.BadZipFile, EOFError):
        return {}
