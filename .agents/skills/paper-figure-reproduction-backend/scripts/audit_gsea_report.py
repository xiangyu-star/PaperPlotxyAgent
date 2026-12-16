"""Audit a compact bilingual figure package against the designated GSEA report.

Usage: python audit_gsea_report.py PACKAGE_DIRECTORY [REFERENCE_ZIP] [--browser PATH] [--static-only]
Requires beautifulsoup4. Browser checks also require Playwright and Chromium or Chrome.
"""
import argparse
from base64 import b64decode
from binascii import Error as Base64Error
import json
import re
import shutil
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from bs4 import BeautifulSoup, Comment, NavigableString, Tag


TITLE_RULE = json.loads((Path(__file__).resolve().parents[1] /
                         "assets/protected-template/report-title.json").read_bytes())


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


SHELL_LANGUAGES = {"bash", "sh", "shell", "zsh", "shell-session", "console",
                   "powershell", "ps1", "cmd", "batch", "dos"}
STATIC_ONLY = {"script", "style", "template"}
EMBEDDED_IMAGE = re.compile(r"data:image/(png|svg\+xml);base64,", re.I)
TREE_BRANCH = re.compile(r"^((?:│   |    |\|   )*)(?:[├└]── |\|-- |[+`]-- )(.+)$")
REFERENCE_NESTED = (4, 6, 7, 9)
RUNTIME = {
    "python": r"(?:python(?:3(?:\.\d+)?)?|py)(?:\.exe)?",
    "r": r"Rscript(?:\.exe)?",
}
OUTPUT_SELECTOR = "pre:not([class]), pre.output, pre.nb-text-output, table"
SELF_CHECK_ACTIVITY = re.compile(
    r"\b(?:agent iterations?|review rounds?|visual critic|release gates?|pipeline stage\s+\d+|"
    r"CONVERGED_READY_FOR_RELEASE|NEEDS_REFINEMENT|VISUAL_REVIEW_NEEDED|"
    r"\d{1,3}\s*/\s*100\s*(?:points|score))\b|"
    r"第\s*[0-9]+(?:[、/，-][0-9]+)*\s*轮|代理迭代|评审轮次|评审得分|验收评分|"
    r"尚未由本手册验证|本手册阶段不验证",
    re.I,
)


def text(tag):
    return " ".join(tag.get_text(" ", strip=True).split()) if tag else ""


def code_languages(block):
    tags = [block, block.find("code", recursive=False)]
    return {cls.removeprefix("language-") for tag in tags if tag for cls in tag.get("class", [])}


def demonstrates_output(section, language, before=None):
    """Find an example followed by rendered output in the same section."""
    source_seen = False
    for block in section.select("pre, table, .figure-preview-inline"):
        if block is before:
            break
        if block.find_parent("table") or block.has_attr("data-parameter-rows"):
            continue
        if block.name == "pre" and language in code_languages(block) and text(block):
            source_seen = True
        elif source_seen and (
            (block.name == "table" and any(text(row) for row in block.select("tr:has(td)")))
            or (block.name == "pre" and text(block) and block.css.match(OUTPUT_SELECTOR))
        ):
            return True
    return False


def plot_command(lines, script, language, config=False):
    interpreter = RUNTIME[language]
    argument = r"[\s'\"\x60]" if config else r"(?:[\s'\"\x60]|$)"
    flags = r"(?:[ \t]+-[^ \t\n]+)*"
    start = r"^[ \t]*(?:##[ \t]*)?(?:Command:[ \t]*)?(?:\$[ \t]*)?"
    command = (
        start + rf"['\"]?{interpreter}['\"]?{flags}[ \t]+['\"]?"
        + rf"(?:\./)?{re.escape(script)}{argument}"
        + (r"[^\n]*?--(?:config|job-dir)\b" if config else "")
    )
    return bool(re.search(command, lines, re.M | re.I))


