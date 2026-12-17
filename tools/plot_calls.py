"""Compare observed source calls with local analysis and drawing code."""
from __future__ import annotations

import ast
from pathlib import Path
import re

from tools.row_selection import distinct_steps, filter_order, unmatched_distinct


# Only compare recognizable plotting APIs. A shared data or utility function
# such as filter(), list() or sum() is never a reason to compare two files.
_FAMILIES = (
    {"chordDiagram", "circos.initialize", "circos.heatmap", "circos.axis", "circos.link",
     "circos.track", "circos.text", "circos.rect", "highlight.sector", "circos.genomicTrack"},
    {"ggplot", "facet_wrap", "facet_grid", "coord_flip", "coord_polar", "coord_fixed", "position_dodge",
     "scale_fill_manual", "scale_colour_manual", "scale_y_log10", "scale_x_log10"} |
    {"geom_" + name for name in ("violin", "boxplot", "point", "line", "col", "bar", "area", "ribbon",
                                 "text", "label", "segment", "errorbar", "tile", "path", "density_ridges")},
    {"Heatmap", "HeatmapAnnotation", "rowAnnotation", "anno_barplot", "anno_points", "anno_block"},
    {"bar", "barh", "scatter", "violinplot", "boxplot", "imshow", "pcolormesh", "errorbar",
     "fill_between", "contourf", "heatmap", "clustermap", "set_xticks", "set_yticks",
     "axhline", "axvline", "set_aspect", "set_xlim", "set_ylim", "set_xscale", "set_yscale"},
)
_KNOWN = set.union(*_FAMILIES)
_ANCHORS = {"chordDiagram", "circos.initialize", "circos.heatmap", "ggplot", "Heatmap",
            "bar", "barh", "scatter", "violinplot", "boxplot", "imshow", "pcolormesh", "errorbar",
            "fill_between", "contourf", "heatmap", "clustermap"}
_R_TOKEN = re.compile(r"""#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[\x60][^\x60]*[\x60]|[A-Za-z.][\w.]*|==|[^\s]""")
_ARG = re.compile(r"[a-zA-Z.][a-zA-Z0-9_.]{0,39}")


def _calls(code: str, language: str) -> dict[str, set[str]]:
    calls: dict[str, set[str]] = {}
    if language == ".py":
        try:
            tree = ast.parse(code)
        except (SyntaxError, ValueError, RecursionError, OverflowError):
            return {}
        for call in ast.walk(tree):
            if isinstance(call, ast.Call):
                name = getattr(call.func, "attr", None) or getattr(call.func, "id", None)
                if name in _KNOWN:
                    calls.setdefault(name, set()).update(k.arg for k in call.keywords if k.arg and _ARG.fullmatch(k.arg))
        return calls

    # An equals in a nested list or callback is not an argument of the outer call.
    frames = []
    prev = before = ""
    for match in _R_TOKEN.finditer(code):
        token = match[0]
        if token.startswith("#"):
            continue
        if token in ("(", "[", "{"):
            name = "circos.track" if prev == "circos.trackPlotRegion" else prev
            frames.append((name if token == "(" and name in _KNOWN else None, set()))
        elif token in (")", "]", "}") and frames:
            name, args = frames.pop()
            if name:
                calls.setdefault(name, set()).update(args)
        elif token == "=" and frames and frames[-1][0] and before in ("(", ",") and _ARG.fullmatch(prev):
            frames[-1][1].add(prev)
        before, prev = prev, token
    return calls


def compare_calls(inspected: dict, current: dict) -> dict:
    """Report omissions for the same plotting family. Do not infer data equivalence."""
    for family in _FAMILIES:
        shared = family.intersection(inspected, current)
        if not shared & _ANCHORS:
            continue
        missing = sorted(family.intersection(inspected).difference(current))[:6]
        args = {name: sorted(inspected[name] - current[name])[:10]
                for name in sorted(shared & _ANCHORS) if inspected[name] - current[name]}
        if not missing and not args:
            continue
        hint = ("核对已读脚本与默认绘图实现。以下调用或具名参数未在当前代码中直接找到。"
                "先确认属于目标面板，再检查等价写法、封装和默认值。仅作提示，勿据此改动观测值。")
        if "chordDiagram" in shared:
            hint += "核对两端权重、不可见占位、扇区分组顺序和逐轨着色，缺失的统计量不得补造。"
        return {"shared": sorted(shared & _ANCHORS)[:5], "check_calls": missing,
                "check_arguments": args, "advice": hint}
    return {}


