"""Summarize isolated runs on the host. No provider, network, or agent calls."""
import argparse
from collections import Counter
import datetime
import hashlib
from html import escape
import json
import math
from pathlib import Path
import re
import sys
import time
from urllib.parse import quote

if not __package__:  # Also support python scripts/blind_summary.py from any directory.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.revision_memory import radial_ink_count
from tools.table_witness import current_witness
from tools.visual_candidates import matches_review_inputs
from tools.visual_rubric import consistent as consistent_rubric

STAGES = ("stage1_discovery", "stage2_reconstruction", "stage3_manuals", "stage4_audit_release")
LABELS = ("来源", "绘图", "手册", "交付")
MILESTONES = ("已有预览", "当前评审", "视觉通过", "流程验收打包", "主机校验通过")
PROVIDER_ISSUES = {
    "read_timeout": "读取响应超时", "connect_timeout": "连接超时", "request_timeout": "请求超时",
    "connection_error": "连接失败", "connection_reset": "连接重置", "tls_interrupted": "TLS 连接中断",
    "tls_error": "TLS 错误", "rate_limit": "接口限流", "server_error": "服务端错误",
    "empty_response": "响应为空或未完成", "interrupted_response": "传输中断",
    "invalid_json_response": "响应格式异常",
}


def read(path):
    try:
        data = json.loads(path.read_bytes())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def incidents(log):
    """Count only observable failures. Never copy tool arguments or errors into a report."""
    counts = Counter()
    if not log.is_file():
        return counts
    with log.open(encoding="utf8", errors="replace") as stream:
        for line in stream:
            if not re.match(r"^\[Step \d+ \| OBSERVATION\]", line):
                continue
            if not re.search(r'"(?:ok|passed|clone_success)"\s*:\s*false\b', line):
                continue
            code = re.search(r'"http_status"\s*:\s*([45]\d\d)\b', line)
            if code:
                counts["工具请求 HTTP " + code[1]] += 1
            elif re.search(r"captcha|blocked_or_paywalled", line, re.I):
                counts["页面限制"] += 1
            elif '"missing_dependency"' in line:
                counts["缺少依赖"] += 1
            elif '"missing_input"' in line:
                counts["缺少输入"] += 1
            elif "SSLError" in line:
                counts["TLS"] += 1
            elif re.search("timeout|timed out", line, re.I):
                counts["超时"] += 1
            elif "instead of the requested file" in line or "invalid archive" in line:
                counts["文件类型不符"] += 1
            else:
                counts["其他工具失败"] += 1
    return counts


def _archive_digest(job, host_digest):
    """Read the archive once, even when both worker and host have reported success."""
    archives = list((job / "release").glob("*.zip"))
    if len(archives) != 1:
        return None
    path = archives[0]
    try:
        sidecar = path.with_suffix(".zip.sha256")
        if any(p.is_symlink() or not p.resolve().is_relative_to(job.resolve()) for p in (path, sidecar)):
            return None
        fields = sidecar.read_text("utf8").strip().split(maxsplit=1)
        # Legacy runs stored just a digest. Require an independent host receipt
        # in that case. Never ignore an explicitly mismatched filename.
        if (not fields or (len(fields) == 1 and fields[0] != host_digest)
                or (len(fields) == 2 and fields[1] != path.name)):
            return None
        declared = fields[0]
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1048576), b""):
                digest.update(block)
        return declared if digest.hexdigest() == declared else None
    except (OSError, RuntimeError, UnicodeError):
        return None


def checksum(job, expected):
    """A missing host digest cannot verify an archive on its own."""
    return bool(expected and _archive_digest(job, expected) == expected)


def _release_receipt(handoff):
    stage = handoff.get("stages", {}).get(STAGES[-1], {})
    if handoff.get("overall_status") == "COMPLETED" and stage.get("status") == "completed":
        try:
            summary = json.loads(stage.get("answer_excerpt", ""))
        except (ValueError, TypeError, RecursionError):
            summary = None
        receipt = summary.get("release") if isinstance(summary, dict) else None
        if isinstance(receipt, dict) and all(receipt.get(k) is True for k in ("ok", "audit_passed", "replay_passed")):
            return receipt
    return {}


def _audit_notice(receipt):
    """Only show checked numbers, never free text or paths from a worker receipt."""
    count = receipt.get("audit_warning_count")
    if type(count) is not int or count <= 0:
        return ""
    notice = f" · {count} 项审计提醒"
    warnings = receipt.get("audit_warnings")
    for item in warnings if isinstance(warnings, list) else ():
        if not isinstance(item, dict) or item.get("code") != "pdf_oversized_beyond_nature_page":
            continue
        fit = item.get("print_fit")
        if not isinstance(fit, dict) or fit.get("comparison_box_mm") != [183, 247]:
            continue
        before, after = fit.get("smallest_body_pt"), fit.get("fitted_body_pt")
        if all(type(v) in (int, float) for v in (before, after)) and 0 < after < before < 1000:
            return notice + f"（按 183 × 247 mm 等比缩放，最小正文 {before:.2f} → {after:.2f} pt）"
    return notice


