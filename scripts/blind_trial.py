"""Run one fresh Docker trial. Only the engine, bundled skill and pinned style ZIP enter."""
import argparse
from contextlib import contextmanager, ExitStack
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile
import threading
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
STYLE_SHA = "233d762305bad7bc96772bfeeac5204755deec873bc1f1db2a2e34e100825ab8"
STYLE = "gsea-analysis-example.zip"
SKILL = ".agents/skills/paper-figure-reproduction-backend"
MODULES = ("agent", "providers", "skills_runtime", "tools", "workflows")
IMAGE = "paperplot-blind:local"
WORKER = "paperplot-blind-worker"
INPUT_LABEL = "io.paperplotxy.inputs-sha256"
# Consume the credential through stdin, never via docker inspect, argv or a file.
ENTRY = """
import os,sys,json,runpy,pathlib
root = pathlib.Path('/app')
assert list((root/'jobs').iterdir()) == []
assert not any((root/p).exists() for p in ['.env','.git','workflow_training_v0','tests','examples','archives'])
try:
    (root/'unexpected-write').touch()
except PermissionError:
    pass
except OSError as exc:
    if exc.errno != 30:
        raise
else:
    raise RuntimeError("Writable runtime")
probe = root/'jobs'/'.empty_probe'
probe.touch()
probe.unlink()
assert not pathlib.Path('/var/run/docker.sock').exists()
assert (root/'gsea-analysis-example.zip').is_file()
assert (root/'.agents/skills/paper-figure-reproduction-backend/SKILL.md').is_file()
os.makedirs(os.environ['HOME'],exist_ok=True)
import main,agent.react_tool_agent
from skills_runtime.backend_skill_bridge import BackendSkillBridge
from zipfile import ZipFile
skill = BackendSkillBridge(root)
assert skill.skill_dir.is_relative_to(root)
assert (skill.skill_dir / "SKILL.md").read_text(encoding="utf8")
with ZipFile(root/'gsea-analysis-example.zip') as style:
    assert style.testzip() is None
    assert all(any(p.endswith(name) for p in style.namelist()) for name in
               ('GSEA_cn.html','GSEA_en.html','GSEA_cn.Rmd','GSEA_en.Rmd','report_style.css'))
print("Bundled skill and bilingual GSEA reference verified.")
if sys.argv[1:] == ['--preflight']:
    import subprocess,shutil
    sys.path.insert(0,str(skill.skill_dir/'scripts'))
    from audit_gsea_report import baseline
    css,chapters = baseline(root/'gsea-analysis-example.zip')
    assert (css,chapters) == baseline()
    assert [len(chapters[k]) for k in ('cn','en')] == [14,14]
    subprocess.run(['Rscript','--vanilla','-e','stopifnot(rmarkdown::pandoc_available())'],check=True)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which('google-chrome'))
        assert browser.new_page().evaluate('1+1') == 2
        browser.close()
    print('Clean input boundary, GSEA chapters and CSS, R, Pandoc and Chromium verified.')
    sys.exit(0)
os.environ.update(json.loads(sys.stdin.readline()))
sys.argv[0]='main.py'
main.main()
"""


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def permitted(name):
    p = PurePosixPath(name)
    if p.is_absolute() or ".." in p.parts or "\\" in name:
        return False
    if name == "main.py":
        return True
    if len(p.parts) == 2 and p.parts[0] in MODULES:
        return p.suffix == ".py"
    if not p.is_relative_to(SKILL):
        return False
    rel = p.relative_to(SKILL)
    return (str(rel) == "SKILL.md"
            or str(rel) in {"references/signed-chords.R", "references/signed-profile.R",
                            "references/radial-labels.R", "references/chord-endpoints.R",
                            "references/signed-draws.R"}
            or (rel.parent.as_posix() == "scripts" and p.suffix in {".py", ".css", ".js"})
            or (rel.parent.as_posix() in {"references", "templates", "examples"} and p.suffix == ".md")
            or (rel.parent.as_posix() == "assets/protected-template"
                and p.suffix in {".json", ".template", ".css"}))


