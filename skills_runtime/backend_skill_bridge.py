"""Bridge between PaperPlotxyAgent and the latest `paper-figure-reproduction-backend` Skill.

Provides:
- Skill directory resolution (synced `.agents/skills/paper-figure-reproduction-backend`
  with fallback to user Codex skill directory).
- Stage-specific instruction/prompt loading (source discovery, workflow gates,
  scientific contract, visual/release audit) for GPT / DeepSeek / Kimi providers.
- Subprocess wrappers for `scripts/new_case.py`, `scripts/audit_package.py`,
  and `scripts/visual_compare.py`.
"""
import subprocess
import os
import sys
from pathlib import Path


STAGE_REFERENCES = {
    "radial_layout": ["references/radial-layout.md"],
    "source_discovery": [
        "references/source-and-evidence-model.md",
        "references/workflow-and-decision-gates.md",
        "references/user-driven-repair-patterns.md",
    ],
    "scientific_contract": [
        "references/scientific-backend-and-parameters.md",
        "references/delivery-and-file-contract.md",
    ],
    "reconstruction_r": [
        "references/scientific-backend-and-parameters.md",
        "references/delivery-and-file-contract.md",
        "references/publication-artwork-standards.md",
        "references/user-driven-repair-patterns.md",
        "references/panel-style-and-cache.md",
    ],
    "reconstruction_python": [
        "references/python-architecture.md",
        "references/scientific-backend-and-parameters.md",
        "references/delivery-and-file-contract.md",
        "references/publication-artwork-standards.md",
        "references/panel-style-and-cache.md",
    ],
    "manuals": [
        "references/gsea-report-alignment.md",
        "references/compact-package-and-manuals.md",
        "references/reference-package-alignment.md",
    ],
    "visual_release": [
        "references/visual-report-release.md",
        "references/publication-artwork-standards.md",
        "references/panel-style-and-cache.md",
        "references/compact-package-and-manuals.md",
        "references/delivery-and-file-contract.md",
    ],
}


class BackendSkillBridge:
    SKILL_NAME = "paper-figure-reproduction-backend"

    def __init__(self, project_root: str | Path | None = None, skill_dir: str | Path | None = None):
        self.project_root = Path(project_root).resolve() if project_root else Path(__file__).resolve().parent.parent
        self.skill_dir = self._resolve_skill_dir(skill_dir)

    def _resolve_skill_dir(self, explicit: str | Path | None) -> Path:
        candidates = []
        if explicit:
            candidates.append(Path(explicit))
        candidates.append(self.project_root / ".agents" / "skills" / self.SKILL_NAME)
        candidates.append(Path.home() / ".codex" / "skills" / self.SKILL_NAME)
        for cand in candidates:
            if (cand / "SKILL.md").exists():
                return cand.resolve()
        raise FileNotFoundError(
            f"Skill '{self.SKILL_NAME}' not found in: {[str(c) for c in candidates]}"
        )

    def info(self) -> dict:
        refs = sorted(
            str(p.relative_to(self.skill_dir)).replace("\\", "/")
            for p in (self.skill_dir / "references").glob("*.md")
        ) if (self.skill_dir / "references").exists() else []
        scripts = sorted(
            str(p.relative_to(self.skill_dir)).replace("\\", "/")
            for p in (self.skill_dir / "scripts").glob("*.py")
        ) if (self.skill_dir / "scripts").exists() else []
        return {
            "skill_name": self.SKILL_NAME,
            "skill_dir": str(self.skill_dir),
            "skill_md_exists": (self.skill_dir / "SKILL.md").exists(),
            "references": refs,
            "missing_references": sorted({ref for paths in STAGE_REFERENCES.values() for ref in paths} - set(refs)),
            "scripts": scripts,
            "stages": list(STAGE_REFERENCES.keys()),
        }

    def read_skill_md(self) -> str:
        return (self.skill_dir / "SKILL.md").read_text(encoding="utf-8")

    def read_reference(self, rel_path: str) -> str:
        target = self.skill_dir / rel_path
        if not target.exists():
            raise FileNotFoundError(f"Reference not found in skill: {target}")
        return target.read_text(encoding="utf-8")

    def build_stage_prompt(self, stage: str = "source_discovery", include_skill_md: bool = True) -> str:
        parts = []
        if include_skill_md:
            parts.append(self.read_skill_md().strip())
        for rel in STAGE_REFERENCES.get(stage, []):
            parts.append(f"--- REFERENCE: {rel} ---\n{self.read_reference(rel).strip()}")
        return "\n\n".join(parts)

    def _run_script(self, script_name: str, args: list[str], cwd: Path | None = None) -> dict:
        script_path = self.skill_dir / "scripts" / script_name
        if not script_path.exists():
            raise FileNotFoundError(f"Skill script not found: {script_path}")
        cmd = [sys.executable, "-X", "utf8", "-B", str(script_path), *args]
        res = subprocess.run(
            cmd,
            cwd=str(cwd or self.project_root),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return {
            "command": cmd,
            "returncode": res.returncode,
            "passed": res.returncode == 0,
            "stdout": res.stdout,
            "stderr": res.stderr,
        }

    def run_new_case(self, args: list[str], cwd: Path | None = None) -> dict:
        return self._run_script("new_case.py", args, cwd=cwd)

    def run_audit_package(self, package_dir: str | Path, extra_args: list[str] | None = None) -> dict:
        args = [str(Path(package_dir).resolve()), *(extra_args or [])]
        return self._run_script("audit_package.py", args)

    def run_report_audit(self, package_dir: str | Path, reference: str | Path | None = None,
                         *, static_only: bool = False) -> dict:
        args = [str(Path(package_dir).resolve())]
        if reference:
            args.append(str(Path(reference).resolve()))
        if static_only:
            args.append("--static-only")
        return self._run_script("audit_gsea_report.py", args)

    def run_visual_compare(self, args: list[str]) -> dict:
        return self._run_script("visual_compare.py", args)
