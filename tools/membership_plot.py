"""Reusable compact R backend for two-sided membership chords.

The caller supplies the source keys, directional labels and palettes. This
module never selects observations, computes significance or reads a paper.
"""
from __future__ import annotations

from difflib import get_close_matches
import json
import math
from pathlib import Path
import re
import tempfile


_OUTPUTS = ["example_output/preview." + suffix for suffix in
            ("pdf", "png", "items.tsv", "sources.tsv", "links.tsv")]
_FIELDS = ("source_keys", "positive_titles", "negative_titles", "positive_colors", "negative_colors")
_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,31}$")
_COLOR = re.compile(r"^#[A-Fa-f0-9]{6}$")

# Keep stable configuration identifiers separate from headings in the two manuals.
_GROUP_TITLES = {
    "canvas": ("画布与图形位置", "Canvas and Placement"),
    "sources": ("来源扇区与配色", "Source Sectors and Colors"),
    "links": ("弦带样式与叠放顺序", "Ribbon Style and Drawing Order"),
    "item_grid": ("成员分格", "Member Cells"),
    "tracks": ("分组轨道", "Group Tracks"),
    "item_labels": ("成员名称与强调样式", "Member Labels and Emphasis"),
    "pattern_marks": ("组合标记", "Group Annotations"),
    "source_titles": ("来源标题", "Source Headings"),
    "axis": ("计数轴与刻度线", "Count Axes and Tick Marks"),
    "tick_labels": ("刻度文字", "Tick Labels"),
}


def schema():
    fields = {
        "source_keys": "Short unique column keys in track order, starting with a letter.",
        "positive_titles": "First bank labels. Plain text or Prefix {italic term}^superscript.",
        "negative_titles": "Opposite bank labels in the SAME source order. Verify each subject identifier, including superscripts, separately from the direction.",
        "positive_colors": "First bank hex colors (#RRGGBB) in source order.",
        "negative_colors": "Opposite bank hex colors in source order.",
    }
    return {"type": "object", "properties": {
        **{key: {"type": "array", "minItems": 2, "maxItems": 12, "description": label,
                 "items": {"type": "string"}} for key, label in fields.items()},
        "endpoint_examples": {
            "description": "For a shared scale, evaluate the original per-edge formula at the observed "
                           "degrees. Supply one example per distinct degree. Widths are per edge, before "
                           "spacing or display opacity. The renderer will compute the total item_weight.",
            "type": "array", "minItems": 1, "maxItems": 12,
            "items": {"type": "object", "properties": {
                "degree": {"type": "integer", "minimum": 1, "maximum": 12},
                "source_width": {"type": "number", "exclusiveMinimum": 0},
                "item_width": {"type": "number", "exclusiveMinimum": 0}},
                "required": ["degree", "source_width", "item_width"], "additionalProperties": False}},
        "bearing_anchor": {"type": "string", "enum": ["center", "start"],
                           "description": "Bearing denotes the first bank center (default) or its leading edge. "
                                          "Convert mathematical degrees to clockwise from north first."},
        "defaults": {"type": "object", "description": "Optional named overrides such as bearing, group_gap, "
                     "source_gap, link_opacity (1 minus transparency), major_step and item_layout (aligned_fit "
                     "for one rim). Sizes in pt: item_pt, accent_pt, mark_pt, title_pt, tick_pt. Omit author "
                     "argument names. For verified input painting order apply native_order separately. "
                     "For weighted allocation prefer endpoint_examples. item_weight sums all incident item ends "
                     "in units of a single source observation."},
    }, "required": list(fields), "additionalProperties": False}


def _endpoint_weight(examples, n):
    """Convert per-edge widths to item totals independently of renderer defaults."""
    if not isinstance(examples, list) or not 1 <= len(examples) <= n:
        raise ValueError("Supply one numeric pair of per-edge widths per distinct member degree.")
    by_degree = {}
    for row in examples:
        if not isinstance(row, dict) or set(row) != {"degree", "source_width", "item_width"}:
            raise ValueError("Each example requires degree, source_width and item_width.")
        d = row["degree"]
        a, b = row["source_width"], row["item_width"]
        if type(d) is not int or not 1 <= d <= n or d in by_degree:
            raise ValueError("Use distinct positive integer degrees up to the number of sources.")
        if any(type(x) not in (float, int) or not 0 < x <= 1e100 for x in (a, b)):
            raise ValueError("Both per-edge widths must be finite positive numbers.")
        if not math.isclose(a, examples[0]["source_width"], rel_tol=1e-8):
            raise ValueError("Use a single common width per source observation or a quantitative flow layout.")
        total = d * b / a
        if not 0 < total <= 1e7:
            raise ValueError("Total endpoint width per member is outside the supported range.")
        by_degree[d] = total
    weight = next(iter(by_degree.values()))
    if not all(math.isclose(v, weight, rel_tol=1e-8) for v in by_degree.values()):
        raise ValueError("Per-edge examples imply unequal item totals. Recheck the complete formula and "
                         "units, or use a layout that supports unequal items. Never average totals.")
    return weight


def _vector(key, values, n):
    if (not isinstance(values, list) or len(values) != n or not 2 <= n <= 12
            or any(not isinstance(v, str) or not 1 <= len(v.strip()) <= 80
                   or not v.isascii() or not v.isprintable() for v in values)):
        raise ValueError(f"{key}: provide 2–12 short printable Latin strings of matching count.")
    if key == "source_keys":
        reserved = {"item", "mark", "emphasis", "pattern", "n_links", "label_drawn", "center_deg", "width_deg"}
        if (len(set(values)) != n or set(values) & reserved
                or not all(_KEY.fullmatch(v) for v in values)):
            raise ValueError("Use distinct, non-reserved source column keys.")
    elif key.endswith("_colors") and not all(_COLOR.fullmatch(v) for v in values):
        raise ValueError(f"{key}: expected #RRGGBB colors.")
    return values