def snapshot(dest, style, commit):
    data = style.read_bytes()
    if hashlib.sha256(data).hexdigest() != STYLE_SHA:
        raise ValueError("Use the approved GSEA style archive. Its checksum does not match.")
    hashes = {STYLE: STYLE_SHA}
    (dest / STYLE).write_bytes(data)
    raw = git("archive", "--format=zip", commit, "main.py", *MODULES, SKILL)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for item in archive.infolist():
            if item.is_dir() or not permitted(item.filename):
                continue
            path = dest / item.filename
            path.parent.mkdir(parents=True, exist_ok=True)
            content = archive.read(item)
            path.write_bytes(content)
            hashes[item.filename] = hashlib.sha256(content).hexdigest()
    for required in ["main.py", SKILL+"/SKILL.md", SKILL+"/scripts/new_case.py"]:
        if required not in hashes:
            raise ValueError("Incomplete runtime snapshot")
    return hashes


def build():
    with tempfile.TemporaryDirectory() as tmp:
        for src, dest in [("docker/Blind.Dockerfile", "Dockerfile"), ("requirements.txt", "requirements.txt")]:
            (Path(tmp) / dest).write_bytes(git("show", "HEAD:"+src))
        subprocess.run(["docker", "build", "-t", IMAGE, tmp], check=True)


def command(runtime, jobs, image_id, task, *, input_digest=None):
    tracking = (["--cidfile", str(Path(jobs).parent / "worker.cid"),
                 "--label", f"{INPUT_LABEL}={input_digest}"] if input_digest else [])
    return ["docker", "run", "--rm", "--init", "-i", "--name", WORKER, *tracking,
            "--user", "10001:10001", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--read-only", "--tmpfs", "/tmp:rw,exec,nosuid,mode=1777", "--shm-size=512m",
            "--env", "HOME=/tmp/home", "--env", "OPENBLAS_NUM_THREADS=1",
            "--mount", f"type=bind,source={runtime},target=/app,readonly",
            "--mount", f"type=bind,source={jobs},target=/app/jobs",
            "--workdir", "/app", image_id, "python", "-Bu", "-c", ENTRY, *task]


class ModelProfileMismatch(RuntimeError):
    """A trial with an unverified or different provider profile cannot count."""


def validate_receipt(record, report, progress):
    """Match the final worker receipts against the host's original launch request."""
    task = record["task"]
    status = report.get("overall_status")
    if (not status or progress.get("status") != status or report.get("case_name") != "trial"
            or report.get("figure_scope") or report.get("source_panel") or report.get("source_pdf")
            or report.get("paper_query") != task[1] or report.get("figure_id") != task[2]
            or report.get("allow_published_geometry") is not ("--allow-published-geometry" in task[3:])):
        raise RuntimeError("Final pipeline receipt does not match the assigned task or final progress.")
    requested = record["provider"]
    if report.get("provider") != requested:
        raise ModelProfileMismatch("Runtime model, reasoning effort or verification mode changed.")
    usage = report.get("budget", {}).get("reported_tokens", {})
    final_usage = progress.get("budget", {}).get("reported_tokens", {})
    if usage.get("profile_mismatch") or final_usage.get("profile_mismatch"):
        raise ModelProfileMismatch("A response failed model or reasoning effort verification.")
    if usage != final_usage:
        raise RuntimeError("Final usage and progress receipts disagree.")
    if requested["verify_response"]:
        verified = usage.get("verified_responses", 0)
        # A first-request outage can have no response to verify. Keep its original
        # failure category so the queue can decide whether a retry is warranted.
        failed_before_response = (
            status in {"ERROR", "QUOTA_EXHAUSTED", "TOKEN_BUDGET_REACHED"}
            and not any(usage.get(k) for k in ("input", "output", "total", "unreported_responses"))
        )
        if type(verified) is not int or verified < 0 or (not verified and not failed_before_response):
            raise ModelProfileMismatch("Missing verified responses for a strict-model trial.")
    return status


