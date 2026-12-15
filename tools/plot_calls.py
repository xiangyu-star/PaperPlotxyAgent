"""Advisory comparison of drawing calls in inspected code and the default renderer."""
from __future__ import annotations

import ast
from pathlib import Path
import re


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


class PlotCallHistory:
    """Keep call names from bounded, explicitly read same-task repository excerpts only."""

    def __init__(self):
        self._seen = {}

    def inspect(self, work: Path, path: Path, excerpt: str, start: int) -> dict:
        root = work.resolve()
        if not path.is_relative_to(root) or path.suffix.lower() not in (".py", ".r"):
            return {}
        rel = path.relative_to(root)
        if len(rel.parts) < 2 or not re.fullmatch(r"repo(?:-[0-9a-f]{12})?", rel.parts[0]):
            return {}
        calls = _calls(excerpt, path.suffix.lower())
        if not calls.keys() & _ANCHORS:
            return {}
        try:
            stat = path.stat()
        except OSError:
            return {}
        self._seen.pop((path, start), None)
        self._seen[path, start] = (stat.st_mtime_ns, stat.st_size, calls)
        if len(self._seen) > 8:
            self._seen.pop(next(iter(self._seen)))
        target = root.parent / "package" / ("plot.R" if path.suffix.lower() == ".r" else "plot.py")
        return self.check(root, target)

    def _current_sources(self, root, extension):
        for (path, line), (mtime, size, calls) in reversed(self._seen.items()):
            if path.suffix.lower() != extension or not path.is_relative_to(root):
                continue
            try:
                stat = path.stat()
                if path.resolve() != path or (stat.st_mtime_ns, stat.st_size) != (mtime, size):
                    continue
            except (OSError, RuntimeError):
                continue
            yield path, line, calls

    def chord_order_check(self, work: Path) -> dict:
        """Offer a native check only for explicit ordering arguments inspected in this job."""
        root = work.resolve()
        for path, line, calls in self._current_sources(root, ".r"):
            keys = calls.get("chordDiagram", set())
            if not {"link.sort", "link.decreasing"} <= keys:
                continue
            return {"order_check": {
                "inspected": path.relative_to(root).as_posix()[:240], "excerpt_start_line": line,
                "advice": "核实此调用属于目标图。扇区次序、端点占位和叠绘次序可不同。按作者实际排序列和因子水平"
                          "恢复送入绘图函数的长表，勿将来源列顺序或字符排序直接当作端点优先级。"
                          "若每个来源端等宽、各成员内部等宽、不可见自连接只占位且 self.link=2，"
                          "在 _work 的 R 脚本用单行 # @plotxy-include chord-endpoints。"
                          "调用 native_chord_order(四列长表, link.sort, link.decreasing)，保留占位行。"
                          "按结果 links$placement_rank、leading_offsets 核实两端。仅原表行序叠绘时"
                          "使用 input_paint_order。特殊叠绘或不能共用优先级时保留原生布局。"}}
        return {}

    def check(self, work: Path, target: Path) -> dict:
        root = work.resolve()
        if (not self._seen or target.parent != root.parent / "package" or target.name not in ("plot.R", "plot.py")):
            return {}
        try:
            if (target.resolve() != target or not target.is_file() or target.stat().st_nlink != 1
                    or target.stat().st_size > 256_000):
                return {}
            current = _calls(target.read_text(encoding="utf-8-sig"), target.suffix.lower())
        except (OSError, UnicodeError, RuntimeError):
            return {}
        if not current.keys() & _ANCHORS:
            return {}
        for path, line, calls in self._current_sources(root, target.suffix.lower()):
            if result := compare_calls(calls, current):
                return {"plot_call_check": {**result, "inspected": path.relative_to(root).as_posix()[:240],
                                             "excerpt_start_line": line}}
        return {}
