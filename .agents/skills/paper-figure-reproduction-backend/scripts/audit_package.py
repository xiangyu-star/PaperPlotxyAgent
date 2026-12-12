#!/usr/bin/env python3
"""Static release audit; it does not claim scientific or execution success."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


FORBIDDEN_PARTS = {
    "runtime", "__pycache__", ".pytest_cache", ".git", ".venv", "venv",
    "node_modules", "browser_profile", "user-data-dir",
}
FORBIDDEN_SUFFIXES = {".pyc", ".pyo", ".tmp", ".bak", ".zip"}
TEXT_SUFFIXES = {".md", ".py", ".r", ".rmd", ".ipynb", ".json", ".txt", ".toml", ".yaml", ".yml", ".css", ".html"}
ABSOLUTE_PATTERNS = [
    re.compile(r"[A-Za-z]:[\\/](?:Users|Documents and Settings)[\\/]", re.I),
    re.compile(r"/(?:home|Users)/[^/]+/"),
]
SECRET_PATTERNS = [
    re.compile(r"github_pat_[A-Za-z0-9_]+"),
    re.compile(r"ghp_[A-Za-z0-9]+"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
]
PLACEHOLDER = re.compile(r"__[A-Z][A-Z0-9_]+__")


def add(findings: list[dict], severity: str, code: str, path: str, detail: str = "") -> None:
    findings.append({"severity": severity, "code": code, "path": path, "detail": detail})


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("package", type=Path)
    parser.add_argument("--max-file-mb", type=float, default=100.0)
    args = parser.parse_args()
    root = args.package.resolve()
    findings: list[dict] = []
    if not root.is_dir():
        add(findings, "ERROR", "missing_package", str(root))
    else:
        required = ["README.md", "backend_contract.json", "example_input", "example_output"]
        for name in required:
            if not (root / name).exists():
                add(findings, "ERROR", "missing_required", name)
        contract_path = root / "backend_contract.json"
        try:
            contract = json.loads(contract_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            contract = {}
            add(findings, "ERROR", "invalid_contract", "backend_contract.json", str(exc))
        if not (root / "source_manifest.json").exists() and not contract.get("sources"):
            add(findings, "ERROR", "missing_source_records", "backend_contract.json")
        if contract.get("delivery_profile") in {"compact", "compact_reference"}:
            if (root / "docs").exists():
                add(findings, "ERROR", "unexpected_docs", "docs")
            expected = set(contract.get("required_outputs", []))
            output_dir = root / "example_output"
            actual = {p.name for p in output_dir.iterdir() if p.is_file()} if output_dir.exists() else set()
            if not expected or actual != expected:
                add(findings, "ERROR", "compact_output_set", "example_output", f"missing={sorted(expected-actual)} extra={sorted(actual-expected)}")
        mains = [p for p in (root / "main.py", root / "main.R") if p.is_file()]
        plots = [p for p in (root / "plot.py", root / "plot.R") if p.is_file()]
        if len(mains) != 1:
            add(findings, "ERROR", "entrypoint_count", ".", f"found {len(mains)}")
        if len(plots) != 1:
            add(findings, "ERROR", "backend_count", ".", f"found {len(plots)}")
        is_python = (root / "main.py").is_file() or (root / "plot.py").is_file()
        if is_python:
            cn_ipynbs = list(root.glob("*_cn.ipynb"))
            en_ipynbs = list(root.glob("*_en.ipynb"))
            if not cn_ipynbs or not en_ipynbs:
                add(findings, "ERROR", "missing_bilingual_ipynb", ".", "Python packages must include *_cn.ipynb and *_en.ipynb")
            for nb_file in cn_ipynbs + en_ipynbs:
                try:
                    nb_obj = json.loads(nb_file.read_text(encoding="utf-8"))
                    if not isinstance(nb_obj, dict) or not isinstance(nb_obj.get("cells"), list):
                        add(findings, "ERROR", "invalid_ipynb", nb_file.name, "Notebook JSON must contain a top-level 'cells' list")
                except (OSError, ValueError) as exc:
                    add(findings, "ERROR", "invalid_ipynb", nb_file.name, str(exc))
            stray_rmds = list(root.glob("*_cn.Rmd")) + list(root.glob("*_en.Rmd"))
            for rmd in stray_rmds:
                add(findings, "ERROR", "unexpected_rmd_in_python_package", rmd.name, "Use .ipynb for Python packages instead of .Rmd")
        else:
            if not list(root.glob("*_cn.Rmd")) or not list(root.glob("*_en.Rmd")):
                add(findings, "ERROR", "missing_bilingual_rmd", ".")
        cn_htmls = list(root.glob("*_cn.html"))
        en_htmls = list(root.glob("*_en.html"))
        if not cn_htmls or not en_htmls:
            add(findings, "ERROR", "missing_bilingual_html", ".")
        for html_file in cn_htmls + en_htmls:
            html_text = html_file.read_text(encoding="utf-8", errors="replace")
            if "omicsforge-report-reading-theme" not in html_text:
                add(findings, "ERROR", "missing_omicsforge_theme", html_file.name, "Rendered HTML must preserve the latest OmicsForge reading theme layer")
            if 'class="hero-note"' not in html_text and "class='hero-note'" not in html_text:
                add(findings, "ERROR", "missing_hero_note", html_file.name, "Rendered HTML must include a .hero-note callout inside Section 1 matching the PlotXY reference style")
            if 'class="hero-callout"' in html_text:
                add(findings, "ERROR", "invalid_callout_class", html_file.name, "Use class='hero-note' instead of unrecognized 'hero-callout'")
            summary_cards = html_text.count('class="summary-card"') + html_text.count("class='summary-card'")
            if 'class="summary-grid"' not in html_text or summary_cards < 4:
                add(findings, "ERROR", "missing_summary_grid", html_file.name, f"Rendered HTML must include a 4-card .summary-grid inside Section 1 (found {summary_cards} cards)")
            if 'class="figure-preview-panel"' not in html_text and "class='figure-preview-panel'" not in html_text:
                add(findings, "ERROR", "missing_figure_preview_panel", html_file.name, "Figure previews must be wrapped in .figure-preview-panel cards matching the GSEA reference style")
            toc_items = len(re.findall(r'class="[^"]*\btocify-item\b', html_text))
            toc_subs = len(re.findall(r'class="[^"]*\btocify-subheader\b', html_text))
            # R Markdown toc_float populates .tocify-item dynamically via JS from .section.level1 / .section.level2
            sec_l1 = len(re.findall(r'class="[^"]*\bsection level1\b', html_text))
            sec_l2 = len(re.findall(r'class="[^"]*\bsection level2\b', html_text))
            eff_items = max(toc_items, sec_l1)
            eff_subs = max(toc_subs, sec_l2)
            if 'id="TOC"' not in html_text or eff_items < 10 or eff_subs < 2:
                add(findings, "ERROR", "flat_or_incomplete_toc", html_file.name, f"TOC must have >=10 sections and >=2 H2 subsections (found items={eff_items}, sublevels={eff_subs})")
            hdr_end = html_text.find('<div id="header"')
            sec1_pos = html_text.find('class="section level1"')
            if hdr_end >= 0 and sec1_pos > hdr_end and "<table" in html_text[hdr_end:sec1_pos]:
                add(findings, "ERROR", "preamble_before_section1", html_file.name, "Do not place loose tables above Section 1; put .hero-note and .summary-grid inside Section 1")
            if "|-- " in html_text or "`-- " in html_text:
                add(findings, "ERROR", "ascii_directory_tree", html_file.name, "Use Unicode box-drawing characters (├──, └──, │) in directory trees matching GSEA_cn.html, not |-- / `--")
            h1_texts = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m)).strip() for m in re.findall(r"<h1\b(?![^>]*\btitle\b)[^>]*>(.*?)</h1>", html_text, re.S | re.I)]
            joined_h1 = " | ".join(h1_texts)
            if html_file.name.endswith("_cn.html"):
                required_cn_h1 = [
                    "目的", "图形任务概述", "目录结构", "核心输入文件", "参数区",
                    "命令行接口契约", "输出文件解释", "图形预览", "中间结果表",
                    "运行方式", "依赖与环境", "随机性和字体", "后续整理和调用说明", "最小自查清单",
                ]
                missing_h1 = [k for k in required_cn_h1 if k not in joined_h1]
                if missing_h1:
                    add(findings, "ERROR", "nonstandard_cn_section_titles", html_file.name, f"CN H1 titles must align with PlotXY GSEA blueprint; missing: {missing_h1}")
            elif html_file.name.endswith("_en.html"):
                joined_low = joined_h1.lower()
                required_en_h1 = [
                    "purpose", "task overview", "directory structure", "core input", "parameter",
                    "cli contract", "output file", "figure preview", "intermediate result",
                    "how to run", "dependencies", "randomness", "self-check",
                ]
                missing_h1 = [k for k in required_en_h1 if k not in joined_low]
                if missing_h1:
                    add(findings, "ERROR", "nonstandard_en_section_titles", html_file.name, f"EN H1 titles must align with PlotXY GSEA blueprint; missing: {missing_h1}")

        # Rich PlotXY parameter contract check (target 80-100 meaningful parameters)
        params_list = contract.get("parameters")
        if isinstance(params_list, list):
            if len(params_list) < 80:
                add(findings, "ERROR", "insufficient_parameter_coverage", "backend_contract.json", f"PlotXY backend must expose 80-100 meaningful user-configurable parameters across path/data/stats/layers/labels/tracks/layout/export (found {len(params_list)})")
            groups = {str(p.get("group") or "").strip() for p in params_list if isinstance(p, dict) and p.get("group")}
            if len(groups) < 5:
                add(findings, "ERROR", "insufficient_parameter_groups", "backend_contract.json", f"Parameters must be organized into >=5 semantic groups (found {sorted(groups)})")

        # Unified inner-package file naming conventions (aligned with PlotXY reference package)
        fig_ref_dir = root / "figure_ref"
        if fig_ref_dir.is_dir():
            ref_imgs = [p for p in fig_ref_dir.iterdir() if p.is_file() and p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".svg"}]
            for img in ref_imgs:
                if img.stem != "original_figure":
                    add(findings, "ERROR", "nonstandard_reference_filename", f"figure_ref/{img.name}", "Rename reference image to figure_ref/original_figure.<ext>")
        ex_in_dir = root / "example_input"
        if ex_in_dir.is_dir():
            if (ex_in_dir / "default_config.json").is_file():
                add(findings, "ERROR", "nonstandard_default_params_filename", "example_input/default_config.json", "Use example_input/default_params.json for unified parameter template naming")
        ex_out_dir = root / "example_output"
        if ex_out_dir.is_dir():
            for out_f in ex_out_dir.iterdir():
                if out_f.is_file() and out_f.name.startswith("preview_"):
                    add(findings, "ERROR", "nonstandard_preview_output_filename", f"example_output/{out_f.name}", "Use dot-prefixed preview.<role>.<ext> naming (e.g., preview.annotations.tsv) instead of preview_*")

        for path in root.rglob("*"):
            rel = path.relative_to(root).as_posix()
            if any(part.lower() in FORBIDDEN_PARTS for part in path.parts):
                add(findings, "ERROR", "forbidden_artifact", rel)
            if not path.is_file():
                continue
            if path.suffix.lower() in FORBIDDEN_SUFFIXES:
                add(findings, "ERROR", "forbidden_suffix", rel)
            size_mb = path.stat().st_size / (1024 * 1024)
            if size_mb > args.max_file_mb:
                add(findings, "WARNING", "large_file_review", rel, f"{size_mb:.1f} MiB")
            if path.suffix.lower() not in TEXT_SUFFIXES:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if PLACEHOLDER.search(text):
                add(findings, "ERROR", "unresolved_placeholder", rel)
            if any(pattern.search(text) for pattern in ABSOLUTE_PATTERNS):
                add(findings, "ERROR", "absolute_path", rel)
            if any(pattern.search(text) for pattern in SECRET_PATTERNS):
                add(findings, "ERROR", "possible_secret", rel)

    passed = not any(item["severity"] == "ERROR" for item in findings)
    result = {"audit_version": "2.0.0", "package": str(root), "passed": passed, "findings": findings}
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