def _parameters(settings):
    keys = settings["source_keys"]
    n = len(keys) if isinstance(keys, list) else 0
    for key in _FIELDS:
        _vector(key, settings[key], n)
    params = []

    def add(key, value, meaning, cn, bounds=None, *, choices=None, kind=None):
        if not kind:
            kind = {bool: "boolean", int: "integer", float: "number", str: "string"}[type(value)]
            if kind == "string" and (value == "transparent" or _COLOR.fullmatch(value)):
                kind = "color"
        row = dict(name=key, group=group, type=kind, default=value, meaning=meaning,
                   meaning_cn=cn, effect="rerender_only")
        if bounds is not None:
            row["range"] = list(bounds)
        if choices:
            row["choices"] = list(choices)
        params.append(row)

    pt = (0, 25)
    point = (4, 26)
    weight = (0, 3)
    stroke = (.05, 3)
    unit = (0, 1)
    face = (1, 4)
    group = "canvas"
    add("figure_width", 7.2, "Page width in inches", "画布宽度，单位为英寸", (2, 30))
    add("figure_height", 7.45, "Page height in inches", "画布高度，单位为英寸", (2, 30))
    add("dpi", 450, "Resolution of the PNG preview", "PNG 导出分辨率", (72, 1200))
    add("background_color", "#FFFFFF", "Page background", "画布背景色")
    add("font_family", "Helvetica", "PDF typeface", "PDF 字体", choices=("Helvetica", "Times", "Courier"))
    add("body_radius", .353, "Horizontal link radius relative to the shorter page side", "弦线水平半径占画布短边的比例", (.1, .46))
    add("body_aspect", 1., "Horizontal / vertical ring radius. Keep 1 for a circle.",
        "环体水平半径与垂直半径之比，正圆取 1", (.8, 1.25))
    add("center_x_pt", 0., "Horizontal offset in pt, positive to the right", "圆心横移量，向右为正，单位为 pt", (-120, 120))
    add("center_y_pt", 0., "Vertical offset in pt, positive upwards", "圆心纵移量，向上为正，单位为 pt", (-120, 120))
    group = "sources"
    add("item_weight", 0., "Sum of item-end widths per member in source count units. Zero fixes opposite banks",
        "每个成员全部连线在成员端的总宽度，以一个来源计数为单位。0 表示固定两侧来源区相对", (0, 1e7))
    add("positive_span", 25., "Positive bank span in degrees when item_weight is zero", "成员权重为 0 时正方向来源区的角宽，单位为度", (3, 140))
    add("negative_span", 25., "Negative bank span in degrees when item_weight is zero", "成员权重为 0 时负方向来源区的角宽，单位为度", (3, 140))
    anchor = settings.get("bearing_anchor", "center")
    if anchor not in ("center", "start"):
        raise ValueError("bearing_anchor must be center or start.")
    if anchor == "start":
        add("bearing", 0., "Start of the first source clockwise from twelve in degrees", "首个来源起点相对正上方的顺时针角度", (-360, 360))
    else:
        add("bearing", 0., "Center of the first bank clockwise from twelve in degrees", "第一组来源区中心相对正上方的顺时针角度", (-360, 360))
    add("group_gap", 1.2, "Gap between patterns in degrees", "方向组合之间的间隔角度", (0, 12))
    add("source_gap", .15, "Gap in degrees between sources and, in weighted mode, within item groups",
        "来源之间的间隔角度，按权重分配时也用于同组成员之间", (0, 6))
    for sign, desc in [("positive", "正方向"), ("negative", "负方向")]:
        add(sign + "_titles", settings[sign + "_titles"], f"Source titles for the {sign} bank, in column order",
            f"{desc}来源标题，与输入列顺序一致", kind="titles")
        add(sign + "_colors", settings[sign + "_colors"], f"Colors of {sign} links, tracks and sources",
            f"{desc}弦线、方向色带与来源弧段的配色", kind="colors")
    add("show_origins", True, "Show source arcs", "显示来源弧段")
    add("origin_width", .028, "Source arc thickness relative to link radius", "来源弧段厚度与弦线半径的比值", (.001, .15))
    add("origin_gap", .019, "Source arc clearance relative to link radius", "来源弧段与弦线端点的相对间距", (0, .15))
    add("origin_opacity", 1., "Opacity of source arcs", "来源弧段不透明度", unit)
    add("origin_border_pt", 0., "Source outline width in pt, zero hides the outline", "来源弧段描边宽度，0 表示隐藏，单位为 pt", weight)
    group = "links"
    add("show_links", True, "Render membership ribbons", "绘制成员与来源之间的弦线")
    add("link_opacity", .95, "Ribbon opacity", "弦线不透明度", unit)
    add("link_order", "target", "Ribbon painting order. Rank modes require supplied endpoint priorities",
        "弦线绘制顺序。按优先级或逆优先级绘制时需提供端点次序列",
        choices=("target", "source", "reverse", "narrow_last", "rank", "reverse_rank"))
    add("link_tension", .5, "Bend of each quadratic curve toward the center", "弦线向圆心弯曲的程度", (0, 1))
    add("link_origin_fill", 1., "Fraction of each source slot occupied by its ribbon", "弦线在来源端占对应格宽的比例", (.05, 1))
    add("link_target_fill", 1., "Fraction of each item slot occupied by its ribbon", "弦线在成员端占对应格宽的比例", (.05, 1))
    add("link_border_pt", 0., "Ribbon border width in pt, zero for none", "弦线描边宽度，0 表示隐藏，单位为 pt", weight)
    add("link_border_color", "#FFFFFF", "Ribbon border color when enabled", "启用弦线描边时的颜色")
    group = "item_grid"
    add("show_grid", True, "Show one grid cell per item", "显示各成员对应的格子")
    add("grid_color", "#BEBEBE", "Item cell fill", "成员格填充色")
    add("cell_gap", .055, "Fraction of a cell left as white space", "成员格之间的留白比例", (0, .95))
    add("grid_width", .032, "Cell thickness relative to link radius", "成员格厚度与弦线半径的比值", (.001, .12))
    add("grid_gap", .022, "Gap between links and cells relative to radius", "弦线与成员格的相对间距", (0, .15))
    add("grid_border_pt", 0., "Cell outline width in pt, zero hides the outline", "成员格边框宽度，0 表示隐藏，单位为 pt", weight)
    add("grid_border_color", "#FFFFFF", "Outline color of source arcs and item cells when enabled",
        "来源弧段与成员格的边框色，分别在相应描边宽度大于 0 时生效")
    group = "tracks"
    add("show_tracks", True, "Display the direction tracks", "显示方向色带")
    add("tracks_outside_in", True, "Place the first source on the outermost track", "将第一列来源放在最外圈")
    add("track_width", .018, "Track width relative to link radius", "各方向色带宽度与弦线半径的比值", (.001, .08))
    add("track_gap", .005, "Relative separation of direction tracks", "相邻方向色带之间的相对间距", (0, .08))
    add("track_inset", .008, "Relative clearance between grid and tracks", "成员格与方向色带的相对间距", (0, .15))
    add("track_opacity", 1., "Active track opacity", "有效方向色带的不透明度", unit)
    add("inactive_fill", "transparent", "Fill for absent memberships", "未入选对应来源时的色带填充色")
    add("track_border_pt", 0., "Track outline width in pt, zero hides the outline", "方向色带描边宽度，0 表示隐藏，单位为 pt", weight)
    add("track_border_color", "#FFFFFF", "Track outline color when enabled", "启用方向色带描边时的颜色")
    group = "item_labels"
    add("label_mode", "all", "Item text selection. All memberships remain in the tables", "成员名称显示方式，所有成员均保留在结果表中",
        choices=("all", "fit", "emphasis", "none"))
    add("item_pt", 4.2, "Ordinary item text size in pt", "普通成员名称字号，单位为 pt", point)
    add("item_color", "#7F7F7F", "Ordinary item text color", "普通成员名称颜色")
    add("item_face", 3, "Font face, from 1 plain to 4 bold italic", "字体样式，1 至 4 依次为常规、粗体、斜体、粗斜体", face)
    add("item_space_pt", .12, "Additional tangential spacing for item labels in pt", "成员名称切向附加间距，单位为 pt", pt)
    add("item_layout", "aligned_fit", "Align names on one rim with optical spacing (aligned_fit) or fixed centres "
        "(aligned). Paired and packed are for multi-row designs. Suffix _narrow selects a narrow face.",
        "单排可按笔画微调字距（aligned_fit）或固定格中心（aligned）。多排可选 paired、packed。后缀 _narrow 表示窄体",
        choices=("aligned_fit", "aligned_fit_narrow", "aligned", "aligned_narrow",
                 "packed", "paired", "paired_narrow", "packed_narrow"))
    add("item_row_gap_pt", 2.4, "Minimum gap between staggered rows in pt", "错行排布时两行之间的最小径向间隔，单位为 pt", pt)
    add("item_pad_pt", 2.1, "Clearance outside the last track in pt", "成员名称与最外侧色带的间距，单位为 pt", pt)
    add("item_upright", True, "Turn left-side item text toward the reader", "自动翻转左侧成员名称的阅读方向")
    add("emphasize", True, "Use emphasis styles for flagged items", "为指定成员应用强调样式")
    add("accent_pt", 4.4, "Emphasized item text size in pt", "强调名称字号，单位为 pt", point)
    add("accent_face", 4, "Font face of emphasized items", "强调名称的字形样式", face)
    add("positive_accent", "#D2232A", "Emphasized positive item color", "正方向一致的强调名称颜色")
    add("negative_accent", "#275291", "Emphasized negative item color", "负方向一致的强调名称颜色")
    add("mixed_accent", "#595959", "Emphasized mixed item color", "方向混合的强调名称颜色")
    group = "pattern_marks"
    add("show_marks", True, "Draw supplied pattern annotations only", "仅显示输入表已有的方向组合标注")
    add("mark_color", "#111111", "Pattern annotation color", "方向组合标注颜色")
    add("mark_pt", 6., "Pattern annotation size in pt", "方向组合标注字号，单位为 pt", point)
    add("mark_face", 2, "Pattern annotation font face", "方向组合标注字形样式", face)
    add("mark_upright", True, "Keep pattern annotations upright", "自动调整组合标注的阅读方向")
    add("mark_pad_pt", 3., "Clearance beyond nearby item names in pt", "与相邻成员名称的最小径向间距，单位为 pt", pt)
    add("mark_min_offset_pt", 0., "Minimum annotation inset beyond name anchors in pt. Single-row layouts "
        "share the smallest offset that clears nearby names.",
        "组合标注相对名称起点的最小径向距离，单位为 pt。单排时按文字宽度统一对齐", (0, 50))
    add("mark_clearance_pt", .6, "Additional tangential clearance around a mark in pt", "标注切向避让的附加间距，单位为 pt", pt)
    add("mark_shift_deg", 0., "Clockwise rotation of pattern labels in degrees", "组合标注顺时针偏移角度", (-12, 12))
    group = "source_titles"
    add("show_titles", True, "Show source names", "显示来源标题")
    add("title_color", "#151515", "Source title color", "来源标题颜色")
    add("title_pt", 6., "Source title size in pt", "来源标题字号，单位为 pt", point)
    add("title_face", 1, "Title style 1–4 (plain, bold, italic, bold italic) or 5–8 in Liberation Sans Narrow",
        "来源标题样式，1 至 4 为常规、粗体、斜体、粗斜体，5 至 8 使用对应的 Liberation Sans Narrow 窄体", (1, 8))
    add("title_upright", False, "Turn left-side titles toward the reader", "自动翻转左侧标题的阅读方向")
    add("title_pad_pt", 2., "Clearance after the longest tick label in pt", "标题与刻度文字的最小间距，单位为 pt", pt)
    add("title_space_pt", 1., "Extra clearance between neighboring titles in pt", "相邻标题的最小附加间距，单位为 pt", pt)
    add("title_shift_deg", 0., "Common title offset clockwise in degrees", "标题顺时针偏移角度", (-15, 15))
    group = "axis"
    add("show_axis", True, "Show source count axes", "显示来源计数坐标轴")
    add("axis_color", "#151515", "Axis arc color", "坐标轴弧线颜色")
    add("axis_line_pt", .55, "Axis arc weight in pt", "坐标轴弧线线宽，单位为 pt", stroke)
    add("axis_gap_pt", 1.4, "Distance from the source arc in pt", "来源弧段到坐标轴的间距，单位为 pt", pt)
    add("major_step", 0, "Major interval in items. Zero selects a readable count scale", "主刻度计数间隔，0 表示自动选择", (0, 1e8))
    add("major_line_pt", .5, "Major tick width in pt", "主刻度线宽，单位为 pt", stroke)
    add("major_length_pt", 2., "Major tick length in pt", "主刻度长度，单位为 pt", pt)
    add("major_color", "#151515", "Major tick color", "主刻度线颜色")
    add("minor_divisions", 5, "Subdivisions per major step. One hides minor ticks", "每个主刻度区间的分段数，1 表示无次刻度", (1, 20))
    add("minor_line_pt", .35, "Minor tick width in pt", "次刻度线宽，单位为 pt", stroke)
    add("minor_length_pt", 1.1, "Minor tick length in pt", "次刻度长度，单位为 pt", pt)
    add("minor_color", "#151515", "Minor tick color", "次刻度线颜色")
    group = "tick_labels"
    add("show_tick_labels", True, "Label axis graduations when space permits", "在可用空间内标注刻度数值")
    add("tick_pt", 4.2, "Tick label size in pt", "刻度数字字号，单位为 pt", point)
    add("tick_face", 1, "Tick label font face", "刻度数字字形样式", face)
    add("tick_color", "#151515", "Tick label color", "刻度数字颜色")
    add("tick_pad_pt", 1.1, "Space after the longest tick in pt", "刻度线与数字之间的距离，单位为 pt", pt)
    add("tick_space_pt", .15, "Minimum extra clearance between tick numbers in pt", "相邻刻度数字的附加间距，单位为 pt", pt)
    add("tick_upright", False, "Turn left-side numbers toward the reader", "自动翻转左侧数字的阅读方向")
    add("show_zero", True, "Include zero labels on the axes", "标注各轴的零点")
    return params


