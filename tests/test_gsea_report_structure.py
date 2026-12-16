"""The GSEA structure gate handles rendered reports without executing their contents."""

import importlib.util
from pathlib import Path
import tempfile
import unittest

from bs4 import BeautifulSoup


SCRIPT = (
    Path(__file__).resolve().parents[1]
    / ".agents/skills/paper-figure-reproduction-backend/scripts/audit_gsea_report.py"
)
SPEC = importlib.util.spec_from_file_location("gsea_report_structure", SCRIPT)
AUDIT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(AUDIT)
TITLES = [f"Chapter role {number}" for number in range(1, 15)]
TABLE = (
    "<table><thead><tr><th>Check</th><th>Observed result</th></tr></thead>"
    "<tbody><tr><td>Files</td><td>3 present</td></tr></tbody></table>"
)
PREVIEW = """
<div class="figure-preview-inline">
  <div class="figure-preview-header"><h2>Figure Preview</h2></div>
  <div class="figure-comparison">
    <figure><figcaption>Reproduced panel</figcaption><img src="data:image/png;base64,YQ=="></figure>
    <figure><figcaption>Reference panel</figcaption><img src="data:image/png;base64,Yg=="></figure>
  </div>
</div>
"""


def report(language):
    def subsection(chapter, index, title, body):
        number = f"{chapter}.{index}"
        return f'<div class="section level2" id="id-{number}"><h2>{number} {title}</h2>{body}</div>'

    if language == "python":
        script = "py"
        runtime = "python -B"
        rebuild = "jupyter nbconvert --to html demo_en.ipynb"
        example = '<pre class="sourceCode python"><code>print("contract_version")</code></pre>'
        output = f'<div class="nb-html-output">{TABLE}</div>'

    else:
        script = "R"
        runtime = "Rscript --vanilla"
        rebuild = 'Rscript -e "rmarkdown::render(\'demo_en.Rmd\')"'
        example = '<div class="sourceCode"><pre><code class="r">print(spec$contract_version)</code></pre></div>'
        output = "<pre><code>## contract_version 1.1.0</code></pre>"

    pair = example + output
    cli = f"<pre class='bash'>{runtime} plot.{script} --config ../style.json</pre>"
    tree = f"package/\n├── main.{script}\n└── input/\n    └── rows.tsv"
    cards = '<div class="summary-card"><span class="label">A</span><span class="value">B</span></div>'
    parameters = """<pre data-parameter-rows='[["width", "10", "Width"]]'>width 10 Width</pre>"""
    chapters = [
        '<aside class="hero-note">How to read</aside><div class="summary-grid">' + cards * 4 + "</div>",
        "<p>Overview</p>" + TABLE,
        f'<pre class="text">{tree}</pre>' + pair,
        subsection(4, 1, "Overview", "<p>Input summary</p>") + subsection(4, 2, "Rows", pair),
        pair,
        subsection(6, 1, "Geometry", parameters),
        subsection(7, 1, "Options", "<p>Optional JSON</p>")
        + subsection(7, 2, "Paths", "<p>Use the current directory</p>")
        + subsection(7, 3, "Examples", cli),
        pair + (PREVIEW if language == "python" else PREVIEW.replace("<h2>", '<h2 class="toc-ignore">')),
        subsection(9, 1, "Output data", pair) + subsection(9, 2, "Statistics", "<p>Sample count</p>"),
        f"<pre class='sh'>{runtime} main.{script}\n{runtime} plot.{script} --config ../style.json\n{rebuild}</pre>",
        pair,
        "<p>Arial and no randomness</p>",
        '<p>Entry points</p>' + TABLE.replace("Check", "File").replace("Observed result", "Invocation")
        + example + "<pre><code>contract_version 1.1.0</code></pre>",
        f'<div class="nb-html-output"><div class="table-scroll">{TABLE}</div></div>'
        '<script>throw Error("This script must never be evaluated by the static checks");</script>',
    ]
    body = "".join(
        f'<div class="section level1" id="chapter-{index}"><h1>{index} {TITLES[index-1]}</h1>{content}</div>'
        for index, content in enumerate(chapters, 1)
    )
    html = '<main><div id="header"><h1 class="title">Figure example</h1><h4 class="date">2026-01-01</h4></div>'
    return BeautifulSoup(html + body + "</main>", "html.parser")


