# paperplot-validation-critic

## Purpose
Review the generated R Figure Package for scientific fidelity, visual structure, publication quality, and engineering quality. Produce a structured validation report with actionable repair suggestions.

## Input
- Original figure image
- Generated figure image
- `figure_spec.json` — original visual analysis
- Generated R package directory
- `run_report.json` — execution results
- `package_validation.json` — engineering validation

## Dimensions to Check

### Scientific Logic
- Data filtering consistency
- Normalization consistency
- Transformation consistency
- Clustering consistency
- Ordering consistency
- Statistical threshold consistency
- Intermediate data reasonableness

### Visual Structure
- Panel count
- Layers
- Axes
- Legends
- Annotations
- Layout
- Colors
- Labels
- Aspect ratio

### Publication Quality
- Font readability
- Label overlap
- Color scheme
- Resolution
- Vector output
- White space
- Legend hierarchy

### Engineering Quality
- User data replaceable
- No absolute paths
- Clear error messages
- Complete logs
- Complete contract
- Example reproducible

## Output
Write `validation/validation_report.json` and `validation/validation_summary.md` in the job directory.

## Repair Suggestions
Each issue must include:
- issue_id (e.g., "SCI-001")
- category (scientific_fidelity, visual_structure, publication_quality, engineering_quality)
- severity (critical, major, minor, suggestion)
- observed
- expected
- target_file
- suggested_action
