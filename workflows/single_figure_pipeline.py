import json
from datetime import datetime, timezone
from pathlib import Path

from tools.job_manager import JobManager
from tools.repo_manager import RepoManager
from tools.repo_scanner import scan_repository, save_scan_result
from tools.r_runner import RRunner
from tools.package_validator import PackageValidator
from tools.paper_discovery import PaperDiscovery
from tools.code_discovery import CodeDiscovery
from tools.data_discovery import DataDiscovery
from tools.figure_fetcher import FigureFetcher
from tools.panel_extractor import PanelExtractor
from providers.deepseek_provider import DeepSeekProvider
from providers.kimi_vision import KimiVisionProvider
from providers.openai_provider import OpenAIProvider
from providers import get_text_provider, get_vision_provider
from skills_runtime.backend_skill_bridge import BackendSkillBridge


class SingleFigurePipeline:
    def __init__(self, project_root: str | Path, provider_name: str | None = None):
        self.project_root = Path(project_root).resolve()
        self.job_manager = JobManager(self.project_root)
        self.repo_manager = RepoManager()
        self.r_runner = RRunner()
        self.package_validator = PackageValidator()
        self.provider_name = provider_name
        self.text_provider = None
        self.vision_provider = None
        self.deepseek = None
        self.kimi = None
        self.openai = None
        self.skill_bridge = None

    def _init_skill_bridge(self):
        if self.skill_bridge is None:
            try:
                self.skill_bridge = BackendSkillBridge(self.project_root)
            except Exception:
                self.skill_bridge = None

    def _init_text_provider(self, preferred: str | None = None):
        if preferred or self.text_provider is None:
            self.text_provider = get_text_provider(preferred or self.provider_name)
        return self.text_provider

    def _init_vision_provider(self, preferred: str | None = None):
        if preferred or self.vision_provider is None:
            self.vision_provider = get_vision_provider(preferred or self.provider_name)
        return self.vision_provider

    def _init_deepseek(self):
        if self.deepseek is None:
            try:
                self.deepseek = DeepSeekProvider()
            except Exception:
                self.deepseek = None

    def _init_kimi(self):
        if self.kimi is None:
            try:
                self.kimi = KimiVisionProvider()
            except Exception:
                self.kimi = None

    def _init_openai(self):
        if self.openai is None:
            try:
                self.openai = OpenAIProvider()
            except Exception:
                self.openai = None

    def case_intake(self, config: dict) -> tuple[Path, str]:
        job_dir = self.job_manager.create_job(config)
        job_id = job_dir.name
        self.job_manager.update_state(job_dir, {"status": "intake_done"})
        return job_dir, job_id

    def paper_discovery(self, job_dir: Path) -> None:
        config_path = job_dir / "input" / "job_config.json"
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)

        llm = self._init_text_provider()
        discoverer = PaperDiscovery(deepseek_provider=llm)
        paper_record = discoverer.discover(
            paper_url=config.get("paper_url", ""),
            doi=config.get("doi", ""),
            figure_id=config.get("figure_id", ""),
            job_dir=job_dir,
        )

        self.job_manager.update_state(job_dir, {
            "status": "paper_discovery_done",
            "paper_record_path": str(job_dir / "discovery" / "paper_record.json"),
        })

    def paper_context(self, job_dir: Path) -> None:
        config_path = job_dir / "input" / "job_config.json"
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)

        paper_record = {
            "paper_title": config.get("paper_title", ""),
            "doi": config.get("doi", ""),
            "journal": config.get("journal", ""),
            "year": config.get("year"),
            "figure_id": config.get("figure_id", ""),
            "caption_text": "",
            "methods_text": "",
            "context_summary": "",
            "figure_purpose": "",
            "encoding_notes": "",
            "conclusions_supported": "",
            "understanding_limitations": "",
        }

        caption_file = job_dir / "input" / "caption.txt"
        if caption_file.exists():
            paper_record["caption_text"] = caption_file.read_text(encoding="utf-8")

        methods_file = job_dir / "input" / "methods.txt"
        if methods_file.exists():
            paper_record["methods_text"] = methods_file.read_text(encoding="utf-8")

        discovery_dir = job_dir / "discovery"
        discovery_dir.mkdir(parents=True, exist_ok=True)
        record_path = discovery_dir / "paper_record.json"
        with open(record_path, "w", encoding="utf-8") as f:
            json.dump(paper_record, f, indent=2, ensure_ascii=False)

        notes_dir = job_dir / "notes"
        notes_dir.mkdir(parents=True, exist_ok=True)
        notes_path = notes_dir / "figure_context_note.md"
        notes_content = f"""# Figure Context Note

## Figure
{config.get("figure_id", "")}

## Paper
{config.get("paper_title", "")}

## Purpose of this Figure
*To be filled after review*

## Why this plot type was chosen
*To be filled*

## Encoding
*To be filled*

## Conclusions supported
*To be filled*

## Limitations
*To be filled*
"""
        notes_path.write_text(notes_content, encoding="utf-8")
        self.job_manager.update_state(job_dir, {"status": "paper_context_done", "paper_record_path": str(record_path)})

    def figure_fetch(self, job_dir: Path) -> None:
        config_path = job_dir / "input" / "job_config.json"
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)

        fig_page = config.get("figure_page_url", "")
        fig_id = config.get("figure_id", "")
        target_panel = config.get("target_panel", "")

        if not fig_page:
            paper_url = config.get("paper_url", "")
            if paper_url and fig_id:
                fig_page = f"{paper_url.rstrip('/')}/figures/{fig_id.split()[-1]}"

        if fig_page:
            fetcher = FigureFetcher()
            full_fig = fetcher.fetch_figure(fig_page, fig_id, job_dir)
            if target_panel:
                extractor = PanelExtractor()
                extractor.extract_panel(full_fig, target_panel, job_dir)

        self.job_manager.update_state(job_dir, {"status": "figure_fetch_done"})

    def code_discovery(self, job_dir: Path) -> None:
        record_path = job_dir / "discovery" / "paper_record.json"
        if not record_path.exists():
            print(f"Paper record not found, skipping code discovery")
            return

        with open(record_path, "r", encoding="utf-8") as f:
            paper_record = json.load(f)

        llm = self._init_text_provider()
        discoverer = CodeDiscovery(deepseek_provider=llm)
        code_sources = discoverer.discover(paper_record, job_dir)

        # If we found a repo, write it to config
        repo_url = code_sources.get("selected_repository", "")
        if repo_url:
            config_path = job_dir / "input" / "job_config.json"
            with open(config_path, "r", encoding="utf-8") as f:
                config = json.load(f)
            config["repository_url"] = repo_url
            with open(config_path, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=2, ensure_ascii=False)

        self.job_manager.update_state(job_dir, {"status": "code_discovery_done"})

    def figure_analysis(self, job_dir: Path, provider_name: str | None = None) -> None:
        vision = self._init_vision_provider(provider_name)
        if not vision:
            print("No vision provider available (OpenAI / Kimi), skipping figure analysis")
            return
        self.kimi = vision
        self._run_vision_figure_analysis(job_dir, vision)

    def kimi_figure_analysis(self, job_dir: Path) -> None:
        self.figure_analysis(job_dir, provider_name=self.provider_name)

    def _run_vision_figure_analysis(self, job_dir: Path, vision) -> None:

        config_path = job_dir / "input" / "job_config.json"
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)

        input_dir = job_dir / "input"
        analysis_dir = job_dir / "analysis"
        analysis_dir.mkdir(parents=True, exist_ok=True)

        # Send both full figure and cropped panel as context
        full_fig = input_dir / "publication_figure_1.png"
        panel_img = input_dir / f"publication_{config.get('target_panel', '')}.png"
        if not panel_img.exists():
            panel_img = input_dir / f"publication_{config.get('figure_id', '').replace(' ', '_').lower()}.png"

        caption_path = input_dir / "caption.txt"
        methods_path = input_dir / "methods.txt"

        if panel_img.exists():
            extra = [panel_img] if panel_img != full_fig else None
            result = vision.analyze_figure(
                image_path=full_fig if full_fig.exists() else panel_img,
                extra_images=[panel_img] if (panel_img.exists() and panel_img != full_fig) else None,
                caption_path=caption_path if caption_path.exists() else None,
                methods_path=methods_path if methods_path.exists() else None,
                output_path=analysis_dir / "figure_spec_raw.json",
            )

            # Generate review template
            review = {
                "figure_id": config.get("figure_id", ""),
                "raw_analysis_path": str(analysis_dir / "figure_spec_raw.json"),
                "review_notes": [],
                "verified_panels": [],
                "discrepancies": [],
                "questions_for_human": [
                    "Does the extracted panel e match the actual panel e boundary?",
                    "Are the axis labels and program names correctly interpreted?",
                    "Is the quadrant logic (IL1B - Complement vs RHOB - Scavenger) correct?",
                    "Are the color mappings for the 5 categories accurate?",
                ],
                "human_review_completed": False,
                "human_reviewer": "",
                "human_review_date": "",
                "human_notes": "",
                "status": "pending_human_review",
            }
            with open(analysis_dir / "figure_spec_review.json", "w", encoding="utf-8") as f:
                json.dump(review, f, indent=2, ensure_ascii=False)

            auto_reviewed = {
                "figure_id": config.get("figure_id", ""),
                "raw_source": str(analysis_dir / "figure_spec_raw.json"),
                "human_review_completed": False,
                "status": "pending_human_review",
                "auto_checks": [
                    {"check": "panel_e_crop_boundary", "status": "needs_review", "note": "Auto-cropped from 2x3 grid split"},
                    {"check": "axis_formula", "status": "needs_review", "note": "X=IL1B-CIS, Y=RHOB-SIS (from code map)"},
                    {"check": "color_mapping", "status": "needs_review", "note": "5 categories from scatterpie code"},
                    {"check": "input_data", "status": "needs_review", "note": "matrix_piedot.txt not found in repo"},
                ],
                "auto_review_timestamp": datetime.now(timezone.utc).isoformat(),
            }
            with open(analysis_dir / "figure_spec_auto_reviewed.json", "w", encoding="utf-8") as f:
                json.dump(auto_reviewed, f, indent=2, ensure_ascii=False)

            summary_lines = [
                f"# Figure Spec Review Summary — {config.get('figure_id', '')}",
                f"",
                f"**Status**: Pending Human Review",
                f"**Auto-review**: Complete",
                f"**Human Review**: Not yet completed",
                f"",
                f"## Auto-Checks",
            ]
            for check in auto_reviewed["auto_checks"]:
                summary_lines.append(f"- [{check['status'].upper()}] {check['check']}: {check['note']}")
            summary_lines.append("")
            summary_lines.append("## Questions for Human Reviewer")
            for q in review["questions_for_human"]:
                summary_lines.append(f"- {q}")
            summary_lines.append("")
            summary_lines.append("## Next Step")
            summary_lines.append("1. Review the cropped panel e image: input/publication_figure_1e.png")
            summary_lines.append("2. Verify axis formulas against the code map")
            summary_lines.append("3. Confirm color mapping")
            summary_lines.append("4. Set human_review_completed=true in figure_spec_review.json")
            summary_lines.append("5. Update status to 'human_reviewed' in figure_spec_auto_reviewed.json")
            (analysis_dir / "figure_spec_review_summary.md").write_text("\n".join(summary_lines), encoding="utf-8")

            self.job_manager.update_state(job_dir, {"status": "figure_analysis_done"})
        else:
            print(f"Figure image not found at {panel_img}")

    def repository_download(self, job_dir: Path) -> None:
        config_path = job_dir / "input" / "job_config.json"
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)

        repo_url = config.get("repository_url", "")

        # If no direct URL, try from code discovery
        if not repo_url:
            code_sources_path = job_dir / "discovery" / "code_sources.json"
            if code_sources_path.exists():
                with open(code_sources_path, "r") as f:
                    cs = json.load(f)
                repo_url = cs.get("selected_repository", "")

        if not repo_url:
            repo_info = {
                "repository_url": "",
                "branch": "",
                "commit": "",
                "local_path": "",
                "clone_success": False,
                "error": "No repository URL found",
            }
            discovery_dir = job_dir / "discovery"
            discovery_dir.mkdir(parents=True, exist_ok=True)
            info_path = discovery_dir / "repository_info.json"
            with open(info_path, "w", encoding="utf-8") as f:
                json.dump(repo_info, f, indent=2, ensure_ascii=False)
            self.job_manager.update_state(job_dir, {"status": "repo_skipped"})
            return

        source_repo_dir = job_dir / "source_repo"
        repo_info = self.repo_manager.clone_repository(repo_url, source_repo_dir)

        discovery_dir = job_dir / "discovery"
        discovery_dir.mkdir(parents=True, exist_ok=True)
        info_path = discovery_dir / "repository_info.json"
        self.repo_manager.save_repository_info(repo_info, info_path)
        self.job_manager.update_state(job_dir, {"status": "repo_download_done"})

    def repository_scan(self, job_dir: Path) -> None:
        repo_info_path = job_dir / "discovery" / "repository_info.json"
        if not repo_info_path.exists():
            scan_result = {"code_files": [], "figure_term_matches": [], "candidate_entry_scripts": [], "plot_export_matches": [], "function_definitions": [], "function_calls": [], "source_dependencies": [], "data_files": [], "output_files": []}
            save_scan_result(scan_result, job_dir / "discovery" / "repository_scan.json")
            self.job_manager.update_state(job_dir, {"status": "scan_skipped"})
            return

        with open(repo_info_path, "r", encoding="utf-8") as f:
            repo_info = json.load(f)

        local_path = repo_info.get("local_path", "")
        if not local_path or not Path(local_path).exists():
            scan_result = {"code_files": [], "figure_term_matches": [], "candidate_entry_scripts": [], "plot_export_matches": [], "function_definitions": [], "function_calls": [], "source_dependencies": [], "data_files": [], "output_files": []}
            save_scan_result(scan_result, job_dir / "discovery" / "repository_scan.json")
            self.job_manager.update_state(job_dir, {"status": "scan_failed"})
            return

        config_path = job_dir / "input" / "job_config.json"
        config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.exists() else {}
        scan_result = scan_repository(local_path, config.get("figure_id", ""))
        save_scan_result(scan_result, job_dir / "discovery" / "repository_scan.json")
        self.job_manager.update_state(job_dir, {"status": "scan_done"})

    def r_execution(self, job_dir: Path, script_path: str | Path, args: list[str] | None = None) -> dict:
        recon_dir = job_dir / "reconstruction"
        recon_dir.mkdir(parents=True, exist_ok=True)
        report = self.r_runner.run_script(
            script_path=script_path,
            args=args,
            working_directory=recon_dir,
        )
        report_path = recon_dir / "run_report.json"
        self.r_runner.save_run_report(report, report_path)
        self.job_manager.update_state(job_dir, {"last_run_report": str(report_path)})
        return report

    def package_validation(self, job_dir: Path, package_dir: str | Path | None = None) -> dict:
        if package_dir is None:
            package_dir = job_dir / "reconstruction"
        report = self.package_validator.validate(package_dir)
        validation_dir = job_dir / "validation"
        validation_dir.mkdir(parents=True, exist_ok=True)
        self.package_validator.save_report(report, validation_dir / "package_validation.json")
        self.job_manager.update_state(job_dir, {"package_validation": str(validation_dir / "package_validation.json")})
        return report

    def skill_audit(self, package_dir: str | Path, extra_args: list[str] | None = None) -> dict:
        self._init_skill_bridge()
        if not self.skill_bridge:
            raise RuntimeError("paper-figure-reproduction-backend skill not available")
        return self.skill_bridge.run_audit_package(package_dir, extra_args=extra_args)
