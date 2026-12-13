"""Case-local process ownership and progress, independent of CLI stdout and LLM messages."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import time


def _try_lock(handle):
    handle.seek(0)
    if os.name == "nt":
        import msvcrt
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno in (11, 13, 35, 36):
                return False
            raise
    else:
        import fcntl
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
    return True


def pipeline_status(work: Path) -> dict:
    """A log or a recycled PID alone is never proof a worker is still alive."""
    lock = work / "pipeline.lock"
    if not lock.exists():
        return {"status": "UNTRACKED", "active": False}
    with lock.open("a+b") as handle:
        active = not _try_lock(handle)
        try:
            info = json.loads((work / "progress.json").read_bytes())
        except (OSError, ValueError):
            info = {}
        if active:
            info["status"] = "RUNNING"
        elif info.get("status", "RUNNING") == "RUNNING":
            info["status"] = "INTERRUPTED"
        info["active"] = active
        return info


@contextmanager
def pipeline_session(work: Path):
    """The OS drops the exclusive lock even when Python cannot run a finally block."""
    work.mkdir(parents=True, exist_ok=True)
    with (work / "pipeline.lock").open("a+b") as lock:
        if not _try_lock(lock):
            raise RuntimeError("This case already has an active pipeline.")
        info = {"pid": os.getpid(), "started": time.time(), "status": "RUNNING"}

        def record(**events):
            info.update(events, updated=time.time())
            tmp = work / "progress.json.tmp"
            tmp.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(work / "progress.json")

        record()
        try:
            yield record
        except BaseException as exc:
            record(status="INTERRUPTED", error_type=type(exc).__name__)
            raise
