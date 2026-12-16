#!/usr/bin/env python3
"""Copy the protected case scaffold and replace identity placeholders."""

from __future__ import annotations

import argparse
from html import escape
import json
import re
import tempfile
import zipfile
from pathlib import Path


def _to_nb_lines(text: str) -> list[str]:
    if not text:
        return []
    return text.splitlines(keepends=True)


def _md_cell(source: str) -> dict:
    return {"cell_type": "markdown", "metadata": {}, "source": _to_nb_lines(source.strip() + "\n")}


# Only the shared hierarchy belongs to the scaffold. Input-specific
# subheadings and parameter groups must come from the new figure.
CHAPTERS = {
    "cn": (
        "这个 Rmd 的目的", "图形任务概述", "目录结构", "核心输入文件", "选择状态文件",
        "main.R 参数区", "plot.R 命令行接口契约", "输出文件解释", "中间结果表",
        "运行方式", "依赖与环境", "随机性和字体", "后续整理和调用说明", "最小自查清单",
    ),
    "en": (
        "Purpose of This Rmd", "Plotting Task Overview", "Directory Layout", "Core Input Files",
        "Selection State Files", "Parameter Blocks in main.R", "plot.R Command-Line Contract",
        "Output Artifacts", "Intermediate Tables", "How to Run", "Dependencies and Environment",
        "Randomness and Fonts", "Integration Notes", "Minimum Self-Check",
    ),
}


# Feed the existing GSEA switcher. The raw view and the rendered table
# use the same values, including long strings, booleans and colour codes.
PY_PARAMETERS = r"""from html import escape
from pathlib import Path
from IPython.display import HTML, display
import json

def display_value(v):
    if isinstance(v, bool):
        return str(v).upper()
    if isinstance(v, str):
        return v or '""'
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))

def raw_field(text):
    return text.replace("\r", r"\r").replace("\n", r"\n").replace("\t", r"\t")

def show_parameter_groups():
    spec = json.loads(Path("backend_contract.json").read_bytes())
    titles = spec.get("parameter_group_titles", {}).get("__LOCALE__", {})
    groups = {}
    for p in spec["parameters"]:
        groups.setdefault(p["group"], []).append([p["name"], display_value(p["default"]), p["__MEANING__"]])
    for group, rows in groups.items():
        heading = titles.get(group, group)
        data = escape(json.dumps(rows, ensure_ascii=False))
        raw = escape("\n".join("\t".join(map(raw_field, row)) for row in rows))
        display(HTML(f'<h2>{escape(heading)}</h2><pre data-parameter-rows="{data}"><code>{raw}</code></pre>'))

show_parameter_groups()
"""

PY_CHECKS = r"""import json
from pathlib import Path
from IPython.display import HTML, display

def show_checks():
    contract = json.loads(Path("backend_contract.json").read_bytes())
    names = [item["name"] for item in contract["parameters"]]
    files = [Path(name) for name in ("main.py", "plot.py", "figure_ref/original_figure.png",
                                     "example_output/preview.png", "example_output/preview.pdf")]
    inputs = [f for f in Path("example_input").iterdir() if f.is_file()]
    checks = [
        ("__FILES__", sum(f.is_file() and f.stat().st_size > 0 for f in files), len(files)),
        ("__INPUTS__", sum(f.stat().st_size > 0 for f in inputs), len(inputs)),
        ("__PARAMETERS__", len(set(names)), len(names)),
    ]
    if not all(names) or not 80 <= len(names) <= 100 or any(n != total or not total for _, n, total in checks):
        raise ValueError("Check package inputs, output files and parameter names.")
    rows = "".join(f"<tr><td>{label}</td><td>{n} / {total}</td></tr>" for label, n, total in checks)
    display(HTML("<table><thead><tr><th>__CHECK__</th><th>__RESULT__</th></tr></thead>"
                 f"<tbody>{rows}</tbody></table>"))

show_checks()
"""

