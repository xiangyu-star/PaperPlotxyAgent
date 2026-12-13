"""Offline regression tests for the compact Python manual renderer."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from bs4 import BeautifulSoup

from tools.notebook_report_renderer import render_ipynb_to_omicsforge_html


SKILL = Path(__file__).resolve().parents[1] / ".agents/skills/paper-figure-reproduction-backend"


def markdown(source):
    return {"cell_type": "markdown", "source": source}


def code(source, *outputs, tags=()):
    return {"cell_type": "code", "source": source, "outputs": outputs, "metadata": {"tags": tags}}


def rich(html):
    return {"output_type": "display_data", "data": {"text/html": html}}


class NotebookReportRendererTests(unittest.TestCase):
    def render(self, cells, locale="en"):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / f"manual_{locale}.ipynb"
            notebook = json.dumps({"cells": cells}, ensure_ascii=False)
            source.write_text(notebook, encoding="utf-8")
            report = source.with_suffix(".html")
            result = render_ipynb_to_omicsforge_html(source, report, SKILL, execute=False)
            self.assertTrue(result["ok"], result)
            self.assertEqual(source.read_text(encoding="utf-8"), notebook)
            return BeautifulSoup(report.read_text(encoding="utf-8"), "html.parser")

    def test_compact_result_chapters_keep_outputs_with_source_hidden(self):
        headings = {
            "en": ("Purpose of This Notebook", "Plotting Task Overview", "Directory Layout",
                   "Parameter Blocks in main.py", "plot.py Command-Line Contract", "Minimum Self-Check"),
            "cn": ("这个 Notebook 的目的", "图形任务概述", "目录结构",
                   "main.py 参数区", "plot.py 命令行接口契约", "最小自查清单"),
        }
        for locale, (purpose, overview, layout, parameters, cli, checklist) in headings.items():
            with self.subTest(locale=locale):
                chapters = [purpose, overview, layout, "Inputs", "Selection", parameters, cli,
                            "Output", "Results", "Run", "Dependencies", "Fonts", "Integration", checklist]
                table = ('<table><thead><tr><th>Check</th><th>Result</th></tr></thead>'
                         '<tbody><tr><td>Current data</td><td>7 rows</td></tr></tbody></table>')
                stream = {"output_type": "stream", "name": "stdout", "text": ["Observed 7 rows\n"]}
                evidence = {"output_type": "error", "ename": "ValueError", "evalue": "unexpected group"}
                cells = []
                for number, heading in enumerate(chapters, 1):
                    cells.append(markdown(f"# {heading}\n\nChapter description."))
                    if number == 7:
                        for subsection in ("Arguments", "Working directory", "Invocation"):
                            cells.extend([markdown(f"## {subsection}"), code(f"print({subsection!r})", stream)])
                    elif number == 14:
                        cells.append(code("raise RuntimeError('fixture source')", rich(table), stream, evidence))
                        cells.append(code("print('author-visible')", stream, tags=("show-input",)))
                    else:
                        cells.append(code(f"value_{number} = 7", stream))
                doc = self.render(cells, locale)
                rendered = doc.select(".section.level1")
                for number in (2, 6):
                    self.assertFalse(rendered[number - 1].select("pre.python"))
                    self.assertIn("Observed 7 rows", rendered[number - 1].get_text())
                for number in (3, 4, 5, 8, 9, 11, 13):
                    self.assertIn(f"value_{number} = 7", rendered[number - 1].select_one("pre.python").get_text())
                self.assertEqual([sub.select_one("pre.python") is not None for sub in rendered[6].select(".level2")],
                                 [False, False, True])
                last = rendered[13]
                self.assertEqual([p.get_text() for p in last.select("pre.python")], ["print('author-visible')"])
                self.assertEqual([r.get_text(" ", strip=True) for r in last.select("table tbody tr")],
                                 ["Current data 7 rows"])
                self.assertIn("Chapter description.", last.get_text())
                self.assertIn("Observed 7 rows", last.get_text())
                self.assertEqual(last.select_one("pre.nb-error").get_text(), "ValueError: unexpected group")

    def test_other_notebook_respects_explicit_hide_input_without_compact_defaults(self):
        chapters = [markdown(f"# Lesson {n}") for n in range(1, 14)]
        chapters.extend([
            markdown("# Minimum Self-Check"),
            code("sample_value = 7"),
            code("hidden_helper = 2", rich("<p>Helper result</p>"), tags=("hide-input",)),
        ])
        result = self.render(chapters).select(".section.level1")[-1]
        self.assertEqual([p.get_text() for p in result.select("pre.python")], ["sample_value = 7"])
        self.assertEqual(result.select_one(".nb-html-output").get_text(), "Helper result")

    def test_parameter_heading_and_toc_preserve_one_group_and_both_outputs(self):
        chapters = [markdown(f"# Chapter {n}") for n in range(1, 6)]
        chapters.extend([
            markdown("# Parameter Blocks in `main.py`\n\n## Input & `paths`"),
            code("print('teaching example')",
                 rich('<h2>Input &amp; <code>paths</code></h2><pre data-parameter-rows="[]"><code>raw</code></pre>'),
                 rich("<table><tbody><tr><td>Generated value</td></tr></tbody></table>")),
        ])
        doc = self.render(chapters)
        subsection, = doc.select(".section.level2")
        self.assertEqual(subsection.h2.get_text(), "6.1 Input & paths")
        self.assertEqual(subsection.h2.code.get_text(), "paths")
        link, = doc.select("#TOC .tocify-subheader a")
        self.assertEqual(link["href"], f'#{subsection["id"]}')
        self.assertEqual(link.get_text(strip=True, separator=" "), "6.1 Input & paths")
        self.assertEqual(subsection.select_one("pre[data-parameter-rows]").get_text(), "raw")
        self.assertEqual(subsection.select_one("table").get_text(), "Generated value")


if __name__ == "__main__":
    unittest.main()
