"""Recognise a second local name for a static file in the same live job."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import tempfile
from urllib.parse import urlsplit


# Limit reuse to formats already checked in the downloader. Requests to
# an existing destination always go through the normal refresh logic.
_ARCHIVES = {".zip", ".xlsx", ".gz", ".tgz", ".pdf"}


def _kind(path: Path) -> str:
    ext = path.suffix.lower()
    if ext not in _ARCHIVES:
        return ""
    if ext == ".gz":
        return path.with_suffix("").suffix.lower() + ext
    return ext


def _key(work: Path | None, url: str, target: Path):
    if work is None or not _kind(target) or not url.startswith("https://"):
        return None
    try:
        parsed = urlsplit(url)
        if parsed.username is not None or not parsed.hostname or parsed.query or parsed.fragment:
            return None
        root = work.resolve()
        if (target.resolve() != target or not target.is_relative_to(root)
                or root.name != "_work" or root != work or work.is_symlink()):
            return None
        return root, sha256(url.encode()).digest(), _kind(target)
    except (OSError, ValueError, RuntimeError):
        return None


class DownloadAliases:
    """Job-local receipts. Keep URL hashes in memory and verify files on reuse."""

    def __init__(self):
        self._saved: dict[tuple, tuple] = {}

    def clear(self):
        self._saved.clear()

    def remember(self, work, url, target, size, digest, content_type, inventory):
        key = _key(work, url, target)
        if not key:
            return
        self._saved.pop(key, None)
        if size < (1 << 20):
            return
        if target.suffix.lower() in {".gz", ".tgz"} and not inventory.get("gzip_layers_detected"):
            return
        if len(self._saved) >= 64:
            self._saved.pop(next(iter(self._saved)))
        self._saved[key] = (target, size, digest, content_type, dict(inventory))

    def reuse(self, work, url, target, limit):
        key = _key(work, url, target)
        if not key or key not in self._saved:
            return None
        source, size, expected, mime, inventory = self._saved[key]
        if source == target or size > limit:
            return None
        scratch = None
        try:
            if (target.exists() or target.is_symlink() or source.is_symlink()
                    or source.resolve() != source or not source.is_file()
                    or source.stat().st_nlink != 1 or source.stat().st_size != size):
                return None
            digest = sha256()
            with source.open("rb") as inp, tempfile.NamedTemporaryFile(
                    dir=target.parent, prefix=".alias-", suffix=".part", delete=False) as out:
                scratch = Path(out.name)
                remaining = size
                while remaining:
                    block = inp.read(min(1 << 20, remaining))
                    if not block:
                        return None
                    digest.update(block)
                    out.write(block)
                    remaining -= len(block)
                if inp.read(1) or digest.hexdigest() != expected:
                    return None
            if target.exists() or target.is_symlink() or target.resolve() != target:
                return None
            scratch.replace(target)
            scratch = None
            return {"ok": True, "url": url, "file_path": str(target), "size_bytes": size,
                    "sha256": expected, "content_type": mime, "resumed_from": 0, **inventory,
                    "reused_from": str(source), "transfer_bytes": 0,
                    "source_note": "Same URL and verified bytes under a second name in this job. "
                                   "Count both paths as one source. A filename cannot establish the dataset version."}
        except (OSError, RuntimeError, ValueError):
            return None
        finally:
            if scratch is not None:
                try:
                    scratch.unlink(missing_ok=True)
                except OSError:
                    pass
