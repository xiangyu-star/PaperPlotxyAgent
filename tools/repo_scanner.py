import json
import re
from pathlib import Path


def generate_figure_variants(figure_id: str) -> list[str]:
    """Keep panel case in labels while matching common figure and filename forms."""
    variants = [figure_id, figure_id.replace(" ", ""), figure_id.replace(" ", "_")]
    match = re.search(r"(?i)(s?[0-9]+[a-z]?)$", figure_id.strip())
    if match:
        panel = match.group(1)
        prefix = figure_id[:match.start()].lower()
        if "extended" in prefix or "edfig" in prefix:
            variants.extend([f"Extended Data Fig. {panel}", f"EDFig{panel}", f"Fig.s{panel}", f"Extended Data Figure {panel}"])
        elif "supp" in prefix or panel.lower().startswith("s"):
            panel = panel.lstrip("Ss")
            variants.extend([f"Supplementary Figure {panel}", f"Fig. S{panel}", f"FigS{panel}"])
        else:
            variants.extend([f"Fig. {panel}", f"Fig{panel}", f"Figure {panel}", f"panel_{panel}"])
    return list(dict.fromkeys(v for item in variants for v in (item, item.lower(), item.upper()) if v))


_FIGURE = re.compile(
    r"(?<![a-z0-9])(?:(?P<kind>extended[ ._-]*data|ed|supp(?:lementary|lemental)?)[ ._-]*)?"
    r"(?:fig(?:ure)?|panel)[ ._-]*(?P<s>s[ ._-]*)?(?P<number>\d+)(?P<panel>(?:[ _-]?[a-z])?)(?![a-z0-9])",
    re.I,
)


def figure_key(figure_id: str) -> tuple[str, int, str] | None:
    match = _FIGURE.search(figure_id) or _FIGURE.fullmatch("Fig " + figure_id.strip())
    if not match:
        return None
    return _figure_match_key(match)


def figure_filename_token(figure_id: str) -> str:
    """Use published panel case and one prefix. Never collapse a panel range to its first panel."""
    label = figure_id.strip()
    match = _FIGURE.fullmatch(label) or _FIGURE.fullmatch("Fig " + label)
    if not match:
        return ""
    family, number, _ = _figure_match_key(match)
    prefix = {"main": "Fig", "extended": "EDFig", "supplement": "FigS"}[family]
    return f"{prefix}{number}{match['panel'].lstrip(' _-')}"


def _figure_match_key(match: re.Match) -> tuple[str, int, str]:
    kind = (match["kind"] or "").lower()
    if kind.startswith("e"):
        family = "extended"
    elif kind or match["s"]:
        family = "supplement"
    else:
        family = "main"
    return family, int(match["number"]), match["panel"].lstrip(" _-").lower()


def find_figure(text: str, target: tuple[str, int, str] | None, *, path: bool = False,
                source: Path | None = None) -> re.Match | None:
    family = None
    if path or source:
        # Authors sometimes reuse supplementary numbering within explicitly
        # labelled Extended Data folders. Bare S names remain ambiguous.
        for directory in re.split(r"[/\\]", text if path else str(source))[:-1]:
            if re.match(r"(?i)^extended[ ._-]*data(?:$|[ ._-]|fig)", directory):
                family = "extended"
            elif re.match(r"(?i)^supp(?:lemental|lementary)?(?:$|[ ._-]|fig)", directory):
                family = "supplement"
    for match in _FIGURE.finditer(text):
        key = _figure_match_key(match)
        if family and not match["kind"] and (path or match["s"]):
            key = (family, *key[1:])
        if target is None or (target[:2] == key[:2] and (not target[2] or target[2] == key[2])):
            return match
    return None


PLOT_EXPORT_FUNCTIONS = [
    "ggsave",
    "savefig(",
    "pdf(",
    "png(",
    "svg(",
    "tiff(",
    "dev.copy",
    "dev.print",
    "savePlot",
]


def scan_repository(repo_path: str | Path, figure_id: str = "") -> dict:
    repo_path = Path(repo_path).resolve()
    if not repo_path.exists():
        raise FileNotFoundError(f"Repository path does not exist: {repo_path}")

    result = {
        "code_files": [],
        "figure_term_matches": [],
        "figure_file_matches": [],
        "candidate_entry_scripts": [],
        "plot_export_matches": [],
        "function_definitions": [],
        "function_calls": [],
        "source_dependencies": [],
        "data_files": [],
        "output_files": [],
    }

    target = figure_key(figure_id)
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

        if _is_data_file(Path(file_path.stem).suffix.lower() if ext == ".gz" else ext):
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
            if find_figure(str(rel), target, path=True):
                result["figure_file_matches"].append(str(rel))
            _scan_code_file(file_path, rel, result, target)

    result["candidate_entry_scripts"] = _find_entry_scripts(result["code_files"])
    return result


def save_scan_result(scan_result: dict, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(scan_result, f, indent=2, ensure_ascii=False)


def _is_code_file(ext: str) -> bool:
    return ext in {".r", ".rmd", ".qmd", ".py", ".ipynb"}


def _is_data_file(ext: str) -> bool:
    return ext in {".tsv", ".csv", ".txt", ".rds", ".rda", ".rdata", ".xlsx", ".h5ad", ".mtx", ".gmt", ".json", ".yaml", ".yml", ".xml"}


def _is_image_file(ext: str) -> bool:
    return ext in {".png", ".pdf", ".svg", ".tiff", ".tif", ".jpg", ".jpeg", ".webp"}


def _scan_code_file(file_path: Path, rel: Path, result: dict, target: tuple[str, int, str] | None) -> None:
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            if file_path.suffix.lower() == ".ipynb":
                # Saved notebook outputs can contain megabytes of encoded figures.
                # Search only source cells, retaining cell IDs for navigation.
                cells = json.load(f).get("cells", [])
                for index, cell in enumerate(cells, 1):
                    for number, line in enumerate("".join(cell.get("source", [])).splitlines(), 1):
                        before = len(result["figure_term_matches"])
                        _check_figure_terms(line, rel, number, line, result, target)
                        if before < len(result["figure_term_matches"]):
                            result["figure_term_matches"][-1]["cell_number"] = index
                        if cell.get("cell_type") == "code" and not line.strip().startswith("#"):
                            _check_plot_exports(line, rel, number, line, result)
                return
            lines = f.readlines()
    except Exception:
        return

    for i, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped:
            continue

        _check_figure_terms(stripped, rel, i, line, result, target)
        if stripped.startswith("#"):
            continue
        _check_plot_exports(stripped, rel, i, line, result)
        _check_function_definition(stripped, rel, i, line, result)
        _check_function_calls(stripped, rel, i, line, result)
        _check_source_calls(stripped, rel, i, line, result)


def _check_figure_terms(
    text: str, rel: Path, lineno: int, raw_line: str, result: dict, target: tuple[str, int, str] | None
) -> None:
    match = find_figure(text, target, source=rel)
    if match:
        result["figure_term_matches"].append({
            "file_path": str(rel), "line_number": lineno,
            "matched_text": text[:120], "context": raw_line.strip()[:200],
            "match_type": "figure_reference", "variant": match.group(),
        })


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
        if name in {"main.py", "run.py", "plot.py", "main.r", "run.r", "render.r", "make_figure.r", "figure.r"}:
            candidates.append(f["path"])
    if not candidates:
        for f in code_files:
            name = Path(f["path"]).name.lower()
            if f["extension"] == ".r" and "main" in name:
                candidates.append(f["path"])
    return candidates
