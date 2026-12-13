# User-driven repair patterns

This reference records reusable decisions from repeated paper-figure backend repairs. It is guidance for judgment, not a requirement to copy one figure's values.

## Author code, missing objects, and approximate examples

- Search the official article, caption/methods, Source Data, author repository and locked commit before writing a renderer. Record the exact function, line range, object and access state.
- If author code reads a plotted result object such as an RDS that is not distributed, keep an explicit author-object input mode. Do not fabricate that object from a screenshot, substitute unrelated public data, or silently fall back to random values.
- Use a coordinate-only approximate example only when the user explicitly accepts that delivery and does not require upstream analysis. Prefer vector PDF extraction over hand-invented points or random curves. Mark it `PUBLIC_RECONSTRUCTION` and distinguish display geometry from scientific observations. A later request for full analysis supersedes earlier permission for digitization; remove that mode from the active delivery when the user rejects it.
- A genuine independent object may be used outside the release to exercise the author-object interface. This validates the adapter, not the paper's result.
- Record the author repository license and the reference image's reuse boundary separately. Do not treat source-code MIT licensing as permission to redistribute a publisher figure.

## Compact package and reports

When a designated Heatmap-style example controls the delivery, reproduce its 15-section CN/EN outline and shared CSS. The sections are: purpose, task overview, directory, inputs, selection state, main parameters, CLI contract, outputs, generated/reference figures, intermediate tables, run instructions, dependencies/environment, randomness/fonts, integration, and self-check.

Use a compact user-facing root tree: README, main, plot, backend contract, bilingual Rmd/HTML, shared CSS, package/environment records, compact input, current outputs and reference. Do not add `docs/`, logs, debug images, trial plots, browser profiles, extracted test copies, stale success markers or unrelated plot families when the user requests the compact profile. Keep maintainer evidence outside the package. The output directory must contain exactly the declared current outputs.

Reports explain the figure before provenance qualifications. They must describe what each axis, layer, color, size, contour, label and legend means, then explain inputs, parameters and outputs. A source-status disclaimer cannot replace the figure tutorial.

## Parameters and frontend groups

Keep one `main.R`/`main.py` with editable grouped defaults and one stable `plot.R`/`plot.py` with reusable validation, transformation, rendering and export functions. Trace every exposed parameter through main, CLI/config, backend use, contract and both manuals. Expose only controls that have visible or scientific effects, and record invalidation scope.

Use stable group IDs suitable for compact tool controls. Separate input/mode, selection/order, points, semantic colors, labels/leaders, ridges/curves, axes, reference lines, legends, titles/fonts and export. Add visibility conditions for mode-specific parameters; do not expose a control the backend ignores. Distinguish display controls (`rerender_only`) from scientific changes (`recompute_science`) and figure-ready rebuilding.

## Visual calibration at the reference size

Compare the generated panel and reference at equal displayed pixel dimensions and inspect full composition plus claim-critical crops. Calibrate physical canvas size, margins, font family, font weight, legend samples, line widths and glyph sizes together; changing only DPI does not repair proportions.

Use one explicit font family for plot title, legend title, legend entries, axes, tick labels and annotations. Make text weight intentional: do not let a legend title or one axis silently use a different default face. Keep panel letters as an explicit parameter only when the target panel contains them or the user asks for them.

For a small panel, reduce canvas and text proportions together. Keep axis line width independently adjustable; it should remain visible at the final displayed size. If a large bubble lies near an axis, add named axis padding for its radius while preserving its measured coordinate. Never move the data point to make room.

## Labels and sparse highlights

Separate biological eligibility (all highlighted/circled rows) from annotation selection (the few rows that receive names). Keep all eligible rows in numerical outputs and expose an all/labeled outline mode. For dense plots, cap labels per semantic group, preserve user-selected/original markers, then balance above/below reference lines and spread candidates using deterministic normalized coordinates. Keep a collision threshold such as `max.overlaps` separate from the total label cap.

Every displayed label should have a visible leader when the style calls for leaders. Inspect rendered text and segment grobs at the actual device, because `min.segment.length=0` alone does not guarantee a visible segment. Use identity-keyed labels and reject ambiguous symbols.

## Ridge/density layers and style references

