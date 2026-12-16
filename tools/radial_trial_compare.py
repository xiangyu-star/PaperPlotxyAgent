"""Measure name-to-cell distance on clean variants of the same vector drawing.

Candidates supply a PDF only. The active render supplies the projected cell
coordinates, input identities and annotation groups. Nothing is written, and
this local comparison never authorizes a release.
"""
from collections import Counter
from hashlib import sha256
import math
from pathlib import Path

from tools.layer_evidence import _tables
from tools.membership_evidence import _active_inputs, _angular_evidence, _matrix
from tools.radial_row_probe import probe_slots
from tools.text_clip import inspect_radial_ink


def _signature(page, probe, marks, edges, exports):
    """Check nontext vector geometry, independently painted names and mark bearings."""
    if page.rotation or page.get_images() or page.first_annot:
        return None
    digest = sha256()
    shapes = page.get_cdrawings(extended=True)
    if not 1 <= len(shapes) <= 15000:
        return None
    for shape in shapes:
        # A different label packing order can change the operation numbers.
        shape.pop("seqno", None)
        digest.update(repr(shape).encode("utf8"))
    spans = page.get_texttrace()
    if not 1 <= len(spans) <= 1600:
        return None
    runs, styles = [], Counter()
    for span in spans:
        if span["type"] != 0 or not 0 < len(span["chars"]) <= 256:
            return None
        text = "".join(chr(c[0]) for c in span["chars"])
        runs.append({"text": text, "dir": span["dir"], "bbox": span["bbox"]})
        styles[text, span["font"], span["flags"], round(span["size"], 2),
               tuple(span["color"]), span["opacity"]] += 1
    rays = _angular_evidence(exports, edges, marks, runs, probe["center"])
    if (rays.get("name_rays_in_own_slot") != len(probe["slots"]) or
            (marks and rays.get("marked_groups_in_place", 0) != sum(bool(x) for x in marks.values()))):
        return None
    return digest.digest(), styles


def _clean(audit):
    cap = audit.get("radial_capacity", {})
    ink = cap.get("ink", {})
    return (audit.get("collision_count") == audit.get("clipped_count") == 0
            and audit.get("internal_clip_check_complete") and not audit.get("internal_clip_warnings")
            and ink.get("available") and not ink.get("partial_coverage") and ink.get("contact_count") == 0)


def _measure(page, pymupdf, probe, audit):
    ink = inspect_radial_ink(page, pymupdf, probe["center"], row_probe=probe)
    result = ink.get("one_row_probe", {})
    if (ink.get("label_count") != audit["radial_capacity"]["ink"]["label_count"]
            or ink.get("contact_count") != 0 or result.get("names") != len(probe["slots"])):
        return {}
    return result


def baseline_context(active: Path, audit: dict):
    """Return no measurement for unsupported layouts or uncertain data bindings."""
    try:
        import pymupdf
        package = active.parent.parent
        before = audit.get("radial_capacity", {}).get("one_row_probe", {})
        if (not before or not _clean(audit) or package.name != "package"
                or active != package / "example_output/preview.pdf" or active.resolve(strict=True) != active
                or active.stat().st_size > 16 << 20):
            return None
        tables = list(_tables(package / "example_input"))
        if not _active_inputs(package, tables)[0]:
            return None
        fields, rows = next((f, r) for n, f, r in tables if n == "members.tsv")
        edges, marks = _matrix(fields, rows)
        exports = list(_tables(active.parent))
        with pymupdf.open(active) as doc:
            page = doc[0]
            probe = probe_slots(active, audit["membership_coverage"], page.rect.width, page.rect.height)
            if not probe or len(probe["slots"]) != before["names"]:
                return None
            signature = _signature(page, probe, marks, edges, exports)
            if not signature:
                return None
            return package.parent / "_work", before, probe, marks, edges, exports, signature, tuple(page.rect)
    except (ArithmeticError, IndexError, KeyError, OSError, TypeError, AttributeError,
            ValueError, RuntimeError, StopIteration, ImportError):
        return None


def placement_comparison(ctx, path: Path, audit: dict) -> dict:
    """Report displacement separately from collision counts, with a conservative local preference."""
    if not ctx or not _clean(audit):
        return {}
    try:
        import pymupdf
        work, before, probe, marks, edges, exports, source, size = ctx
        target = path.absolute()
        if (not target.is_relative_to(work) or target.resolve(strict=True) != target
                or target.stat().st_nlink != 1 or target.stat().st_size > 16 << 20):
            return {}
        with pymupdf.open(target) as doc:
            if len(doc) != 1 or tuple(doc[0].rect) != size:
                return {}
            page = doc[0]
            signature = _signature(page, probe, marks, edges, exports)
            if not signature or signature[0] != source[0]:
                return {}
            after = _measure(page, pymupdf, probe, audit)
        if not after:
            return {}
        old, new = [d["current_outward_p90_pt"] for d in (before, after)]
        if not all(type(v) in (float, int) and math.isfinite(v) for v in (old, new)):
            return {}
        same_type = signature[1] == source[1]
        better = (same_type and old - new >= max(.1 * old, 1.)
                  and after["current_names_within_1pt_of_baseline"] >= before["current_names_within_1pt_of_baseline"]
                  and after["current_outward_max_pt"] <= before["current_outward_max_pt"] + .1)
        return {"names_in_own_slot": after["names"], "same_text_and_style": same_type,
                "baseline_outward_p90_pt": old, "outward_p90_pt": new, "closer_at_same_style": better}
    except (ArithmeticError, IndexError, KeyError, OSError, TypeError, AttributeError,
            ValueError, RuntimeError, StopIteration, ImportError):
        return {}
