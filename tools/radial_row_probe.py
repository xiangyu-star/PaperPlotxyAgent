"""Counterfactual one-row contact on the current signed plot's actual name ink.

This is a bounded translation of individual masks, not another drawing, a
score or a claim that these are the only possible label positions.
"""
from __future__ import annotations

import math
from pathlib import Path
import time

import numpy as np

from tools.layer_evidence import _tables
from tools.membership_layout_check import _specification


def probe_slots(pdf: Path, matching: dict, width: float, height: float) -> dict:
    """Use only a fully matched, projected export with known default device geometry."""
    try:
        n = matching["input_items"]
        marks = matching["angular_alignment"]
        styles = matching["pdf_label_styles"]
        ribbons = matching["pdf_ribbons"]
        if (not 24 <= n <= 900 or marks["name_rays_in_own_slot"] != n
                or styles["unique_labels_checked"] != n or styles["matching_defaults"]["size"] != n
                or not ribbons["exported"] == ribbons["both_ends_match"] == matching["input_signed_links"]):
            return {}
        return projected_slots(pdf, n, width, height)
    except (KeyError, TypeError, AttributeError):
        return {}


def projected_slots(pdf: Path, n: int, width: float, height: float) -> dict:
    """Return baseline coordinates only. No assertion that any ribbon or text was drawn.

    The full-page probe verifies the vector endpoints first. Isolated type
    proofs omit ribbons and use these coordinates only for comparing spacing.
    """
    try:
        spec = _specification(pdf.parent.parent)
        p = {v["name"]: v["default"] for v in spec["parameters"]}
        if not (p["show_tracks"] is True and p["label_mode"] == "all" and p["show_grid"] is True):
            return {}
        k = len(spec["source_keys"])
        radius = min(width, height) * p["body_radius"]
        rim = radius * (1 + p["grid_gap"] + p["grid_width"] + p["track_inset"]
                        + k * p["track_width"] + (k - 1) * p["track_gap"])
        ratio = p.get("body_aspect", 1.)
        cx, cy = width / 2 + p["center_x_pt"], height / 2 - p["center_y_pt"]
        if not (0 < cx < width and 0 < cy < height and .8 <= ratio <= 1.25 and
                50 <= radius < rim <= max(width, height) and 0 <= p["item_pad_pt"] <= 25):
            return {}
        for name, fields, rows in _tables(pdf.parent):
            if name != "preview.items.tsv" or len(rows) != n:
                continue
            slots = {}
            for record in rows:
                row = dict(zip(fields, record))
                theta = math.radians(float(row["center_deg"]))
                if not 0 <= theta <= math.tau or row["label_drawn"] != "TRUE":
                    return {}
                x, y = math.sin(theta), -math.cos(theta) / ratio
                length = math.hypot(x, y)
                slots[row["item"].replace("\u2212", "-")] = (
                    x / length, y / length, rim * length + p["item_pad_pt"])
            if len(slots) == n:
                return {"center": (cx, cy), "slots": slots, "declared_inset_pt": p["item_pad_pt"]}
    except (ArithmeticError, OSError, RuntimeError, KeyError, IndexError, ValueError, TypeError, AttributeError):
        pass
    return {}


def _shift(mask, x, y, dx, dy):
    """Pack a mask with an integer pixel shift, preserving sub-byte translations."""
    left, pad = divmod(dx, 8)
    if pad:
        out = np.zeros((mask.shape[0], mask.shape[1] + 1), np.uint8)
        out[:, :-1] = mask >> pad
        out[:, 1:] |= mask << (8 - pad)
        mask = out
    return x + left, y + dy, mask


