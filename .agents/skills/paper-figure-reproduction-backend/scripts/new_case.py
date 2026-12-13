#!/usr/bin/env python3
"""Copy the protected case scaffold and replace identity placeholders."""

from __future__ import annotations

import argparse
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


def _code_cell(source: str) -> dict:
    return {
        "cell_type": "code",
        "execution_count": None,
        "metadata": {},
        "outputs": [],
        "source": _to_nb_lines(source.strip() + "\n"),
    }


def _build_python_notebook(
    locale: str,
    replacements: dict[str, str],
    custom_headings: list[str] | None = None,
) -> dict:
    plot_family = replacements["__PLOT_FAMILY__"]
    paper = replacements["__PAPER_IDENTITY__"]
    panel = replacements["__FIGURE_PANEL__"]
    status = replacements["__STATUS__"]
    main_file = replacements["__MAIN_FILE__"]
    backend_file = replacements["__BACKEND_FILE__"]
    main_cmd = replacements["__MAIN_COMMAND__"]
    cli_cmd = replacements["__CLI_COMMAND__"]

    is_cn = locale == "cn"
    subtitle = (
        f"{paper} Fig. {panel} · Python 后端复现"
        if is_cn
        else f"{paper} Fig. {panel} · Python Backend Reproduction"
    )
    cells: list[dict] = []
    if custom_headings:
        for heading in custom_headings:
            cells.append(_md_cell(f"{heading}\n\n__CASE_CONTENT__"))
    elif is_cn:
        cells = [
            _md_cell(
                f"# 这份 Notebook 的目的\n\n"
                f"本 HTML 用于说明 `{plot_family}` 复现包的完整运行流程，覆盖 {paper} Fig. {panel} 的科学输入、作者代码映射、参数配置、绘图后端、输出结果与运行环境。__CASE_CONTENT__\n\n"
                f'<div class="hero-note">\n'
                f"推荐阅读顺序：先核对输入文件与参数区，再查看复现图、论文原图裁片和中间结果表，最后查看运行环境与最小自查清单。\n"
                f"</div>\n\n"
                f'<div class="summary-grid">\n'
                f'  <div class="summary-card"><span class="label">Plot type</span><span class="value">{plot_family}</span></div>\n'
                f'  <div class="summary-card"><span class="label">Entry script</span><span class="value">{main_file}</span></div>\n'
                f'  <div class="summary-card"><span class="label">Core script</span><span class="value">{backend_file}</span></div>\n'
                f'  <div class="summary-card"><span class="label">Outputs</span><span class="value">PNG, PDF, TSV</span></div>\n'
                f"</div>"
            ),
            _md_cell("# 图形任务概述\n\n__CASE_CONTENT__"),
            _md_cell("# 目录结构\n\n```text\n__CASE_TREE__\n```\n\n以下实时列出当前交付包中的文件清单："),
            _code_cell(
                "from pathlib import Path\n"
                "import pandas as pd\n\n"
                "root = Path('.')\n"
                "rows = [\n"
                "    {'file': p.relative_to(root).as_posix(), 'exists': p.is_file(), 'size_bytes': p.stat().st_size}\n"
                "    for p in sorted(root.rglob('*'))\n"
                "    if p.is_file() and '__pycache__' not in p.parts\n"
                "]\n"
                "pd.DataFrame(rows)"
            ),
            _md_cell(
                "# 核心输入文件\n\n"
                "## 输入文件总览\n\n__CASE_CONTENT__\n\n"
                "## 主输入表 `figure_ready.tsv`\n\n__CASE_CONTENT__\n\n"
                "## 默认参数配置 `default_params.json`\n\n__CASE_CONTENT__"
            ),
            _md_cell("# 选择与筛选规则\n\n__CASE_CONTENT__"),
            _md_cell(
                f"# {main_file} 参数区\n\n"
                "## 路径和文件参数\n\n__CASE_CONTENT__\n\n"
                "## 图形样式与导出参数\n\n__CASE_CONTENT__"
            ),
            _md_cell(
                f"# {backend_file} 命令行接口契约\n\n"
                "## 必需 CLI 参数\n\n__CASE_CONTENT__\n\n"
                "## 路径与配置约定\n\n__CASE_CONTENT__\n\n"
                f"## 示例命令\n\n```bash\n{cli_cmd}\n```"
            ),
            _md_cell("# 输出文件解释\n\n__CASE_CONTENT__"),
            _md_cell(
                "# 图形预览\n\n"
                "## 当前复现图\n\n"
                '<div class="figure-preview-panel">\n'
                '<div class="figure-preview-header">\n'
                '<span class="figure-preview-eyebrow">Preview · Reproduction</span>\n'
                "<h3>当前复现图</h3>\n"
                "<p>使用 <code>example_input</code> 中的真实官方数据与默认参数离线生成。</p>\n"
                "</div>\n"
                '<img src="example_output/preview.png" alt="当前复现图" class="figure-preview-image" />\n'
                "</div>\n\n"
                "## 论文原图裁片\n\n"
                '<div class="figure-preview-panel">\n'
                '<div class="figure-preview-header">\n'
                '<span class="figure-preview-eyebrow">Reference · Published Panel</span>\n'
                "<h3>论文原图裁片</h3>\n"
                "<p>仅作为视觉对照参考（<code>figure_ref/original_figure.png</code>），不参与科学计算。</p>\n"
                "</div>\n"
                '<img src="figure_ref/original_figure.png" alt="论文原图裁片" class="figure-preview-image" />\n'
                "</div>"
            ),
            _md_cell(
                "# 中间结果表\n\n"
                "## 关键统计与标注结果\n\n__CASE_CONTENT__\n\n"
                "## 数值核验摘要\n\n__CASE_CONTENT__"
            ),
            _md_cell(
                f"# 运行方式\n\n```bash\n{main_cmd}\n{cli_cmd}\n```\n\n__CASE_CONTENT__"
            ),
            _md_cell("# 依赖与环境\n\n`package_list.txt` 是最小依赖清单，`sessionInfo.txt` 是运行环境记录："),
            _code_cell(
                "from pathlib import Path\n"
                "for name in ('package_list.txt', 'sessionInfo.txt'):\n"
                "    p = Path(name)\n"
                "    if p.is_file():\n"
                "        print(f'=== {name} ===')\n"
                "        print(p.read_text(encoding='utf-8').strip())\n"
                "        print()"
            ),
            _md_cell("# 随机性和字体\n\n__CASE_CONTENT__"),
            _md_cell("# 后续整理和调用说明\n\n__CASE_CONTENT__"),
            _md_cell("# 最小自查清单\n\n以下为交付包关键文件实时存在性自查："),
            _code_cell(
                "from pathlib import Path\n"
                "import pandas as pd\n\n"
                "checks = [\n"
                f"    ('{main_file} exists', Path('{main_file}').is_file()),\n"
                f"    ('{backend_file} exists', Path('{backend_file}').is_file()),\n"
                "    ('example_input/default_params.json exists', Path('example_input/default_params.json').is_file()),\n"
                "    ('example_output/preview.png exists', Path('example_output/preview.png').is_file()),\n"
                "    ('example_output/preview.pdf exists', Path('example_output/preview.pdf').is_file()),\n"
                "    ('figure_ref/original_figure.png exists', Path('figure_ref/original_figure.png').is_file()),\n"
                "    ('backend_contract.json exists', Path('backend_contract.json').is_file()),\n"
                "    ('sessionInfo.txt exists', Path('sessionInfo.txt').is_file()),\n"
                "]\n"
                "pd.DataFrame(checks, columns=['check', 'passed'])"
            ),
        ]
    else:
        cells = [
            _md_cell(
                f"# Purpose of This Notebook\n\n"
                f"This HTML documents the complete workflow of the `{plot_family}` reproduction package for {paper} Fig. {panel}: scientific inputs, author-code mapping, parameters, plotting backend, outputs, and runtime environment. __CASE_CONTENT__\n\n"
                f'<div class="hero-note">\n'
                f"Recommended reading order: verify inputs and parameter blocks first, inspect the rendered figure, published reference crop, and result tables next, then review the runtime environment and self-check table.\n"
                f"</div>\n\n"
                f'<div class="summary-grid">\n'
                f'  <div class="summary-card"><span class="label">Plot type</span><span class="value">{plot_family}</span></div>\n'
                f'  <div class="summary-card"><span class="label">Entry script</span><span class="value">{main_file}</span></div>\n'
                f'  <div class="summary-card"><span class="label">Core script</span><span class="value">{backend_file}</span></div>\n'
                f'  <div class="summary-card"><span class="label">Outputs</span><span class="value">PNG, PDF, TSV</span></div>\n'
                f"</div>"
            ),
            _md_cell("# Plotting Task Overview\n\n__CASE_CONTENT__"),
            _md_cell("# Directory Structure\n\n```text\n__CASE_TREE__\n```\n\nLive file inventory of this delivery package:"),
            _code_cell(
                "from pathlib import Path\n"
                "import pandas as pd\n\n"
                "root = Path('.')\n"
                "rows = [\n"
                "    {'file': p.relative_to(root).as_posix(), 'exists': p.is_file(), 'size_bytes': p.stat().st_size}\n"
                "    for p in sorted(root.rglob('*'))\n"
                "    if p.is_file() and '__pycache__' not in p.parts\n"
                "]\n"
                "pd.DataFrame(rows)"
            ),
            _md_cell(
                "# Core Input Files\n\n"
                "## Input File Overview\n\n__CASE_CONTENT__\n\n"
                "## Primary Table `figure_ready.tsv`\n\n__CASE_CONTENT__\n\n"
                "## Default Parameters `default_params.json`\n\n__CASE_CONTENT__"
            ),
            _md_cell("# Selection and Filtering Rules\n\n__CASE_CONTENT__"),
            _md_cell(
                f"# {main_file} Parameter Reference\n\n"
                "## Path and File Parameters\n\n__CASE_CONTENT__\n\n"
                "## Styling and Export Parameters\n\n__CASE_CONTENT__"
            ),
            _md_cell(
                f"# {backend_file} CLI Contract\n\n"
                "## Required CLI Arguments\n\n__CASE_CONTENT__\n\n"
                "## Path and Config Conventions\n\n__CASE_CONTENT__\n\n"
                f"## Example Command\n\n```bash\n{cli_cmd}\n```"
            ),
            _md_cell("# Output File Explanation\n\n__CASE_CONTENT__"),
            _md_cell(
                "# Figure Preview\n\n"
                "## Current Reproduction\n\n"
                '<div class="figure-preview-panel">\n'
                '<div class="figure-preview-header">\n'
                '<span class="figure-preview-eyebrow">Preview · Reproduction</span>\n'
                "<h3>Current Reproduction</h3>\n"
                "<p>Generated offline from verified official data in <code>example_input</code> using default parameters.</p>\n"
                "</div>\n"
                '<img src="example_output/preview.png" alt="Current Reproduction" class="figure-preview-image" />\n'
                "</div>\n\n"
                "## Published Reference Crop\n\n"
                '<div class="figure-preview-panel">\n'
                '<div class="figure-preview-header">\n'
                '<span class="figure-preview-eyebrow">Reference · Published Panel</span>\n'
                "<h3>Published Reference Crop</h3>\n"
                "<p>Visual comparison reference only (<code>figure_ref/original_figure.png</code>); not a computational input.</p>\n"
                "</div>\n"
                '<img src="figure_ref/original_figure.png" alt="Published Reference Crop" class="figure-preview-image" />\n'
                "</div>"
            ),
            _md_cell(
                "# Intermediate Result Tables\n\n"
                "## Key Statistics and Labeled Points\n\n__CASE_CONTENT__\n\n"
                "## Numerical Verification Summary\n\n__CASE_CONTENT__"
            ),
            _md_cell(
                f"# How to Run\n\n```bash\n{main_cmd}\n{cli_cmd}\n```\n\n__CASE_CONTENT__"
            ),
            _md_cell("# Dependencies and Environment\n\n`package_list.txt` lists minimal dependencies and `sessionInfo.txt` records the execution environment:"),
            _code_cell(
                "from pathlib import Path\n"
                "for name in ('package_list.txt', 'sessionInfo.txt'):\n"
                "    p = Path(name)\n"
                "    if p.is_file():\n"
                "        print(f'=== {name} ===')\n"
                "        print(p.read_text(encoding='utf-8').strip())\n"
                "        print()"
            ),
            _md_cell("# Randomness and Fonts\n\n__CASE_CONTENT__"),
            _md_cell("# Downstream Integration and Maintenance\n\n__CASE_CONTENT__"),
            _md_cell("# Minimal Self-Check\n\nLive existence check for required delivery files:"),
            _code_cell(
                "from pathlib import Path\n"
                "import pandas as pd\n\n"
                "checks = [\n"
                f"    ('{main_file} exists', Path('{main_file}').is_file()),\n"
                f"    ('{backend_file} exists', Path('{backend_file}').is_file()),\n"
                "    ('example_input/default_params.json exists', Path('example_input/default_params.json').is_file()),\n"
                "    ('example_output/preview.png exists', Path('example_output/preview.png').is_file()),\n"
                "    ('example_output/preview.pdf exists', Path('example_output/preview.pdf').is_file()),\n"
                "    ('figure_ref/original_figure.png exists', Path('figure_ref/original_figure.png').is_file()),\n"
                "    ('backend_contract.json exists', Path('backend_contract.json').is_file()),\n"
                "    ('sessionInfo.txt exists', Path('sessionInfo.txt').is_file()),\n"
                "]\n"
                "pd.DataFrame(checks, columns=['check', 'passed'])"
            ),
        ]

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
                "subtitle": subtitle,
                "author": "PlotXY figure reproduction",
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
    parser.add_argument("--language", choices=["Python", "R"], required=True)
    parser.add_argument("--status", default="SOURCE_READY")
    parser.add_argument("--figure-ready-file", default="figure_ready.tsv")
    parser.add_argument("--delivery-profile", choices=["compact", "evidence"], default="evidence")
    parser.add_argument("--reference-package", type=Path)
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


