"""Repository role assessment.

Classifies a repository as FIGURE_REPRODUCTION / METHOD_IMPLEMENTATION /
MIXED / DATA_OR_RESULTS / UNRESOLVED based on actual content evidence
(README, directory structure, figure-labelled scripts, method modules,
tutorials/notebooks, plotting modules, paper-specific analysis evidence).
Never judged by repo name alone.
"""

import os
import re

ROLES = [
    "FIGURE_REPRODUCTION_REPOSITORY",
    "METHOD_IMPLEMENTATION_REPOSITORY",
    "MIXED_REPOSITORY",
    "DATA_OR_RESULTS_REPOSITORY",
    "UNRESOLVED",
]

FIGURE_TOKEN_RE = re.compile(
    r"\bfig(?:ure)?[_\s-]?\d+[a-z]?\b|fig\.[ ]?\d+|panel\s*[a-z]|figure\s*\d+",
    re.I)
METHOD_WORDS = ("method", "algorithm", "implementation", "compute", "model",
                "estimate", "statistic", "regression", "ldsc", "enrichment")
PLOT_WORDS = ("plot", "visual", "manhattan", "figure", "draw", "render", "ggsave",
              "savefig", "scatter", "heatmap", "barplot")


def _read(path, max_bytes=100000):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read(max_bytes)
    except OSError:
        return ""


def _scan_scripts(repo_root):
    figure_labelled = []
    method_modules = []
    plotting_modules = []
    notebooks = 0
    for root, _, files in os.walk(repo_root):
        for fn in files:
            low = fn.lower()
            rel = os.path.relpath(os.path.join(root, fn), repo_root)
            if fn.endswith((".py", ".R", ".r", ".rmd", ".rnw")):
                if FIGURE_TOKEN_RE.search(fn) or FIGURE_TOKEN_RE.search(rel):
                    figure_labelled.append(rel)
                text = _read(os.path.join(root, fn))
                if any(w in text.lower() for w in METHOD_WORDS):
                    method_modules.append(rel)
                if any(w in text.lower() for w in PLOT_WORDS):
                    plotting_modules.append(rel)
            elif fn.endswith(".ipynb"):
                notebooks += 1
    return figure_labelled, method_modules, plotting_modules, notebooks


class RepositoryRoleAssessment:
    def __init__(self, repo_root):
        self.repo_root = repo_root

    def assess(self):
        fig_labelled, method_modules, plotting_modules, notebooks = _scan_scripts(self.repo_root)
        readme_text = ""
        for name in ("README.md", "README.rst", "readme.md"):
            p = os.path.join(self.repo_root, name)
            if os.path.isfile(p):
                readme_text = _read(p)
                break
        readme_lower = readme_text.lower()
        readme_evidence = {
            "mentions_reproduction": any(w in readme_lower for w in
                                         ("reproduc", "recreate", "figure", "fig. ")),
            "mentions_method": any(w in readme_lower for w in METHOD_WORDS),
            "mentions_install_tool": any(w in readme_lower for w in
                                         ("install", "pip install", "usage", "command line", "cli")),
            "readme_present": bool(readme_text),
        }

        # paper-specific analysis evidence: files/notebooks/docs referencing
        # analysis concepts (not a hardcoded paper)
        paper_specific = []
        for root, _, files in os.walk(self.repo_root):
            for fn in files:
                if fn.endswith((".md", ".ipynb", ".rst", ".txt")):
                    rel = os.path.relpath(os.path.join(root, fn), self.repo_root)
                    text = _read(os.path.join(root, fn)).lower()
                    if any(w in text for w in ("reproduc", "paper", "manuscript",
                                               "analysis of", "figure 1", "figure 2",
                                               "fig. 1", "supplementary")):
                        paper_specific.append(rel)

        dir_structure = {
            "has_src": os.path.isdir(os.path.join(self.repo_root, "src")),
            "has_tests": os.path.isdir(os.path.join(self.repo_root, "tests")),
            "has_docs": os.path.isdir(os.path.join(self.repo_root, "docs")),
            "has_notebooks": any(f.endswith(".ipynb")
                                 for _, _, fs in os.walk(self.repo_root) for f in fs),
            "has_examples": os.path.isdir(os.path.join(self.repo_root, "examples"))
                            or os.path.isdir(os.path.join(self.repo_root, "tutorials")),
        }

        fig_count = len(fig_labelled)
        method_count = len(method_modules)
        plot_count = len(plotting_modules)
        paper_specific_count = len(paper_specific)

        # scoring
        fig_score = fig_count * 3 + (1 if readme_evidence["mentions_reproduction"] else 0)
        method_score = method_count + (2 if readme_evidence["mentions_method"] else 0) \
            + (1 if readme_evidence["mentions_install_tool"] else 0)
        data_score = 1 if any("data" in rel.lower() for rel in
                              (os.listdir(self.repo_root) if os.path.isdir(self.repo_root) else [])) else 0

        if fig_score >= 3 and fig_score >= method_score and fig_count > 0:
            role = "FIGURE_REPRODUCTION_REPOSITORY"
        elif method_score >= 2 and method_score > fig_score:
            role = "METHOD_IMPLEMENTATION_REPOSITORY"
        elif fig_score >= 2 and method_score >= 2:
            role = "MIXED_REPOSITORY"
        elif data_score and not fig_score and not method_score:
            role = "DATA_OR_RESULTS_REPOSITORY"
        else:
            role = "UNRESOLVED"

        confidence = 0.0
        if role == "FIGURE_REPRODUCTION_REPOSITORY" and fig_count > 0:
            confidence = 0.8
        elif role == "METHOD_IMPLEMENTATION_REPOSITORY" and method_count > 0:
            confidence = 0.7
        elif role == "MIXED_REPOSITORY":
            confidence = 0.6
        elif role == "DATA_OR_RESULTS_REPOSITORY":
            confidence = 0.5

        return {
            "role": role,
            "confidence": confidence,
            "evidence": {
                "readme_evidence": readme_evidence,
                "directory_structure": dir_structure,
                "figure_labelled_scripts": fig_labelled[:20],
                "figure_labelled_script_count": fig_count,
                "method_modules": method_modules[:20],
                "method_module_count": method_count,
                "plotting_modules": plotting_modules[:20],
                "plotting_module_count": plot_count,
                "notebooks_count": notebooks,
                "paper_specific_analysis_evidence": paper_specific[:20],
                "paper_specific_analysis_count": paper_specific_count,
            },
            "note": "role assessed from content evidence, not repo name",
        }
