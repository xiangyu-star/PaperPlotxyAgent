# Source and evidence model

## Discovery priority

1. Official article page, correction, erratum, retraction and caption/method.
2. Publisher Source Data and supplementary files.
3. Author repository, release, notebook, script or package documentation at a locked commit/tag.
4. Author-designated or institutional data deposit.
5. Public reconstruction and style references, clearly separated from author evidence.

Record access date, canonical URL, version/commit, exact path/cell/function/object, file size and SHA-256 when local bytes are decisive. Record failed access and authentication boundaries; do not infer file contents from a landing page.

When an article's supplementary link fails, check the full-text XML and the public archive catalogue for the same publication. Match the PMCID, DOI and exact file name. If the tool returns `archive_match`, inspect the actual file, confirm its format and sheet contents, and keep the archive source and digest in the work record. A candidate link or an interrupted transfer does not establish access to the table. For linked studies, check whether a GEO series points to subseries containing the actual study groups.

## Provenance classes

- `AUTHOR_EXACT`: the authors' exact paper, code, data object, mapping or output.
- `AUTHOR_DERIVED`: a compact object deterministically derived from author material with documented transformation and identity.
- `PUBLIC_RECONSTRUCTION`: a defensible non-author reconstruction based on public evidence.
- `STYLE_REFERENCE`: used only for layout or appearance; never for scientific values.
- `USER_MODIFIED_BASELINE`: a user-authorized departure such as PlotXY palette or revised annotation.

Classify per object, not once per project. A package may combine author-exact code, author-derived input and user-modified colors.

## Evidence vocabulary

Use exact statements:

- `found`: existence verified.
- `downloaded`: bytes obtained.
- `hash_verified`: identity checked.
- `mapped`: panel-to-code/object relation recorded.
- `generated`: current command created the artifact.
- `PASS`: named current-version check passed.
- `not_run`: check was not executed.
- `unavailable`: source could not be accessed.

Never turn `found` into `executed`, `downloaded` into `author exact`, or an old PASS into a current PASS.

## Required source map questions

- Which exact code determines each panel/layer?
- Which object supplies plotted values, order, labels and categories?
- Which transformations occur before routine plotting?
- Does a correction affect identity, values, labels or only metadata?
- Which file may legally be redistributed?
- What is unavailable, and does it dominate the claim?

## Conflict handling

### Before treating a failed join as missing data

Read candidate keys as strings. Inspect the beginning, middle and end of each column together with counts of unique, blank, numeric-looking and text values. A sorted prefix may contain only one representation. Compare exact matches, duplicates, mapped matches and unresolved rows separately for each source. Check the identifier system against metadata before applying a crosswalk. Apparent date serials or truncated keys require evidence for any conversion. Preserve the unmodified field. A group with no mapped keys requires investigation before interpreting its overlap as zero.

An empty first header cell can sit above real identifiers. Compare the first physical column to the parsed field before using R row names or a pandas index. Check for automatically generated counters, including gaps introduced by filtering. When a script returns key_column_warnings, trace the key back to the original table and quantify the direct or mapped overlap with each source before running expensive statistics. Sequential numeric identifiers can be legitimate. The warning alone never justifies changing values, dropping records or rejecting a source. Rebuild dependent tables and annotations after any correction.

An index entry is a lead. If a cited upstream publication is identified by PMID, verify that exact record. For listed attachments, compare article identifiers, the repository file inventory and the actual sheet names before using a table.

### Conflicting versions

List the conflicting claims and their dates/versions. Prefer a newer official correction only when it addresses the conflict. Prefer executable author code over a prose paraphrase for implementation details, while retaining caption/method constraints. If the conflict remains unresolved, preserve both, state the operational choice, and lower status. Never manufacture a hybrid source.

## Status vocabulary

- `COMPLETE`
- `VISUAL_REVIEW_NEEDED`
- `APPROXIMATE_PUBLIC_RECONSTRUCTION`
- `SOURCE_READY`
- `BLOCKED`
- `ABANDON_NOT_SUITABLE`

Legacy labels may be documented during repair but new output uses only these statuses.


## Author code without its plotted result object

Finding author code does not imply the required RDS or other plotted object was published. Lock the commit, identify the exact input object and drawing calls, and inspect public data before rebuilding upstream analysis. Do not feed normalized public expression into a count-based author model merely because it is downloadable. Preserve the authentic object interface and test it using a genuine independent example outside the release when the paper object is missing.

For a plotting example, evaluate exact recovery and public reconstruction separately. A public matrix from the same study can be useful even if the private intermediate table used another scale. Verify the study, sample identities, group direction, experimental units, feature identifiers, background coverage and any transformations. A match between column names and sample metadata is only a lead. Check whether the method is meaningful on the available scale. When it is, compute an independent example on that scale and classify the affected inputs and all dependent layers as `PUBLIC_RECONSTRUCTION`. State what can change, including ordering, membership and annotations. Preserve the public scale in labels and describe it in both manuals. Keep derived tests distinct from published results. Do not assert equivalence, silently undo an unknown transformation, feed continuous values to a raw-count model, or infer results from display marks. When the scientific question requires unavailable units or the grouping cannot be verified, keep that limitation explicit and block unsupported claims.

When the user accepts a coordinate-derived example, keep it as an explicit input mode, never an automatic fallback. Prefer published PDF vector positions and contours to random or hand-invented observations. State that contours are display geometry, not gene-level samples or recalculated statistics; preserve bubble diameters without guessing per-term counts. If an x-axis and colourbar disagree in the publication, retain separate measured fields and record the ambiguity rather than silently inventing one common statistic. An official-object interface plus a coordinate example remains an approximate reconstruction until the paper object is available.

For a plotting task with `--allow-published-geometry`, inspect the verified paper or author preprint with `measure_published_panel` when source objects cannot be obtained. Record the exact version, figure, page, crop, axis anchors, coordinate transformation, uncertainty and unreadable layers. Compare units and facet order with the caption. Use semantic input tables and independent plotting primitives. Keep extraction scripts and intermediate marks in `_work`. Do not replay an image, an entire PDF drawing stream or a pixel matrix as the output. Report `STATUS: APPROXIMATE_PUBLIC_RECONSTRUCTION` and `INPUT_MODE: PUBLISHED_GEOMETRY` in discovery. Keep those codes in the handoff and contract. Explain measured quantities and limitations in the manual in plain language.

An access error describes the attempted route. Check unvisited links in citation metadata, public attachment inventories and corresponding preprint records before concluding that required evidence is unavailable. Distinguish an inaccessible document, an unmeasurable panel and a verified panel mismatch in the work log. Never replace the requested panel silently.
