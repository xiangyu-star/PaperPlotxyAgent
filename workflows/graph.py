import json
from pathlib import Path
from typing import Any

from langgraph.graph import StateGraph, END
from typing_extensions import TypedDict

from workflows.single_figure_pipeline import SingleFigurePipeline


class WorkflowState(TypedDict):
    project_root: str
    job_dir: str | None
    job_id: str | None
    config: dict | None
    status: str
    error: str | None


def create_pipeline_graph(project_root: str | Path) -> StateGraph:
    pipeline = SingleFigurePipeline(project_root)

    def intake_node(state: WorkflowState) -> dict:
        config = state.get("config")
        if not config:
            return {"status": "error", "error": "No config provided"}
        job_dir, job_id = pipeline.case_intake(config)
        return {
            "job_dir": str(job_dir),
            "job_id": job_id,
            "status": "intake_done",
        }

    def paper_context_node(state: WorkflowState) -> dict:
        job_dir = Path(state["job_dir"])
        pipeline.paper_context(job_dir)
        return {"status": "paper_context_done"}

    def repo_download_node(state: WorkflowState) -> dict:
        job_dir = Path(state["job_dir"])
        pipeline.repository_download(job_dir)
        return {"status": "repo_download_done"}

    def repo_scan_node(state: WorkflowState) -> dict:
        job_dir = Path(state["job_dir"])
        pipeline.repository_scan(job_dir)
        return {"status": "scan_done"}

    def human_approval_node(state: WorkflowState) -> dict:
        return {"status": "awaiting_human_approval"}

    def finalize_node(state: WorkflowState) -> dict:
        return {"status": "completed"}

    workflow = StateGraph(WorkflowState)

    workflow.add_node("intake", intake_node)
    workflow.add_node("paper_context", paper_context_node)
    workflow.add_node("repo_download", repo_download_node)
    workflow.add_node("repo_scan", repo_scan_node)
    workflow.add_node("human_approval", human_approval_node)
    workflow.add_node("finalize", finalize_node)

    workflow.add_edge("intake", "paper_context")
    workflow.add_edge("paper_context", "repo_download")
    workflow.add_edge("repo_download", "repo_scan")

    def route_after_scan(state: WorkflowState) -> str:
        if state.get("status") == "scan_skipped" or state.get("status") == "scan_failed":
            return "human_approval"
        return "human_approval"

    workflow.add_conditional_edges("repo_scan", route_after_scan, {
        "human_approval": "human_approval",
    })
    workflow.add_edge("human_approval", "finalize")
    workflow.add_edge("finalize", END)

    workflow.set_entry_point("intake")
    return workflow.compile()


def run_pipeline(config: dict, project_root: str | Path) -> dict:
    graph = create_pipeline_graph(project_root)
    result = graph.invoke({
        "project_root": str(project_root),
        "job_dir": None,
        "job_id": None,
        "config": config,
        "status": "started",
        "error": None,
    })
    return result
