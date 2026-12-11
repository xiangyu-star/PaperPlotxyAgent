# paperplot-r-reconstructor

## Purpose
Reconstruct a raw R plotting script into a standardized, reusable R Figure Package that accepts user data.

## Input
- Figure image
- `figure_spec.json` — visual analysis
- Original R code (from source repo)
- Helper functions
- Example data
- `figure_code_map.json` — code mapping
- Golden example package (reference structure)
- Target output directory

## Process
1. Understand original data processing pipeline.
2. Preserve all scientific logic (filtering, normalization, transformations, clustering, ordering, statistical thresholds).
3. Remove hardcoded paths.
4. Parameterize global variables.
5. Parameterize data inputs.
6. Refactor original script into functions.
7. Split `main.R` (orchestration) and `plot.R` (core plotting).
8. Generate complete `backend_contract.json`.
9. Generate example input (subset of original data).
10. Generate example output (run with example input).
11. Generate README and documentation.
12. Generate `package_list.txt`.
13. Generate `sessionInfo.txt`.
14. Generate logs and intermediate files.
15. Run the generated package to verify it works.
16. Record unresolved questions.

## Output
A complete R Figure Package in the job's `reconstruction/` directory.

## Constraints
- Do NOT hardcode any paper-specific business logic into general tools/skills.
- The golden example is for structure reference only.
- All R code must be executable by `Rscript`.
- Use relative paths only.
