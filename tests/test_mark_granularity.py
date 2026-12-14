import gzip
from pathlib import Path
import tempfile
import unittest

from tools.mark_granularity import geometry_hint


class GranularityTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.pkg = Path(root.name).resolve()
        self.folder = self.pkg / "example_input"
        self.folder.mkdir()

    def table(self, colors=1000, fixed=True, count=4500):
        header = "row,x0,x1,y0,y1,color\n"
        return header + "".join(f"private,{i},{i + (1 if fixed else 1 + i % 7)},0,1,#{i % colors:06x}\n"
                                for i in range(count))

    def test_dense_tiles_trigger_local_advice_only(self):
        with gzip.open(self.folder / "test.csv.gz", "wt", encoding="utf8") as f:
            f.write(self.table())
        result = geometry_hint(self.pkg)
        self.assertEqual(result["sampled_rectangles"], 4096)
        self.assertIn("profile_bins", result["hint"])
        self.assertNotIn("private", str(result))
        self.assertNotIn("test.csv", str(result))

    def test_skip_variable_boxes_small_inputs_and_categorical_tiles(self):
        for content in [self.table(5), self.table(fixed=False), self.table(count=139),
                        self.table().replace("color", "measurement"), "\n"]:
            (self.folder / "figure.csv").write_text(content)
            self.assertIsNone(geometry_hint(self.pkg))

    def test_incomplete_and_blank_inputs_do_not_block_script_execution(self):
        self.assertIsNone(geometry_hint(self.pkg))
        (self.folder / "partial.tsv.gz").write_bytes(b"bad")
        (self.folder / "input.tsv").write_text("x0\tx1\ty0\ty1\thex\n1\t2\t3\tNaN\t#000000\n")
        self.assertIsNone(geometry_hint(self.pkg))
