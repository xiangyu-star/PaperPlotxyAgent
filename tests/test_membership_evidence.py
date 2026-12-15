"""The current named items are the comparison population, not the printed article."""
from pathlib import Path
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
