"""Bounded, evidence-driven step allocation for a single pipeline invocation."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from hashlib import sha256
import json
import re

from agent.revision_memory import RevisionMemory, radial_ink_count


PREVIEW_PNG = "example_output/preview.png"
PREVIEW_PDF = "example_output/preview.pdf"
REFERENCE_PNG = "figure_ref/original_figure.png"
_REVIEW_PATH = re.compile(
    r"(?:^|/)(jobs/[^/]+/_work/visual_audit/round_(\d+)/critique_round_\2\.json)$")


def _review_path(path) -> str:
    # Reads return absolute paths, while search results are project relative.
    match = _REVIEW_PATH.search(str(path).replace("\\", "/"))
    return match[1] if match else ""


def _readable_script(path) -> str:
    """Match a script inside the current task's work directory, never package outputs."""
    path = str(path).replace("\\", "/")
    match = re.search(r"(?:^|/)(jobs/[^/]+/_work/(?:[^/]+/)*[^/]+\.(?:[rR]|py))$", path)
    if match and not {".", ".."}.intersection(match[1].split("/")):
        return match[1]
    return ""


# Per-stage extension size, stage ceiling for allocating repairs, later-stage reserve.
WINDOWS = {
    "stage1_discovery": (5, 35, 58),
    "stage2_reconstruction": (10, 80, 34),
    "stage3_manuals": (8, 50, 14),
    "stage4_audit_release": (6, 40, 0),
}


def _text_measurement(audit: dict) -> tuple[int, ...] | None:
    """Only compare complete measurements. Include ink when the document supports it."""
    if (not isinstance(audit, dict) or audit.get("available") is not True
            or audit.get("internal_clip_check_complete") is not True or audit.get("internal_clip_warnings")):
        return None
    counts = (audit.get("collision_count"), audit.get("clipped_count"), audit.get("total_labels"))
    if any(type(v) is not int or v < 0 for v in counts) or not counts[2]:
        return None
    ring = audit.get("radial_capacity")
    if not ring:
        return (*counts, 0, 0)
    ink = ring.get("ink") if isinstance(ring, dict) else None
    if (not isinstance(ink, dict) or ink.get("available") is not True or ink.get("partial_coverage")
            or type(ink.get("contact_count")) is not int or ink["contact_count"] < 0
            or type(ink.get("label_count")) is not int or ink["label_count"] <= 0):
        return None
    return (*counts, ink["contact_count"], ink["label_count"])


def edge_overflow(audit: dict) -> dict:
    """A small, one-sided overrun in real points. Do not infer a plot-coordinate offset."""
    text = _text_measurement(audit)
    if not text or text[0] or text[3] or not 1 <= text[1] <= 6:
        return {}
    rows = audit.get("clipped_labels")
    if not isinstance(rows, list) or len(rows) != text[1]:
        return {}
    common, margin = None, 0.0
    for row in rows:
        if not isinstance(row, dict):
            return {}
        edge, pt, font = (row.get(k) for k in ("edge", "ink_beyond_pt", "font_size"))
        if (edge not in ("left", "right", "top", "bottom") or common and edge != common
                or type(pt) not in (float, int) or type(font) not in (float, int)
                or not 0 < font <= 200 or not 0 < pt <= min(12, font)
                or row.get("edge_depths_pt") != {edge: pt}):
            return {}
        common, margin = edge, max(margin, pt)
    return {"edge": common, "clipped": text[1], "max_ink_beyond_pt": margin}


