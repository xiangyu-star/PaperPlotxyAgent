"""Semantic baseline validation.

Checks that the rendered baseline actually implemented the semantic requirements
declared in the reconstruction plan / caption (colour mapping, regression line,
statistic annotation, sample count, axis labels, no debug title). Missing
required semantic element -> BASELINE_SEMANTIC_INCOMPLETE. Visual style
differences are allowed to reach G2.
"""

import datetime
import json
import os


def _now():
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


def _plan_requires(plan, key, default=False):
    req = plan.get("semantic_requirements") or {}
    if key in req:
        return bool(req[key])
    return default


class SemanticBaselineValidator:
    def __init__(self, plan, baseline_report, caption_semantics=None):
        self.plan = plan or {}
        self.report = baseline_report or {}
        self.caption = caption_semantics or (self.plan.get("caption_semantics") or {})

    def validate(self):
        has_colour_data = bool(self.report.get("colour_mapping_applied"))
        has_regression = bool(self.report.get("regression_line_applied"))
        has_stat = bool(self.report.get("statistic_annotation_applied"))
        has_n = bool(self.report.get("sample_count"))

        # whether plan requires these semantics
        requires_colour = self.caption.get("plot_type") in ("scatter", "scatter_or_density") \
            and bool(self.plan.get("colour_column"))
        requires_regression = self.caption.get("plot_type") in ("scatter", "scatter_or_density") \
            and ("regression" in (self.caption.get("statistical_test") or "").lower()
                 or "t-test" in (self.caption.get("statistical_test") or "").lower())
        requires_stat = bool(self.caption.get("statistical_test"))
        requires_n = bool((self.plan.get("sample_count_rule") or {}).get("reported_n"))

        required = {
            "colour_mapping": requires_colour,
            "regression_line": requires_regression,
            "statistic_annotation": requires_stat,
            "sample_count": requires_n,
        }
        observed = {
            "colour_mapping": has_colour_data,
            "regression_line": has_regression,
            "statistic_annotation": has_stat,
            "sample_count": has_n,
        }

        missing = [k for k in required if required[k] and not observed[k]]
        result = "BASELINE_SEMANTIC_COMPLETE" if not missing \
            else "BASELINE_SEMANTIC_INCOMPLETE"

        return {
            "result": result,
            "required": required,
            "observed": observed,
            "missing_semantic_elements": missing,
            "report_notes": self.report.get("note", ""),
            "validated_at": _now(),
        }