def record_result(target, status, *, recovered_log=None):
    """Persist a host receipt only after validating the worker and its final files."""
    result = {"status": status, "detail": ""}
    if status == "COMPLETED":
        job = target / "jobs/trial"
        package = job / "package"
        archives = list((job / "release").glob("*.zip"))
        if len(archives) != 1 or not package.is_dir():
            raise ValueError("Expected one release and its unpacked package.")
        archive = archives[0]
        checksum = archive.with_suffix(".zip.sha256")
        if any(p.is_symlink() or p.resolve() != p for p in (package, archive, checksum)):
            raise ValueError("Unexpected redirect in release paths.")
        digest = hashlib.sha256()
        with archive.open("rb") as stream:
            for block in iter(lambda: stream.read(1 << 20), b""):
                digest.update(block)
        if checksum.read_text("utf8").strip().split(maxsplit=1) != [digest.hexdigest(), archive.name]:
            raise ValueError("Release checksum or filename mismatch.")
        files = {}
        for path in package.rglob("*"):
            if path.is_symlink() or path.resolve() != path:
                raise ValueError("Unexpected redirect in package.")
            if path.is_file():
                files[archive.stem + "/" + path.relative_to(package).as_posix()] = path
        with zipfile.ZipFile(archive) as bundle:
            if not files or sorted(bundle.namelist()) != sorted(files):
                raise ValueError("Release contents differ from the package.")
            for name, path in files.items():
                if bundle.getinfo(name).file_size != path.stat().st_size:
                    raise ValueError("Release file size mismatch.")
                with bundle.open(name) as member, path.open("rb") as local:
                    while True:
                        chunk = member.read(1 << 20)
                        if chunk != local.read(1 << 20):
                            raise ValueError("Release file contents differ.")
                        if not chunk:
                            break
        result["detail"] = digest.hexdigest()
    pending = target / "result.json.tmp"
    pending.write_text(json.dumps(result), encoding="utf8")
    if recovered_log is not None:
        recovered_log.replace(target / "run.log")
    pending.replace(target / "result.json")


