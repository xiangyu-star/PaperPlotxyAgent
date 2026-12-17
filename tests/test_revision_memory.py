"""Local review routing uses structured evidence, never the case name or free-form summary."""
import json
import unittest

from agent.revision_memory import RevisionMemory


GEOMETRY = "global_orientation_and_geometry"
LAYERS = "tracks_and_layers_hierarchy"
TYPE = "labels_and_typography"
STYLE = "color_palette_and_opacity"


def finding(category=LAYERS, region="inner track", text=""):
    return {"category": category, "region": region, "generated_observation": text}


def audit(overlap, clipped=0):
    return {"available": True, "collision_count": overlap, "clipped_count": clipped}


class RevisionRoutingTests(unittest.TestCase):
    def setUp(self):
        self.memory = RevisionMemory()
        self.step = 0

    def observe(self, *defects, reference="reference", **fields):
        self.step += 1
        self.memory.record(reference, {"blocking_defects": list(defects), **fields}, self.step)
        return self.memory.snapshot()[-1].get("next_action")

    def test_ink_contact_history_remains_distinct_from_coarse_overlap(self):
        ink = {"available": True, "label_count": 70, "contact_count": 8}
        a = {**audit(0), "radial_capacity": {"radial_labels": 70, "ink": ink}}
        self.assertEqual(self.observe(finding(TYPE), text_collision_audit=a), "verify_glyph_clearance")
        self.assertIn("8 对环周字形接触", self.memory.hint())
        ink.update(contact_count=0, partial_coverage=True)
        self.observe(finding(TYPE), text_collision_audit=a)
        self.assertNotIn("ink_contacts", self.memory.snapshot()[-1])

    def test_measured_distributed_contacts_can_outweigh_a_single_box_conflict(self):
        ink = dict(available=True, label_count=90, contact_count=12,
                   contacted_spans=17, contacts_by_clock={"12": 4, "1": 3, "7": 5})
        ring = dict(radial_labels=90, tight_neighbors_if_one_row=23, ink=ink)
        data = {**audit(1, 1), "radial_capacity": ring}
        self.assertEqual(self.observe(finding(TYPE), text_collision_audit=data), "compare_radial_packing")
        self.assertIn("contacts_by_clock", self.memory.hint())
        self.assertIn("compare_label_layouts", self.memory.hint())
        for patch in ({"contacts_by_clock": {"1": 12}}, {"contacted_spans": 5},
                      {"contacts_by_clock": {"12": 4, "2": 3, "3": 9}},
                      {"contacts_by_clock": {"0": 4, "1": 3, "7": 5}},
                      {"contacts_by_clock": None}, {"label_count": False}):
            ring["ink"] = {**ink, **patch}
            self.assertNotEqual(self.observe(finding(TYPE), text_collision_audit=data), "compare_radial_packing")
        ring["ink"] = ink
        ring["tight_neighbors_if_one_row"] = 0
        self.assertNotEqual(self.observe(finding(TYPE), text_collision_audit=data), "compare_radial_packing")
        ring["tight_neighbors_if_one_row"] = 23
        self.assertNotEqual(self.observe(finding(STYLE), text_collision_audit=data), "compare_radial_packing")
        self.assertEqual(self.observe(finding(TYPE), text_collision_audit=data, reference_extent="incomplete"),
                         "verify_reference_extent")

    def test_repeated_missing_statistics_return_to_evidence_once_per_pair(self):
        item = finding("annotations_and_significance", text="The pattern annotations are absent.")
        self.observe(item, finding(TYPE), text_collision_audit=audit(2))
        self.assertEqual(self.observe(item, finding(TYPE), text_collision_audit=audit(1)),
                         "verify_annotation_basis")
        self.assertIn("只有筛选子集时不得代算", self.memory.hint())
        self.assertEqual(self.observe(item, finding(TYPE), text_collision_audit=audit(1)),
                         "compare_label_layouts")
        self.memory.note("randomize_membership_patterns", {"ok": True})
        self.assertNotEqual(self.observe(item), "verify_annotation_basis")
        self.assertNotEqual(self.observe(item, reference="other"), "verify_annotation_basis")

    def test_annotation_loss_survives_alternate_wording_but_not_a_typography_complaint(self):
        category = "annotations_and_significance"
        for i, text in enumerate(("No visible star strings above the bars.",
                                  "The interval appears without any p-values.",
                                  "置信区间上方没有显著性标识。")):
            ref = f"ref-{i}"
            self.observe(finding(category, text="Annotations are missing."), reference=ref)
            self.assertEqual(self.observe(finding(category, text=text), reference=ref,
                                          text_collision_audit=audit(4)), "verify_annotation_basis")
        self.observe(finding(category, text="The stars are compressed without enough space."))
        self.assertFalse(self.memory.snapshot()[-1].get("missing_annotation"))
        self.observe(finding(TYPE, text="No visible stars."))
        self.assertFalse(self.memory.snapshot()[-1].get("missing_annotation"))

    def test_crop_takes_priority_over_style_and_layout(self):
        self.assertEqual(self.observe(finding(STYLE), finding(TYPE), reference_extent="uncertain",
                                      text_collision_audit=audit(1)), "verify_reference_extent")
        self.assertNotIn("get_drawings", self.memory.hint())
        self.assertNotIn("compare_label_layouts", self.memory.hint())
        self.assertEqual(self.observe(finding("review"), finding("reference_extent")), "verify_reference_extent")
        self.assertEqual(self.observe(finding("review"), reference_extent="unavailable"), "verify_review")

    def test_check_empty_ring_before_labels_only_if_critic_reports_layer_issue(self):
        metrics = {"ring_geometry": {"interior": {"check_missing_layer": True}}}
        errors = dict(metrics=metrics, text_collision_audit=audit(24))
        self.assertEqual(self.observe(finding(TYPE), **errors), "compare_label_layouts")
        self.assertEqual(self.observe(finding(LAYERS, text="No chords visible"), **errors),
                         "verify_ring_interior")
        self.assertIn("transparency", self.memory.hint())
        self.assertNotEqual(self.observe(finding(LAYERS, text="No chords visible")),
                            "verify_ring_interior")

    def test_preflight_does_not_assume_missing_labels_are_better_layout(self):
        def render(n, overlap, clipped=0):
            return self.memory.preflight_hint(dict(ok=True, pdf_preflight={
                **audit(overlap, clipped), "total_labels": n}))
        self.assertFalse(render(120, 10))
        self.assertFalse(self.memory.preflight_hint({"ok": True}))
        self.assertFalse(self.memory.preflight_hint(dict(ok=False, pdf_preflight=audit(1))))
        hint = render(32, 0)
        self.assertIn("120 降至 32", hint)
        self.assertIn("仅显示高亮项", hint)
        self.assertFalse(self.memory.snapshot())
        self.assertFalse(render(30, 0))
        self.assertFalse(render(30, 4))
        self.assertFalse(render(26, 0))
        self.assertFalse(render(200, 30))
        self.assertFalse(render(160, 0))
        self.assertFalse(render(120, 4))
        self.assertFalse(render(20, 2, 2))
        self.assertFalse(render(None, 0))
        self.assertFalse(render(2, 0))

    def test_large_type_regression_with_small_text_segmentation_changes_points_to_effective_arguments(self):
        def result(n, overlap, size, majority, width=185):
            fit = dict(page_mm=[width, 180], common_label_sizes=[dict(native_pt=size, count=majority)])
            return dict(ok=True, pdf_preflight={**audit(overlap), "total_labels": n, "print_fit": fit})
        before = result(205, 8, 5, 155)
        self.assertFalse(self.memory.preflight_hint(before))
        text = self.memory.preflight_hint(result(211, 85, 7, 157))
        self.assertIn("5 → 7 pt", text)
        self.assertIn("显式传参", text)
        self.assertIn("205 → 211", text)
        self.assertFalse(self.memory.snapshot())
        for after in (result(211, 85, 7, 101), result(211, 85, 7, 157, 235),
                      result(211, 85, 5, 156), result(211, 85, True, 154), result(211, 11, 7, 158),
                      result(248, 85, 7, 157), result(211, 85, 7, 231)):
            with self.subTest(after=after):
                memory = RevisionMemory()
                memory.preflight_hint(before)
                self.assertFalse(memory.preflight_hint(after))

    def test_source_padding_is_independent_of_count_driven_sector_positions(self):
        layout = dict(source_arcs=6, matching_source_arcs=6, item_slots=85, matching_item_slots=85,
                      departure_from_180_deg={"combined": -8.4})
        ends = dict(declared_layout=layout, unlinked_space={"trailing_only": 4})
        feedback = {**audit(0), "total_labels": 110, "membership_coverage": {"endpoint_allocation": ends}}
        result = {"ok": True, "pdf_preflight": feedback}
        hint = self.memory.preflight_hint
        self.assertFalse(hint(result))
        result["endpoint_order_review"] = {"priority_supplied": False}
        ends["source_arcs_in_supplied_order"] = 6
        self.assertFalse(hint(result))
        del ends["source_arcs_in_supplied_order"]
        layout["matching_item_slots"] = 84
        self.assertFalse(hint(result))
        layout["matching_item_slots"] = 85
        text = hint(result)
        self.assertIn("-8.4°", text)
        self.assertIn("4 段来源弧", text)
        self.assertIn("native_order", text)
        self.assertFalse(hint(result))
        self.assertFalse(self.memory.snapshot())

    def test_ring_body_and_colour_alerts_precede_local_text_moves(self):
        metrics = {"ring_geometry": {"fidelity": {"warnings": ["small body"]}}}
        errors = dict(metrics=metrics, text_collision_audit=audit(24))
        self.assertEqual(self.observe(finding(TYPE), **errors), "compare_label_layouts")
        self.assertEqual(self.observe(finding(GEOMETRY), finding(TYPE), **errors), "verify_ring_structure")
        self.assertIn("signed_chord_layout", self.memory.hint())

    def test_only_explicit_large_layout_losses_trigger_an_alternative(self):
        row = {"rows": 80, "hidden_for_layout": 30, "other_hidden": 5}
        preflight = {**audit(0), "total_labels": 45}
        doc = {"ok": True, "pdf_preflight": preflight,
               "layer_evidence": {"suppressed_for_layout": [row]}}
        basic = self.memory.preflight_hint(doc)
        self.assertIn("30 项因排版被隐藏", basic)
        self.assertNotIn("membership", basic)
        preflight["radial_capacity"] = {"radial_labels": 42}
        self.assertIn("trial_only=true", self.memory.preflight_hint(doc))
        for bad in (0, -1, 19, 81, "30", True, None):
            row["hidden_for_layout"] = bad
            self.assertEqual(self.memory.preflight_hint(doc), "")

    def test_ordinal_variants_only_suggest_checking_an_aligned_row(self):
        def item(where):
            return finding(LAYERS, where, "Missing interval. Confirm source data.")

        self.observe(item("Full panel, 21st labelled row from the top, interval"))
        self.assertEqual(self.observe(item("plot, row 21 from the top")), "verify_source_mapping")
        self.assertNotIn("same_region", self.memory.snapshot()[-1])
        self.assertNotEqual(self.observe(item("row 21 from the bottom")), "verify_source_mapping")
        self.assertNotEqual(self.observe(item("row 22 from the bottom")), "verify_source_mapping")
        self.assertNotEqual(self.observe(item("panel B row 22 from the bottom")), "verify_source_mapping")
        self.assertNotEqual(self.observe(item("panel A row 22 from the bottom")), "verify_source_mapping")
        self.observe(item("第 22 行，从上数"))
        self.assertEqual(self.observe(item("22nd row from top")), "verify_source_mapping")
        self.assertNotEqual(self.observe(item("row 22 from top"), reference="new"), "verify_source_mapping")

    def test_direction_requires_a_matching_finding_and_measured_candidate(self):
        metrics = {"orientation": {"candidate": "top_bottom"}}
        self.assertIsNone(self.observe(finding(GEOMETRY, "axis", "too short"), metrics=metrics,
                                       summary_zh="颠倒"))
        self.assertIsNone(self.observe(finding(TYPE, "title", "reversed"), metrics=metrics))
        self.assertIsNone(self.observe(finding(GEOMETRY, "axis", "inverted"),
                                       metrics={"orientation": {"candidate": None}}))
        self.assertEqual(self.observe(finding(GEOMETRY, "axis", "order reversed"), metrics=metrics),
                         "verify_orientation")
        self.assertIn("禁止镜像", self.memory.hint())

    def test_layout_comparison_requires_measured_counts_and_changes_after_unsuccessful_trial(self):
        self.assertIsNone(self.observe(finding(TYPE, "left"), text_collision_audit=audit(True)))
        self.assertIsNone(self.observe(finding(TYPE, "right"), text_collision_audit={"available": False}))
        self.assertEqual(self.observe(finding(TYPE), text_collision_audit=audit(2)), "compare_label_layouts")
        self.memory.note("compare_label_layouts", {"ok": False})
        self.assertEqual(self.observe(finding(TYPE), text_collision_audit=audit(0, 2)), "compare_label_layouts")
        self.memory.note("compare_label_layouts", {"ok": True})
        self.assertEqual(self.observe(finding(TYPE), text_collision_audit=audit(1, 1)), "inspect_label_bounds")
        self.memory.note("compare_label_layouts", {"ok": True})
        self.assertEqual(self.observe(finding(TYPE), text_collision_audit=audit(1)), "compare_label_layouts")
        self.assertIsNone(self.observe(text_collision_audit=audit(0)))
        self.assertEqual(self.memory.hint(), "")

    def test_relative_color_order_is_only_a_corroborated_diagnostic(self):
        left = {"red": [10, 20], "cyan": [15, 21], "green": [40, 20], "blue": [45, 21]}
        flipped = {key: [93 - pair[0], pair[1]] for key, pair in left.items()}
        shifted = {key: [pair[0] + 30, pair[1]] for key, pair in left.items()}
        def assess(ref, gen, category=GEOMETRY, extent="complete"):
            self.memory = RevisionMemory()
            return self.observe(finding(category, "body", "order reversed"),
                                metrics={"color_centers_pct_xy_from_top_left":
                                         {"generated": gen, "reference": ref}},
                                reference_extent=extent, text_collision_audit=audit(3))
        self.assertEqual(assess(left, flipped), "verify_color_order")
        self.assertEqual(assess(left, shifted), "compare_label_layouts")
        self.assertEqual(assess(left, flipped, STYLE), "compare_label_layouts")
        self.assertEqual(assess(left, flipped, extent="uncertain"), "verify_reference_extent")
        self.assertEqual(assess(left, {"red": [51, 1], "blue": [1, 1]}), "compare_label_layouts")
        self.assertEqual(assess(left, {**flipped, "red": [True, 0]}), "compare_label_layouts")
        self.assertEqual(assess(left, None), "compare_label_layouts")

    def test_typography_hint_requires_a_matching_size_finding_and_measurements(self):
        metrics = {"equal_width_typography": {"unique_matches": 3, "median_ratio": .83}}
        self.assertIsNone(self.observe(finding(TYPE, "left", "font weight"), metrics=metrics))
        self.assertIsNone(self.observe(finding(LAYERS, "right", "smaller circles"), metrics=metrics))
        self.assertIsNone(self.observe(finding(TYPE, "left", "smaller text"),
                                       metrics={"equal_width_typography": {"unique_matches": False}}))
        self.assertEqual(self.observe(finding(TYPE, "right", "字号过小"), metrics=metrics), "verify_type_scale")
        self.assertIn("equal_width_typography", self.memory.hint())
        self.assertEqual(self.observe(finding(TYPE, "top", "smaller font"), metrics=metrics,
                                      text_collision_audit=audit(1)), "compare_label_layouts")

    def test_repeated_category_requires_same_region_and_successful_script(self):
        self.assertIsNone(self.observe(finding(region="H1 Left")))
        self.assertIsNone(self.observe(finding(region="H1 Right")))
        self.assertNotIn("same_region", self.memory.snapshot()[-1])
        self.memory.note("run_job_script", {"ok": False})
        self.assertEqual(self.observe(finding(region="H3 right")), "verify_render_path")
        self.memory.note("run_job_script", {"ok": True})
        self.assertEqual(self.observe(finding(region=" RIGHT ")), "isolate_render_variable")
        self.memory.note("run_job_script", {"ok": True})
        self.assertEqual(self.observe(finding(region="Right")), "trace_render_path")
        self.assertEqual(self.memory.snapshot()[-1]["same_region"], [LAYERS])
        self.assertIsNone(self.observe(finding(TYPE, "Right")))

    def test_hotspot_id_alone_or_a_changed_reference_cannot_indicate_repetition(self):
        for region in ("H1", "H1", "global", "global", [], [], "top", "bottom"):
            self.assertIsNone(self.observe(finding(region=region)))
        self.assertIsNone(self.observe(finding(region="bottom"), reference="other"))
        self.assertEqual(len(self.memory.snapshot()), 1)
        self.memory.record("other", {"blocking_defects": None}, 40)
        self.assertIsNone(self.observe(finding(region="bottom"), reference="other"))
        self.memory.record("", {"blocking_defects": []}, 42)
        self.assertFalse(self.memory.snapshot())
        self.assertFalse(self.memory.hint())

    def test_table_question_must_be_local_and_not_already_witnessed(self):
        conflict = finding(region="Row 4", text="missing segment")
        self.assertIsNone(self.observe(conflict))
        self.assertEqual(self.observe(conflict, finding(STYLE)), "verify_source_mapping")
        self.memory.replace_latest("reference", {"blocking_defects": [conflict], "table_witness": {"ok": True}}, 3)
        self.assertEqual(self.memory.snapshot()[-1]["next_action"], "trace_render_path")
        self.assertEqual(len(self.memory.snapshot()), 2)
        other = finding(region="row 11", text="disagrees with source data")
        self.assertIsNone(self.observe(other))
        self.assertEqual(self.observe(other), "verify_source_mapping")
        self.assertNotEqual(self.observe(finding(TYPE, "row 11", "text is missing")), "verify_source_mapping")

    def test_snapshot_is_bounded_and_excludes_free_text(self):
        for i in range(10):
            self.memory.note("run_job_script", {"ok": True, "stdout": "private log"})
            self.observe(finding(STYLE, "private location", "private note"), finding(["arbitrary"]),
                         summary_zh="private summary", metrics=["private measurement"])
        self.assertEqual(len(self.memory.snapshot()), 4)
        self.assertNotIn("private", json.dumps(self.memory.snapshot()) + self.memory.hint())
        self.assertNotIn("arbitrary", json.dumps(self.memory.snapshot()))


if __name__ == "__main__":
    unittest.main()
