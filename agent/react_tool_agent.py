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
from tools.notebook_report_renderer import (
    detect_locale,
    ensure_rmd_has_omicsforge_theme,
    render_ipynb_to_omicsforge_html,
)
from tools.repo_scanner import scan_repository


DEFAULT_SYSTEM_PROMPT = (
    "You are PaperPlotxyAgent, an autonomous scientific-figure reproduction ReAct agent.\n"
    "Rules:\n"
    "1. Reply in the same language as the user (Chinese if the user writes Chinese).\n"
    "2. ALWAYS use the registered tools to verify papers, captions, GitHub repositories, code files, "
    "Skill rules, jobs, and package audits instead of guessing from memory.\n"
    "3. NEVER fabricate DOIs, URLs, GitHub repositories, file paths, code mappings, or audit results. "
    "If a paper is paywalled or required figure data is missing, stop early as BLOCKED and present concrete options.\n"
    "4. Workspace hygiene (STRICT):\n"
    "   - Put ALL temporary probing/calibration scripts, cloned repos, raw sources, and visual_audit outputs under "
    "`jobs/<case>/_work/`.\n"
    "   - Keep `jobs/<case>/package/` strictly clean for end-user delivery (default delivery_profile='compact': "
    "no docs/, no source_manifest.json, no __pycache__, no stray debug files).\n"
    "   - Put validated final ZIP archives under `jobs/<case>/release/`.\n"
    "5. Inner-package naming, parameter richness & HTML manual rules (STRICT, aligned with PlotXY GSEA reference):\n"
    "   - Outer ZIP/folder uses canonical `<plot-family>_<year>_<journal>_Fig<panel>_<language>.zip`.\n"
    "   - Inner filenames MUST be unified: `example_input/default_params.json` (NOT `default_config.json`), "
    "`example_input/highlight_genes.txt` (when genes/items are highlighted), `figure_ref/original_figure.<ext>` (NOT `reference_fig*.png`), "
    "and dot-prefixed outputs `example_output/preview.png`, `example_output/preview.pdf`, `example_output/preview.<role>.tsv` (NOT `preview_*`).\n"
    "   - Parameter richness: NEVER deliver a tiny parameter stub! Expose 80-100 meaningful, genuinely wired PlotXY parameters "
    "organized into >=5 semantic groups (path/file I/O, input columns & validation, stats/thresholds & selection, "
    "scatter/guide layer, labels/leaders & legend, ES/rug tracks, axes/layout/fonts/export) in `main.py`/`main.R`, "
    "`plot.py`/`plot.R`, `example_input/default_params.json`, and `backend_contract.json` "
    "(including `group`, `type`, `default`, `allowed`/`range`, `ui_control`, `meaning`).\n"
    "   - Python packages (`main.py` / `plot.py`) MUST author bilingual Jupyter Notebooks (`*_cn.ipynb` and `*_en.ipynb`), "
    "NEVER `.Rmd`. R packages (`main.R` / `plot.R`) author bilingual `*_cn.Rmd` and `*_en.Rmd`.\n"
    "   - Bilingual HTML manuals MUST mirror the PlotXY GSEA reference blueprint EXACTLY:\n"
    "     * NO loose tables or custom `hero-callout` above Section 1.\n"
    "     * Section 1 MUST contain `<div class=\"hero-note\">` and a 4-card `<div class=\"summary-grid\">`.\n"
    "     * Use the exact CN/EN H1 section titles (`1 这个 Notebook 的目的` / `2 图形任务概述` / `3 目录结构` / `4 核心输入文件` / "
    "`5 选择状态文件` / `6 main.py 参数区` / `7 plot.py 命令行接口契约` / `8 输出文件解释` / `9 图形预览` / `10 中间结果表` / "
    "`11 运行方式` / `12 依赖与环境` / `13 随机性和字体` / `14 后续整理和调用说明` / `15 最小自查清单`) with nested H2 subsections (`##`) "
    "for Input, Parameters (4 groups), CLI Contract, Figure Preview (Generated + Original), and Intermediate Tables.\n"
    "     * Wrap BOTH generated preview and published reference crop inside `<div class=\"figure-preview-panel\">` cards.\n"
    "     * Directory trees in Section 3 MUST use Unicode box-drawing (`├──`, `└──`, `│   `) inside ```` ```text ```` (matching GSEA_cn.html light panel), NEVER ASCII `|--` / `` `-- ``.\n"
    "     * Reproduced figures MUST NOT draw publication subfigure letters (`a`/`b`/`c`/`d`) by default (`panel_tag` defaults to `\"\"`).\n"
    "     * Visual line-weight hygiene: keep axis spines, tick marks, and subplot/track borders uniform and crisp (e.g., 0.6–0.8 pt consistently across all panels); NEVER leave overly thick black bars on secondary tracks or mismatched spine widths.\n"
    "   - Always render offline HTML via `render_bilingual_reports` and enforce 0 ERROR via `audit_backend_package`.\n"
    "6. NEVER waste steps scraping Google/Bing/DuckDuckGo HTML pages or publisher URLs that already returned 403. "
    "Use the scholarly tools cleanly in order:\n"
    "   a) `resolve_paper_metadata` (+ `get_skill_guidance(stage='source_discovery')`) to lock DOI/PMCID/authors.\n"
    "   b) If PMCID exists, call `extract_paper_sources`; if Nature/Springer article, fetch the figure page and extract "
    "Source Data & reference image links (`download_to_job` into `jobs/<case>/_work/`).\n"
    "   c) If `no_pmcid` or 403, call `search_preprint_and_oa` and targeted `search_github_repos`, then `fetch_url`.\n"
    "   d) If a verified official repo exists, clone into `jobs/<case>/_work/repo/`, scan, and inspect target scripts.\n"
    "   e) When building the package, use `scaffold_backend_case` (default `compact`), render CN/EN HTML with "
    "`render_bilingual_reports`, verify 0 ERROR with `audit_backend_package`, and package with `build_release_zip`.\n"
    "7. Be disciplined with tool budget: do not repeat failed queries; once you have clear evidence or a hard blocker, "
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


def _derive_canonical_package_name(pkg: Path, fallback: str) -> str:
    """Build <plot-family>_<year>_<journal>_Fig<panel>_<language> from backend_contract.json."""
    contract_path = pkg / "backend_contract.json"
    if not contract_path.is_file():
        return _safe_slug(fallback)
    try:
        contract = json.loads(contract_path.read_text(encoding="utf-8"))
        ident = contract.get("package_identity") or {}
        plot_family = _safe_slug(str(ident.get("plot_family") or ""))
        language = _safe_slug(str(ident.get("language") or ""))
        paper_str = str(ident.get("paper") or "")
        panel_raw = str(ident.get("figure_panel") or "")

        year_m = re.search(r"\b(19|20)\d{2}\b", paper_str)
        year = year_m.group(0) if year_m else ""

        journal = ""
        for j_pat, j_name in (
            (r"Nature\s+Communications", "NatCommun"),
            (r"Nature\s+Immunology", "NatImmunol"),
            (r"Nature\s+Medicine", "NatMed"),
            (r"Nature\s+Biotechnology", "NatBiotechnol"),
            (r"Nature\s+Genetics", "NatGenet"),
            (r"Nature\s+Methods", "NatMethods"),
            (r"Cancer\s+Cell", "CancerCell"),
            (r"Cell", "Cell"),
            (r"Science", "Science"),
            (r"Nature", "Nature"),
        ):
            if re.search(rf"\b{j_pat}\b", paper_str, re.I):
                journal = j_name
                break

        panel_clean = re.sub(r"(?i)^\s*(?:extended\s+data\s+)?fig(?:ure)?\.?\s*", "", panel_raw).strip()
        is_ed = bool(re.search(r"(?i)extended\s+data", panel_raw))
        panel_tok = f"EDFig{_safe_slug(panel_clean)}" if is_ed and panel_clean else (f"Fig{_safe_slug(panel_clean)}" if panel_clean else "")

        parts = [p for p in (plot_family, year, journal, panel_tok, language) if p]
        if len(parts) >= 4:
            return "_".join(parts)
    except Exception:
        pass
    return _safe_slug(fallback)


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


def _find_pandoc_dir() -> str | None:
    found = shutil.which("pandoc")
    if found:
        return str(Path(found).parent)
    candidates = [
        Path(r"C:\Program Files\RStudio\resources\app\bin\quarto\bin\tools\pandoc.exe"),
        Path(r"C:\Program Files\RStudio\bin\quarto\bin\tools\pandoc.exe"),
        Path(r"C:\Program Files\Quarto\bin\tools\pandoc.exe"),
        Path.home() / "AppData" / "Local" / "Pandoc" / "pandoc.exe",
    ]
    for cand in candidates:
        if cand.is_file():
            return str(cand.parent)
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
        target_dir = (jobs_root / safe_job / "_work" / "repo").resolve()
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

        import os

        lang = language.strip().lower()
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if lang == "r":
            rscript = _find_rscript()
            if not rscript:
                return {"ok": False, "error": "Rscript executable not found on PATH or standard R folders."}
            pandoc_dir = _find_pandoc_dir()
            if pandoc_dir:
                env["RSTUDIO_PANDOC"] = pandoc_dir
            cmd = [rscript, str(sp), *(args or [])]
        elif lang == "python":
            cmd = [sys.executable, "-B", str(sp), *(args or [])]
        else:
            return {"ok": False, "error": f"Unsupported language: {language}"}

        try:
            proc = subprocess.run(
                cmd,
                cwd=str(wd),
                env=env,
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
        delivery_profile: str = "compact",
        reference_package: str = "",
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
        if reference_package.strip():
            args.extend(["--reference-package", reference_package.strip()])
        res = bridge.run_new_case(args)
        return {
            "package_dir": str(dest),
            "delivery_profile": delivery_profile,
            "passed": res["passed"],
            "returncode": res["returncode"],
            "stdout": res["stdout"][:2000],
            "stderr": res["stderr"][:2000],
        }

    def _audit_backend_package(package_dir: str) -> dict:
        pkg = Path(package_dir)
        if not pkg.is_absolute():
            pkg = (root / pkg).resolve()
        res = bridge.run_audit_package(pkg)
        return {
            "package_dir": str(pkg.resolve()),
            "passed": res["passed"],
            "returncode": res["returncode"],
            "stdout": res["stdout"][:4000],
            "stderr": res["stderr"][:2000],
        }

    def _delete_job_file(rel_path: str) -> dict:
        """Safely delete a single file strictly inside jobs/ (never directories or framework files)."""
        target = (jobs_root / rel_path).resolve()
        try:
            target.relative_to(jobs_root)
        except ValueError:
            return {"ok": False, "error": f"Access denied: deletes are restricted strictly to {jobs_root}"}
        if not target.exists():
            return {"ok": True, "deleted": False, "path": str(target), "note": "File already absent."}
        if not target.is_file():
            return {"ok": False, "error": f"Refused: target is not a regular file: {target}"}
        target.unlink()
        return {"ok": True, "deleted": True, "path": str(target)}

    def _render_bilingual_reports(package_dir: str) -> dict:
        """Render bilingual manuals into offline OmicsForge-themed HTML.

        - Python packages (`main.py`/`plot.py`): execute & render `*_cn.ipynb` and `*_en.ipynb`
          with verbatim OmicsForge reading theme from the Skill's protected templates.
        - R packages (`main.R`/`plot.R`): ensure `*_cn.Rmd`/`*_en.Rmd` contain the verbatim
          OmicsForge reading theme block, then render via `Rscript` + `pandoc`.
        """
        import os

        pkg = Path(package_dir)
        if not pkg.is_absolute():
            pkg = (root / pkg).resolve()
        else:
            pkg = pkg.resolve()
        try:
            pkg.relative_to(jobs_root)
        except ValueError:
            return {"ok": False, "error": f"Access denied: package_dir must reside inside {jobs_root}"}
        if not pkg.is_dir():
            return {"ok": False, "error": f"Package directory not found: {pkg}"}

        is_python = (pkg / "main.py").is_file() or (pkg / "plot.py").is_file()
        ipynbs = sorted(list(pkg.glob("*_cn.ipynb")) + list(pkg.glob("*_en.ipynb")))
        rmds = sorted(list(pkg.glob("*_cn.Rmd")) + list(pkg.glob("*_en.Rmd")))

        if is_python:
            if not ipynbs:
                return {
                    "ok": False,
                    "error": (
                        f"Python package {pkg} requires *_cn.ipynb and *_en.ipynb (not .Rmd). "
                        "Author bilingual Jupyter notebooks first, then call render_bilingual_reports."
                    ),
                }
            rendered = []
            all_ok = True
            for nb in ipynbs:
                out_html = nb.with_suffix(".html")
                try:
                    res = render_ipynb_to_omicsforge_html(
                        ipynb_path=nb,
                        html_path=out_html,
                        skill_dir=bridge.skill_dir,
                        locale=detect_locale(nb),
                        execute=True,
                        timeout_seconds=180,
                    )
                    if not res.get("ok"):
                        all_ok = False
                    rendered.append(res)
                except Exception as e:
                    all_ok = False
                    rendered.append({"ipynb": nb.name, "ok": False, "error": f"{type(e).__name__}: {e}"})
            return {
                "ok": all_ok,
                "mode": "python_ipynb_omicsforge",
                "package_dir": str(pkg),
                "reports": rendered,
            }

        # R package mode (*.Rmd -> *.html via Rscript + pandoc, preserving OmicsForge theme)
        rscript = _find_rscript()
        pandoc_dir = _find_pandoc_dir()
        if not rscript:
            return {"ok": False, "error": "Rscript not found on this machine."}
        if not pandoc_dir:
            return {"ok": False, "error": "pandoc not found (checked PATH, RStudio, Quarto)."}
        if not rmds:
            return {"ok": False, "error": f"No *_cn.Rmd or *_en.Rmd found in {pkg}"}

        env = os.environ.copy()
        env["RSTUDIO_PANDOC"] = pandoc_dir
        env["PYTHONDONTWRITEBYTECODE"] = "1"

        rendered = []
        all_ok = True
        for rmd in rmds:
            theme_injected = ensure_rmd_has_omicsforge_theme(rmd, bridge.skill_dir, detect_locale(rmd))
            out_html = rmd.with_suffix(".html")
            expr = f"rmarkdown::render('{rmd.name}', output_file='{out_html.name}', quiet=TRUE)"
            try:
                proc = subprocess.run(
                    [rscript, "-e", expr],
                    cwd=str(pkg),
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=180,
                )
                has_theme = (
                    out_html.is_file()
                    and "omicsforge-report-reading-theme" in out_html.read_text(encoding="utf-8", errors="replace")
                )
                ok = proc.returncode == 0 and out_html.is_file() and out_html.stat().st_size > 1000 and has_theme
                if not ok:
                    all_ok = False
                rendered.append(
                    {
                        "rmd": rmd.name,
                        "html": str(out_html),
                        "ok": ok,
                        "omicsforge_theme": has_theme,
                        "theme_injected_before_knit": theme_injected,
                        "size_bytes": out_html.stat().st_size if out_html.is_file() else 0,
                        "stderr": proc.stderr[:1200],
                    }
                )
            except Exception as e:
                all_ok = False
                rendered.append({"rmd": rmd.name, "ok": False, "error": str(e)})

        return {
            "ok": all_ok,
            "mode": "r_rmd_omicsforge",
            "package_dir": str(pkg),
            "pandoc_dir": pandoc_dir,
            "reports": rendered,
        }

    def _build_release_zip(package_dir: str, zip_name: str = "") -> dict:
        """Clean __pycache__, enforce 0-ERROR audit_package.py gate, and build release ZIP + SHA-256."""
        import hashlib
        import zipfile

        pkg = Path(package_dir)
        if not pkg.is_absolute():
            pkg = (root / pkg).resolve()
        else:
            pkg = pkg.resolve()
        try:
            pkg.relative_to(jobs_root)
        except ValueError:
            return {"ok": False, "error": f"Access denied: package_dir must reside inside {jobs_root}"}
        if not pkg.is_dir():
            return {"ok": False, "error": f"Package directory not found: {pkg}"}

        # Clean stray Python bytecode caches inside package before audit
        for cache_dir in list(pkg.rglob("__pycache__")):
            if cache_dir.is_dir():
                shutil.rmtree(cache_dir, ignore_errors=True)
        for pyc in list(pkg.rglob("*.pyc")):
            pyc.unlink(missing_ok=True)

        audit = bridge.run_audit_package(pkg)
        if not audit["passed"]:
            return {
                "ok": False,
                "error": "Release blocked: audit_package.py did not pass (0 ERROR required).",
                "audit_stdout": audit["stdout"][:3000],
                "audit_stderr": audit["stderr"][:1000],
            }

        case_dir = pkg.parent
        release_dir = (case_dir / "release").resolve()
        release_dir.mkdir(parents=True, exist_ok=True)
        stem = _safe_slug(zip_name) if zip_name.strip() else _derive_canonical_package_name(pkg, f"{case_dir.name}_package")
        if stem.endswith(".zip"):
            stem = stem[:-4]
        zip_path = release_dir / f"{stem}.zip"
        root_folder = stem

        file_count = 0
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in sorted(pkg.rglob("*")):
                if item.is_file():
                    rel = item.relative_to(pkg).as_posix()
                    zf.write(item, arcname=f"{root_folder}/{rel}")
                    file_count += 1

        sha256 = hashlib.sha256(zip_path.read_bytes()).hexdigest()
        sha_path = release_dir / f"{stem}.zip.sha256"
        sha_path.write_text(f"{sha256}  {zip_path.name}\n", encoding="utf-8")
        return {
            "ok": True,
            "zip_path": str(zip_path),
            "sha256": sha256,
            "sha256_file": str(sha_path),
            "size_bytes": zip_path.stat().st_size,
            "file_count": file_count,
            "audit_passed": True,
        }

    def _visual_compare_figures(generated_image: str, reference_image: str, output_dir: str) -> dict:
        out_p = Path(output_dir)
        if not out_p.is_absolute():
            parts = out_p.parts
            if parts and parts[0].lower() == "jobs":
                out_p = (root / out_p).resolve()
            else:
                out_p = (jobs_root / out_p).resolve()
        else:
            out_p = out_p.resolve()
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
        description="Safely write or update a script/config/note/ipynb file strictly inside jobs/ (cannot modify framework source files).",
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
        name="delete_job_file",
        description="Safely delete a single obsolete file strictly inside jobs/ (e.g., removing stray .Rmd files from a Python package).",
        parameters={
            "type": "object",
            "properties": {
                "rel_path": {"type": "string", "description": "Path relative to jobs/ (e.g., 'nature2026_3d_fig4d/package/rank_scatter_gsea_cn.Rmd')."},
            },
            "required": ["rel_path"],
        },
        handler=_delete_job_file,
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
        description="Initialize a compliant PlotXY backend reproduction case directory under jobs/<case_name>/package using the latest Skill's scripts/new_case.py (defaults to compact delivery profile).",
        parameters={
            "type": "object",
            "properties": {
                "case_name": {"type": "string", "description": "Short folder slug under jobs/."},
                "paper": {"type": "string", "description": "Paper identity (e.g., 'Neiswender et al., Nature 2026')."},
                "doi": {"type": "string", "description": "Paper DOI."},
                "panel": {"type": "string", "description": "Figure panel (e.g., 'Figure 4d')."},
                "plot_family": {"type": "string", "description": "Concise plot family slug (e.g., 'rank_scatter_gsea')."},
                "language": {"type": "string", "enum": ["R", "Python"], "description": "Backend implementation language."},
                "delivery_profile": {"type": "string", "enum": ["compact", "evidence"], "description": "Delivery profile (default 'compact')."},
                "reference_package": {"type": "string", "description": "Optional path to a reference PlotXY package directory for manual/CSS alignment."},
            },
            "required": ["case_name", "paper", "doi", "panel", "plot_family", "language"],
        },
        handler=_scaffold_backend_case,
    )

    registry.register(
        name="render_bilingual_reports",
        description=(
            "Render bilingual manuals inside jobs/<case>/package into self-contained offline HTML with the latest "
            "OmicsForge reading theme (`omicsforge-report-reading-theme`). For Python packages (`main.py`/`plot.py`), "
            "executes and renders `*_cn.ipynb` and `*_en.ipynb`; for R packages (`main.R`/`plot.R`), ensures the "
            "OmicsForge theme is present in `*_cn.Rmd`/`*_en.Rmd` and renders via Rscript + pandoc."
        ),
        parameters={
            "type": "object",
            "properties": {
                "package_dir": {"type": "string", "description": "Path to package directory inside jobs/."}
            },
            "required": ["package_dir"],
        },
        handler=_render_bilingual_reports,
    )

    registry.register(
        name="build_release_zip",
        description="Clean __pycache__, enforce 0-ERROR audit_package.py gate, and build a validated release ZIP + SHA-256 under jobs/<case>/release/.",
        parameters={
            "type": "object",
            "properties": {
                "package_dir": {"type": "string", "description": "Path to validated package directory inside jobs/."},
                "zip_name": {"type": "string", "description": "Optional output ZIP stem name (without .zip)."},
            },
            "required": ["package_dir"],
        },
        handler=_build_release_zip,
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
        max_steps: int = 24,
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
                    print(f"\n[Step {step} | FINAL ANSWER]\n{final_answer}", flush=True)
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
                    print(f"[Step {step} | TOOL CALL] {fn_name}({json.dumps(parsed_args, ensure_ascii=False)})", flush=True)

                observation = self.registry.execute(fn_name, parsed_args)
                if verbose:
                    preview = observation.replace("\n", " ")[:220]
                    print(f"[Step {step} | OBSERVATION] {preview}...", flush=True)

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
            print(f"\n[Step {self.max_steps + 1} | FINAL SUMMARY (max_steps reached)]\n{final_summary}", flush=True)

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

    def run_staged_reproduction(
        self,
        paper_query: str,
        figure_id: str,
        case_name: str,
        delivery_profile: str = "compact",
        reference_package: str = "",
        verbose: bool = True,
    ) -> dict:
        """Run a 4-stage auto-handoff pipeline with isolated context per stage and fast-stop on BLOCKED."""
        slug = _safe_slug(case_name)
        work_dir = (self.project_root / "jobs" / slug / "_work").resolve()
        work_dir.mkdir(parents=True, exist_ok=True)
        handoff_path = work_dir / "stage_handoff.json"
        stages_summary: dict[str, dict] = {}

        stage_specs = [
            (
                "stage1_discovery",
                12,
                (
                    f"【Stage 1 来源发现（快停门禁）】目标论文：{paper_query}；目标图号：{figure_id}；任务目录：jobs/{slug}/。\n"
                    f"请严格把所有下载的源数据、参考图、克隆仓库和临时探测脚本放在 jobs/{slug}/_work/ 下。\n"
                    "完成：1) 锁定 DOI/PMCID 与图注；2) 查找并下载官方 Source Data 与参考图；3) 如有官方仓库则克隆并定位目标绘图脚本。\n"
                    "如果核实论文受限无法读取或缺少绘制该图所需的真实输入数据，请立即停止并在回复第一行明确写出 `STATUS: BLOCKED`，列出具体缺失项与 A/B/C 人工决策选项；"
                    "若数据与参考图均已就绪，请在第一行明确写出 `STATUS: SOURCE_READY` 并给出已下载文件的准确路径。"
                ),
            ),
            (
                "stage2_reconstruction",
                18,
                (
                    f"【Stage 2 后端复现与视觉对照】基于 Stage 1 在 jobs/{slug}/_work/ 留下的真实官方数据、代码和参考图继续执行（不要重复下载）：\n"
                    f"1) 调用 scaffold_backend_case 在 jobs/{slug}/package 创建 `{delivery_profile}` 规范骨架"
                    + (f"（reference_package='{reference_package}'）" if reference_package else "")
                    + "；\n"
                    "2) 提取紧凑真实的 example_input/figure_ready.tsv、默认配置 example_input/default_config.json 与参考图裁片 figure_ref/；\n"
                    "3) 编写可运行的 main + plot 后端与 backend_contract.json（来源记录写入 backend_contract.json；compact 模式下 example_output/ 仅输出声明的成图与必要统计表），用 run_job_script 执行默认入口和 CLI 回放；\n"
                    "4) 调用 visual_compare_figures 输出等尺寸并排对照图到 jobs/" + slug + "/_work/visual_audit/，如实检查视觉差异并完成渲染层微调。"
                ),
            ),
            (
                "stage3_manuals",
                12,
                (
                    f"【Stage 3 双语手册编写与离线 HTML 渲染】针对 jobs/{slug}/package：\n"
                    "1) 按后端语言编写双语手册：Python 包编写 `*_cn.ipynb` 与 `*_en.ipynb`（不得保留 `.Rmd`），R 包编写 `*_cn.Rmd` 与 `*_en.Rmd`；"
                    "把全部模板占位符替换为本案例真实内容（图解读、输入字段、分组参数、CLI 契约、上下双图预览与自查表）；\n"
                    "2) 调用 render_bilingual_reports 执行并渲染生成带最新 OmicsForge 阅读主题的离线 `*_cn.html` 与 `*_en.html`，确认两个 HTML 均成功生成且非空。"
                ),
            ),
            (
                "stage4_audit_release",
                10,
                (
                    f"【Stage 4 静态审计与成品打包】针对 jobs/{slug}/package：\n"
                    "1) 调用 audit_backend_package 检查是否 0 ERROR；如有报错请逐条修复后重审；\n"
                    "2) 审计通过后调用 build_release_zip（留空 zip_name 以自动生成标准命名 `<plot-family>_<year>_<journal>_Fig<panel>_<language>.zip`）在 jobs/" + slug + "/release/ 生成唯一校验 ZIP 与 SHA-256 文件，并汇报最终状态与所有交付路径。"
                ),
            ),
        ]

        prior_handoff = ""
        overall_status = "COMPLETED"
        for stage_name, step_budget, prompt in stage_specs:
            if verbose:
                print(f"\n{'=' * 66}\n[PIPELINE] Starting {stage_name} (budget={step_budget} steps)\n{'=' * 66}", flush=True)
            self.max_steps = step_budget
            self.reset()
            full_prompt = prompt if not prior_handoff else f"上一阶段交接摘要：\n{prior_handoff}\n\n{prompt}"
            res = self.chat_turn(full_prompt, verbose=verbose)
            answer = res.get("final_answer", "")
            stages_summary[stage_name] = {
                "status": res["status"],
                "steps_used": res["steps_used"],
                "answer_excerpt": answer[:2500],
            }
            prior_handoff = f"[{stage_name}]\n{answer[:2000]}"
            handoff_path.write_text(
                json.dumps(
                    {
                        "case_name": slug,
                        "paper_query": paper_query,
                        "figure_id": figure_id,
                        "delivery_profile": delivery_profile,
                        "stages": stages_summary,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            if stage_name == "stage1_discovery" and "STATUS: BLOCKED" in answer.upper():
                overall_status = "BLOCKED_AT_STAGE1"
                if verbose:
                    print("\n[PIPELINE] Fast-stop triggered at Stage 1 (BLOCKED). Awaiting human decision.", flush=True)
                break

        return {
            "overall_status": overall_status,
            "case_name": slug,
            "handoff_file": str(handoff_path),
            "stages": stages_summary,
        }
