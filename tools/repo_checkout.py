"""Stage public checkouts privately and publish only verified results."""
import os
from pathlib import Path
import subprocess
import tempfile

from tools.script_process import run_script


SOURCE_SUFFIXES = {".r", ".rmd", ".py", ".md", ".qmd", ".ipynb", ".jl", ".sh",
                   ".m", ".pl", ".smk", ".yml", ".yaml", ".toml", ".rproj", ".rprofile"}


def checkout_info(folder: Path) -> dict:
    inventory = folder / ".git" / "paperplot-tree.txt"
    if not inventory.parent.is_symlink() and inventory.is_file() and not inventory.is_symlink():
        return {"checkout_mode": "code_only", "file_inventory": str(inventory),
                "notice": "Only code and documentation were checked out. Read the full tracked "
                          "file list and fetch required data separately at the recorded commit."}
    return {"checkout_mode": "full"}


def _git(*args, cwd, timeout=30):
    result = run_script(["git", *args], cwd=str(cwd), timeout=timeout,
                        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if result.returncode:
        raise subprocess.CalledProcessError(result.returncode, args, stderr=result.stderr)
    return result.stdout


def _checkout_sources(folder: Path):
    tree = _git("ls-tree", "-rz", "HEAD", cwd=folder)
    files, sources = [], []
    for row in tree.split(b"\0"):
        if not row:
            continue
        info, path = row.split(b"\t", 1)
        if info.split()[0] not in (b"100644", b"100755"):
            continue
        name = path.decode("utf-8", "replace")
        files.append(name)
        file = Path(name)
        if file.suffix.lower() in SOURCE_SUFFIXES or file.name.lower() in ("readme", "makefile", "requirements.txt"):
            sources.append(path)
    if not sources:
        raise ValueError("No tracked source files found for a partial checkout.")
    # Sparse checkout prefetches matched blobs in one batch, including names
    # containing spaces or glob metacharacters. Build patterns from trusted types.
    spec = folder / ".git" / "info" / "sparse-checkout"
    spec.parent.mkdir(exist_ok=True)
    patterns = ["*" + ext for ext in sorted(SOURCE_SUFFIXES)] + ["readme", "makefile", "requirements.txt"]
    patterns = ["".join("[" + ch + ch.upper() + "]" if ch.isalpha() else ch for ch in item)
                for item in patterns]
    spec.write_text("\n".join(patterns) + "\n", encoding="utf-8")
    _git("config", "core.sparseCheckout", "true", cwd=folder)
    _git("config", "core.sparseCheckoutCone", "false", cwd=folder)
    _git("checkout", "-q", "--detach", "HEAD", cwd=folder, timeout=120)
    if not any((folder / os.fsdecode(name)).is_file() for name in sources):
        raise ValueError("Sparse checkout did not materialize any source files.")
    (folder / ".git" / "paperplot-tree.txt").write_text("\n".join(files) + "\n", encoding="utf-8")


def checkout(url: str, target: Path, *, overwrite=False, code_only=False) -> dict:
    """Retry a timed-out full checkout once with a blob-filtered code checkout."""
    target = target.absolute()
    base = {"repository_url": url, "local_path": str(target), "reused_existing": False}
    for partial in ([True] if code_only else [False, True]):
        try:
            with tempfile.TemporaryDirectory(prefix=".fetch-", dir=target.parent) as tmp:
                folder = Path(tmp) / "source"
                flags = ["--filter=blob:none", "--no-checkout"] if partial else []
                _git("clone", "--depth", "1", *flags, url, str(folder), cwd=tmp, timeout=90 if partial else 180)
                head = _git("rev-parse", "--verify", "HEAD", cwd=folder).decode().strip()
                if not head:
                    raise ValueError("No commit in checkout.")
                if partial:
                    _checkout_sources(folder)
                backup = Path(tmp) / "previous"
                if target.exists():
                    if not overwrite or target.is_symlink():
                        raise ValueError("Checkout destination occupied.")
                    target.rename(backup)
                try:
                    folder.rename(target)
                except OSError:
                    if backup.exists():
                        backup.rename(target)
                    raise
                return {**base, "clone_success": True, "commit": head, **checkout_info(target),
                        "timeout_fallback": partial and not code_only}
        except subprocess.TimeoutExpired:
            if not partial:
                continue
            return {**base, "clone_success": False, "error": "Source checkout timed out. Inspect the public tree API."}
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            return {**base, "clone_success": False, "error": type(exc).__name__,
                    "detail": (getattr(exc, "stderr", b"") or b"").decode("utf8", "replace")[:500]}
