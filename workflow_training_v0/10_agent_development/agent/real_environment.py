"""Real environment planning + real execution planning.

Environment planner: infer language and read actual requirements files.
Execution planner: build a safe author execution plan. Never invent commands;
if the author code's safe execution cannot be determined -> G1.
"""

import datetime
import json
import os
import re


def _now():
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


def _read(path, max_bytes=200000):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read(max_bytes)
    except OSError:
        return ""


def infer_language(repo_root):
    markers = {
        "PYTHON": ["requirements.txt", "pyproject.toml", "setup.py", "environment.yml",
                   "Pipfile", "*.py", "*.ipynb"],
        "R": ["description", "renv.lock", "*.r", "*.rmd", "*.rnw"],
        "SHELL": ["*.sh", "*.bash", "makefile", "*.slurm"],
        "JULIA": ["project.toml", "manifest.toml"],
    }
    scores = {k: 0 for k in markers}
    for root, _, files in os.walk(repo_root):
        for fn in files:
            low = fn.lower()
            for lang, patterns in markers.items():
                for p in patterns:
                    if p.startswith("*"):
                        if low.endswith(p[1:]):
                            scores[lang] += 1
                    elif low == p:
                        scores[lang] += 3
    total = sum(scores.values())
    if not total:
        return "UNKNOWN"
    best = max(scores, key=scores.get)
    return best


class EnvironmentPlanner:
    def __init__(self, repo_root, preferred_language="AUTO"):
        self.repo_root = repo_root
        self.preferred = (preferred_language or "AUTO").upper()

    def plan(self):
        language = infer_language(self.repo_root)
        if self.preferred in ("R", "PYTHON") and language == "UNKNOWN":
            language = self.preferred

        found = {}
        for fn in ("requirements.txt", "pyproject.toml", "environment.yml",
                   "renv.lock", "DESCRIPTION", "Makefile", "INSTALL", "README.md",
                   "setup.py", "Pipfile"):
            p = os.path.join(self.repo_root, fn)
            if os.path.isfile(p):
                found[fn] = {"path": fn, "size_bytes": os.path.getsize(p)}

        plan = {
            "language": language,
            "preferred_language": self.preferred,
            "environment_files": found,
            "isolation_policy": {
                "python": "venv in case workspace",
                "r": "renv/isolated library preferred",
                "no_global_pollution": True,
            },
            "install_policy": {
                "use_controlled_command_runner": True,
                "max_install_minutes": 10,
                "no_admin": True,
                "no_global_env_modification": True,
            },
            "unresolved_items": [],
        }
        if not found:
            plan["unresolved_items"].append("no environment manifest files found")
        if language == "UNKNOWN":
            plan["unresolved_items"].append("language undetermined")
        return plan


class ExecutionPlanner:
    def __init__(self, repo_root, language, code_map=None):
        self.repo_root = repo_root
        self.language = language
        self.code_map = code_map or {}

    def plan(self):
        script = self.code_map.get("script_path") or ""
        function = self.code_map.get("function") or ""
        full = os.path.join(self.repo_root, script) if script and not os.path.isabs(script) \
            else script

        plan = {
            "language": self.language,
            "entry_script_or_notebook": script,
            "target_function": function,
            "working_directory": self.repo_root,
            "input_bindings": self.code_map.get("input_references") or [],
            "environment": {"isolated": True},
            "command": "",
            "command_safe": False,
            "expected_outputs": [],
            "timeout_seconds": 600,
            "memory_policy": {"warn_fraction": 0.5, "pause_fraction": 0.7},
            "cache_policy": "cache referenced not copied",
            "evidence": {"source": "figure_code_map.json"},
            "unresolved_items": [],
        }

        if not script:
            plan["unresolved_items"].append("no entry script identified")
            plan["command_safe"] = False
            return plan

        if not os.path.isfile(full):
            plan["unresolved_items"].append("entry script missing on disk")
            plan["command_safe"] = False
            return plan

        if self.language == "R":
            plan["command"] = ["Rscript", script]
            plan["command_safe"] = True
            plan["expected_outputs"] = self._expected_r_outputs(full)
        elif self.language == "PYTHON":
            plan["command"] = ["python", script]
            plan["command_safe"] = True
            plan["expected_outputs"] = self._expected_py_outputs(full)
        else:
            plan["unresolved_items"].append(
                "cannot determine safe execution for language %r" % self.language)
            plan["command_safe"] = False
        return plan

    def _expected_r_outputs(self, path):
        text = _read(path)
        outs = []
        for m in re.finditer(r"(?:ggsave|savePlot|pdf|png|jpeg|svg)\s*\(\s*[\"']([^\"']+)[\"']",
                             text, re.I):
            outs.append({"path": m.group(1), "kind": "figure_output"})
        return outs

    def _expected_py_outputs(self, path):
        text = _read(path)
        outs = []
        for m in re.finditer(r"(?:savefig|plt\.savefig)\s*\(\s*[\"']([^\"']+)[\"']",
                             text, re.I):
            outs.append({"path": m.group(1), "kind": "figure_output"})
        return outs