class ControlErrors(ValueError):
    """All bad control fields in one reply. No good override is applied on error."""

    def __init__(self, failures):
        self.fields = failures
        super().__init__(" ".join(failures.values()) + " Nothing changed. Retry with the remaining overrides intact.")


def _unknown(key, by_name):
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        return "Use existing control names."
    hint = ""
    if key in {"transparency", "link_transparency"}:
        hint = " For links use link_opacity = 1 - transparency, in [0, 1]."
    elif key.endswith("_cex") or key == "cex":
        hint = " Check actual pt for item_pt, accent_pt, mark_pt, title_pt or tick_pt."
    elif matches := get_close_matches(key, by_name, n=2, cutoff=.72):
        hint = " Check " + " or ".join(matches) + "."
    return f"Unknown control '{key}'." + hint


def _overrides(params, values, n):
    by_name = {row["name"]: row for row in params}
    if not isinstance(values, dict):
        raise ValueError("Expected a dictionary of existing control names.")
    if len(values) > 2 * len(params):
        raise ValueError("Too many overrides for the current renderer.")
    failures = {}
    for key, value in values.items():
        if key not in by_name:
            name = key if isinstance(key, str) and _KEY.fullmatch(key) else f"<field {len(failures)+1}>"
            failures[name] = _unknown(key, by_name)
            continue
        try:
            _validate_override(by_name[key], value, n)
        except ValueError as exc:
            failures[key] = str(exc)
    if failures:
        raise ControlErrors(failures)
    defaults = {key: values.get(key, row["default"]) for key, row in by_name.items()}
    if defaults["figure_width"] * defaults["figure_height"] * defaults["dpi"]**2 > 49_000_000:
        raise ValueError("PNG would exceed 49 megapixels. Reduce the export resolution.")
    for key, value in values.items():
        by_name[key]["default"] = value


