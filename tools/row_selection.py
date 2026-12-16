"""Conservative order evidence for explicitly read R code. Never evaluate a source."""
from __future__ import annotations

import re


_ID = r"[A-Za-z.][\w.]{0,79}"
_ASSIGN = re.compile(rf"^({_ID})\s*(?:<-|=(?!=))\s*(.+)$")
# Only operations for which a row subset can affect estimates on other rows.
_OPERATION = re.compile(
    rf"^(?:{_ID}::)?(scale|normalizeBetweenArrays|normalizeQuantiles|"
    rf"calcNormFactors|estimateSizeFactors|DESeq|vst)\(\s*(?:{_ID}\s*=\s*)?")
_ARG = re.compile(rf"({_ID})\s*[,)]")
_CONSTRUCT = re.compile(
    rf"^(?:{_ID}::)?(?:DESeqDataSetFromMatrix|DGEList|as\.matrix)\(\s*"
    rf"(?:(?:countData|counts|x)\s*=\s*)?({_ID})\s*[,)]")
_SUBSET = re.compile(rf"^({_ID})\s*\[\s*([^,\]]+?)\s*,\s*(?:,\s*drop\s*=\s*FALSE\s*)?\]$")
_PREDICATE = re.compile(
    rf"^(rowSums|rowMeans)\(\s*(?:({_ID})|counts\(\s*({_ID})\s*\))\s*\)"
    rf"\s*(?:>=?|<=?|!=|==)\s*(?:{_ID}|\d+(?:\.\d+)?L?)$")


def _call_end(expr: str, pos: int) -> int:
    """Return the end of a single call after literals and comments were masked."""
    stack = []
    for i in range(expr.find("(", pos), len(expr)):
        ch = expr[i]
        if ch in "([":
            stack.append(")" if ch == "(" else "]")
        elif ch in ")]":
            if not stack or stack.pop() != ch:
                return -1
            if not stack:
                return i + 1
        elif ch in ";{}":
            return -1
    return -1


def _input(expr: str, start: int) -> str | None:
    """Recognize a direct first argument or one transparent container around it."""
    if _call_end(expr, 0) != len(expr):
        return None
    if arg := _ARG.match(expr, start):
        return arg[1]
    if wrapper := _CONSTRUCT.match(expr[start:]):
        end = _call_end(expr, start)
        if end > start and expr[end:].lstrip().startswith((",", ")")):
            return wrapper[1]
    return None


def filter_order(code: str, token_pattern, start: int = 1) -> dict:
    """Match a single direct fit and adjacent row subset of the same object.

    Only a short, contiguous chain qualifies. Reject multi-fit scripts,
    multiple applicable filters, non-local masks and ambiguous expressions.
    Return line numbers and operation names, never masks, values or data.
    """
    if not (0 < len(code) <= 512_000 and ("rowSums" in code or "rowMeans" in code)):
        return {}
    def mask(match):
        value = match[0]
        if value.startswith("#"):
            return ""
        if value.startswith(('"', "'", chr(96))):
            return "?" + "\n" * value.count("\n")
        return value

    stripped = token_pattern.sub(mask, code)
    lines = [(i, v.strip()) for i, v in enumerate(stripped.splitlines(), start) if v.strip()]
    operations, rows = [], []
    for i, (line, value) in enumerate(lines):
        match = _ASSIGN.fullmatch(value)
        if not match:
            rows.append(None)
            continue
        lhs, rhs = match.groups()
        rows.append((lhs, rhs))
        if op := _OPERATION.match(rhs):
            if not (arg := _input(rhs, op.end())):
                return {}
            operations.append((i, lhs, op[1], arg))
            if len(operations) > 1:
                return {}
    if not operations:
        return {}
    at, output, method, arg = operations[0]
    evidence = []
    for i in range(max(0, at-2), min(len(rows), at+3)):
        if not rows[i] or not (subset := _SUBSET.fullmatch(rows[i][1])):
            continue
        target, obj, expr = rows[i][0], subset[1], subset[2]
        first = i
        if i and rows[i-1] and expr == rows[i-1][0]:
            first -= 1
            expr = rows[first][1]
        predicate = _PREDICATE.fullmatch(expr)
        if not predicate or (predicate[2] or predicate[3]) != obj:
            continue
        if i < at:
            feeds_fit = i == at-1 and target == arg
            if i == at-2 and rows[i+1] and rows[i+1][0] == arg:
                wrapper = _CONSTRUCT.match(rows[i+1][1])
                feeds_fit = bool(wrapper and wrapper[1] == target
                                 and _call_end(rows[i+1][1], 0) == len(rows[i+1][1]))
            if not feeds_fit:
                continue
        elif first != at+1 or obj != output:
            continue
        evidence.append({"method": method, "summary": predicate[1], "method_line": lines[at][0],
                         "filter_line": lines[i][0], "filter_order": "before" if i < at else "after"})
    return evidence[0] if len(evidence) == 1 else {}
