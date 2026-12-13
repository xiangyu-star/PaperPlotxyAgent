"""Run one analysis command with a timeout covering its POSIX process group."""
import os
import signal
import subprocess


def run_script(cmd, *, timeout, **options):
    if os.name != "posix":
        return subprocess.run(cmd, timeout=timeout, capture_output=True, **options)
    # Pip, Rscript, and shell helpers may outlive their parent. Put this
    # invocation in a fresh session so no other task shares its group.
    with subprocess.Popen(cmd, start_new_session=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, **options) as process:
        try:
            out, err = process.communicate(timeout=timeout)
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            raise
        return subprocess.CompletedProcess(cmd, process.returncode, out, err)
