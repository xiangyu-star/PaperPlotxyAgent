"""Stage an explicitly selected article for a single reproduction task."""
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory


_FILENAME = "provided_article.pdf"


def _page_count(path: Path) -> int:
    import pymupdf

    try:
        with pymupdf.open(path) as doc:
            if not doc.is_pdf:
                raise ValueError("Choose a valid article PDF.")
            # Owner-protected documents can open without a user password.
            if doc.needs_pass or doc.is_encrypted or doc.xref_get_key(-1, "Encrypt")[0] != "null":
                raise ValueError("Choose an unencrypted article PDF.")
            if doc.page_count < 1:
                raise ValueError("The article PDF has no pages.")
            doc.load_page(0)
            return doc.page_count
    except (RuntimeError, IndexError):
        # Release any handles in MuPDF's traceback before removing the
        # temporary file on Windows, which forbids unlinking open files.
        pass
    raise ValueError("The article PDF could not be opened.")


def _copy_pdf(source: Path, staged: Path) -> str:
    digest = sha256()
    with source.open("rb") as inp, staged.open("xb") as out:
        initial = os.fstat(inp.fileno())
        if inp.read(5) != b"%PDF-":
            raise ValueError("The selected file is missing a PDF header.")
        inp.seek(0)
        while chunk := inp.read(1024 * 1024):
            digest.update(chunk)
            out.write(chunk)
        final = os.fstat(inp.fileno())
        if out.tell() != initial.st_size or final.st_mtime_ns != initial.st_mtime_ns:
            raise ValueError("The selected article changed during staging. Retry with a stable PDF.")
    return digest.hexdigest()


def prepare_source_pdf(work: Path, source: str, saved: dict | None = None) -> dict:
    """Publish only a complete, validated copy. Never search for a missing source."""
    if not source:
        if saved:
            raise ValueError("Resume with the same --source-pdf article.")
        return {}
    original = Path(source)
    if original.is_symlink() or not original.is_file() or original.resolve() != Path(os.path.abspath(original)):
        raise ValueError("Choose a regular local PDF file without symbolic links.")
    if work.is_symlink() or not work.is_dir() or work.resolve() != Path(os.path.abspath(work)):
        raise ValueError("Expected a local task directory without symbolic links.")
    target = work / _FILENAME
    if target.is_symlink() or (target.exists() and (not target.is_file() or target.samefile(original))):
        raise ValueError("Conflicting article path. Use a separate input and a local task copy.")
    with TemporaryDirectory(prefix=".article-", dir=work) as directory:
        staged = Path(directory) / _FILENAME
        digest = _copy_pdf(original, staged)
        info = {"filename": _FILENAME, "origin": "user", "sha256": digest, "pages": _page_count(staged)}
        if saved and info != saved:
            raise ValueError("The article PDF differs from the checkpoint. Use a new case name.")
        try:
            # A same-filesystem link publishes atomically without replacing a
            # concurrent writer. The temporary copy is independent of the input.
            os.link(staged, target)
        except FileExistsError:
            if target.is_symlink() or not target.is_file() or target.resolve() != work.resolve() / _FILENAME:
                raise ValueError("Conflicting article path. Use a new case name.") from None
            with target.open("rb") as existing:
                actual = sha256()
                while chunk := existing.read(1024 * 1024):
                    actual.update(chunk)
            if actual.hexdigest() != digest:
                raise ValueError("Conflicting article PDF. Use a new case name.") from None
    return info