def _repeated_draws(code: str) -> bool:
    """Recognize a completed reshape inside a repeated, unweighted R sample.

    The caller still has to establish the sampling unit, sign order and null.
    Do not infer them from names or from two calls in unrelated functions.
    """
    if "replicate" not in code or "pivot_wider" not in code:
        return False
    tokens = [t[0] if t[0][0] not in "\"'`" else "?" for t in _R_TOKEN.finditer(code)
              if not t[0].startswith("#")]
    depth = 0
    start = None
    for i, token in enumerate(tokens):
        if token == "(":
            depth += 1
            if start is None and i and tokens[i-1] == "replicate":
                start = i, depth
        elif token == ")":
            if start and depth == start[1]:
                body = " ".join(tokens[start[0]+1:i])
                if ("pivot_wider (" in body and "group_by (" in body
                        and len(re.findall(r"\bsample(?:\.int)? \(", body)) >= 2
                        and not re.search(r"\b(?:prob =|replace = (?!FALSE\b))", body)):
                    return True
                start = None
            depth -= 1
    return False


def _encounter_levels(code: str) -> bool:
    """Detect an explicit factor in encounter order, ignoring R strings and comments."""
    tokens = " ".join(m[0] if m[0][0] not in "\"'\x60" else "?" for m in _R_TOKEN.finditer(code)
                      if not m[0].startswith("#"))
    return bool(re.search(r"\bfactor \( ([A-Za-z.][\w.]*) , (?:levels = )?unique \( \1 \) [),]", tokens))


def _has_filtered_membership(code: str) -> bool:
    """Recognize a candidate list with a further exclusion in a single R if condition.

    Tokenize, ignore comments and treat strings as opaque. Only record the
    presence of a guard, never a name, any pattern, or a proposed class.
    """
    tokens = [t[0] for t in _R_TOKEN.finditer(code) if not t[0].startswith("#")]
    for j, token in enumerate(tokens):
        if token != "if" or tokens[j+1:j+2] != ["("]:
            continue
        depth = 1
        for i in range(j + 2, min(j + 100, len(tokens))):
            depth += (tokens[i] == "(") - (tokens[i] == ")")
            if depth == 0:
                parts = tokens[j+2:i]
                if ("&" in parts and "!" in parts and any(
                        parts[k:k+3] == ["%", "in", "%"] for k in range(len(parts)-2))
                        and any(parts[k:k+3] in (["!", "str_detect", "("], ["!", "grepl", "("],
                                                  ["!", "any", "("]) for k in range(len(parts)-2))):
                    return True
                break
    return False


def _paired_exclusions(code: str) -> bool:
    """Recognize opposing exclusions on the same candidate and direction field.

    This is a syntactic observation from inspected R code, not a claim that a
    specific branch ran. Only pass the boolean on, never a name or string.
    """
    terms = []
    for match in _R_TOKEN.finditer(code):
        token = match[0]
        if token.startswith("#"):
            continue
        if token[0] in ("'", '"'):
            value = token[1:-1]
            token = ":" + value if value in ("up", "down", "positive", "negative") else "?"
        elif token.startswith(chr(96)):
            token = "?"
        terms.append(token)
    expression = " ".join(terms)
    # Accept a narrow, paired if / else if / else chain only. A second
    # condition, negated list membership, unmatched guards or two unrelated
    # branches do not provide this evidence.
    guard = re.compile(
        r"\bif \( ([\w.]+) % in % ([\w.]+) & ! str_detect \( ([\w.]+) , :(\w+) \) \) "
        r"\{ ([^{}]{1,350}) \} else if \( \1 % in % \2 & ! str_detect \( \3 , :(\w+) \) \) "
        r"\{ ([^{}]{1,350}) \} else \{ ([^{}]{1,350}) \} (?:circlize : : )?circos\.text \( ([^{}]{1,450}?) \)(?: \}|$)")
    for m in guard.finditer(expression):
        if {m[4], m[6]} not in ({"up", "down"}, {"positive", "negative"}):
            continue
        var = re.search(r"\bcol = ([\w.]+)(?: ,|$)", m[9])
        if not var or not re.search(r"(?:^| )" + re.escape(m[1]) + r" ,", m[9]):
            continue
        assign = r"(?:^|; )" + re.escape(var[1]) + r" (?:=|< -) "
        if all(re.search(assign, m[k]) for k in (5, 7, 8)):
            return True
    return False


