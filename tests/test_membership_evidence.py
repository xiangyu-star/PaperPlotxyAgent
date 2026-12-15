"""The current named items are the comparison population, not the printed article."""
from pathlib import Path
import math
import tempfile
import unittest

from tools.membership_evidence import membership_evidence


class MembershipEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        package = Path(temp.name).resolve() / "package"
        self.inputs = package / "example_input"
        self.outputs = package / "example_output"
        for folder in (self.inputs, self.outputs):
            folder.mkdir(parents=True)
        self.pdf = self.outputs / "preview.pdf"
        self.pdf.touch()
        self.names = [f"Private-{i}" for i in range(30)]
        self.items = self.inputs / "members.tsv"
        self.edges = self.outputs / "preview.links.tsv"
        self.items.write_text("item\tA\tB\temphasis\tmark\n" + "".join(
            f"{name}\t1\t{1 if i % 2 else -1}\t0\t{'**' if i % 2 else 'NS'}\n"
            for i, name in enumerate(self.names)), encoding="utf8")
        self.lines = [f"A\t1\t{name}\nB\t{1 if i % 2 else -1}\t{name}\n"
                      for i, name in enumerate(self.names)]
        self.edges.write_text("source\tsign\titem\n" + "".join(reversed(self.lines)), encoding="utf8")

    def test_order_independent_coverage_keeps_annotation_and_text_issues_separate(self):
        result = membership_evidence(self.pdf, self.names[:22] + ["**", "NS", "Title"])
        self.assertEqual(result, {"input_items": 30, "input_signed_links": 60,
            "input_patterns": 2, "names_matched_in_pdf": 22, "exported_signed_links": 60,
            "signed_links_matched_in_export": 60, "input_marked_patterns": 2,
            "pdf_mark_strings": 2, "mark_counts_agree": True})
        self.assertNotIn("Private", repr(result))
        labels = [n.replace("-", "\u2212") for n in self.names]
        result = membership_evidence(self.pdf, labels + ["**", "**"])
        self.assertFalse(result["mark_counts_agree"])
        self.assertEqual(result["names_matched_in_pdf"], 30)
        self.assertNotIn("passed", result)
        self.assertNotIn("verdict", result)

    def test_angular_alignment_detects_swaps_despite_unchanged_name_and_mark_counts(self):
        def ray(value, angle, *, inward=False, offset=0):
            theta = math.radians(angle)
            dx, dy = math.sin(theta), -math.cos(theta)
            x, y = 145 + (106 + offset) * dx, 180 + (106 + offset) * dy
            return dict(text=value, bbox=(x-3, y-4, x+3, y+4),
                        dir=(-dx, -dy) if inward else (dx, dy))

        bearings = [(316 + 6 * (i // 2)) % 360 if i % 2 == 0 else 130 + 6 * (i // 2)
                    for i in range(30)]
        path = self.outputs / "preview.items.tsv"
        rows = [f"{key}\t{angle}\t5.9\n" for key, angle in zip(self.names, bearings)]
        path.write_text("item\tcenter_deg\twidth_deg\n" + "".join(reversed(rows)), encoding="utf8")
        runs = [ray(name, angle, inward=i % 3 == 0, offset=i % 2 * 5)
                for i, (name, angle) in enumerate(zip(self.names, bearings))]
        runs += [ray("N.S.", 0), ray("**", 151, inward=True)]

        def check(text):
            report = membership_evidence(self.pdf, [r["text"] for r in text], runs=text, center=(145, 180))
            self.assertTrue(report["mark_counts_agree"])
            self.assertEqual(report["names_matched_in_pdf"], 30)
            self.assertNotIn("Private", repr(report))
            return report.get("angular_alignment")

        expected = dict(name_rays_measured=30, name_rays_in_own_slot=30, mark_rays_measured=2,
                        marked_groups_in_place=2)
        self.assertEqual(check(runs), expected)
        self.assertEqual(check(runs + [ray(self.names[0], 201)]), expected)
        # A title with the same name does not prove a missing peripheral label is in place.
        wrong = [ray(self.names[0], 201)] + runs[1:]
        self.assertEqual(check(wrong), dict(expected, name_rays_in_own_slot=29))
        runs[0]["text"], runs[1]["text"] = runs[1]["text"], runs[0]["text"]
        runs[-1]["text"], runs[-2]["text"] = runs[-2]["text"], runs[-1]["text"]
        self.assertEqual(check(runs), dict(expected, name_rays_in_own_slot=28, marked_groups_in_place=0))
        for value in ("NaN", "360", "bad", "130"):
            path.write_text("item\tcenter_deg\twidth_deg\n" + "".join(rows).replace("316", value, 1))
            self.assertIsNone(check(runs))
        path.unlink()
        self.assertIsNone(check(runs))

    def test_one_reversed_sign_and_two_lost_links_are_measured(self):
        self.edges.write_text("source\tsign\titem\n" + "".join(self.lines[1:]).replace("A\t1", "A\t-1", 1))
        result = membership_evidence(self.pdf, self.names)
        self.assertEqual(result["exported_signed_links"], 58)
        self.assertEqual(result["signed_links_matched_in_export"], 57)

    def test_long_tables_choose_exact_member_set_without_guessing_a_universe(self):
        self.items.unlink()
        data = "dataset\tdirection\tgene_symbol\n" + "".join(self.lines).replace("\t1\t", "\tup\t").replace(
            "\t-1\t", "\tdown\t")
        self.items.with_name("plotted.tsv").write_text(data)
        other = self.items.with_name("selected.tsv")
        other.write_text(data + "Z\t1\tOther\n")
        result = membership_evidence(self.pdf, self.names)
        self.assertEqual(result["names_matched_in_pdf"], 30)
        self.assertEqual(result["signed_links_matched_in_export"], 60)
        self.assertNotIn("input_marked_patterns", result)
        other.write_text(data)
        self.assertEqual(membership_evidence(self.pdf, self.names), {})

    def test_ambiguous_or_unsafe_documents_are_not_graded(self):
        for invalid in (self.outputs / "alternative.pdf", self.inputs / "preview.pdf"):
            invalid.touch()
            self.assertFalse(membership_evidence(invalid, self.names))
        old = self.items.read_text()
        for invalid in (old.replace("\t-1\t", "\tNA\t", 1), old.replace("NS", "***", 1),
                        old.replace("Private-29", "Private-1"), old.replace("Private-", "Other-")):
            self.items.write_text(invalid)
            self.assertFalse(membership_evidence(self.pdf, self.names))
        self.items.write_text(old)
        self.edges.write_text(self.edges.read_text() + self.lines[0])
        self.assertFalse(membership_evidence(self.pdf, self.names))

    def _long_pattern_output(self):
        self.items.unlink()
        self.items.with_name("observations.tsv").write_text(
            "dataset\tdirection\tgene_symbol\n" + "".join(self.lines))
        grouped = [line + "\t" + ("one" if i % 2 else "two")
                   for i, block in enumerate(self.lines) for line in block.splitlines()]
        self.edges.write_text("source\tsign\titem\tpattern\n" + "\n".join(grouped) + "\n")
        path = self.outputs / "preview.groups.tsv"
        path.write_text("pattern\tn_items\tlabel\ntwo\t15\tns\none\t15\t**\n")
        return path

    def test_summary_marks_are_joined_by_exact_group_not_input_statistics(self):
        path = self._long_pattern_output()
        result = membership_evidence(self.pdf, self.names + ["**", "ns"])
        self.assertEqual(result["export_marked_patterns"], 2)
        self.assertNotIn("input_marked_patterns", result)
        self.assertEqual(result["pdf_mark_strings"], 2)
        self.assertTrue(result["mark_counts_agree"])
        self.assertNotIn("one", repr(result))
        for spelling in ("NS", "n.s.", "Ns"):
            result = membership_evidence(self.pdf, self.names + ["**", spelling])
            self.assertTrue(result["mark_counts_agree"])
        result = membership_evidence(self.pdf, self.names + ["**", "NS", "ns"])
        self.assertEqual(result["pdf_mark_strings"], 3)
        self.assertFalse(result["mark_counts_agree"])
        result = membership_evidence(self.pdf, self.names + ["*", "ns"])
        self.assertFalse(result["mark_counts_agree"])
        path.write_text(path.read_text().replace("**", ""))
        result = membership_evidence(self.pdf, self.names)
        self.assertEqual(result["export_marked_patterns"], 1)
        self.assertEqual(result["pdf_mark_strings"], 0)
        self.assertFalse(result["mark_counts_agree"])

    def test_non_significant_label_also_used_as_item_is_ambiguous(self):
        for file in (self.items, self.edges):
            file.write_text(file.read_text().replace("Private-4", "NS"))
        result = membership_evidence(self.pdf, self.names + ["NS", "ns", "**"])
        self.assertEqual(result["names_matched_in_pdf"], 30)
        self.assertNotIn("mark_counts_agree", result)

    def test_summary_with_conflicting_keys_or_counts_is_not_interpreted(self):
        path = self._long_pattern_output()
        original = path.read_text()
        for invalid in (original.replace("one", "two"), original.replace("one", "new"),
                        original.replace("**", "0.001"), original.replace("15", "16", 1),
                        original.replace("label", "pvalue"), original.replace("pattern", "pattern_id")):
            path.write_text(invalid)
            result = membership_evidence(self.pdf, self.names)
            self.assertNotIn("export_marked_patterns", result)
            self.assertEqual(result["signed_links_matched_in_export"], 60)
        path.write_text(original)
        duplicate = self.outputs / "preview.secondary.tsv"
        duplicate.write_text(original)
        self.assertNotIn("export_marked_patterns", membership_evidence(self.pdf, self.names))
        duplicate.unlink()
        edges = self.edges.read_text()
        # A single item spanning two groups, a group spanning opposite
        # directions, and a changed export must all disable the mark join.
        for bad in (edges.replace("\ttwo", "\tone", 1),
                    edges.replace("\ttwo", "\tone", 2),
                    edges.replace("A\t1", "A\t-1", 1)):
            self.edges.write_text(bad)
            result = membership_evidence(self.pdf, self.names)
            self.assertNotIn("export_marked_patterns", result)
            self.assertIn("input_items", result)
