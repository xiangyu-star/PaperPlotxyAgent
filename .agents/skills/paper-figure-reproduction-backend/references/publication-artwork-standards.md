# Publication Artwork, Typography & Adobe Illustrator Standards

This reference defines universal, journal-grade vector artwork, typography, physical sizing, and code/manual formatting standards applicable to **all** scientific figure reproduction backends (R and Python). It prevents the classic failure mode where a figure looks fine as a large screenshot but collapses (unreadable text, vanishing lines, uneditable outlined glyphs) once placed into **Adobe Illustrator** for manuscript assembly.

## 1. Nature Portfolio Official Final Artwork Specifications (Whole Figure vs Sub-panel 1:1 Rule)

*Nature*'s official widths (**89 mm** single-column, **120–136 mm** 1.5-column, **180–183 mm** double-column, max height **247 mm**) specify the **final printed width of the whole assembled Figure on the journal page**—NOT every individual sub-panel!

Therefore, distinguish **Whole Figure vs Sub-panel footprint** before choosing `figure_width` and `figure_height`, so researchers can place `example_output/preview.pdf` directly into **Adobe Illustrator at 100% scale (no global shrinking)**:

Use measured dimensions whenever available. The table gives examples, with **no minimum canvas width**. A narrow panel occupying one fifth of a 180 mm figure has a native width near 36 mm. Check the entire source figure for rotated axis titles, panel-local legends, annotations and group headings before measuring the crop. Exclude only the requested panel letters and unrelated content.

| Panel Footprint in Original Paper | Target Native PDF Width (1:1 Print Scale) | Typical Examples |
| :--- | :--- | :--- |
| **Narrow panel** (less than 1/3 of a figure) | Use the measured fraction, which can be below 60 mm | Narrow facets and small multiples |
| **Compact sub-panel** (1/3–1/2 of a multi-panel figure, e.g. 3-across row) | **60–89 mm** (`2.36–3.50 in`) | Single scatter, rank, bar, box or violin panel |
| **Medium sub-panel** (1/2–2/3 of a multi-panel figure, e.g. 2×2 layout) | **90–136 mm** (`3.54–5.35 in`) | Multi-track GSEA, medium heatmap, dual-axis subpanel |
| **Full-width / ultra-dense panel** (spans most/all of page width) | **150–183 mm** (`5.90–7.20 in`) | Circular plots with dense radial labels, genome-wide Manhattan or track plots, large clustered heatmaps |
| **Maximum height** | **`<= 220 mm`** (`<= 8.66 in`; journal hard max 247 mm) | NEVER default to oversized `260+ mm` (`10+ in`) canvases that force 0.65× downscaling in Illustrator |

> **How to Estimate True Panel Print Size Automatically**:
> 1. Inspect the full published multi-panel figure (or journal PDF page) to measure the target panel's horizontal share of the page width (e.g., `panel_px_width / full_figure_px_width` × `183 mm` for a double-column figure, or × `89 mm` for a single-column figure).
> 2. Measure the cropped target panel's aspect ratio (`crop_width / crop_height`), then set `figure_width` (in inches = `target_mm / 25.4`) and `figure_height = figure_width / aspect_ratio` to match that real published proportion at **1:1 scale**!
> 3. Calibrate all text (`5–7 pt`, floor `>= 5 pt`) and strokes (`0.5–0.75 pt` axes/ticks, `>= 0.25 pt` fine curves) directly at that 1:1 physical canvas.
> 4. At equal display width measure tick glyph height relative to the plot area. If all glyphs look too small at the point-size target, check the canvas width before changing fonts again. For fixed point sizes, an initial width estimate is current width × rendered glyph height / reference glyph height. Scale height by the same factor and preserve the plot area as a fraction of the canvas. Check line weights, margins, crowded labels and clipping again. Actual PDF placement and explicit user dimensions take precedence over inferred dimensions.
> 5. **Illustrator Multi-Panel Assembly Rule**: If a user later combines a reproduced panel with panels `b`, `c`, `d` at a narrower width (for example placing a 180 mm Circos into a 130 mm slot), they should change `figure_width` / `figure_height` and **re-run `plot.R`/`plot.py` at the exact target slot size** rather than scaling the PDF down inside Illustrator (which would shrink all font sizes and line weights proportionally).