@dataclass
class StepBudget:
    """One step is one planner turn. Completion summaries also consume a step."""

    limit: int = 160
    used: int = 0
    stage: str = ""
    stage_start: int = 0
    events: list[dict] = field(default_factory=list)
    _seen: set[str] = field(default_factory=set)
    _recent: set[str] = field(default_factory=set)
    _review_lines: OrderedDict = field(default_factory=OrderedDict, repr=False)
    _idle: int = 0
    _paused_read: str = ""
    _resume_after: int = 0
    _script_search: tuple[str, int] = ("", 0)
    _labels: list[tuple[int, int]] = field(default_factory=list)
    _text_baseline: tuple[str, tuple[int, ...]] | None = None
    _type_scores: list[float] = field(default_factory=list)
    _layer_revisions: set[str] = field(default_factory=set)
    _reviewed_candidate: tuple[str, str, str] | None = None
    _reviewed_candidates: set[tuple[str, str, str]] = field(default_factory=set)
    _trial_extensions: set[tuple[str, str, str]] = field(default_factory=set, repr=False)
    _table_reviewed: bool = False
    resumed_review_pairs: set[tuple[str, str]] = field(default_factory=set, repr=False)
    _last_review: tuple[str, float, int] | None = None
    _progress_reason: str = ""
    _borrowed: bool = False
    _final_check_ready: bool = False
    _baselines: set[str] = field(default_factory=set)
    review_unavailable: bool = False
    last_completed_check: int = 0
    revisions: RevisionMemory = field(default_factory=RevisionMemory, repr=False)

    def __post_init__(self):
        if self.limit < 1:
            raise ValueError("max_pipeline_steps must be positive")

    def start_stage(self, name: str):
        self.stage = name
        self.stage_start = self.used
        self._seen.clear()
        self._recent.clear()
        self._review_lines.clear()
        self._idle = 0
        self._paused_read = ""
        self._resume_after = 0
        self._script_search = ("", 0)
        self._labels.clear()
        self._text_baseline = None
        self._type_scores.clear()
        self._layer_revisions.clear()
        self._reviewed_candidate = None
        self._reviewed_candidates.clear()
        self._trial_extensions.clear()
        self._table_reviewed = False
        self.resumed_review_pairs.clear()
        self._last_review = None
        self._progress_reason = ""
        self._borrowed = False
        self._final_check_ready = False
        self._baselines.clear()
        self.review_unavailable = False
        self.last_completed_check = 0
        self.revisions = RevisionMemory()

    @property
    def remaining(self):
        return self.limit - self.used

    def take(self):
        if self.remaining <= 0:
            return False
        self.used += 1
        return True

    def summary(self):
        return {"limit": self.limit, "used": self.used, "remaining": self.remaining,
                "stage_steps": self.used - self.stage_start, "events": list(self.events),
                "revisions": self.revisions.snapshot()}

    def before_first_render(self, *, has_reference: bool, has_input: bool, has_preview: bool) -> str:
        """Request concrete missing artifacts once, without forcing a choice of data source."""
        if self.stage != "stage2_reconstruction" or has_preview or self._reviewed_candidate:
            return ""
        elapsed = self.used - self.stage_start
        action = ""
        if elapsed >= 8 and not has_reference:
            action = "inspect_source_extent"
            hint = ("先核对本题完整图件和目标范围。已有原图时优先把目标裁片单独写到 "
                    "package/figure_ref/original_figure.png，下一轮查看实图。"
                    "整张 PNG/JPEG 可用 read_local_file 查看，不必反复试 OCR 或输出字符画。")
        elif elapsed >= 14 and has_reference and not has_input:
            action = "verify_drawing_input"
            hint = ("已有目标裁片。对照来源交接，先写并运行最小的数据整理脚本，核对输出的分组、数量与顺序。"
                    "如果仍缺少关键对象，只核实会影响本图的具体缺项，保留无法重算的边界。")
        elif elapsed >= 20 and has_reference and has_input:
            action = "render_verified_layers"
            hint = ("已具备参考裁片和输入文件。先核实输入，再执行已确认图层的参数化绘图并复核。"
                    "若有未完成的脚本，先补全并运行。不要反复检索同一套来源。")
        if not action or any(e.get("event") == action for e in self.events):
            return ""
        self.events.append({"stage": self.stage, "step": self.used, "event": action})
        return hint

    def observe_read(self, observation: str) -> bool | None:
        """Did a read expose new numbered lines, even when request ranges change?

        Ordinary files retain only hashes. The small review cache also knows
        which search fragments have already appeared in a numbered read.
        """
        try:
            result = json.loads(observation)
        except (TypeError, ValueError):
            return None
        if not isinstance(result, dict) or not result.get("file_path") or not result.get("content"):
            return None
        if not isinstance(result["content"], str):
            return None
        prefix = str(result["file_path"]) + "\0"
        lines = result["content"].splitlines()
        keys = {sha256((prefix + line).encode()).hexdigest() for line in lines}
        receipt = _review_path(result["file_path"]) or _readable_script(result["file_path"])
        if receipt:
            for line in lines:
                number, sep, body = line.partition(": ")
                if sep and number.isdecimal() and len(number) <= 9:
                    self._remember_review_line((receipt, int(number)), body)
        if not keys:
            return None
        fresh = not keys.issubset(self._recent)
        self._recent.update(keys)
        return fresh

    def _remember_review_line(self, key, text):
        if len(text) > 2048:
            self._review_lines.pop(key, None)
            return
        self._review_lines[key] = text
        self._review_lines.move_to_end(key)
        if len(self._review_lines) > 512:
            self._review_lines.popitem(last=False)

    def observe_search(self, observation: str) -> bool | None:
        """A new query only counts if the returned source or review lines changed."""
        try:
            result = json.loads(observation)
        except (TypeError, ValueError, RecursionError):
            return None
        if not isinstance(result, dict) or result.get("ok") is not True:
            return None
        hits = result.get("hits")
        if not isinstance(hits, list) or not hits or len(hits) > 100:
            return None
        fresh = False
        for hit in hits:
            if not isinstance(hit, dict):
                return None
            path = _review_path(hit.get("file")) or _readable_script(hit.get("file"))
            number, text = hit.get("line"), hit.get("text")
            if not path or type(number) is not int or number < 1 or not isinstance(text, str):
                return None  # Mixed-source and inconclusive searches retain normal progress tracking.
            key = path, number
            previous = self._review_lines.get(key)
            # text_hits returns the full short line or a 260-character fragment.
            if previous == text or (len(text) == 260 and previous and text in previous):
                continue
            fresh = True
            self._remember_review_line(key, text)
        return fresh

    @staticmethod
    def repeated_review(calls: list[dict]) -> bool:
        return bool(calls) and all(
            call.get("new_lines") is False and (
                (call["tool"] == "search_workspace_text" and not _readable_script(
                    call.get("arguments", {}).get("rel_dir"))) or
                (call["tool"] == "read_local_file" and _review_path(call["arguments"].get("file_path"))))
            for call in calls)

    def paused_read(self) -> str:
        """Keep the complementary reader available and restore the tool after two turns."""
        if self.stage == "stage2_reconstruction" and self.used <= self._resume_after:
            return self._paused_read
        return ""

    def _focused_search(self, calls: list[dict]) -> int:
        """Count consecutive whole turns about one script, including batched queries."""
        previous, streak = self._script_search
        self._script_search = ("", 0)
        if self.stage != "stage2_reconstruction" or not calls:
            return 0
        paths = set()
        for call in calls:
            args = call.get("arguments")
            if (call.get("tool") != "search_workspace_text" or not isinstance(args, dict)
                    or type(call.get("new_lines")) is not bool):
                return 0
            paths.add(_readable_script(args.get("rel_dir")))
        if len(paths) != 1 or not (path := paths.pop()):
            return 0
        streak = streak + 1 if previous == path else 1
        self._script_search = (path, streak)
        return streak

    def inspected_script_ranges(self) -> str:
        """Summarize only the longest consecutive runs already returned to this planner."""
        path = self._script_search[0]
        numbers = sorted(i for (src, i), text in self._review_lines.items()
                         if src == path and len(text) < 260)
        runs = []
        for number in numbers:
            if runs and runs[-1][1] + 1 == number:
                runs[-1][1] = number
            else:
                runs.append([number, number])
        widest = sorted((r for r in runs if r[1] - r[0] >= 4), key=lambda r: r[0] - r[1])[:4]
        return ", ".join(f"{a}–{b}" for a, b in sorted(widest))

    def observe(self, calls: list[dict]) -> str:
        """Count repeated planner rounds, not the number of calls in a batch."""
        keys = set()
        for call in calls:
            key = json.dumps([call["tool"], call.get("arguments"), call.get("result_digest")],
                             sort_keys=True, ensure_ascii=False)
            keys.add(sha256(key.encode()).hexdigest())
        repeated_reads = bool(calls) and all(call.get("new_lines") is False for call in calls)
        self._idle = self._idle + 1 if repeated_reads or (keys and keys <= self._recent) else 0
        self._recent.update(keys)
        streak = self._focused_search(calls)
        # Small changes to search terms can alternate between old and new lines.
        # Intervene only on a fully redundant turn, leaving direct reads available.
        if streak >= 4 and self._idle == 1 and repeated_reads and not self.paused_read():
            self._paused_read, self._resume_after = "search_workspace_text", self.used + 2
            self.events.append({"stage": self.stage, "step": self.used, "event": "consolidate_script",
                                "turns": streak, "paused_reader": self._paused_read,
                                "resume_at": self._resume_after + 1})
            return "consolidate_script"
        if repeated_reads and self._idle == 1:
            return "reread"
        if self._idle in (3, 6):
            event = "pivot" if self._idle == 3 else "stalled"
            notice = {"stage": self.stage, "step": self.used, "event": event,
                      "tools": sorted({call["tool"] for call in calls})}
            # Do not interrupt discovery, mixed/new evidence, review reads, or ordinary execution.
            # The planner still has the returned lines, a second reader, and all execution tools.
            if (event == "pivot" and self.stage == "stage2_reconstruction" and repeated_reads
                    and len(notice["tools"]) == 1 and not self.paused_read()):
                reader = calls[0]["tool"]
                arg = {"search_workspace_text": "rel_dir", "read_local_file": "file_path"}.get(reader)
                if arg and all(_readable_script(c.get("arguments", {}).get(arg)) for c in calls):
                    self._paused_read, self._resume_after = reader, self.used + 2
                    notice.update(paused_reader=reader, resume_at=self._resume_after + 1)
            self.events.append(notice)
            return event
        return ""

    @staticmethod
    def _review_candidate(review: dict) -> tuple[str, str, str] | None:
        files = review.get("reviewed_files")
        if not review.get("ok") or review.get("reused_review") or not isinstance(files, dict):
            return None
        png = files.get(PREVIEW_PNG)
        if not png:
            return None
        return png, review.get("reviewed_pdf_content") or "", files.get(REFERENCE_PNG) or ""

    def fresh_review(self, review: dict) -> tuple[str, str, str] | None:
        candidate = self._review_candidate(review)
        return candidate if candidate not in self._reviewed_candidates else None

    def can_request_table_review(self) -> bool:
        """Show the optional evidence query only after an actionable review."""
        return bool(self.stage == "stage2_reconstruction" and self._reviewed_candidate
                    and all(self._reviewed_candidate) and not self._table_reviewed
                    and not self.review_unavailable
                    and any(row.get("reported") for row in self.revisions.snapshot()[-1:]))

    def defer_batch_probe(self) -> bool:
        """Protect the final repair window from a multi-render config sweep.

        Keep direct renders and layout comparisons available for diagnosis. A
        resolved review (including a table check) restores the sweep at once.
        """
        if (self.stage != "stage2_reconstruction" or self.review_unavailable
                or not self._reviewed_candidate or not all(self._reviewed_candidate)):
            return False
        chunk, _, _ = WINDOWS[self.stage]
        last = self.revisions.snapshot()[-2:]
        return (len(last) == 2 and all(row.get("reported") for row in last)
                and self.repair_window(chunk + 1) <= chunk)

    def observe_table_review(self, review: dict) -> bool:
        """Replace the latest finding once. Extra evidence is not a new rendering."""
        candidate = self._review_candidate(review)
        witness = review.get("table_witness")
        defects = review.get("blocking_defects")
        if (not self.can_request_table_review() or candidate != self._reviewed_candidate
                or not isinstance(witness, dict) or witness.get("ok") is not True
                or not isinstance(defects, list)):
            return False
        self._table_reviewed = True
        self._final_check_ready = False
        self._text_baseline = None
        self.revisions.replace_latest(candidate[2], review, self.used)
        self._progress_reason = ""
        # Do not compare two scores of the same rendering or grant a repair
        # window for a changed interpretation. The normal release gates still run.
        self._last_review = None
        self.events.append({"stage": self.stage, "step": self.used, "event": "table_review",
                            "blockers": len(defects)})
        return True

    def unfinished_redraw(self, files: dict[str, str]) -> bool:
        """Allow one final default render of a previously rejected, still visible pair."""
        if (self.stage != "stage2_reconstruction" or self.remaining < 1 or self.review_unavailable
                or not self._last_review or not self._last_review[2]
                or self.used - self.stage_start < WINDOWS[self.stage][1]
                or any(row.get("event") == "handoff_redraw" for row in self.events)):
            return False
        current = tuple(files.get(name) for name in (PREVIEW_PNG, PREVIEW_PDF, REFERENCE_PNG))
        return bool(all(current) and current == self._reviewed_candidate)

    def pending_revision(self, files: dict[str, str]) -> bool:
        """Review a fresh render, including the result of one last repair window."""
        if (self.stage != "stage2_reconstruction" or not self.remaining or self.review_unavailable
                or not (self._reviewed_candidate or self.resumed_review_pairs)
                or (self._reviewed_candidate and not all(self._reviewed_candidate))):
            return False
        candidate = tuple(files.get(name) for name in (PREVIEW_PNG, PREVIEW_PDF, REFERENCE_PNG))
        # The first automatic review can itself trigger the bounded repair.
        # Its verdict cannot cover the corrected files. Allow one further
        # handoff only after more planner work, with a new rendered PDF
        # or a corrected reference. A re-encoded bitmap alone is not a repair.
        handoffs = [i for i, event in enumerate(self.events) if event.get("event") == "handoff_review"]
        if handoffs:
            last = handoffs[-1]
            if (len(handoffs) >= 2 or self.events[last].get("outcome") != "REFINING"
                    or self.used <= self.events[last].get("step", self.used)
                    or any(pdf == candidate[1] and ref == candidate[2]
                           for _, pdf, ref in self._reviewed_candidates)):
                return False
        # Older receipts have PDF byte hashes only. Across restarts require a
        # changed PNG or reference, never a new PDF timestamp or a restored pair.
        return (all(candidate) and candidate not in self._reviewed_candidates
                and (candidate[0], candidate[2]) not in self.resumed_review_pairs)

    def reserve_first_revision(self, review: dict, turns_left: int) -> int:
        """Allocate one bounded repair window after the first actionable review."""
        if (self.stage != "stage2_reconstruction" or not self.fresh_review(review)
                or not review.get("blocking_defects")
                or any(row.get("event") == "first_revision" for row in self.events)):
            return 0
        # This uses the same spare window as layout repair. Never spend the
        # downstream manual/release reserve or the no-tool handoff step.
        chunk, ceiling, reserve = WINDOWS[self.stage]
        reserve = min(reserve, self.limit * reserve // 160)
        available = max(0, self.remaining - reserve - 1 - turns_left)
        normal = max(0, ceiling - (self.used - self.stage_start) - turns_left)
        grant = min(available, normal + (0 if self._borrowed else chunk),
                    max(0, 16 - turns_left), chunk)
        if grant > normal:
            self._borrowed = True
        self.events.append({"stage": self.stage, "step": self.used, "event": "first_revision",
                            "remaining_in_window": turns_left, "extra": grant})
        return grant

    def observe_layout(self, review: dict) -> str:
        """Detect label fixes that trade overlap for clipping or regress."""
        candidate = self.fresh_review(review)
        if self.stage != "stage2_reconstruction" or candidate is None:
            return ""
        if not self._reviewed_candidate or self._reviewed_candidate[2] != candidate[2]:
            self._labels.clear()
            self._type_scores.clear()
            self._layer_revisions.clear()
        # A different score for a replay cannot earn a progress extension.
        # Compare PDF content when available; two missing digests are not a match.
        unseen_render = ((candidate[0], candidate[2]) not in self.resumed_review_pairs
                         and not any(png == candidate[0] or (pdf and pdf == candidate[1])
                                     for png, pdf, _ in self._reviewed_candidates))
        complete_pair = all(candidate) and self._reviewed_candidate is not None and all(self._reviewed_candidate)
        self._reviewed_candidate = candidate
        self._reviewed_candidates.add(candidate)
        self._table_reviewed = bool(review.get("table_witness"))
        self._idle = 0
        self.review_unavailable = False
        self.revisions.record(candidate[2], review, self.used)
        # A corrected track, scale or legend can still need one more pass after
        # the text reaches zero collisions. Compare only the same reference.
        previous_review = self._last_review
        overall = review.get("overall_score")
        defects = review.get("blocking_defects") or []
        self._last_review = None
        self._progress_reason = ""
        if (candidate[2] and type(overall) in (float, int) and 0 <= overall <= 100
                and isinstance(defects, list)):
            self._last_review = (candidate[2], overall, len(defects))
            if unseen_render and previous_review and previous_review[0] == candidate[2] and defects:
                _, old_score, old_count = previous_review
                if (overall >= old_score and len(defects) < old_count
                        or overall >= old_score + 4 and len(defects) <= old_count):
                    self._progress_reason = "visual_progress"
                elif complete_pair and 0 < old_score - overall <= 1 and len(defects) < old_count:
                    # Require measured text audits on both revisions. This permits
                    # one more repair, never a change to the release verdict.
                    rows = self.revisions.snapshot()
                    if (len(rows) >= 2 and "overlap_clip" in rows[-2]
                            and rows[-1].get("overlap_clip") == [0, 0]):
                        self._progress_reason = "fewer_blockers"
        # A style-only edit cannot restore structure lost during extraction.
        # Ask for source-to-plot diagnostics once, without adding calls or steps.
        layer_issue = any(isinstance(item, dict) and item.get("category") in {
            "color_palette_and_opacity", "tracks_and_layers_hierarchy"
        } for item in defects)
        new_render = candidate[0] not in self._layer_revisions
        if candidate[2] and layer_issue:
            self._layer_revisions.add(candidate[0])
        else:
            self._layer_revisions.clear()
        audit = review.get("text_collision_audit") or {}
        prior_text = self._text_baseline
        self._text_baseline = None
        record = review.get("visual_candidate")
        digest = record.get("input_sha256") if isinstance(record, dict) else None
        measured = _text_measurement(audit)
        self._final_check_ready = False
        if (unseen_render and defects and measured and review.get("reference_extent") == "complete"
                and isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest)):
            self._text_baseline = digest, measured
            # A fresh, complete review can surface one remaining style or
            # mapping question just as the shared repair allowance ends.
            # Eligibility is evidence to keep working, never a pass.
            self._final_check_ready = bool(
                complete_pair and prior_text and prior_text[0] == digest
                and previous_review and previous_review[0] == candidate[2]
                and self._last_review and self._last_review[2] == 1
                and self._last_review[1] >= max(85, previous_review[1])
                and (previous_review[2] > 1 or self._last_review[1] > previous_review[1])
                and not any(measured[i] for i in (0, 1, 3))
                and all(measured[i] >= prior_text[1][i] for i in (2, 4))
                and not review.get("invalid_review_fields")
                and record.get("regressions") == [] and review.get("convergence_status") == "REFINING")
            # When every measured text fault clears, the critic can still
            # score the same remaining visual dimensions differently. Keep the
            # existing spare window if blockers strictly shrink without a
            # new category. This never changes the review or the release gate.
            if (complete_pair and prior_text and prior_text[0] == digest and self._last_review
                    and previous_review and previous_review[0] == candidate[2]
                    and not review.get("invalid_review_fields") and record.get("regressions") == []
                    and review.get("convergence_status") == "REFINING"):
                before = prior_text[1]
                rows = self.revisions.snapshot()
                fewer = (0 < self._last_review[2] < previous_review[2] and len(rows) >= 2
                         and rows[-1].get("reported") and set(rows[-1]["reported"]) <= set(rows[-2]["reported"])
                         and all(isinstance(d, dict) and d.get("category") in rows[-1]["reported"] for d in defects))
                if ((self._last_review == previous_review or fewer)
                        and any(before[i] for i in (0, 1, 3)) and not any(measured[i] for i in (0, 1, 3))
                        and measured[2] >= before[2] and measured[4] >= before[4]):
                    self._progress_reason = "verified_text_clearance"
        if not audit.get("available"):
            self._labels.clear()
            self._type_scores.clear()
            return ""
        current = (audit.get("collision_count", 0), audit.get("clipped_count", 0))
        # A clean coarse box check can coexist with overlapping glyphs. Use
        # only an independently flagged typography defect on a fresh render.
        # This consumes the existing single spare window, never a pass.
        ink_blocked = (unseen_render and all(candidate) and not sum(current)
                       and radial_ink_count(audit)
                       and any(isinstance(d, dict) and (d.get("category") == "labels_and_typography"
                                                       or d.get("criterion") == "overlap")
                               for d in defects))
        if ink_blocked:
            self._progress_reason = "reviewed_glyph_repair"
        previous = self._labels[-1] if self._labels else None
        self._labels.append(current)
        if new_render and not sum(current) and not ink_blocked and len(self._layer_revisions) == 3:
            self.events.append({"stage": self.stage, "step": self.used, "event": "layer_pivot"})
            return "layer_pivot"
        score = (review.get("dimension_scores") or {}).get("labels_and_typography")
        repeated_type = any(isinstance(item, dict) and item.get("category") == "labels_and_typography"
                            for item in (review.get("blocking_defects") or []))
        if sum(current) or ink_blocked or not repeated_type or not isinstance(score, (float, int)):
            self._type_scores.clear()
        else:
            self._type_scores.append(score)
            if len(self._type_scores) >= 3 or (len(self._type_scores) == 2 and score <= self._type_scores[0]):
                self.events.append({"stage": self.stage, "step": self.used, "event": "typography_pivot",
                                    "scores": list(self._type_scores)})
                self._type_scores.clear()
                return "typography_pivot"
        if not sum(current) or previous is None or sum(current) < sum(previous):
            return ""
        self.events.append({"stage": self.stage, "step": self.used, "event": "layout_pivot",
                            "collisions": current[0], "clipped": current[1]})
        return "layout_pivot"

    def revision_hint(self, files: dict[str, str]) -> str:
        """Do not carry advice for a previous image into a retry after a redraw."""
        current = tuple(files.get(name) for name in (PREVIEW_PNG, PREVIEW_PDF, REFERENCE_PNG))
        if self.review_unavailable or not all(current) or current != self._reviewed_candidate:
            return ""
        return self.revisions.hint()

    def remember(self, files: dict[str, str]):
        # Changing a timestamp or restoring the original content earns no steps.
        self._baselines.update(files.values())

    def repair_window(self, requested: int) -> int:
        _, maximum, reserve = WINDOWS[self.stage]
        # Small, explicitly requested runs reserve the same proportion.
        reserved = min(reserve, self.limit * reserve // 160)
        return max(0, min(requested, maximum - (self.used - self.stage_start), self.remaining - reserved))

    def source_recovery_window(self) -> int:
        """Keep a short evidence check possible even after a full discovery window."""
        if self.stage != "stage1_discovery":
            return 0
        chunk, _, reserve = WINDOWS[self.stage]
        available = self.remaining - min(reserve, self.limit * reserve // 160) - 1
        return max(0, min(available, max(chunk, self.repair_window(10))))

    def visual_repair_window(self, files: dict[str, str]) -> int:
        """Share a single spare window between normal turns and early handoffs."""
        if self.stage != "stage2_reconstruction":
            return 0
        chunk, ceiling, reserve = WINDOWS[self.stage]
        reviewed = self._reviewed_candidate
        if (self.used - self.stage_start < ceiling or self._idle >= 3 or self._borrowed or self.review_unavailable
                or not reviewed or files.get(PREVIEW_PNG) != reviewed[0]
                or (reviewed[1] and files.get(PREVIEW_PDF) != reviewed[1])
                or (REFERENCE_PNG in files and files[REFERENCE_PNG] != reviewed[2])
                or (self._progress_reason in {"fewer_blockers", "reviewed_glyph_repair", "verified_text_clearance"}
                    and REFERENCE_PNG not in files)
                or not self._labels or not (sum(self._labels[-1]) or self._progress_reason)):
            return 0
        grant = min(chunk, self.remaining - reserve - 1)
        if grant <= 0:
            return 0
        self._borrowed = True
        reason = "reviewed_layout_repair" if sum(self._labels[-1]) else self._progress_reason
        self.events.append({"stage": self.stage, "step": self.used, "event": "extend",
                            "steps": grant, "reason": reason})
        return grant

    def final_check_window(self, files: dict[str, str], package) -> int:
        """Use only surplus steps for one last check of a current improving pair."""
        if (self.stage != "stage2_reconstruction" or not self._borrowed or not self._final_check_ready
                or self.review_unavailable or self._idle >= 3 or not self._text_baseline
                or any(e.get("reason") == "final_mapping_check" for e in self.events)
                or tuple(files.get(k) for k in (PREVIEW_PNG, PREVIEW_PDF, REFERENCE_PNG)) != self._reviewed_candidate):
            return 0
        _, ceiling, reserve = WINDOWS[self.stage]
        grant = min(5, self.remaining - reserve - 1)
        if self.used - self.stage_start < ceiling or grant < 3:
            return 0
        from tools.visual_candidates import matches_review_inputs
        if not matches_review_inputs(package, {"visual_candidate": {"input_sha256": self._text_baseline[0]}}):
            return 0
        self._final_check_ready = False
        self.events.append({"stage": self.stage, "step": self.used, "event": "extend",
                            "steps": grant, "reason": "final_mapping_check"})
        return grant

    def redraw_window(self, files: dict[str, str], package, audit_pdf) -> int:
        """Keep one repair and review possible for a measured, almost clean redraw.

        Called only on a fresh default render at the local ceiling. Inspect the
        on-disk document, never planner output, and share the existing spare.
        """
        if (not self._text_baseline or self._borrowed or self._idle >= 3 or not self._reviewed_candidate
                or not self._last_review or not self._last_review[2] or not self.pending_revision(files)):
            return 0
        chunk, ceiling, reserve = WINDOWS[self.stage]
        grant = min(chunk, self.remaining - reserve - 1)
        if (grant < 3 or self.used - self.stage_start < ceiling
                or files[REFERENCE_PNG] != self._reviewed_candidate[2]
                or any(files[PREVIEW_PNG] == png or files[PREVIEW_PDF] == pdf
                       for png, pdf, _ in self._reviewed_candidates)):
            return 0
        from tools.visual_candidates import matches_review_inputs
        digest, before = self._text_baseline
        if not matches_review_inputs(package, {"visual_candidate": {"input_sha256": digest}}):
            return 0
        try:
            audit = audit_pdf(package / PREVIEW_PDF)
            after = _text_measurement(audit)
        except (OSError, RuntimeError, ValueError, ImportError):
            return 0
        if not after or after[2] < before[2] or after[4] < before[4]:
            return 0
        old, new = (sum(t[i] for i in (0, 1, 3)) for t in (before, after))
        # A style revision can introduce a small overrun on one page edge.
        # Unlock a repair only after real progress on the prior reviewed pair.
        # Keep it distinct from an improving audit. Neither outcome is a pass.
        overflow = (edge_overflow(audit) if not old and self._progress_reason in
                    {"visual_progress", "fewer_blockers", "verified_text_clearance"} else {})
        if not overflow and (new > 2 or new >= old or any(after[i] > before[i] for i in (0, 1, 3))):
            return 0
        self._borrowed = True
        self.events.append({"stage": self.stage, "step": self.used, "event": "extend",
                            "reason": "edge_repair" if overflow else "measured_redraw",
                            "steps": grant, "before": old, "after": new, **overflow})
        return grant

    def trial_repair_window(self, files: dict[str, str], comparison: dict | None) -> int:
        """Finish a measured experiment within the current stage budget.

        A diagnostic PDF is deliberately outside the package snapshot. A real
        trial can improve one metric and still be unsafe to install. Allow a
        correction on the reviewed baseline, never automatic promotion.
        """
        if (self.stage != "stage2_reconstruction" or self.review_unavailable or self._idle >= 3
                or self._borrowed or self._reviewed_candidate in self._trial_extensions
                or not comparison or comparison.get("ok") is not True or not self._reviewed_candidate
                or not all(self._reviewed_candidate) or not self._last_review or not self._last_review[2]
                or tuple(files.get(k) for k in (PREVIEW_PNG, PREVIEW_PDF, REFERENCE_PNG)) != self._reviewed_candidate
                or comparison.get("active_baseline_content") != files.get(PREVIEW_PDF)):
            return 0
        base = comparison.get("baseline_warnings") or {}
        if not isinstance(base, dict) or not isinstance(comparison.get("results"), list):
            return 0
        before = (comparison.get("baseline_collisions"), comparison.get("baseline_clipped"),
                  base.get("radial_ink_contacts"), base.get("internal_clip_warnings"))
        for row in comparison.get("results") or ():
            if (not isinstance(row, dict) or row.get("same_canvas") is not True
                    or type(row.get("missing_glyphs")) is not int
                    or type(row.get("extra_glyphs", 0)) is not int
                    or not 0 <= row["missing_glyphs"] <= row.get("extra_glyphs", 0)):
                continue
            if (base.get("internal_clip_check_complete") and not row.get("internal_clip_check_complete")
                    or any(type(base.get(key)) is int and
                           (type(row.get(key)) is not int or row[key] < base[key])
                           for key in ("radial_ink_labels", "radial_labels"))):
                continue
            after = tuple(row.get(k) for k in ("collisions", "clipped", "radial_ink_contacts",
                                               "internal_clip_warnings"))
            if any(type(a) is int and type(b) is int and 0 <= b < a for a, b in zip(before, after)):
                # A side experiment does not modify the package snapshot.
                # Consume remaining normal steps before considering the single
                # reserve. The same reviewed page can earn this credit once.
                chunk, ceiling, _ = WINDOWS[self.stage]
                if self.used - self.stage_start < ceiling:
                    extra = self.repair_window(chunk)
                    if extra:
                        self.events.append({"stage": self.stage, "step": self.used, "event": "extend",
                                            "steps": extra, "reason": "measured_trial_progress"})
                else:
                    extra = self.visual_repair_window(files)
                if extra:
                    self._trial_extensions.add(self._reviewed_candidate)
                    self.events[-1]["trigger"] = "layout_trial"
                return extra
        return 0

    def finish_script_window(self, files: dict[str, str], *, failed_edit: bool = False) -> int:
        """One spare window for a pending script or a newly edited script that failed."""
        if (self.stage != "stage2_reconstruction" or self._borrowed or self.review_unavailable
                or not self._last_review or not self._last_review[2] or self._idle >= 3):
            return 0
        current = tuple(files.get(name) for name in (PREVIEW_PNG, PREVIEW_PDF, REFERENCE_PNG))
        if not all(current) or current != self._reviewed_candidate:
            return 0
        chunk, ceiling, reserve = WINDOWS[self.stage]
        # A failed edit also needs diagnosis and a corrected write. Keep
        # the downstream reserve and one handoff turn even in shorter runs.
        grant = min(chunk, 6 if failed_edit else 3, self.remaining - reserve - 1)
        if self.used - self.stage_start < ceiling or grant < (4 if failed_edit else 3):
            return 0
        self._borrowed = True
        self.events.append({"stage": self.stage, "step": self.used, "event": "extend",
                            "steps": grant, "reason": "failed_script_edit" if failed_edit else "pending_script"})
        return grant

    def extension(self, files: dict[str, str], milestones: list[str]) -> int:
        """Give new evidence time to reach verification, within a shared ceiling."""
        new_files = sorted(k for k, v in files.items() if v not in self._baselines)
        self.remember(files)
        new_checks = sorted(set(milestones) - self._seen)
        self._seen.update(new_checks)
        if not new_files and not new_checks:
            return 0
        chunk, _, _ = WINDOWS[self.stage]
        grant = self.repair_window(chunk)
        if not grant and {PREVIEW_PNG, PREVIEW_PDF}.intersection(new_files):
            return self.visual_repair_window(files)
        if grant <= 0 or self._idle >= 3:
            return 0
        self.events.append({"stage": self.stage, "step": self.used, "event": "extend",
                            "steps": grant, "changed": new_files[:8], "checks": new_checks})
        return grant
