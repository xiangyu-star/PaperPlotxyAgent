# Reference-package alignment

Use this route when a user designates a working example package or asks to match a workspace delivery convention. It supplements scientific source discovery; the example supplies organization and presentation, never another paper's data or algorithm.

## 1. Use the current compact profile

Use the [GSEA chapter sequence](gsea-report-alignment.md) with the [compact package roles](compact-package-and-manuals.md). Keep the source files, shared stylesheet and inline reading behavior synchronized. Only the figure name and date belong above chapter 1. Use a descriptive name in each language. Put paper identity and provenance in the text.

The six recent compact reports share this layout. Validate both languages with the final offline HTML. The comparison includes parameter switching, copy buttons, internal navigation, readable long fields, the stacked preview in chapter 8, and tables in chapters 13 and 14. Keep reference packages, older layouts and intermediate checks outside the delivered case.

Compare the rendered HTML, not just CSS hashes or section names. Preserve the
theme's typography, compact reading layout, TOC behavior, table/code presentation
and controls. Re-knit both reports and exercise the injected controls. If a newer
user example supplies additional styles/scripts, inspect those final HTML layers
before updating the maintained baseline; do not silently replace them with an
older reference stylesheet. Figure fonts remain controlled by plotting code.

Read the chosen package's actual tree, main, plot, CN/EN Rmd, CSS, interface and outputs before using the generic scaffold. User instructions override both the example and generic defaults: if the example has a log but the user excludes logs, omit it. Do not infer that evidence retention requires exposing maintainer records to end users.

For a compact example-based package, keep user-facing roles at root: main, plot, contract, README, bilingual Rmd/HTML, CSS, dependencies/environment, input/output/reference directories. A separate docs directory and source_manifest are optional representations, not required roles. Place decisive source identity, source class, source hashes and scientific rules inside backend_contract.json when it replaces them. Keep execution/config/resolved/validation/hash records in external maintainer validation. Do not emit log/config/success/manifest files on ordinary reruns merely to remove them before ZIP.

Preparation belongs in the delivery only when a routine user needs it. An already prepared compact input may instead document its source fields/sheets/derivation in the contract and input section. Retain legally required author license text in code or a justified license file.

## 2. Make a role crosswalk before editing

Compare reference -> target by role, not file count. For each file identify its user purpose, read/write producer, consumer and omission effect. Keep only files needed to run, interpret, configure or reuse the figure. Choose scientific outputs that correspond to visible layers: plotting matrices, row annotations, orders and meaningful summaries. Do not keep two equivalent long and wide tables just to satisfy a generic evidence list.

## 3. Build the manual from the current package

Use the canonical chapter names in [GSEA report alignment](gsea-report-alignment.md). Fill each section with the active case's real files, fields, results and callable commands. For Python use Notebook, main.py and plot.py in the corresponding titles. Select the sections' inputs, parameter groups and table samples from this case. Keep scientific labels and numerical examples specific to the paper.

## 4. Refactor main and plot together

main exposes commented, grouped parameters and selection values, then resolves root, writes selection states, builds config and calls the backend once. plot contains named reusable functions for typed config resolution, selection IO, validation, scientific transformation, rendering, export and CLI parsing. Keep meaningful comments on identity preservation, transforms, triangular masks, shared coordinates and output structure.

Audit hidden choices in labels, legends, layers, geometry and exports. Expose useful titles, separate font sizes, line widths, palette domains, layer switches and layout anchors when these are actual reuse needs. Keep structural invariants fixed and documented. Do not expose ignored controls or add another paper's preprocessing choices. Trace every parameter through main -> CLI/config -> backend -> contract -> both manuals; validate and exercise representative new controls.

## 5. Validate the user workflow and the compact release

Freeze accepted numerical values and identity order during this repair. Compare equivalent old/new representations, not only file hashes when table shape changes. Run main and both direct CLI and supplied config paths when advertised. Exercise one display-only change and one hard-invalid input; confirm exit codes and no partial newly exported set. Routine reruns must produce exactly the declared output set.

Knit both reports after final plots. Inspect actual headers/TOC, expanded state, chapter numbering, summary cards, file inventory, parameter groups, CLI tables/code, image order and matrix previews. Check desktop and narrow screens, not just global CSS similarity. On Windows, verify rendered table text remains readable Chinese rather than <U+XXXX> escapes; use a compatible UTF-8 LC_CTYPE during report rendering when needed. Inspect wide table headers as well as row counts: keep full-precision headers on disk, use explicitly rounded readable preview labels, and wrap wide tables in the reference framework’s supported scroll container instead of changing its global CSS. Compare with the example at section level as well as pixels. Fresh-copy run and package audit still apply; hold screenshots, hash ledgers, test configs and backups outside the ZIP.
