WORKFLOW_PHASES = [
    "initialized", "intake_complete", "code_mapping_in_progress", "code_mapping_complete",
    "code_mapping_failed", "input_resolution_in_progress", "input_identified", "input_obtained",
    "input_verified", "input_blocked", "pending_author_code_and_input_review",
    "environment_setup_in_progress", "environment_ready", "workload_preflight_complete",
    "baseline_running", "baseline_rendered", "baseline_failed", "pending_human_baseline_review",
    "rendering_refinement", "pending_human_rendering_review", "visual_approved",
    "package_building", "package_built", "rmd_html_rendering", "package_rendered",
    "package_validated", "pending_human_release_review", "release_ready", "completed",
    "paused", "blocked", "abandoned", "failed",
]

HUMAN_GATES = {
    "pending_author_code_and_input_review": "G1",
    "pending_human_baseline_review": "G2",
    "pending_human_rendering_review": "G3",
    "pending_human_release_review": "G4",
}

TERMINAL_STATES = {"completed", "abandoned"}

TRANSITIONS = {
    "initialized": ["intake_complete"],
    "intake_complete": ["code_mapping_in_progress"],
    "code_mapping_in_progress": ["code_mapping_complete", "code_mapping_failed", "blocked"],
    "code_mapping_complete": ["input_resolution_in_progress", "pending_author_code_and_input_review"],
    "code_mapping_failed": ["pending_author_code_and_input_review", "abandoned"],
    "input_resolution_in_progress": ["input_identified", "pending_author_code_and_input_review"],
    "input_identified": ["input_obtained", "input_blocked"],
    "input_obtained": ["input_verified", "blocked"],
    "input_verified": ["environment_setup_in_progress"],
    "input_blocked": ["blocked", "abandoned"],
    "pending_author_code_and_input_review": [
        "environment_setup_in_progress", "code_mapping_in_progress", "input_resolution_in_progress",
    ],
    "environment_setup_in_progress": ["environment_ready"],
    "environment_ready": ["workload_preflight_complete", "baseline_running"],
    "workload_preflight_complete": ["baseline_running"],
    "baseline_running": ["baseline_rendered", "baseline_failed"],
    "baseline_rendered": ["pending_human_baseline_review"],
    "baseline_failed": ["baseline_running", "pending_author_code_and_input_review", "blocked"],
    "pending_human_baseline_review": ["visual_approved", "rendering_refinement"],
    "rendering_refinement": ["pending_human_rendering_review"],
    "pending_human_rendering_review": ["rendering_refinement", "visual_approved"],
    "visual_approved": ["package_building"],
    "package_building": ["package_built"],
    "package_built": ["rmd_html_rendering", "package_validated"],
    "rmd_html_rendering": ["package_rendered"],
    "package_rendered": ["pending_human_release_review"],
    "package_validated": ["pending_human_release_review"],
    "pending_human_release_review": ["release_ready", "rendering_refinement", "package_building"],
    "release_ready": ["completed"],
    "completed": [],
    "paused": [],
    "blocked": ["abandoned"],
    "abandoned": [],
    "failed": ["baseline_running", "package_building", "pending_author_code_and_input_review"],
}

HUMAN_TRANSITIONS = {
    ("code_mapping_failed", "pending_author_code_and_input_review"),
    ("code_mapping_failed", "abandoned"),
    ("input_blocked", "blocked"),
    ("input_blocked", "abandoned"),
    ("pending_author_code_and_input_review", "environment_setup_in_progress"),
    ("pending_author_code_and_input_review", "code_mapping_in_progress"),
    ("pending_author_code_and_input_review", "input_resolution_in_progress"),
    ("baseline_failed", "baseline_running"),
    ("baseline_failed", "pending_author_code_and_input_review"),
    ("baseline_failed", "blocked"),
    ("pending_human_baseline_review", "visual_approved"),
    ("pending_human_baseline_review", "rendering_refinement"),
    ("pending_human_rendering_review", "rendering_refinement"),
    ("pending_human_rendering_review", "visual_approved"),
    ("pending_human_release_review", "release_ready"),
    ("pending_human_release_review", "rendering_refinement"),
    ("pending_human_release_review", "package_building"),
    ("blocked", "abandoned"),
    ("failed", "baseline_running"),
    ("failed", "package_building"),
    ("failed", "pending_author_code_and_input_review"),
}

AUTO_TRANSITIONS = {
    (s, t) for s in TRANSITIONS for t in TRANSITIONS[s]
} - HUMAN_TRANSITIONS

INPUT_CLASSIFICATION = [
    "DIRECT_AUTHOR_INPUT",
    "DIRECT_AUTHOR_PROCESSED_INPUT",
    "EQUIVALENT_AUTHOR_PROCESSED_INPUT",
    "APPROXIMATE_OR_UNRESOLVED",
]

MAPPING_LEVELS = ["A", "A-", "B", "C"]

MAPPING_AUTO_CONTINUE_LEVELS = {"A", "A-", "B"}
MAPPING_CONFIDENCE_THRESHOLD = 0.5

THRESHOLDS = {
    "download_single_bytes": 5 * 1024 ** 3,
    "download_total_bytes": 20 * 1024 ** 3,
    "run_seconds": 600,
    "memory_warn_fraction": 0.5,
    "memory_pause_fraction": 0.7,
    "auto_retry_limit": 3,
}