R_CHECKS = r"""local({
  spec <- jsonlite::read_json(p("backend_contract.json"), simplifyVector = FALSE)
  keys <- vapply(spec$parameters, function(x) x$name, character(1))
  required <- c("main.R", "plot.R", "figure_ref/original_figure.png",
                "example_output/preview.png", "example_output/preview.pdf")
  inputs <- list.files(p("example_input"), full.names = TRUE)
  inputs <- inputs[!dir.exists(inputs)]
  counts <- c(sum(file.size(vapply(required, p, character(1))) > 0),
              sum(file.size(inputs) > 0), length(unique(keys)))
  totals <- c(length(required), length(inputs), length(keys))
  stopifnot(all(nzchar(keys)), length(keys) >= 80, length(keys) <= 100,
            all(totals > 0), all(counts == totals))
  checks <- data.frame(item = c("__FILES__", "__INPUTS__", "__PARAMETERS__"),
                       result = paste(counts, "/", totals))
  cat(knitr::kable(checks, format = "html", col.names = c("__CHECK__", "__RESULT__")))
})
"""


def self_checks(locale: str, python: bool) -> str:
    labels = (("必需文件", "非空输入文件", "唯一参数名", "检查项", "实测结果") if locale == "cn" else
              ("Required files", "Nonempty inputs", "Unique parameter names", "Check", "Observed result"))
    code = PY_CHECKS if python else R_CHECKS
    for field, label in zip(("FILES", "INPUTS", "PARAMETERS", "CHECK", "RESULT"), labels):
        code = code.replace(f"__{field}__", label)
    return code


R_PARAMETERS = r"""spec <- jsonlite::read_json(p("backend_contract.json"), simplifyVector = FALSE)
params <- spec$parameters
titles <- spec[["parameter_group_titles"]][["__LOCALE__"]]
display_value <- function(x) {
  if (is.logical(x) && length(x) == 1) return(as.character(x))
  if (is.character(x) && length(x) == 1) return(if (nzchar(x)) x else '""')
  as.character(jsonlite::toJSON(x, auto_unbox = TRUE, null = "null", digits = NA))
}
raw_row <- function(row) {
  row <- gsub("\r", "\\r", row, fixed = TRUE)
  row <- gsub("\n", "\\n", row, fixed = TRUE)
  paste(gsub("\t", "\\t", row, fixed = TRUE), collapse = "\t")
}
group <- vapply(params, function(x) x$group, character(1))
for (label in unique(group)) {
  heading <- titles[[label]]
  if (is.null(heading)) heading <- label
  heading <- htmltools::htmlEscape(gsub("[\r\n\t]+", " ", heading))
  heading <- gsub("([\\\\[\\]_*~^$#{}|@!\\x60])", "\\\\\\1", heading, perl = TRUE)
  rows <- lapply(params[group == label], function(x) c(x$name, display_value(x$default), x$__MEANING__))
  data <- jsonlite::toJSON(rows, auto_unbox = FALSE)
  raw <- paste(vapply(rows, raw_row, character(1)), collapse = "\n")
  cat("\n\n## ", heading, "\n\n", '<pre data-parameter-rows="',
      htmltools::htmlEscape(data, attribute = TRUE), '"><code>',
      htmltools::htmlEscape(raw), "</code></pre>\n\n", sep = "")
}
"""