def _validate_override(row, value, n):
    key, kind = row["name"], row["type"]
    if kind in {"colors", "titles"}:
        _vector(key, value, n)
    elif kind == "boolean":
        if type(value) is not bool:
            raise ValueError(f"{key}: expected boolean")
    elif kind in ("number", "integer"):
        low, high = row["range"]
        if (type(value) not in (int, float) or not low <= value <= high or not math.isfinite(value)
                or (kind == "integer" and int(value) != value)):
            raise ValueError(f"{key}: expected {kind} between {low} and {high}")
    elif kind == "color":
        if not isinstance(value, str) or (value != "transparent" and not _COLOR.fullmatch(value)):
            raise ValueError(f"{key}: expected #RRGGBB or transparent")
    elif value not in row["choices"]:
        raise ValueError(f"{key}: expected one of {row['choices']}")


def _literal(value):
    if isinstance(value, list):
        return "c(" + ", ".join(_literal(v) for v in value) + ")"
    if type(value) is bool:
        return "TRUE" if value else "FALSE"
    return json.dumps(value, ensure_ascii=True, allow_nan=False)


def _main(params):
    lines = ["# Edit the grouped values below. A JSON patch overrides only its named entries.",
             "settings <- list("]
    group = None
    for row in params:
        if row["group"] != group:
            group = row["group"]
            lines.extend(["", "  # " + group.replace("_", " ").title()])
        lines.append("  # " + row["meaning_cn"])
        lines.append("  " + row["name"] + " = " + _literal(row["default"]) + ",")
    lines[-1] = lines[-1][:-1]
    lines.extend([")", "", "# Resolve paths from this script, including when run from another directory.",
                  'entry <- sub("^--file=", "", grep("^--file=", commandArgs(FALSE), value = TRUE)[1L])',
                  "root <- dirname(normalizePath(entry, mustWork = TRUE))",
                  'source(file.path(root, "plot.R"), local = TRUE, encoding = "UTF-8")',
                  "run_membership(root, settings)", ""])
    return "\n".join(lines)