def release_checks(job, handoff, result):
    """Worker replay and host acceptance are separate observations of the same ZIP."""
    host = result.get("detail") if result.get("status") == "COMPLETED" else None
    worker = _release_receipt(handoff).get("sha256")
    digest = _archive_digest(job, host) if host or worker else None
    return bool(digest and digest == worker), bool(digest and digest == host)


def visual_status(job, review):
    """Do not conflate a render verdict with data fidelity or ZIP integrity."""
    if not review:
        return "未评审", "—"
    if review.get("ok") is not True or not consistent_rubric(review):
        return "评审异常", "—"
    audit = review.get("text_collision_audit")
    if not isinstance(audit, dict):
        audit = {}
    counts = (audit.get("collision_count"), audit.get("clipped_count"))
    text = f"{counts[0]} / {counts[1]}" if audit.get("available") else "未检测"
    contacts = radial_ink_count(audit)
    if contacts:
        text += f"，笔画接触 {contacts} 处"
    reviewed = review.get("reviewed_files") or {}
    if (not matches_render(job, reviewed)
            or not matches_review_inputs(job / "package", review)
            or ("table_witness" in review and not current_witness(job, review["table_witness"]))):
        return "需重新评审", "上轮 " + text
    if (review.get("blocking_defects") or review.get("convergence_status") not in
            ("PASSED", "CONVERGED_READY_FOR_RELEASE") or any(counts) or contacts):
        return "待修正", text
    return "视觉通过", text


def pending_text_status(job, events):
    """Keep the latest local findings distinct from the last formal review."""
    for entry in reversed(events):
        if not isinstance(entry, dict) or entry.get("event") != "handoff_text_check":
            continue
        counts = entry.get("observed")
        if not isinstance(counts, dict) or not matches_render(job, entry.get("files")):
            return ""
        labels = {"collision_count": "文字框相交", "clipped_count": "页边裁切", "ink_contacts": "笔画接触"}
        terms = [f"{name} {counts[key]} 处" for key, name in labels.items()
                 if type(counts.get(key)) is int and counts[key] > 0]
        return "当前稿预检发现" + "，".join(terms) if terms else ""
    return ""


def matches_render(job, reviewed):
    expected = {"example_output/preview.png", "example_output/preview.pdf", "figure_ref/original_figure.png"}
    return (isinstance(reviewed, dict) and reviewed.keys() == expected
            and _matches_files(job / "package", reviewed, expected))


def _matches_files(package, reviewed, names):
    if not isinstance(reviewed, dict) or not names:
        return False
    for name in names:
        try:
            path = package / name
            if path.is_symlink() or not path.resolve().is_relative_to(package.resolve()):
                return False
            with path.open("rb") as handle:
                digest = hashlib.sha256()
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
                if digest.hexdigest() != reviewed.get(name):
                    return False
        except OSError:
            return False
    return True


def parameter_status(job, receipt):
    """Count only independently tested overrides for this exact backend."""
    status = receipt.get("status")
    if not isinstance(status, dict) or not status:
        return "未复核"
    package = job / "package"
    code = [f"{stem}.{ext}" for ext in ("py", "R") for stem in ("main", "plot")
            if (package / f"{stem}.{ext}").is_file()]
    files = ["backend_contract.json", *code]
    files += [p.relative_to(package).as_posix() for p in (package / "example_input").rglob("*") if p.is_file()]
    if len(code) < 2 or not _matches_files(package, receipt.get("fingerprints"), files):
        return "后端已变或指纹不全，待复核"
    params = read(package / "backend_contract.json").get("parameters")
    if not isinstance(params, list):
        return "契约待核实"
    keys = {p["name"] for p in params if isinstance(p, dict) and isinstance(p.get("name"), str)}
    if len(keys) != len(params) or not status.keys() <= keys:
        return "契约待核实"
    passed = ("image_changed", "export_changed", "input_checked", "output_checked")
    overrides = receipt.get("overrides", {})
    contexts = receipt.get("contexts", {})
    if not isinstance(overrides, dict) or not isinstance(contexts, dict):
        return "参数记录待核实"
    checks = failed = pending = 0
    for item in params:
        name = item["name"]
        if name not in status:
            continue
        context = contexts.get(name, {})
        if not isinstance(context, dict):
            return "参数记录待核实"
        if name in overrides and overrides[name] == context.get(name, item.get("default")):
            failed += 1
        elif status[name] in passed:
            checks += 1
        elif status[name] in ("no_effect", "unchanged", "error", "same_as_baseline"):
            failed += 1
        elif status[name] in ("timeout", "not_run"):
            pending += 1
    summary = f"已验证 {checks}/{len(keys)}"
    if failed:
        summary += f"，{failed} 项需复测"
    if pending:
        summary += f"，{pending} 项超时或未启动"
    return summary


def reviews(work):
    paths = list(work.glob("visual_audit/round_*/critique_round_*.json"))
    return sorted(paths, key=lambda path: path.stat().st_mtime_ns)


