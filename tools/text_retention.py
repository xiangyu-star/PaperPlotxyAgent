"""Spot the loss of a prominent text layer without comparing individual data labels."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import math
from pathlib import Path
from statistics import median
import unicodedata

from tools.visual_candidates import _digest, _inputs

_PDF = "example_output/preview.pdf"
_REF = "figure_ref/original_figure.png"
_LIMIT = 64 << 20


def _profile(pdf: Path):
    """Count visible alphabetic characters, independent of wrapping and font runs."""
    import pymupdf

    rows, total = [], 0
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
    if not rows:
        return None
    typical = median(size for size, word in rows for _ in word)
    big = [word for size, word in rows if size >= 1.25 * typical and len(word) >= 3]
    all_letters = Counter("".join(word for _, word in rows))
    prominent = Counter("".join(big)) if len(big) >= 3 else Counter()
    return all_letters, prominent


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
            profile = _profile(pdf)
            if not profile:
                return None
            letters, prominent = profile
            # Ignore sparse decoration and pages without a distinct smaller body.
            if sum(prominent.values()) < 12 or sum(letters.values()) < 3 * sum(prominent.values()):
                return None
            return cls(package, candidate["input_sha256"], files[_REF], files[_PDF], number,
                       letters, prominent)
        except (ImportError, OSError, RuntimeError, ValueError, TypeError, KeyError, OverflowError):
            return None

    def compare(self, package: Path) -> dict:
        """Advisory only. Rewriting a heading or changing its font may be intentional."""
        try:
            pdf = package / _PDF
            if (package != self.package or _digest(pdf, _LIMIT)[0] == self.pdf
                    or _digest(package / _REF, _LIMIT)[0] != self.reference
                    or _inputs(package / "example_input") != self.inputs):
                return {}
            profile = _profile(pdf)
            if not profile:
                return {}
            current, current_prominent = profile
            # Compare against all sizes to tolerate refitting, case changes, merged
            # runs and new line breaks. Abstain on broad rewrites or a new text body.
            lost = self.letters - current
            matched = sum((lost & self.prominent).values())
            large = sum(self.prominent.values())
            if (matched < max(12, .65 * large) or matched < .75 * sum(lost.values())
                    or sum((self.prominent & current_prominent).values()) > .45 * large
                    or sum((current - self.letters).values()) > .35 * matched):
                return {}
            return {"review_round": self.number, "prior_large_letters": large,
                    "missing_letter_matches": matched,
                    "note": "A group of larger text may have disappeared. Check headings, legends and facet "
                            "labels against the reference before another review. A font or encoding change "
                            "can also affect extraction. Do not restore text absent from the reference."}
        except (ImportError, OSError, RuntimeError, ValueError, TypeError, KeyError, OverflowError):
            return {}
