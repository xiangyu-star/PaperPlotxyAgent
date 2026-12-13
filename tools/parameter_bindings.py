"""Inexpensive checks for silent R list lookups in generated plotting code."""
import re
from pathlib import Path


_QUOTED = re.compile(r'''#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\x60[^\x60]*\x60''')
_DOLLAR = re.compile(r"(?<![\w.$@])([A-Za-z.][\w.]*)\s*\$\s*([A-Za-z.][\w.]*)")
_ASSIGN = re.compile(r"\s*(?:<<-|<-|=(?!=))")


def r_lookup_hints(package: Path, names: set[str]) -> tuple[str, str]:
    """Return an ambiguity error and a separate advisory for unambiguous prefixes.

    R's $ silently returns NULL when two list entries share an abbreviated name.
    Only inspect simple reads on receivers with strong evidence of being the
    settings list. Computed keys and indirect dispatch need runtime tests.
    """
    path = package / "plot.R"
    if len(names) < 5 or path.is_symlink() or not path.is_file():
        return "", ""
    try:
        code = _QUOTED.sub(" ", path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError):
        return "", ""
    reads: dict[str, set[str]] = {}
    writes = set()
    for match in _DOLLAR.finditer(code):
        obj, key = match.groups()
        if code[max(0, match.start()-64):match.start()].rstrip().endswith(("$", "@", "::")):
            continue
        if _ASSIGN.match(code, match.end()):
            writes.add((obj, key))
        else:
            reads.setdefault(obj, set()).add(key)
    ambiguous, unique = [], []
    for obj, keys in reads.items():
        hits = keys & names
        if len(hits) < 5 or len(hits) * 2 <= len(keys):
            continue
        for key in sorted(keys - names):
            if (obj, key) in writes:
                continue
            matches = sorted(name for name in names if name.startswith(key))
            if not matches:
                continue
            target = ambiguous if len(matches) > 1 else unique
            target.append(f"{obj}${key} -> {', '.join(matches[:4])}")
    error = ("Ambiguous R $ lookup in plot.R can silently return NULL: " + "; ".join(ambiguous[:4]) +
             ". Use exact keys, test these overrides separately and rerun defaults.") if ambiguous else ""
    advice = ("Avoid partial matching in plot.R. Use the full contract names: " +
              "; ".join(unique[:4])) if unique else ""
    return error, advice
