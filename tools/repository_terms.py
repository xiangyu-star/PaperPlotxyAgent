"""Suggest narrow repository searches from names used in visible article text."""
from __future__ import annotations

from collections import Counter
import re
import unicodedata


_LINK = re.compile(r"(?i)(?:https?://|www\.|10\.\d{4,9}/)[^\s<>，。；]+")
_NAME = re.compile(
    r"(?<![A-Za-z0-9_./@-])[A-Za-z]{2,24}(?:-[A-Za-z]{2,24}){0,2}[0-9]{0,2}(?![A-Za-z0-9_/@-])"
)
_NAMED = re.compile(
    r"""(?i)(?:\b(?:named|called|termed|dubbed|introducing|we introduce|we present)\b|命名为|称为|名为)"""
    r"""[\s:("‘“']*$"""
)
_ROLE = (r"(?:\b(?:software|toolkit|package|library|framework|pipeline|algorithm|model|method|tool)\b"
         r"|工具包?|软件|算法|模型|方法|平台|框架)")
_BEFORE = re.compile(_ROLE + r"""[\s:("‘“']*$""", re.I)
_AFTER = re.compile(r"""^[\s)"’”']*""" + _ROLE, re.I)
_PACKAGE = re.compile(r"""(?i)^[\s)"’”']*(?:\b(?:package|toolkit|software|library)\b|工具包|软件)""")
_MIXED = re.compile(r"[a-z][A-Z]|[A-Z]{2,}[a-z]")
_GENERIC = frozenset({
    "github", "gitlab", "pubmed", "javascript", "python", "zenodo", "crossref",
    "figure", "table", "model", "method", "results", "methods", "analysis", "software",
    "single-cell", "high-throughput", "genome-wide", "multi-omics", "real-time",
    "open-source", "cross-validation", "machine-learning", "deep-learning",
})


def repository_queries(text: str) -> list[str]:
    """Return up to two candidate queries. A name alone does not establish authorship."""
    if not isinstance(text, str) or not text:
        return []
    text = unicodedata.normalize("NFKC", text[:2_097_152])
    text = _LINK.sub(" ", text.translate(str.maketrans("‐‑‒–—−", "------")))
    counts = Counter()
    evidence = {}
    for match in _NAME.finditer(text):
        name = match[0]
        key = name.lower()
        if (not 5 <= len(name) <= 40 or name.isupper() or key in _GENERIC
                or key.endswith("seq")):
            continue
        counts[key] += 1
        before = text[max(0, match.start() - 45):match.start()]
        after = text[match.end():match.end() + 24]
        # Generic hyphenated adjectives are common next to "method" or "model".
        # Require a naming statement unless the name itself has distinctive case.
        if _NAMED.search(before) and ("-" in name or not name.islower()):
            evidence[key] = 2
        elif ("-" in name and _PACKAGE.search(after)) or (
                _MIXED.search(name) and (_BEFORE.search(before) or _AFTER.search(after))):
            evidence.setdefault(key, 1)

    repeated = [key for key in evidence if counts[key] >= 2]
    repeated.sort(key=lambda key: (evidence[key], counts[key]), reverse=True)
    return [f"{key} in:name,description,readme" for key in repeated[:2]]
