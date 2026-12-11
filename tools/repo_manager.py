import json
import subprocess
from pathlib import Path


class RepoManager:
    def __init__(self):
        pass

    def clone_repository(
        self,
        repo_url: str,
        target_dir: Path,
        branch: str | None = None,
        commit: str | None = None,
        timeout_seconds: int = 300,
        overwrite: bool = True,
    ) -> dict:
        target_dir = Path(target_dir).resolve()
        if target_dir.exists():
            if overwrite:
                import shutil
                shutil.rmtree(target_dir)
            else:
                raise FileExistsError(f"Target directory already exists: {target_dir}")

        cmd = ["git", "clone", repo_url, str(target_dir)]
        if branch:
            cmd.insert(3, "-b")
            cmd.insert(4, branch)

        result = {
            "repository_url": repo_url,
            "branch": branch or "default",
            "commit": commit or "",
            "local_path": str(target_dir),
            "clone_success": False,
            "error": None,
        }

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
            if proc.returncode != 0:
                result["error"] = proc.stderr.strip() or proc.stdout.strip()
                return result

            if commit:
                subprocess.run(
                    ["git", "checkout", commit],
                    cwd=str(target_dir),
                    capture_output=True,
                    text=True,
                    timeout=60,
                )

            commit_hash = self._get_head_commit(target_dir)
            result["commit"] = commit_hash
            result["clone_success"] = True

        except subprocess.TimeoutExpired:
            result["error"] = f"Clone timed out after {timeout_seconds}s"
        except FileNotFoundError:
            result["error"] = "git command not found. Is Git installed?"
        except Exception as e:
            result["error"] = str(e)

        return result

    def save_repository_info(self, info: dict, output_path: Path) -> None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(info, f, indent=2, ensure_ascii=False)

    def _get_head_commit(self, repo_path: Path) -> str:
        try:
            proc = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=str(repo_path),
                capture_output=True,
                text=True,
                timeout=30,
            )
            if proc.returncode == 0:
                return proc.stdout.strip()
        except Exception:
            pass
        return ""

    def repository_exists(self, repo_path: Path) -> bool:
        git_dir = Path(repo_path) / ".git"
        return git_dir.exists()
