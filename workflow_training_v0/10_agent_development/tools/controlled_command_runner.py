import datetime
import json
import os
import subprocess

from agent.constants import THRESHOLDS


class RunResult:
    def __init__(self, command, exit_code, timed_out, runtime_seconds, stdout_path,
                 stderr_path, evidence_paths, ok, failed_reason="", stderr_tail=""):
        self.command = command
        self.exit_code = exit_code
        self.timed_out = timed_out
        self.runtime_seconds = runtime_seconds
        self.stdout_path = stdout_path
        self.stderr_path = stderr_path
        self.evidence_paths = evidence_paths
        self.ok = ok
        self.failed_reason = failed_reason
        self.stderr_tail = stderr_tail

    def to_dict(self):
        return {
            "command": self.command,
            "exit_code": self.exit_code,
            "timed_out": self.timed_out,
            "runtime_seconds": self.runtime_seconds,
            "stdout_path": self.stdout_path,
            "stderr_path": self.stderr_path,
            "evidence_paths": self.evidence_paths,
            "ok": self.ok,
            "failed_reason": self.failed_reason,
            "stderr_tail": self.stderr_tail,
        }


def _to_text(data):
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return str(data)


class ControlledCommandRunner:
    def __init__(self, timeout_seconds=None, thresholds=None):
        self.thresholds = thresholds or THRESHOLDS
        self.timeout_seconds = timeout_seconds if timeout_seconds is not None \
            else self.thresholds.get("run_seconds", 600)

    def run(self, command, cwd=None, env=None, shell=False, timeout_seconds=None,
            evidence_dir=None, run_id=None):
        import json as _json
        run_id = run_id or ("run_%s" % datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
        stdout_path = ""
        stderr_path = ""
        evidence_path = ""
        if evidence_dir:
            os.makedirs(evidence_dir, exist_ok=True)
            stdout_path = os.path.join(evidence_dir, "%s.stdout.log" % run_id)
            stderr_path = os.path.join(evidence_dir, "%s.stderr.log" % run_id)
            evidence_path = os.path.join(evidence_dir, "%s.run.json" % run_id)

        timeout = timeout_seconds if timeout_seconds is not None else self.timeout_seconds
        started = datetime.datetime.now()
        exit_code = None
        timed_out = False
        failed_reason = ""
        stdout_data = ""
        stderr_data = ""
        try:
            proc = subprocess.run(command, cwd=cwd, env=env, shell=shell,
                                  capture_output=True, text=True, timeout=timeout)
            stdout_data = _to_text(proc.stdout)
            stderr_data = _to_text(proc.stderr)
            exit_code = proc.returncode
        except subprocess.TimeoutExpired as e:
            timed_out = True
            stdout_data = _to_text(e.stdout)
            stderr_data = _to_text(e.stderr)
            failed_reason = "timeout after %s seconds" % timeout
        except OSError as e:
            failed_reason = "OSError: %s" % e
            exit_code = -1
            stderr_data = failed_reason

        runtime = round((datetime.datetime.now() - started).total_seconds(), 3)
        if stdout_path and stdout_data:
            with open(stdout_path, "w", encoding="utf-8", errors="replace") as f:
                f.write(stdout_data)
        if stderr_path and stderr_data:
            with open(stderr_path, "w", encoding="utf-8", errors="replace") as f:
                f.write(stderr_data)

        if not failed_reason and exit_code is not None and exit_code != 0:
            failed_reason = "exit_code=%s" % exit_code

        ok = (not timed_out) and (exit_code == 0) and not failed_reason
        stderr_tail = stderr_data[-2000:]

        result = RunResult(
            command=" ".join(command) if isinstance(command, list) else command,
            exit_code=exit_code,
            timed_out=timed_out,
            runtime_seconds=runtime,
            stdout_path=stdout_path,
            stderr_path=stderr_path,
            evidence_paths=[p for p in (stdout_path, stderr_path, evidence_path) if p],
            ok=ok,
            failed_reason=failed_reason,
            stderr_tail=stderr_tail,
        )

        if evidence_path:
            report = result.to_dict()
            report["run_id"] = run_id
            report["started"] = started.strftime("%Y-%m-%dT%H:%M:%S%z")
            report["timeout_seconds"] = timeout
            with open(evidence_path, "w", encoding="utf-8") as f:
                _json.dump(report, f, ensure_ascii=False, indent=2)

        return result