DIMENSIONS = {
    "global_orientation_and_geometry": "方向与几何",
    "tracks_and_layers_hierarchy": "图层",
    "color_palette_and_opacity": "配色与透明度",
    "labels_and_typography": "文字",
    "annotations_and_significance": "标注",
    "axes_ticks_and_line_weights": "坐标轴与线宽",
    "cleanliness_and_no_corner_tag": "版面",
    "reference_extent": "原图范围",
    "review": "评审完整性",
}


def review_calls(log):
    """Report observed calls by phase and attempt, never arguments or untrusted text."""
    if not log.is_file():
        return ""
    stage = None
    rows = []
    actions = {"write_job_file": "写文件", "run_job_script": "执行脚本",
               "visual_critique_figures": "请求视觉评审"}
    with log.open(encoding="utf8", errors="replace") as stream:
        for line in stream:
            header = re.match(r"^\[PIPELINE\] (\w+), attempt (\d{1,4})\s*$", line)
            if header:
                stage = None
                if header[1] in STAGES:
                    stage = f"{LABELS[STAGES.index(header[1])]}第 {header[2]} 次"
                    seen_review = False
                continue
            call = re.match(r"^\[Step (\d{1,5}) \| TOOL CALL\] (\w+)\(", line)
            if not stage or not call or call[2] not in actions:
                continue
            if call[2] == "visual_critique_figures":
                seen_review = True
            if seen_review:
                if not rows or rows[-1][0] != stage:
                    rows.append((stage, []))
                rows[-1][1].append(f"{call[1]} {actions[call[2]]}")
    if not rows:
        return ""
    items = "".join(f"<li>{name}　{' → '.join(steps)}</li>" for name, steps in rows)
    return f"<details><summary>智能体调用</summary><ul>{items}</ul></details>"


def _review_image(root, path, label):
    """Link a fixed round artifact only when every path component stays in place."""
    try:
        rel = path.relative_to(root)
        if (".." not in rel.parts and path.resolve(strict=True) == root.resolve() / rel
                and path.is_file() and path.stat().st_size > 0):
            return f'<a href="{quote(rel.as_posix())}">{label}</a>'
    except (ValueError, OSError, RuntimeError):
        pass
    return ""


def _review_counts(data, audit):
    """Only report aggregates. Neither source disagreement nor text hits are verdicts."""
    notes = []
    differences = data.get("expected_data_differences")
    if data.get("ok") is True and isinstance(differences, list):
        count = sum(1 for v in differences if isinstance(v, str) and v.strip())
        if count:
            notes.append(f"评审另列数据差异 {count} 项")
    if audit.get("available") is not True:
        return notes
    coverage = audit.get("membership_coverage")
    if not isinstance(coverage, dict):
        return notes

    def valid(*values):
        return all(type(v) is int and 0 <= v <= 10**9 for v in values)

    names, items = coverage.get("names_matched_in_pdf"), coverage.get("input_items")
    if valid(names, items) and items and names <= items:
        notes.append(f"PDF 名称命中 {names}/{items}")
    matched = coverage.get("signed_links_matched_in_export")
    inputs, outputs = coverage.get("input_signed_links"), coverage.get("exported_signed_links")
    if valid(matched, inputs, outputs) and matched <= min(inputs, outputs):
        notes.append(f"有向关系匹配 {matched} 条（输入 {inputs}，导出 {outputs}）")
    origin = "输入" if "input_marked_patterns" in coverage else "导出"
    marked = coverage.get("input_marked_patterns", coverage.get("export_marked_patterns"))
    printed = coverage.get("pdf_mark_strings")
    if valid(marked, printed):
        notes.append(f"{origin}带标注组合 {marked} 组，PDF 标注 {printed} 处")
        if coverage.get("mark_counts_agree") is False:
            notes.append("标注种类或次数不符")
    return notes


CHECK_LABELS = {
    "scope": "面板范围", "direction": "方向与顺序", "body": "图身比例",
    "marks": "图形元素", "stacking": "图层关系", "mapping": "数据映射",
    "roles": "分组色义", "contrast": "对比度", "opacity": "透明度",
    "reading": "文字可读性", "hierarchy": "字号与字形", "attachment": "文字归属与行数",
    "keys": "图例", "placement": "标记归属", "notation": "符号含义",
    "scales": "尺度与方向", "ticks": "刻度与单位", "strokes": "边界与线宽",
    "overlap": "文字相交", "clipping": "裁切", "extras": "多余元素",
}


def _score_label(review):
    if "scorecard" in review or "scoring_method" in review:
        if not review.get("ok") or not consistent_rubric(review):
            return "待复核"
        card = review["scorecard"]
        return f'{card["satisfied"]}/{card["applicable"]} 项'
    value = review.get("overall_score")
    return str(value) if type(value) in (int, float) and 0 <= value <= 100 else "—"