_SCALAR_LINE = re.compile(r"  ([A-Za-z][A-Za-z0-9_]*) = (-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?)(,?)")


def _matches_main(main, params):
    """Accept only extra trailing decimal zeros lost in an R/JSON round trip.

    Both numbers are double literals in R. Compare decimal text exactly,
    without rounding, ignoring whitespace, parsing expressions or running R.
    """
    expected = _main(params)
    if main == expected:
        return True
    actual_lines, wanted_lines = main.split("\n"), expected.split("\n")
    if len(actual_lines) != len(wanted_lines):
        return False

    def scalar(line):
        m = _SCALAR_LINE.fullmatch(line)
        if not m:
            return None
        number = m[2].rstrip("0").rstrip(".") if "." in m[2] else m[2]
        return m[1], number, m[3]

    for got, want in zip(actual_lines, wanted_lines):
        if got != want and (scalar(want) is None or scalar(got) != scalar(want)):
            return False
    return True


def _read(path, limit=1024**2):
    if (not path.is_file() or path.resolve() != path or path.stat().st_nlink != 1
            or not 0 < path.stat().st_size <= limit):
        raise ValueError(f"Missing, redirected or oversized {path.name}.")
    return path.read_text(encoding="utf8")


def profile_source(skill: Path) -> str:
    """The self-contained renderer, shared by the deliverable and temporary type trials."""
    ref = skill / "references"
    layout = _read(ref/"signed-chords.R", 65536).split("# Run with links = FALSE first", 1)[0]
    if "signed_chord_layout <- function(" not in layout:
        raise ValueError("Missing signed layout implementation.")
    return layout.rstrip() + "\n\n" + _read(ref/"signed-profile.R", 65536)


def same_chord_geometry(plot, profile):
    """Allow editable type helpers, label placement and annotation formatting.

    This check never evaluates the R file. Require the original reader,
    layout, ribbons, emitters and entry points, then leave the file untouched.
    This is a compatibility check for local tools, not an execution boundary
    or proof of the script's behaviour. The full PDF still requires review.
    """
    if plot == profile:
        return True
    def fixed_parts(text):
        text = "\n".join(line for line in text.split("\n") if not line.startswith("  #"))
        pieces = []
        # The only omitted ranges implement typography. Require the same
        # boundaries, in the same order, exactly once.
        for start, stop in (
                ("angle_pad <- function(", "plot_signed_layout <- function("),
                ("  measured <- vapply(seq_along(item_size),", "  item_end <- anchors +"),
                ("  if (p$show_marks) {\n", "  banks <- list(which(s$source > 0")):
            if text.count(start) != 1 or text.count(stop) != 1:
                return None
            left, _, tail = text.partition(start)
            if stop not in tail:
                return None
            pieces.append(left)
            text = tail[tail.index(stop):]
        return (*pieces, text)
    expected = fixed_parts(profile)
    return expected is not None and fixed_parts(plot) == expected


def radial_label_source(skill: Path) -> str:
    """Share the tested packing code with independently written base-R backends."""
    ref = skill / "references"
    profile = _read(ref / "signed-profile.R", 65536)
    first = profile.index("angle_pad <- function(")
    stop = profile.index("plot_signed_layout <- function(", first)
    core = profile[first:stop]
    adapter = _read(ref / "radial-labels.R", 32768)
    if any(k not in core for k in ("pack_item_rays <-", "page_limit <-", "label_metrics <-")) or (
            "radial_labels <- function(" not in adapter):
        raise ValueError("The installed radial text functions are incomplete.")
    return core.rstrip() + "\n\n" + adapter.rstrip()


def _install(folder, contents):
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        staged = Path(tmp)
        for name, value in contents.items():
            path = staged/name
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(value, bytes):
                path.write_bytes(value)
            else:
                path.write_text(value, encoding="utf8")
        moved = []
        try:
            for name in contents:
                dest = folder/name
                backup = staged/(name + ".old") if dest.exists() else None
                if backup:
                    dest.replace(backup)
                moved.append((dest, backup))
                (staged/name).replace(dest)
        except OSError:
            for dest, backup in reversed(moved):
                if backup:
                    backup.replace(dest)
                else:
                    dest.unlink(missing_ok=True)
            raise


def trial_inputs(work: Path, skill: Path) -> dict:
    """Describe the two isolated input directories without transferring or inferring any rows."""
    active = work.parent / "package"
    trial = work / "membership_trial/package"
    try:
        if work.name != "_work" or work.resolve(strict=True) != work:
            return {}
        keys = json.loads(_read(trial / "backend_contract.json"))["source_keys"]
        _vector("source_keys", keys, len(keys))
    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
        return {}
    scaffold = can_initialize(active, skill)
    notes = {}
    for name, required in (("members.tsv", ["item", *keys]), ("totals.tsv", ["source", "positive", "negative"])):
        detail, copies = {}, {}
        for role, package in (("active", active), ("trial", trial)):
            path = package / "example_input" / name
            try:
                if not path.exists() and not path.is_symlink():
                    detail[role] = "absent"
                    continue
                _read(path, 8 << 20)
                raw = path.read_bytes()
                header = raw.partition(b"\n")[0].rstrip(b"\r").decode("utf-8-sig").split("\t")
                missing = [k for k in required if k not in header]
                detail[role] = {"missing_columns": missing} if missing else "required_headers_present"
                copies[role] = raw
            except (OSError, RuntimeError, ValueError):
                detail[role] = "unreadable"
        if len(copies) == 2:
            a, b = copies["active"], copies["trial"]
            detail["comparison"] = _input_difference(a, b)
        if name == "members.tsv" or detail != {"active": "absent", "trial": "absent"}:
            notes[name] = detail
    return {"trial_directory": "_work/membership_trial/package/example_input",
            "blank_active_scaffold": scaffold, "tables": notes,
            "action": "The trial starts empty. Supply members.tsv there and preserve verified whole-source "
                      "totals when available. Check column meanings before renaming. "
                      + ("For adopt_trial, align headers and all rows explicitly. Existing active tables must "
                         "match byte for byte. Never overwrite observations to resolve a conflict."
                         if scaffold else "The active implementation is customized. Compare and integrate manually.")}