def shell_examples(section):
    return "\n".join(block.get_text().strip() for block in section.select("pre")
                     if code_languages(block) & SHELL_LANGUAGES)


def listed_tree(block):
    """Parse the displayed tree while preserving nested, package-relative paths."""
    lines = block.get_text().splitlines()
    paths = {}
    parents = []
    for line in lines[1:]:
        if not line.strip():
            continue
        branch = TREE_BRANCH.fullmatch(line.rstrip())
        if not branch:
            raise ValueError(f"Unrecognized tree entry {line.strip()!r}")
        depth = len(branch[1]) // 4
        name = branch[2]
        directory = name.endswith("/")
        name = name.removesuffix("/")
        if not name or "/" in name or "\\" in name or name in {".", ".."} or depth > len(parents):
            raise ValueError(f"Invalid tree entry {line.strip()!r}")
        parents = parents[:depth]
        entry = PurePosixPath(*parents, name).as_posix()
        if entry in paths:
            raise ValueError(f"Duplicate tree entry {entry!r}")
        paths[entry] = directory
        if directory:
            parents.append(name)
    return paths


def populated_table(table, widths):
    rows = table.select("tr")
    if len(rows) < 2:
        return False
    headers = rows[0].find_all("th", recursive=False)
    width = len(headers)
    return width in widths and all(text(cell) for cell in headers) and all(
        len(cells := row.find_all(["th", "td"], recursive=False)) == width
        and all(text(cell) for cell in cells)
        and any(cell.name == "td" for cell in cells)
        for row in rows[1:]
    )


def only_table_content(node, table):
    """Allow formatting/rich-output wrappers around the final table."""
    if isinstance(node, Comment):
        return True
    if isinstance(node, NavigableString):
        return not node.strip()
    if node is table or node.name in STATIC_ONLY:
        return True
    return (
        node.name in {"div", "section"}
        and any(child is table for child in node.descendants)
        and all(only_table_content(child, table) for child in node.children)
    )


def parameter_heading_issues(doc, locale, contract):
    """Check displayed group names and membership only when the contract declares them."""
    if "parameter_group_titles" not in contract:
        return []
    prefix = f"{locale} chapter 6: "
    try:
        groups = {}
        for param in contract["parameters"]:
            groups.setdefault(param["group"], []).append(param["name"])
        headings = contract["parameter_group_titles"][locale]
        if not isinstance(headings, dict) or not groups or set(headings) != set(groups):
            raise ValueError
        names = {}
        for key, value in headings.items():
            if not isinstance(value, str) or not value.strip():
                raise ValueError
            name = " ".join(value.split())
            if name in names:
                raise ValueError
            names[name] = groups[key]
    except (KeyError, TypeError, ValueError):
        return [prefix + "supply one distinct plain-text title per group in parameter_group_titles." + locale]
    chapters = doc.select(".section.level1")
    if len(chapters) != 14:
        return []  # The structure check explains incomplete reports.
    issues = []
    for index, section in enumerate(chapters[5].select(":scope > .section.level2"), 1):
        heading = text(section.find("h2", recursive=False)).removeprefix(f"6.{index} ")
        expected = names.pop(heading, None)
        if expected is None:
            issues.append(prefix + f"check the localized heading for 6.{index} against parameter_group_titles.{locale}")
            continue
        try:
            panel = section.select_one("pre[data-parameter-rows]")
            rows = json.loads(panel["data-parameter-rows"])
            if sorted(r[0] for r in rows) != sorted(expected):
                raise ValueError
        except (TypeError, KeyError, IndexError, ValueError, RecursionError):
            issues.append(prefix + f"parameter names under 6.{index} differ from its declared group")
    if names:
        issues.append(prefix + f"{len(names)} declared group heading(s) missing")
    return issues


