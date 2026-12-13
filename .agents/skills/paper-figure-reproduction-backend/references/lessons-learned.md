# Lessons learned from completed cases

## Cross-case lessons

- Source mapping before plotting prevents the most expensive rework.
- A small Figure-ready object is often the correct delivery boundary, not a compromise, if derivation and identity are explicit.
- File trees are role contracts. Empty docs, unnecessary preparation and whole notebooks reduce clarity.
- User parameters are valuable only when their scientific/display effect and invalidation scope are visible end to end.
- Current execution evidence and a last-written success marker are more reliable than narrative claims.
- HTML must be re-rendered and visually inspected after plot changes; otherwise it may preserve stale images or hide text.

## Projected velocity field pattern

The upstream processed H5AD was very large, while routine rendering needed a compact plot-ready H5AD containing identities, coordinates and projected fields. The successful package excluded the upstream matrix and acquisition code, documented exact upstream identity, and kept only the compact real input. Use this pattern when the scientific projection is already frozen and routine users only need display controls.

## Ternary probability pattern

Author inputs were multiple large H5AD files, but the Figure-ready probabilities were small. Because rebuilding those probabilities remained a legitimate user need, the package retained one preparation script while routine main/plot used only the compact TSV. Use this pattern when preparation is stable, documented and materially useful—not merely because a template has a prepare folder.

## Circular heatmap pattern

The final package removed preparation scripts and source CSVs that routine users did not need. Acceptance depended on label geometry more than approximate overall resemblance: outer genes needed upright tangential orientation; category labels needed curved/arc-centered placement; center overlap counts needed explicit coordinates; small font-weight details mattered. Repeated manual angle tweaks were inferior to explicit geometry and named per-sector offsets. The report also had to be regenerated after each figure update.

For circular plots:

- validate label orientation at multiple sectors;
- calculate arc midpoint and tangent direction;
- expose radii, font sizes, band limits and justified sector offsets;
- keep gene/category order frozen;
- inspect text bounding boxes and center overlaps at final export size;
- test the actual HTML, not only the PNG.

## Failed or superseded patterns

- Generic or scientifically inaccurate plot-family names create downstream confusion; use a semantic English name consistently across files and reports.
- A visually dense validation directory can collect browser profiles, caches and temporary screenshots; isolate temporary browser state and retain only evidence with an audit purpose.
- Reusing a previous HTML without re-knit produces a formally present but incorrect manual.
- Boilerplate six-field sections on every file make documentation longer without improving decisions; apply the checklist only to meaningful interfaces and inputs.

## Example-aligned compact heatmap pattern

When a selected example controls the delivery, read [reference-package alignment](reference-package-alignment.md). The Figure 6b repair demonstrated that exact CSS reuse did not preserve the instructional outline; source disclaimers displaced figure interpretation, and generic evidence storage overfilled the release. Extract the reference hierarchy and file roles, select compact storage before coding, and check routine output behavior rather than trimming files only at packaging time. Keep numerical evidence and provenance even when their user-facing storage is consolidated.

## Example-aligned FC–FC scatter repair

Observed omissions: contract parameters stopped at a fixed three-label vector; tutorial category names could invert inhibitor-response signs; an FC–FC label could obscure the actual rank axis. Corrective controls: gene-keyed 0..N label offsets, ambiguity rejection, explicit filter-then-rank and stable pair identities, semantic named colors and a visual-element interpretation table. Verify unchanged scientific columns and default pixels when changing architecture; separately test a two-label run and genuine invalid inputs. The compact release declares only PNG/PDF and the two reused numerical tables; backups, browser evidence and test results remain outside the package.


## User-led ridge and compact-package repairs

A later Nature Figure 3f repair exposed a recurring failure mode: code existed, but the package generated random curves, had no real parameter contract, and used a short source-status report. The corrected pattern keeps an explicit author-object mode, a separate vector-coordinate approximation, and no synthetic fallback. The reference panel is measured at equal display size; a soft blue/pink adaptation is recorded as user-modified while contours and coordinates remain frozen. Ridge outlines, fills, baselines, point outlines, palette, axis padding and typography are separate controls.

Repeated user feedback also established that compact packages should contain only declared user-facing roles and four meaningful outputs where applicable. HTML must follow the designated 15-section hierarchy, explain the figure before provenance, and be re-rendered after every plot change. A browser/UI gate that could not be observed is `not_run`; static HTML checks and fresh-copy replay remain separate evidence.