def _sign_magnitude_sort(code: str, start: int):
    """Locate a signed sort with an explicit tie key; retain only its line."""
    if not all(t in code for t in ("arrange", "sign", "abs", "desc")):
        return None
    tokens = [(m[0], m.start()) for m in _R_TOKEN.finditer(code) if not m[0].startswith("#")]
    words = [v for v, _ in tokens]
    result = None
    for i, word in enumerate(words):
        if word != "arrange" or i + 16 >= len(words):
            continue
        key, tie = words[i+4], words[i+15]
        if (key != tie and _ARG.fullmatch(key) and _ARG.fullmatch(tie)
                and words[i+1:i+17] == ["(", "sign", "(", key, ")", ",", "desc", "(", "abs",
                                          "(", key, ")", ")", ",", tie, ")"]):
            result = start + code.count("\n", 0, tokens[i][1])
    return result


def _bound_row_sort(code: str, start: int):
    """Recognize explicit sorting of an id column from a named-list row bind.

    A visual track sequence need not be the row sequence at paint time.
    Keep only line numbers. A factor conversion, unnamed list, different
    source object or subsequent reordering still needs the caller's check.
    """
    if "rbindlist" not in code or "arrange" not in code:
        return None
    tokens = [(m[0], m.start()) for m in _R_TOKEN.finditer(code) if not m[0].startswith("#")]
    words = [t for t, _ in tokens]
    for i, word in enumerate(words):
        if word != "rbindlist" or words[i+1:i+2] != ["("]:
            continue
        end = min(i+110, len(words))
        for j in range(i+2, end-2):
            if words[j] == ")":
                break
            if words[j:j+2] != ["idcol", "="]:
                continue
            name = words[j+2]
            if not re.fullmatch(r"""["'][A-Za-z.][A-Za-z0-9_.]{0,39}["']""", name):
                break
            field = name[1:-1]
            depth = 1
            k = j + 3
            while k < end:
                if depth:
                    if words[k] in (";", "{", "}", "<") or words[k:k+2] == [field, "="]:
                        break
                    depth += (words[k] == "(") - (words[k] == ")")
                    k += 1
                    continue
                # An unrelated expression on the next line must not supply the sort.
                if words[k:k+3] == ["%", ">", "%"]:
                    k += 3
                elif words[k:k+2] == ["|", ">"]:
                    k += 2
                else:
                    break
                if words[k:k+3] == ["dplyr", ":", ":"]:
                    k += 3
                if k + 3 >= end or words[k+1] != "(":
                    break
                if words[k] == "arrange":
                    if words[k+2] == field and words[k+3] in (",", ")"):
                        return start + code.count("\n", 0, tokens[k][1])
                    break
                if words[k] not in {"mutate", "filter", "select"}:
                    break
                depth = 1
                k += 2
            break
    return None


def _factor_pivot_sort(code: str, start: int):
    """Find a stable factor sort before widening. Never infer the factor levels."""
    if not all(name in code for name in ("factor", "arrange", "pivot_wider")):
        return None
    tokens = [(m[0], m.start()) for m in _R_TOKEN.finditer(code) if not m[0].startswith("#")]
    words = [t for t, _ in tokens]

    def pipe(k):
        if words[k:k+3] == ["%", ">", "%"]:
            k += 3
        elif words[k:k+2] == ["|", ">"]:
            k += 2
        else:
            return -1
        return k + 3 if words[k:k+3] in (["dplyr", ":", ":"], ["tidyr", ":", ":"]) else k

    for i, word in enumerate(words):
        if word != "mutate" or i + 10 >= len(words):
            continue
        field = words[i+2]
        if (not _ARG.fullmatch(field) or words[i+1:i+8] != ["(", field, "=", "factor", "(", field, ","]
                or not _ARG.fullmatch(words[i+8]) or words[i+9:i+11] != [")", ")"]):
            continue
        j = pipe(i+11)
        if j < 0 or words[j:j+4] != ["arrange", "(", field, ")"]:
            continue
        k, end = pipe(j+4), min(j+170, len(words))
        while 0 <= k < end - 1 and words[k+1] == "(":
            if words[k] == "pivot_wider":
                return start + code.count("\n", 0, tokens[j][1])
            if words[k] not in {"mutate", "select", "separate", "filter"}:
                break
            k, depth = k + 2, 1
            while depth and k < end:
                depth += (words[k] == "(") - (words[k] == ")")
                k += 1
            k = pipe(k)
    return None


