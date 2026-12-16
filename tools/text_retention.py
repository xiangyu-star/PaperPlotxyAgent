"""Spot lost text layers and repeated ink contacts on comparable reviewed pages."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import math
from pathlib import Path
import re
from statistics import median
import unicodedata

from tools.visual_candidates import _digest, _inputs

_PDF = "example_output/preview.pdf"
_REF = "figure_ref/original_figure.png"
_LIMIT = 64 << 20


def _name(raw):
    if not isinstance(raw, str) or not 1 <= len(raw) <= 128:
        return ""
    return unicodedata.normalize("NFKC", raw).strip().replace("\u2212", "-")


def _contact_pairs(audit):
    """Use only sampled, measured contacts. A missing sample never proves a fix."""
    if not isinstance(audit, dict) or audit.get("available") is not True:
        return set()
    ring = audit.get("radial_capacity")
    ink = ring.get("ink") if isinstance(ring, dict) else None
    if not isinstance(ink, dict) or ink.get("available") is not True:
        return set()
    count, examples = ink.get("contact_count"), ink.get("examples")
    if type(count) is not int or count < 2 or not isinstance(examples, list):
        return set()
    pairs = set()
    for sample in examples[:min(8, count)]:
        if not isinstance(sample, dict):
            continue
        pair = tuple(sorted(_name(sample.get(k)) for k in ("text_a", "text_b")))
        if pair[0] != pair[1] and all(any(c.isalpha() for c in x) for x in pair):
            pairs.add(pair)
    return pairs


def _profile(pdf: Path, pairs):
    """Count visible alphabetic characters, independent of wrapping and font runs."""
    import pymupdf

    rows, total = [], 0
    wanted = {word for pair in pairs for word in pair}
    styles = {}
    with pymupdf.open(pdf) as document:
        if len(document) != 1 or document.needs_pass:
            return None
        page = document[0]
        for run in page.get_texttrace():
            if run["type"] not in (0, 1) or run["opacity"] <= 0 or not page.rect.intersects(run["bbox"]):
                continue
            total += len(run["chars"])
            if total > 100_000:
                return None
            raw = "".join(chr(c[0]) for c in run["chars"])
            if "\ufffd" in raw:
                return None
            letters = "".join(c for c in unicodedata.normalize("NFKC", raw).casefold() if c.isalpha())
            size = run["size"]
            if letters and math.isfinite(size) and size > 0:
                rows.append((size, letters))
                # A repeated label or a text split across runs is ambiguous.
                if wanted and (name := _name(raw)) in wanted:
                    font = re.sub(r"^[A-Z]{6}\+", "", run.get("font", ""))
                    styles[name] = (font, size) if font and name not in styles else None
    if not rows:
        return None
    typical = median(size for size, word in rows for _ in word)
    big = [word for size, word in rows if size >= 1.25 * typical and len(word) >= 3]
    all_letters = Counter("".join(word for _, word in rows))
    prominent = Counter("".join(big)) if len(big) >= 3 else Counter()
    contacts = {pair: tuple(styles[k] for k in pair) for pair in pairs
                if all(styles.get(k) for k in pair)}
    return all_letters, prominent, contacts


@dataclass
class TextBaseline:
    """One reviewed drawing, in memory only. No label strings enter the tool response."""

    package: Path
    inputs: str
    reference: str
    pdf: str
    number: int
    letters: Counter
    prominent: Counter
    contacts: dict

    @classmethod
    def capture(cls, package: Path, review: dict):
        try:
            candidate = review.get("visual_candidate")
            files = review.get("reviewed_files")
            number = review.get("round_index")
            if (review.get("ok") is not True or review.get("verdict") != "NEEDS_REFINEMENT"
                    or type(number) is not int or number < 1 or not isinstance(candidate, dict)
                    or candidate.get("round") != number or not isinstance(files, dict)):
                return None
            pdf = package / _PDF
            if (_digest(pdf, _LIMIT)[0] != files.get(_PDF)
                    or _digest(package / _REF, _LIMIT)[0] != files.get(_REF)
                    or _inputs(package / "example_input") != candidate.get("input_sha256")):
                return None
            profile = _profile(pdf, _contact_pairs(review.get("text_collision_audit")))
            if not profile:
                return None
            letters, prominent, contacts = profile
            # Ignore sparse decoration and pages without a distinct smaller body.
            if sum(prominent.values()) < 12 or sum(letters.values()) < 3 * sum(prominent.values()):
                if len(contacts) < 2:
                    return None
                prominent = Counter()
            return cls(package, candidate["input_sha256"], files[_REF], files[_PDF], number,
                       letters, prominent, contacts)
        except (ImportError, OSError, RuntimeError, ValueError, TypeError, KeyError, OverflowError):
            return None

    def compare(self, package: Path) -> dict:
        """Advisory only. Rewriting a heading or changing its font may be intentional."""
        return self.changes(package, {}).get("prominent_text_change", {})

    def changes(self, package: Path, audit: dict) -> dict:
        """Summarize output measurements, never requested controls or an inferred cause."""
        try:
            pdf = package / _PDF
            if (package != self.package or _digest(pdf, _LIMIT)[0] == self.pdf
                    or _digest(package / _REF, _LIMIT)[0] != self.reference
                    or _inputs(package / "example_input") != self.inputs):
                return {}
            profile = _profile(pdf, _contact_pairs(audit).intersection(self.contacts))
            if not profile:
                return {}
            current, current_prominent, contacts = profile
            result = {}
            unchanged = [pair for pair, styles in contacts.items()
                         if all(a[0] == b[0] and abs(a[1] - b[1]) <= .025
                                for a, b in zip(styles, self.contacts[pair]))]
            if len(unchanged) >= 2:
                sizes = [pt for pair in unchanged for _, pt in contacts[pair]]
                result["repeated_ink_contacts"] = {
                    "review_round": self.number, "same_type_and_size_pairs": len(unchanged),
                    "median_size_pt": round(median(sizes), 2),
                    "note": "Several sampled pairs still touch at the same measured font and size. "
                            "Check clamping, device rounding and spacing on exported proofs. "
                            "For one label per circlize sector, compare circos_label_row on the existing "
                            "track using # @plotxy-include radial-labels. Keep the reference row count."}
            # Compare against all sizes to tolerate refitting, case changes, merged
            # runs and new line breaks. Abstain on broad rewrites or a new text body.
            lost = self.letters - current
            matched = sum((lost & self.prominent).values())
            large = sum(self.prominent.values())
            if (matched < max(12, .65 * large) or matched < .75 * sum(lost.values())
                    or sum((self.prominent & current_prominent).values()) > .45 * large
                    or sum((current - self.letters).values()) > .35 * matched):
                return result
            result["prominent_text_change"] = {
                "review_round": self.number, "prior_large_letters": large,
                "missing_letter_matches": matched,
                "note": "A group of larger text may have disappeared. Check headings, legends and facet "
                        "labels against the reference before another review. A font or encoding change "
                        "can also affect extraction. Do not restore text absent from the reference."}
            return result
        except (ImportError, OSError, RuntimeError, ValueError, TypeError, KeyError, OverflowError):
            return {}