def _score_detail(data):
    if "scorecard" in data or "scoring_method" in data:
        if not data.get("ok") or not consistent_rubric(data):
            card = data.get("scorecard")
            if isinstance(card, dict) and card.get("status") == "incomplete" and isinstance(card.get("pending"), list):
                names = {**CHECK_LABELS, "reference_extent": "原图裁切范围"}
                pending = [names[k] for k in names if k in card["pending"]]
                if pending:
                    return "待核实 " + "、".join(pending) + "，不计分"
            return "检查记录不完整或复算不一致，不计分"
        card = data["scorecard"]
        labels = {"fail": "未达标", "minor": "可润色", "na": "不适用"}
        lines = ["达标 " + _score_label(data)]
        for state, label in labels.items():
            keys = [name for k, name in CHECK_LABELS.items() if card["effective_checks"][k] == state]
            if keys:
                lines.append(label + " " + "、".join(keys))
        return " / ".join(lines)
    # A historical judgment has no individual checklist answers. Keep its original floors.
    thresholds = data.get("acceptance_thresholds")
    scores = data.get("dimension_scores")
    if not isinstance(thresholds, dict) or not isinstance(scores, dict):
        return ""
    floors = thresholds.get("dimensions")
    if not isinstance(floors, dict):
        return ""
    out = []
    for key, name in DIMENSIONS.items():
        score, floor = scores.get(key), floors.get(key)
        if all(type(v) in (float, int) and 0 <= v <= 100 for v in (score, floor)) and score < floor:
            out.append(f"{name} {score}＜{floor}")
    return "原评分 " + _score_label(data) + (" / 未达门槛 " + "、".join(out) if out else "")


def review_history(root, work):
    """Keep failed calls distinct from scored reviews. Categories are not proof of repair."""
    paths = reviews(work) + list(work.glob("visual_audit/round_*/local_diagnostics.json"))
    previous = None
    last_reference = None
    last_png = None
    rows = []
    for path in sorted(paths, key=lambda p: p.stat().st_mtime_ns):
        data = read(path)
        label = escape(path.parent.name)
        label = _review_image(root, path.parent / "equal_size_side_by_side.png", label) or label
        perimeter = _review_image(root, path.parent / "perimeter_grid.png", "四方位局部")
        if perimeter:
            label += "　" + perimeter
        if path.name == "local_diagnostics.json":
            note = "仅本地检测，未评分"
        elif data.get("ok") is not True or not consistent_rubric(data):
            card = data.get("scorecard")
            note = "评审未完成" if isinstance(card, dict) and card.get("pending") else "评审无效"
            if isinstance(card, dict) and isinstance(card.get("measured_failures"), dict):
                confirmed = [name for key, name in CHECK_LABELS.items() if key in card["measured_failures"]]
                if confirmed:
                    note += " / 已测得 " + "、".join(confirmed)
        else:
            current = {DIMENSIONS.get(str(d.get("category")), "其他")
                       for d in (data.get("blocking_defects") or []) if isinstance(d, dict)}
            note = "本轮报告 " + ("、".join(sorted(current)) or "无阻断项")
            files = data.get("reviewed_files")
            reference = files.get("figure_ref/original_figure.png") if isinstance(files, dict) else None
            png = files.get("example_output/preview.png") if isinstance(files, dict) else None
            if (png == last_png and reference == last_reference
                    and all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in (png, reference))):
                note += " / 两张 PNG 与上轮相同，分数变化不能证明画面改进"
            last_png = png
            if previous is not None and reference and reference == last_reference:
                for title, names in [("再次出现", current & previous), ("新增", current - previous),
                                     ("本轮未报", previous - current)]:
                    if names:
                        note += f" / {title} " + "、".join(sorted(names))
            if previous is not None and last_reference and reference and reference != last_reference:
                note += " / 参考图已变更"
            last_reference = reference
            previous = current
        if detail := _score_detail(data):
            note += " / " + detail
        if data.get("vision_route") == "official_fallback":
            note += " / 备用线路"
        audit = data.get("text_collision_audit")
        if not isinstance(audit, dict):
            audit = {}
        if audit.get("available") is True:
            note += " / 重叠 {}，裁切 {}".format(audit.get("collision_count"), audit.get("clipped_count"))
            if contacts := radial_ink_count(audit):
                note += f" / 笔画接触 {contacts} 处"
        for detail in _review_counts(data, audit):
            note += " / " + detail
        rows.append(f"<li>{label} {escape(note)}</li>")
    if not rows:
        return ""
    return f"<details><summary>逐轮对照</summary><ol>{''.join(rows)}</ol></details>"


def _recent(path, now):
    try:
        return not path.is_symlink() and path.is_file() and 0 <= now - path.stat().st_mtime <= 120
    except OSError:
        return False


def following(root):
    now = time.time()
    return _recent(root / "state.json", now) or any(
        _recent(path, now) for path in root.glob("case[0-9]*/host.running")
        if re.fullmatch(r"case[0-9]+", path.parent.name))