def manual_sections(locale: str, python: bool, replacements: dict[str, str]) -> list[str]:
    cn = locale == "cn"
    sections = []
    for chapter, title in enumerate(CHAPTERS[locale], 1):
        if python:
            title = title.replace("Rmd", "Notebook").replace("main.R", "main.py").replace("plot.R", "plot.py")
        body = "__CASE_CONTENT__"
        if chapter == 1:
            labels = ("图形", "入口", "绘图", "输出") if cn else ("Figure", "Entry", "Plot", "Output")
            values = (replacements["__PLOT_FAMILY__"], replacements["__MAIN_FILE__"],
                      replacements["__BACKEND_FILE__"], "PNG / PDF")
            cards = "".join(
                f'<div class="summary-card"><span class="label">{label}</span>'
                f'<span class="value">{escape(value)}</span></div>' for label, value in zip(labels, values)
            )
            body += '\n\n<div class="hero-note">__CASE_READING_NOTE__</div>\n\n'
            body += f'<div class="summary-grid">{cards}</div>'
        elif chapter in (4, 7, 9):
            subtitles = {
                4: ("输入文件总览", "字段与样例") if cn else ("Input overview", "Fields and sample rows"),
                7: ("命令行参数", "目录约定", "示例命令") if cn else
                   ("Command-line arguments", "Directory conventions", "Example command"),
                9: ("结果表", "统计摘要") if cn else ("Result tables", "Statistical summary"),
            }
            body = "\n\n".join(f"## {subtitle}\n\n__CASE_CONTENT__" for subtitle in subtitles[chapter])
        elif chapter == 6 and not python:
            code = R_PARAMETERS.replace("__MEANING__", "meaning_cn" if cn else "meaning").replace("__LOCALE__", locale)
            body += "\n\n\x60\x60\x60{r parameters, echo=FALSE, results='asis'}\n" + code + "\x60\x60\x60"
        elif chapter == 8:
            header, first, second = (("图形预览", "复现图", "论文原图") if cn else
                                      ("Figure preview", "Reproduction", "Published figure"))
            preview = (
                f'<div class="figure-preview-inline"><div class="figure-preview-header"><h2 class="toc-ignore">{header}</h2></div>'
                f'<div class="figure-comparison"><figure><figcaption>{first}</figcaption>'
                f'<img src="example_output/preview.png" alt="{first}"></figure>'
                f'<figure><figcaption>{second}</figcaption><img src="figure_ref/original_figure.png" '
                f'alt="{second}"></figure></div></div>'
            )
            body += "\n\n" + (preview if python else "```{=html}\n" + preview + "\n```")
        elif chapter == 13:
            labels = "文件 | 调用约定" if cn else "File | Calling convention"
            files = [replacements["__MAIN_FILE__"], replacements["__BACKEND_FILE__"], "backend_contract.json"]
            body = f"| {labels} |\n| --- | --- |\n" + "\n".join(f"| `{name}` | __CASE_CONTENT__ |" for name in files)
            if not python:
                body += ('\n\n```{r contract-summary}\n'
                         'spec <- jsonlite::read_json(p("backend_contract.json"), simplifyVector = FALSE)\n'
                         'length(spec$parameters)\n```')
        elif chapter == 14:
            body = "" if python else "```{r checks, echo=FALSE, results='asis'}\n" + self_checks(locale, False) + "```"
        sections.append(f"# {title}\n\n{body}")
    return sections


