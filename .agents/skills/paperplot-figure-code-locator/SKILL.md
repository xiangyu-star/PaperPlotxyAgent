# paperplot-figure-code-locator

## Purpose
Locate the entry script, primary plot function, helper functions, input data files, and output statements corresponding to a specific Figure from a GitHub repository.

## Input
- Figure ID (e.g., "Figure 2A")
- Repository path (local clone path)
- Repository scan result (`repository_scan.json`)
- Figure spec (`figure_spec.json`) — optional

## Process
1. Read `repository_scan.json` to get candidate files.
2. Filter files with figure term matches.
3. Identify entry scripts (main.R, run.R, etc.).
4. Trace `source()` calls to find dependencies.
5. Find plot export calls (ggsave, pdf, png, etc.).
6. Identify function definitions relevant to the figure.
7. Cross-reference with `figure_spec.json` to match plot types.
8. Return structured mapping.

## Output
Write `analysis/figure_code_map.json` in the job directory.

## Notes
- The scan result is from `repo_scanner.py` — do NOT re-scan from scratch.
- Confidence should reflect how certain the mapping is.
- Uncertain matches should be listed in `uncertainties`.