def request_status(case, progress):
    """Elapsed time is a host observation, not a worker heartbeat."""
    step = progress.get("step")
    if progress.get("status") != "RUNNING" or type(step) is not int or step < 1:
        return ""
    label = f"第 {step} 步"
    state = case.parent / "state.json"
    match = re.fullmatch(r"case(\d{1,8})", case.name)
    active = read(state).get("active")
    now = time.time()
    live = _recent(case / "host.running", now) or (
        match and isinstance(active, list) and int(match[1]) in active and _recent(state, now))
    if not live:
        return "最后记录 " + label
    transfer = progress.get("download_activity")
    if progress.get("tool") == "download_to_job" and isinstance(transfer, dict):
        size, total = transfer.get("received_bytes"), transfer.get("total_bytes")
        if type(size) is int and 0 <= size <= 2**31:
            label += f"，已下载 {size / 1048576:.1f}"
            if type(total) is int and 0 < total <= 2**31 and size <= total:
                label += f" / {total / 1048576:.1f} MiB（{size * 100 // total}%）"
            else:
                label += " MiB"
    event = progress.get("provider_activity")
    if not isinstance(event, dict):
        updated = progress.get("updated")
        if isinstance(updated, (int, float)) and 0 < updated <= now:
            return f"{label}，距上次上报 {int(now - updated)} 秒"
        return label
    since, attempt = event.get("since"), event.get("attempt")
    if (not isinstance(since, (int, float)) or not 0 < since <= now
            or type(attempt) is not int or attempt < 1):
        return label
    kind = "视觉" if event.get("kind") == "vision" else "规划"
    label += f"，{kind}请求第 {attempt} 次"
    if event.get("phase") == "request":
        seconds = int(now - since)
        return f"{label}，已等待 {seconds} 秒" + ("（慢请求）" if seconds >= 60 else "")
    retry_at = event.get("retry_at")
    if (event.get("phase") == "retry_wait" and isinstance(retry_at, (int, float))
            and 0 <= retry_at - since <= 600):
        reason = PROVIDER_ISSUES.get(str(event.get("reason")), "暂时失败")
        remaining = math.ceil(retry_at - now)
        wait = f"预计 {remaining} 秒后重试" if remaining > 0 else "已到预计重试时间，等候新记录"
        return f"{label}，{reason}，{wait}"
    return label


def summarize(case):
    return _summary(case)[0]