def _build_python_notebook(locale: str, replacements: dict[str, str]) -> dict:
    plot_family = replacements["__PLOT_FAMILY__"]
    cells = [_md_cell(section) for section in manual_sections(locale, True, replacements)]
    code = PY_PARAMETERS.replace("__MEANING__", "meaning_cn" if locale == "cn" else "meaning").replace("__LOCALE__", locale)
    cells.insert(6, {"cell_type": "code", "execution_count": None,
                     "metadata": {"tags": ["hide-input"], "jupyter": {"source_hidden": True}},
                     "source": _to_nb_lines(code), "outputs": []})
    cells.insert(-1, {"cell_type": "code", "execution_count": None, "metadata": {},
                      "source": _to_nb_lines('import json\nfrom pathlib import Path\n'
                                             'spec = json.loads(Path("backend_contract.json").read_bytes())\n'
                                             'print(len(spec["parameters"]))\n'), "outputs": []})
    cells.append({"cell_type": "code", "execution_count": None,
                  "metadata": {"tags": ["hide-input"], "jupyter": {"source_hidden": True}},
                  "source": _to_nb_lines(self_checks(locale, True)), "outputs": []})
    return {
        "cells": cells,
        "metadata": {
            "kernelspec": {
                "display_name": "Python 3",
                "language": "python",
                "name": "python3",
            },
            "language_info": {
                "name": "python",
                "file_extension": ".py",
                "mimetype": "text/x-python",
            },
            "plotxy_report": {
                "title": plot_family,
                "locale": locale,
                "language": "Python",
            },
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    parser.add_argument("--paper", required=True)
    parser.add_argument("--doi", required=True)
    parser.add_argument("--panel", required=True)
    parser.add_argument("--plot-family", required=True)
    parser.add_argument("--manual-stem", help="Short public file stem for both languages, without the locale.")
    parser.add_argument("--language", choices=["Python", "R"], required=True)
    parser.add_argument("--status", default="SOURCE_READY")
    parser.add_argument("--figure-ready-file", default="figure_ready.tsv")
    parser.add_argument("--delivery-profile", choices=["compact", "evidence"], default="compact")
    parser.add_argument("--reference-package", type=Path)
    parser.add_argument("--preserve-reference", action="store_true",
                        help="Initialize a package containing only its previously prepared PNG reference.")
    args = parser.parse_args()

    if args.reference_package and args.reference_package.is_file():
        # Only the presentation inputs belong in the scaffold. Never unpack code
        # or data from the reference alongside the new case.
        with tempfile.TemporaryDirectory() as directory, zipfile.ZipFile(args.reference_package) as archive:
            candidates = [n for n in archive.namelist() if Path(n).name == "report_style.css" and "__MACOSX" not in n]
            if len(candidates) != 1:
                raise SystemExit("Expected a single reference report_style.css")
            parent = Path(candidates[0]).parent
            for item in archive.infolist():
                name = Path(item.filename)
                if name.parent == parent and (name.name == "report_style.css" or name.name.endswith(("_cn.Rmd", "_en.Rmd", "_cn.ipynb", "_en.ipynb"))):
                    (Path(directory) / name.name).write_bytes(archive.read(item))
            args.reference_package = Path(directory)
            return create_case(args)
    return create_case(args)


def _reference_only(destination: Path) -> bool:
    folder = destination / "figure_ref"
    path = folder / "original_figure.png"
    if (destination.is_symlink() or destination.resolve() != destination or not destination.is_dir()
            or list(destination.iterdir()) != [folder] or folder.is_symlink()
            or folder.resolve() != folder or not folder.is_dir() or list(folder.iterdir()) != [path]
            or not path.is_file() or path.is_symlink() or path.resolve() != path
            or path.stat().st_nlink != 1 or not 8 < path.stat().st_size <= 48 * 1024**2):
        return False
    with path.open("rb") as stream:
        return stream.read(8) == b"\x89PNG\r\n\x1a\n"


def _install_beside_reference(staged: Path, destination: Path):
    # Leave the original image untouched even if another file appears or installation fails.
    if not _reference_only(destination) or any((staged / "figure_ref").iterdir()):
        raise SystemExit("Expected a single unchanged reference file and a blank reference scaffold.")
    created = []
    try:
        for src in sorted(staged.rglob("*")):
            target = destination / src.relative_to(staged)
            if target == destination / "figure_ref":
                continue
            if src.is_dir():
                target.mkdir()
                created.append(target)
            else:
                with target.open("xb") as stream:
                    created.append(target)
                    stream.write(src.read_bytes())
    except OSError:
        for target in reversed(created):
            if target.is_dir():
                target.rmdir()
            else:
                target.unlink(missing_ok=True)
        raise


def create_case(args: argparse.Namespace) -> int:
    if args.reference_package:
        ref = args.reference_package
        if not (ref / "report_style.css").is_file():
            raise SystemExit("Reference CSS missing")
        for locale in ("cn", "en"):
            rmd = list(ref.glob(f"*_{locale}.Rmd"))
            notebook = list(ref.glob(f"*_{locale}.ipynb"))
            if len(rmd) != 1 and not (args.language == "Python" and len(notebook) == 1):
                raise SystemExit(f"Missing or ambiguous reference for {locale}")
    source = Path(__file__).resolve().parents[1] / "assets" / "protected-template"
    if any(ch in args.plot_family for ch in ("/", "\\", ":")) or args.plot_family in (".", ".."):
        raise SystemExit("Use a plot family name without path components.")
    if getattr(args, "manual_stem", None) is not None and not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}", args.manual_stem):
        raise SystemExit("Use a short report stem without paths, extensions or spaces.")
    destination = args.destination.resolve()
    if not source.is_dir():
        raise SystemExit(f"Protected template missing: {source}")
    if destination.exists():
        if (not getattr(args, "preserve_reference", False) or args.destination.absolute() != destination
                or not _reference_only(destination)):
            raise SystemExit(f"Destination already exists: {destination}")
        with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
            staged = Path(folder) / "package"
            _populate_case(args, source, staged)
            _install_beside_reference(staged, destination)
        print("Preserved figure_ref/original_figure.png. Verify the crop against the source.")
    else:
        _populate_case(args, source, destination)
    print(destination)
    print("Adapt every placeholder and case-specific contract before execution.")
    return 0


def _populate_case(args: argparse.Namespace, source: Path, destination: Path):
    stem = getattr(args, "manual_stem", None) or args.plot_family
    destination.mkdir(parents=True)
    for directory in (("docs",) if args.delivery_profile == "evidence" else ()) + ("example_input", "example_output", "figure_ref"):
        (destination / directory).mkdir()

    main_file = "main.py" if args.language == "Python" else "main.R"
    backend_file = "plot.py" if args.language == "Python" else "plot.R"
    runner = "python" if args.language == "Python" else "Rscript"
    replacements = {
        "__PAPER_IDENTITY__": args.paper,
        "__DOI__": args.doi,
        "__FIGURE_PANEL__": args.panel,
        "__PLOT_FAMILY__": args.plot_family,
        "__LANGUAGE__": args.language,
        "__STATUS__": args.status,
        "__FIGURE_READY_FILE__": args.figure_ready_file,
        "__MAIN_FILE__": main_file,
        "__BACKEND_FILE__": backend_file,
        "__MAIN_COMMAND__": f"{runner} {main_file}",
        "__CLI_COMMAND__": f"{runner} {backend_file} --config example_output/preview.config.json",
        "__CHECK_DATE__": "UNRESOLVED",
        "__PAPER_URL__": "UNRESOLVED",
        "__CODE_URL__": "UNRESOLVED",
        "__CODE_CLASS__": "UNRESOLVED",
        "__COMMIT__": "UNRESOLVED",
        "__VERSION__": "UNRESOLVED",
        "__DATA_URL__": "UNRESOLVED",
        "__DATA_IDENTITY__": "UNRESOLVED",
        "__ACCESS_STATE__": "UNRESOLVED",
        "__PANEL_CODE__": "UNRESOLVED",
        "__REQUIRED_COLUMNS__": "UNRESOLVED",
        "__ROW_RULES__": "UNRESOLVED",
        "__CATEGORY_RULES__": "UNRESOLVED",
        "__TRANSFORMS__": "UNRESOLVED",
        "__METHOD__": "UNRESOLVED",
        "__MAPPINGS__": "UNRESOLVED",
        "__RANDOMNESS__": "UNRESOLVED",
    }
    mappings = {
        "README.md.template": "README.md",
        "backend_contract.json.template": "backend_contract.json",
        "source_manifest.json.template": "source_manifest.json",
        "package_list.txt.template": "package_list.txt",
        "sessionInfo.txt.template": "sessionInfo.txt",
        "SOURCE_MAP.md.template": "docs/SOURCE_MAP.md",
        "SCIENTIFIC_CONTRACT.md.template": "docs/SCIENTIFIC_CONTRACT.md",
        "METHOD.md.template": "docs/METHOD.md",
        "REPRODUCTION_NOTES.md.template": "docs/REPRODUCTION_NOTES.md",
        "example_input.README.md.template": "example_input/README.md",
        "report_style.css": "report_style.css",
    }
    if args.language == "Python":
        mappings.update({"main.py.template": "main.py", "plot.py.template": "plot.py"})
    else:
        mappings.update(
            {
                "main.R.template": "main.R",
                "plot.R.template": "plot.R",
            }
        )

    if args.delivery_profile == "compact":
        mappings = {k: v for k, v in mappings.items() if not v.startswith("docs/") and v not in {"source_manifest.json", "example_input/README.md"}}

    for template_name, relative_output in mappings.items():
        content = (source / template_name).read_text(encoding="utf-8")
        for old, new in replacements.items():
            content = content.replace(old, new)
        (destination / relative_output).write_text(content, encoding="utf-8")

    if args.language == "Python":
        for locale in ("cn", "en"):
            nb = _build_python_notebook(locale=locale, replacements=replacements)
            (destination / f"{stem}_{locale}.ipynb").write_text(
                json.dumps(nb, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

    if args.delivery_profile == "compact":
        path = destination / "backend_contract.json"
        contract = json.loads(path.read_text(encoding="utf-8"))
        contract["delivery_profile"] = "compact"
        if getattr(args, "manual_stem", None):
            contract["package_identity"]["manual_stem"] = stem
        contract["sources"] = {"state": "__CASE_SOURCE_RECORDS__"}
        path.write_text(json.dumps(contract, indent=2), encoding="utf-8")
        readme = destination / "README.md"
        readme.write_text(
            f"# {args.plot_family}\n\n"
            f"{args.paper} · {args.panel}\n\n"
            "## 运行示例\n\n"
            f"在解压后的包目录中运行 `{runner} {main_file}`。"
            "输入文件位于 `example_input/`，图形和结果表写入 `example_output/`。\n\n"
            f"需要调整参数时，编辑 `{main_file}` 中的分组设置，"
            f"或将覆盖值保存为 JSON 文件并运行 `{runner} {backend_file} --config settings.json`。\n\n"
            "## 文件说明\n\n"
            "中文和英文 HTML 手册说明输入字段、读图方法与复现范围。"
            "`backend_contract.json` 记录参数和文件约定。"
            "`package_list.txt` 和 `sessionInfo.txt` 列出依赖与运行环境。\n",
            encoding="utf-8",
        )
    if args.reference_package:
        css = args.reference_package.resolve() / "report_style.css"
        (destination / "report_style.css").write_bytes(css.read_bytes())
    if args.language == "R":
        for locale in ("cn", "en"):
            template = (source / f"Report_{locale}.Rmd.template").read_text(encoding="utf-8")
            header = template[:template.index("\n# ")]
            header = re.sub(r"(?m)^(?:author|subtitle):[^\n]*\n", "", header)
            header = header.replace('"__PLOT_FAMILY__"', json.dumps(args.plot_family, ensure_ascii=False))
            theme = template[template.index('<style id="omicsforge-report-reading-theme">'):]
            scripts = Path(__file__).resolve().parent
            behavior = (scripts / "parameter_rows.js").read_text(encoding="utf-8")
            css = (scripts / "compact_report.css").read_text(encoding="utf-8")
            theme = theme.replace("const raw = pre.textContent, data = omicsforgeParseParameterTable(raw);",
                                  behavior.strip())
            theme += '\n<style id="plotxy-preview-layout">\n' + css + "</style>"
            body = "\n\n".join(manual_sections(locale, False, replacements))
            report = destination / f"{stem}_{locale}.Rmd"
            report.write_text(header + body + "\n\n```{=html}\n" + theme.rstrip() + "\n```\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
