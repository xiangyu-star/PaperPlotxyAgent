"""Bounded PDF-only typography trials on the current signed data.

The planner receives measurements, never an altered package or a verdict.
The comparison is local to one blocked review. Only the installed renderer
runs, on a fresh copy of the two explicitly declared input tables.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import subprocess
import tempfile

from tools import membership_plot as backend
from tools.membership_layout_check import primary_matrix
from tools.pdf_text_audit import audit_pdf_text_collisions
from tools.radial_row_probe import projected_slots
from tools.script_process import run_script
from tools.text_clip import inspect_radial_ink


# One R process, one immutable sector layout and the same device for every
# trial. The interior links never affect text metrics and are not rasterized.
_PROOF = r'''
source("profile.R", local = TRUE, encoding = "UTF-8")
spec <- jsonlite::read_json("backend_contract.json", simplifyVector = FALSE)
patch <- jsonlite::read_json("variants.json", simplifyVector = FALSE)
keys <- unlist(spec$source_keys, use.names = FALSE)
data <- read_membership(".", keys)
z <- read_plot_controls(spec)
layout <- signed_chord_layout(data$x, c(z$positive_span, z$negative_span),
                              z$group_gap, z$source_gap, z$bearing, data$totals,
                              z$item_weight, data$offsets, spec$bearing_anchor, data$edge_rank)
draw <- function(i) {
  p <- read_plot_controls(spec, patch[[i]])
  p$show_links <- FALSE
  file <- paste0("proof-", i, ".pdf")
  grDevices::cairo_pdf(file, width = p$figure_width, height = p$figure_height,
                       family = p$font_family, bg = p$background_color, pointsize = 10)
  shown <- tryCatch(plot_signed_layout(layout, data, p, c(p$positive_colors, p$negative_colors),
                                       c(p$positive_titles, p$negative_titles)),
                    finally = grDevices::dev.off())
  stopifnot(all(shown))
  write_chord_tables("example_output", layout, data, shown, p)
  stopifnot(file.rename(file, paste0("valid-", i, ".pdf")))
}
for (i in seq_along(patch)) try(draw(i), silent = TRUE)
'''


def _variants(defaults, fidelity):
    """Change presentation only. A measured rim can correct framing, never sector weights."""
    radius = defaults["body_radius"]
    aspect = defaults.get("body_aspect", 1.)
    if fidelity:
        samples = [fidelity[part] for part in ("generated", "reference")]
        projected = all("horizontal_radius_pct_short_side" in t and "rim_aspect_xy" in t for t in samples)
        metric = "horizontal_radius_pct_short_side" if projected else "body_radius_pct_short_side"
        measured = [t[metric] / 100 for t in samples]
        if (all(t.get("center_source") == "fitted" for t in samples)
                and abs(measured[0] - radius) <= .012 and .22 <= measured[1] <= .42):
            if projected and abs(samples[0]["rim_aspect_xy"] - aspect) <= .02:
                target = samples[1]["rim_aspect_xy"]
                if .8 <= target <= 1.25 and abs(target - aspect) > .025:
                    aspect = target
            if (projected or aspect == 1.) and abs(measured[0] - measured[1]) > .003:
                radius = round(measured[1], 4)
    size = defaults["item_pt"]
    choices = []
    # Compare at the present size first. A larger proof is useful when the
    # nominal size looks small after equal-width scaling. Never reduce type.
    for pt in dict.fromkeys((size, max(size, min(5.2, round(size * 1.12, 2))))):
        for mode in ("packed", "paired", "paired_narrow"):
            proposed = {"body_radius": radius, "body_aspect": aspect, "item_layout": mode, "item_pt": pt,
                        "accent_pt": round(defaults["accent_pt"] + pt - size, 3)}
            # Compare assignments with the same radial clearance. A large
            # inherited gap can otherwise dominate a difference in packing.
            proposed["item_row_gap_pt"] = round(min(defaults["item_row_gap_pt"], pt / 4), 2)
            patch = {key: v for key, v in proposed.items() if defaults.get(key, 1.) != v}
            if patch and patch not in choices:
                choices.append(patch)
    return choices


def _attachment(path, audit, expected):
    """Measure actual name ink relative to the trial's projected baseline.

    The temporary device deliberately skips ribbon painting. Never supply
    this measurement as evidence about a full page, a verdict or a new data
    mapping. With incomplete ink evidence, do not infer a zero offset.
    """
    try:
        import pymupdf
        match = audit["membership_coverage"]
        style = match["pdf_label_styles"]
        if (style["unique_labels_checked"] != expected or style["matching_defaults"]["size"] != expected
                or match["signed_links_matched_in_export"] != match["input_signed_links"]):
            return {}
        with pymupdf.open(path) as doc:
            page = doc[0]
            probe = projected_slots(path, expected, page.rect.width, page.rect.height)
            if not probe:
                return {}
            ink = inspect_radial_ink(page, pymupdf, probe["center"], row_probe=probe)
        result = ink["one_row_probe"]
        if (result["names"] == expected and ink["contact_count"] == 0
                and ink["label_count"] == audit["radial_capacity"]["ink"]["label_count"]):
            return {"outward_p90_pt": result["current_outward_p90_pt"],
                    "names_within_1pt": result["current_names_within_1pt_of_baseline"]}
    except (OSError, KeyError, ValueError, IndexError, TypeError, ArithmeticError, ImportError, RuntimeError):
        pass
    return {}


def _clean(path: Path, expected: int, narrow: bool):
    """Reject incomplete measurements, misplaced marks and lost labels."""
    if narrow:
        import pymupdf
        with pymupdf.open(path) as doc:
            if not any("LiberationSansNarrow" in font[3] for font in doc[0].get_fonts()):
                return None
    audit = audit_pdf_text_collisions(path)
    match = audit.get("membership_coverage", {})
    rays = match.get("angular_alignment", {})
    ink = audit.get("radial_capacity", {}).get("ink", {})
    if (not audit.get("available") or audit.get("collision_count") != 0 or audit.get("clipped_count") != 0
            or not audit.get("internal_clip_check_complete") or audit.get("internal_clip_warnings")
            or not ink.get("available") or ink.get("partial_coverage") or ink.get("contact_count") != 0
            or match.get("input_items") != expected or match.get("names_matched_in_pdf") != expected
            or rays.get("name_rays_in_own_slot") != expected
            or (match.get("input_marked_patterns") and (not match.get("mark_counts_agree")
                or rays.get("marked_groups_in_place") != match["input_marked_patterns"]))):
        return None
    return {"ink_runs": ink["label_count"], "names_in_own_slot": expected,
            "group_marks_in_place": rays.get("marked_groups_in_place"),
            **_attachment(path, audit, expected)}


def _shortlist(options, defaults):
    """Prefer measured attachment, with a larger, regular-width alternative.

    Every candidate already passed the same mandatory text checks. The
    narrow face may trade letter width for proximity, so keep that choice
    visible. Without measurements retain the smallest edit as a fallback.
    """
    def size(row):
        return row["changes"].get("item_pt", defaults["item_pt"])

    def narrow(row):
        return row["changes"].get("item_layout", defaults["item_layout"]) == "paired_narrow"

    def distance(row):
        value = row.get("outward_p90_pt")
        return value if type(value) in (float, int) and math.isfinite(value) else math.inf

    if not options:
        return []
    if not any(math.isfinite(distance(x)) for x in options):
        compact = min(options, key=lambda x: len(x["changes"]))
        other = max(options, key=size)
    else:
        best = min(map(distance, options))
        # Prefer fuller lettering when the difference is less than a tenth
        # of an em. Fractional side bearings alone can cause such a delta.
        near = [x for x in options if distance(x) <= best + defaults["item_pt"] / 10]
        compact = min(near, key=lambda x: (narrow(x), -size(x), distance(x), len(x["changes"])))
        # Give the model an option without condensed lettering, even when
        # the nearest-to-track sample uses larger narrow text.
        candidates = [x for x in options if x is not compact]
        if not candidates:
            return [compact]
        other = min(candidates, key=lambda x: (narrow(x) and narrow(compact), -size(x),
                                               distance(x), len(x["changes"])))
    return [compact] if other == compact else [compact, other]


def blocked_layout_trials(work: Path, skill: Path, review: dict, rscript: str, env: dict,
                          *, attempted=None) -> dict:
    """Measure alternatives, returning at most two small changesets. Never run job code."""
    try:
        extent = review.get("reference_extent")
        if (not rscript or not review.get("ok") or review.get("verdict") != "NEEDS_REFINEMENT"
                or extent not in ("complete", "unavailable") or not review.get("blocking_defects")
                or (attempted is not None and work in attempted)
                or work.name != "_work" or work.resolve(strict=True) != work):
            return {}
        audit = review["text_collision_audit"]
        ring = audit.get("radial_capacity", {})
        count = audit["membership_coverage"]["input_items"]
        # A legible but poorly scaled first proof can still fail typography.
        # Only a complete reference and an explicit visual finding justify
        # trials on a collision-free page. Never use a score alone.
        score = review.get("dimension_scores", {}).get("labels_and_typography")
        type_finding = (extent == "complete" and type(score) in (int, float) and 0 <= score < 86
                        and any(d.get("category") == "labels_and_typography"
                                for d in review["blocking_defects"] if isinstance(d, dict)))
        if (type(count) is not int or not 24 <= count <= 900 or not audit.get("available")
                or not (type_finding or audit["clipped_count"] or audit["collision_count"]
                        or ring.get("ink", {}).get("contact_count"))):
            return {}
        # A proof without the missing annotation layer cannot establish
        # clearance for it. Reserve the bounded attempt until it is present.
        if (not audit["membership_coverage"].get("input_marked_patterns")
                and any(isinstance(d, dict) and d.get("category") == "annotations_and_significance"
                        for d in review["blocking_defects"])):
            return {}
        active = work.parent / "package"
        profile = backend.profile_source(skill)
        active_plot = backend._read(active / "plot.R")
        if not backend.same_chord_geometry(active_plot, profile):
            return {}
        # Only the installed code is copied into the temporary process.
        # Local label/mark edits may change the measured clearance. Expose
        # that difference, and never reuse this result for the full page.
        custom_type = active_plot != profile
        spec = json.loads(backend._read(active / "backend_contract.json"))
        keys = spec["source_keys"]
        defaults = {r["name"]: r["default"] for r in spec["parameters"]}
        anchor = spec.get("bearing_anchor", "center")
        controls = backend._parameters(dict(source_keys=keys, bearing_anchor=anchor,
                                           **{k: defaults[k] for k in backend._FIELDS[1:]}))
        backend._overrides(controls, defaults, len(keys))
        if (spec["parameters"] != controls or not backend._matches_main(backend._read(active / "main.R"), controls)
                or defaults["label_mode"] != "all" or not defaults["show_marks"]):
            return {}
        # A missing source-context crop cannot justify changing framing.
        # Label clearance can still be tested against this page in isolation.
        fidelity = (review.get("metrics", {}).get("ring_geometry", {}).get("fidelity")
                    if extent == "complete" else None)
        variants = _variants(defaults, fidelity)
        members = backend._read(active / "example_input/members.tsv")
        if (not primary_matrix(active, members.splitlines()[0].split("\t"))
                or len(members.splitlines()) != count + 1):
            return {}
        with tempfile.TemporaryDirectory(dir=work, prefix=".type-proof-") as folder:
            pkg = Path(folder) / "package"
            src, out = pkg / "example_input", pkg / "example_output"
            src.mkdir(parents=True)
            out.mkdir()
            (src / "members.tsv").write_text(members, encoding="utf8")
            totals = active / "example_input/totals.tsv"
            if totals.exists() or totals.is_symlink():
                (src / "totals.tsv").write_text(backend._read(totals), encoding="utf8")
            # Only reproduce the validated active column binding. Additional
            # descriptive columns must not become extra data sources here.
            settings = {"parameters": controls, "source_keys": keys, "bearing_anchor": anchor,
                        "routine_input": [{"path": "example_input/members.tsv", "role": "signed_membership",
                                           "required": True, "columns": ["item", *keys]}]}
            for file, data in (("backend_contract.json", settings), ("variants.json", variants)):
                (pkg / file).write_text(json.dumps(data, allow_nan=False), encoding="utf8")
            (pkg / "profile.R").write_text(profile, encoding="utf8")
            (pkg / "proof.R").write_text(_PROOF, encoding="utf8")
            if attempted is not None:
                attempted.add(work)  # Only a real proof uses this case's single attempt.
            result = run_script([rscript, "--vanilla", "proof.R"], timeout=30, cwd=str(pkg), env=env)
            if result.returncode:
                return {}
            options = []
            for i, patch in enumerate(variants, 1):
                page = pkg / f"valid-{i}.pdf"
                if not page.is_file():
                    continue
                proof = out / "preview.pdf"
                page.replace(proof)
                # The device, projected rim and type sizes may differ by
                # sample. Bind its own defaults before reading the PDF.
                values = {**patch, "show_links": False}
                current = [{**r, "default": values.get(r["name"], r["default"])} for r in controls]
                (pkg / "backend_contract.json").write_text(
                    json.dumps({**settings, "parameters": current}, allow_nan=False), encoding="utf8")
                mode = patch.get("item_layout", defaults["item_layout"])
                evidence = _clean(proof, count, mode == "paired_narrow")
                if evidence:
                    options.append({"changes": patch, **evidence})
            if not options:
                return {}
            distance = ring.get("one_row_probe", {}).get("current_outward_p90_pt")
            measured = ({"reviewed_outward_p90_pt": distance}
                        if type(distance) in (int, float) and math.isfinite(distance) and distance >= 0 else {})
            return {"tested": len(variants), "clean_layouts": len(options), **measured,
                    "options": _shortlist(options, defaults), "local_typography_excluded": custom_type,
                    "scope": "Temporary text proofs only, with links omitted. Fixed data, weights, layout angles and page "
                             "size. Installed renderer only. Local type edits are absent from these proofs. "
                             "No detected text overlap, clipping or glyph contact in these options. "
                             "outward_p90_pt measures the 90th percentile of extra name distance from the intended "
                             "track inset. Compare with current_outward_p90_pt and judge letter width separately. "
                             "For a suitable option use configure_membership_chords(changes=...), then render "
                             "all layers and obtain a new visual review. No package or score changed."}
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError,
            RuntimeError, subprocess.TimeoutExpired, ImportError):
        return {}
