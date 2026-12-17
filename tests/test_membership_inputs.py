"""Renderer inputs come from verified mappings, independently of ranking and drawing."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from agent.react_tool_agent import build_default_registry
from scripts.blind_trial import SKILL
from tools import membership_inputs as convert, membership_plot as backend, membership_order as order


LIB = Path(__file__).resolve().parents[1] / SKILL
SETTINGS = dict(source_keys=["E", "W", "N"], positive_titles=["E+", "W+", "N+"],
                negative_titles=["E-", "W-", "N-"], positive_colors=["#A23121", "#A78912", "#D6B237"],
                negative_colors=["#2CAAA1", "#1F418B", "#296AD7"], defaults={"item_weight": 12})
FULL = ("src\tname\tdir\nEast\t007\t+\nEast\tKept too\t+\nEast\tGrey\t-\nEast\tHidden\t-\n"
        "West\tGrey\t+\nWest\t007\t+\nWest\tKept too\t+\nNorth +\tGrey\t-\nNorth +\tMore\t+\n")
DISPLAY = ("src\tname\tdir\nWest\tGrey\t+\nWest\tKept too\t+\nEast\t007\t+\nEast\tKept too\t+\n"
           "East\tGrey\t-\nWest\t007\t+\nNorth +\tGrey\t-\n")
GROUPS = ('"East"\t"West"\t"North +"\t"N"\t"symbol"\n"+"\t"+"\t""\t2\t"**"\n"-"\t"+"\t"-"\t1\t"NS"\n')
BASE = dict(table="derived/full.tsv", source="src", item="name", direction="dir", positive="+", negative="-",
            source_levels=["East", "West", "North +"], display="_work/derived/shown.tsv", minimum_degree=2,
            patterns=dict(table="jobs/current/_work/derived/groups.tsv", count="N", mark="symbol"),
            emphasis=["Kept too"])
MEMBERS = "item\tE\tW\tN\temphasis\tmark\nGrey\t-1\t1\t-1\t0\tNS\nKept too\t1\t1\t0\t1\t**\n007\t1\t1\t0\t0\t**\n"
TOTALS = "source\tpositive\tnegative\nE\t2\t2\nW\t3\t0\nN\t1\t1\n"


class InputTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.work = self.root / "jobs/current/_work"
        self.data = self.work / "derived"
        self.data.mkdir(parents=True)
        self.folder = self.work.parent / "package"
        self.inp = self.folder / "example_input"
        self.inp.mkdir(parents=True)
        for name in ("main.R", "plot.R", "package_list.txt"):
            shutil.copyfile(LIB / "assets/protected-template" / (name + ".template"), self.folder / name)
        self.contract = self.folder / "backend_contract.json"
        self.contract.write_text(json.dumps(dict(entrypoint="main.R", backend="plot.R", delivery_profile="compact")))
        for name, text in (("full", FULL), ("shown", DISPLAY), ("groups", GROUPS)):
            (self.data / (name + ".tsv")).write_text(text, encoding="utf8")

    def snapshot(self):
        return {p.relative_to(self.root): sha256(p.read_bytes()).hexdigest()
                for p in self.root.rglob("*") if p.is_file()}

    def convert(self, **extra):
        return convert.prepare_inputs(self.work, LIB, {**BASE, **extra})

    def test_verified_join_distinct_degree_and_group_size_with_undisplayed_source_counts(self):
        backend.prepare(self.folder, LIB, settings=SETTINGS)
        result = self.convert()
        self.assertEqual([result[k] for k in ("items", "selection_edges", "visible_edges", "patterns_joined",
                                              "emphasized", "emphasized_mixed")], [3, 9, 7, 2, 1, 0])
        self.assertEqual((self.inp / "members.tsv").read_text(), MEMBERS)
        self.assertEqual((self.inp / "totals.tsv").read_text(), TOTALS)
        before = self.snapshot()
        self.assertEqual(self.convert()["created"], [])
        self.assertEqual(self.snapshot(), before)
        edges = order._table(DISPLAY, ["name", "src", "dir"])
        with self.assertRaisesRegex(ValueError, "unconnected banks"):
            order._encode(order._table(MEMBERS, ["item"]), order._table(TOTALS, ["source"]), edges,
                          json.loads(self.contract.read_text(encoding="utf8")),
                          dict(BASE, padding="half_remainder_self", item_ties="first_edge"))

    def test_stable_order_after_degree_only_and_no_unsupported_annotations(self):
        backend.prepare(self.folder, LIB, settings=SETTINGS)
        args = {k: v for k, v in BASE.items() if k not in ("display", "patterns", "emphasis")}
        out = convert.prepare_inputs(self.work, LIB, args)
        self.assertEqual(out["patterns_joined"], 0)
        self.assertEqual((self.inp / "members.tsv").read_text().splitlines()[:2], ["item\tE\tW\tN", "007\t1\t1\t0"])

    def test_pattern_aliases_missing_token_and_mixed_emphasis_are_explicit(self):
        backend.prepare(self.folder, LIB, settings=SETTINGS)
        (self.data / "groups.tsv").write_text(GROUPS.replace("North +", "North..").replace('""', '"NA"'))
        out = self.convert(emphasis=["Grey"], patterns=dict(BASE["patterns"], columns=["East", "West", "North.."],
                                                             absent="NA"))
        self.assertEqual(out["emphasized_mixed"], 1)
        self.assertIn("Grey\t-1\t1\t-1\t1\tNS", (self.inp / "members.tsv").read_text())

    def test_rejects_partial_members_duplicates_wrong_sign_or_count_and_conflicts_without_side_effects(self):
        backend.prepare(self.folder, LIB, settings=SETTINGS)
        for name, bad in [
                ("shown", DISPLAY.replace("North +\tGrey\t-\n", "")),
                ("full", FULL.replace("North +\tGrey\t-", "North +\tGrey\t+")),
                ("full", FULL + "East\t007\t+\n"), ("shown", DISPLAY + "West\t007\t-\n"),
                ("shown", DISPLAY.replace("East\t007\t+\n", "").replace("West\t007\t+\n", "")),
                ("groups", GROUPS.replace("\t2\t", "\t3\t")), ("groups", GROUPS.split('"-"')[0]),
                ("groups", GROUPS + GROUPS.splitlines()[-1] + "\n"), ("groups", GROUPS.replace('"+"', '"?"'))]:
            path = self.data / (name + ".tsv")
            orig = path.read_bytes()
            path.write_text(bad)
            with self.subTest(name=name, bad=bad):
                before = self.snapshot()
                with self.assertRaises(ValueError):
                    self.convert()
                self.assertEqual(self.snapshot(), before)
            path.write_bytes(orig)
        (self.inp / "totals.tsv").write_text("source\tpositive\tnegative\nE\t2\t9\n")
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "differs"):
            self.convert()
        self.assertEqual(self.snapshot(), before)

    def test_no_cross_case_reads_or_implicit_truthy_directions(self):
        backend.prepare(self.folder, LIB, settings=SETTINGS)
        before = self.snapshot()
        for bad in (dict(table="jobs/other/_work/derived/full.tsv"), dict(table="../_work/derived/full.tsv"),
                    dict(display="_work/visual_audit/shown.tsv"), dict(display="repo/client.tsv"),
                    dict(patterns=dict(BASE["patterns"], table="C:/Other.tsv")), dict(minimum_degree=True),
                    dict(emphasis=["Hidden"]), dict(emphasis=["Grey", "Grey"]), dict(source="dir"),
                    dict(source_levels=["West", "West", "North +"]), dict(positive="-"), dict(item=7),
                    dict(guess=True), dict(patterns=dict(BASE["patterns"], absent="-"))):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.convert(**bad)
            self.assertEqual(self.snapshot(), before)
        with self.assertRaisesRegex(ValueError, "displayed edge table"):
            convert.prepare_inputs(self.work, LIB, {k: v for k, v in BASE.items() if k not in ("minimum_degree", "display")})

    def test_isolated_trial_through_registry_and_conflicting_options(self):
        shutil.copytree(LIB, self.root / SKILL)
        reg = build_default_registry(self.root)
        reg.active_work = self.work
        def call(**kw):
            return json.loads(reg.execute("configure_membership_chords", kw))
        self.assertFalse(call(prepare_inputs=BASE)["ok"])
        before = self.snapshot()
        self.assertTrue(call(settings=SETTINGS, trial_only=True)["ok"])
        for extra in (dict(changes={"dpi": 90}), dict(settings=SETTINGS), dict(adopt_trial=True), dict(native_order={})):
            self.assertFalse(call(prepare_inputs=BASE, trial_only=True, **extra)["ok"])
        result = call(prepare_inputs=BASE, trial_only=True)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["trial_only"])
        self.assertEqual((self.work / "membership_trial/package/example_input/members.tsv").read_text(), MEMBERS)
        self.assertFalse(list(self.inp.iterdir()))
        self.assertEqual(before, {k: v for k, v in self.snapshot().items() if "membership_trial" not in k.parts})

    def test_readonly_on_source_change_even_with_valid_initial_counts(self):
        backend.prepare(self.folder, LIB, settings=SETTINGS)
        base = convert._convert
        def changed(*args):
            result = base(*args)
            (self.data / "shown.tsv").write_text(DISPLAY.replace("Grey", "Blue"))
            return result
        with patch.object(convert, "_convert", side_effect=changed), self.assertRaisesRegex(ValueError, "changed"):
            self.convert()
        self.assertFalse(list(self.inp.iterdir()))

    def test_control_errors_return_all_incompatible_fields_and_never_apply_partial_options(self):
        shutil.copytree(LIB, self.root / SKILL)
        reg = build_default_registry(self.root)
        reg.active_work = self.work
        errors = {"label_cex": .8, "title_cex": .6, "link_order": "input",
                  "item_layout": "equal", "dpi": 10, "show_axis": "false"}
        before = self.snapshot()
        resp = json.loads(reg.execute("configure_membership_chords", {
            "settings": dict(SETTINGS, defaults={**errors, "bearing": -6, "item_weight": 12})}))
        self.assertFalse(resp["ok"])
        self.assertEqual(set(resp["invalid_controls"]), set(errors))
        self.assertIn("aligned_fit", resp["invalid_controls"]["item_layout"])
        self.assertIn("item_pt", resp["invalid_controls"]["label_cex"])
        self.assertFalse(resp["installed"])
        self.assertEqual(self.snapshot(), before)
        params = backend._parameters(SETTINGS)
        old = json.dumps(params)
        with self.assertRaises(backend.ControlErrors):
            backend._overrides(params, {"bearing": 78, **errors}, 3)
        self.assertEqual(json.dumps(params), old)