def reference_headings(text: str, python: bool = False) -> list[str]:
    # Do not transfer code comments or reference-specific inputs and analyses.
    prose = re.sub(r"(?ms)^(`{3,}|~{3,})[^\n]*\n.*?^\1[ \t]*$", "", text)
    headings = re.findall(r"^#{1,2} .+$", prose, re.M)
    if python:
        headings = [h.replace("main.R", "main.py").replace("plot.R", "plot.py")
                    .replace("Rmd", "Notebook") for h in headings]
    return headings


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
    destination = args.destination.resolve()
    if destination.exists():
        raise SystemExit(f"Destination already exists: {destination}")
    if not source.is_dir():
        raise SystemExit(f"Protected template missing: {source}")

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
                "Report_cn.Rmd.template": f"{args.plot_family}_cn.Rmd",
                "Report_en.Rmd.template": f"{args.plot_family}_en.Rmd",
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
            (destination / f"{args.plot_family}_{locale}.ipynb").write_text(
                json.dumps(nb, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

    if args.delivery_profile == "compact":
        path = destination / "backend_contract.json"
        contract = json.loads(path.read_text(encoding="utf-8"))
        contract["delivery_profile"] = "compact"
        contract["sources"] = {"state": "__CASE_SOURCE_RECORDS__"}
        path.write_text(json.dumps(contract, indent=2), encoding="utf-8")
        readme = destination / "README.md"
        readme.write_text(f"# {args.plot_family} — {args.paper} {args.panel}\n\nRun `{runner} {main_file}` after replacing scaffold placeholders. Read the bilingual manuals for input schema, figure interpretation and the backend interface. Sources and scientific rules belong in `backend_contract.json` for this compact profile. Keep maintainer execution evidence outside the end-user package.\n", encoding="utf-8")
    if args.reference_package:
        reference = args.reference_package.resolve()
        css = reference / "report_style.css"
        if not css.is_file():
            raise SystemExit("Reference CSS missing")
        (destination / "report_style.css").write_bytes(css.read_bytes())
        for language in ("cn", "en"):
            ipynb_candidates = list(reference.glob(f"*_{language}.ipynb"))
            rmd_candidates = list(reference.glob(f"*_{language}.Rmd"))
            if args.language == "Python":
                headings: list[str] = []
                if len(ipynb_candidates) == 1:
                    ref_nb = json.loads(ipynb_candidates[0].read_text(encoding="utf-8"))
                    for cell in ref_nb.get("cells", []):
                        if cell.get("cell_type") == "markdown":
                            src = "".join(cell.get("source", []))
                            headings.extend(reference_headings(src, python=True))
                elif len(rmd_candidates) == 1:
                    content = rmd_candidates[0].read_text(encoding="utf-8")
                    headings = reference_headings(content, python=args.language == "Python")
                else:
                    raise SystemExit(f"Expected one reference {language} .ipynb or .Rmd")
                nb = _build_python_notebook(locale=language, replacements=replacements, custom_headings=headings or None)
                (destination / f"{args.plot_family}_{language}.ipynb").write_text(
                    json.dumps(nb, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8",
                )
            else:
                if len(rmd_candidates) != 1:
                    raise SystemExit(f"Expected one reference {language} Rmd")
                content = rmd_candidates[0].read_text(encoding="utf-8")
                headings = reference_headings(content, python=args.language == "Python")
                # Preserve section hierarchy, not another case's scientific text/code.
                outline = "\n\n".join(h + "\n\n__CASE_CONTENT__" for h in headings)
                report = destination / f"{args.plot_family}_{language}.Rmd"
                header = content.split("---", 2)[1]
                header = re.sub(r"(?m)^title:.*$", "title: " + json.dumps(args.plot_family), header)
                baseline = (source / f"Report_{language}.Rmd.template").read_text(encoding="utf-8")
                theme = baseline[baseline.index('<style id="omicsforge-report-reading-theme">'):]
                report.write_text("---\n" + header + "---\n\n" + outline + "\n\n" + theme, encoding="utf-8")

    print(destination)
    print("Adapt every placeholder and case-specific contract before execution.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
