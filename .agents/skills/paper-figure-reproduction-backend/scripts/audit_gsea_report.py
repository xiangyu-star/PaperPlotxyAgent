"""Audit a compact bilingual figure package against the designated GSEA report.

Usage: python audit_gsea_report.py PACKAGE_DIRECTORY [REFERENCE_ZIP] [--browser PATH]
Requires beautifulsoup4 and playwright with Chromium or an installed Chrome.
"""
import argparse
import json
import re
import shutil
from pathlib import Path
from zipfile import ZipFile

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright


def require(condition, message):
    if not condition:
        raise ValueError(message)


def chapter_titles(document):
    return [" ".join(re.sub(r"^\d+\s*", "", s.h1.get_text(" ", strip=True)).split())
            for s in document.select(".section.level1")]


def baseline(reference=None):
    # Repository and installed skill can run without a user's example ZIP.
    if reference is None:
        from new_case import CHAPTERS
        css = Path(__file__).resolve().parents[1] / "assets/protected-template/report_style.css"
        return css.read_text("utf-8-sig"), {k: list(v) for k, v in CHAPTERS.items()}
    with ZipFile(reference) as archive:
        styles = [n for n in archive.namelist() if Path(n).name == "report_style.css" and "__MACOSX" not in n]
        require(len(styles) == 1, "Expected one reference stylesheet")
        titles = {}
        for locale in ("cn", "en"):
            ref_name, = [n for n in archive.namelist()
                         if Path(n).parent == Path(styles[0]).parent and n.endswith("_" + locale + ".html")]
            titles[locale] = chapter_titles(BeautifulSoup(archive.read(ref_name), "html.parser"))
        return archive.read(styles[0]).decode("utf-8-sig").replace("\r\n", "\n"), titles


def reference_subsections(reference):
    """Match which chapters are nested, without importing subject-specific headings."""
    if not reference:
        return {}
    result = {}
    with ZipFile(reference) as archive:
        style, = [n for n in archive.namelist() if Path(n).name == "report_style.css" and "__MACOSX" not in n]
        for locale in ("cn", "en"):
            report, = [n for n in archive.namelist()
                       if Path(n).parent == Path(style).parent and n.endswith("_" + locale + ".html")]
            doc = BeautifulSoup(archive.read(report), "html.parser")
            result[locale] = [i for i, chapter in enumerate(doc.select(".section.level1"), 1)
                              if chapter.select_one(".section.level2 > h2")]
    return result


def check_subsections(sections, expected, locale):
    if expected is None:
        return
    missing = []
    empty = []
    extra = [i for i, section in enumerate(sections, 1)
             if i not in expected and section.select_one(".section.level2 > h2")]
    for number in expected:
        nested = sections[number-1].select(".section.level2")
        if not nested:
            missing.append(number)
        for subsection in nested:
            heading = subsection.find("h2", recursive=False)
            if not heading or not heading.get_text(strip=True) or not any(
                child is not heading and (getattr(child, "name", None) in {"img", "figure"}
                                           or child.get_text(strip=True))
                for child in subsection.find_all(recursive=False)
            ):
                empty.append(number)
                break
    require(not missing and not empty and not extra, f"{locale}: match the reference's numbered ## sections. "
            f"Missing in chapters {missing}, empty in chapters {empty}, extra in chapters {extra}. "
            "Keep additional prose inline. Use .figure-preview-header inside .figure-preview-inline for the preview.")


