import argparse
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
load_dotenv()

from tools.job_manager import JobManager
from tools.repo_scanner import generate_figure_variants
from tools.r_runner import RRunner
from tools.package_validator import PackageValidator
from tools.provider_check import check_provider, save_check_result
from workflows.single_figure_pipeline import SingleFigurePipeline

PROJECT_ROOT = Path(__file__).parent.resolve()


def cmd_init(args):
    config_path = Path(args.config)
    if not config_path.exists():
        print(f"Config not found: {config_path}")
        sys.exit(1)
    with open(config_path, "r", encoding="utf-8") as f:
        config = json.load(f)
    pipeline = SingleFigurePipeline(PROJECT_ROOT)
    job_dir, job_id = pipeline.case_intake(config)
    print(f"Job created: {job_id}")
    print(f"Job dir: {job_dir}")


def cmd_context(args):
    pipeline = SingleFigurePipeline(PROJECT_ROOT)
    job_dir, state = pipeline.job_manager.load_job(args.job_id)
    pipeline.paper_context(job_dir)
    print(f"Paper context done for job: {args.job_id}")


def cmd_discover_paper(args):
    pipeline = SingleFigurePipeline(PROJECT_ROOT)
    job_dir, state = pipeline.job_manager.load_job(args.job_id)
    pipeline.paper_discovery(job_dir)
    print(f"Paper discovery done for job: {args.job_id}")


def cmd_discover_code(args):
    pipeline = SingleFigurePipeline(PROJECT_ROOT)
    job_dir, state = pipeline.job_manager.load_job(args.job_id)
    pipeline.code_discovery(job_dir)
    print(f"Code discovery done for job: {args.job_id}")


def cmd_fetch_figure(args):
    pipeline = SingleFigurePipeline(PROJECT_ROOT)
    job_dir, state = pipeline.job_manager.load_job(args.job_id)
    pipeline.figure_fetch(job_dir)
    print(f"Figure fetch done for job: {args.job_id}")


def cmd_analyze_figure(args):
    pipeline = SingleFigurePipeline(PROJECT_ROOT, provider_name=getattr(args, "provider", None) or None)
    job_dir, state = pipeline.job_manager.load_job(args.job_id)
    pipeline.figure_analysis(job_dir, provider_name=getattr(args, "provider", None) or None)
    print(f"Figure analysis done for job: {args.job_id}")


def cmd_clone(args):
    pipeline = SingleFigurePipeline(PROJECT_ROOT)
    job_dir, state = pipeline.job_manager.load_job(args.job_id)
    pipeline.repository_download(job_dir)
    print(f"Repository download done for job: {args.job_id}")


def cmd_scan(args):
    pipeline = SingleFigurePipeline(PROJECT_ROOT)
    job_dir, state = pipeline.job_manager.load_job(args.job_id)
    pipeline.repository_scan(job_dir)
    print(f"Repository scan done for job: {args.job_id}")


def cmd_run_r(args):
    runner = RRunner()
    report = runner.run_script(
        script_path=args.script,
        args=args.r_args,
        working_directory=args.workdir or None,
        timeout_seconds=args.timeout,
    )
    output = Path(args.output) if args.output else None
    if output:
        runner.save_run_report(report, output)
    status = "OK" if report["success"] else "FAILED"
    print(f"R script run {status} (exit code: {report['exit_code']})")


def cmd_validate(args):
    validator = PackageValidator()
    report = validator.validate(args.package)
    output = Path(args.output) if args.output else None
    if output:
        validator.save_report(report, output)
    print(f"Validation {'PASSED' if report['passed'] else 'FAILED'}")
    for issue in report["issues"]:
        if issue["severity"] in ("critical", "major"):
            print(f"  [{issue['severity']}] {issue['observed']}")


def cmd_provider_check(args):
    from tools.provider_check import (
        check_all_providers,
        check_provider,
        save_check_result,
        print_check_result,
    )
    checks_dir = Path("jobs/provider_checks")
    checks_dir.mkdir(parents=True, exist_ok=True)

    if args.all:
        results = check_all_providers()
        for name, result in results.items():
            save_check_result(result, checks_dir)
            print_check_result(name, result)
    else:
        provider = args.provider
        result = check_provider(provider)
        save_check_result(result, checks_dir)
        print_check_result(provider, result)