For a precomputed ridge layer, preserve the published contour vertices and row order; do not refit a density or invent observations. For an author-object mode, call the author's ridge function and use a coordinate viewport when limiting the display, rather than dropping rows through scale limits and changing a fitted density.

Expose ridge fill alpha, outline color, outline width, baseline color/width, height scale and x-axis padding. A reference style with translucent blue/pink fills and pale blue contours is a display adaptation; record it as `USER_MODIFIED_BASELINE` while freezing contours, rows and coordinates. Keep line color, point outline color and palette controls independent.

Provide named palette presets for user-authorized adaptations, including a paper palette and any requested soft palettes. Validate every hex color. Palette switching must preserve numerical tables and coordinates. If a publication's axis position and colorbar value disagree, store them as separate display fields and document the ambiguity instead of forcing one statistic.

## Verification and honest status

Run the current main, a serialized config replay, a direct CLI override, one invalid-input path and a fresh-copy run. Freeze accepted numerical tables during display-only changes and compare them after each repair. Render both manuals after the final plot change; statically check section count, image order, embedded images, wide tables and language parity. If browser inspection is unavailable or a UI tool stops before a reliable observation, record `not_run` rather than claiming PASS. Run the static package audit and record a SHA-256 for the release ZIP.


## Raw-data analysis when the plotted author object is missing

A result-object interface alone does not satisfy a request for data analysis. Establish which public files are raw counts, normalized expression, metadata, and gene sets before choosing the default analysis. Numerical integer checks reject fractional inputs but cannot prove raw-count provenance or detect rounded normalized values. Do not concatenate normalized expression from one cohort with raw counts from another to manufacture the published comparison.

If the exact comparison cannot be reconstructed but a real related cohort supports a useful workflow, use the actual defensible contrast only when the user accepts that scope. Make its cohort and contrast explicit in the plot title, contract and both manuals. Do not call a within-cohort paired change the original two-cohort interaction. Preserve an interface for genuine author results or genuine inputs for the full model, and specify the missing material.

For a count-to-GSEA backend, retain compact raw counts and metadata and implement expression filtering, library normalization, a full-rank design, an explicit contrast, gene-level statistics, ranked genes, GSEA, and author-compatible plot objects. Export scientific intermediate tables, normalization factors, design and the genuine result RDS. These are purposeful outputs, distinct from unnecessary runtime logs. Reject incomplete pairs and invalid count inputs. Compare extracted count values with the downloaded source, and verify rank formula, adjusted probabilities, core-gene counts and seeded fresh-copy replay.

Check installed scientific APIs rather than assuming compatibility across releases. GSEA implementations can change backend, method arguments and seed semantics; record actual versions and pass an explicit supported numeric seed. Inspect author plotting data fields before synchronizing panel order: dot and ridge layers may use different category column names. Match by stable pathway ID and verify the rendered row alignment. Typeset a statistical P symbol through a safe expression while preserving regular words and numbers.

For dot/ridge composites, inspect author factor levels before forcing shared row order: ggplot discrete levels run bottom-to-top, so reversing them can invert the author display. Separate selecting the smallest top_n statistics from the display direction, and let explicit identity order files take precedence. Verify Count mappings rather than inferring size from appearance; density height depends on core-rank distributions, joint bandwidth and panel scaling, not directly on Count or significance. A different biological contrast cannot be repaired by reordering or adjusting individual curves.

When author recounts are absent, check public processed-count resources before rebuilding large FASTQ collections. Prefer the same third-party counting pipeline for both cohorts instead of silently mixing counts from different methods. Validate returned GSM IDs, exclude incomplete pairs explicitly, preserve source values under one-to-one identifier mapping, and record pipeline/sample/version differences. A genuine reduced-sample public reanalysis should include actual plots, a reference comparison and full numerical outputs; label it separately from exact published reproduction. Software fixture execution alone does not satisfy a user request to see a real two-cohort plot.

When a user keeps one primary report workflow and adds an optional analysis branch, preserve the reference report grammar and primary figure/intermediate-table path. Document the extra branch through config, input/output locations and executable calls in integration notes; do not automatically add stitched multi-figure comparison layouts or promote the optional branch into the main preview. On request to restore the standard layout, remove redundant comparison-only artifacts from the compact release while preserving genuine analysis inputs and outputs.