def audit_structure(doc, locale, titles, language, nested=REFERENCE_NESTED, *, package=None):
    """Return report structure defects without loading JavaScript or running report sources."""
    issues = []

    def check(condition, location, detail):
        if not condition:
            issues.append(f"{locale} {location}: {detail}")

    def chapter_check(condition, number, detail):
        check(condition, f"chapter {number}", detail)

    header = doc.select("#header")
    check(len(header) == 1, "header", "expected one title and date header")
    if len(header) == 1:
        children = [tag for tag in header[0].find_all(recursive=False) if tag.name not in STATIC_ONLY]
        check(
            [tag.name for tag in children] == ["h1", "h4"]
            and children[0].css.match(".title")
            and children[1].css.match(".date")
            and all(text(tag) for tag in children)
            and not any(str(child).strip() for child in header[0].children
                        if isinstance(child, NavigableString) and not isinstance(child, Comment)),
            "header", "only the figure title and date belong above chapter 1",
        )
        for title in header[0].select("h1.title"):
            check(not re.search(TITLE_RULE["reject"], text(title), re.I), "header", TITLE_RULE["message"])
    sections = doc.select(".section.level1")
    check(len(sections) == 14, "contents", f"expected 14 chapters, found {len(sections)}")
    if len(sections) != 14:
        return issues
    if len(header) == 1:
        check(header[0].parent is sections[0].parent, "header", "place the title and date before chapter 1")
        if header[0].parent is sections[0].parent:
            before = []
            for element in sections[0].previous_siblings:
                if element is header[0]:
                    before.append(element)
                elif (isinstance(element, Tag) and element.name not in STATIC_ONLY
                      or isinstance(element, NavigableString) and not isinstance(element, Comment)
                      and element.strip()):
                    before.append(element)
            check(before == header, "header", "move preface, attribution and other content into the chapters")

    heading_ids = set()
    subsections = {}
    for number, section in enumerate(sections, 1):
        headings = section.find_all("h1", recursive=False)
        title = headings[0] if len(headings) == 1 else None
        check(text(title) == f"{number} {titles[number - 1]}", f"chapter {number}",
              f"expected numbered heading {titles[number - 1]!r}, found {text(title)!r}")
        children = section.select(":scope > .section.level2")
        subsections[number] = children
        chapter_check(bool(children) == (number in nested), number,
                      "add the reference's numbered subsections" if number in nested
                      else "keep content inline without numbered subsections")
        chapter_check(
            children == section.select(".section.level2") and not section.select(".section.level3"),
            number, "use only one level of subsections directly under the chapter",
        )
        second_level = []
        for index, subsection in enumerate(children, 1):
            headings2 = subsection.find_all("h2", recursive=False)
            if len(headings2) == 1:
                second_level.extend(headings2)
            heading = headings2[0] if len(headings2) == 1 else None
            prefix = f"{number}.{index} "
            check(text(heading).startswith(prefix) and len(text(heading)) > len(prefix),
                  f"section {number}.{index}", "expected a consecutive numbered heading")
            body = [tag for tag in subsection.find_all(recursive=False) if tag is not heading
                    and tag.name not in STATIC_ONLY]
            check(any(text(tag) or tag.select_one("img") or tag.name == "img" for tag in body),
                  f"section {number}.{index}", "subsection has no content")
        plain_h2 = [h for h in section.select("h2") if not any(h is el for el in second_level)]
        valid_preview_header = (
            number == 8 and len(plain_h2) == 1
            and plain_h2[0].find_parent(class_="figure-preview-header")
            and not plain_h2[0].select_one(".header-section-number")
            and not re.match(r"^\d+\.\d+\s", text(plain_h2[0]))
        )
        chapter_check(not section.select("h3, h4, h5, h6") and (not plain_h2 or valid_preview_header),
                      number, "unexpected heading outside the numbered hierarchy")
        for element in (section, *children):
            identifier = element.get("id")
            chapter_check(bool(identifier) and identifier not in heading_ids, number,
                          "give each heading a unique destination for the contents navigation")
            heading_ids.add(identifier)

    first = sections[0]
    notes = first.select(".hero-note")
    grids = first.select(".summary-grid")
    chapter_check(len(notes) == 1 and bool(text(notes[0])), 1, "include one populated reading note")
    cards = grids[0].select(".summary-card") if len(grids) == 1 else []
    chapter_check(len(cards) == 4 and all(text(card.select_one(".label")) and text(card.select_one(".value"))
                                         for card in cards),
                  1, "include four overview cards with labels and values")

    overview = sections[1]
    chapter_check(any(text(tag) for tag in overview.select("p, ol li")) and
                  any(text(tag) for tag in overview.select(OUTPUT_SELECTOR)),
                  2, "include a rendered task summary and describe how to read the figure")

    directory_trees = sections[2].select("pre.text")
    chapter_check(len(directory_trees) == 1, 3, "include one package directory tree")
    if len(directory_trees) == 1:
        try:
            shown = listed_tree(directory_trees[0])
            chapter_check(bool(shown), 3, "directory tree has no entries")
            if package:
                actual = {entry.relative_to(package).as_posix(): entry.is_dir() for entry in package.rglob("*")}
                missing = sorted(path for path in actual if shown.get(path) != actual[path])
                extra = sorted(path for path in shown if actual.get(path) != shown[path])
                chapter_check(not (missing or extra), 3, f"directory tree missing {missing}; extra {extra}")
        except ValueError as exc:
            chapter_check(False, 3, str(exc))

    for number in (4, 9):
        chapter_check(len(subsections[number]) >= 2, number,
                      "include distinct input overview and field examples" if number == 4
                      else "include distinct result tables and statistical summaries")

    for number in (3, 4, 5, 9, 11, 13):
        scopes = subsections[number] or [sections[number - 1]]
        chapter_check(any(demonstrates_output(scope, language) for scope in scopes), number,
                      f"include a {language} example followed by its rendered output")

    params = sections[5].select("pre[data-parameter-rows]")
    for panel in params:
        try:
            rows = json.loads(panel["data-parameter-rows"])
            valid = isinstance(rows, list) and bool(rows) and all(
                isinstance(row, list) and len(row) == 3 and all(isinstance(value, str) for value in row)
                and bool(row[0] and row[2]) for row in rows
            )
        except json.JSONDecodeError:
            valid = False
        chapter_check(valid and bool(text(panel)), 6, "parameter display must include structured rows and raw output")
    chapter_check(bool(params) and len(params) == len(subsections[6]) and all(
        len(scope.select("pre[data-parameter-rows]")) == 1 for scope in subsections[6]
    ), 6, "include one populated parameter display per subsection")
    chapter_check(not any(language in code_languages(block) for block in sections[5].select("pre")),
                  6, "hide the source used to build the parameter displays")

    suffix = "py" if language == "python" else "R"
    plot_script = f"plot.{suffix}"
    cli = subsections[7]
    chapter_check(len(cli) == 3, 7, "separate arguments, path conventions and examples into three subsections")
    if len(cli) == 3:
        commands = shell_examples(cli[2]) or "\n".join(
            output.get_text() for output in cli[2].select("pre:not([class])")
        )
        chapter_check(plot_command(commands, plot_script, language), 7,
                      f"show an executable {plot_script} invocation in the third subsection")

    chapter_check(not any(section.select_one(".figure-preview-inline")
                          for number, section in enumerate(sections, 1) if number != 8),
                  8, "keep the preview inside chapter 8")
    previews = sections[7].select(".figure-preview-inline")
    chapter_check(len(previews) == 1, 8, "include one inline figure preview")
    if len(previews) == 1:
        preview = previews[0]
        chapter_check(demonstrates_output(sections[7], language, before=preview), 8,
                      "put the output inventory example and rendered output before the figure preview")
        caption_heading = preview.select(".figure-preview-header h2")
        chapter_check(len(caption_heading) == 1 and bool(text(caption_heading[0])), 8,
                      "include one inline preview title outside the contents navigation")
        if language == "r" and len(caption_heading) == 1:
            chapter_check(caption_heading[0].css.match(".toc-ignore, .unlisted.unnumbered"), 8,
                          "mark the inline preview heading toc-ignore to keep it out of the R Markdown contents")
        figures = preview.select(".figure-comparison > figure")
        images = preview.select("img")
        chapter_check(len(preview.select(".figure-comparison")) == 1 and len(figures) == 2 and len(images) == 2 and all(
            len(figure.select("img")) == 1 and len(figure.select("figcaption")) == 1
            and bool(text(figure.select_one("figcaption"))) for figure in figures
        ), 8, "include reproduction and reference as two figures with text captions")
        if len(images) == 2:
            sources = [image.get("src", "") for image in images]
            embedded = [EMBEDDED_IMAGE.match(src) for src in sources]
            chapter_check(all(embedded) and sources[0] != sources[1], 8,
                          "embed two distinct PNG or SVG images")
            if package and all(embedded):
                pngs = (package / "example_output/preview.png", package / "figure_ref/original_figure.png")
                for index, (src, match, path) in enumerate(zip(sources, embedded, pngs), 1):
                    try:
                        decoded = b64decode(src[match.end():], validate=True)
                        uses_matching_png = match[1].lower() == "png" and decoded == path.read_bytes() if path.is_file() else False
                        matches_package = (not path.is_file() or uses_matching_png or
                                           (index == 1 and match[1].lower() == "svg+xml"))
                        chapter_check(bool(decoded) and matches_package, 8,
                                      f"figure {index} must embed the matching packaged {path.name}")
                    except Base64Error:
                        chapter_check(False, 8, f"figure {index} contains invalid embedded image data")

    commands = shell_examples(sections[9])
    for condition, role in (
        (plot_command(commands, f"main.{suffix}", language), "default run"),
        (plot_command(commands, plot_script, language, config=True), "configuration run"),
        (re.search(r"rmarkdown\s*::\s*render|quarto\s+render|\bnbconvert\b|"
                   r"notebook_report_renderer|render_ipynb_to_omicsforge_html", commands, re.I), "report rendering"),
    ):
        chapter_check(condition, 10, f"show a command for {role}")

    integration = sections[12]
    integration_tables = integration.select("table")
    chapter_check(len(integration_tables) == 1 and populated_table(integration_tables[0], {2, 3}),
                  13, "include one populated interface and calling convention table")
    chapter_check(re.search(r"backend_contract\.json|contract_version", text(integration)), 13,
                  "show an excerpt of the backend contract")
    chapter_check(not shell_examples(integration), 13,
                  "keep run and report rendering commands in chapter 10")

    checklist = sections[13]
    tables = checklist.select("table")
    chapter_check(len(tables) == 1 and populated_table(tables[0], {2, 3}), 14,
                  "include one populated check-and-results table")
    if len(tables) == 1:
        headers = [text(cell) for cell in tables[0].select("tr")[0].find_all("th")] if tables[0].tr else []
        check_header = r"检查|核对|验证|校验|自查|\b(?:checks?|tests?|verification|validation)\b"
        result_header = r"实测|期望|预期|结果|状态|判定|通过|实际|\b(?:observed|actual|results?|outcomes?|status|passed|expected)\b"
        chapter_check(len(headers) >= 2 and re.search(check_header, headers[0], re.I)
                      and any(re.search(result_header, heading, re.I) for heading in headers[1:]),
                      14, "label the check and measured result columns")

        chapter_check(all(only_table_content(tag, tables[0]) for tag in checklist.children
                          if not isinstance(tag, Tag) or tag.name != "h1"),
                      14, "keep only the computed results table; hide source and remove introductory or internal QA prose")
        chapter_check(not SELF_CHECK_ACTIVITY.search(text(tables[0])), 14,
                      "keep reviewer rounds, release verdicts and workflow scores out of the scientific checks")

    check(not re.search(r"<U\+[0-9A-F]{4,}>|\ufffd", doc.get_text()), "report",
          "invalid Unicode in visible text")
    return issues


