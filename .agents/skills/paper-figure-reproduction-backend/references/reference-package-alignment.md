# Reference-package alignment

Use this route when a user designates a working example package or asks to match a workspace delivery convention. It supplements scientific source discovery; the example supplies organization and presentation, never another paper's data or algorithm.

## 1. Lock the local delivery profile

For the PlotXY compact report baseline updated on 2026-11-12, use the supplied
`pathway-gene-expression-heatmap-analysis-example.zip` as the visual authority.
Its rendered HTML contains `omicsforge-report-reading-theme` and
`omicsforge-report-reading-behavior` layers that are absent from its Rmd and
standalone CSS. The maintained template embeds these exact layers at the end
of each locale's existing Rmd; do not add footer/helper files to the compact
delivery tree. Source ZIP identity is recorded in
`assets/protected-template/REPORT_THEME_SOURCE.json`.

Compare the rendered HTML, not just CSS hashes or section names. Preserve the
theme's typography, compact reading layout, TOC behavior, table/code presentation
and controls. Re-knit both reports and exercise the injected controls. If a newer
user example supplies additional styles/scripts, inspect those final HTML layers
before updating the maintained baseline; do not silently replace them with an
older reference stylesheet. Figure fonts remain controlled by plotting code.

Read the chosen package's actual tree, main, plot, CN/EN Rmd, CSS, interface and outputs before using the generic scaffold. Compare one other nearby package to distinguish shared conventions from case-specific choices. User instructions override both the example and generic defaults: if the example has a log but the user excludes logs, omit it. Do not infer that evidence retention requires exposing maintainer records to end users.

For a compact example-based package, keep user-facing roles at root: main, plot, contract, README, bilingual Rmd/HTML, CSS, dependencies/environment, input/output/reference directories. A separate docs directory and source_manifest are optional representations, not required roles. Place decisive source identity, source class, source hashes and scientific rules inside backend_contract.json when it replaces them. Keep execution/config/resolved/validation/hash records in external maintainer validation. Do not emit log/config/success/manifest files on ordinary reruns merely to remove them before ZIP.

Preparation belongs in the delivery only when a routine user needs it. An already prepared compact input may instead document its source fields/sheets/derivation in the contract and input section. Retain legally required author license text in code or a justified license file.

## 2. Make a role crosswalk before editing

Compare reference -> target by role, not file count. For each file identify its user purpose, read/write producer, consumer and omission effect. Keep only files needed to run, interpret, configure or reuse the figure. Choose scientific outputs that correspond to visible layers: plotting matrices, row annotations, orders and meaningful summaries. Do not keep two equivalent long and wide tables just to satisfy a generic evidence list.

The observed Heatmap example has 15 main sections. Recover exact H1/H2 order and chunk positions from both Rmd files, rather than copying CSS and summarizing the rest:

1. Purpose of this Rmd
2. Plotting task overview
3. Directory layout (tree and actual file inventory)
4. Core inputs (overview, each file's schema, preview and matching rule)
5. Selection state files
6. main parameter blocks (separate path, identity/order, preprocessing, layout, style/export groups)
7. plot command-line contract (required, optional and executable command)
8. Output artifacts (meaning, existence and sizes)
9. Figure preview (generated first, then original where applicable)
10. Intermediate tables (summaries, actual order, matrices, row annotation as relevant)
11. How to run
12. Dependencies and actual environment
13. Randomness and fonts
14. Integration notes
15. Minimum self-check

When that example is selected, preserve this hierarchy and sequence. Adapt scientifically inapplicable nouns and counts: a target with three inputs is not forced into four; a cell-state figure must not invent an ID-mapping or gene-set step. Explain the equivalent identity/order role in its slot. An explicit user-provided reference outranks this remembered outline; extract it again if the example changes.

## 3. Give every section its instructional job

The introduction answers what the figure compares and how to read it. The task section connects question -> layer -> quantity/unit -> color/label -> interpretation. Explain axes, branches, communities, marks, normalizations and the different meaning of visually similar colors. Explain what a graph supports without inventing causality or biological conclusions.

Inputs state identity keys, shape, types, domains, units and cross-file alignment; show compact real rows. Parameters explain a choice and its visible/scientific effect, not only a variable name. CLI describes an implemented call, not a promised future wrapper. Outputs explain why the user would open/reuse each artifact. Intermediate previews correspond to generated current files and preserve full matrices on disk. The final checklist should test actual files and identities, not declare unexecuted PASS.

Source qualifications remain honest but proportionate: put full provenance in the root contract/README and explain a scientifically material discrepancy next to the relevant input or figure. Do not replace the tutorial with large standalone sections about reconstruction status, missing author files or maintainer evidence. Do not suppress qualifications by pretending source exactness.

## 4. Refactor main and plot together

main exposes commented, grouped parameters and selection values, then resolves root, writes selection states, builds config and calls the backend once. plot contains named reusable functions for typed config resolution, selection IO, validation, scientific transformation, rendering, export and CLI parsing. Keep meaningful comments on identity preservation, transforms, triangular masks, shared coordinates and output structure.

Audit hidden choices in labels, legends, layers, geometry and exports. Expose useful titles, separate font sizes, line widths, palette domains, layer switches and layout anchors when these are actual reuse needs. Keep structural invariants fixed and documented. Do not expose ignored controls or add another paper's preprocessing choices. Trace every parameter through main -> CLI/config -> backend -> contract -> both manuals; validate and exercise representative new controls.

## 5. Validate the user workflow and the compact release

Freeze accepted numerical values and identity order during this repair. Compare equivalent old/new representations, not only file hashes when table shape changes. Run main and both direct CLI and supplied config paths when advertised. Exercise one display-only change and one hard-invalid input; confirm exit codes and no partial newly exported set. Routine reruns must produce exactly the declared output set.

Knit both reports after final plots. Inspect actual headers/TOC, expanded state, chapter numbering, summary cards, file inventory, parameter groups, CLI tables/code, image order and matrix previews. Check desktop and narrow screens, not just global CSS similarity. On Windows, verify rendered table text remains readable Chinese rather than <U+XXXX> escapes; use a compatible UTF-8 LC_CTYPE during report rendering when needed. Inspect wide table headers as well as row counts: keep full-precision headers on disk, use explicitly rounded readable preview labels, and wrap wide tables in the reference framework’s supported scroll container instead of changing its global CSS. Compare with the example at section level as well as pixels. Fresh-copy run and package audit still apply; hold screenshots, hash ledgers, test configs and backups outside the ZIP.

## Observed failure and prevention

The Figure 6b package initially copied the example CSS but merged its 15 chapters into 10, foregrounded source-status prose, and treated a generic docs/evidence tree as a mandatory release. The ambiguous “grammar” summary omitted chapter-level crosswalks; mandatory artifact lists mixed maintainer validation with user output. Correct by selecting the delivery profile first, separating evidence roles from storage, restoring the full instructional outline, and auditing parameters hidden in renderer constants. These are demonstrated local conventions, not a universal rule that every figure must have 15 chapters or six outputs.

## Scatter repair: apply roles without copying heatmap semantics

The FC–FC Figure 3D repair exposed an interface gap after the report hierarchy was standardized: exactly three hard-coded label offsets prevented normal reuse. Inspect parameter coverage down to identity selection, not only point size and colors. Label state is a gene-keyed offset table here; it is not a pathway/GMT selection. Two core inputs and four meaningful outputs are sufficient for this case. Preserve the reference's fifteen chapters, adapting the input count and scientific nouns; do not invent files to match an unrelated heatmap.

Teach each visual element in chapter 2, link field schemas to those elements in chapter 4, describe scientific vs display effects in chapter 6, then interpret actual ranks and marked rows in chapter 10. Keep full provenance and caveats in the root contract; mention local qualifications where they affect interpretation, without turning the manual into a source-status declaration. Explain discordant RNA/protein directions without treating them as proof of a specific mechanism.

## Keep style research outside the requested plot family

A reference website can inform point, label, legend and axis controls without becoming a bundled plot type. When adapting FC-FC using volcano screenshots, deliver only FC-FC code and the requested default inputs/outputs. Retain unrelated source tables, trial presets and visual comparisons in external review storage. Do not add ordinary volcano rendering or showcase galleries to the release merely because they helped evaluate styles. Test website presentation on the actual paper coordinates as well as generic paired FC; freeze scientific tables when changing style. Preserve the selected report hierarchy while keeping its figure previews focused on the delivered reproduction.