class ReportStructureTests(unittest.TestCase):
    def check_report(self, doc=None, language="python", **kwargs):
        return AUDIT.audit_structure(doc or report(language), "en", TITLES, language, **kwargs)

    def test_contents_entries_must_match_the_numbered_headings_in_order(self):
        headings = ["6 参数区", "6.1 成员名称", "6.2 轨道"]
        AUDIT.check_contents_titles(["6 参数区", "6.1\n 成员名称 ", "6.2\xa0轨道"], headings, "cn")
        for stale in (headings[:2], [headings[0], headings[2], headings[1]],
                      ["6 参数区", "6.1 item_labels", "6.2 轨道"]):
            with self.assertRaisesRegex(ValueError, "cn: contents"):
                AUDIT.check_contents_titles(stale, headings, "cn")

    def test_group_titles_check_visible_words_and_their_own_parameters(self):
        contract = {"parameters": [{"name": "width", "group": "page_extent"}],
                    "parameter_group_titles": {"cn": {"page_extent": "画布尺寸"},
                                               "en": {"page_extent": "Geometry"}}}
        for language in ("r", "python"):
            doc = report(language)
            self.assertFalse(AUDIT.parameter_heading_issues(doc, "en", contract))
            self.assertFalse(AUDIT.parameter_heading_issues(doc, "cn", {"parameters": []}))
            self.assertTrue(AUDIT.parameter_heading_issues(doc, "cn", contract))
            heading = doc.select(".section.level1")[5].select_one("h2")
            heading.string = "6.1 画布尺寸"
            self.assertFalse(AUDIT.parameter_heading_issues(doc, "cn", contract))
            heading.string = "6.1 page_extent"
            self.assertTrue(AUDIT.parameter_heading_issues(doc, "cn", contract))
            heading.string = "6.1 Geometry"
            panel = doc.select_one("pre[data-parameter-rows]")
            panel["data-parameter-rows"] = '[["height","10","Height"]]'
            self.assertIn("parameter names", AUDIT.parameter_heading_issues(doc, "en", contract)[0])
            for malformed in (None, {}, {"en": {"page_extent": ""}}, {"en": {"other": "Geometry"}}):
                bad = dict(contract, parameter_group_titles=malformed)
                self.assertIn("distinct plain-text title", AUDIT.parameter_heading_issues(doc, "en", bad)[0])

    def test_python_rich_outputs_and_r_console_outputs_share_the_profile(self):
        for language in ("python", "r"):
            with self.subTest(language=language):
                self.assertEqual(self.check_report(language=language), [])

    def test_checklist_requires_only_one_table_with_measured_results(self):
        for addition, message in (
            ("<p>Assertions used in this case are listed below.</p>", "keep only the computed results table"),
            ('<pre class="sourceCode python"><code>print(rows)</code></pre>', "hide source"),
            ("<div>Extra internal QA commentary</div>", "keep only the computed results table"),
            ("<div><p>Iteration notes</p></div>", "keep only the computed results table"),
            (TABLE, "include one populated check-and-results table"),
        ):
            with self.subTest(addition=addition):
                doc = report("python")
                doc.select_one("#chapter-14").append(BeautifulSoup(addition, "html.parser"))
                self.assertTrue(any(f"chapter 14: {message}" in issue or message in issue
                                    for issue in self.check_report(doc)))
        doc = report("r")
        doc.select_one("#chapter-14 tbody td:last-child").string = "NEEDS_REFINEMENT"
        self.assertTrue(any("workflow scores" in issue for issue in self.check_report(doc, "r")))

    def test_checks_validate_numbered_subsection_roles_and_preview_order(self):
        doc = report("python")
        extra = doc.select_one("#chapter-9 .section.level2").extract()
        doc.select_one("#chapter-8").append(extra)
        preview = doc.select_one(".figure-preview-inline").extract()
        doc.select_one("#chapter-8 h1").insert_after(preview)
        messages = self.check_report(doc)
        self.assertTrue(any("chapter 8: keep content inline" in issue for issue in messages))
        self.assertTrue(any("chapter 8: put the output inventory" in issue for issue in messages))
        self.assertTrue(any("chapter 9: include distinct result tables" in issue for issue in messages))
        self.assertTrue(any("section 8.1: expected a consecutive" in issue for issue in messages))

    def test_r_preview_heading_needs_the_tocify_exclusion_marker(self):
        doc = report("r")
        del doc.select_one(".figure-preview-header h2")["class"]
        self.assertTrue(any("preview heading toc-ignore" in issue for issue in self.check_report(doc, "r")))

    def test_static_audit_compares_tree_against_files(self):
        with tempfile.TemporaryDirectory() as workspace:
            package = Path(workspace)
            (package / "input").mkdir()
            (package / "input" / "rows.tsv").touch()
            (package / "main.py").touch()
            self.assertEqual(self.check_report(package=package), [])
            (package / "input" / "other.tsv").touch()
            (package / "input" / "rows.tsv").unlink()
            self.assertTrue(any("directory tree missing ['input/other.tsv']; extra ['input/rows.tsv']" in issue
                                for issue in self.check_report(package=package)))

    def test_source_and_output_must_be_ordered_and_parameter_builder_hidden(self):
        doc = report("python")
        dep = doc.select_one("#chapter-11")
        dep.append(dep.select_one("pre").extract())
        params = doc.select_one("#chapter-6")
        params.append(BeautifulSoup('<pre class="sourceCode python"><code>print(rows)</code></pre>',
                                    "html.parser"))
        params.select_one("pre[data-parameter-rows]")["data-parameter-rows"] = "[]"
        messages = self.check_report(doc)
        self.assertTrue(any("chapter 11: include a python example followed by its rendered output" in issue
                            for issue in messages))
        self.assertTrue(any("chapter 6: hide the source" in issue for issue in messages))
        self.assertTrue(any("chapter 6: parameter display must include structured rows" in issue
                            for issue in messages))

    def test_title_is_the_chart_name_in_both_pipeline_and_standalone_audit(self):
        from tools.reference_outline import report_title_issue
        for name in ("扩展数据图 7b：细胞比例弦图", "Fig. 12c | Heat map", "Heatmap (EDFig. 10a)",
                     "Supplementary Figure S5a: Heat map", "细胞图谱 · R 绘图示例",
                     "Extended Data Figure 10B: Cell states", "Smith et al. · Nature 2022 · Heat map",
                     "附图 4：表达分布", "Heat map · APPROXIMATE_PUBLIC_RECONSTRUCTION",
                     "扩展数据图\n4B 细胞分群", "图 6d（细胞比例）", "补充图 S8a的复现",
                     "Extended Data 8a | Cell atlas", "Supplementary 6b: Cell atlas"):
            doc = report("r")
            doc.select_one(".title").string = name
            self.assertTrue(report_title_issue(name), name)
            self.assertTrue(any("header: Use the subject" in t for t in self.check_report(doc, "r")), name)
        for name in ("WNT 相关性与富集图", "3D cell atlas", "M1/M2 评分分布", "Circos plot of gene sets",
                     "Figure-ground contrast", "T cell states at 24 h", "Supplementary motor cortex",
                     "泛癌基因图 3 组比较", "3D: Cell assembly", "图像分析与组织分区"):
            self.assertFalse(report_title_issue(name), name)

    def test_preamble_and_run_role_have_separate_diagnostics(self):
        doc = report("r")
        doc.select_one("#header").insert_after(BeautifulSoup("<p>Extra byline above chapters</p>", "html.parser"))
        doc.select_one("#chapter-10 pre").string = "Rscript --vanilla main.R"
        messages = self.check_report(doc, "r")
        self.assertTrue(any("header: move preface" in issue for issue in messages))
        self.assertTrue(any("chapter 10: show a command for configuration run" in issue for issue in messages))
        self.assertTrue(any("chapter 10: show a command for report rendering" in issue for issue in messages))


if __name__ == "__main__":
    unittest.main()