def check_contents_titles(entries, headings, locale):
    """Compare the actual numbered navigation text, including dynamically inserted R headings."""
    require(len(entries) == len(headings), f"{locale}: contents navigation does not match the numbered sections")
    for entry, heading in zip(entries, headings):
        label = " ".join(entry.split())
        target = " ".join(heading.split())
        require(label == target, f"{locale}: contents entry {label!r} must match heading {target!r}")


def audit_browser_layout(page, chapters, locale):
    contents = page.locator(".of-report-contents")
    require(contents.count() == 1, f"{locale}: missing contents navigation")
    toc_items = contents.locator(".tocify-item")
    headings = page.locator(".section.level1 > h1, .section.level1 > .section.level2 > h2")
    check_contents_titles(toc_items.all_text_contents(), headings.all_text_contents(), locale)

    typography = (
        ("body", {"fontSize": "14px", "lineHeight": "24.5px"}),
        (".section.level1 > h1", {"fontSize": "21px"}),
        (".section.level2 > h2", {"fontSize": "18px"}),
        (".of-code-panel--source pre", {"fontSize": "12px", "lineHeight": "20.4px"}),
    )
    for selector, expected_style in typography:
        actual = page.locator(selector).first.evaluate(
            "(el, keys) => Object.fromEntries(keys.map(key => [key, getComputedStyle(el)[key]]))",
            list(expected_style),
        )
        require(actual == expected_style, f"{locale}: {selector} typography {actual}, expected {expected_style}")

    for width in (1280, 390):
        page.set_viewport_size({"width": width, "height": 900})
        require(page.evaluate("document.documentElement.scrollWidth <= innerWidth"),
                f"{locale}: horizontal page overflow at {width}px")
        require(page.evaluate("Array.from(document.images).every(i => i.complete && i.naturalWidth > 0)"),
                f"{locale}: broken image at {width}px")
        preview = chapters.nth(7).locator(".figure-preview-inline")
        plain = preview.evaluate("""el => [el, ...el.querySelectorAll('figure, img')].every(node => {
            const style = getComputedStyle(node);
            return ['Top', 'Right', 'Bottom', 'Left'].every(edge => style['border' + edge + 'Width'] === '0px')
                && style.boxShadow === 'none' && style.backgroundImage === 'none'
                && style.backgroundColor === 'rgba(0, 0, 0, 0)';
        })""")
        require(plain, f"{locale}: framed preview at {width}px")
        stacked = preview.evaluate("""el => {
            const figures = el.querySelectorAll('.figure-comparison > figure');
            if (figures.length !== 2) return false;
            const [a, b] = Array.from(figures, figure => figure.getBoundingClientRect());
            return a.height > 0 && b.height > 0 && b.top >= a.bottom - 1 && Math.abs(a.left - b.left) < 2;
        }""")
        require(stacked, f"{locale}: preview should be a single vertical column at {width}px")

        for number in (13, 14):
            table = chapters.nth(number - 1).locator("table").first
            require(table.is_visible(), f"{locale}: chapter {number} table is hidden at {width}px")
            require(table.evaluate("""table => {
                let wrapper = table;
                while (wrapper && wrapper.getBoundingClientRect().width > innerWidth) {
                    wrapper = wrapper.parentElement;
                }
                return wrapper && (wrapper === table || ['auto', 'scroll'].includes(getComputedStyle(wrapper).overflowX));
            }"""), f"{locale}: chapter {number} table is clipped at {width}px")

        if width == 390:
            page.wait_for_function("!document.querySelector('.of-report-contents').open")
            contents.locator("summary").click()
            require(contents.get_attribute("open") is not None, f"{locale}: mobile contents did not open")
        chapter_link = toc_items.filter(has_text=re.compile(r"^\s*4\s"))
        require(chapter_link.count() == 1, f"{locale}: missing chapter 4 navigation")
        page.evaluate("window.scrollTo(0, 0)")
        chapter_link.click()
        page.wait_for_function("""() => {
            const heading = document.querySelectorAll('.section.level1')[3].getBoundingClientRect();
            return scrollY > 0 && heading.top >= -100 && heading.top < innerHeight / 2;
        }""")
        if width == 390:
            require(contents.get_attribute("open") is None, f"{locale}: mobile contents did not close after selection")


