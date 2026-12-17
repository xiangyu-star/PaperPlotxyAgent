"""Auditable visual checks. The judge reports observations; software counts them.

The percentages below describe compliance with applicable requirements, never
pixel similarity, scientific accuracy or a probability of human acceptance.
"""
from __future__ import annotations

from collections import Counter

METHOD = "visual-checklist-1"
# (stable category used by the repair loop, three named questions). No chart names,
# paper IDs, target values, iteration numbers or provider-specific score weights.
GROUPS = {
    "layout": ("global_orientation_and_geometry", {
        "scope": "All requested panels, boundaries and their arrangement are present.",
        "direction": "Panel orientation, group positions and ordering rules agree.",
        "body": "Body size, aspect and margins preserve the reference hierarchy at equal width.",
    }),
    "layers": ("tracks_and_layers_hierarchy", {
        "marks": "The required data marks and visual encoding are present.",
        "stacking": "Layer order, grouping and foreground/background relationships are intact.",
        "mapping": "Visible marks attach to the intended categories, axes, bands or endpoints.",
    }),
    "color": ("color_palette_and_opacity", {
        "roles": "Classes and signs retain their color roles, checked on isolated marks.",
        "contrast": "Palette and contrast preserve all distinctions needed to read the plot.",
        "opacity": "Alpha and overprinting retain visible features without obscuring layers.",
    }),
    "type": ("labels_and_typography", {
        "reading": "Required lettering is present, legible and oriented for reading at panel scale.",
        "hierarchy": "Size hierarchy, emphasis, case, italic and mathematical scripts preserve meaning.",
        "attachment": "Label ownership, alignment and number of rows match the reference.",
    }),
    "annotations": ("annotations_and_significance", {
        "keys": "Legends, keys and explanations of symbols are represented where required.",
        "placement": "Callouts, significance symbols and brackets belong to the correct group.",
        "notation": "Notation and sign conventions agree with the supplied evidence; never infer a P value.",
    }),
    "axes": ("axes_ticks_and_line_weights", {
        "scales": "Axis type, transform, direction and baselines follow the reference.",
        "ticks": "Required ticks, labels and units communicate the correct scale.",
        "strokes": "Rules, boundaries and stroke hierarchy are present and readable.",
    }),
    "finish": ("cleanliness_and_no_corner_tag", {
        "overlap": "No interfering labels, glyph contacts or text obscured by unrelated marks.",
        "clipping": "No required artwork or text is cut by a page edge, mask or viewport.",
        "extras": "No extra panel letters, legends, guides or unrelated content.",
    }),
}
CATEGORY = {key: category for category, checks in GROUPS.values() for key in checks}
# Some plots have no text, axes, transparency, categorical colors or statistical labels.
# An omitted feature that is present on one side is never non-applicable.
OPTIONAL = frozenset(("roles", "opacity", "reading", "hierarchy", "attachment",
                      "keys", "placement", "notation", "scales", "ticks", "strokes"))
STATES = ("met", "minor", "fail", "na", "unknown")