def _input_difference(a: bytes, b: bytes) -> str:
    if a == b:
        return "identical"
    ha, _, ra = a.partition(b"\n")
    hb, _, rb = b.partition(b"\n")
    if ha != hb and ra and ra == rb:
        return "header_only"
    return "different_bytes"


def try_layout(work: Path, skill: Path, settings=None, changes=None) -> dict:
    """Prepare a side-by-side trial without changing the active code or source objects."""
    if (work.name != "_work" or work.resolve(strict=True) != work or not work.is_dir()
            or work.parent.resolve() != work.parent):
        raise ValueError("Use the active case work directory.")
    active = work.parent / "package"
    contract = json.loads(_read(active / "backend_contract.json"))
    if (contract.get("entrypoint") != "main.R" or contract.get("backend") != "plot.R"
            or contract.get("delivery_profile") != "compact"):
        raise ValueError("Requires an active compact R package.")
    folder = work / "membership_trial"
    target = folder / "package"
    if settings is not None:
        if folder.exists() or folder.is_symlink():
            raise ValueError("Trial already exists. Update the trial defaults with changes.")
        with tempfile.TemporaryDirectory(dir=work, prefix=".layout-") as tmp:
            staged = Path(tmp) / "trial" / "package"
            (staged / "example_input").mkdir(parents=True)
            # Start with a blank profile. A trial does not inherit the active
            # science contract, data, figures, verification or release status.
            (staged / "backend_contract.json").write_text(
                json.dumps({"entrypoint": "main.R", "backend": "plot.R", "delivery_profile": "compact"}),
                encoding="utf8")
            for name in ("main.R", "plot.R", "package_list.txt"):
                source = skill / "assets" / "protected-template" / (name + ".template")
                (staged / name).write_text(_read(source), encoding="utf8")
            result = prepare(staged, skill, settings, changes)
            staged.parent.rename(folder)
    else:
        if not target.is_dir() or target.resolve() != target:
            raise ValueError("Initialize the trial with settings first.")
        result = prepare(target, skill, None, changes)
    result.update(trial_only=True, directory="_work/membership_trial/package",
                  next="Use prepare_inputs with trial_only=true for verified long TSV data. Run the trial main.R and compare "
                       "its PDF, label coverage, endpoints and totals with the current drawing. No active files "
                       "changed. For an empty scaffold, call with adopt_trial=true after checking the trial. "
                       "For existing custom code, transfer the verified mapping, code, input and contract to the "
                       "active package, remove obsolete exports, redraw and obtain a new formal review.")
    return {"input_check": trial_inputs(work, skill), **result}


def _blank_scaffold(active: Path, skill: Path) -> dict:
    template = skill / "assets/protected-template"
    initial = {}
    for name in ("main.R", "plot.R", "package_list.txt"):
        initial[name] = _read(active / name)
        pattern = re.escape(_read(template / (name + ".template")))
        if name == "main.R":
            pattern = (pattern.replace("__PAPER_IDENTITY__", r"[^\r\n]+")
                       .replace("__FIGURE_PANEL__", r"[^\r\n]+")
                       .replace("__FIGURE_READY_FILE__", r'[^/\\\r\n"]+'))
        if not re.fullmatch(pattern, initial[name]):
            raise ValueError("Trial adoption requires an empty, unedited R scaffold.")
    initial["backend_contract.json"] = _read(active / "backend_contract.json")
    spec = json.loads(initial["backend_contract.json"])
    if "source_keys" in spec or spec.get("scientific_rules"):
        raise ValueError("Retain the existing scientific rules and integrate the trial manually.")
    return initial


def can_initialize(active: Path, skill: Path) -> bool:
    """Use a separate trial for any existing implementation, even a partial one."""
    try:
        _blank_scaffold(active, skill)
        return True
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
        return False


