"""A short drawing plan saved alongside one task, never used as review evidence."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile


_FIELDS = {
    "panels": "Visible panels, their arrangement and shared legends.",
    "order": "Reading direction, row or sector order and scale.",
    "layers": "Group-to-color mapping, overlays and foreground labels.",
}


def schema() -> dict:
    return {
        "type": "object",
        "description": "Before coding, summarize verified layout and two or three measurable visual anchors. Omit if unknown.",
        "properties": {
            **{k: {"type": "string", "maxLength": 220, "description": label} for k, label in _FIELDS.items()},
            "anchors": {"type": "array", "minItems": 2, "maxItems": 3, "uniqueItems": True,
                        "items": {"type": "string", "maxLength": 160}},
        },
        "required": [*_FIELDS, "anchors"],
        "additionalProperties": False,
    }


def normalize(plan: dict) -> dict:
    def line(value, limit):
        if not isinstance(value, str) or len(value) > limit or not value.strip():
            raise ValueError(f"Expected nonempty layout text up to {limit} characters")
        return " ".join(value.split())

    if not isinstance(plan, dict) or set(plan) != {*_FIELDS, "anchors"}:
        raise ValueError("Expected panels, order, layers and anchors")
    anchors = plan["anchors"]
    if not isinstance(anchors, list) or not 2 <= len(anchors) <= 3:
        raise ValueError("Expected two or three measurable anchors")
    anchors = [line(item, 160) for item in anchors]
    if len(set(anchors)) != len(anchors):
        raise ValueError("Use distinct anchors")
    return {**{key: line(plan[key], 220) for key in _FIELDS}, "anchors": anchors}


def save(work: Path, plan: dict) -> dict:
    """A bad optional note must not make a successfully created skeleton fail."""
    scratch = None
    try:
        clean = normalize(plan)
        dest = work / "layout_plan.json"
        if work.is_symlink() or work.resolve() != work or dest.is_symlink():
            raise ValueError("Unexpected layout plan redirect")
        with tempfile.NamedTemporaryFile(mode="w", dir=work, encoding="utf8", delete=False) as f:
            scratch = Path(f.name)
            json.dump(clean, f, ensure_ascii=False, indent=2)
        scratch.replace(dest)
        return {"layout_plan": "_work/layout_plan.json", "anchor_count": len(clean["anchors"])}
    except (OSError, ValueError) as exc:
        return {"layout_plan_warning": str(exc)[:180]}
    finally:
        if scratch is not None:
            scratch.unlink(missing_ok=True)
