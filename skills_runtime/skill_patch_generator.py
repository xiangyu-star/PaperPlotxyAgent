import json
from datetime import datetime, timezone
from pathlib import Path


class SkillPatchGenerator:
    def __init__(self, deepseek_provider=None):
        self.deepseek = deepseek_provider

    def generate_patch(
        self,
        skill_name: str,
        current_skill_path: Path,
        failure_context: dict,
        candidates_dir: Path,
    ) -> dict:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        candidate_dir = candidates_dir / skill_name / timestamp
        candidate_dir.mkdir(parents=True, exist_ok=True)

        current_content = ""
        if current_skill_path.exists():
            current_content = current_skill_path.read_text(encoding="utf-8")

        new_content = self._propose_new_skill(
            skill_name, current_content, failure_context
        )

        patch_diff = self._generate_diff(current_content, new_content)

        reason = {
            "skill": skill_name,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "failure_context": failure_context,
            "changes_summary": self._summarize_changes(current_content, new_content),
            "risks": ["May need regression testing", "Verify with golden example"],
        }

        skill_path = candidate_dir / "SKILL.md"
        skill_path.write_text(new_content, encoding="utf-8")

        diff_path = candidate_dir / "patch.diff"
        diff_path.write_text(patch_diff, encoding="utf-8")

        reason_path = candidate_dir / "reason.json"
        with open(reason_path, "w", encoding="utf-8") as f:
            json.dump(reason, f, indent=2, ensure_ascii=False)

        return {
            "candidate_dir": str(candidate_dir),
            "skill_path": str(skill_path),
            "diff_path": str(diff_path),
            "reason_path": str(reason_path),
            "changes": reason["changes_summary"],
        }

    def _propose_new_skill(self, skill_name: str, current: str, context: dict) -> str:
        if self.deepseek:
            prompt = (
                f"Current Skill '{skill_name}' content:\n\n{current}\n\n"
                f"The following error occurred:\n{json.dumps(context, indent=2)}\n\n"
                f"Propose an improved version of this Skill that addresses the issue. "
                f"Output only the new SKILL.md content."
            )
            try:
                return self.deepseek.chat([{"role": "user", "content": prompt}])
            except Exception:
                pass

        improved = current + "\n\n## Auto-generated note\n"
        improved += f"Patch generated for failure: {context.get('error', 'unknown')}\n"
        return improved

    def _generate_diff(self, old: str, new: str) -> str:
        import difflib
        return "".join(difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile="current/SKILL.md",
            tofile="candidate/SKILL.md",
        ))

    def _summarize_changes(self, old: str, new: str) -> list[str]:
        old_lines = set(old.splitlines())
        new_lines = set(new.splitlines())
        added = new_lines - old_lines
        removed = old_lines - new_lines
        summary = []
        for line in list(added)[:5]:
            summary.append(f"+ {line.strip()[:80]}")
        for line in list(removed)[:5]:
            summary.append(f"- {line.strip()[:80]}")
        return summary
