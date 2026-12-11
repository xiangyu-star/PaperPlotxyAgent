"""ReAct Tool-Calling Agent for PaperPlotxyAgent (single-shot & multi-turn interactive chat).

核心架构（Thought -> Tool Call -> Observation -> Next Step）：
1. ToolRegistry：把本地 Python 函数注册成 OpenAI Function Calling 的 JSON Schema；
2. build_default_registry：内置 10 个核心科研复现工具（Skill 规范加载、论文元数据解析、
   全文/图注/代码数据链接抽取、GitHub 检索、仓库克隆、本地仓库扫描、代码片段阅读、
   Skill 模板脚手架生成、任务列表查看、规范审计）；
3. ReActToolAgent：支持单轮 `run()` 与多轮有状态对话 `chat_turn()`。
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any, Callable

from providers.openai_provider import OpenAIProvider
from skills_runtime.backend_skill_bridge import BackendSkillBridge
from tools.job_manager import JobManager
from tools.literature_resolver import (
    extract_paper_sources,
    resolve_paper_metadata,
    search_github_repos,
)
from tools.repo_scanner import scan_repository


DEFAULT_SYSTEM_PROMPT = (
    "You are PaperPlotxyAgent, an autonomous scientific-figure reproduction ReAct agent.\n"
    "Rules:\n"
    "1. Reply in the same language as the user (Chinese if the user writes Chinese).\n"
    "2. ALWAYS use the registered tools to verify papers, captions, GitHub repositories, code files, "
    "Skill rules, jobs, and package audits instead of guessing from memory.\n"
    "3. NEVER fabricate DOIs, URLs, GitHub repositories, file paths, code mappings, or audit results. "
    "If a paper is paywalled or a link cannot be verified, state that honestly as UNRESOLVED.\n"
    "4. When asked to reproduce a paper figure:\n"
    "   - First call `resolve_paper_metadata` (and `get_skill_guidance(stage='source_discovery')` if needed) "
    "to lock the exact DOI/PMCID/journal.\n"
    "   - Then call `extract_paper_sources` with the PMCID/DOI and `figure_id` to retrieve the exact figure caption, "
    "Code Availability, Data Availability, GitHub/Zenodo URLs, and GEO/GSA accessions.\n"
    "   - If official GitHub links are missing or need verification, call `search_github_repos`.\n"
    "   - When an official repo is verified and the user wants reproduction started, you may clone it "
    "(`clone_github_repo`), scan it (`scan_local_repo`), and inspect the target figure script (`read_local_file`).\n"
    "   - Present clear, structured, grounded evidence and tell the user the exact next decision/action."
)


class ToolRegistry:
    """Lightweight registry mapping tool names to OpenAI tool schemas and callables."""

    def __init__(self):
        self._schemas: dict[str, dict] = {}
        self._handlers: dict[str, Callable[..., Any]] = {}

    def register(
        self,
        name: str,
        description: str,
        parameters: dict,
        handler: Callable[..., Any],
    ) -> None:
        self._schemas[name] = {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": parameters,
            },
        }
        self._handlers[name] = handler

    def openai_tools(self) -> list[dict]:
        return list(self._schemas.values())

    def tool_names(self) -> list[str]:
        return list(self._schemas.keys())

    def execute(self, name: str, arguments: dict) -> str:
        handler = self._handlers.get(name)
        if not handler:
            return json.dumps({"error": f"Unknown tool: {name}"}, ensure_ascii=False)
        try:
            result = handler(**arguments)
            if isinstance(result, str):
                return result
            return json.dumps(result, ensure_ascii=False, indent=2)
        except Exception as e:
            return json.dumps(
                {"error": f"{type(e).__name__}: {e}"},
                ensure_ascii=False,
            )


def _safe_slug(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip()).strip("._-")
    return slug or "unnamed_job"


def build_default_registry(project_root: str | Path) -> ToolRegistry:
    """Register PaperPlotxyAgent's full Stage 1-4 reproduction & audit tools."""
    root = Path(project_root).resolve()
    registry = ToolRegistry()
    bridge = BackendSkillBridge(root)

    def _get_skill_guidance(stage: str = "source_discovery") -> dict:
        text = bridge.build_stage_prompt(stage=stage, include_skill_md=True)
        return {
            "skill_name": bridge.SKILL_NAME,
            "stage": stage,
            "available_stages": bridge.info()["stages"],
            "guidance_excerpt": text[:16000],
            "truncated": len(text) > 16000,
        }

    def _resolve_paper_metadata(query: str) -> dict:
        return resolve_paper_metadata(query)

    def _extract_paper_sources(
        pmcid: str = "",
        doi: str = "",
        url: str = "",
        figure_id: str = "",
    ) -> dict:
        return extract_paper_sources(pmcid=pmcid, doi=doi, url=url, figure_id=figure_id)

    def _search_github_repos(query: str, per_page: int = 5) -> dict:
        return search_github_repos(query=query, per_page=per_page)

    def _clone_github_repo(repo_url: str, job_id: str, overwrite: bool = False) -> dict:
        if not re.match(r"^https?://(github\.com|gitlab\.com|bitbucket\.org)/", repo_url.strip(), re.I):
            return {"clone_success": False, "error": f"Unsupported repository URL: {repo_url}"}
        safe_job = _safe_slug(job_id)
        target_dir = (root / "jobs" / safe_job / "repo").resolve()
        target_dir.parent.mkdir(parents=True, exist_ok=True)
        if target_dir.exists() and (target_dir / ".git").exists() and not overwrite:
            head = ""
            try:
                proc = subprocess.run(
                    ["git", "rev-parse", "HEAD"],
                    cwd=str(target_dir),
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if proc.returncode == 0:
                    head = proc.stdout.strip()
            except Exception:
                pass
            return {
                "repository_url": repo_url,
                "local_path": str(target_dir),
                "commit": head,
                "clone_success": True,
                "reused_existing": True,
            }

        if target_dir.exists() and overwrite:
            import shutil
            shutil.rmtree(target_dir)

        try:
            proc = subprocess.run(
                ["git", "clone", "--depth", "1", repo_url, str(target_dir)],
                capture_output=True,
                text=True,
                timeout=180,
            )
            if proc.returncode != 0:
                return {
                    "repository_url": repo_url,
                    "local_path": str(target_dir),
                    "clone_success": False,
                    "error": (proc.stderr or proc.stdout).strip()[:1000],
                }
            head_proc = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=str(target_dir),
                capture_output=True,
                text=True,
                timeout=15,
            )
            return {
                "repository_url": repo_url,
                "local_path": str(target_dir),
                "commit": head_proc.stdout.strip() if head_proc.returncode == 0 else "",
                "clone_success": True,
                "reused_existing": False,
            }
        except Exception as e:
            return {"repository_url": repo_url, "clone_success": False, "error": str(e)}

    def _list_jobs() -> dict:
        jm = JobManager(root)
        jobs = []
        if jm.jobs_dir.exists():
            for d in sorted(jm.jobs_dir.iterdir()):
                if not d.is_dir():
                    continue
                status = "unknown"
                state_file = d / "state.json"
                if state_file.exists():
                    try:
                        status = json.loads(state_file.read_text(encoding="utf-8")).get("status", "unknown")
                    except Exception:
                        pass
                jobs.append({"job_id": d.name, "status": status})
        return {"jobs_dir": str(jm.jobs_dir), "count": len(jobs), "jobs": jobs}

    def _scan_local_repo(repo_path: str, figure_hint: str = "") -> dict:
        p = Path(repo_path)
        if not p.is_absolute():
            p = (root / p).resolve()
        if not p.exists():
            return {"error": f"Repository path not found: {repo_path}"}
        scan = scan_repository(str(p))
        all_files = [f["path"] for f in scan.get("code_files", [])]
        hint_matches = []
        if figure_hint.strip():
            tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9]+", figure_hint) if len(t) >= 1]
            for rel in all_files:
                low = rel.lower()
                if any(tok in low for tok in tokens):
                    hint_matches.append(rel)
        return {
            "repo_path": str(p.resolve()),
            "code_file_count": len(all_files),
            "code_files_sample": all_files[:40],
            "figure_hint_file_matches": hint_matches[:25],
            "candidate_entry_scripts": scan.get("candidate_entry_scripts", [])[:20],
            "figure_term_matches": scan.get("figure_term_matches", [])[:25],
            "plot_export_matches": scan.get("plot_export_matches", [])[:20],
            "data_files_sample": [d["path"] for d in scan.get("data_files", [])[:25]],
        }

    def _read_local_file(file_path: str, start_line: int = 1, end_line: int = 180) -> dict:
        p = Path(file_path)
        if not p.is_absolute():
            p = (root / p).resolve()
        else:
            p = p.resolve()
        try:
            p.relative_to(root)
        except ValueError:
            return {"error": f"Access denied: path must stay inside project root ({root})"}
        if not p.is_file():
            return {"error": f"File not found: {p}"}
        start = max(1, int(start_line))
        end = min(start + 249, max(start, int(end_line)))
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        snippet = "\n".join(f"{i}: {line}" for i, line in enumerate(lines[start - 1 : end], start=start))
        return {
            "file_path": str(p),
            "total_lines": len(lines),
            "shown_lines": f"{start}-{min(end, len(lines))}",
            "content": snippet[:8000],
        }

    def _scaffold_backend_case(
        case_name: str,
        paper: str,
        doi: str,
        panel: str,
        plot_family: str,
        language: str = "R",
        delivery_profile: str = "evidence",
    ) -> dict:
        dest = (root / "jobs" / _safe_slug(case_name) / "package").resolve()
        args = [
            str(dest),
            "--paper", paper,
            "--doi", doi,
            "--panel", panel,
            "--plot-family", plot_family,
            "--language", language,
            "--delivery-profile", delivery_profile,
        ]
        res = bridge.run_new_case(args)
        return {
            "package_dir": str(dest),
            "passed": res["passed"],
            "returncode": res["returncode"],
            "stdout": res["stdout"][:2000],
            "stderr": res["stderr"][:2000],
        }

    def _audit_backend_package(package_dir: str) -> dict:
        res = bridge.run_audit_package(package_dir)
        return {
            "package_dir": str(Path(package_dir).resolve()),
            "passed": res["passed"],
            "returncode": res["returncode"],
            "stdout": res["stdout"][:4000],
            "stderr": res["stderr"][:2000],
        }

    registry.register(
        name="get_skill_guidance",
        description="Read the latest paper-figure-reproduction-backend Skill rules for a workflow stage.",
        parameters={
            "type": "object",
            "properties": {
                "stage": {
                    "type": "string",
                    "enum": [
                        "source_discovery",
                        "scientific_contract",
                        "reconstruction_r",
                        "reconstruction_python",
                        "visual_release",
                    ],
                    "description": "Workflow stage whose Skill instructions should be loaded.",
                }
            },
            "required": ["stage"],
        },
        handler=_get_skill_guidance,
    )

    registry.register(
        name="resolve_paper_metadata",
        description="Resolve a paper title or DOI via Europe PMC and Crossref to get exact title, authors, journal, year, DOI, PMID, and PMCID.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Full paper title or DOI (e.g., '10.1016/j.ccell.2021.09.010')."}
            },
            "required": ["query"],
        },
        handler=_resolve_paper_metadata,
    )

    registry.register(
        name="extract_paper_sources",
        description="Fetch Europe PMC full-text XML (or HTML fallback) to extract exact figure captions, GitHub/Zenodo code links, GEO/GSA data accessions, and Data/Code Availability sections.",
        parameters={
            "type": "object",
            "properties": {
                "pmcid": {"type": "string", "description": "PubMed Central ID (e.g., 'PMC8526459'), if known."},
                "doi": {"type": "string", "description": "Paper DOI, if known."},
                "url": {"type": "string", "description": "Direct article URL fallback, optional."},
                "figure_id": {"type": "string", "description": "Target figure/panel identifier (e.g., 'Figure 7A')."},
            },
        },
        handler=_extract_paper_sources,
    )

    registry.register(
        name="search_github_repos",
        description="Search public GitHub repositories by paper keywords, author surname, or tool name to locate official code repositories.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "GitHub search query."},
                "per_page": {"type": "integer", "description": "Number of repositories to return (1-10)."},
            },
            "required": ["query"],
        },
        handler=_search_github_repos,
    )

    registry.register(
        name="clone_github_repo",
        description="Shallow-clone a verified GitHub/GitLab repository into jobs/<job_id>/repo/ for code inspection.",
        parameters={
            "type": "object",
            "properties": {
                "repo_url": {"type": "string", "description": "Verified HTTPS repository URL."},
                "job_id": {"type": "string", "description": "Short job folder name under jobs/ (e.g., 'tnbc_cancer_cell_fig7a')."},
                "overwrite": {"type": "boolean", "description": "Whether to overwrite an existing cloned repo."},
            },
            "required": ["repo_url", "job_id"],
        },
        handler=_clone_github_repo,
    )

    registry.register(
        name="scan_local_repo",
        description="Scan a cloned local repository directory for code files, figure matches, entry scripts, and plot export calls.",
        parameters={
            "type": "object",
            "properties": {
                "repo_path": {"type": "string", "description": "Local path to the cloned repository."},
                "figure_hint": {"type": "string", "description": "Optional figure keyword (e.g., 'Fig7' or 'Figure 7A') to highlight matching filenames."},
            },
            "required": ["repo_path"],
        },
        handler=_scan_local_repo,
    )

    registry.register(
        name="read_local_file",
        description="Read a specific line range of a local code/README/data file inside the PaperPlotxyAgent workspace.",
        parameters={
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Path to the file inside the project workspace."},
                "start_line": {"type": "integer", "description": "1-based start line (default 1)."},
                "end_line": {"type": "integer", "description": "1-based end line (default 180, max 250 lines per read)."},
            },
            "required": ["file_path"],
        },
        handler=_read_local_file,
    )

    registry.register(
        name="scaffold_backend_case",
        description="Initialize a compliant PlotXY backend reproduction case directory under jobs/<case_name>/package using the latest Skill's scripts/new_case.py.",
        parameters={
            "type": "object",
            "properties": {
                "case_name": {"type": "string", "description": "Short folder slug under jobs/."},
                "paper": {"type": "string", "description": "Paper identity (e.g., 'Zhang et al., Cancer Cell 2021')."},
                "doi": {"type": "string", "description": "Paper DOI."},
                "panel": {"type": "string", "description": "Figure panel (e.g., 'Figure 7A')."},
                "plot_family": {"type": "string", "description": "Concise plot family slug (e.g., 'dotplot', 'heatmap', 'violin_box')."},
                "language": {"type": "string", "enum": ["R", "Python"], "description": "Backend implementation language."},
                "delivery_profile": {"type": "string", "enum": ["evidence", "compact"], "description": "Delivery profile."},
            },
            "required": ["case_name", "paper", "doi", "panel", "plot_family", "language"],
        },
        handler=_scaffold_backend_case,
    )

    registry.register(
        name="list_jobs",
        description="List existing PaperPlotxyAgent jobs and their statuses under jobs/.",
        parameters={"type": "object", "properties": {}},
        handler=_list_jobs,
    )

    registry.register(
        name="audit_backend_package",
        description="Run the latest Skill's scripts/audit_package.py on a PlotXY backend package directory.",
        parameters={
            "type": "object",
            "properties": {
                "package_dir": {"type": "string", "description": "Local path to the backend package directory."}
            },
            "required": ["package_dir"],
        },
        handler=_audit_backend_package,
    )

    return registry