def cmd_pipeline(args):
    config_path = Path(args.config)
    if not config_path.exists():
        print(f"Config not found: {config_path}")
        sys.exit(1)
    with open(config_path, "r", encoding="utf-8") as f:
        config = json.load(f)
    pipeline = SingleFigurePipeline(PROJECT_ROOT)
    job_dir, job_id = pipeline.case_intake(config)
    pipeline.paper_discovery(job_dir)
    pipeline.figure_fetch(job_dir)
    pipeline.code_discovery(job_dir)
    pipeline.repository_download(job_dir)
    pipeline.repository_scan(job_dir)
    print(f"Pipeline run complete for job: {job_id}")
    print(f"Job dir: {job_dir}")


def cmd_list(args):
    jm = JobManager(PROJECT_ROOT)
    jobs = sorted(jm.jobs_dir.iterdir()) if jm.jobs_dir.exists() else []
    if not jobs:
        print("No jobs found")
        return
    for job_dir in jobs:
        if job_dir.is_dir():
            state_path = job_dir / "state.json"
            status = "?"
            if state_path.exists():
                with open(state_path, "r") as f:
                    s = json.load(f)
                    status = s.get("status", "?")
            print(f"  {job_dir.name}  [{status}]")


def cmd_skill_info(args):
    from skills_runtime.backend_skill_bridge import BackendSkillBridge
    bridge = BackendSkillBridge(PROJECT_ROOT)
    print(json.dumps(bridge.info(), indent=2, ensure_ascii=False))


def cmd_skill_new_case(args):
    from skills_runtime.backend_skill_bridge import BackendSkillBridge
    bridge = BackendSkillBridge(PROJECT_ROOT)
    res = bridge.run_new_case(args.skill_args)
    if res["stdout"]:
        print(res["stdout"], end="")
    if res["stderr"]:
        print(res["stderr"], file=sys.stderr, end="")
    sys.exit(res["returncode"])


def cmd_skill_audit(args):
    from skills_runtime.backend_skill_bridge import BackendSkillBridge
    bridge = BackendSkillBridge(PROJECT_ROOT)
    res = bridge.run_audit_package(args.package, extra_args=args.extra_args)
    if res["stdout"]:
        print(res["stdout"], end="")
    if res["stderr"]:
        print(res["stderr"], file=sys.stderr, end="")
    sys.exit(res["returncode"])


def cmd_react_run(args):
    from agent.react_tool_agent import ReActToolAgent
    agent = ReActToolAgent(project_root=PROJECT_ROOT, max_steps=args.max_steps)
    result = agent.run(args.goal, verbose=True)
    if args.save_trace:
        out = Path(args.save_trace)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nTrace saved to: {out}")


def cmd_react_chat(args):
    from agent.react_tool_agent import ReActToolAgent
    agent = ReActToolAgent(project_root=PROJECT_ROOT, max_steps=args.max_steps)
    effort_str = f" (reasoning_effort={agent.provider.reasoning_effort})" if agent.provider.reasoning_effort else ""
    print("=" * 66)
    print("PaperPlotxyAgent 交互对话模式 (react-chat)")
    print(f"当前模型: {agent.provider.model}{effort_str} | 已加载工具 ({len(agent.registry.tool_names())}): {', '.join(agent.registry.tool_names())}")
    print("直接输入中文或英文指令；输入 /reset 清空上下文，输入 exit 或 quit 退出。")
    print("=" * 66)

    while True:
        try:
            user_input = input("\n你> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n已退出对话。")
            break

        if not user_input:
            continue
        if user_input.lower() in {"exit", "quit", "q", "/exit", "/quit"}:
            print("已退出对话。")
            break
        if user_input.lower() == "/reset":
            agent.reset()
            print("对话历史已清空。")
            continue

        try:
            agent.chat_turn(user_input, verbose=True)
        except Exception as e:
            print(f"\n[ERROR] {type(e).__name__}: {e}")

    if args.save_trace:
        out = Path(args.save_trace)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps({"trace": agent.trace, "messages_count": len(agent.messages)}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"Trace saved to: {out}")