def _summary(case):
    job = case / "jobs/trial"
    work = job / "_work"
    inputs = read(case / "inputs.json")
    result = read(case / "result.json")
    progress = read(work / "progress.json")
    handoff = read(work / "stage_handoff.json")
    budget = ((handoff.get("budget") if result.get("status") else None)
              or progress.get("budget") or handoff.get("budget", {}))
    usage = budget.get("reported_tokens", {})
    stages = handoff.get("stages", {})
    source = stages.get(STAGES[0], {}).get("answer_excerpt", "")
    classification = re.search(
        r"(?im)^[ \t>*#\x60-]*STATUS[*\x60 \t]*[:：][*\x60 \t]*(SOURCE_READY|APPROXIMATE_PUBLIC_RECONSTRUCTION)\b", source)
    evidence = "待核实"
    if classification:
        evidence = "来源就绪" if classification[1].upper() == "SOURCE_READY" else "近似重建"
        if re.search(r"(?im)^[ \t>*#`-]*INPUT_MODE[*` \t]*[:：][*` \t]*PUBLISHED_GEOMETRY\b", source):
            evidence = "出版图层近似"
    # This receipt lives beside inputs.json, outside the worker's mount.
    # Keep human/independent checks distinct from a model's source claim.
    review = read(case / "host_review.json")
    review_label = "待核实"
    host_visual = "未复核"
    if (review.get("commit") and review.get("commit") == inputs.get("commit")
            and review.get("image_id") == inputs.get("image_id") and inputs.get("image_id")):
        review_label = {"RETEST": "需复测", "CONSISTENT": "输入核对一致",
                        "PARTIAL": "部分核实"}.get(review.get("outcome"), "待核实")
        if result.get("status") == "BLOCKED" and review.get("reason") == "TARGET_CONFLICT":
            review_label = "已核实图号冲突"
        host_visual = {"RETEST": "需复测", "CONFIRMED": "已确认"}.get(review.get("visual"), "未复核")
        if (host_visual == "已确认" and "reviewed_files" in review
                and not matches_render(job, review["reviewed_files"])):
            host_visual = "图已更新，待复核"
    rounds = [read(p) for p in reviews(work)]
    visual, typography = visual_status(job, rounds[-1] if rounds else {})
    if visual in {"未评审", "需重新评审", "评审异常"}:
        if pending := pending_text_status(job, budget.get("events", [])):
            typography = pending
    preview = job / "package/example_output/preview.png"
    try:
        rendered = (preview.is_file() and not preview.is_symlink() and preview.stat().st_size > 0
                    and preview.resolve().is_relative_to(job.resolve()))
    except (OSError, RuntimeError):
        rendered = False
    packed, verified = release_checks(job, handoff, result)
    milestones = dict(zip(MILESTONES, (rendered, visual in ("待修正", "视觉通过"),
                                       visual == "视觉通过", packed, verified)))
    scores = [_score_label(item) for item in sorted(rounds, key=lambda item: item.get("round_index", 0))]
    attempts = sum(max(0, len(stage.get("attempts", [])) - 1) for stage in stages.values())
    status = result.get("status", "")
    if status == "COMPLETED":
        status = "交付校验通过" if verified else "交付校验异常"
    elif not status and packed:
        status = "已验收打包，待主机核验"
    elif status == "MAX_STEPS_REACHED":
        remaining = budget.get("remaining")
        if type(remaining) is int and remaining > 0:
            stage = next(reversed(stages), progress.get("stage"))
            name = LABELS[STAGES.index(stage)] if stage in STAGES else "本"
            status = f"{name}阶段步数用尽，全程还剩 {remaining} 步"
        elif remaining == 0:
            status = "全程步数用尽"
    if not status and progress.get("stage") in STAGES:
        status = LABELS[STAGES.index(progress["stage"])] + "阶段"
    if not result.get("status"):
        activity = request_status(case, progress)
        if activity:
            status = " · ".join(filter(None, (status, activity)))
    elapsed = max(0, (progress.get("updated", 0) - progress.get("started", 0)) / 60) if progress.get("started") else 0
    cached = usage.get("cached_input", 0) / max(1, usage.get("input", 0))
    events = incidents(case / "run.log")
    if usage.get("rate_limits"):
        events["模型接口限流"] += usage["rate_limits"]
    for event in budget.get("events", []):
        if event.get("event") == "planner_retry":
            reason = PROVIDER_ISSUES.get(str(event.get("reason")))
            events["请求重试" + (f"（{reason}）" if reason else "")] += 1
        elif event.get("event") == "handoff_review":
            visual += " · 交接补评" + ("未完成" if event.get("outcome") == "review_unavailable" else "")
    if result.get("status") == "ERROR":
        latest = next(reversed(stages.values()), {})
        if latest.get("issue") in {"HTTP 429", "extended_cooldown"}:
            status = "模型接口限流中断"
        elif latest.get("issue") == "HTTP 409":
            status = "模型接口冲突中断（HTTP 409）"
    if not status or not result.get("status"):
        if progress.get("tool") == "download_to_job" and "download_activity" not in progress:
            try:
                # An earlier interrupted transfer may leave a partial file.
                # Only credit bytes written since this tool invocation.
                parts = [f.stat() for f in work.rglob(".*.part") if f.is_file() and not f.is_symlink()]
                active = [part for part in parts if part.st_mtime >= progress.get("updated", 0)]
                if active:
                    latest = max(active, key=lambda p: p.st_mtime)
                    status += f" · 下载中 {latest.st_size / 1048576:.1f} MiB"
                    if progress.get("started"):
                        elapsed = max(elapsed, (latest.st_mtime - progress["started"]) / 60)
            except OSError:
                pass
    if status == "BLOCKED" and review_label != "已核实图号冲突":
        discovery = stages.get(STAGES[0], {})
        if discovery.get("status") == "BLOCKED":
            code = discovery.get("issue")
            if not code:  # Historical receipts kept the reason only in the answer.
                reason = re.search(r"(?im)^[ \t>*#\x60-]*(?:BLOCKER|REASON)[*\x60 \t]*[:：][*\x60 \t]*"
                                   r"(ACCESS|MISSING_EVIDENCE|PANEL_MISMATCH)\b", source)
                code = reason[1].upper() if reason else ""
            status = {"ACCESS": "来源访问受限", "MISSING_EVIDENCE": "缺少可核实材料",
                      "PANEL_MISMATCH": "图号或范围待核实"}.get(str(code), status)
    status = {"ERROR": "执行异常", "MAX_STEPS_REACHED": "步数用尽", "INCOMPLETE": "交接未完成",
              "QUOTA_EXHAUSTED": "服务端报告本次请求额度不足", "TOKEN_BUDGET_REACHED": "本次用量达到上限",
              "STALLED": "连续重复操作，已停止",
              "BLOCKED": "图号冲突，已停止" if review_label == "已核实图号冲突" else "任务受阻，已停止"}.get(status, status)
    if packed:
        status += _audit_notice(_release_receipt(handoff))
    counts = "，".join(f"{k} × {v}" for k, v in events.most_common())
    if usage.get("cooldown_seconds"):
        counts += f"（等待 {usage['cooldown_seconds']} 秒）"
    stats = progress.get("provider_stats")
    if isinstance(stats, dict):
        notes = []
        if type(stats.get("slow_requests")) is int and stats["slow_requests"] > 0:
            longest = stats.get("longest_seconds")
            duration = f"（最长 {longest:.1f} 秒）" if type(longest) in (int, float) else ""
            notes.append(f"慢请求 × {stats['slow_requests']}{duration}")
        if type(stats.get("retry_waits")) is int and stats["retry_waits"] > 0:
            notes.append(f"接口等待重试 × {stats['retry_waits']}")
        issue = PROVIDER_ISSUES.get(str(stats.get("last_issue")))
        if issue:
            notes.append("最近接口异常为" + issue)
        counts = "，".join(filter(None, (counts, *notes)))
    previews = "—"
    if "planner_previews" in usage or "preview_fallbacks" in usage:
        previews = f"{usage.get('planner_previews', 0)} / {usage.get('preview_fallbacks', 0)}"
    return [case.name, inputs.get("commit", "")[:7], status or "等待记录", evidence, review_label,
            f"{elapsed:.1f}", f"{budget.get('used', 0)}/{budget.get('limit', '—')}",
            attempts, visual, host_visual, typography, " → ".join(map(str, scores)) or "—", f"{usage.get('total', 0):,}",
            f"{cached:.0%}" if usage.get("input") else "—", previews,
            parameter_status(job, read(case / "host_parameters.json")), counts or "—"], milestones


