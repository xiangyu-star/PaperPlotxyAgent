"""Case-local process ownership and progress, independent of CLI stdout and LLM messages."""
from contextlib import contextmanager
from contextvars import ContextVar
import errno
import json
import os
from pathlib import Path
import time


_provider_sink = ContextVar("pipeline_provider_sink", default=None)
_download_sink = ContextVar("pipeline_download_sink", default=None)


def publish_checkpoint(pending: Path, destination: Path):
    """Commit an already-written checkpoint while a host may be reading it.

    A Windows reader can briefly deny delete sharing on a Docker bind mount.
    Linux then sees EACCES on rename even when the writer owns both files.
    Retry only the atomic replacement, never the enclosing tool or model call.
    Leave the previous complete file visible and propagate persistent errors.
    """
    for delay in (.015, .035, .075, .15, .3, .5):
        try:
            pending.replace(destination)
            return
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EBUSY, errno.EPERM):
                raise
            time.sleep(delay)
    pending.replace(destination)


def download_event(received, total):
    """Report only numeric transfer counters. Do not log filenames or request URLs."""
    sink = _download_sink.get()
    if sink is not None:
        try:
            sink(download_activity={"received_bytes": received, "total_bytes": total})
        except OSError:
            pass  # The next regular progress checkpoint still reports storage failures.


def provider_event(phase, *, reason="", delay=0):
    """Optional session-local telemetry. An observation must never replay a request."""
    sink = _provider_sink.get()
    if sink is not None:
        try:
            sink(phase, reason, delay)
        except OSError:
            pass  # Normal stage checkpoints still report persistent storage errors.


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
        if not active:
            info.pop("provider_activity", None)
            info.pop("download_activity", None)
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
        step_requests = 0

        def record(**events):
            nonlocal step_requests
            if "step" in events or "status" in events:
                step_requests = 0
                info.pop("provider_activity", None)
            if "step" in events or "status" in events or "tool" in events:
                info.pop("download_activity", None)
            info.update(events, updated=time.time())
            tmp = work / "progress.json.tmp"
            tmp.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
            publish_checkpoint(tmp, work / "progress.json")

        def observe(phase, reason, delay):
            nonlocal step_requests
            now = time.time()
            stats = info.setdefault("provider_stats", {"requests": 0, "slow_requests": 0, "retry_waits": 0})
            if phase in ("request", "retry_wait"):
                if phase == "request":
                    step_requests += 1
                    stats["requests"] += 1
                else:
                    stats["retry_waits"] += 1
                activity = {"phase": phase, "since": now, "attempt": step_requests,
                            "kind": "vision" if info.get("tool") == "visual_critique_figures" else "planner"}
                if phase == "retry_wait":
                    activity.update(reason=reason, retry_at=now + delay)
                info["provider_activity"] = activity
            else:
                previous = info.pop("provider_activity", None)
                if previous and previous["phase"] == "request":
                    duration = max(0, now - previous["since"])
                    stats["longest_seconds"] = max(stats.get("longest_seconds", 0), round(duration, 1))
                    if duration >= 60:
                        stats["slow_requests"] += 1
                    if reason:
                        stats["last_issue"] = reason
            record()

        record()
        token = _provider_sink.set(observe)
        download_token = _download_sink.set(record)
        try:
            yield record
        except BaseException as exc:
            record(status="INTERRUPTED", error_type=type(exc).__name__)
            raise
        finally:
            _download_sink.reset(download_token)
            _provider_sink.reset(token)
