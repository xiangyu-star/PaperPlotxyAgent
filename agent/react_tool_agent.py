"""ReAct Tool-Calling Agent for PaperPlotxyAgent (single-shot & multi-turn interactive chat).

核心架构（Thought -> Tool Call -> Observation -> Next Step）：
1. ToolRegistry：把本地 Python 函数注册成 OpenAI Function Calling 的 JSON Schema；
2. build_default_registry：内置 15 个科研复现与验收工具：
   - 论文解析、全文/图注抽取、预印本与 OA/Zenodo 检索、通用 URL 读取、本地 PDF 解析；
   - GitHub 检索、浅克隆、本地仓库扫描、工作区安全读文件；
   - Skill 规范加载、脚手架初始化、受限写文件（仅限 jobs/）、受限执行 R/Python、
     等尺寸视觉并排对比、静态规范审计与任务列表查询；
3. ReActToolAgent：支持单轮 `run()` 与多轮有状态对话 `chat_turn()`，并在到达步数上限时
   强制触发一次收尾总结（不再静默退出）。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from providers.openai_provider import OpenAIProvider
from skills_runtime.backend_skill_bridge import BackendSkillBridge
from tools.job_manager import JobManager
from tools.literature_resolver import (
    extract_paper_sources,
    fetch_url,
    resolve_paper_metadata,
    search_github_repos,
    search_preprint_and_oa,
)
from tools.repo_scanner import scan_repository


DEFAULT_SYSTEM_PROMPT = (
    "You are PaperPlotxyAgent, an autonomous scientific-figure reproduction ReAct agent.\n"
    "Rules:\n"
    "1. Reply in the same language as the user (Chinese if the user writes Chinese).\n"
    "2. ALWAYS use the registered tools to verify papers, captions, GitHub repositories, code files, "
    "Skill rules, jobs, and package audits instead of guessing from memory.\n"
    "3. NEVER fabricate DOIs, URLs, GitHub repositories, file paths, code mappings, or audit results. "
    "If a paper is paywalled or a link cannot be verified, state that honestly as BLOCKED/UNRESOLVED.\n"
    "4. NEVER waste steps scraping Google/Bing/DuckDuckGo HTML pages or publisher URLs that already returned 403. "
    "Use the scholarly tools cleanly in order:\n"
    "   a) `resolve_paper_metadata` (+ `get_skill_guidance(stage='source_discovery')` when needed) to lock DOI/PMCID/authors.\n"
    "   b) If PMCID exists, call `extract_paper_sources(pmcid=..., figure_id=...)`.\n"
    "   c) If `no_pmcid` or paywalled (403), call `search_preprint_and_oa(title=..., doi=...)` and targeted "
    "`search_github_repos` queries (using author surnames, DOI, or key acronyms), then use `fetch_url` on raw GitHub READMEs "
    "or GEO brief text (`https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE...&targ=self&form=text&view=brief`).\n"
    "   d) If a candidate official GitHub repository is verified to match the paper (check author names, title/DOI, or dataset match), "
    "clone it (`clone_github_repo`), scan it (`scan_local_repo`), and inspect the target figure script (`read_local_file`).\n"
    "   e) If the paper is paywalled with no open preprint and no verified official repo, STOP early and ask the user to place "
    "the legally downloaded PDF in `jobs/` so you can inspect it with `read_local_pdf`.\n"
    "5. Be disciplined with tool budget: do not repeat failed queries; once you have clear evidence or a hard blocker, "
    "summarize concisely with verified facts, unresolved gaps, and concrete next options."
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


def _find_rscript() -> str | None:
    found = shutil.which("Rscript")
    if found:
        return found
    for base in (Path(r"C:\Program Files\R"), Path(r"C:\Program Files (x86)\R")):
        if base.exists():
            matches = sorted(base.rglob("Rscript.exe"), reverse=True)
            if matches:
                return str(matches[0])
    return None


def build_default_registry(project_root: str | Path) -> ToolRegistry:
    """Register PaperPlotxyAgent's reproduction, execution, and audit tools."""
    root = Path(project_root).resolve()
    jobs_root = (root / "jobs").resolve()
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

    def _search_preprint_and_oa(title: str = "", doi: str = "") -> dict:
        return search_preprint_and_oa(title=title, doi=doi)

    def _fetch_url(url: str, max_chars: int = 8000) -> dict:
        return fetch_url(url=url, max_chars=max_chars)

    def _search_github_repos(query: str, per_page: int = 5) -> dict:
        return search_github_repos(query=query, per_page=per_page)

    def _clone_github_repo(repo_url: str, job_id: str, overwrite: bool = False) -> dict:
        if not re.match(r"^https?://(github\.com|gitlab\.com|bitbucket\.org)/", repo_url.strip(), re.I):
            return {"clone_success": False, "error": f"Unsupported repository URL: {repo_url}"}
        safe_job = _safe_slug(job_id)
        target_dir = (jobs_root / safe_job / "repo").resolve()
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
        if p.name == ".env" or (p.name.startswith(".env.") and p.name != ".env.example"):
            return {"error": "Access denied: reading .env files is forbidden."}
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

    def _read_local_pdf(
        file_path: str,
        start_page: int = 1,
        end_page: int = 6,
        search_query: str = "",
    ) -> dict:
        try:
            import pypdf
        except ImportError:
            return {"error": "pypdf is not installed. Run `pip install pypdf`."}

        p = Path(file_path)
        if not p.is_absolute():
            p = (root / p).resolve()
        else:
            p = p.resolve()

        allowed_roots = [root, root.parent / "08_papers"]
        if not any(
            (p == ar or ar in p.parents) for ar in allowed_roots if ar.exists()
        ):
            return {"error": f"Access denied: PDF must be inside {root} or {root.parent / '08_papers'}"}
        if not p.is_file() or p.suffix.lower() != ".pdf":
            return {"error": f"PDF file not found: {p}"}

        reader = pypdf.PdfReader(str(p))
        total_pages = len(reader.pages)

        if search_query.strip():
            q = search_query.strip().lower()
            hits = []
            for idx, page in enumerate(reader.pages, start=1):
                txt = page.extract_text() or ""
                pos = txt.lower().find(q)
                if pos != -1:
                    s = max(0, pos - 300)
                    e = min(len(txt), pos + 900)
                    hits.append({"page": idx, "excerpt": txt[s:e]})
                if len(hits) >= 8:
                    break
            return {
                "file_path": str(p),
                "total_pages": total_pages,
                "search_query": search_query,
                "hit_count": len(hits),
                "hits": hits,
            }

        sp = max(1, int(start_page))
        ep = min(total_pages, sp + 7, max(sp, int(end_page)))
        pages_out = []
        for idx in range(sp, ep + 1):
            txt = (reader.pages[idx - 1].extract_text() or "").strip()
            pages_out.append({"page": idx, "text": txt[:2500]})
        return {
            "file_path": str(p),
            "total_pages": total_pages,
            "shown_pages": f"{sp}-{ep}",
            "pages": pages_out,
        }

    def _write_job_file(rel_path: str, content: str) -> dict:
        """Safely create or overwrite a text file strictly inside jobs/."""
        cleaned = rel_path.strip().lstrip("/\\")
        if cleaned.lower().startswith("jobs/") or cleaned.lower().startswith("jobs\\"):
            cleaned = cleaned[5:]
        target = (jobs_root / cleaned).resolve()
        try:
            target.relative_to(jobs_root)
        except ValueError:
            return {"ok": False, "error": f"Access denied: write_job_file may only write inside {jobs_root}"}
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {"ok": True, "file_path": str(target), "bytes_written": target.stat().st_size}

    def _download_to_job(url: str, rel_path: str) -> dict:
        """Download a public file (Source Data xlsx/tsv/csv, reference figure png, etc.) strictly into jobs/ and record SHA-256."""
        import hashlib
        import requests

        target_url = url.strip()
        if not target_url.startswith(("http://", "https://")):
            return {"ok": False, "error": f"Invalid URL: {url}"}
        cleaned = rel_path.strip().lstrip("/\\")
        if cleaned.lower().startswith("jobs/") or cleaned.lower().startswith("jobs\\"):
            cleaned = cleaned[5:]
        target = (jobs_root / cleaned).resolve()
        try:
            target.relative_to(jobs_root)
        except ValueError:
            return {"ok": False, "error": f"Access denied: download_to_job may only write inside {jobs_root}"}
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            resp = requests.get(
                target_url,
                headers={"User-Agent": "PaperPlotxyAgent/1.1", "Accept": "*/*"},
                timeout=60,
                stream=True,
            )
            if resp.status_code != 200:
                return {"ok": False, "http_status": resp.status_code, "url": resp.url}
            h = hashlib.sha256()
            size = 0
            with open(target, "wb") as f:
                for chunk in resp.iter_content(chunk_size=65536):
                    if chunk:
                        f.write(chunk)
                        h.update(chunk)
                        size += len(chunk)
                        if size > 150 * 1024 * 1024:
                            return {"ok": False, "error": "File exceeded 150 MB safety limit"}
            return {
                "ok": True,
                "url": resp.url,
                "file_path": str(target),
                "size_bytes": size,
                "sha256": h.hexdigest(),
                "content_type": resp.headers.get("Content-Type", ""),
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _run_job_script(
        script_path: str,
        language: str = "python",
        args: list[str] | None = None,
        workdir: str = "",
        timeout_seconds: int = 120,
    ) -> dict:
        """Execute a Python or R script strictly inside jobs/ with timeout guardrails."""
        sp = Path(script_path)
        if not sp.is_absolute():
            sp = (root / sp).resolve()
        else:
            sp = sp.resolve()
        try:
            sp.relative_to(jobs_root)
        except ValueError:
            return {"ok": False, "error": f"Access denied: script must reside inside {jobs_root}"}
        if not sp.is_file():
            return {"ok": False, "error": f"Script not found: {sp}"}

        wd = Path(workdir).resolve() if workdir.strip() else sp.parent
        try:
            wd.relative_to(jobs_root)
        except ValueError:
            wd = sp.parent

        lang = language.strip().lower()
        if lang == "r":
            rscript = _find_rscript()
            if not rscript:
                return {"ok": False, "error": "Rscript executable not found on PATH or standard R folders."}
            cmd = [rscript, str(sp), *(args or [])]
        elif lang == "python":
            cmd = [sys.executable, str(sp), *(args or [])]
        else:
            return {"ok": False, "error": f"Unsupported language: {language}"}

        try:
            proc = subprocess.run(
                cmd,
                cwd=str(wd),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=min(max(int(timeout_seconds), 5), 300),
            )
            return {
                "ok": proc.returncode == 0,
                "exit_code": proc.returncode,
                "command": cmd,
                "workdir": str(wd),
                "stdout": proc.stdout[:4000],
                "stderr": proc.stderr[:4000],
            }
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"Execution timed out after {timeout_seconds}s"}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _scaffold_backend_case(
        case_name: str,
        paper: str,
        doi: str,
        panel: str,
        plot_family: str,
        language: str = "R",
        delivery_profile: str = "evidence",
    ) -> dict:
        dest = (jobs_root / _safe_slug(case_name) / "package").resolve()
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

    def _visual_compare_figures(generated_image: str, reference_image: str, output_dir: str) -> dict:
        out_p = Path(output_dir)
        if not out_p.is_absolute():
            out_p = (jobs_root / out_p).resolve()
        res = bridge.run_visual_compare([generated_image, reference_image, str(out_p)])
        return {
            "passed": res["passed"],
            "returncode": res["returncode"],
            "stdout": res["stdout"][:2000],
            "stderr": res["stderr"][:1500],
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
                "query": {"type": "string", "description": "Full paper title or DOI."}
            },
            "required": ["query"],
        },
        handler=_resolve_paper_metadata,
    )

    registry.register(
        name="extract_paper_sources",
        description="Fetch Europe PMC full-text XML (when PMCID exists) or an article URL to extract figure captions, GitHub/Zenodo links, and GEO/GSA accessions.",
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
        name="search_preprint_and_oa",
        description="Query OpenAlex OA locations, Europe PMC preprints (bioRxiv/medRxiv), Zenodo deposits, and Crossref author/update info in one call. Use when a paper has no PMCID or publisher returns 403.",
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Paper title."},
                "doi": {"type": "string", "description": "Paper DOI."},
            },
        },
        handler=_search_preprint_and_oa,
    )

    registry.register(
        name="fetch_url",
        description="Fetch a public JSON, XML, Markdown, plain-text, or HTML URL cleanly (with Accept: */*), e.g., raw GitHub README, OpenAlex/Zenodo JSON, or GEO brief text.",
        parameters={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "HTTPS URL to fetch."},
                "max_chars": {"type": "integer", "description": "Max characters to return (default 8000, max 12000)."},
            },
            "required": ["url"],
        },
        handler=_fetch_url,
    )

    registry.register(
        name="search_github_repos",
        description="Search public GitHub repositories by paper keywords, author surname, DOI, or dataset accession to locate official code repositories.",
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
                "job_id": {"type": "string", "description": "Short job folder name under jobs/."},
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
        name="read_local_pdf",
        description="Read pages or search keywords inside a locally downloaded paper PDF (under jobs/ or 08_papers/) to extract figure captions, STAR Methods, and Key Resources.",
        parameters={
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Path to local PDF file."},
                "start_page": {"type": "integer", "description": "1-based start page (ignored when search_query is set)."},
                "end_page": {"type": "integer", "description": "1-based end page (max 8 pages per read)."},
                "search_query": {"type": "string", "description": "Optional keyword to search across all pages (e.g., 'Figure 7', 'github', 'GSE', 'STAR Methods')."},
            },
            "required": ["file_path"],
        },
        handler=_read_local_pdf,
    )

    registry.register(
        name="write_job_file",
        description="Safely write or update a script/config/note file strictly inside jobs/ (cannot modify framework source files).",
        parameters={
            "type": "object",
            "properties": {
                "rel_path": {"type": "string", "description": "Path relative to jobs/ (e.g., 'tnbc_fig7a/package/plot.R')."},
                "content": {"type": "string", "description": "Full UTF-8 file content."},
            },
            "required": ["rel_path", "content"],
        },
        handler=_write_job_file,
    )

    registry.register(
        name="download_to_job",
        description="Download a public file (e.g., Nature Source Data .xlsx/.csv/.tsv or reference figure .png/.webp) strictly into jobs/ and return its local path, size, and SHA-256.",
        parameters={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Verified HTTPS download URL."},
                "rel_path": {"type": "string", "description": "Destination path relative to jobs/ (e.g., 'case1/source_data.xlsx')."},
            },
            "required": ["url", "rel_path"],
        },
        handler=_download_to_job,
    )

    registry.register(
        name="run_job_script",
        description="Run a Python or R script strictly inside jobs/ with timeout guardrails and capture exit code, stdout, and stderr.",
        parameters={
            "type": "object",
            "properties": {
                "script_path": {"type": "string", "description": "Path to script inside jobs/."},
                "language": {"type": "string", "enum": ["python", "r"], "description": "Runtime language."},
                "args": {"type": "array", "items": {"type": "string"}, "description": "Optional CLI arguments."},
                "workdir": {"type": "string", "description": "Optional working directory inside jobs/."},
                "timeout_seconds": {"type": "integer", "description": "Timeout in seconds (5-300, default 120)."},
            },
            "required": ["script_path", "language"],
        },
        handler=_run_job_script,
    )

    registry.register(
        name="scaffold_backend_case",
        description="Initialize a compliant PlotXY backend reproduction case directory under jobs/<case_name>/package using the latest Skill's scripts/new_case.py.",
        parameters={
            "type": "object",
            "properties": {
                "case_name": {"type": "string", "description": "Short folder slug under jobs/."},
                "paper": {"type": "string", "description": "Paper identity (e.g., 'Liu et al., Cancer Cell 2025')."},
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

    registry.register(
        name="visual_compare_figures",
        description="Generate equal-size side-by-side and pixel-difference diagnostic artifacts using the Skill's scripts/visual_compare.py.",
        parameters={
            "type": "object",
            "properties": {
                "generated_image": {"type": "string", "description": "Path to generated figure image."},
                "reference_image": {"type": "string", "description": "Path to reference paper figure image."},
                "output_dir": {"type": "string", "description": "Directory (under jobs/) to store side-by-side comparison outputs."},
            },
            "required": ["generated_image", "reference_image", "output_dir"],
        },
        handler=_visual_compare_figures,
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

        # Force one final no-tool summary turn when max_steps is reached (no silent exit!)
        self.messages.append(
            {
                "role": "user",
                "content": (
                    "本轮工具调用已达到步数上限。请不再调用任何工具，直接基于上方已获取的真实工具结果输出简洁、结构化的阶段汇报："
                    "1) 已核实的论文元数据、仓库或数据线索；2) 当前未解决的阻塞项；3) 建议用户下一步做什么。"
                ),
            }
        )
        summary_msg = self.provider.chat_with_tools(
            messages=self.messages,
            tools=None,
            tool_choice="none",
        )
        self.messages.append(summary_msg)
        final_summary = summary_msg.get("content") or "已达到单轮最大工具调用步数，请确认下一步。"
        if verbose:
            print(f"\n[Step {self.max_steps + 1} | FINAL SUMMARY (max_steps reached)]\n{final_summary}")

        self.trace.extend(turn_trace)
        return {
            "status": "max_steps_reached",
            "steps_used": self.max_steps,
            "final_answer": final_summary,
            "trace": turn_trace,
        }

    def run(self, user_goal: str, verbose: bool = True) -> dict:
        """One-shot stateless run (resets history first for backward compatibility)."""
        self.reset()
        return self.chat_turn(user_goal, verbose=verbose)
