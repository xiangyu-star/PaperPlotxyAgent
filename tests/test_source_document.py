from hashlib import sha256
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pymupdf

from tools.source_document import prepare_source_pdf


class SourceDocumentTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name).resolve()
        self.work = self.root / "_work"
        self.work.mkdir()
        self.original = self.root / "article with spaces.pdf"
        self.staged = self.work / "provided_article.pdf"
        self.original.write_bytes(self.article())

    @staticmethod
    def article(**options):
        with pymupdf.open() as doc:
            doc.new_page().insert_text((10, 20), "Synthetic article")
            doc.new_page().insert_text((10, 20), "Figure 1")
            return doc.tobytes(**options)

    def test_requires_an_explicit_source_including_on_resume(self):
        self.assertEqual(prepare_source_pdf(self.work, ""), {})
        receipt = prepare_source_pdf(self.work, str(self.original))
        self.assertEqual(prepare_source_pdf(self.work, ""), {})
        with self.assertRaisesRegex(ValueError, "source-pdf"):
            prepare_source_pdf(self.work, "", receipt)
        self.assertEqual(list(self.work.iterdir()), [self.staged])

    def test_resume_checks_bytes_not_source_name_and_keeps_original_independent(self):
        content = self.original.read_bytes()
        receipt = prepare_source_pdf(self.work, str(self.original))
        self.assertEqual(receipt, {"filename": self.staged.name, "pages": 2,
                                   "sha256": sha256(content).hexdigest(), "origin": "user"})
        self.assertEqual(self.staged.read_bytes(), content)
        self.assertFalse(self.original.samefile(self.staged))
        copy = self.root / "copy.pdf"
        copy.write_bytes(content)
        stamp = self.staged.stat().st_mtime_ns
        self.assertEqual(prepare_source_pdf(self.work, str(copy), receipt), receipt)
        self.assertEqual(self.staged.stat().st_mtime_ns, stamp)
        self.staged.write_bytes(b"conflict")
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            prepare_source_pdf(self.work, str(copy), receipt)
        self.assertEqual(self.staged.read_bytes(), b"conflict")
        self.assertEqual(self.original.read_bytes(), content)
        self.assertEqual(list(self.work.iterdir()), [self.staged])

    def test_rejects_empty_corrupt_and_protected_documents_before_publication(self):
        for payload in [b"", b"<html>Access denied</html>", b"%PDF-1.7\nnot a PDF\n%%EOF",
                        self.article(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner"),
                        self.article(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="reader")]:
            self.original.write_bytes(payload)
            with self.assertRaises(ValueError):
                prepare_source_pdf(self.work, str(self.original))
            self.assertEqual(list(self.work.iterdir()), [])
            self.assertEqual(self.original.read_bytes(), payload)

    def test_no_publication_on_checkpoint_mismatch_or_interruption(self):
        receipt = prepare_source_pdf(self.work, str(self.original))
        self.staged.unlink()
        with self.assertRaisesRegex(ValueError, "checkpoint"):
            prepare_source_pdf(self.work, str(self.original), {**receipt, "sha256": "wrong"})
        with patch("tools.source_document.os.link", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                prepare_source_pdf(self.work, str(self.original), receipt)
        self.assertEqual(list(self.work.iterdir()), [])
        self.assertEqual(prepare_source_pdf(self.work, str(self.original), receipt), receipt)

    def test_concurrent_publication_does_not_overwrite_another_file(self):
        def publish_other(source, dest):
            self.assertEqual(Path(source).read_bytes(), self.original.read_bytes())
            Path(dest).write_bytes(b"other")
            raise FileExistsError()

        with patch("tools.source_document.os.link", side_effect=publish_other):
            with self.assertRaisesRegex(ValueError, "Conflicting"):
                prepare_source_pdf(self.work, str(self.original))
        self.assertEqual(self.staged.read_bytes(), b"other")
        self.assertEqual(list(self.work.iterdir()), [self.staged])

    def test_rejects_an_existing_alias_of_the_source(self):
        os.link(self.original, self.staged)
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            prepare_source_pdf(self.work, str(self.original))

    def test_rejects_linked_source_and_destination(self):
        link = self.root / "linked.pdf"
        try:
            link.symlink_to(self.original)
        except OSError:
            self.skipTest("Symbolic links unavailable")
        with self.assertRaises(ValueError):
            prepare_source_pdf(self.work, str(link))
        self.staged.symlink_to(self.original)
        with self.assertRaises(ValueError):
            prepare_source_pdf(self.work, str(self.original))
        self.assertTrue(self.staged.is_symlink())