def _resumed(inputs):
    """Continuation results are useful diagnostics, but do not add a first attempt."""
    task = inputs.get("task")
    return (inputs.get("resume") is True or isinstance(inputs.get("recovery"), dict)
            or (isinstance(task, list) and "--resume" in task[3:]))


def case_links(root, case, released):
    """Offer inspected releases and clearly label unfinished renders."""
    job = case / "jobs/trial"
    package = job / "package"
    links = []

    def add(path, label):
        if (path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(case.resolve())
                and path.stat().st_size > 0):
            url = quote(path.relative_to(root).as_posix())
            links.append(f'<a href="{url}">{label}</a>')

    if not released:
        add(job / "_work/stage_handoff.json", "阶段记录")
        add(job / "_work/stage1_source_handoff.md", "来源核查")
    add(package / "example_output/preview.png", "预览图" if released else "过程图")
    add(package / "figure_ref/original_figure.png", "原图")
    if released:
        for pattern, label in [("*_cn.html", "中文手册"), ("*_en.html", "英文手册")]:
            pages = list(package.glob(pattern))
            if len(pages) == 1:
                add(pages[0], label)
        for archive in (job / "release").glob("*.zip"):
            add(archive, "ZIP")
    if not links:
        return ""
    manifest = read(case / "inputs.json")
    task = manifest.get("task")
    target = " · ".join(map(str, task[1:3])) if isinstance(task, list) else ""
    label = "（续跑）" if _resumed(manifest) else ""
    return f'<li><b>{case.name}{label}</b>　{escape(target)}　{"　".join(links)}</li>'