def audit(package, reference=None, browser_path=None):
    contract = json.loads((package / "backend_contract.json").read_bytes())
    expected = {row["name"]: row for row in contract["parameters"]}
    require(len(expected) == len(contract["parameters"]), "Duplicate contract parameter")
    required_css, chapters_by_locale = baseline(reference)
    nested_by_locale = reference_subsections(reference)
    require((package / "report_style.css").read_text("utf-8-sig") == required_css,
            "External CSS differs from the chosen reference")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path)
        for locale in ("cn", "en"):
            report, = package.glob("*_" + locale + ".html")
            doc = BeautifulSoup(report.read_bytes(), "html.parser")
            titles = chapters_by_locale[locale]
            python = (package / "main.py").is_file()
            if python:
                titles = [t.replace("Rmd", "Notebook").replace("main.R", "main.py")
                           .replace("plot.R", "plot.py") for t in titles]
            actual = chapter_titles(doc)
            require(actual == titles, f"{locale}: chapter hierarchy. Expected {titles}, found {actual}")
            sections = doc.select(".section.level1")
            require(len(sections) == 14, "Expected the 14-chapter GSEA profile")
            check_subsections(sections, nested_by_locale.get(locale), locale)
            for selector in (".hero-note", ".summary-grid",):
                require(sections[0].select_one(selector), f"Missing {selector}")
            require(len(sections[0].select(".summary-card")) == 4, "Overview cards")
            for i in (2, 3, 4, 7, 8, 10, 12):
                source_index = "pre.python" if python else "pre.r"
                require(sections[i].select(source_index) and sections[i].select("pre:not(.sourceCode):not(.r):not(.python), .nb-html-output, table tbody tr"),
                        f"Chapter {i+1}: runnable example and output required")
            require(sections[7].select_one(".figure-preview-inline .figure-preview-header h2"), "Missing preview header")
            require(sections[7].select_one(".figure-preview-inline img"), "Missing embedded preview")
            require(doc.select_one("#header .title") and doc.select_one("#header .date"), "Missing title or date")
            require(not doc.select("#header .subtitle, #header .author"), "Unexpected byline or subtitle")
            for i in (12, 13):
                require(sections[i].select_one("table tbody tr"), f"Chapter {i+1}: missing table rows")
            require(not re.search(r"<U\+[0-9A-F]{4,}>", doc.get_text()), "Invalid Unicode in report")
            page = browser.new_page(offline=True, viewport={"width": 1280, "height": 900})
            page.set_default_timeout(8000)
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(report.resolve().as_uri(), wait_until="load")
            page.wait_for_selector(".of-copy")
            chapters = page.locator(".section.level1")
            blocks = chapters.nth(5).locator(".of-parameter-panel")
            found = {}
            require(blocks.count() >= 1, f"{locale}: no parameter groups in chapter 6")
            for block in blocks.all():
                rows = block.locator("tbody tr").evaluate_all("rows=>rows.map(r=>Array.from(r.cells,c=>c.textContent))")
                for cells in rows:
                    require(len(cells) == 3, f"Invalid parameter row: {cells}")
                    key, value, description = cells
                    require(key not in found and key in expected, f"Duplicate or unknown parameter {key}")
                    spec = expected[key]
                    val = spec["default"]
                    if isinstance(val, bool):
                        matches = value == str(val).upper()
                    elif isinstance(val, (float, int)):
                        matches = float(value) == val
                    elif isinstance(val, str):
                        matches = value == (val or '""')
                    else:
                        matches = json.loads(value) == val
                    require(matches, f"{key}: wrong default")
                    field = "meaning_cn" if locale == "cn" else "meaning"
                    require(bool(description) and description == spec.get(field), f"{key}: expected {field} from contract")
                    found[key] = value
                toggles = block.locator(".of-view-toggle button")
                toggles.nth(1).click()
                require(block.locator("pre").is_visible(), "Raw output switch failed")
                toggles.nth(0).click()
                require(block.locator("table").is_visible(), "Table switch failed")
            require(set(found) == set(expected), f"Missing parameters: {expected.keys()-found.keys()}")
            require(page.locator(".of-report-contents").count() == 1, "Missing contents navigation")
            for width in (1280, 390):
                page.set_viewport_size({"width": width, "height": 900})
                require(page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"Overflow at {width}")
                require(page.evaluate("Array.from(document.images).every(i=>i.complete && i.naturalWidth>0)"), "Broken image")
                figures = chapters.nth(7).locator(".figure-preview-inline figure")
                require(chapters.nth(7).locator(".figure-preview-inline").evaluate("el=>[el,...el.querySelectorAll('figure,img')].every(n=>{const s=getComputedStyle(n);return s.borderTopWidth==='0px' && s.boxShadow==='none'})"), "Unexpected preview frame")
                require(figures.count() == 2, "Expected reproduction and original")
                if figures.count() == 2:
                    a, b = [el.bounding_box() for el in figures.all()]
                    require(b["y"] >= a["y"]+a["height"]-1 and abs(a["x"]-b["x"]) < 2,
                            f"Comparison placement at {width}")
            require(not page.locator('a img, a[download]').count(), "Image link or download entry")
            require(page.locator('a[href]').evaluate_all("links=>links.every(a=>a.getAttribute('href').startsWith('#'))"),
                    "External or file hyperlink in manual")
            require(not errors, str(errors))
            print(f"{report.name}: 14 chapters, {len(found)} controls, desktop/mobile offline checks passed")
            page.close()
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("reference", type=Path, nargs="?")
    system_chrome = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
    parser.add_argument("--browser", default=str(system_chrome) if system_chrome.is_file() else shutil.which("google-chrome"))
    args = parser.parse_args()
    try:
        audit(args.package, args.reference, args.browser)
    except Exception as exc:
        parser.exit(1, f"Report audit failed: {exc}\n")