def adopt_trial(work: Path, skill: Path) -> dict:
    """Regenerate a matching template on a blank scaffold. Never copy work scripts or previews."""
    if work.name != "_work" or work.resolve(strict=True) != work or not work.is_dir():
        raise ValueError("Use the active case work directory.")
    trial = work / "membership_trial/package"
    active = work.parent / "package"
    inputs = active / "example_input"
    if inputs.resolve(strict=True) != inputs or not inputs.is_dir():
        raise ValueError("Expected an unmodified active input directory.")
    initial = _blank_scaffold(active, skill)
    candidate = json.loads(_read(trial / "backend_contract.json"))
    values = {row["name"]: row["default"] for row in candidate["parameters"]}
    settings = dict(source_keys=candidate["source_keys"], bearing_anchor=candidate["bearing_anchor"],
                    defaults=values, **{k: values[k] for k in _FIELDS[1:]})
    if "endpoint_examples" in candidate["scientific_rules"]:
        settings["endpoint_examples"] = candidate["scientific_rules"]["endpoint_examples"]
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        staged = Path(tmp) / "package"
        staged.mkdir()
        for name, text in initial.items():
            (staged / name).write_text(text, encoding="utf8")
        report = prepare(staged, skill, settings)
        fresh = {name: _read(staged / name) for name in initial}
        regenerated = json.loads(fresh["backend_contract.json"])
        if (not _matches_main(_read(trial / "main.R"), regenerated["parameters"])
                or any(_read(trial / name) != fresh[name] for name in ("plot.R", "package_list.txt"))
                or any(regenerated.get(k) != candidate.get(k) for k in
                       ("source_keys", "bearing_anchor", "parameters", "routine_input", "scientific_rules",
                        "required_outputs", "delivery_profile", "entrypoint", "backend", "success_condition"))):
            raise ValueError("The trial has custom code or rules. Inspect and integrate those changes manually.")
    for entry in report["inputs"]:
        name = entry["path"]
        src, dst = trial/name, active/name
        if not src.exists() and not src.is_symlink() and not entry["required"] and not dst.exists() and not dst.is_symlink():
            continue
        if not src.exists() and not src.is_symlink():
            raise ValueError(f"Missing _work/membership_trial/package/{name}. The trial does not inherit "
                             "active inputs. Supply the verified table there before adopting.")
        _read(src, 8*1024**2)
        raw = src.read_bytes()
        if dst.exists() or dst.is_symlink():
            _read(dst, 8*1024**2)
            diff = _input_difference(dst.read_bytes(), raw)
            if diff == "header_only":
                raise ValueError(f"Different active input at {name}. Only the headers differ. Verify column "
                                 "meanings and align the headers explicitly before adopting. Keep all rows.")
            if diff != "identical":
                raise ValueError(f"Different active input at {name}. Reconcile observations explicitly.")
        else:
            fresh[name] = raw
    _install(active, fresh)
    report.update(adopted_trial=True, next="Run the active main.R. Verify all observations, endpoint order and "
                  "statistics. Retain provenance, reconcile unused inputs and obtain a new formal review. "
                  "No trial outputs or assessments were transferred.")
    return report


def rim_hint(package: Path) -> dict:
    """Offer a measured frame only for a supported, near-centred reference rim."""
    from PIL import Image
    from tools.radial_fidelity import reference_radii
    from tools.radial_layout import ring_evidence
    from tools.radial_bands import reference_bands
    image = package / "figure_ref/original_figure.png"
    try:
        if (image.resolve() != image or not image.is_file() or image.stat().st_nlink != 1
                or not 0 < image.stat().st_size <= 32 << 20):
            return {}
        with Image.open(image) as f:
            if min(f.size) < 200 or f.width * f.height > 12_000_000:
                return {}
            fit = ring_evidence(f, include_positions=True)
            if (not fit.get("available") or fit["outer_edge_support"] < .55
                    or max(map(abs, fit["center_offset_pct_xy"])) > 6.):
                return {}
            rx, ry = fit["radii_px_xy"]
            if not .8 <= rx / ry <= 1.25 or not .25 < rx / f.width < .49 or not .25 < ry / f.height < .49:
                return {}
            radii = reference_radii(f, fit)
            note = (" Both radius fractions use the shorter page side. If the interior edge is the "
                    "ribbon boundary, compare body_radius to interior_horizontal_radius_fraction. "
                    "Grid and tracks add to it. Using the outer radius for both can clip names."
                    if radii else "")
            bands = reference_bands(f, fit)
            if bands.get("names", {}).get("reference_compact"):
                note += (" The reference has compact name starts. Confirm the row count in the crop. "
                         "Use aligned_fit for a shared baseline with optical spacing. Group marks have "
                         "their own band. Preserve all names and verify actual strokes on the PDF.")
            return {"reference_rim": {
                **radii,
                **({"label_bands": bands} if bands else {}),
                "panel_width_over_height": round(f.width / f.height, 4),
                "horizontal_over_vertical_radius": round(rx / ry, 4),
                "advice": "Verify the crop and fitted layer visually. Page shape and rim aspect are separate. "
                          "Use figure_width/figure_height for the page and body_aspect for a confirmed "
                          "rim projection. Neither sets sector weights, their angles or ordering." + note}}
    except (OSError, ValueError, ArithmeticError, Image.DecompressionBombError, RuntimeError):
        return {}


