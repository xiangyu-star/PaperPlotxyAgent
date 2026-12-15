"""Illustrative signed sets. No external case data or online provider required."""
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import unittest

import numpy as np

from agent.react_tool_agent import build_default_registry
from scripts.blind_trial import SKILL
from tools import pattern_null as pn


POP = (b"item\tA\tB\tC\nm\t1\t-1\t1\nn\t1\t-1\t1\no\t-1\t1\tNA\n"
       b"p\t-1\t1\t-1\nq\t1\t0\t-1\nr\t0\t0\t0\ns\tNA\t1\t0\nt\t0\tNA\tNA\n")
METHOD = dict(universe_basis="Full source tables with eligibility masks and unique identifiers.",
              min_sources=2, sampling="independent_rows", replicates=179, seed=126)


def slow_counts(arr, mode, n, seed):
    """Explicit row expansion and tuple counting, independent of ternary packing."""
    rng = np.random.default_rng(seed)
    signs = {0: 0, 1: 1, 2: -1, -1: 0}
    observations = Counter(tuple(signs[v] for v in row) for row in arr if sum(row > 0) >= 2)
    out = {key: [count, n, 0, 0, 0, 0] for key, count in observations.items()}
    for _ in range(n):
        selections = []
        for col in arr.T:
            pool = np.flatnonzero(col >= 0)
            pos = int(sum(col == 1))
            neg = int(sum(col == 2))
            per_item = [[] for _ in col]
            if mode == "disjoint":
                sample = rng.choice(pool, size=pos+neg, replace=False)
                up, down = sample[:pos], sample[pos:]
            else:
                up = rng.choice(pool, size=pos, replace=False)
                down = rng.choice(pool, size=neg, replace=False)
            for i in up:
                per_item[i].append(1)
            for i in down:
                per_item[i].append(-1)
            selections.append(per_item)
        counts = Counter()
        for member in zip(*selections):
            for j in range(max(map(len, member))):
                key = tuple(v[j] if j < len(v) else 0 for v in member)
                counts[key] += 1
        for key, stats in out.items():
            observed = observations[key]
            c = counts[key]
            stats[2] += c
            stats[3] += int(c > 0)
            stats[4] += int(c > observed)
            stats[5] += int(c == observed)
    return out


class PatternNullTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.work = self.root/"jobs/case/_work"
        self.work.mkdir(parents=True)
        self.tsv = self.work/"all.tsv"
        self.tsv.write_bytes(POP)

    def test_oracle_with_missing_items_and_overlapping_samples(self):
        _, a = pn._load(POP)
        for mode in ("disjoint", "independent_rows"):
            for seed in (9, 687):
                rows, sizes = pn.randomize(a, 2, mode, 73, seed)
                self.assertEqual(sizes, [(7, 3, 2), (7, 3, 2), (6, 2, 2)])
                self.assertEqual({tuple(r[:3]): r[3:] for r in rows}, slow_counts(a, mode, 73, seed))
        # In this limiting case every eligible ID occurs twice in each source.
        repeated = [(np.arange(2), 2, 2)] * 3
        first, extra = pn._one_draw(repeated, 2, np.random.default_rng(72), "independent_rows")
        self.assertEqual(list(first), [13, 13])
        self.assertEqual(list(extra), [26, 26])

    def test_immutable_receipts_and_current_job_only(self):
        skill = self.root / SKILL
        skill.mkdir(parents=True)
        (skill / "SKILL.md").touch()
        reg = build_default_registry(self.root)
        name = "randomize_membership_patterns"
        def run(path):
            return json.loads(reg.execute(name, dict(population=str(path), **METHOD)))
        self.assertFalse(run(self.tsv)["ok"])
        reg.active_work = self.work
        receipt = run("_work/all.tsv")
        self.assertTrue(receipt["ok"], receipt)
        self.assertEqual(receipt["patterns"], 4)
        self.assertEqual(receipt["selected_items"], 5)
        for path in (self.tsv, "case/_work/all.tsv", "jobs/case/_work/all.tsv"):
            self.assertEqual(run(path), receipt)
        output = self.work.parent/receipt["output"]
        info = json.loads((self.work.parent/receipt["method"]).read_bytes())
        self.assertEqual(info["output_sha256"], sha256(output.read_bytes()).hexdigest())
        self.assertEqual(info["input_sha256"], sha256(POP).hexdigest())
        self.assertEqual(info["universe_basis"], METHOD["universe_basis"])
        self.assertNotIn("p_value", output.read_text())
        outside = self.work.parent/"all.tsv"
        outside.write_bytes(POP)
        self.assertFalse(run(outside)["ok"])
        self.assertFalse(run("_work/../_work/all.tsv")["ok"])
        output.write_bytes(b"changed")
        self.assertFalse(run(self.tsv)["ok"])
        self.assertEqual(output.read_bytes(), b"changed")

    def test_reject_redirects_and_hard_links(self):
        linked = self.work/"alias.tsv"
        try:
            os.link(self.tsv, linked)
        except OSError:
            self.skipTest("hard links not available")
        with self.assertRaises(ValueError):
            pn.analyze(self.work, linked, **METHOD)
        linked.unlink()
        try:
            linked.symlink_to(self.tsv)
        except OSError:
            return
        with self.assertRaises(ValueError):
            pn.analyze(self.work, linked, **METHOD)

    def test_unsupported_background_and_incoherent_method(self):
        for raw in (POP.replace(b"t\t0", b"m\t0"), POP.replace(b"m\t1", b"m\t2"),
                    POP.replace(b"item", b"symbol"), POP.replace(b"\tB\t", b"\tA\t"),
                    b"item\tA\tB\nm\t1\t-1\nn\t-1\t1\n",
                    b"item\tA\tB\tC\nm\t1\t0\t1\nn\t-1\t-1\t0\no\t0\t1\t-1\n",
                    b"item\tA\tB\nm\t0\t1\nn\t-1\t0\n",
                    POP + b"unmapped\tNA\tNA\tNA\n"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.tsv.write_bytes(raw)
                pn.analyze(self.work, self.tsv, **METHOD)
        self.tsv.write_bytes(POP)
        for kw in (dict(seed=True), dict(min_sources=4), dict(sampling="any"), dict(seed=-1),
                   dict(universe_basis=""), dict(replicates=50001), dict(replicates=2.7)):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                pn.analyze(self.work, self.tsv, **{**METHOD, **kw})
