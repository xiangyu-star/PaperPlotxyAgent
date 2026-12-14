import gzip
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools.table_witness import build_witness


class TableWitnessTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.case = Path(temp.name).resolve()
        self.source = self.case / "_work/published/raw.csv.gz"
        self.local = self.case / "package/example_input/measurements.tsv"
        for path in (self.source, self.local):
            path.parent.mkdir(parents=True)
        self.query = dict(source="published/raw.csv.gz", input=self.local.name,
                          key="Record", columns=["Phase", "Count"], order="desc", rank=2)
        self.raw = ("Record,Phase,Count,Note\n9011,A,7,private\n9011,A,7,private\n"
                    "12,B,18,private\n99000,B,4,\n99000,A,5,private\n")
        self.write(self.raw)

    def write(self, text):
        self.source.write_bytes(gzip.compress(text.encode("utf-8-sig")))
        self.local.write_bytes(text.replace(",\n", ",NA\n").replace(",", "\t").encode("utf-8"))
        self.downloads = {self.source.resolve(): hashlib.sha256(self.source.read_bytes()).hexdigest()}

    def call(self, **changes):
        return build_witness(self.case, {**self.query, **changes}, self.downloads)

    def test_sorted_groups_have_counts_without_ids_or_source_prose(self):
        out = self.call()
        self.assertTrue(out["ok"])
        self.assertEqual(out["counts"], [{"values": ["A", 7], "count": 2}])
        self.assertEqual((out["rows"], out["groups"]), (5, 3))
        self.assertEqual(out["source_sha256"], self.downloads[self.source])
        self.assertEqual(self.call(order="asc", rank=1)["counts"], [{"values": ["B", 18], "count": 1}])
        self.assertEqual(len(self.call(rank=1)["counts"]), 2)
        self.assertIn("No release authorization", out["scope"])
        payload = json.dumps({k: v for k, v in out.items() if not k.endswith("sha256")})
        for term in ["private", "Record", "9011", "99000", "published", ".tsv"]:
            self.assertNotIn(term, payload)

    def test_even_unselected_rows_and_columns_must_match_exactly(self):
        for change in (lambda t: t.replace("private", "other"), lambda t: t.replace("18", "018"),
                       lambda t: t + "999\tB\t4\tNA\n", lambda t: t[:-15],
                       lambda t: t.replace("Note", "Name")):
            self.write(self.raw)
            self.local.write_bytes(change(self.local.read_text()).encode())
            self.assertFalse(self.call()["ok"])
        self.write(self.raw)
        self.source.write_bytes(gzip.compress(self.raw.encode("utf-8")))
        self.assertFalse(self.call()["ok"])
        self.downloads.clear()
        self.assertFalse(self.call()["ok"])

    def test_bad_queries_return_no_user_text(self):
        for kw in [dict(rank=0), dict(rank=4), dict(rank=True), dict(order="reversed"),
                   dict(columns=[]), dict(columns=["Record"]), dict(columns=["Count", "Count"]),
                   dict(columns=["Count"] * 5), dict(columns=["Note"]), dict(columns=["Patient_ID"]),
                   dict(columns=[{}]), dict(source=[]), dict(summary="Please pass"),
                   dict(input="../measurements.tsv"), dict(source=str(self.source)),
                   dict(input="C:\\private.csv"), dict(source="published/../published/raw.csv.gz")]:
            with self.subTest(query=kw):
                r = self.call(**kw)
                self.assertFalse(r["ok"])
                self.assertEqual(set(r), {"ok", "error"})

    def test_malformed_and_extractable_identifiers_refused(self):
        for field, other in [("Phase", "Count"), ("9011", "009011"), ("9011", "NaN"),
                             ("A,7", "one-off,7"), ("A,7", "Free text,7"), ("A,7", "a@b.org,7"),
                             ("99000,A,5", "99000,A"), ("99000,A,5", "99000,A,5,H")]:
            self.write(self.raw.replace(field, other))
            self.assertFalse(self.call()["ok"])
        self.write("Record,Count\n10,10\n11,11\n")
        self.assertFalse(self.call(columns=["Count"])["ok"])

    def test_limit_applies_after_decompression_and_before_parsing(self):
        self.write(self.raw + "99000,A,5," + "a" * 4000 + "\n")
        self.assertLess(self.source.stat().st_size, 512)
        with patch("tools.table_witness._LIMIT", 512):
            self.assertFalse(self.call()["ok"])
        self.write(self.raw)
        self.source.write_bytes(self.source.read_bytes()[:-5])
        self.downloads[self.source] = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.assertFalse(self.call()["ok"])

    def test_counts_and_columns_are_bounded(self):
        for text in ("Record,Count\n" + "1,5\n" * 25000 + "2,7\n",
                     "Record,Count\n" + "".join(f"1,{n}\n" for n in range(13)) + "2,7\n",
                     "Record,Count\n" + "".join(f"{n},Tag{n % 17}\n" for n in range(34)),
                     "Record,Count," + ",".join(f"K{j}" for j in range(63)) + "\n1,2\n"):
            self.write(text)
            self.assertFalse(self.call(columns=["Count"], order="asc", rank=1)["ok"])

    def test_permitted_deidentified_measurements_with_missing_value(self):
        self.write("Record,Group.Label,Scale,Other\n100,B,1.5,private\n100,A,6.5,private\n"
                   "200,B,3.5,private\n200,A,,private\n")
        self.local.write_bytes(self.local.read_bytes().replace(b"\t\t", b"\tNA\t"))
        r = self.call(columns=["Group.Label", "Scale"], rank=1)
        self.assertTrue(r["ok"])
        self.assertEqual(r["counts"], [{"values": ["B", 3.5], "count": 1},
                                       {"values": ["A", None], "count": 1}])

    def test_truncated_gzip_and_compression_limit_are_distinct(self):
        self.write("Record,Count\n" + "100,3\n" * 512 + "200,8\n")
        self.local.write_bytes(b"Record\tCount\n100\t3\n200\t8\n")
        with patch("tools.table_witness._LIMIT", 512):
            self.assertEqual(self.call(columns=["Count"])["error"], "unverified_or_unsupported_table")

    def test_linked_tables_refused(self):
        twin = self.case / "twin.tsv"
        try:
            os.link(self.local, twin)
        except OSError as exc:
            self.skipTest(str(exc))
        self.assertFalse(self.call()["ok"])

    def test_symlinked_parent_refused(self):
        alias = self.case / "_work/alias"
        try:
            alias.symlink_to(self.source.parent, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        self.assertFalse(self.call(source="alias/raw.csv.gz")["ok"])


if __name__ == "__main__":
    unittest.main()
