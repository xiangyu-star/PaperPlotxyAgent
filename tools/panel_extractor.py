import json
from pathlib import Path

try:
    from PIL import Image
    HAS_PIL = True
except ImportError:
    HAS_PIL = False


class PanelExtractor:
    def extract_panel(
        self,
        full_figure_path: str | Path,
        target_panel: str,
        job_dir: Path,
        bounding_box: dict | None = None,
    ) -> Path:
        full_figure_path = Path(full_figure_path).resolve()
        if not full_figure_path.exists():
            raise FileNotFoundError(f"Figure not found: {full_figure_path}")

        analysis_dir = job_dir / "analysis"
        analysis_dir.mkdir(parents=True, exist_ok=True)
        input_dir = job_dir / "input"
        input_dir.mkdir(parents=True, exist_ok=True)

        panel_dest = input_dir / f"publication_{target_panel}.png"
        panel_info = {
            "panel_id": target_panel,
            "bounding_box": bounding_box or {},
            "method": "manual" if bounding_box else "fallback_copy",
            "confidence": 0.0,
            "manual_override": bounding_box is not None,
        }

        if HAS_PIL and bounding_box:
            try:
                img = Image.open(full_figure_path)
                x = bounding_box.get("x", 0)
                y = bounding_box.get("y", 0)
                w = bounding_box.get("width", img.width)
                h = bounding_box.get("height", img.height)
                cropped = img.crop((x, y, x + w, y + h))
                cropped.save(panel_dest)
                panel_info["method"] = "pil_crop"
                panel_info["confidence"] = 1.0
            except Exception:
                pass

        if not panel_dest.exists():
            import shutil
            shutil.copy2(full_figure_path, panel_dest)
            panel_info["method"] = "fallback_copy"
            panel_info["confidence"] = 0.3

        with open(analysis_dir / "panel_detection.json", "w", encoding="utf-8") as f:
            json.dump(panel_info, f, indent=2)

        return panel_dest
