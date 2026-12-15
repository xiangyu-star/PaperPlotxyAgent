# Visual, report and release gates

## Visual audit

Compare generated and reference at equal pixel dimensions. Inspect full composition and claim-critical crops: axes/ticks, legends/color bars, labels, dense overlaps, annotation geometry and panel spacing. Record reference identity and whether comparison is exact, approximate or style-only.

Classify each mismatch:

- scientific: values, order, categories, filtering, statistics;
- rendering: color, glyph, line, font, label geometry, layer order;
- export: canvas, crop, DPI, padding, embedded font;
- reference uncertainty: crop, compression, publisher assembly, unavailable layer.

Scientific mismatch returns to source/contract/input. Rendering/export mismatch is repaired with the scientific layer frozen. After two unsuccessful eye-tuned iterations, calculate anchor positions, bounding boxes, angles, overlap or pixel distances.

For independently reconstructed data, compare the current input with its own outputs first. Verify each selected identity, group, direction and count as applicable. Check actual PDF text and the rendered view separately. Counts alone cannot establish correct placement or visibility. Include a clear note in the manual when the population or statistic differs from the authors' result.

Do not penalize warranted differences in membership, relative sector widths, mark density or independent test values as drawing defects. Check the encoding of individual marks and the rules that allocate positions. A dropped layer, hidden required label, reversed direction, clipping or unreadable type is still a rendering defect. A group lost in a join is an input error. A missing public result must never be recreated by copying the visible significance symbol.

Circular plots require dedicated checks: outer labels remain upright and tangent-consistent; category labels are centered at arc midpoints and follow the band; per-sector correction is a named parameter; center overlap labels use explicit geometry. Never alter gene/category order to create room.

## Report grammar

Match the [GSEA profile](gsea-report-alignment.md) in both languages. The 14 top-level headings, chart order and parameter identities must agree. Translate their explanations. Chapter 8 contains the output list and two labeled, unframed figures in one column. Chapters 13 and 14 contain the interface table and computed checks respectively.

Case content replaces template prose. Preview 6–10 rows and about 4–8 audit-critical columns; keep full wide tables on disk. Rmd reads current evidence and must not rerun expensive acquisition/analysis. Use self-contained HTML when practical.

Knit success is not layout success. Open both HTML files and check the TOC, all text, wide tables, code blocks, generated/reference images, mobile width, stale image references, clipping and overlap. Fix report layout in Rmd/CSS; fix plot text in plotting code, not CSS.

## Release gates

1. Run current main.
2. Replay the serialized config through the backend.
3. Confirm current evidence externally for compact delivery and the declared staged output set; confirm success-last only for an evidence profile.
4. Complete equal-size visual audit.
5. Render and browser-inspect CN/EN HTML.
6. Run static package audit.
7. Copy/extract to a fresh directory and repeat routine run, replay and report render.
8. Scan for runtime, cache, absolute paths, credentials, stale/internal artifacts and oversized unjustified files.
9. Build one ZIP from the validated copy and record SHA-256.

Any skipped gate is `not_run`. Public `COMPLETE` requires all gates. Store screenshots, overlays, comparison images, probes, audit output, browser profiles and fresh-extraction working copies in repository-level validation, not the end-user ZIP.


### Small panels and glyph clearance

Calibrate font sizes, legend samples and contour widths at the same displayed height as the reference; adjusting only export DPI does not correct physical proportions. Keep one font family and intentional text weights across plot titles, legend titles, legend entries and axes. For a large bubble near zero, reserve axis expansion for its radius instead of changing the measured x value. Expose that padding when the backend is intended for a tool. For precomputed ridge coordinates, do not refit density; for the author KDE mode, crop with a coordinate viewport rather than dropping data through scale limits, which changes the estimated density.