def prepare(package: Path, skill: Path, settings=None, changes=None):
    """Initialise only the empty scaffold, or synchronize this profile's unedited main defaults."""
    if package.resolve() != package or package.name != "package":
        raise ValueError("Expected the active package.")
    contract = json.loads(_read(package/"backend_contract.json"))
    main = _read(package/"main.R")
    plot = _read(package/"plot.R")
    if (contract.get("delivery_profile") != "compact" or contract.get("entrypoint") != "main.R"
            or contract.get("backend") != "plot.R"):
        raise ValueError("Requires a compact R scaffold.")
    output = {}
    if settings is not None:
        if (changes is not None or not isinstance(settings, dict) or not set(_FIELDS) <= settings.keys()
                or settings.keys() - {*_FIELDS, "defaults", "endpoint_examples", "bearing_anchor"}):
            raise ValueError("Specify source keys, both title vectors and both palettes once, or pass changes.")
        if ("# Routine entry point for " not in main or "Implement the case-specific scientific rendering function"
                not in plot or "source_keys" in contract):
            raise ValueError("Existing R implementation found. Use changes on an initialized profile or edit it directly.")
        params = _parameters(settings)
        keys = settings["source_keys"]
        overrides = settings.get("defaults", {})
        if "endpoint_examples" in settings:
            total = _endpoint_weight(settings["endpoint_examples"], len(keys))
            if not isinstance(overrides, dict):
                raise ValueError("Expected a dictionary of control defaults.")
            entered = overrides.get("item_weight", total)
            if type(entered) not in (float, int) or not math.isclose(entered, total, rel_tol=1e-8):
                raise ValueError(f"Endpoint examples imply item_weight={total:g} from degree × item_width / "
                                 "source_width. Verify the source formula and correct the conflicting default.")
            overrides = {**overrides, "item_weight": total}
        _overrides(params, overrides, len(keys))
        output["plot.R"] = profile_source(skill)
        contract.pop("plotxy_soft_palette", None)
        contract.update(
            source_keys=keys, parameters=params, bearing_anchor=settings.get("bearing_anchor", "center"),
            parameter_group_titles={lang: {k: titles[i] for k, titles in _GROUP_TITLES.items()}
                                    for i, lang in enumerate(("cn", "en"))},
            routine_input=[
                {"path": "example_input/members.tsv", "role": "signed_membership", "required": True,
                 "columns": ["item", *keys], "optional_columns": ["emphasis", "mark", *("rank." + k for k in keys)]},
                {"path": "example_input/totals.tsv", "role": "source_counts", "required": False,
                 "columns": ["source", "positive", "negative"],
                 "optional_columns": ["positive_offset", "negative_offset"]}],
            required_outputs=_OUTPUTS, success_condition="The routine exits successfully after exporting all declared files.",
            scientific_rules={"membership": "-1 and 1 encode opposite directions. 0 means no displayed link.",
                              "counts": "Use supplied whole-source counts or count visible links if totals.tsv is absent.",
                              "angles": "Positive item_weight sums every incident item-end width in source units. Zero fixes opposite bank centers. Bearing uses bearing_anchor, clockwise from north.",
                              "projection": "Angular columns refer to the unprojected layout. For a ray at angle a, x = r sin(a), y = r cos(a) / body_aspect, before translation. Letters remain undistorted.",
                              "offsets": "Optional offsets reserve unlinked source counts before visible links. Both directions default to zero.",
                              "endpoint_order": "Optional rank.<source> columns set global integer priorities at both ends. "
                                                "Use 0 for absent links and unique positive ranks for all visible links. "
                                                "Without ranks, allocate in reverse cyclic order.",
                              "marks": "One optional supplied label per identical direction pattern. Blank means unavailable.",
                              "order": "Order by sign, magnitude, pattern, then original row. Reverse second source bank.",
                              "links": "One endpoint per signed membership. Split each item slot equally among its edges."},
        )
        if "endpoint_examples" in settings:
            contract["scientific_rules"]["endpoint_examples"] = settings["endpoint_examples"]
        _read(package/"package_list.txt")
        output["package_list.txt"] = "jsonlite\npdftools\nrmarkdown\nknitr\nhtmltools\n"
    else:
        params = contract.get("parameters")
        keys = contract.get("source_keys")
        if not changes or not keys or not params or "plot_signed_layout <- function(" not in plot:
            raise ValueError("Supply an initial profile, or named changes to the installed profile.")
        # Do not interpret editable contract strings as code or replace custom main files.
        expected = _parameters({"source_keys": keys, "bearing_anchor": contract.get("bearing_anchor", "center"),
                                **{r["name"]: r["default"] for r in params
                                                         if r.get("name") in _FIELDS[1:]}})
        _overrides(expected, {r["name"]: r["default"] for r in params}, len(keys))
        if expected != params or not _matches_main(main, expected):
            raise ValueError("Manually edited controls detected. Update main and contract together without regenerating.")
        _overrides(params, changes, len(keys))
    output["main.R"] = _main(params)
    output["backend_contract.json"] = json.dumps(contract, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    defaults = {p["name"]: p["default"] for p in params}
    weight = defaults["item_weight"]
    scale = {"bearing_anchor": contract.get("bearing_anchor", "center"), "item_weight": weight,
             "bearing_deg": defaults["bearing"], "source_gap_deg": defaults["source_gap"],
             "group_gap_deg": defaults["group_gap"], "link_order": defaults["link_order"],
             "body_aspect": defaults["body_aspect"]}
    if weight:
        scale.update(item_end_per_edge_by_degree={str(k): weight / k for k in range(1, len(keys) + 1)},
                     check="Compare these per-edge widths against the full source formula divided by a "
                           "single source-end width. Recheck any multiplier and reserve unlinked counts separately.")
    if examples := contract.get("scientific_rules", {}).get("endpoint_examples"):
        scale["agrees_with_initial_examples"] = math.isclose(
            weight, _endpoint_weight(examples, len(keys)), rel_tol=1e-8)
    # Signs in a superscript may label a population independently of the two
    # directions. Surface the ambiguity without silently normalizing the input.
    terms = re.compile(r"\{([^{}]+)\}\^([+-])$")
    paired = [(terms.search(a), terms.search(b)) for a, b in
              zip(defaults["positive_titles"], defaults["negative_titles"])]
    changed = [i for i, (a, b) in enumerate(paired, 1)
               if a and b and a[1] == b[1] and a[2] != b[2]]
    checks = {}
    if changed:
        checks["title_check"] = {
            "opposite_superscripts_at_source_numbers": changed,
            "check": "Verify the subject labels in the source. A superscript may denote group identity "
                     "independently of the direction. Preserve a documented change of group."}
    _install(package, output)
    from tools.membership_evidence import unbound_style_fields
    if unused := unbound_style_fields(package):
        checks["unbound_style_candidates"] = unused
        checks["style_check"] = (
            "The named optional field is missing. The indicated 1-based column in members.tsv has "
            "compatible values but is not bound to that style by the standard renderer. Check its meaning "
            "and the final source filters before deriving emphasis or mark. Do not rename it by shape alone.")
    return {"ok": True, "parameter_count": len(params), "angular_scale": scale,
            **checks,
            "inputs": contract["routine_input"], "outputs": _OUTPUTS,
            "defaults": defaults,
            "next": "For long TSV data use prepare_inputs separately before native_order. Provide source records "
                    "and scientific rules in the contract. "
                    "Check author order, counts, labels and any optional marks. Run main.R and review current outputs. "
                    "Use changes for named controls. Reports and release gates still apply."}