def instructions() -> str:
    lines = []
    for group, (_, checks) in GROUPS.items():
        lines.append(group + ": " + " ".join(f"{key}: {question}" for key, question in checks.items()))
    return "\n".join(lines) + """
Return only one JSON object. Do NOT assign points, a pass/fail verdict or an overall rating.
- "checks": an object mapping EVERY one of the 21 lower-case question keys (scope, direction, body, ... extras)
  directly to one of "met", "minor", "fail", "na", "unknown". Do not nest keys by group.
- "evidence": an object with exactly seven keys (layout, layers, color, type, annotations, axes, finish).
  Give a short, location-specific comparison for each group. Explain minor and na findings there.
- "reference_extent": "complete", "incomplete", "uncertain" or "unavailable" as directed below.
- "blocking_defects": list of objects with "criterion" (one question key), "region", "reference_observation",
  "generated_observation", "reader_impact" and "fix_instruction", all nonempty strings. Include at least one
  such finding for every failed check. Do not repeat a single cause as several different failures.
- "minor_polish" and "expected_data_differences": two lists of short strings. Use [] if none.
- "summary_zh": concise Chinese summary of the observed differences.
"met" means the requirement is satisfied. "minor" means a visible refinement only: the same reader
can still decode the plot, hierarchy and associations without ambiguity. Both satisfy the requirement.
"fail" requires an observable departure affecting interpretation, legibility, layout or an explicit constraint.
For a confirmed text collision use overlap, for truncation use clipping. Do not fail reading a second time
unless a separate problem exists. A changed number of observations alone cannot fail a check.
Use the most specific check for a single cause. A reversed numerical axis belongs to scales;
an otherwise unchanged category with its hue swapped belongs to roles. Do not count the same
problem again under direction, mapping or keys. A legend belongs to keys, an independently
misplaced callout to placement and an incorrect sign or significance convention to notation.
For mapping, inspect observable relationships at representative locations. For example, check
that bars land on the correct categories or that links end at the intended tracks. Use any
supplied measurements of assignments. Describe what was inspected. A visible misattachment or
a verified assignment conflict is a failure. A visual check does not certify every plotted
identity, the original records or the statistical analysis. Missing row-level evidence alone
does not make the visible relationship unknown. If the relationship itself cannot be inspected,
report unknown and explain what view or measurement would resolve it.
"na" is only for a feature absent on BOTH figures, and only for: """ + ", ".join(sorted(OPTIONAL)) + """.
Use na consistently for absent features, e.g. no transparency or overprinting on either side
means opacity is na. If neither side has statistical or signed notation, notation is na.
Use "unknown" if evidence is genuinely insufficient to judge a required check. Do not infer absence
from a cut-off source or classify missing required features as na. Review only visible encoding;
do not require raw research data to assess the appearance of a reconstructed chart."""


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 2400


def findings(answer):
    """Validate only observations. Free-form scores and verdicts cannot override these."""
    checks = answer.get("checks")
    evidence = answer.get("evidence")
    errors, defects = [], []
    if not isinstance(checks, dict) or checks.keys() - CATEGORY.keys():
        errors.append("checks")
    if not isinstance(evidence, dict) or evidence.keys() - GROUPS.keys():
        errors.append("evidence")
    if errors:
        return [], errors
    errors.extend("missing." + k for k in CATEGORY if k not in checks)
    errors.extend("evidence." + k for k in GROUPS if k not in evidence)
    for key, state in checks.items():
        if state not in STATES or (state == "na" and key not in OPTIONAL):
            errors.append("checks." + key)
        elif state == "unknown":
            errors.append("unresolved." + key)
    for group, note in evidence.items():
        if not _text(note):
            errors.append("evidence." + group)
    rows = answer.get("blocking_defects")
    if not isinstance(rows, list) or len(rows) > 60:
        return [], errors + ["blocking_defects"]
    fields = ("region", "reference_observation", "generated_observation", "reader_impact", "fix_instruction")
    for i, item in enumerate(rows, 1):
        key = item.get("criterion") if isinstance(item, dict) else None
        if not isinstance(key, str) or key not in CATEGORY or not all(_text(item.get(k)) for k in fields):
            errors.append(f"blocking_defects[{i}]")
            continue
        defects.append({"id": f"V{i}", "category": CATEGORY[key], "criterion": key, "priority": "high",
                        **{k: item[k] for k in fields}})
    linked = {d["criterion"] for d in defects}
    for key, state in checks.items():
        if state == "fail" and key not in linked:
            errors.append("missing_finding." + key)
    return defects, errors


def _fraction(met, count):
    # Integer arithmetic, rounded to nearest percentage point, with halves rounded up.
    return (200 * met + count) // (2 * count) if count else None