def render(root):
    headers = ("任务", "版本", "阶段", "智能体来源声明", "独立数据复核", "分钟", "步数", "阶段重试", "自动评审", "独立看图", "重叠 / 裁切", "视觉评分", "总 tokens", "输入缓存", "绘图看图请求成功 / 回退", "参数实测", "日志中观察到的异常")
    cases = sorted(p for p in root.iterdir() if re.fullmatch("case[0-9]+", p.name) and p.is_dir()
                   and not p.is_symlink() and any((p / flag).exists() for flag in
                                                 ("inputs.json", "result.json", "jobs/trial", "run.log")))
    rows = []
    outputs = []
    totals = Counter()
    resumed = Counter()
    first_count = continuation_count = 0
    for case in cases:
        manifest = read(case / "inputs.json")
        if manifest.get("task") == ["--preflight"]:
            continue
        is_resume = _resumed(manifest)
        row, milestones = _summary(case)
        if is_resume:
            continuation_count += 1
            row[2] = "续跑 · " + row[2]
        else:
            first_count += 1
        (resumed if is_resume else totals).update(key for key, met in milestones.items() if met)
        cells = [escape(str(x)) for x in row]
        outputs.append(case_links(root, case, milestones["主机校验通过"]))
        if (case / "inputs.json").is_file():
            cells[0] = f'<a href="{case.name}/inputs.json">{case.name}</a>'
        profile = manifest.get("provider") or read(case / "provider.json")
        if isinstance(profile, dict) and profile.get("model"):
            label = f"{profile['model']} / {profile.get('reasoning_effort') or '强度未记录'}"
            if profile.get("verify_response"):
                progress = read(case / "jobs/trial/_work/progress.json")
                usage = progress.get("budget", {}).get("reported_tokens", {})
                label += f" · 已核验 {usage.get('verified_responses', 0)} 次"
                if usage.get("profile_mismatch"):
                    label += " · 回执不匹配"
            cells[1] += "<br>" + escape(label)
        if cells[4] != "待核实":
            cells[4] = f'<a href="{case.name}/host_review.json">{cells[4]}</a>'
        if cells[9] != "未复核":
            cells[9] = f'<a href="{case.name}/host_review.json">{cells[9]}</a>'
        if cells[-2] != "未复核":
            cells[-2] = f'<a href="{case.name}/host_parameters.json">{cells[-2]}</a>'
        paths = reviews(case / "jobs/trial/_work")
        if paths:
            pair = paths[-1].parent / "equal_size_side_by_side.png"
            cells[8] = _review_image(root, pair, cells[8]) or cells[8]
        cells[11] += review_history(root, case / "jobs/trial/_work")
        cells[11] += review_calls(case / "run.log")
        rows.append("<tr>" + "".join(f'<td data-label="{heading}">{value}</td>'
                                      for heading, value in zip(headers, cells)) + "</tr>")
    corrected = root.parent / "corrected/index.html"
    correction_link = ('<p><a href="../corrected/index.html">人工校订包</a>（单列展示，不计入自动交付率）</p>'
                       if corrected.is_file() else "")
    def counts_for(values, size):
        return "　".join(f"{key} {values[key]}/{size}" for key in MILESTONES)

    counts = counts_for(totals, first_count) if first_count else "暂无已启动任务"
    continuation = ""
    if continuation_count:
        counts = "首次运行　" + (counts if first_count else "无记录")
        continuation = f"<p>续跑单独统计　{counts_for(resumed, continuation_count)}</p>"
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
{'<meta http-equiv="refresh" content="30">' if following(root) else ''}<title>隔离式端到端复现评测</title>
<style>*{{box-sizing:border-box}}body{{font:15px/1.65 system-ui,sans-serif;color:#23344a;margin:3vw}}
h1{{font-size:clamp(23px,3vw,32px)}}a{{color:#006968;text-underline-offset:3px}}
p,li{{overflow-wrap:anywhere}}p{{max-width:94ch}}li{{margin:.5em 0}}ul{{padding-left:1.3em}}
th,td{{padding:.65em;text-align:left;vertical-align:top;border-bottom:1px solid #dae1eb}}th{{background:#eff4fa;white-space:nowrap}}
.results{{overflow-x:auto}}table{{border-collapse:collapse;width:100%}}td:last-child{{max-width:24em}}
td:nth-child(12){{min-width:14em;max-width:24em}}details{{overflow-wrap:anywhere}}summary{{cursor:pointer}}
@media(max-width:760px){{.results{{overflow:visible}}table,tbody,tr,td{{display:block}}thead{{display:none}}
tr{{margin:1.25em 0;padding:0 12px 8px;border:1px solid #dae1eb;border-radius:8px}}
td,td:nth-child(12),td:last-child{{max-width:none;min-width:0;padding:.55em 0;overflow-wrap:anywhere}}
td:first-child{{font-weight:700}}td:last-child{{border:0}}td:before{{display:block;content:attr(data-label);font-size:12px;color:#54647b}}
}}</style>
<h1>隔离式端到端复现评测</h1><p>最近统计 {datetime.datetime.now():%Y-%m-%d %H:%M:%S}</p>
<p><b>{counts}</b></p>{continuation}
<p>视觉检查按达标项数与适用项数展示。轻微润色计入达标，未检查项不计分。全部达标仅表示满足本轮检查要求。原评分按当时标准单列，两种结果不能直接比较。</p>
<p>各项独立计数。已有预览表示存在非空 PNG。当前评审要求最新有效回执匹配预览、参考图及已记录的输入指纹和表格证据，包含待修正的图。
流程验收打包要求审计和回放通过，并核对归档指纹。主机校验通过还需独立的交付回执。旧任务可能缺少部分过程记录。</p>
{correction_link}
<ul>{''.join(outputs)}</ul>
<div class="results"><table><thead><tr>{''.join('<th scope="col">'+v+'</th>' for v in headers)}</tr></thead>
<tbody>{''.join(rows)}</tbody></table></div>
<p>只统计已启动任务。耗时截至最近一次程序进度上报，重试按已写入阶段记录的次数计算。
阶段栏的等待时长按汇总时间计算，单次接口请求达到 60 秒标为慢请求。重试时间为预计值。队列未确认运行时只显示最后记录。
看图请求成功仅代表服务端接受图文请求，无法证明模型理解了图片。“本轮未报”只记录评审差异，不证明问题已经修好。点击自动评审查看最近一次同尺寸对照。文字框重叠与裁切取自该轮 PDF 检测。若最后一次重绘在送审前检出问题，当前稿预检会单列实测缺陷。笔画接触与文字框重叠可能指向同一处，不相加。自动通过需核对当前文件指纹。独立看图单列，若发现缺陷，不能仅凭自动评分认定视觉验收通过。数据来源与交付校验单独记录，近似重建本身不构成视觉失败。交付校验核对 ZIP 的 SHA-256。
展开“智能体调用”可查看同一阶段每次尝试从首次请求视觉评审起的写文件、脚本执行及送评步骤。数字为阶段内步号，同一步可调用多个工具。调用记录不表示执行成功，评分和对照图见“逐轮对照”。
数据差异由评审单列，不计入绘图阻断项。有向关系只比较当轮输入和导出表。PDF 名称命中和标注计数无法证明文字可见、位置正确或每条连线都已绘制，仍需查看对应轮次的图。
参数实测分母为契约声明项，分子为独立验证生效的绘图、导出或路径项。未测项不计为失败，单项未见变化会标记复测。点击可查记录。
工具请求的 HTTP 状态取自工具日志。模型接口限流次数取自模型用量回执，二者分别统计。已恢复的请求也会计数。</p></html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--follow", action="store_true", help="Follow standalone runs or a queue until the host heartbeat stops.")
    args = parser.parse_args()
    while True:
        # Check first so a run finishing during render gets one final refresh.
        live = args.follow and following(args.root)
        tmp = args.root / "summary.html.tmp"
        tmp.write_text(render(args.root), encoding="utf8")
        tmp.replace(args.root / "summary.html")
        if not live:
            return
        time.sleep(30)


if __name__ == "__main__":
    main()
