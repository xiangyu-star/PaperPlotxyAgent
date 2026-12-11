"""Semantic baseline validation generic tests.

Scenarios (no current paper / SCZ / gsMap references):
1. plan requires colour but renderer omits -> BASELINE_SEMANTIC_INCOMPLETE
2. plan requires regression but renderer omits -> fail
3. statistic annotation missing -> fail
4. semantics complete but style differs -> BASELINE_SEMANTIC_COMPLETE (allowed to G2)
5. no-colour plot does not force colour
6. no-regression plot does not force regression
"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from agent.semantic_baseline_validation import SemanticBaselineValidator

results = []


def check(name, cond, detail=""):
    results.append({"name": name, "pass": bool(cond), "detail": detail})
    print(("PASS" if cond else "FAIL"), "-", name, detail if detail else "")


def make_plan(colour_col="score", stat_test="two-sided t-test", reported_n=312,
              plot_type="scatter"):
    return {
        "colour_column": colour_col,
        "sample_count_rule": {"reported_n": reported_n},
        "caption_semantics": {"plot_type": plot_type, "statistical_test": stat_test},
    }


def make_report(colour=False, regression=False, stat=False, n=False):
    return {
        "colour_mapping_applied": colour,
        "regression_line_applied": regression,
        "statistic_annotation_applied": stat,
        "sample_count": 312 if n else 0,
    }


def test_s1_plan_colour_renderer_omits():
    plan = make_plan(colour_col="score")
    rep = make_report(colour=False, regression=True, stat=True, n=True)
    v = SemanticBaselineValidator(plan, rep).validate()
    check("s1.incomplete", v["result"] == "BASELINE_SEMANTIC_INCOMPLETE", v["result"])
    check("s1.missing_colour", "colour_mapping" in v["missing_semantic_elements"],
          json.dumps(v["missing_semantic_elements"]))


def test_s2_plan_regression_renderer_omits():
    plan = make_plan(stat_test="regression")
    rep = make_report(colour=True, regression=False, stat=True, n=True)
    v = SemanticBaselineValidator(plan, rep).validate()
    check("s2.incomplete", v["result"] == "BASELINE_SEMANTIC_INCOMPLETE")
    check("s2.missing_regression", "regression_line" in v["missing_semantic_elements"])


def test_s3_statistic_annotation_missing():
    plan = make_plan(stat_test="two-sided t-test")
    rep = make_report(colour=True, regression=True, stat=False, n=True)
    v = SemanticBaselineValidator(plan, rep).validate()
    check("s3.incomplete", v["result"] == "BASELINE_SEMANTIC_INCOMPLETE")
    check("s3.missing_stat", "statistic_annotation" in v["missing_semantic_elements"])


def test_s4_semantic_complete_style_differs():
    plan = make_plan(colour_col="score", stat_test="two-sided t-test", reported_n=312)
    rep = make_report(colour=True, regression=True, stat=True, n=True)
    v = SemanticBaselineValidator(plan, rep).validate()
    check("s4.complete", v["result"] == "BASELINE_SEMANTIC_COMPLETE", v["result"])
    check("s4.no_missing", v["missing_semantic_elements"] == [])


def test_s5_no_colour_not_forced():
    plan = make_plan(colour_col=None, stat_test="two-sided t-test")
    rep = make_report(colour=False, regression=True, stat=True, n=True)
    v = SemanticBaselineValidator(plan, rep).validate()
    check("s5.complete", v["result"] == "BASELINE_SEMANTIC_COMPLETE")
    check("s5.colour_not_required", v["required"]["colour_mapping"] is False)


def test_s6_no_regression_not_forced():
    plan = make_plan(colour_col="score", stat_test="", plot_type="barplot")
    rep = make_report(colour=True, regression=False, stat=False, n=True)
    v = SemanticBaselineValidator(plan, rep).validate()
    check("s6.complete", v["result"] == "BASELINE_SEMANTIC_COMPLETE")
    check("s6.regression_not_required", v["required"]["regression_line"] is False)


# run
test_s1_plan_colour_renderer_omits()
test_s2_plan_regression_renderer_omits()
test_s3_statistic_annotation_missing()
test_s4_semantic_complete_style_differs()
test_s5_no_colour_not_forced()
test_s6_no_regression_not_forced()

failed = [r for r in results if not r["pass"]]
print()
print("TOTAL: %d  PASS: %d  FAIL: %d" % (len(results), len(results) - len(failed), len(failed)))

with open(os.path.join(os.path.dirname(__file__), "semantic_validation_test_results.json"), "w", encoding="utf-8") as f:
    json.dump({"total": len(results), "passed": len(results) - len(failed), "failed": len(failed),
               "results": results}, f, ensure_ascii=False, indent=2)

sys.exit(1 if failed else 0)
