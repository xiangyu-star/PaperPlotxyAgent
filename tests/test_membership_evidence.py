"""The current named items are the comparison population, not the printed article."""
from pathlib import Path
import json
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

    def test_display_column_is_checked_independently_of_copied_output(self):
        self.edges.unlink()
        table = self.outputs / "preview.stats.tsv"
        source = self.inputs / "stats.tsv"
        values = "group_id\tdisplay_mark\traw_mark\np1\t****\t*****\np2\tns\tns\np3\t**\t**\n"
        source.write_text(values)
        table.write_text(values)
        def note(labels):
            return membership_evidence(self.pdf, self.names + labels).get("display_mark_check")
        mismatch = ["*****", "N.S.", "**"]
        self.assertEqual(note(mismatch)["different_bins_at_least"], 1)
        self.assertNotIn("p1", json.dumps(note(mismatch)))
        self.assertFalse(note(["****", "NS", "**"]))
        self.assertFalse(note(mismatch + ["*"]))
        for bad in (values.replace("p3", "p1"), values.replace("****\t", "**\t"),
                    values.replace("group_id", "item"), values.replace("display_mark", "mark")):
            table.write_text(bad)
            self.assertFalse(note(mismatch))
        table.write_text(values)
        (self.inputs / "unrelated.tsv").write_text(values)
        self.assertFalse(note(mismatch))

    def test_conditional_styles_use_signed_rows_and_observed_paint_not_a_candidate_list(self):
        # The wide table is not the profile interface. Require an exact edge
        # export and all painted names before reporting anonymous counts.
        (self.inputs / "edges.tsv").write_bytes(self.edges.read_bytes())
        source = ("item\tA\tB\tbalance\thighlight_candidate\temphasis\n" + "".join(
            f"{name}\t1\t{1 if i % 2 else -1}\t{2 * (i % 2)}\t{int(i < 6)}\t{int(i in (1, 3, 5))}\n"
            for i, name in enumerate(self.names)))
        self.items.write_text(source)
        gray = ((.4,), 2, 5, 1)
        red = ((1, 0, 0), 18, 5, 1)
        words = [{"text": name, "fill_style": (red if i in (1, 3, 5) else gray)}
                 for i, name in enumerate(self.names)]

        def profile(runs):
            return membership_evidence(self.pdf, self.names, painted=runs).get("signed_label_styles")

        facts = profile(words)
        self.assertEqual(facts["checked"], 30)
        self.assertNotIn("Private", json.dumps(facts))
        self.assertTrue(facts["has_candidate_field"])
        selected = [r for r in facts["classes"] if r["candidate"]]
        self.assertEqual([(r["signs"], r["emphasis"], r["rgb"], r["bold"], r["count"])
                          for r in selected],
                         [("mixed", 0, "#666666", False, 3), ("positive", 1, "#ff0000", True, 3)])
        # A missing style and an inappropriate accent must both remain visible.
        words[1]["fill_style"] = gray
        words[4]["fill_style"] = red
        after = profile(words)["classes"]
        self.assertEqual(sum(r["count"] for r in after if r["bold"] != bool(r["emphasis"])), 2)
        missing = profile([dict(w, fill_style=gray) for w in words])["classes"]
        self.assertEqual(sum(r["count"] for r in missing if r["emphasis"] and not r["bold"]), 3)
        for runs in (words[1:], words + words[:1], words + [dict(words[0], text="Private\u22120")]):
            self.assertIsNone(profile(runs))
        for altered in (source.replace("\t-1\t", "\t1\t", 1),
                        source.replace("Private-2\t", "Private-1\t"),
                        source.replace("\t0\t1\t0\n", "\t0\tX\t0\n", 1)):
            self.items.write_text(altered)
            self.assertIsNone(profile(words))
        self.items.write_text(source)
        self.edges.write_text(self.edges.read_text().replace("B\t1\t", "B\t-1\t", 1))
        self.assertIsNone(profile(words))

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

    def test_explicit_routine_matrix_is_not_masked_by_a_matching_long_export(self):
        auxiliary = self.inputs / "long.tsv"
        auxiliary.write_text(self.edges.read_text())
        labels = self.names + ["NS", "**"]
        self.assertEqual(membership_evidence(self.pdf, labels), {})
        contract = self.inputs.parent / "backend_contract.json"
        binding = {"path": "example_input/members.tsv", "role": "signed_membership",
                   "required": True, "columns": ["item", "A", "B"]}
        for entries in ([binding, binding], [dict(binding, path="example_input/long.tsv")],
                        [dict(binding, columns=["item", "B", "A"])], [dict(binding, required=False)]):
            contract.write_text(json.dumps({"routine_input": entries, "source_keys": ["A", "B"]}))
            self.assertEqual(membership_evidence(self.pdf, labels), {})
        contract.write_text(json.dumps({"routine_input": [binding], "source_keys": ["A", "B"]}))
        result = membership_evidence(self.pdf, labels)
        self.assertEqual(result["signed_links_matched_in_export"], 60)
        self.assertTrue(result["mark_counts_agree"])
        # The stale long-form copy still agrees with the export. Check the
        # active table, even when the stale copy would yield a perfect score.
        self.items.write_text(self.items.read_text().replace("\t1\t-1\t0\tNS", "\t-1\t-1\t0\tNS", 1))
        self.assertEqual(membership_evidence(self.pdf, labels)["signed_links_matched_in_export"], 59)
        self.items.write_text(self.items.read_text().replace("\t-1\t-1\t0\tNS", "\tNA\t-1\t0\tNS", 1))
        self.assertEqual(membership_evidence(self.pdf, labels), {})

    def test_paint_count_does_not_overwrite_extraction_or_imply_placement(self):
        painted = [{"text": n.replace("-", "−")} for n in self.names + self.names[:1]]
        summary = membership_evidence(self.pdf, self.names[:21], painted=painted)
        self.assertEqual(summary["names_matched_in_pdf"], 21)
        self.assertEqual(summary["names_matched_in_paint_runs"], 30)
        self.assertEqual(summary["names_repeated_in_paint_runs"], 1)
        self.assertNotIn("angular_alignment", summary)
        self.assertNotIn("Private", str(summary))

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

    def test_unbound_auxiliary_styles_only_surface_on_a_verified_membership_join(self):
        table = self.items.read_text().replace("emphasis", "PrivateSelection").replace("mark", "PrivateLabels")
        table = table.replace("\t0\tNS", "\t1\tNS", 1)
        self.items.write_text(table)
        contract = self.inputs.parent / "backend_contract.json"
        binding = {"path": "example_input/members.tsv", "role": "signed_membership",
                   "required": True, "columns": ["item", "A", "B"],
                   "optional_columns": ["emphasis", "mark", "rank.A", "rank.B"]}
        defaults = {"emphasize": True, "show_marks": True, "label_mode": "all"}
        spec = {"source_keys": ["A", "B"], "routine_input": [binding],
                "parameters": [{"name": k, "default": v} for k, v in defaults.items()]}
        contract.write_text(json.dumps(spec))
        result = membership_evidence(self.pdf, self.names)
        self.assertNotIn("Private", repr(result))
        self.assertEqual(result["unbound_style_candidates"], {
            "emphasis": {"column_1based": 4, "ones": 1},
            "mark": {"column_1based": 5, "marked_groups": 2}})
        self.assertNotIn("input_marked_patterns", result)
        for change in ({"source_keys": ["B", "A"]}, {"parameters": spec["parameters"] * 2},
                       {"routine_input": [dict(binding, optional_columns=["mark", "PrivateSelection"])]}):
            contract.write_text(json.dumps({**spec, **change}))
            self.assertNotIn("unbound_style_candidates", membership_evidence(self.pdf, self.names))
        contract.write_text(json.dumps(spec))
        self.edges.write_text(self.edges.read_text().replace("A\t1", "A\t-1", 1))
        self.assertNotIn("unbound_style_candidates", membership_evidence(self.pdf, self.names))
        self.assertEqual(self.items.read_text(), table)

    def test_named_sources_ignore_auxiliary_columns_but_never_invalid_ranks_or_signs(self):
        contract = self.inputs.parent / "backend_contract.json"
        binding = {"path": "example_input/members.tsv", "role": "signed_membership",
                   "required": True, "columns": ["item", "A", "B"]}
        header, *rows = self.items.read_text().splitlines()
        combined = header + "\tpattern\textra\n" + "".join(r + "\tPrivateText\t1\n" for r in rows)
        self.items.write_text(combined)
        self.assertFalse(membership_evidence(self.pdf, self.names))
        contract.write_text(json.dumps({"routine_input": [binding], "source_keys": ["A", "B"]}))
        result = membership_evidence(self.pdf, self.names)
        self.assertEqual(result["non_rendering_columns_in_matrix"], 2)
        self.assertEqual(result["signed_links_matched_in_export"], 60)
        self.assertNotIn("Private", repr(result))
        (self.inputs / "other.tsv").write_text(self.edges.read_text())
        for contents in (combined.replace("extra", "rank.C"),
                         combined.replace("\t1\t-1\t", "\t1\tNA\t", 1)):
            self.items.write_text(contents)
            self.assertFalse(membership_evidence(self.pdf, self.names))

    def test_pdf_label_colours_follow_current_signs_without_assuming_the_published_names(self):
        binding = {"path": "example_input/members.tsv", "role": "signed_membership",
                   "required": True, "columns": ["item", "A", "B"]}
        contract = self.inputs.parent / "backend_contract.json"
        settings = dict(emphasize=True, item_pt=5, item_color="#666666", item_face=3,
                        accent_pt=6, accent_face=4, mixed_accent="#00FF00", positive_accent="#FF0000")
        spec = dict(source_keys=["A", "B"], routine_input=[binding],
                    parameters=[dict(name=k, default=v) for k, v in settings.items()])
        contract.write_text(json.dumps(spec))
        self.items.write_text(self.items.read_text().replace("\t0\tNS", "\t1\tNS", 1)
                              .replace("\t0\t**", "\t1\t**", 1))
        painted = [dict(text=name, fill_style=((.4,), 6, 5, 1)) for name in self.names]
        painted[0]["fill_style"] = ((0, 1, 0), 22, 6.005, 1)
        painted[1]["fill_style"] = ((1, 0, 0), 22, 6, 1)
        def check():
            result = membership_evidence(self.pdf, self.names, painted=painted)
            self.assertNotIn("Private", repr(result))
            return result.get("pdf_label_styles", {})

        self.assertEqual(check(), {"unique_labels_checked": 30,
                        "checked_by_class": {"positive": 1, "mixed": 1, "ordinary": 28},
                        "matching_defaults": dict(rgb=30, opaque=30, face_flags=30, size=30)})
        # Matching counts but swapped styles must be detected by identity.
        painted[0]["fill_style"], painted[1]["fill_style"] = painted[1]["fill_style"], painted[0]["fill_style"]
        painted[2]["fill_style"] = ((.4,), 20, 7, .4)
        self.assertEqual(check()["matching_defaults"], dict(rgb=28, opaque=29, face_flags=29, size=29))
        painted.append(painted[3].copy())
        painted[4].pop("fill_style")
        self.assertEqual(check()["unique_labels_checked"], 28)
        # No claims for invalid settings, stale exports or an unbound matrix.
        contract.write_text(json.dumps({**spec, "parameters": spec["parameters"] * 2}))
        self.assertFalse(check())
        contract.write_text(json.dumps({**spec, "routine_input": []}))
        self.assertFalse(check())
        contract.write_text(json.dumps(spec))
        self.edges.write_text(self.edges.read_text().replace("A\t1", "A\t-1", 1))
        self.assertFalse(check())

    def test_positions_and_ranks_are_checked_even_if_edge_identities_match(self):
        original = self.items.read_text().splitlines()
        header = original[0] + "\trank.A\trank.B\n"
        ranks = [f"{i * 2 + 1}\t{i * 2 + 2}" for i in range(30)]
        self.items.write_text(header + "".join(f"{r}\t{k}\n" for r,k in zip(original[1:], ranks)))
        (self.inputs/"totals.tsv").write_text(
            "source\tpositive\tnegative\tpositive_offset\tnegative_offset\nA\t40\t0\t2.5\t0\nB\t15\t17\t0\t2\n")
        (self.outputs/"preview.sources.tsv").write_text(
            "source\tpositive_total\tnegative_total\tpositive_visible\tnegative_visible\tpositive_offset\tnegative_offset"
            "\tpositive_start_deg\tpositive_width_deg\tnegative_start_deg\tnegative_width_deg\n"
            "A\t40\t0\t30\t0\t2.5\t0\t347\t40\tNA\t0\nB\t15\t17\t15\t15\t0\t2\t29\t15\t45\t17\n")
        (self.outputs/"preview.items.tsv").write_text("item\tcenter_deg\twidth_deg\n" + "".join(
            f"{n}\t{70 + i*9}\t8\n" for i,n in enumerate(self.names)))
        arcs = ["source\tsign\titem\tsource_start\tsource_start_deg\tsource_width_deg\ttarget_start_deg\ttarget_width_deg"]
        for i, name in enumerate(self.names):
            z = i // 2 + (0 if i % 2 else 2)
            arcs.append(f"A\t1\t{name}\t{i+2.5}\t{(349.5 + i)%360}\t1\t{66 + i*9}\t4")
            arcs.append(f"B\t{1 if i%2 else -1}\t{name}\t{z}\t{(29 if i%2 else 45)+z}\t1\t{70 + i*9}\t4")

        def check(table):
            self.edges.write_text("\n".join(table) + "\n")
            result = membership_evidence(self.pdf, self.names)
            self.assertEqual(result["signed_links_matched_in_export"], 60)
            return result.get("endpoint_allocation", {})

        audit = check(arcs)
        self.assertEqual(audit["source_arcs_with_links"], 3)
        self.assertEqual(audit["consistent_source_arcs"], 3)
        self.assertEqual(audit["equally_tiled_item_slots"], 30)
        self.assertEqual(audit["source_arcs_in_supplied_order"], 3)
        self.assertEqual(audit["item_slots_in_supplied_order"], 30)
        self.assertEqual(audit["per_edge_by_degree"], {"2": 4})
        self.assertEqual(audit["item_total_in_source_units"], 8)
        self.assertEqual(audit["unlinked_space"], {"asymmetric": 1, "leading_only": 1,
                                                   "largest_visible_midpoint_shift_deg": 2.5})
        self.assertNotIn("declared_layout", audit)
        mismatch = list(arcs)
        mismatch[1] = arcs[1].replace("\t349.5\t", "\t350.5\t")
        audit = check(mismatch)
        self.assertEqual(audit["consistent_source_arcs"], 2)
        self.assertNotIn("unlinked_space", audit)
        self.assertNotIn("item_total_in_source_units", audit)
        mismatch[1] = arcs[1].replace("\t66\t4", "\t70\t4")
        self.assertEqual(check(mismatch)["equally_tiled_item_slots"], 29)
        mismatch[2] = arcs[2].replace("\t70\t4", "\t66\t4")
        audit = check(mismatch)
        self.assertEqual(audit["equally_tiled_item_slots"], 30)
        self.assertEqual(audit["item_slots_in_supplied_order"], 29)
        mismatch[2] = arcs[2].replace("\t70\t4", "\tNaN\t4")
        self.assertEqual(check(mismatch), {})
        self.items.write_text(self.items.read_text().replace("rank.B", "rank.Z"))
        self.assertEqual(membership_evidence(self.pdf, self.names), {})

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
