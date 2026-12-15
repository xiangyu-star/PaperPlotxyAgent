"""Mixed key columns in sorted public matrices. Only aggregate counts may leave the tool."""
from pathlib import Path
import gzip
import tempfile
import unittest
from unittest.mock import patch

from tools.column_profile import first_column_profile


class KeyProfileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "values.txt.gz"

    def test_sorted_head_cannot_determine_the_key_type(self):
        ids = ["0211"]*10 + ["+3.4e-6", "", "Private01", "Private02", "Private02"]
        raw = "id\tvalue\n" + "".join(f"{v}\t3\n" for v in ids)
        self.path.write_bytes(gzip.compress(raw.encode("utf-8-sig")))
        row = first_column_profile(self.path)["first_column_profile"]
        self.assertEqual((row["rows_after_header"], row["numeric_like"], row["text_like"]), (15, 11, 3))
        self.assertEqual((row["blank"], row["distinct_nonblank"]), (1, 4))
        self.assertEqual(row["numeric_like_in_first_ten_nonblank"], 10)
        self.assertNotIn("Private", repr(row))
        self.assertNotIn("0211", repr(row))
        self.assertEqual(gzip.decompress(self.path.read_bytes()), raw.encode("utf-8-sig"))

    def test_mostly_text_and_quoted_csv(self):
        path = self.path.with_suffix(".csv")
        path.write_text('ID,value\n' + '"two, fields",1\n'*100 + '001,1\n', encoding="utf8")
        row = first_column_profile(path)["first_column_profile"]
        self.assertEqual((row["numeric_like"], row["text_like"], row["distinct_nonblank"]), (1, 100, 2))
        with patch("tools.column_profile._MAX_ROWS", 100):
            self.assertEqual(first_column_profile(path), {})

    def test_never_extrapolate_incomplete_or_ambiguous_content(self):
        for raw in (b"bad", b"t\tx\n" + b"abc\t1\n"*20, b"t\tx\n"+b"1\tv\n"*20,
                    b"id\tv\n" + b"x\tv\n1\t2\n"*12+b"truncated",
                    b"id\tv\n" + b"x\tv\n1\t2\n"*12+b"\0\t2\n"):
            self.path.write_bytes(gzip.compress(raw))
            self.assertEqual(first_column_profile(self.path), {})
        self.path.write_bytes(gzip.compress(b"ID\tv\n" + b"a\t1\n2\t1\n"*800))
        with patch("tools.column_profile._MAX_BYTES", 256):
            self.assertEqual(first_column_profile(self.path), {})
        self.path.write_bytes(b"not a compressed matrix")
        self.assertEqual(first_column_profile(self.path), {})
