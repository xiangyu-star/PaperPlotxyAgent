"""Short, reference-scoped observations for the next drawing decision."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field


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


@dataclass
class RevisionMemory:
    """A fresh, file-bound review is the only source of a new observation."""

    _reference: str = ""
    _rows: deque = field(default_factory=lambda: deque(maxlen=4), repr=False)
    _actions: set[str] = field(default_factory=set, repr=False)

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

    def record(self, reference: str, review: dict, step: int):
        if not reference or reference != self._reference:
            self._rows.clear()
            self._actions.clear()
            self._reference = reference
        if not reference:
            return
        categories = set()
        defects = review.get("blocking_defects")
        if not isinstance(defects, list):
            self._rows.clear()
            self._actions.clear()
            return
        for item in defects:
            category = item.get("category") if isinstance(item, dict) else None
            categories.add(category if isinstance(category, str) and category in _LABELS else "other")
        row = {"step": step, "reported": sorted(categories), "actions": sorted(self._actions)}
        audit = review.get("text_collision_audit")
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
        self._rows.append(row)
        self._actions.clear()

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

        if len(self._rows) < 2:
            return f"同一参考图最近报告的阻断类别为{names('reported')}。"
        previous = self._rows[-2]
        text = (f"同一参考图连续两版均报告{names('repeated')}，新增{names('added')}，"
                f"本轮未报{names('unreported')}。未报不能证明已修复。")
        if "overlap_clip" in previous and "overlap_clip" in row:
            text += f"实测重叠和裁切由{previous['overlap_clip']}变为{row['overlap_clip']}。"
        if row["repeated"] and "execute" in row["actions"]:
            text += "已执行脚本，仍有同类问题。核对是否在同一区域，测量变动后再选择不同修法。"
        elif row["repeated"]:
            text += "先确认默认入口实际使用了修改后的配置和脚本。"
        if row["added"]:
            text += "复核新增项是否由上次修改引起，保留其他已验证的图层。"
        return text
