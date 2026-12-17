"""Short, reference-scoped observations for the next drawing decision."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from hashlib import sha256
from itertools import combinations
import re


_LABELS = {
    "global_orientation_and_geometry": "方向与几何",
    "tracks_and_layers_hierarchy": "图层",
    "color_palette_and_opacity": "配色与透明度",
    "labels_and_typography": "文字排版",
    "annotations_and_significance": "标注",
    "axes_ticks_and_line_weights": "坐标轴与线宽",
    "cleanliness_and_no_corner_tag": "画面清理",
    "reference_extent": "原图范围",
    "review": "评审完整性",
    "other": "其他",
}


_ADVICE = {
    "restore_label_bands": ("对照局部图核实名字与组标记各自的起排线，分别重排。原图单排时先用 aligned_fit "
                            "在格内微调字距，保留名称、方位和图层。若有实测候选，选择可读的版式重绘全部图层。"
                            "单排平移试算中的接触不能证明多排符合原图。"),
    "verify_annotation_basis": ("连续复核均指出缺少标注。逐层追查计算所需的原始总体、作者结果和显示映射。"
                                "若有可核验的完整公开上游，按同一分析定义独立重算并说明差异；"
                                "只有筛选子集时不得代算，保留缺项说明。勿用改字体替代这一检查。"),
    "verify_glyph_clearance": ("文字框计数不能排除字形相碰。查看 radial_capacity.ink 及相应放大图，"
                               "用相同标签和画布比较实际笔画间距、裁切和测量覆盖率，"
                               "多处挤压时先核对整圈容量与排布，保留名称和方位。"),
    "compare_radial_packing": ("笔画相碰分布在多个方位，放大图只显示了部分位置。先按 contacts_by_clock 定位，"
                               "在同一组数据上比较整圈文字排布，分别检查标题、刻度和成员名称。"
                               "基础 R 图可用 # @plotxy-include radial-labels 嵌入实测文字函数。"
                               "circlize 每格一个名称时用 circos_label_row(sectors, labels, track.index, y, pt) "
                               "一次排完整圈，替换原有名称循环。保留其他图层。"
                               "保持图体占比与标签覆盖率，用 compare_label_layouts 核对全页后再选方案。"),
    "verify_ring_structure": ("先按同画布比较环内有色图体半径，勿用中心覆盖率代替相似度。核对上下或左右分区、"
                              "起止角、双端分配、留白与每组的轨道和连线用色。不要先挪动单个文字。"
                              "对双向成员矩阵，读 get_skill_guidance(stage='radial_layout')，"
                              "可用 signed_chord_layout 和 draw_signed_chords 快速试排，再接入默认入口。"),
    "verify_ring_interior": ("原图环内有明显图层，当前对应区域近乎空白。先核对两图圆心和裁区，再核对连线输入行数、"
                             "可见开关、裁切、叠绘顺序和最终颜色。确认透明度单位及方向，例如 circlize 的 "
                             "transparency 取 0 到 1，1 为完全透明。单独试绘连线层，再处理外圈标签。"),
    "verify_radial_capacity": ("环周多处相邻字距小于字高。先比对 ring_geometry 与 radial_capacity，"
                               "复查目标面板的筛选、扇区顺序、两端权重、空白占位及刻度。"
                               "确认名单后保持方位与字号，用 get_skill_guidance(stage='radial_layout') "
                               "中的函数按实测字宽试排文字层，核对内外边界。已有 circlize 实现可仅替换文字层，"
                               "单行标记 # @plotxy-include radial-labels 提供 circos_label_row 和 radial_labels。"
                               "不要逐字平移或删名。"),
    "verify_reference_extent": "先对照完整原图核实四边及面板范围，确定裁图正确后再改绘图代码。",
    "verify_review": "先核对评审缺项和低分维度，不凭缺失信息修改图形。",
    "verify_orientation": ("方向指标和评审均提示顺序问题。核对两端标签、坐标原点和图层顺序，"
                           "仅在锚点证实时调整位置映射，禁止镜像文字或修改数据。"),
    "verify_color_order": ("评审指出整体位置问题，多个色系的相对顺序也与原图相反。"
                           "先核对 color_centers_pct_xy_from_top_left。沿作者代码读完整分组与排序语句，"
                           "比较传入绘图函数的最终顺序、首尾锚点和分组边界，确认布局后再调整局部标签。"
                           "配色映射或数据差异也可造成偏移，不要直接换色、镜像或改动观测值。"),
    "compare_label_layouts": ("保持画布、图体和字号，在 _work 中只改变冲突处的锚点或间距，"
                              "用 compare_label_layouts 比较两三个候选 PDF，排除缺字、重叠及裁切。"),
    "inspect_label_bounds": ("试排后重叠与裁切总数未降。先核对冲突字形边界、旋转中心和页边距，"
                             "避免反复测试相同间距或缩小图体。"),
    "verify_type_scale": ("核对 metrics.equal_width_typography 中同名标签的等宽字号比值。"
                          "少量匹配或各层差异不一致时只修局部，勿同时缩放画布和字号。"),
    "verify_source_mapping": "先核实该处的原表记录、绘图排序和分组映射，勿为消除差异补造观测值。",
    "trace_render_path": ("逐项比对来源、输入、映射和输出，在首次偏离处复核分组键、裁切和叠绘顺序。"
                          "表格相同不能证明图中位置相同，保留原始观测值。"),
    "verify_render_path": "先核实默认入口实际使用了修改后的配置和脚本。",
    "isolate_render_variable": "固定其余图层，只改变该区域的一个绘图参数，测量局部变化后再决定是否保留。",
    "inspect_compositing": ("复核 PDF 色阶时，在相同背景上高倍率渲染对应小区域，比较图元内部颜色。"
                            "用 get_drawings(extended=True) 沿 level 核对父透明组和混合模式，"
                            "单条路径的填色与透明度不能代表合成结果。"),
    "verify_display_labels": ("若出版标签与数据字段不同，先核对原图的行列锚点、分组范围和唯一标识。"
                              "仅在对应关系明确时单独记录带出处的显示标签，保留原表字段并说明差异。"
                              "禁止据此重分类、改变数值或推断不明确的对应关系。"),
}


def _text(defect: dict) -> str:
    return " ".join(value[:800] for key in ("reference_observation", "generated_observation", "fix_instruction")
                    if isinstance(value := defect.get(key), str)).casefold()


def radial_ink_count(audit) -> int | None:
    """Only comparable measurements can report a clean zero. A partial hit is still evidence."""
    if not isinstance(audit, dict) or audit.get("available") is not True:
        return None
    ring = audit.get("radial_capacity")
    ink = ring.get("ink") if isinstance(ring, dict) else None
    if not isinstance(ink, dict) or ink.get("available") is not True:
        return None
    count, measured = ink.get("contact_count"), ink.get("label_count")
    if type(count) is not int or count < 0 or type(measured) is not int or measured <= 0:
        return None
    expected = ring.get("radial_labels")
    if count == 0 and (ink.get("partial_coverage") or type(expected) is not int or measured < expected):
        return None
    return count


def text_obstacles(audit) -> dict[str, int]:
    """Report observed defects only. Missing or partial coverage is not a clean result."""
    if not isinstance(audit, dict) or audit.get("available") is not True:
        return {}
    counts = {"collision_count": audit.get("collision_count"), "clipped_count": audit.get("clipped_count"),
              "ink_contacts": radial_ink_count(audit)}
    return {key: n for key, n in counts.items() if type(n) is int and n > 0}


def pending_text_advice(audit) -> str:
    """Guide a repair from the newly rendered PDF, independently of any previous verdict."""
    observed = text_obstacles(audit)
    if not observed:
        return ""
    terms = {"collision_count": "文字框相交", "clipped_count": "页边裁切", "ink_contacts": "笔画接触"}
    counts = "，".join(f"{terms[key]} {n} 处" for key, n in observed.items())
    suggestion = ""
    if "ink_contacts" in observed:
        suggestion = _ADVICE["compare_radial_packing" if _distributed_contacts(audit) else "verify_glyph_clearance"]
    return f"当前 PDF 预检发现{counts}。{suggestion}先修复并重绘，再复核新稿。"


def _distributed_contacts(audit) -> bool:
    """Choose a diagnostic, never a verdict, from measured hits around the ring."""
    count = radial_ink_count(audit)
    if count is None or count < 6:
        return False
    ring = audit["radial_capacity"]
    ink = ring["ink"]
    n, tight = ring.get("radial_labels"), ring.get("tight_neighbors_if_one_row")
    spans, clock = ink.get("contacted_spans"), ink.get("contacts_by_clock")
    return (type(n) is int and n >= 24 and type(tight) is int and .2 * n <= tight <= n
            and type(spans) is int and max(10, .05 * n) <= spans <= min(ink["label_count"], 2 * count)
            and isinstance(clock, dict) and 3 <= len(clock) <= 12
            and all(h in {str(i) for i in range(1, 13)} and type(v) is int and 0 < v <= count
                    for h, v in clock.items())
            and sum(clock.values()) == count)


def _style_action(review: dict) -> str:
    defects = review.get("blocking_defects")
    if not isinstance(defects, list):
        return ""
    check_tone = check_label = False
    for defect in defects[:32]:
        if not isinstance(defect, dict):
            continue
        category = defect.get("category")
        text = _text(defect)
        check_tone |= category == "color_palette_and_opacity" or any(term in text for term in (
            "opacity", "alpha", "transparen", "gray", "grey", "lighter", "darker", "fade",
            "透明", "灰阶", "灰度", "明暗", "深浅"))
        check_label |= (category in ("labels_and_typography", "annotations_and_significance")
                        and any(term in text for term in (
                            "mapping", "identity", "mislab", "instead of", "wrong name", "display label",
                            "different name", "名称", "标识", "映射", "错标", "对应关系")))
    if check_label:
        return "verify_display_labels"
    return "inspect_compositing" if check_tone else ""


def evidence_hint(review: dict) -> str:
    """Standalone style diagnostic for a structured blocking finding."""
    return _ADVICE.get(_style_action(review), "")


def _region(defect: dict):
    """Hotspot numbers are reassigned each round. Never persist review text."""
    region = defect.get("region")
    category = defect.get("category")
    if (not isinstance(region, str) or len(region) > 256 or not isinstance(category, str)
            or category not in _LABELS or category in ("review", "reference_extent", "other")):
        return None
    name = " ".join(region.casefold().split())
    name = re.sub(r"^(?:[ht]\d+\b[\s:,-]*)+", "", name)
    if name in ("", "all", "global", "whole figure", "unknown", "n/a", "全图", "整体"):
        return None
    return category, sha256(name.encode()).digest()


def _row_anchor(region: str) -> str:
    """Recognize equivalent ordinal phrasings only for a single, direction-qualified row."""
    matches = re.findall(
        r"\brow\s*#?\s*(\d{1,5})(?![\w.–-])|\b(\d{1,5})(?:st|nd|rd|th)\s+(?:[a-z-]+\s+){0,2}row\b"
        r"|第\s*(\d{1,5})\s*行", region)
    direction = re.findall(r"\bfrom (?:the )?(top|bottom)\b|(从上|自上|从下|自下)", region)
    if (len(matches) != 1 or len(direction) != 1
            or re.search(r"\b(?:and|or|to)\s+#?\d|、|至第|\d\s*[-–]\s*\d", region)):
        return ""
    # Different named or numbered facets must never share a numerical anchor.
    if re.search(r"\b(?:panel|facet|subplot|subpanel)\s+[\w-]+|分面|子图", region):
        return ""
    origin = "top" if "".join(direction[0]) in {"top", "从上", "自上"} else "bottom"
    return f"{origin}:{''.join(matches[0])}"


def _source_question(defect: dict) -> bool:
    text = _text(defect)
    if re.search(r"source (?:data|table)|public (?:data|table)|wrong value|data mismatch|原表|源表|公开数据|数值不符",
                 text):
        return True
    return (defect.get("category") in ("tracks_and_layers_hierarchy", "annotations_and_significance")
            and bool(_row_anchor(defect["region"].casefold())
                     or re.search(r"\brow\s*#?\s*\d+\b|第\s*\d+\s*行", defect["region"].casefold()))
            and bool(re.search(r"missing|absent|extra|incorrect count|缺失|多出|计数不符", text)))


def _reversed_colors(metrics: dict) -> bool:
    """A relative ordering check tolerates unequal margins. It cannot prove a reflection."""
    centers = metrics.get("color_centers_pct_xy_from_top_left")
    if not isinstance(centers, dict):
        return False
    ref, gen = centers.get("reference"), centers.get("generated")
    if not isinstance(ref, dict) or not isinstance(gen, dict):
        return False
    colors = [k for k in ("red", "green", "blue", "cyan", "magenta", "yellow")
              if all(isinstance(p, list) and len(p) == 2 and
                     all(type(x) in (int, float) and 0 <= x <= 100 for x in p)
                     for p in (ref.get(k), gen.get(k)))]
    for axis in (0, 1):
        votes = []
        for a, b in combinations(colors, 2):
            x = ref[a][axis] - ref[b][axis]
            y = gen[a][axis] - gen[b][axis]
            if min(abs(x), abs(y)) >= 12:
                votes.append(x * y < 0)
        if len(votes) >= 3 and sum(votes) >= .8 * len(votes):
            return True
    return False


def _next_action(row: dict, previous: dict, review: dict, repeated: set, persistent: bool) -> str:
    """Choose one diagnostic only. This does not mutate a drawing or grant steps."""
    if not row["reported"]:
        return ""
    if "reference_extent" in row["reported"] or review.get("reference_extent") in ("incomplete", "uncertain"):
        return "verify_reference_extent"
    if "review" in row["reported"]:
        return "verify_review"
    defects = [d for d in review["blocking_defects"][:32] if isinstance(d, dict)]
    metrics = review.get("metrics")
    ring = metrics.get("ring_geometry") if isinstance(metrics, dict) else None
    interior = ring.get("interior") if isinstance(ring, dict) else None
    if (isinstance(interior, dict) and interior.get("check_missing_layer") is True
            and any(d.get("category") in {"tracks_and_layers_hierarchy", "color_palette_and_opacity",
                                          "global_orientation_and_geometry"}
                    and re.search(r"\b(?:chords?|ribbons?|connections?|links?|interior|blank|empty)\b|"
                                  r"连线|弦线|连接带|空白|空心|环内", _text(d), re.I) for d in defects)):
        return "verify_ring_interior"
    if (row.get("missing_annotation") and previous.get("missing_annotation")
            and previous.get("next_action") != "verify_annotation_basis"
            and "randomization" not in row["actions"]):
        return "verify_annotation_basis"
    if any(d.get("id") == "V_RADIAL_BANDS" for d in defects):
        return "restore_label_bands"
    fidelity = ring.get("fidelity") if isinstance(ring, dict) else None
    if (isinstance(fidelity, dict) and fidelity.get("warnings")
            and set(row["reported"]).intersection({"global_orientation_and_geometry",
                                                    "tracks_and_layers_hierarchy", "color_palette_and_opacity"})):
        return "verify_ring_structure"
    orientation = metrics.get("orientation") if isinstance(metrics, dict) else None
    if (isinstance(orientation, dict) and orientation.get("candidate") in ("left_right", "top_bottom", "both_axes")
            and any(d.get("category") == "global_orientation_and_geometry" and re.search(
                r"revers|invert|mirror|flip|upside.down|backward|颠倒|反向|镜像|倒置|方向相反", _text(d)) for d in defects)):
        return "verify_orientation"
    if (isinstance(metrics, dict) and _reversed_colors(metrics)
            and any(d.get("category") == "global_orientation_and_geometry" and re.search(
                r"\b(?:order|reversed?|left|right|flipped?|swapped?|opposite|inverted?|top|bottom)\b|"
                r"颠倒|反向|顺序|对调|左右|上下|相反", _text(d)) for d in defects)):
        return "verify_color_order"
    if ("labels_and_typography" in row["reported"]
            and _distributed_contacts(review.get("text_collision_audit"))):
        return "compare_radial_packing"
    if (row.get("ink_contacts") and "labels_and_typography" in row["reported"]
            and not sum(row.get("overlap_clip", ()))):
        return "verify_glyph_clearance"
    if sum(row.get("overlap_clip", ())):
        radial = review["text_collision_audit"].get("radial_capacity")
        if isinstance(radial, dict) and radial.get("systemic_crowding") is True:
            return "verify_radial_capacity"
        if ("compare_layouts" in row["actions"] and "overlap_clip" in previous
                and sum(row["overlap_clip"]) >= sum(previous["overlap_clip"])):
            return "inspect_label_bounds"
        return "compare_label_layouts"
    typography = metrics.get("equal_width_typography") if isinstance(metrics, dict) else None
    if isinstance(typography, dict) and not repeated:
        count, ratio = typography.get("unique_matches"), typography.get("median_ratio")
        if (type(count) is int and count > 0 and type(ratio) in (int, float) and 0 < ratio < float("inf")
                and any(d.get("category") == "labels_and_typography" and re.search(
                    r"size|smaller|larger|tiny|text height|字号|字高|过大|过小", _text(d)) for d in defects)):
            return "verify_type_scale"
    if repeated:
        if any(_region(d) in repeated and _source_question(d) for d in defects):
            return "trace_render_path" if review.get("table_witness") else "verify_source_mapping"
        if "execute" not in row["actions"]:
            return "verify_render_path"
        if persistent and previous.get("next_action") in ("isolate_render_variable", "trace_render_path"):
            return "trace_render_path"
        return "isolate_render_variable"
    return _style_action(review)


def _ink_ratios(metrics):
    """Keep size and ink density separate when comparing consecutive blocked revisions."""
    ring = metrics.get("ring_geometry") if isinstance(metrics, dict) else None
    samples = ring.get("equal_width_ink") if isinstance(ring, dict) else None
    if not isinstance(samples, dict):
        return {}
    result = {}
    for key, field in (("opening_bands", "darkness_density"), ("outer_gray_fragments", "mean_darkness_in_box")):
        pair = samples.get(key)
        if not (isinstance(pair, dict) and all(isinstance(pair.get(k), dict) for k in ("generated", "reference"))):
            continue
        gen, ref = pair["generated"], pair["reference"]
        if all(type(side.get(f)) in (int, float) and 0 < side[f] <= bound
               for side in (gen, ref) for f, bound in (("tangential_px", 32), (field, 1))):
            ratios = [gen[k]/ref[k] for k in ("tangential_px", field)]
            if all(.2 <= r <= 5. for r in ratios):
                result[key] = [round(v, 2) for v in ratios]
    return result


def _spacing_hint(coverage) -> str:
    vector = coverage.get("pdf_cell_allocation") if isinstance(coverage, dict) else None
    if not isinstance(vector, dict):
        return ""
    gaps = vector.get("group_gap_by_side_deg")
    term = vector.get("unequal_spacing_term_deg")
    if (isinstance(gaps, list) and len(gaps) == 2 and type(term) in (int, float)
            and .1 <= abs(term) <= 180 and all(type(v) in (int, float) and 0 < v < 90 for v in gaps)):
        return (f"PDF 两侧组间距分别约 {gaps[0]:g}° 和 {gaps[1]:g}°，相对统一间距额外改变开口角距 "
                f"{term:+g}°。检查原方法是否允许两侧不同。若原来等距，恢复同一规则，保留由成员数和组数"
                "造成的偏移。不要为对齐开口调整分隔宽度。")
    offset = vector.get("observed_offset_from_opposite_deg")
    residual = vector.get("residual_deg")
    if (gaps is None and vector.get("count_partition") in ("positive_first", "nonpositive_first")
            and type(offset) in (int, float) and 1 <= abs(offset) <= 65
            and type(residual) in (int, float) and abs(residual) <= .1):
        return (f"本稿两个开口相对正对位置偏 {offset:+g}°，当前两侧成员及组数按统一间距可解释。"
                "核实分组、起点、权重和间距。规则一致时保留偏移，不要单独转动或拉伸一侧。")
    return ""


def _order_hint(result, coverage) -> str:
    """Separate count-driven bank positions from the layout within a bank."""
    advice = result.get("endpoint_order_review")
    if not isinstance(advice, dict) or advice.get("priority_supplied") is not False:
        return ""
    ends = coverage.get("endpoint_allocation") if isinstance(coverage, dict) else None
    if not isinstance(ends, dict) or "source_arcs_in_supplied_order" in ends:
        return ""
    layout = ends.get("declared_layout")
    space = ends.get("unlinked_space")
    if not isinstance(layout, dict) or not isinstance(space, dict):
        return ""
    count, items = layout.get("source_arcs"), layout.get("item_slots")
    trailing = space.get("trailing_only")
    if (any(type(v) is not int for v in (count, items, trailing))
            or not 1 <= trailing <= count <= 24 or not 0 < items <= 8000
            or layout.get("matching_source_arcs") != count or layout.get("matching_item_slots") != items):
        return ""
    offset = layout.get("departure_from_180_deg")
    offset = offset.get("combined") if isinstance(offset, dict) else None
    geometry = (f"当前计数与间距解释了两个开口相对正对位置的 {offset:+g}° 偏移。"
                if type(offset) in (float, int) and .1 <= abs(offset) < 180 else "")
    return (geometry + f"另有 {trailing} 段来源弧把未连接的空间全留在末端。"
            "这与开口角距是两个问题。先核实已读绘图调用的不可见占位、排序参数及传入行序。"
            "适用时用 configure_membership_chords(native_order=...) 在本次数据上计算两端和叠绘顺序，"
            "再重绘评审。不能靠视觉猜测留白比例。")


def _dominant_print_size(audit, labels):
    """Summarize a majority text size on a known page, without inferring text identity."""
    fit = audit.get("print_fit")
    if not isinstance(fit, dict) or labels < 40:
        return None
    page, sizes = fit.get("page_mm"), fit.get("common_label_sizes")
    if (not isinstance(page, list) or len(page) != 2
            or not all(type(v) in (int, float) and 0 < v <= 5000 for v in page)
            or not isinstance(sizes, list) or not sizes or not isinstance(sizes[0], dict)):
        return None
    n, pt = sizes[0].get("count"), sizes[0].get("native_pt")
    if type(n) is int and labels / 2 < n <= labels and type(pt) in (int, float) and 0 < pt <= 500:
        return tuple(page), pt
    return None


@dataclass
class RevisionMemory:
    """A fresh, file-bound review is the only source of a new observation."""

    _reference: str = ""
    _rows: deque = field(default_factory=lambda: deque(maxlen=4), repr=False)
    _regions: deque = field(default_factory=lambda: deque(maxlen=4), repr=False)
    _source_rows: deque = field(default_factory=lambda: deque(maxlen=4), repr=False)
    _actions: set[str] = field(default_factory=set, repr=False)
    _last_preflight: tuple[int, int, tuple | None] | None = field(default=None, repr=False)
    _order_noted: bool = field(default=False, repr=False)

    def preflight_hint(self, result: dict) -> str:
        """Compare consecutive generated PDFs, never infer that a label must be present."""
        current = result.get("pdf_preflight")
        if result.get("ok") is not True or not isinstance(current, dict):
            return ""
        previous, self._last_preflight = self._last_preflight, None
        values = tuple(current.get(k) for k in ("total_labels", "collision_count", "clipped_count"))
        if current.get("available") is not True or any(type(n) is not int or n < 0 for n in values):
            return ""
        count, overlap, clipped = values
        self._last_preflight = count, overlap + clipped, _dominant_print_size(current, count)
        coverage = current.get("membership_coverage")
        order = "" if self._order_noted else _order_hint(result, coverage)
        if order:
            self._order_noted = True
        repeat = current.get("repeated_ink_contacts")
        repeated = ""
        if (isinstance(repeat, dict) and type(repeat.get("same_type_and_size_pairs")) is int
                and 2 <= repeat["same_type_and_size_pairs"] <= 8
                and type(repeat.get("median_size_pt")) in (int, float)
                and 0 < repeat["median_size_pt"] < 500):
            repeated = (f"与上次退回稿相比，抽查到 {repeat['same_type_and_size_pairs']} 对名称仍相碰，"
                        f"字体和实测字号未变，中位数 {repeat['median_size_pt']:g} 磅。核查字号下限及设备取整。"
                        "保持原图行数，先试排文字检查笔画。circlize 单格单名可用 "
                        "# @plotxy-include radial-labels 的 circos_label_row 在原轨道排字。")
        return (order + self._label_hint(result, current, previous, count, overlap, clipped)
                + repeated + _spacing_hint(coverage))

    @staticmethod
    def _label_hint(result, current, previous, count, overlap, clipped):
        capacity = current.get("radial_capacity")
        coverage = current.get("membership_coverage")
        # Exact exported slots take precedence. Without them the raster test
        # is conditional and can only ask for a check of the actual mapping.
        if isinstance(coverage, dict):
            placed = coverage.get("angular_alignment")
            if isinstance(placed, dict):
                measured, inside = (placed.get(k) for k in ("name_rays_measured", "name_rays_in_own_slot"))
                if (type(measured) is int and type(inside) is int and 12 <= measured <= 8000
                        and 0 <= inside < measured):
                    return (f"本稿 {measured} 个可测名称中，{measured-inside} 个基线未指向自己的导出格。"
                            "先核实表、图及名称键是否一致。保留格中心角与原图的行数和起排线，"
                            "同时检查组合标注。不要通过移动文字到隔壁格子来消除相交。")
            vector = coverage.get("pdf_cell_allocation")
            vector = vector if isinstance(vector, dict) else {}
            occupied = vector.get("radial_occupancy")
            if isinstance(occupied, dict) and not isinstance(placed, dict):
                cells, seen, measured = (occupied.get(k) for k in (
                    "cells", "cells_with_possible_ray", "measured_names"))
                if (all(type(v) is int for v in (cells, seen, measured))
                        and 24 <= cells == measured <= 3000 and 0 <= seen < .95*cells):
                    probe = vector.get("angle_convention_probe")
                    if (isinstance(probe, dict) and probe.get("hypothetical_aligned") == cells
                            and probe.get("transform") == "(90 - angle) modulo 360"):
                        return (f"当前 PDF 至少 {cells-seen}/{cells} 格没有名称基线指向。仅对文字试算 "
                                f"(90 - 角度) %% 360 后，按本稿分组顺序可有 {cells}/{cells} 格对齐。"
                                "先排查数学角与从正上方顺时针方位是否重复换算。circlize 的角度可直接传给 "
                                "radial_labels 的 theta。该结果是假设，检查实际锚点和引线，保留数据及扇区，"
                                "修正代码后重绘并核对名称和标注。")
                    return (f"同一份 PDF 的 {cells} 个格子中，至少 {cells-seen} 个没有任何名称基线指向。"
                            "这只说明排布需核查，不能据此判断缺数据。检查是否有引线、共享标签或非径向标注。"
                            "若名称应逐格对应，固定格中心角，按原图比较起排位置和实际笔画间距。")
            inferred = vector.get("conditional_name_alignment") or coverage.get("conditional_grid_alignment")
            if isinstance(inferred, dict):
                n, fits, aligned = (inferred.get(k) for k in (
                    "measured_names", "ordered_pattern_fits", "best_rays_over_cells"))
                pitch, drift = (inferred.get(k) for k in ("median_slot_step_deg", "best_median_offset_deg"))
                if (all(type(v) is int for v in (n, fits, aligned)) and 24 <= n <= 3000
                        and 1 <= fits <= n and 0 <= aligned < .9 * n
                        and all(type(v) in (int, float) for v in (pitch, drift)) and 0 < pitch <= drift <= 180):
                    return (f"本稿若每个名称对应一格、同一方向组合连续且阅读顺序一致，"
                            f"在所有符合分组的排法中最多 {aligned}/{n} 个文字方向对准格子。"
                            f"偏移中位数约 {drift:g}°，相邻格距约 {pitch:g}°。"
                            "先核实本稿实际格中心、组序与文字角度，排除引线或其他标注规则。"
                            "若错位，固定格中心角，保留原图的行数和对齐方式。不要按原图增删数据。"
                            "有可兼容的等权双向成员结构时可在独立目录试排 configure_membership_chords。")
        if previous and overlap + clipped >= max(20, 4 * previous[1], count // 4):
            now = _dominant_print_size(current, count)
            then = previous[2]
            comparable = (then and now and then[0] == now[0] and abs(count - previous[0]) <= .05 * previous[0])
            if comparable and now[1] >= then[1] * 1.15:
                return (f"纸面尺寸相同，检测到的文字段 {previous[0]} → {count}，"
                        f"最常见字号 {then[1]:g} → {now[1]:g} pt，文字相交与裁切从 {previous[1]} 增至 "
                        f"{overlap+clipped}。先核对两稿内容和实际字号。检查入口配置、封装函数显式传参是否"
                        "覆盖了修改的默认值，及设备是否对字号取整。按实际生效的参数重绘并预检，再送审。")
            if count == previous[0]:
                return (f"两稿检测到的文字段数量相同，文字相交和裁切合计从 {previous[1]} 增至 {overlap+clipped}。"
                        "先核对文字内容、输入和画布是否一致。若是相同输入的排版退步，参考上次已评审的代码重新修订。"
                        "保留确有依据的修改，用 compare_label_layouts 在工作区比较，再渲染和正式评审。")
        if (not previous and isinstance(capacity, dict) and isinstance(coverage, dict)
                and coverage.get("link_coordinates_checked") is False and overlap >= 20
                and type(capacity.get("tight_neighbors_if_one_row")) is int
                and capacity["tight_neighbors_if_one_row"] >= 20):
            return ("当前 PDF 有较多文字相交，估算的单排空间也紧张。先正式评审，按原图行数试排并核对字距。"
                    "若为双向成员弦图且符合等权条件，可用 configure_membership_chords(trial_only=true) "
                    "在相同输入上对照排版。核实名称是否仍在各自角度内，不要把输入数量当成已绘数量。")
        layers = result.get("layer_evidence")
        suppressed = layers.get("suppressed_for_layout") if isinstance(layers, dict) else None
        if isinstance(suppressed, list):
            for item in suppressed:
                if not isinstance(item, dict):
                    continue
                n, lost = item.get("rows"), item.get("hidden_for_layout")
                if type(n) is not int or type(lost) is not int or not 10 <= lost <= n or lost * 4 < n:
                    continue
                info = (f"结果表中 {n} 项有 {lost} 项因排版被隐藏。核对原图和标注规则，"
                        "把主动筛选与空间不足分开统计。若应当保留，先用同一批数据对照试排，核对实际覆盖率。")
                if current.get("radial_capacity"):
                    info += ("环形标注可参考 radial_layout 中的实测布局方法。若满足双向成员关系，"
                             "可用 configure_membership_chords(trial_only=true) 在独立目录比较布局。")
                return info
        if not previous:
            return ""
        old, errors = previous[:2]
        if errors <= overlap + clipped or old - count < 10 or count * 4 > old * 3:
            return ""
        return (f"连续两份生成 PDF 的可检测标签从 {old} 降至 {count}，重叠与裁切合计从 {errors} 降至 "
                f"{overlap + clipped}。先按当前原图核实标注范围与普通标签是否仍可见。检查过滤、仅显示高亮项、"
                "文字转路径和裁区变化。计数不能证明缺字或修复成功。勿为消除重叠而隐藏应保留的标签。")

    def note(self, tool: str, result: dict):
        if result.get("ok") is not True:
            return
        if tool == "write_job_file" and result.get("bytes_written"):
            self._actions.add("write")
        elif tool == "run_job_script":
            self._actions.add("execute")
            if result.get("pdf_preflight"):
                self._actions.add("pdf_preflight")
        elif tool == "compare_label_layouts":
            self._actions.add("compare_layouts")
        elif tool == "randomize_membership_patterns":
            self._actions.add("randomization")
        elif tool == "configure_membership_chords":
            self._actions.add("write")

    def record(self, reference: str, review: dict, step: int):
        if not reference or reference != self._reference:
            self._rows.clear()
            self._regions.clear()
            self._actions.clear()
            self._reference = reference
            self._source_rows.clear()
        if not reference:
            return
        categories = set()
        defects = review.get("blocking_defects")
        if not isinstance(defects, list):
            self._rows.clear()
            self._regions.clear()
            self._source_rows.clear()
            self._actions.clear()
            return
        for item in defects:
            category = item.get("category") if isinstance(item, dict) else None
            categories.add(category if isinstance(category, str) and category in _LABELS else "other")
        row = {"step": step, "reported": sorted(categories), "actions": sorted(self._actions)}
        if ("labels_and_typography" in categories and review.get("reference_extent") == "complete"
                and (ratios := _ink_ratios(review.get("metrics")))):
            row["ink_ratios"] = ratios
        for defect in defects[:32]:
            if not isinstance(defect, dict) or defect.get("category") != "annotations_and_significance":
                continue
            observation = defect.get("generated_observation")
            if isinstance(observation, str) and re.search(
                    r"\b(?:absent|omitted|missing|lacks?|not (?:shown|visible|displayed|drawn|rendered)|"
                    r"(?:no|without) (?:(?:any|corresponding|visible|statistical|significance|external|outer) ){0,3}"
                    r"(?:stars?|asterisks?|markers?|annotations?|significance|ns|p[- ]?values?))\b|"
                    r"缺少|缺失|未(?:显示|绘制|标注|画出|出现)|漏标|没有(?:显示|绘制|可见的?)?(?:星号|显著性|标注)",
                    observation[:800], re.I):
                row["missing_annotation"] = True
                break
        audit = review.get("text_collision_audit")
        if (contacts := radial_ink_count(audit)) is not None:
            row["ink_contacts"] = contacts
        if isinstance(audit, dict) and audit.get("available") is True:
            values = [audit.get(key) for key in ("collision_count", "clipped_count")]
            if all(type(n) is int and n >= 0 for n in values):
                row["overlap_clip"] = values
        score = review.get("overall_score")
        if type(score) in (float, int) and 0 <= score <= 100:
            row["score"] = score
        if self._rows:
            previous = set(self._rows[-1]["reported"])
            row.update(repeated=sorted(categories & previous), added=sorted(categories - previous),
                       unreported=sorted(previous - categories))
        regions = {_region(item) for item in defects[:32] if isinstance(item, dict)} - {None}
        repeated = regions & self._regions[-1] if self._regions else set()
        if repeated:
            row["same_region"] = sorted({category for category, _ in repeated})
        persistent = len(self._regions) > 1 and bool(repeated & self._regions[-2])
        action = _next_action(row, self._rows[-1] if self._rows else {}, review, repeated, persistent)
        # An ordinal can identify a row to cross-check, never establish that two
        # observations concern the same mark or that the drawing is correct.
        ranks = {(item["category"], anchor) for item in defects[:32]
                 if isinstance(item, dict) and _region(item) and _source_question(item)
                 and (anchor := _row_anchor(item["region"].casefold()))}
        if (self._source_rows and ranks & self._source_rows[-1] and action in {
                "", "inspect_compositing", "verify_render_path", "isolate_render_variable"}):
            action = "trace_render_path" if review.get("table_witness") else "verify_source_mapping"
        self._source_rows.append(ranks)
        if action:
            row["next_action"] = action
        self._regions.append(regions)
        self._rows.append(row)
        self._actions.clear()

    def replace_latest(self, reference: str, review: dict, step: int):
        """Attach an evidence-only verdict to its render, without claiming a redraw."""
        if not self._rows or not reference or reference != self._reference:
            return
        pending = self._actions
        self._actions = set(self._rows.pop()["actions"])
        self._regions.pop()
        self._source_rows.pop()
        try:
            self.record(reference, review, step)
        finally:
            self._actions = pending

    def snapshot(self):
        return list(self._rows)

    def hint(self) -> str:
        if not self._rows:
            return ""
        row = self._rows[-1]
        if not row["reported"]:
            return ""
        def names(key):
            return "、".join(_LABELS[k] for k in row.get(key, ())) or "无"

        advice = _ADVICE.get(row.get("next_action"), "")
        if "ink_ratios" in row:
            prior = self._rows[-2].get("ink_ratios", {}) if len(self._rows) >= 2 else {}
            ratios = []
            for k, values in row["ink_ratios"].items():
                name = "开口外长文字" if k == "opening_bands" else "外缘灰色笔画"
                before = str(prior[k]) + "→" if k in prior and prior[k] != values else ""
                ratios.append(f"{name}{before}{values}")
            advice += ("等宽图上[切向高度比, 墨色密度比]，复现图除以原图，" + "，".join(ratios)
                       + "。先用局部图核实取样位置。字号、字形宽度、深浅和数据密度分开判断。")
        if row.get("ink_contacts"):
            advice = f"本轮检测到 {row['ink_contacts']} 对环周字形接触，需核对笔画。" + advice
        if len(self._rows) < 2:
            return f"同一参考图最近报告的阻断类别为{names('reported')}。" + advice
        previous = self._rows[-2]
        text = (f"同一参考图连续两版均报告{names('repeated')}，新增{names('added')}，"
                f"本轮未报{names('unreported')}。未报不能证明已修复。")
        if "overlap_clip" in previous and "overlap_clip" in row:
            text += f"实测重叠和裁切由{previous['overlap_clip']}变为{row['overlap_clip']}。"
        if row["repeated"] and "execute" in row["actions"]:
            text += "已执行脚本，仍有同类问题。"
        if row.get("same_region"):
            text += f"两版标注在同一区域的类别为{names('same_region')}。"
        elif row["repeated"] and not advice:
            text += "同类问题可能位于不同区域，先定位再决定是否换修法。"
        return text + advice
