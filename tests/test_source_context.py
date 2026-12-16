"""Preserve the inspected plotting call during context pressure, without new reads."""
import json
import unittest

from agent.react_tool_agent import bounded_context, _repeated_source_reads


class SourceContextTests(unittest.TestCase):
    path = "/workspace/jobs/demo/_work/repo/R/plot.R"

    def read(self, a=1, b=60, *, path=None, change="", more=None, ident="source"):
        lines = "\n".join(f"{i}: {i:02d} {'f'*56}{change if i == 29 else ''}" for i in range(a, b+1))
        content = json.dumps(dict(file_path=path or self.path, total_lines=60, shown_lines=f"{a}-{b}",
                                  content=lines, next_read=more, plot_call_check={"observed": True}))
        return {"role": "tool", "name": "read_local_file", "content": content, "tool_call_id": ident}

    def test_only_repeated_numbered_lines_are_removed_before_the_fresh_batch(self):
        messages = [{"role": "assistant", "content": "read"},
                    self.read(), *[self.read(12, 45, ident=str(i)) for i in range(12)],
                    {"role": "assistant", "content": "now"}, self.read(8, 28, ident="new"),
                    {"role": "user", "content": "next"}]
        self.assertEqual(bounded_context(messages, 120000), messages)
        result = bounded_context(messages, 24000)
        self.assertEqual(result[1], messages[1])
        self.assertEqual(result[-3:], messages[-3:])
        self.assertEqual(len(result), len(messages))
        for i in range(2, 14):
            new = json.loads(result[i]["content"])
            self.assertIn("Repeated numbered lines", new["content"])
            self.assertEqual(new["shown_lines"], "12-45")
            self.assertEqual(new["plot_call_check"], {"observed": True})
            self.assertEqual(result[i]["tool_call_id"], messages[i]["tool_call_id"])
            self.assertIn("29: 29", messages[i]["content"])
        again = bounded_context(result + [self.read(20, 50) for _ in range(14)] +
                                [{"role": "assistant", "content": "continue"}], 24000)
        self.assertEqual(again[1], messages[1])
        self.assertIn("Repeated numbered lines", again[-2]["content"])

    def test_abstain_on_partial_changed_or_nonrepository_sources(self):
        for item in [self.read(15, 29, change="different"), self.read(10, 30, more={"start_line": 31}),
                     {"role": "tool", "name": "read_local_file", "content": "invalid"}]:
            keep, repeats = _repeated_source_reads([self.read(), item], 2, 40000)
            self.assertFalse(repeats)
        source = self.read(1, 29)
        self.assertEqual(_repeated_source_reads([source]*3, 3, 40000), (set(), {}))
        for path in ("/jobs/test/package/plot.R", "/jobs/x/_work/plot.R", "/jobs/x/_work/repo/sample.csv",
                     "/jobs/x/_work/repo-backup/name.py"):
            one = self.read(path=path)
            self.assertEqual(_repeated_source_reads([one]*3, 3, 40000), (set(), {}))

    def test_no_cross_path_folding_and_no_second_copy_of_same_file_needed(self):
        left = self.read()
        other = self.read(6, 20, path=self.path.replace("/demo/", "/other/"))
        self.assertEqual(_repeated_source_reads([left, other, left], 2, 40000)[1].keys(), {0})
        self.assertEqual(_repeated_source_reads([left, left, other], 1, 8000), (set(), {}))
        self.assertEqual(_repeated_source_reads([left, left, other], 0, 40000)[1], {})
        self.assertEqual(_repeated_source_reads([left, left, other], 3, 40000)[0], {1})
