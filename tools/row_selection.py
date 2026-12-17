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
_CONTAINER = (
    rf"^(?:{_ID}::)?(?:DESeqDataSetFromMatrix|DGEList|as\.matrix)\(\s*"
    rf"(?:(?:countData|counts|x)\s*=\s*)?")
_CONSTRUCT = re.compile(_CONTAINER + rf"({_ID})\s*[,)]")
_ROW_SLICE = rf"({_ID})\s*\[\s*([^,\]]+?)\s*,\s*(?:,\s*drop\s*=\s*FALSE\s*)?\]"
_SUBSET = re.compile("^" + _ROW_SLICE + "$")
_CONSTRUCT_SLICE = re.compile(_CONTAINER + _ROW_SLICE + r"\s*[,)]")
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


def _masked(code, token_pattern):
    def mask(match):
        value = match[0]
        if value.startswith("#"):
            return ""
        if value.startswith(('"', "'", chr(96))):
            return "?" + "\n" * value.count("\n")
        return value

    return token_pattern.sub(mask, code)


def _selection_lines(code, token_pattern, start):
    """Split complete R statements only after masking strings, quoted names and comments."""
    for line, text in enumerate(_masked(code, token_pattern).splitlines(), start):
        if not text.strip():
            continue
        if ";" in text:
            # Don't infer adjacency across a compound expression or nested statement.
            parts = text.split(";")
            if any("{" in part or "}" in part or part.count("(") != part.count(")")
                   or part.count("[") != part.count("]") for part in parts):
                yield line, ""
                continue
        else:
            parts = [text]
        for part in parts:
            if part.strip():
                yield line, part.strip()


def filter_order(code: str, token_pattern, start: int = 1) -> dict:
    """Match a single direct fit and adjacent row subset of the same object.

    Only a short, contiguous chain qualifies. Reject multi-fit scripts,
    multiple applicable filters, non-local masks and ambiguous expressions.
    Return line numbers and operation names, never masks, values or data.
    """
    if not (0 < len(code) <= 512_000 and ("rowSums" in code or "rowMeans" in code)):
        return {}
    lines = list(_selection_lines(code, token_pattern, start))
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
        if not rows[i]:
            continue
        target, rhs = rows[i]
        subset = _SUBSET.fullmatch(rhs)
        if not subset:
            # A direct row slice in the constructor's first argument feeds the
            # very next fit. Other arguments and nested transforms are opaque.
            if (i != at-1 or target != arg or not (subset := _CONSTRUCT_SLICE.match(rhs))
                    or _call_end(rhs, 0) != len(rhs)):
                continue
        obj, expr = subset[1], subset[2]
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


_CONSUMER = re.compile(rf"^(?:{_ID}::)?({_ID})\(\s*({_ID})\s*[,)]")
_PIPE = re.compile(r"(?:%>%|\|>)\s*$")
_DISTINCT = re.compile(rf"(?:^|%>%|\|>)\s*(?:dplyr::)?distinct\(\s*"
                       rf"((?:{_ID}\s*,\s*){{1,7}})\.keep_all\s*=\s*TRUE\s*\)\s*$")
_DEDUPE = re.compile(r"\b(?:distinct|unique|duplicated|anyDuplicated)\s*\(")


def _statements(code, token_pattern, start=1):
    """Yield short top-level assignments, joining wrapped arguments and R pipelines."""
    parts, depth, begin = [], 0, start
    for line, text in enumerate(_masked(code, token_pattern).splitlines(), start):
        text = text.strip()
        if not text:
            continue
        if not parts:
            begin = line
        parts.append(text)
        depth += text.count("(") - text.count(")")
        if len(parts) < 48 and (depth > 0 or _PIPE.search(text)):
            continue
        value = " ".join(parts)
        m = _ASSIGN.fullmatch(value) if depth == 0 and len(value) <= 4096 else None
        yield begin, line, m[1] if m else "", m[2] if m else ""
        parts, depth = [], 0


def distinct_steps(code, token_pattern, start=1):
    """A named table is reduced on explicit keys and passed directly to a named operation."""
    if not (0 < len(code) <= 512_000 and "distinct" in code and ".keep_all" in code):
        return []
    previous = None
    found = []
    for line, last, name, expr in _statements(code, token_pattern, start):
        if previous and name and (call := _CONSUMER.match(expr)) and call[2] == previous["table"]:
            if _call_end(expr, 0) == len(expr) and len(found) < 8:
                found.append({**previous, "consumer": call[1], "consumer_line": line})
        previous = None
        if not name or not (key := _DISTINCT.search(expr)) or re.search(r"\b(?:group_by|rowwise)\s*\(", expr):
            continue
        fields = [k.strip() for k in key[1].rstrip(", ").split(",")]
        if key.start() == 0:
            if not fields or fields.pop(0) != name:
                continue
        if fields and len(set(fields)) == len(fields):
            previous = {"table": name, "keys": fields, "source_lines": [line, last]}
    return found


def unmatched_distinct(code, token_pattern, fact):
    """Advise only on a matching table and consumer. Never infer how an upstream input was prepared."""
    if not (0 < len(code) <= 512_000 and fact["table"] in code and fact["consumer"] in code):
        return None
    defined = reduced = False
    for line, _, name, expr in _statements(code, token_pattern):
        if name == fact["table"]:
            defined = True
            reduced |= bool(_DEDUPE.search(expr))
        if (defined and name and (call := _CONSUMER.match(expr))
                and (call[1], call[2]) == (fact["consumer"], fact["table"])
                and _call_end(expr, 0) == len(expr)):
            return None if reduced else line
    return None
