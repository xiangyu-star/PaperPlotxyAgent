"""Fresh-job isolation, provenance and size/format guards on duplicate file requests."""
from contextlib import nullcontext
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from agent.react_tool_agent import build_default_registry


class AliasTests(unittest.TestCase):
    url = "https://data.example.invalid/public/v4/table.tsv.gz"
    data = gzip.compress(b"id\tgroup\n" + b"item\tvalue\n" * 100000, compresslevel=0, mtime=0)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        skill = self.root / ".agents/skills/paper-figure-reproduction-backend"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        self.work = self.root / "jobs/study/_work"
        self.work.mkdir(parents=True)
        self.registry = build_default_registry(self.root)
        self.registry.active_work = self.work

    def fetch(self, filename, *, url=None, limit=2, data=None, calls=1):
        url = url or self.url
        body = self.data if data is None else data
        response = Mock(status_code=200, headers={"Content-Length": str(len(body))}, url=url)
        response.iter_content.return_value = [body]
        path = self.registry.active_work / filename
        args = {"rel_path": path.relative_to(self.root / "jobs").as_posix(), "url": url, "max_mb": limit}
        with patch("requests.get", return_value=nullcontext(response)) as get:
            reply = json.loads(self.registry.execute("download_to_job", args))
        self.assertEqual(get.call_count, calls, reply)
        return path, reply

    def test_second_name_uses_verified_copy_and_preserves_source(self):
        a, first = self.fetch("raw/a.tsv.gz")
        self.assertTrue(first["ok"], first)
        b, copy = self.fetch("prepared/more.tsv.gz", calls=0)
        self.assertTrue(copy["ok"])
        self.assertEqual(copy["reused_from"], str(a))
        self.assertEqual(copy["transfer_bytes"], 0)
        self.assertEqual(copy["file_path"], str(b))
        self.assertEqual(copy["sha256"], first["sha256"])
        self.assertEqual(self.registry.table_downloads[b], first["sha256"])
        self.assertEqual(b.read_bytes(), self.data)
        self.assertEqual(b.stat().st_nlink, 1)
        b.write_bytes(b"changed")
        self.assertEqual(a.read_bytes(), self.data)
        self.assertNotIn(self.url, repr(self.registry.download_aliases._saved))

    def test_preexisting_and_refresh_destinations_get_new_transfer(self):
        a, first = self.fetch("a.tsv.gz")
        self.assertTrue(first["ok"])
        other = gzip.compress(b"changed\n" * 145000, compresslevel=0, mtime=0)
        _, second = self.fetch("a.tsv.gz", data=other)
        self.assertTrue(second["ok"])
        self.assertEqual(a.read_bytes(), other)
        b, alias = self.fetch("b.tsv.gz", calls=0)
        self.assertEqual(b.read_bytes(), other)
        self.assertIn("reused_from", alias)
        _, replacement = self.fetch("b.tsv.gz")
        self.assertNotIn("reused_from", replacement)
        self.assertEqual(b.read_bytes(), self.data)

    def test_edits_of_equal_length_require_a_new_response(self):
        a, _ = self.fetch("a.tsv.gz")
        a.write_bytes(bytes(len(self.data)))
        b, reply = self.fetch("b.tsv.gz")
        self.assertTrue(reply["ok"])
        self.assertNotIn("reused_from", reply)
        self.assertEqual(b.read_bytes(), self.data)
        self.assertFalse(list(self.work.glob(".alias-*")))

    def test_missing_or_wrong_format_never_reuses_a_receipt(self):
        source, _ = self.fetch("a.tsv.gz")
        source.unlink()
        _, result = self.fetch("b.tsv.gz", data=b"?" * len(self.data))
        self.assertNotIn("reused_from", result)
        _, result = self.fetch("c.tsv.gz")
        self.assertNotIn("reused_from", result)
        _, result = self.fetch("refresh.tsv.gz", data=b"small", url=self.url + "?test")
        self.assertNotIn("reused_from", result)

    def test_small_refresh_expires_the_older_large_copy(self):
        self.fetch("a.tsv.gz")
        self.fetch("b.tsv.gz", calls=0)
        self.fetch("b.tsv.gz", data=gzip.compress(b"small"))
        _, result = self.fetch("c.tsv.gz")
        self.assertNotIn("reused_from", result)

    def test_refuse_unrelated_scope_url_format_or_limit(self):
        self.fetch("a.tsv.gz")
        for filename, args in (
            ("alternate.tsv.gz", {"url": self.url.replace("v4", "v5")}),
            ("query.tsv.gz", {"url": self.url + "?page=2"}),
            ("other.csv.gz", {}),
            ("other.pdf", {}),
            ("small.tsv.gz", {"limit": 1}),
        ):
            path, res = self.fetch(filename, **args)
            self.assertNotIn("reused_from", res)
            if filename in ("small.tsv.gz", "other.pdf"):
                self.assertFalse(res["ok"])
                self.assertFalse(path.exists())
        self.registry.active_work = self.root / "jobs/another/_work"
        self.registry.active_work.mkdir(parents=True)
        _, result = self.fetch("b.tsv.gz")
        self.assertNotIn("reused_from", result)
        self.registry.download_aliases.clear()
        _, result = self.fetch("c.tsv.gz")
        self.assertNotIn("reused_from", result)

    def test_incomplete_transfer_keeps_its_own_checkpoint(self):
        self.fetch("a.tsv.gz")
        key = hashlib.sha256(self.url.encode()).hexdigest()[:16]
        (self.work / f".b.tsv.gz.{key}.part").write_bytes(b"partial")
        (self.work / f".b.tsv.gz.{key}.validator").write_text('"version-one"', encoding="utf8")
        _, result = self.fetch("b.tsv.gz")
        self.assertTrue(result["ok"])
        self.assertNotIn("reused_from", result)

    def test_links_dynamic_urls_and_untrusted_names_do_not_seed_receipts(self):
        a, _ = self.fetch("a.tsv.gz")
        try:
            (self.work / "extra.tsv.gz").hardlink_to(a)
        except OSError:
            self.skipTest("hard links unavailable")
        _, result = self.fetch("b.tsv.gz")
        self.assertNotIn("reused_from", result)
        for url in (self.url + "?signed=true", self.url.replace("https:", "http:")):
            for index in range(2):
                _, result = self.fetch(f"dynamic-{index}-{len(url)}.tsv.gz", url=url)
                self.assertNotIn("reused_from", result)