def audit(package, reference=None, browser_path=None, static_only=False):
    required_css, chapters_by_locale = baseline(reference)
    nested_by_locale = reference_subsections(reference)
    require((package / "report_style.css").read_text("utf-8-sig") == required_css,
            "External CSS differs from the chosen reference")
    issues = []
    reports = {}
    outlines = {}
    language = "python" if (package / "main.py").is_file() else "r"
    contract_path = package / "backend_contract.json"
    contract = json.loads(contract_path.read_bytes()) if contract_path.is_file() else {}
    identity = contract.get("package_identity")
    stem = identity.get("manual_stem") if isinstance(identity, dict) else None
    for locale in ("cn", "en"):
        matches = list(package.glob(f"*_{locale}.html"))
        if len(matches) != 1:
            issues.append(f"{locale}: expected one report HTML, found {len(matches)}")
            continue
        report = reports[locale] = matches[0]
        if stem:
            wanted = f"{stem}_{locale}"
            sources = list(package.glob(f"*_{locale}." + ("ipynb" if language == "python" else "Rmd")))
            if report.stem != wanted or [p.stem for p in sources] != [wanted]:
                issues.append(f"{locale}: keep exactly one {wanted} source and its matching HTML")
        doc = BeautifulSoup(report.read_bytes(), "html.parser")
        outlines[locale] = tuple(len(section.select(":scope > .section.level2"))
                                 for section in doc.select(".section.level1"))
        titles = chapters_by_locale[locale]
        if language == "python":
            titles = [title.replace("Rmd", "Notebook").replace("main.R", "main.py")
                      .replace("plot.R", "plot.py") for title in titles]
        issues.extend(audit_structure(doc, locale, titles, language,
                                      nested_by_locale.get(locale, REFERENCE_NESTED), package=package))
        issues.extend(parameter_heading_issues(doc, locale, contract))
    if all(locale in outlines and len(outlines[locale]) == 14 for locale in ("cn", "en")):
        for number, (cn, en) in enumerate(zip(outlines["cn"], outlines["en"]), 1):
            if cn != en:
                issues.append(f"chapter {number}: bilingual subsection counts differ (cn {cn}, en {en})")
    require(not issues, "\n".join(issues))
    if static_only:
        for report in reports.values():
            print(f"{report.name}: static GSEA report checks passed; offline browser not run")
        return

    from playwright.sync_api import sync_playwright

    expected = {row["name"]: row for row in contract["parameters"]}
    require(len(expected) == len(contract["parameters"]), "Duplicate contract parameter")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path)
        for locale, report in reports.items():
            page = browser.new_page(offline=True, viewport={"width": 1280, "height": 900})
            page.set_default_timeout(8000)
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.add_init_script("""Object.defineProperty(navigator, 'clipboard', {value: {
                writeText: value => { window.plotxyCopiedText = value; return Promise.resolve(); }
            }});""")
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
            example = chapters.nth(2).locator(".of-code-panel--source").first
            raw = example.locator("pre").text_content()
            example.locator(".of-copy").click()
            require(page.evaluate("window.plotxyCopiedText") == raw, f"{locale}: copy did not request the source text")
            audit_browser_layout(page, chapters, locale)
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
    parser.add_argument("--static-only", action="store_true", help="Check HTML without loading it in a browser")
    args = parser.parse_args()
    try:
        audit(args.package, args.reference, args.browser, args.static_only)
    except Exception as exc:
        parser.exit(1, f"Report audit failed: {exc}\n")