def cmd_pipeline_status(args):
    from agent.react_tool_agent import _safe_slug
    from tools.pipeline_status import pipeline_status
    work = PROJECT_ROOT / "jobs" / _safe_slug(args.case_name) / "_work"
    print(json.dumps(pipeline_status(work), indent=2, ensure_ascii=False))


def cmd_react_pipeline(args):
    from agent.react_tool_agent import ReActToolAgent, _safe_slug
    from tools.pipeline_status import pipeline_session
    work = PROJECT_ROOT / "jobs" / _safe_slug(args.case_name) / "_work"
    with pipeline_session(work) as record:
        agent = ReActToolAgent(project_root=PROJECT_ROOT)
        agent.progress_callback = record
        result = agent.run_staged_reproduction(
            paper_query=args.paper,
            figure_id=args.figure,
            case_name=args.case_name,
            delivery_profile=args.profile,
            reference_package=args.reference_package,
            source_panel=args.source_panel,
            source_pdf=args.source_pdf,
            figure_scope=args.figure_scope,
            allow_published_geometry=args.allow_published_geometry,
            resume=args.resume,
            max_pipeline_steps=args.max_pipeline_steps,
            max_reported_tokens=args.max_reported_tokens,
            verbose=True,
        )
        record(status=result["overall_status"], tool=None, budget=result.get("budget"))
    print(f"\n[PIPELINE DONE] status={result['overall_status']} | handoff={result['handoff_file']}")

    if result["overall_status"] != "COMPLETED":
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description="PaperPlotxyAgent")
    sub = parser.add_subparsers(dest="command")

    p_init = sub.add_parser("init", help="Create a new job from config")
    p_init.add_argument("config", help="Path to job config JSON")

    p_ctx = sub.add_parser("context", help="Generate paper context for a job")
    p_ctx.add_argument("job_id", help="Job ID")

    p_disc_p = sub.add_parser("discover-paper", help="Discover paper metadata from URL")
    p_disc_p.add_argument("job_id", help="Job ID")

    p_disc_c = sub.add_parser("discover-code", help="Discover code repository")
    p_disc_c.add_argument("job_id", help="Job ID")

    p_fetch = sub.add_parser("fetch-figure", help="Download figure from paper")
    p_fetch.add_argument("job_id", help="Job ID")

    p_analyze = sub.add_parser("analyze-figure", help="Analyze figure with GPT Vision or Kimi Vision")
    p_analyze.add_argument("job_id", help="Job ID")
    p_analyze.add_argument("--provider", default="", help="Vision provider (openai/kimi)")

    p_clone = sub.add_parser("clone", help="Clone repository for a job")
    p_clone.add_argument("job_id", help="Job ID")

    p_scan = sub.add_parser("scan", help="Scan repository for figure matches")
    p_scan.add_argument("job_id", help="Job ID")

    p_run = sub.add_parser("run-r", help="Run an R script")
    p_run.add_argument("script", help="Path to R script")
    p_run.add_argument("r_args", nargs="*", help="Arguments to pass to script")
    p_run.add_argument("--workdir", help="Working directory")
    p_run.add_argument("--timeout", type=int, default=600, help="Timeout in seconds")
    p_run.add_argument("--output", help="Path to save run report JSON")

    p_val = sub.add_parser("validate", help="Validate an R package")
    p_val.add_argument("package", help="Path to package directory")
    p_val.add_argument("--output", help="Path to save validation report JSON")

    p_prov = sub.add_parser("provider-check", help="Check provider availability")
    p_prov.add_argument("--provider", default="", help="Provider name (openai/openai-vision/deepseek/kimi)")
    p_prov.add_argument("--all", action="store_true", help="Check all providers")

    p_pipe = sub.add_parser("pipeline", help="Run full pipeline from config")
    p_pipe.add_argument("config", help="Path to job config JSON")

    p_list = sub.add_parser("list", help="List all jobs")

    sub.add_parser("skill-info", help="Show integrated paper-figure-reproduction-backend skill info")

    p_snew = sub.add_parser("skill-new-case", help="Run latest skill scripts/new_case.py")
    p_snew.add_argument("skill_args", nargs=argparse.REMAINDER, help="Arguments forwarded to new_case.py")

    p_saudit = sub.add_parser("skill-audit", help="Audit a package with latest skill scripts/audit_package.py")
    p_saudit.add_argument("package", help="Path to package directory")
    p_saudit.add_argument("extra_args", nargs=argparse.REMAINDER, help="Extra arguments forwarded to audit_package.py")

    p_react = sub.add_parser("react-run", help="Run the GPT Function-Calling ReAct tool agent")
    p_react.add_argument("goal", help="Natural language task for the ReAct tool agent")
    p_react.add_argument("--max-steps", type=int, default=48, help="Maximum ReAct iterations (default 48)")
    p_react.add_argument("--save-trace", default="", help="Optional JSON path to save tool-calling trace")

    p_chat = sub.add_parser("react-chat", help="Start an interactive multi-turn ReAct chat session")
    p_chat.add_argument("--max-steps", type=int, default=48, help="Maximum tool-calling steps per turn (default 48)")
    p_chat.add_argument("--save-trace", default="", help="Optional JSON path to save session trace on exit")

    p_status = sub.add_parser("pipeline-status", help="Check actual case ownership and last tool activity")
    p_status.add_argument("--case-name", required=True)
    p_rpipe = sub.add_parser("react-pipeline", help="Run the 4-stage auto-handoff ReAct reproduction pipeline")
    p_rpipe.add_argument("paper", help="Paper title or DOI")
    p_rpipe.add_argument("figure", help="Target figure number, panel and series as printed")
    p_rpipe.add_argument("--case-name", required=True, help="Case folder slug under jobs/")
    p_rpipe.add_argument("--profile", choices=["compact", "evidence"], default="compact", help="Delivery profile (default compact)")
    p_rpipe.add_argument("--max-pipeline-steps", type=int, default=160, help="Planner turn ceiling per invocation, including summaries (default 160)")
    p_rpipe.add_argument("--max-reported-tokens", type=int, default=0, help="Stop before the next request after reported usage reaches this threshold (0 disables)")
    p_rpipe.add_argument("--resume", action="store_true", help="Revalidate checkpoints for the same paper, figure and profile")
    p_rpipe.add_argument("--reference-package", default="", help="Optional reference package path for manual/CSS alignment")
    p_rpipe.add_argument("--source-panel", default="", help="Optional user-provided target PNG/JPEG. Sends a preview to the configured model during discovery.")
    p_rpipe.add_argument("--source-pdf", default="", help="Optional local article or supplement PDF. The agent can inspect text and measure figure regions in the task copy.")
    p_rpipe.add_argument("--figure-scope", default="", help="User-requested inclusions or exclusions for the reference crop, plot, manuals and visual review.")
    p_rpipe.add_argument("--allow-published-geometry", action="store_true",
                         help="Allow a documented approximate redraw from measurable published marks if data are unavailable.")

    args = parser.parse_args()

    handlers = {
        "init": cmd_init,
        "context": cmd_context,
        "discover-paper": cmd_discover_paper,
        "discover-code": cmd_discover_code,
        "fetch-figure": cmd_fetch_figure,
        "analyze-figure": cmd_analyze_figure,
        "clone": cmd_clone,
        "scan": cmd_scan,
        "run-r": cmd_run_r,
        "validate": cmd_validate,
        "provider-check": cmd_provider_check,
        "pipeline": cmd_pipeline,
        "list": cmd_list,
        "skill-info": cmd_skill_info,
        "skill-new-case": cmd_skill_new_case,
        "skill-audit": cmd_skill_audit,
        "react-run": cmd_react_run,
        "react-chat": cmd_react_chat,
        "pipeline-status": cmd_pipeline_status,
        "react-pipeline": cmd_react_pipeline,
    }

    handler = handlers.get(args.command)
    if handler:
        handler(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
