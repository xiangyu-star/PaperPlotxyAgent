# Scientific backend and parameterization

## Scientific contract

Write the contract before implementation. It must define:

- input files, schema, types, units, keys and uniqueness;
- required identities, categories, order and row-count rules;
- filtering, transforms, normalization, statistics and coordinate construction;
- mapping from values to panels, layers, labels, sizes, colors and legends;
- randomness source, seed and whether it changes science or display;
- expected outputs and hard failure conditions;
- upstream identity and the derivation of every `AUTHOR_DERIVED` object.

Invalid domain, non-finite required values, missing categories, duplicate keys, unexplained order change, identity/hash mismatch, or empty input must fail rather than silently degrade.

## Recovering a missing layer

Before drawing, trace each visible layer from its source to an actual drawing call. Distinguish missing author outputs from missing analysis inputs. A complete, independently reconstructed population can support a new estimate when the method and sampling unit are known. Record the population, exclusions, statistic, randomness, precision and limitations. A selected display subset cannot stand in for that population. Never infer a test result from color or a symbol.

Prefer the author's working implementation. If a dependency or data interface prevents execution, or a layout remains defective after measured revisions, verify an alternative renderer in the same language. Check group order, positions, widths, counts, layer order, annotations and totals at both ends of each connection. Document any change in scientific meaning and reject incompatible mappings.

Keep inputs fixed while adjusting style. A source-backed correction is a separate revision. Record the evidence and recompute dependent tables and marks. Rebuild the default figure, review it again, and refresh both manuals and the clean-copy replay before release.

## Parameter candidate audit

Review these groups; expose only useful choices:

1. paths and stable names;
2. scientific/data transformations;
3. selection and ordering;
4. layers and semantic colors;
5. geometry, axes and scales;
6. labels, legends and fonts;
7. canvas/export and randomness.

For each public parameter record: exact name, type, default, allowed/range, units, meaning, source basis, invalidation (`rerender_only`, `recompute_science`, `rebuild_figure_ready`), validation, and all downstream locations.

Trace rule:

```text
main default → config/CLI → backend use → resolved parameters
→ backend contract → CN manual → EN manual
```

If any link is missing, the parameter is not complete. Do not expose knobs that the backend ignores.

## Color policy

Preserve author semantic colors for an exact reproduction. Use PlotXY soft colors only when the user authorizes a palette adaptation and record it as `USER_MODIFIED_BASELINE`; scientific values and categories remain unchanged. Available swatches include `#F7CCCD`, `#F6DBAE`, `#DCE79C`, `#96CFF0`, `#B8DA9B`, `#9DD0F0`, `#65D1CF`, `#B4DCE1`. Validate all color strings; `#65D1CP` is invalid.

## Routine architecture

`main` is the user-facing entry: parameters at top, no expensive acquisition, one config, one backend call, clear exit code. For compact example-based delivery, scientific/provenance rules can reside in the root contract and reports; validation records remain external. `plot` is the stable adapter: resolve paths, validate config/input, obtain scientific plot objects, render and stage the complete declared output set, then report a clear exit status. Evidence storage and success markers follow the selected delivery profile.

For an evidence profile, remove stale success before work and write it last. For compact delivery, validate first, stage all declared outputs, then publish the complete set; return nonzero on error and report diagnostics to stderr without creating routine log/success files.

## Scientific freeze during visual repair

Record hashes or summaries of accepted plot data. Display-only changes may alter font, label radius, canvas, spacing, line width, color presentation and export padding, but not values, IDs, filters, order, categories or scientific mappings. If those change, reopen scientific validation.

## Rank-based cross-omics scatter interfaces

Distinguish FC magnitude, log2FC and FC rank explicitly. In a rank-based FC–FC panel, freeze whether ranking happens before or after filtering, the identity key and tie order; never rescale tick labels to imitate a reference. Define category names by the perturbation's biology: a baseline-dependent category can respond negatively to inhibition. A non-significant RNA category does not imply non-significant protein. Keep strict vs inclusive threshold boundaries explicit.

Gene annotations must be identity-keyed rather than fixed positional slots. Accept zero or more labels, expose offsets in axis units, and reject missing or ambiguous identities instead of choosing the first matching symbol. Display-only toggles, labels and offsets must preserve numerical outputs. Do not add a seed to a deterministic backend merely to satisfy a generic template.

## Frontend-aware visual controls

An Rmd chapter is not a frontend parameter group. For tools with compact popovers, record stable group IDs, ordering, section placement, control types and visibility conditions in the machine contract; mirror those groups in main and both manuals. Separate points, semantic colors, label selection, box appearance, leaders/layout, legend, axes, reference lines, titles and export. Hide mode-inapplicable controls instead of exposing ignored knobs.

For adaptations from a volcano tool, reuse presentation independently of coordinates: FC–FC uses paired log2FC, volcano uses log2FC and significance, and paper rank uses retained-row rank. Validate identity joins and contrast direction. Missing FDR is Unknown rather than nonsignificant; FC-only input is valid for a two-FC scatter but cannot supply a volcano significance coordinate. Test real exported tables, not just author-shaped inputs. Highly correlated analyses of a shared example are not independent biological validation. Use fewer labels for a dense diagonal FC scatter than a spread volcano; compare generated PNG/PDF and both rendered manuals.

## Highlight labels and visible leaders

Distinguish annotation selection from biological highlighter selection. If every circled point must have a name, include every highlighted identity pair as a label candidate and default to keeping all candidates. Expose boxed/unboxed text independently of repel/fixed layout. ggrepel max.overlaps is a collision threshold that can hide candidates, not a total label limit; use a serializable sentinel such as -1 for Inf and explain its effect.

With min.segment.length=0 a solver can still pull a label back onto its anchor. Expose initial displacement and force_pull, use all background points for collision avoidance, and inspect rendered text and segment counts at the actual device and canvas size. For missing leaders, check whether the label covers its anchor and adjust pull or displacement. Preserve measurements, categories and ranks during this visual adaptation.


### Sparse annotation without changing scientific selection

Treat annotation density as a display control distinct from biological eligibility. For FC–FC paper panels, offer a per-category label cap and prioritize the original named markers before ranking additional candidates. Preserve all measured rows, classes and coordinates. Synchronize visible highlight outlines with selected labels by default and expose an explicit all-highlights mode when needed. Document the label-count cap and ggrepel max.overlaps separately. Verify selected labels, drawn leaders and outlined points by category on the rendered device, and update both manuals and embedded previews after changing defaults.

For spatially balanced sparse annotations, do not select only the largest absolute effects: this can crowd one side of a plot. Preserve original markers, balance candidate counts above and below the reference line where candidates exist, then choose well-separated normalized coordinates with deterministic identity tie breaking. Do not reposition measured points or invent highlighted candidates to fill an empty region. Inspect the full panel after this selection change.

When users ask to keep all biologically highlighted points but annotate only a few, keep outline selection independent of label selection. Set the outline mode to all and apply the requested label cap only to annotations. This supersedes any inferred requirement that every outlined point needs a label; the current explicit user preference controls the display. Verify biological outlines and annotation counts separately.