class PlotCallHistory:
    """Keep call names from bounded, explicitly read same-task repository excerpts only."""

    def __init__(self):
        self._seen = {}
        self._methods = {}
        self._distinct = {}
        self._sampling = {}
        self._row_sorts = {}
        self._pivot_sorts = {}
        self._sign_guards = {}
        self._sign_sorts = {}

    def inspect(self, work: Path, path: Path, excerpt: str, start: int) -> dict:
        root = work.resolve()
        if not path.is_relative_to(root) or path.suffix.lower() not in (".py", ".r"):
            return {}
        rel = path.relative_to(root)
        if len(rel.parts) < 2 or not re.fullmatch(r"repo(?:-[0-9a-f]{12})?", rel.parts[0]):
            return {}
        calls = _calls(excerpt, path.suffix.lower())
        try:
            stat = path.stat()
            if stat.st_nlink != 1 or path.resolve() != path:
                return {}
        except OSError:
            return {}
        self._sign_guards.pop((path, start), None)
        self._sign_sorts.pop((path, start), None)
        if path.suffix.lower() == ".r" and (line := _sign_magnitude_sort(excerpt, start)):
            self._sign_sorts[path, start] = (stat.st_mtime_ns, stat.st_size, line)
            if len(self._sign_sorts) > 8:
                self._sign_sorts.pop(next(iter(self._sign_sorts)))
        if (path.suffix.lower() == ".r" and "circos.text" in calls and "str_detect" in excerpt
                and _paired_exclusions(excerpt)):
            self._sign_guards[path, start] = (stat.st_mtime_ns, stat.st_size, True)
            if len(self._sign_guards) > 8:
                self._sign_guards.pop(next(iter(self._sign_guards)))
        if path.suffix.lower() == ".r" and (line := _bound_row_sort(excerpt, start)):
            self._row_sorts[path, line] = (stat.st_mtime_ns, stat.st_size, True)
            if len(self._row_sorts) > 8:
                self._row_sorts.pop(next(iter(self._row_sorts)))
        if path.suffix.lower() == ".r" and (line := _factor_pivot_sort(excerpt, start)):
            self._pivot_sorts[path, line] = (stat.st_mtime_ns, stat.st_size, True)
            if len(self._pivot_sorts) > 8:
                self._pivot_sorts.pop(next(iter(self._pivot_sorts)))
        if path.suffix.lower() == ".r" and (order := filter_order(excerpt, _R_TOKEN, start)):
            self._methods[path, order["method_line"]] = (stat.st_mtime_ns, stat.st_size, order)
            if len(self._methods) > 8:
                self._methods.pop(next(iter(self._methods)))
        if path.suffix.lower() == ".r":
            for fact in distinct_steps(excerpt, _R_TOKEN, start):
                self._distinct[path, fact["consumer_line"]] = (stat.st_mtime_ns, stat.st_size, fact)
                if len(self._distinct) > 8:
                    self._distinct.pop(next(iter(self._distinct)))
        hint = {}
        if path.suffix.lower() == ".r" and "replicate" in excerpt:
            stamp = (stat.st_mtime_ns, stat.st_size)
            if self._sampling.get(path) != stamp and _repeated_draws(excerpt):
                self._sampling[path] = stamp
                if len(self._sampling) > 8:
                    self._sampling.pop(next(iter(self._sampling)))
                hint["sampling_review"] = (
                    "已读循环每次抽样都分组并转宽表。大量重复前先用少量轮次计时，保存拟合后的完整总体。"
                    "若为有方向集合的无放回抽样，同名项按出现序号对应，可在 _work 的 R 脚本独立一行写 "
                    "# @plotxy-include signed-draws。signed_draw_counts(pools, sizes, patterns, draws, sampling) "
                    "接收有序具名字符向量列表、以来源为行的 positive/negative 抽样数矩阵、来源列同序的 "
                    "1/-1/0 组合矩阵、轮数和 separate 或 disjoint。返回轮次×组合计数。"
                    "先确认方法适用，固定相同种子，与原循环逐次比较。另核对尾部和分母，勿改总体或减少正式轮数。")
        if not calls.keys() & _ANCHORS:
            return hint
        self._seen.pop((path, start), None)
        guarded = (path.suffix.lower() == ".r" and {"chordDiagram", "circos.text"} <= calls.keys()
                   and _has_filtered_membership(excerpt))
        grouped = ({"order", "group"} <= calls.get("chordDiagram", set()) and _encounter_levels(excerpt))
        self._seen[path, start] = (stat.st_mtime_ns, stat.st_size, calls, guarded, grouped)
        if len(self._seen) > 8:
            self._seen.pop(next(iter(self._seen)))
        target = root.parent / "package" / ("plot.R" if path.suffix.lower() == ".r" else "plot.py")
        return {**hint, **self.check(root, target)}

    @staticmethod
    def _live(records, root, extension):
        for (path, line), (mtime, size, calls, *_) in reversed(records.items()):
            if path.suffix.lower() != extension or not path.is_relative_to(root):
                continue
            try:
                stat = path.stat()
                if stat.st_nlink != 1 or path.resolve() != path or (stat.st_mtime_ns, stat.st_size) != (mtime, size):
                    continue
            except (OSError, RuntimeError):
                continue
            yield path, line, calls

    def _current_sources(self, root, extension):
        return self._live(self._seen, root, extension)

    def paired_exclusions(self, work: Path) -> bool:
        """A live excerpt has two direction-conditioned colour branches."""
        return any(self._live(self._sign_guards, work.resolve(), ".r"))

    def method_order(self, work: Path, target: Path, source: str) -> dict:
        """Compare preparation steps only for source operations observed in this job."""
        if not (self._methods or self._distinct) or target.suffix.lower() != ".r":
            return {}
        root = work.resolve()
        if root.name != "_work" or not target.is_relative_to(root) or target.resolve() != target:
            return {}
        rel = target.relative_to(root)
        if rel.parts[0].startswith("repo") or rel.parts[0] in {"visual_audit", "membership_trial"}:
            return {}
        checks = self._fit_order(root, source) if self._methods else {}
        live = list(self._live(self._distinct, root, ".r"))
        for path, _, fact in live:
            if sum((other["table"], other["consumer"]) == (fact["table"], fact["consumer"])
                   for _, _, other in live) > 1:
                continue
            if line := unmatched_distinct(source, _R_TOKEN, fact):
                checks["row_key_check"] = dict(
                    inspected=path.relative_to(root).as_posix()[:240], observed=fact, current_line=line,
                    advice="已读源码先按所列字段去重并保留首行，再把该表传给同名函数。"
                           "当前脚本未识别到这一步。核实上游是否已做等价处理，比较去重前后的行数和抽样背景。"
                           "若确实遗漏，按源码顺序重算下游结果。不要把相同的去重规则套到其他表。")
                break
        return checks

    def _fit_order(self, root, source):
        current = filter_order(source, _R_TOKEN)
        if not current:
            return {}
        matched = [(p, fact) for p, _, fact in self._live(self._methods, root, ".r")
                   if fact["method"] == current["method"] and fact["summary"] == current["summary"]]
        if len(matched) != 1 or matched[0][1]["filter_order"] == current["filter_order"]:
            return {}
        path, prior = matched[0]
        return {"calculation_order_check": {
            "inspected": path.relative_to(root).as_posix()[:240], "observed": prior, "current": current,
            "advice": "已读源码与当前脚本的行筛选先后顺序不同。先确认两段代码是否对应同一分析，"
                      "再核对输入范围和实际执行顺序。即使输入相同，处理次序也可能改变结果。"
                      "若需修正，重新计算下游结果，不按论文图形调整筛选数量。"}}

    def row_sort_check(self, work: Path, levels, block_order) -> dict:
        """Offer a local check only for a conflicting order and a matching inspected script."""
        if (not isinstance(levels, list) or not isinstance(block_order, list)
                or len(levels) < 2 or len(block_order) != len(levels)
                or not all(isinstance(v, str) and v.isascii() for v in levels)
                or not all(type(v) is int for v in block_order)
                or sorted(block_order) != list(range(len(levels)))):
            return {}
        lex = sorted(block_order, key=levels.__getitem__)
        if block_order == lex:
            return {}
        root = work.resolve()
        charts = {p for p, _, calls in self._current_sources(root, ".r")
                  if {"link.sort", "link.decreasing"} <= calls.get("chordDiagram", set())}
        candidates = [(path, line) for path, line, _ in self._live(self._row_sorts, root, ".r") if path in charts]
        if len(candidates) != 1:
            return {}
        path, line = candidates[0]
        return {"input_order_review": {
            "inspected": path.relative_to(root).as_posix()[:240], "arrange_line": line,
            **self._tie_evidence(root, path),
            "supplied_source_blocks_1based": [i+1 for i in block_order],
            "character_sort_1based": [i+1 for i in lex],
            "advice": "本次传入的可见边按来源分块，次序与这些名称的字符升序不同。"
                      "已读绘图脚本先合并行，再按来源标识排序。用原始列表名和实际列类型核实该步骤是否生成绘图输入。"
                      "具名列表的 idcol 可能是字符列，轨道因子顺序不一定是叠绘行序。"
                      "若不同，按原脚本稳定排序可见边，再调用 native_order。不要更改轨道位置、方向、统计量或行内并列次序。"}}

    def _tie_evidence(self, root, path):
        lines = [line for p, line, _ in self._live(self._pivot_sorts, root, ".r") if p == path]
        if len(lines) != 1:
            return {}
        return {"factor_sort_before_pivot_line": lines[0],
                "tie_check": "另有先按因子稳定排序再转宽表的步骤。核实它是否决定同组成员的初次出现顺序。"
                             "若因子水平依次为正向各来源和负向各来源，用 item_ties=direction_then_source。"
                             "该顺序不等于原始长表的叠绘顺序，先核实实际水平，不能只看轨道。"}

    def chord_order_check(self, work: Path) -> dict:
        """Offer a native check only for explicit ordering arguments inspected in this job."""
        root = work.resolve()
        for path, line, calls in self._current_sources(root, ".r"):
            keys = calls.get("chordDiagram", set())
            if not {"link.sort", "link.decreasing"} <= keys:
                continue
            return {"order_check": {
                "inspected": path.relative_to(root).as_posix()[:240], "excerpt_start_line": line,
                **self._tie_evidence(root, path),
                "advice": "核实此调用属于目标图。若按输入行序叠绘，来源端等宽、各成员内等分且无自连接或仅用 "
                          "self.link=2 两端等宽占位，准备好两张输入表后，先单独调用 "
                          "configure_membership_chords(native_order=...)。传入按作者实际列类型、因子水平和"
                          "稳定排序复原的可见边长表，保留传给绘图库的行序。另核对组内成员并列顺序。"
                          "仅为试排时加 trial_only=true。手工核验可在 _work 的 R 脚本用单行 "
                          "# @plotxy-include chord-endpoints，再调用 native_chord_order。"
                          "特殊叠绘或不能共用优先级时保留原生布局。"}}
        return {}

    def signed_mapping_advice(self, work: Path, facts: dict) -> dict:
        """Flag a possible rule mismatch, never infer the author's data or recolour a label."""
        root = work.resolve()
        charts = {p for p, _, calls in self._current_sources(root, ".r")
                  if "chordDiagram" in calls}
        if len(charts) != 1:
            return {}
        path, = charts
        source = path.relative_to(root).as_posix()[:240]
        coverage = facts.get("membership_coverage", {})
        result = {}
        styles = coverage.get("signed_label_styles", {})
        guarded = any(p == path for p, _, _ in self._live(self._sign_guards, root, ".r"))
        if guarded and styles.get("has_candidate_field"):
            classes = styles.get("classes", [])
            omitted = sum(v["count"] for v in classes if v["signs"] in ("positive", "negative")
                          and v["candidate"] and not v["emphasis"])
            extra = sum(v["count"] for v in classes if v["emphasis"]
                        and (not v["candidate"] or v["signs"] == "mixed"))
            if omitted or extra:
                result["conditional_style_review"] = {
                    "inspected": source, "uniform_candidates_unmarked": omitted,
                    "mixed_or_non_candidates_marked": extra,
                    "advice": "已读脚本有两支着色条件，分别检查同一名单并排除一个方向。"
                              "核实名单的最终实参和这两支是否作用于本图，再逐行比较有效标记与实际字色。"
                              "候选名单、特定来源的交集和全部非空方向一致是不同条件。"
                              "不要按名称补色或改动统计量。"}
        levels = coverage.get("pdf_cell_allocation", {}).get("clockwise_net_levels", [])
        lines = [line for p, _, line in self._live(self._sign_sorts, root, ".r") if p == path]
        if (lines and coverage.get("directions_cross_checked") and 4 <= len(levels) <= 25
                and all(type(k) is int for k in levels) and len(set(levels)) == len(levels)):
            pos = [v for v in levels if v > 0]
            neg = [-v for v in levels if v < 0]
            if (min(len(pos), len(neg)) >= 2
                    and (pos == sorted(pos) and neg == sorted(neg, reverse=True)
                         or neg == sorted(neg) and pos == sorted(pos, reverse=True))):
                result["signed_group_order_review"] = {
                    "inspected": source, "arrange_line": max(lines), "clockwise_net_levels": levels,
                    "advice": "已读排序先分符号，两侧均按绝对值降序，再用独立字段处理并列。"
                              "图上两侧的绝对值沿顺时针一增一减。核实排序字段是否为成员方向净和，"
                              "以及分区后是否有意反转一侧。另按源码核实并列键如何由水平和缺失值组成，"
                              "不要默认用组合文本的字典序。保留实际数据与组内稳定次序。"}
        return result

    def emphasis_advice(self, work: Path, facts: dict) -> dict:
        """Compare candidate versus effective emphasis without imposing a sign rule."""
        styles = facts.get("membership_coverage", {}).get("pdf_label_styles", {})
        mixed = styles.get("checked_by_class", {}).get("mixed")
        if type(mixed) is not int or mixed <= 0:
            return {}
        root = work.resolve()
        for path, line, _ in self._current_sources(root, ".r"):
            if self._seen[path, line][3]:
                return {"emphasis_review": {
                    "inspected": path.relative_to(root).as_posix()[:240], "excerpt_start_line": line,
                    "mixed_sign_emphasis": mixed,
                    "advice": "已读代码中有候选名单与额外排除条件。核实它们是否控制本图的标签样式。"
                              "请逐行核对最终生效的强调标记、字形和颜色。输入中有正负方向并存的强调项，"
                              "这可能符合作者规则。仅凭名单、方向和或渲染颜色无法判断，不改动方向与统计。"}}
        return {}

    def endpoint_advice(self, work: Path, facts: dict) -> dict:
        """A default allocation is not evidence of an author's sorting convention."""
        ends = facts.get("membership_coverage", {}).get("endpoint_allocation", {})
        if (not ends.get("declared_layout") or "source_arcs_in_supplied_order" in ends
                or not ends.get("source_arcs_with_links") or not ends.get("item_slots")):
            return {}
        seen = self.chord_order_check(work).get("order_check")
        if not seen:
            return {}
        room = ends.get("unlinked_space", {})
        return {"endpoint_order_review": {
            "inspected": seen["inspected"], "priority_supplied": False,
            "unlinked_space": room,
            "advice": "当前表未提供两端的原生排序。输出与自己的连线表一致，不能证明符合已读的排序调用。"
                      "若适用，按作者最终的可见边行序用 configure_membership_chords(native_order=...) 核对"
                      "占位、并列顺序和叠绘，再重绘。保留观测及检验结果。"}}

    def check(self, work: Path, target: Path) -> dict:
        root = work.resolve()
        if (not self._seen or target.parent != root.parent / "package" or target.name not in ("plot.R", "plot.py")):
            return {}
        try:
            if (target.resolve() != target or not target.is_file() or target.stat().st_nlink != 1
                    or target.stat().st_size > 256_000):
                return {}
            code = target.read_text(encoding="utf-8-sig")
            current = _calls(code, target.suffix.lower())
        except (OSError, UnicodeError, RuntimeError):
            return {}
        if not current.keys() & _ANCHORS:
            return {}
        check = {}
        grouped = {"order", "group"} <= current.get("chordDiagram", set()) and not _encounter_levels(code)
        for path, line, calls in self._current_sources(root, target.suffix.lower()):
            source = {"inspected": path.relative_to(root).as_posix()[:240], "excerpt_start_line": line}
            if grouped and self._seen[path, line][4] and "sector_order_check" not in check:
                check["sector_order_check"] = {
                    **source,
                    "advice": "已读片段中有按首次出现顺序设定水平的因子。本稿也传入了 group 和 order。"
                              "先确认因子用于哪个分组。字符型分组可能使绘图库再次排序。"
                              "在 chordDiagram 之后、circos.clear 之前，用 get.all.sector.index() 对照"
                              "实际扇区与预期顺序，核对分组类型、水平和名称。不要靠旋转画布掩盖重排。"}
            if "plot_call_check" not in check and (result := compare_calls(calls, current)):
                check["plot_call_check"] = {**result, **source}
        return check
