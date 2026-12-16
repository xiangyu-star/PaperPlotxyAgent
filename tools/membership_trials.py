"""Bounded PDF-only typography trials on the current signed data.

The planner receives measurements, never an altered package or a verdict.
The comparison is local to one blocked review. Only the installed renderer
runs, on a fresh copy of the two explicitly declared input tables.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import re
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
if (dir.exists("baseline")) {
  write_chord_tables("baseline", layout, data, rep(TRUE, nrow(data$x)), z)
}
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


_NARROW_ROWS = ("paired_narrow", "packed_narrow", "aligned_narrow", "aligned_fit_narrow")


def _frame(defaults, fidelity):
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
    return radius, aspect


def _variants(defaults, fidelity):
    radius, aspect = _frame(defaults, fidelity)
    size = defaults["item_pt"]
    choices = []
    # Compare at the present size first. A larger proof is useful when the
    # nominal size looks small after equal-width scaling. Never reduce type.
    larger = max(size, min(5.2, round(size * 1.12, 2)))
    # Compare both row assignments at the same width before changing size.
    # Keep the existing six-proof budget and include a full-width alternative.
    variants = [(size, mode) for mode in ("aligned_fit", "aligned_fit_narrow", "packed", "paired",
                                          "packed_narrow", "paired_narrow")]
    if larger > size:
        variants.extend((larger, mode) for mode in ("paired", "packed_narrow", "paired_narrow", "packed"))
    for pt, mode in variants:
        if len(choices) == 6:
            break
        proposed = {"body_radius": radius, "body_aspect": aspect, "item_layout": mode, "item_pt": pt,
                    "accent_pt": round(defaults["accent_pt"] + pt - size, 3)}
        # Compare assignments with the same radial clearance. A large
        # inherited gap can otherwise dominate a difference in packing.
        if not mode.startswith("aligned"):
            proposed["item_row_gap_pt"] = round(min(defaults["item_row_gap_pt"], pt / 4), 2)
        patch = {key: v for key, v in proposed.items() if defaults.get(key, 1.) != v}
        if patch and patch not in choices:
            choices.append(patch)
    return choices


def _aligned_variants(defaults, geometry, ring, *, title_clip=False):
    """Measured one-row proofs only. Never change a slot to buy space for type."""
    radius, aspect = _frame(defaults, geometry.get("fidelity"))
    w, h = defaults["figure_width"], defaults["figure_height"]
    short = min(w, h)
    step = geometry.get("generated", {}).get("angular_allocation", {}).get("mean_cell_pitch_deg")
    pitch = ring.get("median_neighbor_pitch_pt")
    if type(step) in (int, float) and .18 <= step < 12:
        k = len(defaults["positive_colors"])
        rim = (1 + defaults["grid_gap"] + defaults["grid_width"] + defaults["track_inset"]
               + k*defaults["track_width"] + (k-1)*defaults["track_gap"])
        pitch = 72 * short * radius * rim * math.radians(step) / max(1., aspect)
    measured = type(pitch) in (int, float) and .5 <= pitch <= 35
    pt = defaults["item_pt"]
    # Start at the actual size. If measured pitch is tight, compare readable
    # type and modest changes to the source sheet, always rendering the PDF.
    target = max(4., min(pt, round(pitch/.82, 2))) if measured else pt
    factor = max(1., .83*target/pitch) if measured else 1.
    # A near-square sheet may have extra top and bottom title space. A wider
    # sheet at unchanged height can use it without stretching the trajectories.
    square = max(w, h)/short <= 1.05 and max(w, h) <= 8.65
    longest = short if square else max(w, h)
    limit = max(1., min(1.24, 8.65/longest, 6900/(math.sqrt(w*h)*defaults["dpi"])))
    scale = min(limit, factor)
    tight = measured and pitch < .83*pt
    choices = []
    for mode, size, zoom, fill, spacing, compact_title in [
            ("aligned_fit", pt, 1., 1., defaults["item_space_pt"], False),
            ("aligned_fit", target, 1., 1., .12, False),
            ("aligned_fit", target, scale, 1., .12, False),
            ("aligned_fit", target, scale, 1.028 if tight else 1., .1, False),
            ("aligned_fit", target, min(limit, scale*1.025), 1.02 if tight else 1., .09, True),
            ("aligned_fit_narrow", target, scale, 1.02 if tight else 1., .1, True)]:
        patch = dict(item_layout=mode, item_pt=size, item_space_pt=spacing,
                     accent_pt=max(4., round(size*min(1. if tight else 1.1, defaults["accent_pt"]/pt), 2)),
                     body_radius=round(min(.46, radius*fill), 4), body_aspect=aspect)
        if zoom > 1:
            def extent(value):
                return round(max(value, short*zoom) if square else value*zoom, 3)
            patch.update(figure_width=extent(w), figure_height=extent(h))
            # More physical room for a dense ring must not silently shrink
            # unrelated headings, group symbols and ticks at equal page width.
            # The member pitch constraint applies only to the names.
            ratio = patch["figure_width"] / w
            for key, visible in (("title_pt", defaults["show_titles"]),
                                 ("mark_pt", defaults["show_marks"]),
                                 ("tick_pt", defaults["show_axis"] and defaults["show_tick_labels"])):
                if visible and ratio > 1:
                    patch[key] = min(26., round(defaults[key]*ratio, 2))
        if tight:
            # The same em-sized inset provides a little radial breathing room
            # without changing the data-to-track mapping or the label order.
            patch["item_pad_pt"] = round(max(defaults["item_pad_pt"], min(size, 5.)), 2)
        if title_clip or (compact_title and zoom > 1 and defaults["show_titles"]):
            patch["title_face"] = 5 + (defaults["title_face"]-1) % 4
        patch = {k: v for k, v in patch.items() if v != defaults[k]}
        if patch and patch not in choices:
            choices.append(patch)
    return choices


def _opening_adjustment(defaults, geometry, issues):
    """Offer a larger heading proof only for two corroborated, matched banks."""
    if not defaults["show_titles"]:
        return {}
    evidence = geometry.get("equal_width_ink", {}).get("opening_bands") or {}
    expected = [len(defaults["positive_titles"]), len(defaults["negative_titles"])]
    if not all(isinstance(evidence.get(k), dict) and evidence[k].get("traces_per_side") == expected
               for k in ("generated", "reference")):
        return {}
    a, b = evidence["generated"], evidence["reference"]
    if not all(type(x.get("tangential_px")) in (int, float) and 4 <= x["tangential_px"] <= 35
               for x in (a, b)) or not .55 <= a["tangential_px"] / b["tangential_px"] < .86:
        return {}
    # Visual role and error direction must be confirmed in the same
    # finding. No file names, item values or model-supplied numbers are used.
    observations = []
    for issue in issues:
        if not isinstance(issue, dict) or issue.get("category") != "labels_and_typography":
            continue
        message = str(issue.get("generated_observation", ""))[:1200]
        for clause in re.split(r"[.。;；\n]", message):
            if re.search(r"\b(?:headings?|titles?)\b|标题", clause, re.I) and re.search(
                    r"\b(?:small(?:er)?|shorter|undersized|tiny)\b|偏小|过小|更小|偏矮", clause, re.I):
                observations.append(clause)
    if not observations:
        return {}
    # Reserve an unchanged alternative. A measured ink ratio is not an
    # exact conversion to point size and must not be treated as one.
    face = int(defaults["title_face"] - 1) % 4 + 1
    if (face in (1, 3) and all(type(x.get("darkness_density")) in (int, float)
                               and .08 <= x["darkness_density"] <= .65 for x in (a, b))
            and a["darkness_density"] < .85*b["darkness_density"]
            and any(re.search(r"\b(?:lighter|thinner|fainter)\b|偏细|偏淡|更细", s, re.I) for s in observations)):
        face += 1
    return {"factor": min(1.22, b["tangential_px"] / a["tangential_px"]), "title_face": face + 4}


def _mark_inset(defaults, geometry, coverage, patch):
    """Keep the space between two measured rows when fitting denser text.

    A larger sheet or smaller names can bring a previously separate symbol
    band inward. Offer a floor in layout points on a temporary proof only.
    Never infer any annotation, ordering or membership from pixels.
    """
    if not all(isinstance(x, dict) for x in (defaults, geometry, coverage, patch)):
        return None
    try:
        if (not defaults["show_marks"] or defaults["mark_min_offset_pt"] or defaults["mark_shift_deg"]
                or coverage.get("mark_counts_agree") is not True):
            return None
        trial = {**defaults, **patch}
        shrink = (trial["item_pt"] / defaults["item_pt"]
                  * defaults["figure_width"] / trial["figure_width"])
        if (not 0 < shrink < .95 or not isinstance(trial["item_layout"], str)
                or not trial["item_layout"].startswith("aligned")):
            return None
        bands = geometry.get("label_bands", {})
        count = coverage["input_marked_patterns"]
        if (type(count) is not int or count < 12
                or coverage["angular_alignment"]["marked_groups_in_place"] != count
                or bands["marks"]["generated"]["sampled"] != count):
            return None
        for role in ("names", "marks"):
            row = bands[role]
            if row["reference_compact"] is not True:
                return None
            for side in ("reference", "generated"):
                evidence = row[side]
                if not (12 <= evidence["measured"] <= evidence["sampled"]
                        and evidence["measured"] >= .7 * evidence["sampled"]):
                    return None
        gap = bands["marks"]["reference"]["start_p10_pct"] - bands["names"]["reference"]["start_median_pct"]
        if not 3 <= gap <= 18:
            return None
        n = len(trial["positive_colors"])
        outer = (1 + trial["grid_gap"] + trial["grid_width"] + trial["track_inset"]
                 + n * trial["track_width"] + (n - 1) * trial["track_gap"])
        short = 72 * min(trial["figure_width"], trial["figure_height"])
        radius = short * trial["body_radius"] * outer / math.sqrt(trial["body_aspect"])
        value = round(radius * gap / 100 - trial["mark_pad_pt"], 2)
        return value if 0 < value <= 50 else None
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return None


def _title_variants(defaults, audit):
    """Probe only proven edge clips. Keep the page, physical sizes and sectors fixed."""
    if not defaults["show_titles"] or not audit.get("clipped_count"):
        return []
    def plain(title):
        return re.sub(r"^([^{}]*)\{([^{}]+)\}(?:\^([^{}]*))?$", r"\1\2\3", title)

    titles = {plain(t) for k in ("positive_titles", "negative_titles") for t in defaults[k]}
    if not any(isinstance(c, dict) and c.get("text") in titles and isinstance(c.get("edges"), dict)
               and any(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in c["edges"].values())
               for c in audit.get("clipped_ink_pt", ())):
        return []
    style = int(defaults["title_face"] - 1) % 4
    choices = []
    # Test the same weight first, then the other weight of that face.
    # A compact heading can coexist with regular-width member names.
    modes = list(dict.fromkeys((defaults["item_layout"], "aligned_fit", "aligned_fit_narrow")))
    for face in (5 + style, 5 + (style ^ 1)):
        for mode in modes:
            proposed = {"item_layout": mode, "title_face": face}
            patch = {k: v for k, v in proposed.items() if v != defaults[k]}
            if patch:
                choices.append(patch)
    return choices


def _same_renderer(plot, profile):
    """A customized reader still needs a separate, full export comparison."""
    start = "read_membership <- function(root, keys) {"
    stop = "pack_arc <- function("
    if any(text.count(boundary) != 1 for text in (plot, profile) for boundary in (start, stop)):
        return False
    left, _, body = plot.partition(start)
    _, sep, right = body.partition(stop)
    if not sep:
        return False
    canonical = profile.partition(start)[2].partition(stop)[0]
    return backend.same_chord_geometry(left + start + canonical + stop + right, profile)


def _display_marks(members, exported):
    """Allow only ASCII case changes in the scratch copy of the annotation column."""
    def rows(text):
        header, *data = text.splitlines()
        fields = header.split("\t")
        if len(fields) != len(set(fields)) or not data:
            raise ValueError("Ambiguous proof columns")
        items = [row.split("\t") for row in data]
        if any(len(row) != len(fields) for row in items):
            raise ValueError("Ambiguous proof rows")
        return fields.index("item"), fields.index("mark"), items

    key, col, entries = rows(exported)
    marks = {row[key]: row[col] for row in entries}
    key, col, records = rows(members)
    if len(marks) != len(entries) or len(records) != len(entries):
        raise ValueError("Unequal proof populations")
    for row in records:
        value = marks.pop(row[key])
        if row[col] != value and not (value.isascii() and row[col].isascii()
                                      and row[col].lower() == value.lower()):
            raise ValueError("Different label content")
        row[col] = value
    return members.splitlines()[0] + "\n" + "".join("\t".join(row) + "\n" for row in records)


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


def _clean(path: Path, expected: int, narrow: bool, *, narrow_title_pt=None):
    """Reject incomplete measurements, misplaced marks and lost labels."""
    if narrow or narrow_title_pt:
        import pymupdf
        with pymupdf.open(path) as doc:
            runs = [run for run in doc[0].get_texttrace() if "LiberationSansNarrow" in run["font"]]
            if not runs:
                return None
            if narrow_title_pt and not any(abs(run["size"] - narrow_title_pt) < .01 for run in runs):
                return None
            # A narrow title alone cannot establish that the device used
            # the requested member font. Check the names actually painted.
            if narrow:
                members = backend._read(path.parent.parent / "example_input/members.tsv").splitlines()[1:]
                names = {row.split("\t", 1)[0] for row in members}
                painted = {"".join(chr(g[0]) for g in run["chars"]) for run in runs}
                if len(names) != expected or not names.issubset(painted):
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
        changes = row["changes"]
        width = changes.get("figure_width", defaults["figure_width"])
        return changes.get("item_pt", defaults["item_pt"]) * defaults["figure_width"] / width

    def narrow(row):
        return row["changes"].get("item_layout", defaults["item_layout"]) in _NARROW_ROWS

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
        compact = min(near, key=lambda x: (narrow(x), -size(x), not x.get("heading_trial"),
                                           distance(x), len(x["changes"])))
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
                or (attempted is not None and (work, "title_clip") in attempted)
                or work.name != "_work" or work.resolve(strict=True) != work):
            return {}
        audit = review["text_collision_audit"]
        repeated = attempted is not None and work in attempted
        if repeated and (extent != "complete" or not audit.get("clipped_ink_pt")):
            return {}
        ring = audit.get("radial_capacity", {})
        count = audit["membership_coverage"]["input_items"]
        # A legible but poorly scaled first proof can still fail typography.
        # Only a complete reference and an explicit visual finding justify
        # trials on a collision-free page. Never use a score alone.
        score = review.get("dimension_scores", {}).get("labels_and_typography")
        type_finding = (extent == "complete" and type(score) in (int, float) and 0 <= score < 86
                        and any(d.get("category") == "labels_and_typography"
                                for d in review["blocking_defects"] if isinstance(d, dict)))
        split = any(d.get("id") == "V_RADIAL_BANDS" for d in review["blocking_defects"] if isinstance(d, dict))
        if (type(count) is not int or not 24 <= count <= 900 or not audit.get("available")
                or not (split or type_finding or audit["clipped_count"] or audit["collision_count"]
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
        verify_exports = not backend.same_chord_geometry(active_plot, profile)
        if verify_exports and not _same_renderer(active_plot, profile):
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
        title_proofs = _title_variants(defaults, audit) if extent == "complete" else []
        if repeated and not title_proofs:
            return {}
        geometry = review.get("metrics", {}).get("ring_geometry", {})
        names = geometry.get("label_bands", {}).get("names", {})
        single = split or (extent == "complete" and names.get("reference_compact") is True)
        if single and not repeated:
            variants = _aligned_variants(defaults, geometry if extent == "complete" else {}, ring,
                                         title_clip=bool(title_proofs))
        elif single:
            variants = [p for p in title_proofs
                        if p.get("item_layout", defaults["item_layout"]).startswith("aligned")]
        else:
            variants = title_proofs or _variants(defaults, fidelity)
        if not variants:
            return {}
        adjusted = set()
        if single and not repeated and not title_proofs and len(variants) >= 4:
            # Leave the first full-size and resized alternatives unchanged.
            # The renderer still decides clearance from the actual strings.
            if extent == "complete":
                for variant in variants[-3:]:
                    inset = _mark_inset(defaults, geometry, audit["membership_coverage"], variant)
                    if inset:
                        variant["mark_min_offset_pt"] = inset
            heading = _opening_adjustment(defaults, geometry, review["blocking_defects"])
            if heading:
                # Use the last two slots of the existing budget. Keep
                # regular-size fallbacks on this sheet if long titles clip.
                for i, patch in enumerate(variants, 1):
                    if i > len(variants)-2:
                        size = patch.get("title_pt", defaults["title_pt"])
                        trial_size = min(26., round(size*heading["factor"], 2))
                        if trial_size > size:
                            patch.update(title_face=heading["title_face"], title_pt=trial_size)
                            adjusted.add(i)
        members = backend._read(active / "example_input/members.tsv")
        if (not primary_matrix(active, members.splitlines()[0].split("\t"))
                or len(members.splitlines()) != count + 1):
            return {}
        if verify_exports:
            baseline = {name: backend._read(active / "example_output" / name, 8 << 20)
                        for name in ("preview.items.tsv", "preview.sources.tsv", "preview.links.tsv")}
            members = _display_marks(members, baseline["preview.items.tsv"])
        with tempfile.TemporaryDirectory(dir=work, prefix=".type-proof-") as folder:
            pkg = Path(folder) / "package"
            src, out = pkg / "example_input", pkg / "example_output"
            src.mkdir(parents=True)
            out.mkdir()
            if verify_exports:
                (pkg / "baseline").mkdir()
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
                # A subsequent revision can introduce a first measured title
                # clip. Allow one separate proof for that specific failure.
                attempted.add(work)
                if title_proofs:
                    attempted.add((work, "title_clip"))
            result = run_script([rscript, "--vanilla", "proof.R"], timeout=30, cwd=str(pkg), env=env)
            if result.returncode:
                return {}
            # A local reader may do more than restyle text. Require exact
            # current rows, coordinates, flags and order from installed code.
            if verify_exports and any(backend._read(pkg / "baseline" / name, 8 << 20) != text
                                      for name, text in baseline.items()):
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
                narrow_title = defaults["show_titles"] and patch.get("title_face", defaults["title_face"]) > 4
                title_pt = patch.get("title_pt", defaults["title_pt"])
                evidence = _clean(proof, count, mode in _NARROW_ROWS,
                                  narrow_title_pt=title_pt if narrow_title else None)
                if evidence:
                    options.append({"changes": patch, **evidence, **({"heading_trial": True} if i in adjusted else {})})
            if not options:
                return {}
            distance = ring.get("one_row_probe", {}).get("current_outward_p90_pt")
            measured = ({"reviewed_outward_p90_pt": distance}
                        if type(distance) in (int, float) and math.isfinite(distance) and distance >= 0 else {})
            return {"tested": len(variants), "clean_layouts": len(options), **measured,
                    "reference_single_row": single,
                    "measured_title_clip": bool(title_proofs),
                    "reader_exports_reproduced": verify_exports,
                    "options": _shortlist(options, defaults), "local_typography_excluded": custom_type,
                    "scope": "Temporary text proofs only, with links omitted. Fixed data, weights and angles. "
                             "Check physical dimensions before using any resized source sheet. Never override a "
                             "required print size. Installed renderer only. Local type edits are absent from these proofs. "
                             "No detected text overlap, clipping or glyph contact in these options. "
                             "outward_p90_pt measures the 90th percentile of extra name distance from the intended "
                             "track inset. Compare with current_outward_p90_pt and judge letter width separately. "
                             "For a suitable option use configure_membership_chords(changes=...), then render "
                             "all layers and obtain a new visual review. No package or score changed."}
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError,
            RuntimeError, subprocess.TimeoutExpired, ImportError):
        return {}
