import gzip
import json
from pathlib import Path
import tempfile
import unittest

from tools.column_profile import first_column_profile


class FeatureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "sample.gtf.gz"

    def probe(self, data):
        self.path.write_bytes(gzip.compress(data.encode()))
        return first_column_profile(self.path)

    def test_sample_distinguishes_repeated_and_missing_fields_without_returning_values(self):
        base = "chrS\tproject\ttranscript\t1\t6\t.\t+\t.\t"
        rows = ['gene_id "privateA"; transcript_id "T"; gene_name "privateA";',
                'gene_id "privateB"; transcript_id "TK"; gene_symbol "Symbol";',
                'transcript_id "TZ"; gene_id "privateC";']
        answer = self.probe("# file\n" + "".join(base + x + "\n" for x in rows))
        result = answer["annotation_sample"]
        self.assertEqual(result["prefix_rows"], 3)
        self.assertEqual(result["id_name_pairs"], 2)
        self.assertEqual(result["distinct_id_and_name"], 1)
        self.assertEqual(result["attribute_rows"]["gene_id"], 3)
        self.assertNotIn("private", json.dumps(answer))
        self.assertNotIn("Symbol", json.dumps(answer))

    def test_bounds_and_malformed_input(self):
        row = 'chr1\tproject\tgene\t1\t2\t.\t-\t.\tgene_id "A"; gene_name "A";\n'
        result = self.probe(row * 2000)["annotation_sample"]
        self.assertEqual(result["prefix_rows"], 512)
        self.assertEqual(result["distinct_id_and_name"], 0)
        self.assertEqual(self.probe("not an annotation file\n"), {})
        self.assertEqual(self.probe("# comment\n" + "z" * 300000 + "\n" + row), {})
        self.path.write_bytes(b"invalid")
        self.assertEqual(first_column_profile(self.path), {})

    def test_plain_gtf_and_unrelated_tabular_formats(self):
        path = self.path.with_suffix("")
        row = 'chr1\tproject\tgene\t1\t2\t.\t-\t.\tgene_name "B"; gene_id "A";\n'
        path.write_text(row, encoding="utf8")
        self.assertEqual(first_column_profile(path)["annotation_sample"]["distinct_id_and_name"], 1)
        other = path.with_suffix(".gff3")
        other.write_text(row, encoding="utf8")
        self.assertEqual(first_column_profile(other), {})
