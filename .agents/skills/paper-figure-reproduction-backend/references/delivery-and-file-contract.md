# Delivery and file contract

## Delivery profiles

Use [reference-package alignment](reference-package-alignment.md) when an example is designated. The compact profile follows its user-facing tree: no required docs folder or separate source_manifest, and no routine log/config/validation/success files. Merge scientific/provenance roles into the root contract and manuals; keep current execution evidence outside the deliverable. The evidence profile below is available when requested or genuinely needed. Storage choices must not erase provenance or validation.

## Evidence-profile role tree

```text
<plot-family>_<year>_<journal>_Fig<panel>_<language>/
├── README.md
├── main.py | main.R
├── plot.py | plot.R
├── backend_contract.json
├── source_manifest.json
├── <PlotFamily>_cn.Rmd / .html
├── <PlotFamily>_en.Rmd / .html
├── report_style.css
├── package_list.txt
├── sessionInfo.txt
├── docs/
│   ├── SOURCE_MAP.md
│   ├── SCIENTIFIC_CONTRACT.md
│   ├── METHOD.md
│   └── REPRODUCTION_NOTES.md
├── example_input/
├── example_output/
├── figure_ref/
└── prepare/                  # conditional
```

This is a role catalog, not a file-count target. Docs may merge into the root contract and manuals when no information is lost. `prepare/` is conditional.

## File contracts

| Role | Required content | Validation | Forbidden | Omission |
|---|---|---|---|---|
| README | identity/status, quick run, input/output boundary, limitations | commands and names match code/contracts | development diary, inflated COMPLETE | required role; storage follows selected profile |
| main | top editable parameters, config construction, one backend call | current routine run | notebook dump, hidden analysis | required role; storage follows selected profile |
| plot | validation, science/load, render, export, evidence, failure behavior | main + CLI replay | silent fallback, synthetic substitute | required role; storage follows selected profile |
| backend contract | identity, input schema, parameter type/default/allowed/effect, outputs, success | exact code/resolved parity | unimplemented CLI/output | required role; storage follows selected profile |
| source manifest | DOI/panel, source classes, URLs, commit/object/hash/access | decisive object traceable | generic bibliography only | required role; storage follows selected profile |
| example input | smallest real Figure-ready object plus role/schema | non-empty and hard checks | unrelated large matrices, hidden synthetic rows | never for runnable package |
| example output | current config/resolved/plot data or stats/validation/run manifest/log/PNG/PDF/success as applicable | current and non-empty | old candidates, fake preview | never for COMPLETE |
| CN/EN Rmd+HTML | current case manual with mirrored structure | Knit and browser inspection | boilerplate, expensive analysis | never for COMPLETE |
| CSS | GSEA shared stylesheet and current inline reading behavior | responsive page/TOC/table/code/image check | compensating plot fonts in CSS | never for COMPLETE |
| figure reference | legal best comparison source and role | identity and visual use recorded | edited target presented as original | omit if unavailable or redistribution forbidden |
| prepare | stable, needed upstream-to-Figure-ready transformation | command and output identity documented | maintainer-only QA | omit by default |

The six-field checklist—role, author mapping, required fields, validation, forbidden items, omission—is applied only where a meaningful user-facing contract exists. Do not pad every file with identical headings.

## Current-run evidence and storage

Retain a current config, resolved parameters, validation and code/input/output hashes for maintainer verification. Compact user output need not contain these records; successful staged exports and exit code replace a delivered success marker. The evidence profile may retain config/resolved/validation/manifest and success next to PNG/PDF. Add plot data or compact statistics when needed to audit the claim. Add a log when it captures actual execution. Each run manifest identifies code/input/config/output hashes where practical.

## Release exclusions

Exclude runtime, environments, caches, notebooks, whole upstream datasets, absolute paths, credentials, stale candidates, debug dumps, browser profiles, screenshots, overlays, probes, audit scripts/results, release ledgers, extracted test copies and temporary Knit artifacts. Maintainer validation belongs outside the end-user ZIP.


## Compact output exactness

For a compact profile, treat the contract's `required_outputs` as an exact set: routine reruns publish those files and no logs, debug plots, configs, resolved records or trial artifacts. Maintain validation copies, extracted source trees, visual comparisons and release hashes outside the package. If a report embeds a generated figure and a reference, declare their roles in the manual while keeping the user-facing output directory limited to the declared export tables and images.
