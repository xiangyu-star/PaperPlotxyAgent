"""Mixed key columns in sorted public matrices. Only aggregate counts may leave the tool."""
from pathlib import Path
import gzip
import json
import tempfile
import unittest
from unittest.mock import patch

from tools.column_profile import changed_key_profiles, first_column_profile, table_stamps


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

    def test_unnamed_keys_are_not_automatic_row_names(self):
        raw = "\tA\tB\n" + "".join(f"Private-{i}\t1\t2\n" for i in range(85))
        self.path.write_bytes(gzip.compress(raw.encode()))
        profile = first_column_profile(self.path)["first_column_profile"]
        self.assertTrue(profile["blank_first_header"])
        self.assertEqual(profile["distinct_nonblank"], 85)
        self.assertNotIn("Private", repr(profile))
        self.assertNotIn("resembles_row_index", profile)
        self.path.write_bytes(gzip.compress(("ID" + raw).encode()))
        self.assertFalse(first_column_profile(self.path))

    def test_filtered_row_counter_is_a_warning_only_for_plausible_keys(self):
        def profile(keys, label="feature_id"):
            data = label + "\tValue\n" + "".join(f"{val}\t50\n" for val in keys)
            self.path.write_bytes(gzip.compress(data.encode()))
            return first_column_profile(self.path).get("first_column_profile", {})
        for start in (0, 1):
            seq = [i for i in range(start, 130) if i == 0 or i % 17]
            result = profile(seq)
            self.assertTrue(result["resembles_row_index"])
            self.assertEqual(result["unit_increments"], len(seq)-1-7)
        for keys in (range(12), range(100, 200), range(0, 180, 2), reversed(range(120)),
                     [f"{i:04}" for i in range(128)], [0] * 128, [*range(100), 990001]):
            self.assertNotIn("resembles_row_index", profile(keys))
        self.assertFalse(profile(range(100), "rank"))
        self.assertFalse(profile(range(100), "value"))

    def test_postflight_ignores_old_files_other_jobs_repositories_and_links(self):
        work = self.path.parent / "jobs" / "one" / "_work"
        work.mkdir(parents=True)
        data = "symbol\tv\n" + "".join(f"{i}\tPrivate-{i}\n" for i in range(100))
        (work / "prior.tsv").write_text(data)
        before = table_stamps(work)
        for folder in (work / "prepared", work / "phase3_tables", work / "repo", work.parent / "package/example_input",
                       work.parent.parent / "two" / "_work"):
            folder.mkdir(parents=True)
            (folder / "new.tsv").write_text(data)
        try:
            (work / "link.tsv").symlink_to(work / "repo/new.tsv")
        except OSError:
            pass
        findings = changed_key_profiles(work, before)
        self.assertEqual({r["table"] for r in findings},
                         {"_work/prepared/new.tsv", "_work/phase3_tables/new.tsv", "package/example_input/new.tsv"})
        self.assertNotIn("Private", repr(findings))
        self.assertEqual(changed_key_profiles(work, table_stamps(work)), [])
        self.assertEqual(changed_key_profiles(work.parent, {}), [])

    def test_numeric_preview_of_mostly_text_identifiers_in_a_preparation_directory(self):
        work = self.path.parent / "jobs/demo/_work"
        work.mkdir(parents=True)
        before = table_stamps(work)
        data = "tracking_id\tvalue\n" + "".join(f"{40810-i}\t0.07\n" for i in range(10))
        data += "".join(f"hidden-name-{i}\t2\n" for i in range(110))
        for folder in ("reconstruction", "repo", "public", "archive", "stage2_preparation"):
            target = work / folder
            target.mkdir()
            (target / "case.tsv").write_text(data)
        target = work / "reconstruction"
        (target / "values.tsv").write_text(data.replace("tracking_id", "measure"))
        (target / "numeric.tsv").write_text("gene_id\tx\n" + "".join(f"{3000+i}\t3\n" for i in range(120)))
        (target / "mixed_visible.tsv").write_text(data.replace("40810", "visible"))
        found = changed_key_profiles(work, before)
        self.assertEqual({x["table"] for x in found},
                         {"_work/reconstruction/case.tsv", "_work/stage2_preparation/case.tsv"})
        self.assertTrue(all(r["numeric_like"] == 10 and r["text_like"] == 110 for r in found))
        self.assertNotIn("hidden-name", repr(found))
        self.assertEqual(changed_key_profiles(work, table_stamps(work)), [])

    def test_script_receipt_warns_on_a_new_counter_without_mutating_or_blocking(self):
        from agent.react_tool_agent import build_default_registry

        root = self.path.parent.resolve()
        skill = root / ".agents/skills/paper-figure-reproduction-backend"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        registry = build_default_registry(root)
        work = root / "jobs/demo/_work"
        work.mkdir(parents=True)
        registry.active_work = work
        script = work / "derive.py"
        script.write_text('from pathlib import Path\n'
                          'Path("new.tsv").write_text("gene_symbol\\tv\\n"+"".join('
                          'f"{i}\\tPrivate-{i}\\n" for i in range(96)))\n', encoding="utf8")
        call = {"script_path": "demo/_work/derive.py"}
        result = json.loads(registry.execute("run_job_script", call))
        self.assertTrue(result["ok"])
        warning, = result["key_column_warnings"]
        self.assertEqual(warning["unit_increments"], 95)
        self.assertNotIn("Private-", repr(warning))
        self.assertIn("95\tPrivate-95", (work / "new.tsv").read_text())
        script.write_text('print("no new tables")', encoding="utf8")
        self.assertNotIn("key_column_warnings", json.loads(registry.execute("run_job_script", call)))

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
