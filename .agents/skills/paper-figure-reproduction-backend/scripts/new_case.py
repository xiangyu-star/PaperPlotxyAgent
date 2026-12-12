#!/usr/bin/env python3
"""Copy the protected case scaffold and replace identity placeholders."""

from __future__ import annotations

import argparse
import json
import re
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
                f"本文档说明 {paper} Fig. {panel} 的完整 Python 后端交付：科学输入、作者代码映射、用户参数、绘图接口、当前输出、运行环境与验证证据。__CASE_CONTENT__\n\n"
                f'<div class="hero-note">推荐阅读顺序：先核对任务与输入，再查看参数和后端接口，最后比较生成图、参考图和验证结果。</div>\n\n'
                f'<div class="summary-grid">\n'
                f'  <div class="summary-card"><span class="label">Plot type</span><span class="value">{plot_family}</span></div>\n'
                f'  <div class="summary-card"><span class="label">Figure</span><span class="value">Fig. {panel}</span></div>\n'
                f'  <div class="summary-card"><span class="label">Entry</span><span class="value">{main_file}</span></div>\n'
                f'  <div class="summary-card"><span class="label">Status</span><span class="value">{status}</span></div>\n'
                f'</div>'
            ),
            _md_cell("# 图形任务概述\n\n__CASE_CONTENT__"),
            _md_cell("# 目录结构\n\n以下实时列出当前交付包中的文件清单："),
            _code_cell(
                "from pathlib import Path\n"
                "import pandas as pd\n\n"
                "root = Path('.')\n"
                "rows = [\n"
                "    {'file': p.relative_to(root).as_posix(), 'size_bytes': p.stat().st_size}\n"
                "    for p in sorted(root.rglob('*'))\n"
                "    if p.is_file() and '__pycache__' not in p.parts\n"
                "]\n"
                "pd.DataFrame(rows)"
            ),
            _md_cell("# 核心输入文件\n\n__CASE_CONTENT__"),
            _md_cell(f"# {main_file} 参数区\n\n__CASE_CONTENT__"),
            _md_cell(f"# {backend_file} 命令行接口契约\n\n```bash\n{cli_cmd}\n```\n\n__CASE_CONTENT__"),
            _md_cell("# 输出文件解释\n\n__CASE_CONTENT__"),
            _md_cell(
                "# 图形预览\n\n"
                "## 当前生成图\n\n"
                "![当前生成图](example_output/preview.png)\n\n"
                "## 当前最佳参考图\n\n"
                "__CASE_REFERENCE_IMAGE__"
            ),
            _md_cell("# 中间结果表\n\n__CASE_CONTENT__"),
            _md_cell(
                f"# 运行方式\n\n```bash\n{main_cmd}\n{cli_cmd}\n```\n\n__CASE_CONTENT__"
            ),
            _md_cell("# 依赖与环境\n\n以下展示当前交付包锁定的 Python 依赖与运行环境信息："),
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
                "    ('example_input exists', Path('example_input').is_dir()),\n"
                "    ('preview PNG exists', Path('example_output/preview.png').is_file()),\n"
                "    ('preview PDF exists', Path('example_output/preview.pdf').is_file()),\n"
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
                f"This document describes the complete Python backend delivery for {paper} Fig. {panel}: scientific inputs, author-code mapping, user parameters, plotting interface, current outputs, runtime environment, and verification evidence. __CASE_CONTENT__\n\n"
                f'<div class="hero-note">Recommended reading order: verify the task and inputs first, review parameters and the backend interface next, then inspect the rendered figure, reference figure, and verification results.</div>\n\n'
                f'<div class="summary-grid">\n'
                f'  <div class="summary-card"><span class="label">Plot type</span><span class="value">{plot_family}</span></div>\n'
                f'  <div class="summary-card"><span class="label">Figure</span><span class="value">Fig. {panel}</span></div>\n'
                f'  <div class="summary-card"><span class="label">Entry</span><span class="value">{main_file}</span></div>\n'
                f'  <div class="summary-card"><span class="label">Status</span><span class="value">{status}</span></div>\n'
                f'</div>'
            ),
            _md_cell("# Figure Task Overview\n\n__CASE_CONTENT__"),
            _md_cell("# Directory Structure\n\nLive file inventory of this delivery package:"),
            _code_cell(
                "from pathlib import Path\n"
                "import pandas as pd\n\n"
                "root = Path('.')\n"
                "rows = [\n"
                "    {'file': p.relative_to(root).as_posix(), 'size_bytes': p.stat().st_size}\n"
                "    for p in sorted(root.rglob('*'))\n"
                "    if p.is_file() and '__pycache__' not in p.parts\n"
                "]\n"
                "pd.DataFrame(rows)"
            ),
            _md_cell("# Core Input Files\n\n__CASE_CONTENT__"),
            _md_cell(f"# {main_file} Parameter Reference\n\n__CASE_CONTENT__"),
            _md_cell(f"# {backend_file} CLI Contract\n\n```bash\n{cli_cmd}\n```\n\n__CASE_CONTENT__"),
            _md_cell("# Output File Explanation\n\n__CASE_CONTENT__"),
            _md_cell(
                "# Figure Preview\n\n"
                "## Generated Figure\n\n"
                "![Generated Figure](example_output/preview.png)\n\n"
                "## Best Available Reference Figure\n\n"
                "__CASE_REFERENCE_IMAGE__"
            ),
            _md_cell("# Intermediate Result Tables\n\n__CASE_CONTENT__"),
            _md_cell(
                f"# How to Run\n\n```bash\n{main_cmd}\n{cli_cmd}\n```\n\n__CASE_CONTENT__"
            ),
            _md_cell("# Dependencies and Environment\n\nPinned Python packages and session metadata for this package:"),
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
                "    ('example_input exists', Path('example_input').is_dir()),\n"
                "    ('preview PNG exists', Path('example_output/preview.png').is_file()),\n"
                "    ('preview PDF exists', Path('example_output/preview.pdf').is_file()),\n"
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
                            headings.extend(re.findall(r"^#{1,2} .+$", src, re.M))
                elif len(rmd_candidates) == 1:
                    content = rmd_candidates[0].read_text(encoding="utf-8")
                    headings = re.findall(r"^#{1,2} .+$", content, re.M)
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
                headings = re.findall(r"^#{1,2} .+$", content, re.M)
                # Preserve section hierarchy, not another case's scientific text/code.
                outline = "\n\n".join(h + "\n\n__CASE_CONTENT__" for h in headings)
                report = destination / f"{args.plot_family}_{language}.Rmd"
                header = content.split("---", 2)[1]
                baseline = (source / f"Report_{language}.Rmd.template").read_text(encoding="utf-8")
                theme = baseline[baseline.index('<style id="omicsforge-report-reading-theme">'):]
                report.write_text("---\n" + header + "---\n\n" + outline + "\n\n" + theme, encoding="utf-8")

    print(destination)
    print("Adapt every placeholder and case-specific contract before execution.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
