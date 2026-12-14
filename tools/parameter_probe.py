"""Measure single-parameter PNG changes without touching the delivery render."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from PIL import Image


# The two noise checks and up to six independent renders share a single clock.
_BATCH_SECONDS = 420
_MAX_RENDER_SECONDS = 180
_MIN_RENDER_SECONDS = 5  # The script runner rounds smaller requests up to five.


def _pixels(path: Path):
    with Image.open(path) as image:
        if image.width * image.height > 50_000_000:
            raise ValueError("Preview exceeds 50 megapixels")
        return image.size, hashlib.sha256(image.convert("RGBA").tobytes()).hexdigest()


def _probe_key(package, paths, changes, context):
    """Bind evidence to the exact files copied into each isolated render."""
    try:
        payload = json.dumps([str(package), changes, context], ensure_ascii=True,
                             sort_keys=True, allow_nan=False, separators=(",", ":"))
        key = hashlib.sha256(payload.encode())
        for path in sorted(paths):
            if path.is_symlink() or path.resolve() != path or not path.is_file():
                return None
            key.update(b"\0" + path.relative_to(package).as_posix().encode() + b"\0")
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1 << 20), b""):
                    digest.update(chunk)
            key.update(digest.digest())
        return key.hexdigest()
    except (OSError, TypeError, ValueError, RuntimeError):
        return None


def probe_parameters(case: Path, changes, context, run, equal, *, cache=None) -> dict:
    """Render twice to detect noise. Vary one key per clean plot invocation."""
    started = time.monotonic()
    if not isinstance(changes, dict) or not 1 <= len(changes) <= 6 or not isinstance(context, dict):
        return {"ok": False, "error": "Use one to six visual changes and an optional shared context object."}
    case = case.resolve()
    package, work = case / "package", case / "_work"
    entries = [ext for ext in ("py", "R") if (package / f"plot.{ext}").is_file()]
    if len(entries) != 1 or work.resolve() != work or package.resolve() != package:
        return {"ok": False, "error": "Expected one local plot entry in the active package."}
    ext = entries[0]
    paths = [package / name for name in ("backend_contract.json", f"main.{ext}", f"plot.{ext}")]
    inputs = package / "example_input"
    if not inputs.is_dir() or inputs.resolve() != inputs:
        return {"ok": False, "error": "Expected a local example_input directory."}
    for path in inputs.rglob("*"):
        if path.is_symlink() or path.resolve() != path:
            return {"ok": False, "error": "Use regular files inside example_input."}
        if not path.is_dir():
            paths.append(path)
    if any(not p.is_file() or p.is_symlink() or p.resolve() != p for p in paths):
        return {"ok": False, "error": "Missing or linked backend file."}
    contract = json.loads(paths[0].read_bytes())["parameters"]
    defaults = {item["name"]: item["default"] for item in contract}
    unknown = sorted((changes.keys() | context.keys()) - defaults.keys())
    if unknown or len(defaults) != len(contract):
        return {"ok": False, "error": "Check unknown or duplicate parameter names.", "unknown": unknown}
    baseline = {**defaults, **context}
    results = {k: "same_as_baseline" for k, v in changes.items() if equal(baseline[k], v)}
    if len(results) == len(changes):
        return {"ok": False, "status": results, "error": "Choose values different from the effective baseline."}

    key = _probe_key(package, paths, changes, context) if cache is not None else None
    if key and key in cache:
        return {**json.loads(cache[key]), "reused_probe": True}

    deadline = started + _BATCH_SECONDS

    def render(values, limit=_MAX_RENDER_SECONDS, minimum=_MIN_RENDER_SECONDS):
        if deadline - time.monotonic() < minimum:
            return None
        with tempfile.TemporaryDirectory(prefix="probe-", dir=work) as tmp:
            target = Path(tmp) / "package"
            (target / "example_input").mkdir(parents=True)
            for path in paths:
                output = target / path.relative_to(package)
                output.parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(path, output)
            config = Path(tmp) / "_work/overrides.json"
            config.parent.mkdir()
            config.write_text(json.dumps(values, allow_nan=False), encoding="utf-8")
            remaining = int(deadline - time.monotonic())
            if remaining < minimum:
                return None
            timeout = min(limit, remaining)
            response = run(script_path=str(target / f"plot.{ext}"), language="r" if ext == "R" else "python",
                           args=["--config", "../_work/overrides.json"], timeout_seconds=timeout)
            if response.get("failure_kind") == "timeout":
                raise TimeoutError(f"Render did not finish within {timeout}s")
            if not response.get("ok"):
                raise ValueError(response.get("failure_kind") or response.get("error") or "render_failed")
            path = target / "example_output/preview.png"
            if path.resolve() != path or not path.is_file():
                raise ValueError("Expected a fresh example_output/preview.png")
            return _pixels(path)

    def baseline_failure(reason, message):
        status = {name: results.get(name, "not_run") for name in changes}
        return {"ok": False, "status": status, "failure_kind": reason, "error": message}

    baseline_times = []
    before = None
    for _ in range(2):
        start = time.monotonic()
        try:
            sample = render(context)
        except (TimeoutError, subprocess.TimeoutExpired):
            return baseline_failure("baseline_timeout", "Baseline timed out before any overrides were tested.")
        except (ValueError, OSError) as exc:
            return baseline_failure("baseline_error", f"Baseline failed: {exc}")
        if sample is None:
            return baseline_failure("budget_exhausted", "Probe budget exhausted before verifying the baseline.")
        if before is not None and sample != before:
            return baseline_failure("unstable_baseline", "Unstable baseline. Fix random seeds or ordering before comparison.")
        before = sample
        baseline_times.append(time.monotonic() - start)

    # A smaller retry batch gets a larger per-key window. Leave room for a
    # newly visible layer that costs more to draw than the baseline.
    share = int((deadline - time.monotonic()) / (len(changes) - len(results)))
    limit = min(_MAX_RENDER_SECONDS, max(share, math.ceil(2 * max(baseline_times) + 10)))
    minimum = min(limit, max(_MIN_RENDER_SECONDS, int(min(baseline_times) * 0.8)))
    errors = {}
    for name, value in changes.items():
        if name in results:
            continue
        try:
            after = render({**context, name: value}, limit, minimum)
            if after is None:
                results[name] = "not_run"
            else:
                results[name] = "image_changed" if after != before else "unchanged"
        except (TimeoutError, subprocess.TimeoutExpired):
            results[name] = "timeout"
        except (ValueError, OSError) as exc:
            results[name] = "error"
            errors[name] = str(exc)[:240]
    receipt = {"ok": all(v == "image_changed" for v in results.values()), "status": results,
            "errors": errors, "baseline_rgba_sha256": before[1],
            "retry_names": [k for k, v in results.items() if v in {"timeout", "not_run"}],
            "timing": {"batch_limit_seconds": _BATCH_SECONDS, "elapsed_seconds": round(time.monotonic() - started, 2),
                       "baseline_seconds": [round(t, 2) for t in baseline_times], "override_limit_seconds": limit},
            "scope": "PNG pixels and size only. A timeout or unstarted render (not_run) gives no evidence of effect. "
                     "Retry only those names in smaller groups with the same context. "
                     "Check visibility switches, data coverage and rounding "
                     "before diagnosing an unused parameter. Test paths and exports separately."}
    if receipt["ok"] and key and key == _probe_key(package, paths, changes, context):
        if len(cache) >= 16:
            cache.pop(next(iter(cache)))
        cache[key] = json.dumps(receipt)
    return receipt