| Typography & Stroke Property | Official Nature Specification | PlotXY Backend Default Rule |
| :--- | :--- | :--- |
| **Font family** | **Arial** or **Helvetica** (sans-serif); *Symbol* for Greek | Default `font_family = "Arial"` or `"Helvetica"` consistently across axes, legends, annotations, and tick labels. |
| **Final printed font size** | **5–7 pt** (axis/titles/annotations); **5 pt hard floor** | At 1:1 native panel size: titles, axis titles, tick numerals & group captions **5.5–7.0 pt**; on ultra-dense peripheral rings/heatmaps (>100 labels), first **maximize the main plot/ring diameter to match the published reference's exact canvas fill ratio** and anchor labels right where the reference anchors them, then scale peripheral labels to match the reference's visual weight (**typically 4.2–5.2 pt**, floor **>= 4.0 pt**) with **ZERO true-ink overlaps and ZERO clipping**—NEVER shrink the circle/plot body, NEVER shrink labels down to tiny 3 pt text, NEVER invent leader lines/ticks absent from the reference, and NEVER push local annotations out to a distant outer halo! |
| **Subfigure corner tag** | **8 pt bold lowercase**, only on explicit request | Leave out the corner letter by default. A renderer that omits it already complies. Keep existing controls intact. |
| **Line weights** | **0.25–1.0 pt** at final print size | Default ordinary spines, ticks and borders to **0.5–0.75 pt**. Measure emphasized dividers separately against nearby ticks at the same panel scale. Check for partial occlusion by adjacent axes in the exported image. Dense interior curves/ribbons/gridlines: **>= 0.25 pt** so nothing vanishes in print. |
| **Color mode & PNG DPI** | **RGB**; **>= 300 DPI** for raster / combination art | Keep `preview.pdf` pure RGB vector; render `preview.png` at **300 DPI** (or `>= 200 DPI` minimum for large full-width figures, 300 DPI preferred) so raster previews stay publication-sharp. |

### Reference Layout & Typography Fidelity Rule (Anti-Drift — STRICT)
Eliminating text collisions MUST NEVER come at the expense of distorting the published figure's architecture or shrinking typography below the reference's visual weight:
1. **Preserve Plot-Body-to-Canvas Fill Ratio**: Keep the main circle/axes/panel diameter within **±3–4%** of the published reference's canvas share (e.g., if the reference's outer tracks span ~78% of panel width via default `canvas.xlim = c(-1, 1)`, keep that full ~78% span—shrinking the ring to 70% wastes ~11% of arc circumference and forces tiny text!).
2. **Preserve Author/Reference Label Attachment & Anchor Geometry**: Anchor labels directly at the reference's relative distance from tracks/axes (e.g., `ylim[1]` immediately outside the outer band in `circlize`). NEVER push labels far away from the ring/axis into dead white space, and NEVER push local group annotations (`*`, `NS`) out to a single giant outer halo when the reference places them close to each group.
3. **Never Invent Unreferenced Visual Elements**: Do NOT add leader lines, radial connector ticks, extra callout boxes, or staggered multi-ring fringes unless the published reference itself draws them.
4. **Proportional Scaling From Author Code**: When official author code exists (e.g., `pdf(width = 10, height = 10)` with `pointsize = 12`, `gene_cex = c(0.6, 0.55)`), scaling proportionally to a 1:1 `7.2 in` (`183 mm`) canvas naturally yields `~4.5–5.2 pt` dense labels and `~6–7 pt` titles/axes—matching the printed journal figure directly without distorting geometry!

### Why 1:1 Native Sizing Matters (Anti-Shrink Calculation)
If a script exports a `260 mm` (`10.2 in`) PDF with `6.5 pt` labels and the author scales it down to Nature's `180 mm` double-column width in Illustrator (`scale = 0.69`), every label shrinks to `4.5 pt` (failing Nature's `5 pt` readability floor) and every `0.5 pt` tick shrinks to `0.35 pt`. Designing natively at `180 mm` with `5.5–7.0 pt` fonts guarantees **1:1 print fidelity** with zero manual rescaling.

### Reading the size estimate

When a PDF exceeds the project comparison frame, `pdf_preflight.print_fit` estimates the scaled sizes of the most frequent live labels. The final audit also reports the smallest measurable body text for oversized pages. Check the intended placement and the published layout before changing a figure. Keep labels on the same tracks as the reference. Compare actual ink contact, margins and the space per label when the input contains more items. Record a remaining print-size limitation in the handoff. A larger PDF alone does not improve legibility at a fixed column width.

## 2. Adobe Illustrator Editable Vector PDF Requirements (STRICT)

*Nature*, *Cell*, and *Science* require all vector text and plot elements to remain **live and editable** in Adobe Illustrator—never outlined into vector paths and never rasterized.

