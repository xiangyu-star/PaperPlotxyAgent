"""Generic figure-mapping V2 tests (10 scenarios).

Deliberately avoids any reference to the current validation paper, gsMap, SCZ,
CA1, or s41586-025-08757-x. Uses synthetic generic repos/papers.
"""

import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from agent.repository_role import RepositoryRoleAssessment
from agent.figure_mapping_v2 import FigureMappingV2
from agent.source_data_mapping import SourceDataMapper, ConsistencyChecker
from agent.reconstruction_plan import build_reconstruction_plan

results = []


def check(name, cond, detail=""):
    results.append({"name": name, "pass": bool(cond), "detail": detail})
    print(("PASS" if cond else "FAIL"), "-", name, detail if detail else "")


def make_repo(files):
    d = tempfile.mkdtemp(prefix="v2fix_")
    for rel, content in files.items():
        p = os.path.join(d, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
    return d


def write_xlsx(path, sheets):
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
    wb.save(path)


GENERIC_CAPTION = ("Scatter plot showing the correlation between the score of a "
                   "target cell population and its spatial coordinate along the "
                   "anterior-posterior axis, with cells coloured by significance. "
                   "The P value for the black regression line is from a two-sided "
                   "t-test (n = 312).")

GENERIC_PAPER = {
    "source_data_links": [
        {"url": "https://example.org/sd.xlsx", "anchor_text": "source data fig. 2 (download xlsx )"},
    ],
    "data_source_candidates": [],
}


def test_s1_direct_figure_script():
    repo = make_repo({"Fig4.py": "def plot_fig4():\n    pass\n",
                      "README.md": "# repo\n"})
    role = RepositoryRoleAssessment(repo).assess()
    check("s1.role_repro", role["role"] == "FIGURE_REPRODUCTION_REPOSITORY", role["role"])
    m = FigureMappingV2(repo, figure_id="Figure 4", panel_id="c",
                        caption_text=GENERIC_CAPTION).run()
    check("s1.exact", m["figure_plotting_code_status"] == "EXACT_AUTHOR_FIGURE_CODE")
    check("s1.strategy", m["reproduction_strategy"] == "AUTHOR_FIGURE_CODE")
    check("s1.exact_flag", m["exact_author_figure_code"] is True)


def test_s2_method_lib_with_paper_notebook():
    repo = make_repo({
        "src/pkg/model.py": "# compute method\nclass Model: pass\n",
        "notebooks/paper_figure2.ipynb": '{"cells":[],"metadata":{}}',
        "README.md": "# install usage\n",
    })
    role = RepositoryRoleAssessment(repo).assess()
    check("s2.role_method", role["role"] in ("METHOD_IMPLEMENTATION_REPOSITORY", "MIXED_REPOSITORY"),
          role["role"])
    check("s2.notebook_count", role["evidence"]["notebooks_count"] >= 1)


def test_s3_no_figure_code_but_source_data():
    repo = make_repo({"src/pkg/model.py": "# method\nclass Model: pass\n",
                      "README.md": "# usage\n"})
    sd_dir = tempfile.mkdtemp(prefix="sd3_")
    sd_path = os.path.join(sd_dir, "sd.xlsx")
    write_xlsx(sd_path, {"Fig. 2c": [["axis", "-Log10(p-value)"]] + [["1", "2"]] * 312})
    mapper = SourceDataMapper({})
    sd_map = mapper.build_source_data_map(sd_path, "Figure 2", "c", GENERIC_CAPTION)
    cons = ConsistencyChecker(caption_text=GENERIC_CAPTION, figure_id="Figure 2",
                              panel_id="c").check(sd_map)
    m = FigureMappingV2(repo, figure_id="Figure 2", panel_id="c",
                        caption_text=GENERIC_CAPTION,
                        source_data_map=sd_map, source_data_path=sd_path,
                        consistency=cons).run()
    check("s3.no_exact_figure", m["exact_author_figure_code"] is False)
    check("s3.source_status", m["source_data_status"] == "DIRECT_AUTHOR_SOURCE_DATA_AVAILABLE")
    check("s3.strategy", m["reproduction_strategy"] in (
        "AUTHOR_METHOD_CODE_PLUS_SOURCE_DATA", "AUTHOR_SOURCE_DATA_RECONSTRUCTION"),
        m["reproduction_strategy"])
    check("s3.level", m["mapping_level"] in ("A", "B"))


def test_s4_source_data_unique_panel():
    sd_path = os.path.join(tempfile.mkdtemp(), "sd.xlsx")
    write_xlsx(sd_path, {
        "Fig. 2a": [["x", "y"], ["1", "2"]],
        "Fig. 2c": [["axis", "-Log10(p-value)"]] + [["1", "2"]] * 312,
    })
    mapper = SourceDataMapper({})
    sd_map = mapper.build_source_data_map(sd_path, "Figure 2", "c", GENERIC_CAPTION)
    check("s4.panel_c", sd_map["relation_to_panel"] == "panel_c", sd_map["relation_to_panel"])
    check("s4.conf", sd_map["confidence"] >= 0.7)


def test_s5_source_data_multiple_sheets_ambiguous():
    sd_path = os.path.join(tempfile.mkdtemp(), "sd.xlsx")
    write_xlsx(sd_path, {
        "Fig. 2a": [["axis", "-Log10(p-value)"]] + [["1", "2"]] * 312,
        "Fig. 2b": [["axis", "-Log10(p-value)"]] + [["1", "2"]] * 312,
    })
    mapper = SourceDataMapper({})
    sd_map = mapper.build_source_data_map(sd_path, "Figure 2", "c", GENERIC_CAPTION)
    check("s5.ambiguous", sd_map["relation_to_panel"] in ("ambiguous", "unknown"),
          sd_map["relation_to_panel"])
    check("s5.low_conf", sd_map["confidence"] <= 0.3)


def test_s6_caption_statistics_consistent():
    sd_path = os.path.join(tempfile.mkdtemp(), "sd.xlsx")
    write_xlsx(sd_path, {"Fig. 2c": [["axis", "-Log10(p-value)"]] + [["1", "2"]] * 312})
    mapper = SourceDataMapper({})
    sd_map = mapper.build_source_data_map(sd_path, "Figure 2", "c", GENERIC_CAPTION)
    cons = ConsistencyChecker(caption_text=GENERIC_CAPTION, figure_id="Figure 2",
                              panel_id="c").check(sd_map)
    check("s6.pass", cons["result"] == "PASS", json.dumps(cons))
    check("s6.n_match", cons["reported_n"] == 312 and cons["source_data_rows"] == 312)


def test_s7_caption_statistics_inconsistent():
    sd_path = os.path.join(tempfile.mkdtemp(), "sd.xlsx")
    write_xlsx(sd_path, {"Fig. 2c": [["axis", "-Log10(p-value)"]] + [["1", "2"]] * 500})
    mapper = SourceDataMapper({})
    sd_map = mapper.build_source_data_map(sd_path, "Figure 2", "c", GENERIC_CAPTION)
    cons = ConsistencyChecker(caption_text=GENERIC_CAPTION, figure_id="Figure 2",
                              panel_id="c").check(sd_map)
    check("s7.fail", cons["result"] == "FAIL", json.dumps(cons))


def test_s8_method_code_only_no_source_data():
    repo = make_repo({"src/pkg/model.py": "# method\nclass Model: pass\n",
                      "README.md": "# usage\n"})
    m = FigureMappingV2(repo, figure_id="Figure 2", panel_id="c",
                        caption_text=GENERIC_CAPTION,
                        source_data_map={"tables": []}).run()
    check("s8.method_status", m["method_code_status"] in ("EXACT", "PARTIAL"))
    check("s8.no_source", m["source_data_status"] == "NOT_AVAILABLE")
    check("s8.human", m["reproduction_strategy"] == "HUMAN_MAPPING_REQUIRED",
          m["reproduction_strategy"])


def test_s9_plot_and_method_different_files():
    repo = make_repo({
        "src/pkg/model.py": "# method\nclass Model: pass\n",
        "src/pkg/plot_fig2.py": "def plot_fig2():\n    pass\n",
        "README.md": "# usage\n",
    })
    m = FigureMappingV2(repo, figure_id="Figure 2", panel_id="c",
                        caption_text=GENERIC_CAPTION).run()
    ev = m["evidence"]
    files = ev.get("figure_token_scripts", []) + ev.get("caption_semantic_files", [])
    check("s9.plot_file_present", any("plot_fig2" in f for f in files), json.dumps(files))


def test_s10_generic_package():
    repo = make_repo({"src/pkg/__init__.py": "",
                      "src/pkg/core.py": "# generic lib\n",
                      "pyproject.toml": "[project]\nname='x'\n",
                      "README.md": "# generic python package\n"})
    role = RepositoryRoleAssessment(repo).assess()
    check("s10.role", role["role"] in ("METHOD_IMPLEMENTATION_REPOSITORY", "UNRESOLVED"),
          role["role"])


# run
test_s1_direct_figure_script()
test_s2_method_lib_with_paper_notebook()
test_s3_no_figure_code_but_source_data()
test_s4_source_data_unique_panel()
test_s5_source_data_multiple_sheets_ambiguous()
test_s6_caption_statistics_consistent()
test_s7_caption_statistics_inconsistent()
test_s8_method_code_only_no_source_data()
test_s9_plot_and_method_different_files()
test_s10_generic_package()

failed = [r for r in results if not r["pass"]]
print()
print("TOTAL: %d  PASS: %d  FAIL: %d" % (len(results), len(results) - len(failed), len(failed)))

with open(os.path.join(os.path.dirname(__file__), "figure_mapping_v2_test_results.json"), "w", encoding="utf-8") as f:
    json.dump({"total": len(results), "passed": len(results) - len(failed), "failed": len(failed),
               "results": results}, f, ensure_ascii=False, indent=2)

sys.exit(1 if failed else 0)


