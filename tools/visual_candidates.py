"""Recoverable same-case drawings. A snapshot never restores a visual verdict."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import tempfile


_PNG = "example_output/preview.png"
_PDF = "example_output/preview.pdf"
_REF = "figure_ref/original_figure.png"
_BASE = {_PNG, _PDF, "backend_contract.json"}
_SETS = [_BASE | {"main" + ext, "plot" + ext} for ext in (".R", ".py")]
_ENTRIES = set.union(*_SETS) - _BASE
_DIMENSIONS = {
    "global_orientation_and_geometry": "整体几何", "tracks_and_layers_hierarchy": "图层",
    "color_palette_and_opacity": "配色与透明度", "labels_and_typography": "文字排版",
    "annotations_and_significance": "标注与显著性", "axes_ticks_and_line_weights": "坐标与线宽",
    "cleanliness_and_no_corner_tag": "画面整洁度",
}
_LIMIT = 64 << 20
_HELPER = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,95}\.(?:[rR]|py)\Z")


def _scripts(package: Path) -> set[str]:
    """Capture a bounded set of root scripts, including temporary renderer modules."""
    names = {p.name for p in package.iterdir() if p.suffix.lower() in (".r", ".py")}
    if not _valid_files(_BASE | names):
        raise ValueError("Ambiguous or unsafe renderer files")
    return names


def _valid_files(files) -> bool:
    """Do not use a path from a saved receipt without checking its exact role."""
    if not isinstance(files, (set, dict)) or len(files) > 13:
        return False
    names = set(files)
    variants = [base for base in _SETS if base <= names]
    if len(variants) != 1:
        return False
    extras = names - variants[0]
    return (not extras.intersection(_ENTRIES)
            and all(isinstance(k, str) and _HELPER.fullmatch(k) for k in extras)
            and len({k.casefold() for k in names}) == len(names))


def _digest(path: Path, limit: int, copy: Path | None = None) -> tuple[str, int]:
    stat = path.stat()
    if (path.resolve(strict=True) != path or not path.is_file() or stat.st_nlink != 1
            or not 0 < stat.st_size <= limit):
        raise ValueError("Unsafe or oversized snapshot")
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as source:
        dest = copy.open("xb") if copy else None
        try:
            while block := source.read(1 << 20):
                size += len(block)
                if size > stat.st_size:
                    raise ValueError("File changed during snapshot")
                digest.update(block)
                if dest:
                    dest.write(block)
        finally:
            if dest:
                dest.close()
    if size != stat.st_size:
        raise ValueError("Incomplete snapshot")
    return digest.hexdigest(), size


def _inputs(directory: Path) -> str:
    """Fingerprint names and bytes. Never store input rows or copy the input tree."""
    pending, records, budget = [directory], {}, _LIMIT
    count = 0
    while pending:
        folder = pending.pop()
        if folder.resolve(strict=True) != folder:
            raise ValueError("Redirected input")
        for path in folder.iterdir():
            count += 1
            if count > 256:
                raise ValueError("Too many inputs")
            if path.is_dir():
                pending.append(path)
            else:
                digest, size = _digest(path, budget)
                budget -= size
                records[path.relative_to(directory).as_posix()] = digest
    if not records:
        raise ValueError("No comparable inputs")
    return hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()


def _entry_shape(entry: Path) -> str | None:
    """Fingerprint everything except one verified literal settings block.

    This only recognizes the simple R list / Python dict forms used by the
    drawing backends. Do not evaluate scripts or guess about dynamic defaults.
    A change to the entry logic, dataset, or non-parameter contract is outside
    the scope of a final style redraw.
    """
    try:
        if entry.stat().st_size > 256_000:
            return None
        contract = json.loads((entry.parent / "backend_contract.json").read_bytes())
        fields = contract.pop("parameters")
        if not isinstance(fields, list) or not 1 <= len(fields) <= 512:
            return None
        expected = {row["name"]: row["default"] for row in fields}
        if len(expected) != len(fields):
            return None
        source = entry.read_text(encoding="utf-8-sig")
        r = entry.suffix == ".R"
        opening = (r"(?:(?:[\w.]+)\s*(?:<-|=)\s*)?list\(" if r else
                   r"(?:(?:\w+)\s*=\s*|return\s+)\{")
        closer = ")" if r else "}"
        item = re.compile(r"([A-Za-z.][\w.]*)\s*=\s*(.+)" if r else
                          r"""["']([A-Za-z_]\w*)["']\s*:\s*(.+)""")
        lines = source.splitlines(keepends=True)
        starts = [i for i, line in enumerate(lines) if re.fullmatch(opening, line.strip())]
        if len(starts) != 1:
            return None
        start = starts[0]
        actual = {}
        comma = True
        for end in range(start + 1, len(lines)):
            line = lines[end].strip()
            if not line or line.startswith("#"):
                continue
            if line == closer:
                break
            if not comma or not (match := item.fullmatch(line.removesuffix(","))):
                return None
            comma = line.endswith(",")
            key, text = match.groups()
            if key in actual or key not in expected:
                return None
            if r and text.startswith("c(") and text.endswith(")"):
                text = "[" + text[2:-1] + "]"
            boolean = ("TRUE", "FALSE") if r else ("True", "False")
            value = text == boolean[0] if text in boolean else json.loads(text)
            if (type(value) not in (bool, int, float, str, list) or value != expected[key]
                    or isinstance(value, bool) != isinstance(expected[key], bool)
                    or isinstance(value, bool) and text not in boolean
                    or isinstance(value, float) and not math.isfinite(value)
                    or isinstance(value, list) and any(not isinstance(x, str) for x in value)):
                return None
            actual[key] = value
        else:
            return None
        if actual.keys() != expected.keys() or (r and comma):
            return None
        # Only the literal block may change. Keep the entry and output contract.
        digest = json.dumps([lines[:start + 1], lines[end:], contract], sort_keys=True, allow_nan=False)
        return hashlib.sha256(digest.encode()).hexdigest()
    except (OSError, ValueError, AttributeError, TypeError, KeyError, RecursionError):
        return None


class RenderSources:
    """Keep the last observed default render distinct from later source edits.

    This is a same-process consistency check, never a review or a substitute
    for replay. Ignore partial scaffolds and detached, single-format trials.
    """

    def __init__(self):
        self._last = None
        self._default = None

    @staticmethod
    def _source(package):
        scripts = {k: _digest(package / k, 4 << 20)[0] for k in sorted(_scripts(package))}
        return {**scripts, "example_input": _inputs(package / "example_input")}

    @staticmethod
    def _images(package):
        return tuple(_digest(package / k, _LIMIT)[0] for k in (_PNG, _PDF))

    def begin_script(self, entry: Path):
        """An attempted entry point must not be retried after a failure."""
        if self._default and self._default[0] == entry:
            self._default = None

    def remember(self, package: Path, *, default_entry: Path | None = None):
        self._last = None
        self._default = None
        try:
            if package.name == "package" and package.resolve(strict=True) == package:
                self._last = package, self._images(package), self._source(package)
                if (default_entry and default_entry.parent == package
                        and default_entry.name in {"main.R", "main.py"}
                        and default_entry.name in self._last[2]):
                    digest = _digest(package / "backend_contract.json", 4 << 20)[0]
                    self._default = default_entry, digest, _entry_shape(default_entry)
        except (OSError, RuntimeError, ValueError):
            pass

    def unfinished_plot(self, package: Path) -> Path | None:
        """A last edit can finish only via the same previously run default."""
        if not self._default:
            return None
        entry, contract, shape = self._default
        if entry.parent != package:
            return None
        changed = self.changed(package)
        if not changed or not set(changed) <= {entry.name, "plot" + entry.suffix}:
            return None
        try:
            current = _digest(package / "backend_contract.json", 4 << 20)[0]
            if changed == ["plot" + entry.suffix] and current == contract:
                return entry
            if (shape and entry.name in changed and current != contract
                    and _entry_shape(entry) == shape):
                return entry
        except (OSError, RuntimeError, ValueError):
            pass
        return None

    def changed(self, package: Path, *, edited=None) -> list[str]:
        if not self._last or package != self._last[0]:
            return []
        _, images, previous = self._last
        try:
            if edited is not None:
                # Avoid re-reading a potentially large dataset for every edit.
                if edited.parent != package or not _HELPER.fullmatch(edited.name):
                    return []
                current = {edited.name: _digest(edited, 4 << 20)[0]}
            else:
                current = self._source(package)
            changed = [name for name, digest in current.items() if previous.get(name) != digest]
            if edited is None:
                changed.extend(sorted(previous.keys() - current.keys()))
            if changed and (edited is not None or self._images(package) == images):
                return changed
        except (OSError, RuntimeError, ValueError):
            pass
        return []


def _output_evidence(package: Path) -> str:
    """Bind membership measurements to the same bounded, readable output tables."""
    from tools.layer_evidence import _tables
    folder = package / "example_output"
    hashes = {name: _digest(folder / name, 1 << 20)[0] for name, _, _ in _tables(folder)}
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


def matches_review_inputs(package: Path, review: dict) -> bool:
    """A captured input revision must still match for this review to be reused.

    Standalone image comparisons and older receipts may have no package
    snapshot. They continue to use the image and table checks at the caller.
    This function never grants approval.
    """
    if "visual_candidate" not in review:
        return True
    candidate = review["visual_candidate"]
    if not isinstance(candidate, dict) or not isinstance(candidate.get("input_sha256"), str):
        return False
    try:
        package = package.absolute()
        if "output_evidence_sha256" in candidate and _output_evidence(package) != candidate["output_evidence_sha256"]:
            return False
        if "helper_sha256" in candidate:
            scripts = _scripts(package)
            helpers = {k: _digest(package / k, 4 << 20)[0] for k in scripts - _ENTRIES}
            if helpers != candidate["helper_sha256"]:
                return False
        return _inputs(package / "example_input") == candidate["input_sha256"]
    except (OSError, RuntimeError, ValueError):
        return False


def _summary(review: dict) -> dict:
    stats = {}
    audit = review.get("text_collision_audit")
    if isinstance(audit, dict) and audit.get("available") is True:
        from tools.vector_ring import occupancy_summary
        match = audit.get("membership_coverage")
        stats.update(occupancy_summary(match))
        alignment = match.get("angular_alignment") if isinstance(match, dict) else None
        if isinstance(alignment, dict):
            n, seen, placed = match.get("input_items"), alignment.get("name_rays_measured"), alignment.get("name_rays_in_own_slot")
            if all(type(i) is int for i in (n, seen, placed)) and 12 <= n == seen <= 8000 and 0 <= placed <= n:
                stats.update(measured_names=seen, names_in_own_slot=placed)
        for key in ("total_labels", "collision_count", "clipped_count"):
            value = audit.get(key)
            if type(value) is int and 0 <= value <= 10**9:
                stats[key] = value
        ring = audit.get("radial_capacity")
        probe = ring.get("one_row_probe") if isinstance(ring, dict) else None
        if isinstance(probe, dict) and probe.get("names") == stats.get("measured_names"):
            n, near = probe.get("names"), probe.get("current_names_within_1pt_of_baseline")
            if type(n) is int and type(near) is int and 0 <= near <= n:
                stats["names_near_baseline"] = near
        ink = ring.get("ink") if isinstance(ring, dict) else None
        if isinstance(ink, dict) and ink.get("available") is True and not ink.get("partial_coverage"):
            wanted, measured, contacts = ring.get("radial_labels"), ink.get("label_count"), ink.get("contact_count")
            if (type(wanted) is int and type(measured) is int and 0 < wanted <= measured <= 10000
                    and type(contacts) is int and 0 <= contacts <= 10**9):
                stats["ink_contacts"] = contacts
                stats["ink_measured"] = measured
    scores = review.get("dimension_scores")
    if isinstance(scores, dict):
        for key in _DIMENSIONS:
            value = scores.get(key)
            if type(value) in (int, float) and 0 <= value <= 100:
                stats[key] = value
    return stats


def _regressions(old: dict, new: dict) -> list[str]:
    flags = []
    for key, current in new.items():
        prior = old.get(key)
        if type(prior) not in (int, float) or not 0 <= prior <= 10**9:
            continue
        if key == "total_labels" and prior - current >= max(5, prior * .2):
            flags.append(f"可检测文字从 {prior} 项减至 {current} 项，核对是否缺字或转为路径")
        elif key == "collision_count" and current - prior >= max(3, prior * .25):
            flags.append(f"文字框相交从 {prior} 对增至 {current} 对")
        elif key == "clipped_count" and current > prior:
            flags.append(f"文字裁切从 {prior} 项增至 {current} 项")
        elif key == "ink_contacts" and current > prior and old.get("ink_measured") == new.get("ink_measured"):
            flags.append(f"相同检测数量下，环周字形接触从 {prior} 对增至 {current} 对")
        elif (key == "names_near_baseline" and old.get("measured_names") == new.get("measured_names")
              and prior-current >= max(10, .2*prior)):
            flags.append(f"靠近共同起排线的名称从 {prior} 个减至 {current} 个，核对原图的行数与字距")
        elif (key == "names_in_own_slot" and current < prior and old.get("measured_names") == new.get("measured_names")):
            flags.append(f"名称基线对准本格的数量从 {prior} 降至 {current}，请检查避让是否造成错位")
        elif (key == "possible_radial_slots" and current < prior
              and all(old.get(k) == new.get(k) for k in ("grid_id", "cells_measured", "ray_basis"))):
            flags.append(f"同一圈格子中有名称指向的格数从 {prior} 降至 {current}，先核实引线和标注规则")
        elif key in _DIMENSIONS and 100 >= prior >= current + 15:
            flags.append(f"{_DIMENSIONS[key]}评分从 {prior} 降至 {current}，需目视复核")
    return flags


def _comparable(candidate: Path, number: int, record: dict) -> dict:
    path = candidate / "snapshot.json"
    _digest(path, 8192)
    prior = json.loads(path.read_bytes())
    if (not isinstance(prior, dict) or prior.get("round") != number
            or prior.get("reference_sha256") != record["reference_sha256"]
            or prior.get("input_sha256") != record["input_sha256"]):
        return {}
    files = prior.get("files")
    if (not isinstance(files, dict) or not _valid_files(files) or files.keys() != record["files"].keys()
            or not isinstance(prior.get("stats"), dict)):
        return {}
    remaining = _LIMIT
    for name, expected in files.items():
        digest, size = _digest(candidate / name, remaining)
        remaining -= size
        if digest != expected:
            return {}
    return prior


def _collision_baseline(old: dict, current: dict) -> bool:
    # Fewer collisions obtained by clipping or dropping text are not an improvement.
    keys = ("total_labels", "collision_count", "clipped_count")
    if not all(type(s.get(k)) is int and 0 <= s[k] <= 10**9 for s in (old, current) for k in keys):
        return False
    return (old["clipped_count"] == 0 and old["total_labels"] >= current["total_labels"] > 0
            and bool(_regressions({"collision_count": old["collision_count"]}, current)))


def _previous(folder: Path, index: int, record: dict) -> dict:
    # Keep the last draft for paired feedback and check a bounded history for slow drift.
    result, current = {}, record["stats"]
    best_count = None
    check_collisions = True
    last, most_text = None, None
    seen = set()
    for number in range(index - 1, max(0, index - 9), -1):
        candidate = folder / f"round_{number}" / "candidate"
        try:
            prior = _comparable(candidate, number, record)
        except (OSError, ValueError, RuntimeError):
            continue
        if not prior:
            continue
        png = prior["files"][_PNG]
        if png == record["files"][_PNG]:
            if not result:
                return {}
            continue
        if png in seen:
            continue
        seen.add(png)
        stats = prior["stats"]
        if not result:
            result = {"previous_round": number, "previous_path": f"_work/visual_audit/round_{number}/candidate",
                      "regressions": _regressions(stats, current)}
            check_collisions = (current.get("collision_count", 0) >= 3 and not
                                _regressions({"collision_count": stats.get("collision_count")}, current))
            old, new = stats.get("total_labels"), current.get("total_labels")
            if (type(old) is int and type(new) is int and 0 <= new < old <= 10000
                    and not _regressions({"total_labels": old}, current)):
                last = old
            if not check_collisions and last is None:
                break
            continue
        if (check_collisions and _collision_baseline(stats, current)
              and (best_count is None or stats["collision_count"] < best_count)):
            best_count = stats["collision_count"]
            result.update(baseline_round=number, baseline_path=f"_work/visual_audit/round_{number}/candidate")
        if last is not None:
            labels = stats.get("total_labels")
            # Only trace a continuous decline. Compare coverage even when the
            # older draft had collisions, never recommend adopting that PDF.
            if type(labels) is not int or not last < labels <= 10000:
                last = None
            else:
                last = labels
                if _regressions({"total_labels": labels}, current):
                    most_text = (number, labels)
            if last is None and not check_collisions:
                break
    if best_count is not None:
        drift = _regressions({"collision_count": best_count}, current)[0]
        result["regressions"].append(f"与第 {result['baseline_round']} 轮相比，{drift}")
    if most_text:
        number, labels = most_text
        loss = _regressions({"total_labels": labels}, current)[0]
        result["coverage_round"] = number
        result["coverage_path"] = f"_work/visual_audit/round_{number}/candidate"
        result["regressions"].append(f"自第 {number} 轮起连续减少，{loss}。仅比较覆盖范围，旧稿可能仍有重叠")
    if result.get("regressions"):
        result["advice"] = ("对照前稿和当前图，保留已验证的改进。若确认退步，参考前稿代码局部修复，"
                            "重新渲染并评审。旧稿及其评分不能用作本轮验收。")
    return result


def archive_candidate(package: Path, round_dir: Path, review: dict) -> dict:
    """Publish an immutable-by-convention copy atomically, outside the delivered package."""
    try:
        if not isinstance(review, dict) or review.get("ok") is not True or review.get("reused_review"):
            return {}
        index, checked = review.get("round_index"), review.get("reviewed_files")
        package, round_dir = package.absolute(), round_dir.absolute()
        if (type(index) is not int or not 1 <= index < 10**9 or not isinstance(checked, dict)
                or set(checked) != {_PNG, _PDF, _REF} or package.name != "package"
                or round_dir != package.parent / "_work" / "visual_audit" / f"round_{index}"
                or round_dir.resolve(strict=True) != round_dir or package.resolve(strict=True) != package):
            return {}
        dest = round_dir / "candidate"
        if dest.exists() or dest.is_symlink() or _digest(package / _REF, _LIMIT)[0] != checked[_REF]:
            return {}
        scripts = _scripts(package)
        inputs = _inputs(package / "example_input")
        audit = review.get("text_collision_audit")
        evidence = (_output_evidence(package) if isinstance(audit, dict) and audit.get("membership_coverage")
                    else None)
        saved, remaining = {}, _LIMIT
        with tempfile.TemporaryDirectory(dir=round_dir, prefix=".save-") as scratch:
            staged = Path(scratch) / "candidate"
            (staged / "example_output").mkdir(parents=True)
            for name in sorted(_BASE | scripts):
                limit = remaining if name in (_PNG, _PDF) else min(remaining, 4 << 20)
                digest, size = _digest(package / name, limit, staged / name)
                if name in checked and digest != checked[name]:
                    return {}
                remaining -= size
                saved[name] = digest
            record = {"round": index, "input_sha256": inputs, "reference_sha256": checked[_REF],
                      "files": saved, "stats": _summary(review)}
            (staged / "snapshot.json").write_text(json.dumps(record, indent=2), encoding="utf8")
            staged.rename(dest)
        info = {"round": index, "input_sha256": inputs, "path": f"_work/visual_audit/round_{index}/candidate",
                "helper_sha256": {k: saved[k] for k in sorted(scripts - _ENTRIES)}}
        if evidence:
            info["output_evidence_sha256"] = evidence
        try:
            info.update(_previous(round_dir.parent, index, record))
        except (OSError, ValueError, RuntimeError):
            pass  # A corrupt or incomplete earlier archive cannot invalidate this one.
        return {"visual_candidate": info}
    except (OSError, ValueError, RuntimeError):
        return {}
