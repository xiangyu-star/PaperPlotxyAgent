FAILURE_CATEGORIES = [
    "tool_bug",
    "schema_gap",
    "skill_instruction_gap",
    "provider_failure",
    "missing_evidence",
    "environment_failure",
    "scientific_ambiguity",
    "human_decision_required",
]


def analyze_failure(context: dict) -> dict:
    category = _classify(context)
    return {
        "category": category,
        "is_skill_gap": category == "skill_instruction_gap",
        "context": context,
        "suggestion": _suggest_action(category, context),
    }


def _classify(context: dict) -> str:
    if context.get("error_type") == "import_error" or context.get("error_type") == "syntax_error":
        return "tool_bug"
    if context.get("error_type") == "json_schema":
        return "schema_gap"
    if context.get("error_type") and context["error_type"] in (
        "api_error", "rate_limit", "timeout", "auth_error",
    ):
        return "provider_failure"
    if context.get("error_type") == "file_not_found" or "missing" in str(context.get("error", "")).lower():
        return "missing_evidence"
    if context.get("error_type") and "r_" in str(context.get("error_type", "")):
        return "environment_failure"
    if context.get("error_type") == "data_interpretation":
        return "scientific_ambiguity"
    if context.get("error_type") == "human_judgment":
        return "human_decision_required"

    error_text = str(context.get("error", "")).lower()
    if "skill" in error_text or "instruction" in error_text or "should" in error_text:
        return "skill_instruction_gap"

    return "skill_instruction_gap"


def _suggest_action(category: str, context: dict) -> str:
    suggestions = {
        "tool_bug": "Fix the tool code directly, not the Skill",
        "schema_gap": "Update the relevant JSON Schema",
        "skill_instruction_gap": "Generate a Skill patch via skill_patch_generator",
        "provider_failure": "Check API key, quota, or network. Do not modify Skill.",
        "missing_evidence": "Check if required files exist. Update discovery logic if needed.",
        "environment_failure": "Check R/Python dependencies. Update environment setup.",
        "scientific_ambiguity": "Flag for human review. Cannot be auto-resolved.",
        "human_decision_required": "Pause and wait for human input.",
    }
    return suggestions.get(category, "Review the error and determine root cause")