### Python (`matplotlib`)
Always configure TrueType Type 42 embedding BEFORE creating any figure:
```python
import matplotlib as mpl

mpl.rcParams["pdf.fonttype"] = 42       # TrueType live editable text (NEVER default Type 3!)
mpl.rcParams["ps.fonttype"] = 42
mpl.rcParams["svg.fonttype"] = "none"   # Keep SVG text as live <text>, not <path>
mpl.rcParams["font.family"] = "sans-serif"
mpl.rcParams["font.sans-serif"] = ["Arial", "Helvetica", "DejaVu Sans"]
```
- Never save vector figures with `pdf.fonttype = 3` (Type 3 outlines break live editing in Illustrator).
- Only use `rasterized=True` on ultra-dense point clouds (>50,000 scatter points), NEVER on axes, ticks, borders, legends, or text labels.

### R (`grDevices::pdf` vs `grDevices::cairo_pdf`)
- **Pure Latin / ASCII / plotmath figures (preferred for Illustrator)**:
  ```r
  grDevices::pdf(
    file = pdf_path,
    width = width_in,
    height = height_in,
    family = "Helvetica",
    pointsize = base_pointsize,
    useDingbats = FALSE
  )
  ```
  - Always set `useDingbats = FALSE` so scatter points are drawn as true geometric circles rather than ZapfDingbats font glyphs (which turn into the letter `q` in Adobe Illustrator).
  - Standard `grDevices::pdf(..., family = "Helvetica", useDingbats = FALSE)` keeps live, non-subsetted vector text that opens cleanly in Illustrator across macOS and Windows.
- **Unicode / non-ASCII / custom system fonts (`Arial`, Greek UTF-8, CJK)**:
  - Use `grDevices::cairo_pdf(..., family = font_family, pointsize = base_pointsize)`.
  - Cairo embeds live searchable TrueType text spans (verified via PyMuPDF: zero Type 3 fonts, live text spans > 0). Avoid unnecessary full-canvas rasterization so text and paths stay editable vector objects.

## 3. Clean, Maintainable Backend Code Standards

`main.R`, `plot.R`, `main.py`, and `plot.py` are delivered directly to researchers and downstream frontend engineers. Treat them as production reference code, not throwaway scripts:
- **One statement per line**: Never chain multiple assignments or control statements onto one line with `;` (no code-golfing).
- **Clear modular structure**: Group code into clearly commented sections (input validation, scientific computation, geometry/layout, plotting/export, CLI entry) with blank lines between logical blocks.
- **Consistent indentation & readable line lengths**: Use 2-space (R) or 4-space (Python) indentation; wrap long argument lists cleanly across lines instead of cramming 300-character lines.

## 4. Bilingual Manual (Rmd / Notebook / HTML) & Clean Input Standards (GSEA Reference Alignment)

- **Mirror the GSEA 14-chapter technical manual structure & tone**:
  1. Keep prose crisp, direct, and 100% user-facing (written for scientists and PlotXY engineers running the package).
  2. **ZERO agent process noise**: NEVER mention internal agent iteration rounds (`Round 1..9`, `第 7/8/9 轮`), visual critic scores (`91/100`), internal verdicts (`PASS`, `NEEDS_REFINEMENT`, `CONVERGED_READY_FOR_RELEASE`, `VISUAL_REVIEW_NEEDED`), pipeline stages (`Stage 1–4`), or defensive process tables (`尚未由本手册验证的项目` / `本手册阶段不验证`). Keep all maintainer QA logs strictly outside the package in `_work/`.
  3. Follow [GSEA report alignment](gsea-report-alignment.md). Put the reproduction above the original in chapter 8. Use a single unframed column without a background, shadow or external link. Chapter 13 contains an interface table and chapter 14 contains evaluated checks.
  4. Use localized structured parameter rows so long default values stay in their own cells. Preserve the reading behavior for copy, view switching, Boolean badges and color swatches.
- **Pure scientific `example_input/` (NO config `.json` clutter)**:
  - `example_input/` MUST contain **ONLY genuine scientific input data and selection-state files** (e.g., `.tsv`, `.csv`, `.txt`, `.gmt`, `.h5ad`).
  - NEVER place parameter/config JSON snapshots (`default_params.json`, `default_config.json`, `params.json`, `config.json`) inside `example_input/`! All default parameter values live cleanly in `main.R`/`main.py` and `backend_contract.json`; `plot.R --config <path.json>` / `plot.py --config <path.json>` remains available whenever an external caller passes a custom JSON override file.