@contextmanager
def _host_heartbeat(target):
    """A host-only marker for standalone runs, never mounted in the worker."""
    marker = target / "host.running"
    stopped = threading.Event()

    def refresh():
        while not stopped.wait(20):
            try:
                marker.touch()
            except OSError:
                return  # Telemetry must not retry or cancel an inference.

    marker.touch(exist_ok=False)
    thread = threading.Thread(target=refresh, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join()
        marker.unlink(missing_ok=True)


def trial(paper, figure, style, target, preflight=False, *, allow_published_geometry=False):
    target = target.resolve()
    if target.exists():
        raise FileExistsError(str(target))
    commit = git("rev-parse", "HEAD").decode().strip()
    image_id = subprocess.check_output(["docker", "image", "inspect", IMAGE, "--format", "{{.Id}}"]).decode().strip()
    task = ["--preflight"] if preflight else ["react-pipeline", paper, figure, "--case-name", "trial",
                                              "--reference-package", "/app/"+STYLE]
    if allow_published_geometry and not preflight:
        task.append("--allow-published-geometry")
    credentials = {} if preflight else {k: os.environ[k] for k in (
        "OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_BASE_URL", "OPENAI_REASONING_EFFORT",
        "OPENAI_STRICT_MODEL", "OPENAI_HTTPS_PROXY", "OPENAI_DISABLE_PROXY",
        "PAPERPLOT_DOWNLOAD_PROXY") if k in os.environ}
    if not preflight and not credentials.get("OPENAI_API_KEY"):
        raise ValueError("OPENAI_API_KEY is required")
    with tempfile.TemporaryDirectory() as tmp:
        runtime = Path(tmp)
        if os.name != "nt":
            runtime.chmod(0o755)
        files = snapshot(runtime, style, commit)
        (runtime / "jobs").mkdir()
        record = dict(commit=commit, image_id=image_id, task=task, files=files,
                      mounts={"/app":"read-only", "/app/jobs":"empty"}, resume=False)
        if not preflight:
            if (credentials.get("OPENAI_HTTPS_PROXY", "").strip()
                    and credentials.get("OPENAI_DISABLE_PROXY", "").strip().lower() not in ("1", "true", "yes")):
                record["model_https_proxy"] = True
            if credentials.get("PAPERPLOT_DOWNLOAD_PROXY", "").strip():
                record["download_https_proxy"] = True
            record["provider"] = {
                "model": credentials.get("OPENAI_MODEL", "gpt-6.2-sol").strip(),
                "reasoning_effort": credentials.get("OPENAI_REASONING_EFFORT", "high").strip(),
                "verify_response": credentials.get("OPENAI_STRICT_MODEL") == "1",
            }
        # Failed prerequisites must not consume a fresh evaluation slot.
        target.mkdir(parents=True, exist_ok=False)
        jobs = target / "jobs"
        jobs.mkdir()
        if os.name != "nt":
            jobs.chmod(0o777)
        manifest = json.dumps(record, indent=2).encode("utf-8")
        (target / "inputs.json").write_bytes(manifest)
        with _host_heartbeat(target):
            with (target / "run.log").open("xb") as log:
                proc = subprocess.run(command(runtime, jobs, image_id, task,
                                              input_digest=hashlib.sha256(manifest).hexdigest()),
                                      input=(json.dumps(credentials)+"\n").encode(), stdout=log, stderr=log)
            if proc.returncode and (preflight or proc.returncode != 1
                                    or not (jobs / "trial/_work/stage_handoff.json").exists()):
                raise RuntimeError(f"Trial exited {proc.returncode}. See {target / 'run.log'}")
            if preflight:
                return "PREFLIGHT"
            return finish_trial(target, record, proc.returncode)


def finish_trial(target, record, returncode, *, recovered_log=None):
    jobs = target / "jobs"
    work = jobs / "trial/_work"
    report = json.loads((work / "stage_handoff.json").read_bytes())
    progress = json.loads((work / "progress.json").read_bytes())
    status = validate_receipt(record, report, progress)
    if recovered_log is not None and status not in (
            "COMPLETED", "INCOMPLETE", "MAX_STEPS_REACHED", "BLOCKED", "STALLED", "ERROR",
            "QUOTA_EXHAUSTED", "TOKEN_BUDGET_REACHED", "RECOVERABLE"):
        raise RuntimeError("Unknown worker status.")
    with (recovered_log or target / "run.log").open("rb") as log:
        log.seek(max(0, log.seek(0, 2) - 2048))
        expected = f"[PIPELINE DONE] status={status} |".encode()
        if expected not in log.read() or (returncode == 0) != (status == "COMPLETED"):
            raise RuntimeError("Missing final pipeline receipt. Check run.log for an unexpected exit.")
    record_result(target, status, recovered_log=recovered_log)
    return status


def _running_worker(target):
    """Read only selected Docker metadata. Never inspect credentials or invoke the worker."""
    if any(not p.is_file() or p.resolve(strict=True) != p
           for p in (target / "inputs.json", target / "worker.cid", target / "run.log")):
        raise ValueError("A tracked trial with an original host log is required.")
    raw = (target / "inputs.json").read_bytes()
    record = json.loads(raw)
    cid = (target / "worker.cid").read_text("ascii").strip()
    task = record["task"]
    if (not re.fullmatch("[0-9a-f]{64}", cid) or not re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", record["commit"])
            or not re.fullmatch("sha256:[0-9a-f]{64}", record["image_id"])
            or record.get("resume") is not False or record.get("mounts") != {"/app": "read-only", "/app/jobs": "empty"}
            or not isinstance(task, list) or not all(isinstance(arg, str) and arg for arg in task)
            or task[:1] != ["react-pipeline"] or task[3:7] != ["--case-name", "trial", "--reference-package", "/app/"+STYLE]
            or task[7:] not in ([], ["--allow-published-geometry"]) or not isinstance(record.get("provider"), dict)
            or type(record["provider"].get("verify_response")) is not bool):
        raise ValueError("Invalid launch record. Reattachment requires a tracked, fresh trial.")
    fields = ('{"id":{{json .Id}},"name":{{json .Name}},"status":{{json .State.Status}},'
              '"image":{{json .Image}},"mounts":{{json .Mounts}},"cmd":{{json .Config.Cmd}},'
              '"entry":{{json .Config.Entrypoint}},"user":{{json .Config.User}},'
              '"readonly":{{json .HostConfig.ReadonlyRootfs}},"cwd":{{json .Config.WorkingDir}},'
              '"digest":{{json (index .Config.Labels "' + INPUT_LABEL + '")}}}')
    data = json.loads(subprocess.check_output(["docker", "container", "inspect", "--format", fields, cid],
                                              stderr=subprocess.DEVNULL, timeout=30))
    mounts = {m["Destination"]: m for m in data["mounts"] if m["Type"] == "bind"}
    if (data["id"] != cid or data["name"] != "/" + WORKER or data["status"] != "running"
            or data["image"] != record["image_id"] or data["digest"] != hashlib.sha256(raw).hexdigest()
            or data["entry"] or data["cmd"] != ["python", "-Bu", "-c", ENTRY, *task]
            or data["readonly"] is not True or data["cwd"] != "/app" or data["user"] != "10001:10001"
            or len(data["mounts"]) != 2 or set(mounts) != {"/app", "/app/jobs"}
            or mounts["/app"]["RW"] is not False or mounts["/app/jobs"]["RW"] is not True
            or Path(mounts["/app/jobs"]["Source"]).resolve(strict=True) != target / "jobs"):
        raise ValueError("Container, command or mount does not match the original launch.")
    runtime = Path(mounts["/app"]["Source"]).resolve(strict=True)
    files = {}
    for path in runtime.rglob("*"):
        if path.is_symlink() or path.resolve(strict=True) != path:
            raise ValueError("Redirect in the mounted snapshot.")
        if path.is_file():
            name = path.relative_to(runtime).as_posix()
            if name not in record["files"] or (name != STYLE and not permitted(name)):
                raise ValueError("Unexpected runtime file.")
            files[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    if (files != record["files"] or files.get(STYLE) != STYLE_SHA
            or not {"main.py", SKILL+"/SKILL.md", SKILL+"/scripts/new_case.py"} <= files.keys()):
        raise ValueError("Runtime files no longer match the pinned manifest.")
    return cid, record


def _follow_worker(cid, stream):
    """Both Docker clients use the immutable full ID. Terminate only our local reader on error."""
    with subprocess.Popen(["docker", "logs", "--follow", cid], stdout=stream, stderr=subprocess.STDOUT) as follower:
        try:
            code = subprocess.check_output(["docker", "wait", cid], stderr=subprocess.DEVNULL).strip()
            if follower.wait(timeout=45) != 0 or code not in (b"0", b"1"):
                raise RuntimeError("Worker stopped unexpectedly or the log stream was incomplete.")
            return int(code)
        finally:
            if follower.poll() is None:
                follower.kill()


def reattach(target):
    """Observe an orphaned worker without starting another trial or passing credentials."""
    target = target.resolve(strict=True)
    marker = target / "host.running"
    claim = target / "host.reattaching"
    result = target / "result.json"
    with ExitStack() as stack:
        # Serialize the stale-marker check and the new heartbeat, not the entire wait.
        with claim.open("xb"):
            pass
        try:
            if (result.exists() or result.is_symlink() or (target / "result.json.tmp").is_symlink() or marker.is_symlink()
                    or (marker.exists() and time.time() - marker.stat().st_mtime <= 120)):
                raise RuntimeError("A result or recent host heartbeat already exists.")
            cid, record = _running_worker(target)
            marker.unlink(missing_ok=True)
            stack.enter_context(_host_heartbeat(target))
        finally:
            claim.unlink()
        with tempfile.TemporaryDirectory(dir=target) as tmp:
            captured = Path(tmp) / "worker.log"
            with captured.open("xb") as stream:
                code = _follow_worker(cid, stream)
            with captured.open("rb") as stream, (target / "run.log").open("rb") as original:
                for chunk in iter(lambda: original.read(1 << 20), b""):
                    if stream.read(len(chunk)) != chunk:
                        raise RuntimeError("Recovered log does not extend the original stream.")
                stream.seek(0)
                if (sum(line.startswith(b"[PIPELINE DONE] status=") for line in stream) != 1
                        or result.exists() or result.is_symlink()):
                    raise RuntimeError("Missing or ambiguous final receipt.")
            return finish_trial(target, record, code, recovered_log=captured)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--reattach", action="store_true", help="Observe the same live worker after host interruption.")
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--style", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--paper")
    parser.add_argument("--figure")
    parser.add_argument("--allow-published-geometry", action="store_true")
    args = parser.parse_args()
    if args.reattach:
        if not args.output or any((args.build, args.preflight, args.style, args.paper, args.figure,
                                   args.allow_published_geometry)):
            parser.error("Use --reattach with --output only.")
        try:
            print(reattach(args.output))
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError,
                subprocess.SubprocessError, zipfile.BadZipFile):
            parser.error("Could not verify this worker and its receipts. No worker was started or stopped.")
    elif args.build:
        build()
    elif args.output and args.style and (args.preflight or (args.paper and args.figure)):
        print(trial(args.paper, args.figure, args.style, args.output, args.preflight,
                    allow_published_geometry=args.allow_published_geometry))
    else:
        parser.error("Specify --build or --style and --output plus either --preflight or --paper and --figure")
