"""Measure single-parameter PNG changes without touching the delivery render."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import time

from PIL import Image


def _pixels(path: Path):
    with Image.open(path) as image:
        if image.width * image.height > 50_000_000:
            raise ValueError("Preview exceeds 50 megapixels")
        return image.size, hashlib.sha256(image.convert("RGBA").tobytes()).hexdigest()


def probe_parameters(case: Path, changes, context, run, equal) -> dict:
    """Render twice to detect noise. Vary one key per clean plot invocation."""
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

    deadline = time.monotonic() + 180

    def render(values):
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
            if remaining < 5:
                raise TimeoutError("Probe time limit reached")
            response = run(script_path=str(target / f"plot.{ext}"), language="r" if ext == "R" else "python",
                           args=["--config", "../_work/overrides.json"], timeout_seconds=remaining)
            if not response.get("ok"):
                raise ValueError(response.get("failure_kind") or response.get("error") or "render_failed")
            path = target / "example_output/preview.png"
            if path.resolve() != path or not path.is_file():
                raise ValueError("Expected a fresh example_output/preview.png")
            return _pixels(path)

    try:
        before = render(context)
        if before != render(context):
            return {"ok": False, "error": "Unstable baseline. Fix random seeds or ordering before comparison."}
    except (ValueError, OSError) as exc:
        return {"ok": False, "error": f"Baseline failed: {exc}"}
    errors = {}
    for name, value in changes.items():
        if name in results:
            continue
        try:
            after = render({**context, name: value})
            results[name] = "image_changed" if after != before else "unchanged"
        except (ValueError, OSError) as exc:
            results[name] = "error"
            errors[name] = str(exc)[:240]
    return {"ok": all(v == "image_changed" for v in results.values()), "status": results,
            "errors": errors, "baseline_rgba_sha256": before[1],
            "scope": "PNG pixels and size only. Check visibility switches, data coverage and rounding "
                     "before diagnosing an unused parameter. Test paths and exports separately."}