def assess(answer, blockers, audit, extent, invalid):
    """Count one finding at most once per criterion. Measurements can veto a model 'met'."""
    if invalid or extent not in ("complete", "incomplete", "unavailable"):
        unresolved = {s.split(".", 1)[-1] for s in invalid
                      if s.startswith(("unresolved.", "missing.", "checks.", "missing_finding."))}
        pending = [k for k in CATEGORY if k in unresolved]
        if extent not in ("complete", "incomplete", "unavailable"):
            pending.append("reference_extent")
        # Do not erase a verified defect just because a different question is unresolved.
        # Keep only the relevant group notes, never arbitrary fields from a malformed reply.
        notes = answer.get("evidence")
        relevant = {group: notes[group] for group, (_, keys) in GROUPS.items()
                    if isinstance(notes, dict) and _text(notes.get(group)) and (
                        any(k in pending for k in keys) or (group == "layout" and "reference_extent" in pending))}
        measured = _measured_failures(blockers, audit, extent)
        return {"method": METHOD, "status": "incomplete", "overall_score": None, "dimension_scores": {},
                "pending": pending, "pending_evidence": relevant, "measured_failures": measured}
    decisions = {key: answer["checks"][key] for key in CATEGORY}
    for defect in blockers:
        key = defect.get("criterion")
        if key in CATEGORY:
            decisions[key] = "fail"
    overrides = _measured_failures(blockers, audit, extent)
    for key in overrides:
        decisions[key] = "fail"
    scores = {}
    for name, questions in GROUPS.values():
        counts = Counter(decisions[k] for k in questions)
        scores[name] = _fraction(counts["met"] + counts["minor"], len(questions) - counts["na"])
    counts = Counter(decisions.values())
    applicable = len(decisions) - counts["na"]
    passed = counts["met"] + counts["minor"]
    return {
        "method": METHOD, "status": "assessed", "checks": answer["checks"], "evidence": answer["evidence"],
        "effective_checks": decisions, "measured_failures": overrides,
        "applicable": applicable, "satisfied": passed, "minor": counts["minor"],
        "failed": [k for k, state in decisions.items() if state == "fail"],
        "not_applicable": [k for k, state in decisions.items() if state == "na"],
        "overall_score": _fraction(passed, applicable), "dimension_scores": scores,
    }


def _measured_failures(blockers, audit, extent):
    overrides = {}

    def fail(key, reason):
        if reason not in overrides.setdefault(key, []):
            overrides[key].append(reason)

    for defect in blockers:
        kind = defect.get("id")
        if kind == "V_RADIAL_BANDS":
            if "names" in defect.get("roles", []):
                fail("attachment", kind)
            if "marks" in defect.get("roles", []):
                fail("placement", kind)
        elif kind == "V_RING_GEOMETRY":
            fail("body", kind)
    if extent == "incomplete":
        fail("scope", "reference_extent")
    if audit.get("available"):
        if audit.get("collision_count", 0):
            fail("overlap", "pdf_text_collision")
        if audit.get("clipped_count", 0):
            fail("clipping", "pdf_text_clipping")
        ink = audit.get("radial_capacity", {}).get("ink", {})
        if ink.get("available") and ink.get("contact_count", 0):
            fail("overlap", "pdf_ink_contact")
    return overrides


def consistent(review):
    """Cross-check new receipts at handoff. Never rescore historical receipts from missing evidence."""
    if "scorecard" not in review:
        return review.get("scoring_method") is None
    card = review.get("scorecard")
    if (not isinstance(card, dict) or card.get("method") != METHOD or review.get("scoring_method") != METHOD
            or card.get("status") != "assessed" or not isinstance(review.get("blocking_defects"), list)):
        return False
    try:
        blockers = review["blocking_defects"]
        visual = [d for d in blockers if "criterion" in d]
        if any(d.get("id") not in {"V_RADIAL_BANDS", "V_RING_GEOMETRY", "V_REFERENCE_EXTENT", "V_TEXT_OVERLAP"}
               for d in blockers if "criterion" not in d):
            return False
        _, errors = findings({**card, "blocking_defects": visual})
        if errors or review.get("invalid_review_fields") or review.get("ok") is not True:
            return False
        recalculated = assess(card, blockers, review["text_collision_audit"], review["reference_extent"], [])
        if recalculated.get("status") != "assessed":
            return False
        passed = not recalculated["failed"] and not blockers
        return (recalculated == card and review["overall_score"] == card["overall_score"]
                and review["dimension_scores"] == card["dimension_scores"]
                and review["verdict"] == ("PASS" if passed else "NEEDS_REFINEMENT")
                and review["convergence_status"] == ("PASSED" if passed else "REFINING"))
    except (KeyError, TypeError, AttributeError, ValueError):
        return False