class ReActToolAgent:
    """Iterative ReAct agent driven by OpenAI Function Calling (single-shot or multi-turn)."""

    def __init__(
        self,
        provider: OpenAIProvider | None = None,
        registry: ToolRegistry | None = None,
        project_root: str | Path | None = None,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        max_steps: int = 10,
    ):
        self.project_root = Path(project_root).resolve() if project_root else Path(__file__).resolve().parent.parent
        self.provider = provider or OpenAIProvider()
        self.registry = registry or build_default_registry(self.project_root)
        self.system_prompt = system_prompt
        self.max_steps = max_steps
        self.messages: list[dict] = [{"role": "system", "content": self.system_prompt}]
        self.trace: list[dict] = []

    def reset(self) -> None:
        self.messages = [{"role": "system", "content": self.system_prompt}]
        self.trace = []

    def chat_turn(self, user_message: str, verbose: bool = True) -> dict:
        """Append a user turn to the ongoing conversation and run the ReAct tool loop."""
        self.messages.append({"role": "user", "content": user_message})
        turn_trace: list[dict] = []

        for step in range(1, self.max_steps + 1):
            assistant_msg = self.provider.chat_with_tools(
                messages=self.messages,
                tools=self.registry.openai_tools(),
                tool_choice="auto",
            )
            self.messages.append(assistant_msg)

            tool_calls = assistant_msg.get("tool_calls") or []
            if not tool_calls:
                final_answer = assistant_msg.get("content") or ""
                if verbose:
                    print(f"\n[Step {step} | FINAL ANSWER]\n{final_answer}")
                self.trace.extend(turn_trace)
                return {
                    "status": "completed",
                    "steps_used": step,
                    "final_answer": final_answer,
                    "trace": turn_trace,
                }

            step_record = {"step": step, "calls": []}
            for tc in tool_calls:
                fn_name = tc["function"]["name"]
                raw_args = tc["function"].get("arguments") or "{}"
                try:
                    parsed_args = json.loads(raw_args)
                except json.JSONDecodeError:
                    parsed_args = {}

                if verbose:
                    print(f"[Step {step} | TOOL CALL] {fn_name}({json.dumps(parsed_args, ensure_ascii=False)})")

                observation = self.registry.execute(fn_name, parsed_args)
                if verbose:
                    preview = observation.replace("\n", " ")[:220]
                    print(f"[Step {step} | OBSERVATION] {preview}...")

                self.messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "name": fn_name,
                        "content": observation,
                    }
                )
                step_record["calls"].append(
                    {
                        "tool": fn_name,
                        "arguments": parsed_args,
                        "observation_preview": observation[:1000],
                    }
                )
            turn_trace.append(step_record)

        self.trace.extend(turn_trace)
        return {
            "status": "max_steps_reached",
            "steps_used": self.max_steps,
            "final_answer": "已达到单轮最大工具调用步数，请告诉我是否继续下一步。",
            "trace": turn_trace,
        }

    def run(self, user_goal: str, verbose: bool = True) -> dict:
        """One-shot stateless run (resets history first for backward compatibility)."""
        self.reset()
        return self.chat_turn(user_goal, verbose=verbose)
