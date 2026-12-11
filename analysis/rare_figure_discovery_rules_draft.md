# Rare Reproducible Figure Discovery — Candidate Rules (DRAFT v0.1)

> **Status**: DRAFT — subject to revision after first batch human review.
> **Do NOT promote to a stable Skill** until 30 candidates have been reviewed.

---

## 1. Goal

Find Nature research articles whose main figures are non-standard enough that
a human cannot immediately guess the plotting code, yet the authors provide
public, traceable code that maps to specific figures.

---

## 2. Journal Scope

- **Primary**: Nature (ISSN 0028-0836), research Articles only.
- **Excluded**: Reviews, Perspectives, News, Editorials, Corrections, Protocols.
- **Expansion** (requires human approval): Nature Immunology, Nature Cancer, Nature Genetics, Nature Methods.

---

## 3. Field Relevance

Priority fields:

| Category | Keywords |
|----------|----------|
| Single-cell | single-cell, scRNA-seq, scATAC-seq, single nucleus, CITE-seq |
| Spatial | spatial transcriptomics, spatial genomics, multiplexed imaging |
| Immunology | immune, immunotherapy, T cell, B cell, NK cell, macrophage, myeloid |
| Tumor immunology | tumour microenvironment, checkpoint blockade, CAR-T, TIL |
| Immune development | hematopoiesis, lineage tracing, cell fate |
| Multi-omics | multi-omics, multiomics, integrative analysis |

Relevance tiers:
- **high**: >= 3 strong keyword matches
- **medium**: 1-2 matches
- **low**: < 1 match → rejected

---

## 4. Non-Standard Figure Definition

A figure is "rare" when its description in the caption and methods
cannot be reduced to a single standard ggplot2 / matplotlib call.

### 4.1 Positive signals (support rarity)

- Custom coordinate transformations (ternary, polar, radial)
- Compound glyphs (scatterpie, star, spoke glyphs)
- Multi-panel composite with custom layout (grid, viewport, grob)
- Flow / trajectory / Sankey / alluvial / network topology
- Custom spatial projections or tissue maps
- Non-standard color mapping or custom legend construction
- Complex inset / zoom / magnified region
- Figure-specific custom R/Python functions
- Multiple plot types combined into one composite figure

### 4.2 Standard plot types (generally NOT rare)

Unless heavily customized with the above signals:

- UMAP, t-SNE, PCA embeddings
- Heatmaps, dot plots, feature plots
- Box plots, violin plots, bar charts
- Volcano plots, scatter plots, line plots
- Kaplan-Meier survival curves

### 4.3 Text-inferred rarity

All rarity assessments are **text_inferred_rarity** — based on:
1. Figure caption
2. Methods section
3. Code file names
4. Plotting function names
5. Package imports

Visual confirmation must be done by a human.

---

## 5. Candidate Gate System

### Gate 1 — Paper
- Nature research article
- Medium or high single-cell / immunology relevance
- Has identifiable main figures

### Gate 2 — Figure
- Caption or methods show non-standard expression
- Can articulate why human visual review is warranted
- Not purely standard plot types

### Gate 3 — Code
- Publicly accessible code repository (GitHub, Zenodo, etc.)
- Figure-to-code mapping level:

| Level | Criteria |
|-------|----------|
| **A** | Code filename, notebook, or README directly references the figure ID |
| **B** | Function calls, output filenames, or analysis pipeline reliably maps to figure |
| **C** | Paper-level repository exists but no figure-specific mapping |

Only A or B can be accepted.

### Gate 4 — Reproducibility
- Code is accessible
- Programming language is clear
- Data source is identifiable (GEO, Zenodo, repo-bundled, SCP)
- Not pseudocode, not internal server paths, not "available upon request"

Reproducibility levels:
| Level | Criteria |
|-------|----------|
| **high** | Public data with repo-bundled files |
| **medium** | Public data reference with accessible download |
| **low** | Data path unclear or requires registration |

Only high or medium can be accepted.

---

## 6. Scoring (0-100)

| Component | Max Points |
|-----------|-----------|
| Nature research article | 15 |
| Single-cell / immunology relevance | 15 |
| Non-standard figure text evidence | 25 |
| Public code evidence | 20 |
| Figure-to-code mapping | 15 |
| Data & reproducibility | 10 |

**Minimum acceptance**: total_score >= 70, mapping A or B, reproducibility high or medium.

---

## 7. Human Visual Priority

| Priority | Criteria |
|----------|----------|
| **high** | Score >= 85, >= 4 rarity signals, mapping A |
| **high** | Score >= 75, >= 2 rarity signals |
| **medium** | Score >= 70, mapping A or B |
| **low** | Does not meet above |

---

## 8. Output Structure

```
rare_reproducible_figures/
├── state.json
├── search_log.jsonl
├── accepted_candidates.xlsx (4 sheets)
├── accepted_candidates.tsv
├── pending_candidates.tsv
├── rejected_candidates.tsv
├── batch_001_report.md
├── batch_001_report.txt
├── evidence/
└── checkpoints/
```

---

## 9. Rejection Reason Codes

| Code | Meaning |
|------|---------|
| STANDARD_PLOT_ONLY | Only standard ggplot2/matplotlib plots |
| NO_PUBLIC_CODE | No code repository found |
| CODE_REPOSITORY_UNAVAILABLE | Repo inaccessible |
| FIGURE_CODE_NOT_MAPPED | Cannot map figure to specific code |
| NO_REPRODUCIBLE_DATA | Data not accessible |
| NOT_RESEARCH_ARTICLE | Review, perspective, etc. |
| NOT_RELEVANT_FIELD | Not single-cell / immunology |
| DUPLICATE | Already processed |
| INSUFFICIENT_TEXT_EVIDENCE | Not enough text to determine rarity |
| OTHER | Other reason |

---

## 10. Known Limitations (DRAFT)

1. **Nature.com scraping**: Some articles have paywalled content.
   The agent reads only publicly accessible metadata sections.
2. **Crossref API**: Does not return full abstracts.
   Nature.com page scraping is required for abstract/methods.
3. **Text-only rarity**: No image analysis. May miss visual innovations
   or misclassify textually complex but visually simple figures.
4. **Code mapping granularity**: May map to the wrong panel or miss
   that code exists for the full figure but not the specific panel.
5. **GitHub API rate limits**: Without a token, limited to 60 req/hr.

---

## 11. Revision Plan

After first batch of 30 candidates are human-reviewed:

1. Count true positives vs false positives
2. Identify common false-positive patterns
3. Identify missed figure types (false negatives)
4. Adjust rarity signal keywords
5. Refine scoring weights
6. Promote to stable Skill with sub-skills:
   - `caption-based-rarity-screening`
   - `figure-code-mapping-verification`
   - `reproducibility-feasibility-triage`
   - `candidate-batch-reporting`