def _local_clearance(rows, moves, deadline):
    """Probe individual outward names against the stationary name layer.

    These are independent alternatives. A clear move can still be too
    close for legibility, change the reading order or meet other ink.
    """
    if not moves:
        return {}
    rect = np.array([(x, y, x + bits.shape[1], y + bits.shape[0]) for x, y, bits in rows])
    x0, y0, x1, y1 = rect.T
    budget = 16_000_000

    def touches(i, shifted):
        nonlocal budget
        a, b, bits = shifted
        c, d = a + bits.shape[1], b + bits.shape[0]
        for j in np.flatnonzero((x1 > a) & (x0 < c) & (y1 > b) & (y0 < d)):
            if i == j:
                continue
            x, y, mask = rows[j]
            left, right = max(a, x), min(c, x + mask.shape[1])
            top, bottom = max(b, y), min(d, y + mask.shape[0])
            budget -= (right - left) * (bottom - top)
            if budget < 0:
                return None
            if (bits[top-b:bottom-b, left-a:right-a] & mask[top-y:bottom-y, left-x:right-x]).any():
                return True
        return False

    quarter = baseline = both = 0
    for i, first, full in moves:
        if time.monotonic() > deadline:
            return {}
        a, b = touches(i, first), touches(i, full)
        if a is None or b is None:
            return {}
        quarter += a
        baseline += b
        both += a and b
    return {"tested": len(moves), "quarter_contacts": quarter, "baseline_contacts": baseline,
            "both_contacts": both}


def measure_single_row(rows, probe, scale, contacts):
    """Align inner ink edges, keeping the local baseline direction and the exact label mask."""
    if not probe:
        return {}
    try:
        deadline = time.monotonic() + .8
        cx, cy = probe["center"]
        slots = probe["slots"]
        shifted = {}
        closer = []
        offsets = []
        stationary, moves = [], []
        remaining = 65_000_000
        for x, y, mask, text in rows:
            key = text.replace("\u2212", "-")
            if key not in slots:
                continue
            if time.monotonic() > deadline or mask.size * 8 > remaining:
                return {}
            ux, uy, wanted = slots[key]
            # An inline gene identifier may be repeated in a source title.
            # Avoid counting a different ray, and abstain for ambiguous fills.
            a = (8 * x + 4 * mask.shape[1]) / scale - cx
            b = (y + .5 * mask.shape[0]) / scale - cy
            if a * ux + b * uy <= 0 or abs(a * uy - b * ux) > 4:
                continue
            if key in shifted:
                return {}
            remaining -= mask.size * 8
            yy, xx = np.nonzero(np.unpackbits(mask, axis=1))
            edge = ((xx + 8*x + .5) * ux + (yy + y + .5) * uy).min() / scale - (cx*ux + cy*uy)
            gap = float(edge - wanted)
            if not -2 <= gap <= min(150, .55*wanted):
                return {}
            offsets.append(gap)
            dx, dy = round(-gap * ux * scale), round(-gap * uy * scale)
            shifted[key] = (*_shift(mask, x, y, dx, dy), "")
            # Leave near-rim ink in place. Compress only excess distance
            # along each actual ray, without reassigning rows or scaling type.
            travel = max(0., gap - 1) / 4
            closer.append((*_shift(mask, x, y, round(-travel * ux * scale),
                                   round(-travel * uy * scale)), ""))
            # Reuse the same two integer translations but leave every other
            # name at its original location. Test only substantial offsets.
            if gap >= 4:
                moves.append((len(stationary), closer[-1][:3], shifted[key][:3]))
            stationary.append((x, y, mask))
        if not slots or len(shifted) != len(slots) or sum(abs(v) <= 1.5 for v in offsets) * 10 < len(slots):
            return {}
        result = contacts(list(shifted.values()), deadline, (cx, cy))
        if result is None:
            return {}
        count, _, groups = result
        local = {}
        if max(offsets) > 2:
            packed = contacts(closer, deadline, (cx, cy))
            if packed is not None:
                local = {"quarter_inset_contact_pairs": packed[0],
                         "quarter_inset_names_in_contact": packed[2].get("contacted_spans", 0)}
        if single := _local_clearance(stationary, moves, deadline):
            local["individual_insets_from_4pt"] = single
        if "declared_inset_pt" in probe:
            local["declared_inset_pt"] = probe["declared_inset_pt"]
        return {"names": len(slots), "hypothetical_contact_pairs": count,
                "hypothetical_names_in_contact": groups.get("contacted_spans", 0),
                "current_names_within_1pt_of_baseline": sum(abs(v) <= 1 for v in offsets),
                "current_outward_max_pt": round(max(0., max(offsets)), 2),
                **local,
                "current_outward_p90_pt": round(float(np.percentile(offsets, 90)), 2)}
    except (ValueError, IndexError, KeyError, TypeError, ArithmeticError, RuntimeError):
        return {}
