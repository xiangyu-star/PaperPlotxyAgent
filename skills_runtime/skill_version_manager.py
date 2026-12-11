import json
from datetime import datetime, timezone
from pathlib import Path


class SkillVersionManager:
    def __init__(self, skills_dir: str | Path, changelog_path: str | Path):
        self.skills_dir = Path(skills_dir)
        self.changelog_path = Path(changelog_path)

    def promote_candidate(
        self,
        skill_name: str,
        candidate_dir: Path,
        regression_report: dict,
    ) -> dict:
        target_dir = self.skills_dir / skill_name
        target_dir.mkdir(parents=True, exist_ok=True)

        candidate_skill = candidate_dir / "SKILL.md"
        if not candidate_skill.exists():
            raise FileNotFoundError(f"Candidate SKILL.md not found: {candidate_skill}")

        old_content = ""
        target_file = target_dir / "SKILL.md"
        if target_file.exists():
            old_content = target_file.read_text(encoding="utf-8")

        new_content = candidate_skill.read_text(encoding="utf-8")
        target_file.write_text(new_content, encoding="utf-8")

        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "skill": skill_name,
            "version": self._next_version(skill_name),
            "regression_report": regression_report,
            "changes": "Candidate promoted",
            "approved": False,
            "approved_by": None,
        }

        changelog = []
        if self.changelog_path.exists():
            changelog_text = self.changelog_path.read_text(encoding="utf-8")
            if changelog_text.strip():
                changelog = json.loads(changelog_text)

        changelog.append(entry)
        with open(self.changelog_path, "w", encoding="utf-8") as f:
            json.dump(changelog, f, indent=2, ensure_ascii=False)

        return entry

    def _next_version(self, skill_name: str) -> str:
        changelog = []
        if self.changelog_path.exists():
            try:
                changelog_text = self.changelog_path.read_text(encoding="utf-8")
                if changelog_text.strip():
                    changelog = json.loads(changelog_text)
            except Exception:
                pass

        count = sum(1 for e in changelog if e.get("skill") == skill_name)
        return f"v0.{count + 1}.0"
