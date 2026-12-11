"""Unified execution modes and artifact-origin markers.

Three modes: MOCK / READ_ONLY_REPLAY / REAL. No second agent framework.
REAL mode forbids synthetic fallback, fixture substitution, mock baseline, and
synthetic data impersonation. Every artifact carries an artifact_origin.
"""

EXECUTION_MODES = ("MOCK", "READ_ONLY_REPLAY", "REAL")

ARTIFACT_ORIGINS = (
    "REAL_AUTHOR",
    "REAL_DERIVED",
    "SYNTHETIC_TEST",
    "HISTORICAL_REPLAY",
    "UNRESOLVED",
)

REAL_FORBIDDEN_ORIGINS = ("SYNTHETIC_TEST", "HISTORICAL_REPLAY", "UNRESOLVED")


class ExecutionModeError(Exception):
    pass


def validate_mode(mode):
    mode = (mode or "MOCK").upper()
    if mode not in EXECUTION_MODES:
        raise ExecutionModeError("unknown execution_mode: %r (allowed %s)"
                                 % (mode, EXECUTION_MODES))
    return mode


def guard_real_no_synthetic(mode, origin):
    """REAL mode must never silently accept synthetic/replay artifacts."""
    mode = (mode or "MOCK").upper()
    if mode != "REAL":
        return
    if origin in REAL_FORBIDDEN_ORIGINS:
        raise ExecutionModeError(
            "REAL mode forbids artifact_origin=%r (synthetic fallback disabled)" % origin)


def artifact_origin_for(mode, kind):
    """Default origin marker for an artifact produced in a mode."""
    mode = (mode or "MOCK").upper()
    if mode == "REAL":
        return "REAL_DERIVED" if kind != "author_repo" else "REAL_AUTHOR"
    if mode == "READ_ONLY_REPLAY":
        return "HISTORICAL_REPLAY"
    return "SYNTHETIC_TEST"
