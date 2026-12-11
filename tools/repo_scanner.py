import json
import os
from pathlib import Path


# Figure ID variants
def generate_figure_variants(figure_id: str) -> list[str]:
    variants = [figure_id, figure_id.replace(" ", ""), figure_id.replace(" ", "_")]
    fig_lower = figure_id.lower()
    variants.append(fig_lower)
    variants.append(fig_lower.replace(" ", ""))
    variants.append(fig_lower.replace(" ", "_"))

    fig_upper = figure_id.upper()
    variants.append(fig_upper)
    variants.append(fig_upper.replace(" ", ""))

    compact = figure_id.replace("Figure ", "Fig").replace("figure ", "fig")
    variants.append(compact)
    variants.append(compact.replace(" ", ""))
    variants.append(compact.lower())

    if " " in figure_id:
        parts = figure_id.split()
        if len(parts) >= 2:
            panel = parts[-1]
            variants.append(f"panel_{panel.lower()}")
            variants.append(f"panel_{panel.upper()}")

    return list(set(v for v in variants if v))


PLOT_EXPORT_FUNCTIONS = [
    "ggsave",
    "pdf(",
    "png(",
    "svg(",
    "tiff(",
    "dev.copy",
    "dev.print",
    "savePlot",
]


def scan_repository(repo_path: str | Path) -> dict:
    repo_path = Path(repo_path).resolve()
    if not repo_path.exists():
        raise FileNotFoundError(f"Repository path does not exist: {repo_path}")

    result = {
        "code_files": [],
        "figure_term_matches": [],
        "candidate_entry_scripts": [],
        "plot_export_matches": [],
        "function_definitions": [],
        "function_calls": [],
        "source_dependencies": [],
        "data_files": [],
        "output_files": [],
    }

    for file_path in repo_path.rglob("*"):
        if not file_path.is_file():
            continue
        rel = file_path.relative_to(repo_path)
        ext = file_path.suffix.lower()

        if _is_code_file(ext):
            result["code_files"].append({
                "path": str(rel),
                "extension": ext,
                "size_bytes": file_path.stat().st_size,
            })

        if _is_data_file(ext):
            result["data_files"].append({
                "path": str(rel),
                "extension": ext,
                "size_bytes": file_path.stat().st_size,
            })

        if _is_image_file(ext):
            result["output_files"].append({
                "path": str(rel),
                "extension": ext,
            })

        if _is_code_file(ext):
            _scan_code_file(file_path, rel, result)

    result["candidate_entry_scripts"] = _find_entry_scripts(result["code_files"])
    return result


def save_scan_result(scan_result: dict, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(scan_result, f, indent=2, ensure_ascii=False)


def _is_code_file(ext: str) -> bool:
    return ext in {".r", ".rmd", ".qmd", ".py", ".ipynb"}


def _is_data_file(ext: str) -> bool:
    return ext in {".tsv", ".csv", ".txt", ".rds", ".rda", ".gmt", ".json", ".yaml", ".yml", ".xml"}


def _is_image_file(ext: str) -> bool:
    return ext in {".png", ".pdf", ".svg", ".tiff", ".tif", ".jpg", ".jpeg", ".webp"}


def _scan_code_file(file_path: Path, rel: Path, result: dict) -> None:
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except Exception:
        return

    for i, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        _check_figure_terms(stripped, rel, i, line, result)
        _check_plot_exports(stripped, rel, i, line, result)
        _check_function_definition(stripped, rel, i, line, result)
        _check_function_calls(stripped, rel, i, line, result)
        _check_source_calls(stripped, rel, i, line, result)


def _check_figure_terms(
    text: str, rel: Path, lineno: int, raw_line: str, result: dict
) -> None:
    text_lower = text.lower()
    for variant in generate_figure_variants("Figure 2A"):
        v_lower = variant.lower()
        if v_lower in text_lower:
            result["figure_term_matches"].append({
                "file_path": str(rel),
                "line_number": lineno,
                "matched_text": text[:120],
                "context": raw_line.strip()[:200],
                "match_type": "figure_reference",
                "variant": variant,
            })
            break


def _check_plot_exports(
    text: str, rel: Path, lineno: int, raw_line: str, result: dict
) -> None:
    for func in PLOT_EXPORT_FUNCTIONS:
        if func in text:
            result["plot_export_matches"].append({
                "file_path": str(rel),
                "line_number": lineno,
                "matched_text": text[:120],
                "context": raw_line.strip()[:200],
                "function": func.rstrip("("),
            })
            break


def _check_function_definition(
    text: str, rel: Path, lineno: int, raw_line: str, result: dict
) -> None:
    import re
    m = re.match(r"^(\w+)\s*<-\s*function\s*\(", text)
    if m:
        result["function_definitions"].append({
            "file_path": str(rel),
            "line_number": lineno,
            "function_name": m.group(1),
            "context": raw_line.strip()[:200],
        })


R_COMMON_FUNCTIONS = {
    "ggplot", "Heatmap", "draw", "plot", "source", "library", "require",
    "read.table", "read.csv", "read.delim", "read_tsv", "read_csv",
    "fread", "write.table", "write.csv", "saveRDS", "readRDS",
}


def _check_function_calls(
    text: str, rel: Path, lineno: int, raw_line: str, result: dict
) -> None:
    import re
    for func in R_COMMON_FUNCTIONS:
        pattern = r"\b" + re.escape(func) + r"\s*\("
        if re.search(pattern, text):
            result["function_calls"].append({
                "file_path": str(rel),
                "line_number": lineno,
                "function_name": func,
                "context": raw_line.strip()[:200],
            })
            break


def _check_source_calls(
    text: str, rel: Path, lineno: int, raw_line: str, result: dict
) -> None:
    import re
    m = re.search(r"source\s*\(\s*['\"]([^'\"]+)['\"]\s*\)", text)
    if m:
        result["source_dependencies"].append({
            "file_path": str(rel),
            "line_number": lineno,
            "source_target": m.group(1),
        })


def _find_entry_scripts(code_files: list[dict]) -> list[str]:
    candidates = []
    for f in code_files:
        name = Path(f["path"]).name.lower()
        if name in {"main.r", "run.r", "render.r", "make_figure.r", "figure.r"}:
            candidates.append(f["path"])
    if not candidates:
        for f in code_files:
            name = Path(f["path"]).name.lower()
            if f["extension"] == ".r" and "main" in name:
                candidates.append(f["path"])
    return candidates
