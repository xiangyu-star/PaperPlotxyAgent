"""No manuscript identifiers or assumed source order in the fixtures."""
from pathlib import Path
import json
import tempfile
import unittest

from tools.membership_evidence import membership_evidence
from tools.plot_calls import PlotCallHistory, _sign_magnitude_sort
from tools.signed_input import layout_options, signed_input
from tools.vector_ring import _net_order


class RepeatedPatterns(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve() / "package"
        self.src = root / "example_input"
        self.dst = root / "example_output"
        self.src.mkdir(parents=True)
        self.dst.mkdir()
        self.pdf = self.dst / "preview.pdf"
        self.pdf.touch()
        self.names = ["Private-" + str(i) for i in range(24)]
        self.vectors = ["up_up_NA", "down_NA_down", "up_down_up", "NA_down_up"] * 6
        self.banks = ["A", "C", "B"]
        self.ledger = self.src / "m.tsv"
        self.link = self.src / "e.tsv"
        self.summary = self.src / "s.tsv"
        self.out = self.dst / "items.tsv"
        self.edges, self.exports, self.words = [], [], []
        for i, (name, sig) in enumerate(zip(self.names, self.vectors)):
            candidate = i < 4
            marked = i == 0
            degree = 3 - sig.count("NA")
            net = sig.count("up") - sig.count("down")
            self.words.append(dict(text=name, fill_style=((.6,), 2, "font", 1)))
            self.exports.append(f"{name}\t{sig}\t{int(candidate)}\t{marked}\t{degree}\t{net}\n")
            for k, d in zip(self.banks, sig.split("_")):
                if d != "NA":
                    self.edges.append(f"{name}\t{k}\t{d}\t{sig}\t{candidate}\n")
        self.link.write_text("item\tdataset\tsign\tpattern\temphasis_candidate\n" + "".join(self.edges))
        self.out.write_text("item\tpattern\temphasis_candidate\thighlight\tdegree\tnet\n" + "".join(self.exports))
        self.ledger.write_text("dataset\tsign\ttotal\n" + "".join(
            f"{k}\t{v}\t40\n" for k in ("B", "A", "C") for v in ("up", "down")))
        self.summary.write_text("pattern\tn_members\n" + "".join(f"{k}\t6\n" for k in self.vectors[:4]))

    def test_unique_profile_join_is_order_independent_and_anonymous(self):
        facts = signed_input(self.src)
        self.assertTrue(facts["source_order_from_pattern_signs"])
        self.assertEqual(facts["input_items"], 24)
        self.assertEqual(facts["pattern_counts_checked"], 4)
        self.assertNotIn("matched_direction_counts", facts)
        self.assertIn("Ledger order can differ", layout_options(facts))
        raw = self.link.read_text()
        self.link.write_text(raw.splitlines()[0] + "\n" + "".join(reversed(self.edges)))
        self.assertEqual(signed_input(self.src), facts)
        profile = membership_evidence(self.pdf, self.names, painted=self.words)
        self.assertFalse(profile["link_coordinates_checked"])
        self.assertNotIn("exported_signed_links", profile)
        info = profile["signed_label_styles"]
        self.assertEqual(info["checked"], 24)
        self.assertNotIn("Private", json.dumps(profile))
        self.assertEqual(sum(v["count"] for v in info["classes"] if v["candidate"]), 4)

    def test_drop_bad_or_ambiguous_tables_instead_of_fitting_an_alias(self):
        for f, old, new in [(self.link, "up_up_NA", "up_NA_up"), (self.link, "\tA\tup", "\tA\tdown"),
                            (self.ledger, "\t40\n", "\t1\n"), (self.ledger, "C\tup", "A\tup"),
                            (self.summary, "\t6\n", "\t7\n"), (self.ledger, "total", "total\tvisible_links")]:
            raw = f.read_text()
            f.write_text(raw.replace(old, new, 1))
            self.assertEqual(signed_input(self.src), {}, (f, old))
            f.write_text(raw)
        for f in (self.link, self.summary, self.ledger):
            other = self.src / "other.tsv"
            other.write_bytes(f.read_bytes())
            self.assertEqual(signed_input(self.src), {})
            other.unlink()
        self.link.write_text(self.link.read_text() + self.edges[0])
        self.assertFalse(signed_input(self.src))

    def test_identical_column_profiles_are_not_identifiable(self):
        self.link.write_text("item\tdataset\tsign\tpattern\n" + "".join(
            f"{name}\t{k}\t{v}\t{v}_{v}\n" for i, name in enumerate(self.names)
            for v in ["up" if i % 2 else "down"] for k in "XY"))
        self.ledger.write_text("dataset\tsign\ttotal\nX\tup\t20\nX\tdown\t20\nY\tup\t20\nY\tdown\t20\n")
        self.summary.write_text("pattern\tn_members\nup_up\t12\ndown_down\t12\n")
        self.assertEqual(signed_input(self.src), {})

    def test_no_style_inference_on_inconsistency_or_repeated_paint(self):
        def profile(words=None):
            return membership_evidence(self.pdf, self.names, painted=words or self.words)
        self.assertNotIn("signed_label_styles", profile(self.words + self.words[:1]))
        self.assertNotIn("signed_label_styles", profile(self.words[1:]))
        for path, old, new in ((self.link, "True", "False"), (self.out, "\t1\tTrue", "\t0\tTrue"),
                               (self.out, "\t2\t2", "\t3\t2"), (self.out, "\t2\t2", "\t2\t1"),
                               (self.out, "Private-0", "Private-1"), (self.out, "up_up_NA", "up_NA_up")):
            raw = path.read_text()
            self.assertIn(old, raw)
            path.write_text(raw.replace(old, new, 1))
            self.assertNotIn("signed_label_styles", profile())
            path.write_text(raw)

    def test_split_source_tables_are_only_a_planning_hypothesis(self):
        self.ledger.unlink()
        matrix = self.src / "matrix.tsv"
        matrix.write_text("item\tB\tA\tC\n" + "".join(
            k + "\t" + "\t".join(v.split("_")[i] for i in (2, 0, 1)) + "\n"
            for k, v in zip(self.names, self.vectors)))
        for a in self.banks:
            path = self.src / (a + ".tsv")
            path.write_text("feature\tsource\tdirection\n" + "".join(
                "\t".join(k.split("\t")[:3]) + "\n" for k in self.edges if k.split("\t")[1] == a)
                + f"Else-{a}\t{a}\tdown\nElseP-{a}\t{a}\tup\n")
        facts = signed_input(self.src, planning=True)
        self.assertEqual(facts["source_partition_tables"], 3)
        self.assertIn("truncation", layout_options(facts))
        self.assertFalse(signed_input(self.src))
        self.assertFalse(signed_input(self.src, self.names, planning=True))
        raw = matrix.read_text()
        matrix.write_text(raw.replace("NA\tup\tup", "up\tup\tup", 1))
        self.assertFalse(signed_input(self.src, planning=True))
        matrix.write_text(raw)
        path.write_text(path.read_text().replace("Private-1\t", "Another\t", 1))
        self.assertFalse(signed_input(self.src, planning=True))


class SignedPlotRules(unittest.TestCase):
    source = (
        'values |> arrange(sign(net), desc(abs(net)), other_rank)\n'
        'chordDiagram(df, order=names(g), group=g)\n'
        'if (z %in% selected & !str_detect(code, "negative")) { hue <- "red" }\n'
        'else if (z %in% selected & !str_detect(code, "positive")) { hue <- "blue" }\n'
        'else { hue <- "grey" }\n'
        'circos.text(x, y, z, col=hue)\n')

    def test_sort_evidence_needs_both_keys_and_live_code(self):
        self.assertEqual(_sign_magnitude_sort(self.source, 12), 12)
        for raw in (repr(self.source), "#" + self.source, self.source.replace("abs(net)", "abs(weight)"),
                    self.source.replace("other_rank", "net"), self.source.replace("desc", "asc")):
            self.assertIsNone(_sign_magnitude_sort(raw, 1))
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            repo = root / "repo"
            repo.mkdir()
            path = repo / "example.R"
            path.write_text(self.source)
            profile = dict(has_candidate_field=True, classes=[
                dict(signs="mixed", candidate=1, emphasis=0, count=5),
                dict(signs="negative", candidate=1, emphasis=0, count=4)])
            grid = dict(clockwise_net_levels=[2, 1, 0, -1, -2])
            facts = dict(membership_coverage=dict(directions_cross_checked=True, signed_label_styles=profile,
                                                   pdf_cell_allocation=grid))
            history = PlotCallHistory()
            self.assertEqual(history.signed_mapping_advice(root, facts), {})
            history.inspect(root, path, self.source, 1)
            info = history.signed_mapping_advice(root, facts)
            self.assertEqual(info["conditional_style_review"]["uniform_candidates_unmarked"], 4)
            self.assertEqual(info["conditional_style_review"]["mixed_or_non_candidates_marked"], 0)
            self.assertEqual(info["signed_group_order_review"]["arrange_line"], 1)
            grid["clockwise_net_levels"] = [2, 1, -2, -1, 0]
            profile["classes"][1]["emphasis"] = 1
            self.assertEqual(history.signed_mapping_advice(root, facts), {})
            profile["classes"][0]["emphasis"] = 1
            self.assertEqual(history.signed_mapping_advice(root, facts)["conditional_style_review"]
                             ["mixed_or_non_candidates_marked"], 5)
            path.write_text(self.source + "\n# stale")
            self.assertEqual(history.signed_mapping_advice(root, facts), {})

    def test_clockwise_levels_need_an_unambiguous_complete_ring(self):
        rows = [(0, (-1, 0)), (10, (1, 1)), (20, (1, 0)), (30, (1, -1)), (45, (-1, -1))]
        fit = dict(ordered_pattern_fits=1, best_rays_over_cells=5)
        self.assertEqual(_net_order(rows, fit)["clockwise_net_levels"], [2, 1, 0, -2, -1])
        self.assertFalse(_net_order(rows, dict(fit, ordered_pattern_fits=2)))
        self.assertFalse(_net_order(rows, dict(fit, best_rays_over_cells=4)))
        self.assertFalse(_net_order(rows[:2] + [(20, (0, -1)), (32, (1, 0))] + rows[4:], fit))
