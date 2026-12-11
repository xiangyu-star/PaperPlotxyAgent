import hashlib
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from tools.controlled_command_runner import ControlledCommandRunner
from tools.hash_evidence_verifier import HashEvidenceVerifier
from tools.download_provenance_control import DownloadProvenanceControl
from tools.r_python_environment import PythonEnvironment, REnvironment

results = []


def _safe(s):
    try:
        s.encode("ascii")
        return s
    except UnicodeEncodeError:
        return s.encode("ascii", "replace").decode("ascii")


def check(name, cond, detail=""):
    results.append({"name": name, "pass": bool(cond), "detail": detail})
    print(("PASS" if cond else "FAIL"), "-", name, _safe(detail) if detail else "")


def tempdir(prefix):
    return tempfile.mkdtemp(prefix=prefix)


def test_runner_success():
    d = tempdir("tools_run_")
    runner = ControlledCommandRunner(timeout_seconds=30)
    r = runner.run([sys.executable, "-c", "print('hello stdout')"],
                   evidence_dir=d, run_id="s1")
    check("run.ok", r.ok, json.dumps(r.to_dict(), ensure_ascii=False))
    check("run.exit0", r.exit_code == 0)
    check("run.notimeout", not r.timed_out)
    check("run.runtime", isinstance(r.runtime_seconds, float) and r.runtime_seconds >= 0)
    check("run.stdout_ev", os.path.isfile(os.path.join(d, "s1.stdout.log")))
    check("run.run_json", os.path.isfile(os.path.join(d, "s1.run.json")))
    check("run.evidence_paths", len(r.evidence_paths) >= 2)
    with open(os.path.join(d, "s1.stdout.log"), "r", encoding="utf-8") as f:
        check("run.stdout_content", "hello stdout" in f.read())
    with open(os.path.join(d, "s1.run.json"), "r", encoding="utf-8") as f:
        rep = json.load(f)
    check("run.json_has_exit", rep.get("exit_code") == 0)
    check("run.json_has_runtime", "runtime_seconds" in rep)


def test_runner_failure():
    d = tempdir("tools_fail_")
    runner = ControlledCommandRunner(timeout_seconds=30)
    r = runner.run([sys.executable, "-c",
                    "import sys; print('oops', file=sys.stderr); sys.exit(3)"],
                   evidence_dir=d, run_id="f1")
    check("fail.ok_false", not r.ok)
    check("fail.exit3", r.exit_code == 3)
    check("fail.reason", r.failed_reason == "exit_code=3", r.failed_reason)
    check("fail.stderr_ev", os.path.isfile(os.path.join(d, "f1.stderr.log")))
    with open(os.path.join(d, "f1.stderr.log"), "r", encoding="utf-8") as f:
        check("fail.stderr_content", "oops" in f.read())


def test_runner_timeout():
    d = tempdir("tools_timeout_")
    runner = ControlledCommandRunner(timeout_seconds=30)
    r = runner.run([sys.executable, "-c", "import time; time.sleep(30)"],
                   evidence_dir=d, timeout_seconds=1, run_id="t1")
    check("timeout.timed_out", r.timed_out)
    check("timeout.ok_false", not r.ok)
    check("timeout.reason", "timeout" in (r.failed_reason or ""), r.failed_reason)


def test_runner_not_found():
    d = tempdir("tools_nf_")
    runner = ControlledCommandRunner(timeout_seconds=30)
    r = runner.run(["definitely_not_a_real_cmd_xyz_123"], evidence_dir=d, run_id="n1")
    check("nf.ok_false", not r.ok)
    check("nf.reason", "OSError" in (r.failed_reason or ""), r.failed_reason)


def test_verifier_existing():
    d = tempdir("tools_hash_")
    target = os.path.join(d, "sample.bin")
    content = b"hello evidence world"
    with open(target, "wb") as f:
        f.write(content)
    verifier = HashEvidenceVerifier()
    ev = verifier.verify(target, evidence_dir=d, name="sample")
    check("hash.exists", ev.exists)
    check("hash.size", ev.size_bytes == len(content))
    check("hash.sha_len", len(ev.sha256) == 64)
    expected = hashlib.sha256(content).hexdigest()
    check("hash.sha_value", ev.sha256 == expected)
    check("hash.evidence_file", os.path.isfile(os.path.join(d, "sample.evidence.json")))
    ev2 = verifier.verify(target)
    check("hash.deterministic", ev2.sha256 == expected)
    with open(os.path.join(d, "sample.evidence.json"), "r", encoding="utf-8") as f:
        rep = json.load(f)
    check("hash.evidence_fields", rep.get("size_bytes") == len(content)
          and rep.get("sha256") == expected)


def test_verifier_missing():
    d = tempdir("tools_hash_miss_")
    verifier = HashEvidenceVerifier()
    ev = verifier.verify(os.path.join(d, "missing.bin"), evidence_dir=d, name="missing")
    check("hash_miss.exists_false", not ev.exists)
    check("hash_miss.sha_empty", ev.sha256 == "")


def test_download_small_ok():
    d = tempdir("tools_dl_small_")
    dlc = DownloadProvenanceControl()
    p = dlc.preflight("https://example.com/mock/data.tsv", "author_repo",
                      expected_size_bytes=1000, evidence_dir=d, run_id="dl1")
    check("dl.ok", p.decision == "ok", p.reason)
    check("dl.not_single", not p.exceeds_single)
    check("dl.not_total", not p.exceeds_total)
    check("dl.evidence", os.path.isfile(os.path.join(d, "dl1.preflight.json")))
    check("dl.log", os.path.isfile(os.path.join(d, "download_provenance.jsonl")))


def test_download_single_large():
    d = tempdir("tools_dl_big_")
    dlc = DownloadProvenanceControl()
    p = dlc.preflight("https://example.com/mock/big.bam", "external",
                      expected_size_bytes=6 * 1024 ** 3, evidence_dir=d, run_id="dl2")
    check("dlbig.exceeds_single", p.exceeds_single)
    check("dlbig.ask_human", p.decision == "ask_human")
    check("dlbig.reason", "threshold" in (p.reason or ""), p.reason)


def test_download_total_large():
    d = tempdir("tools_dl_total_")
    dlc = DownloadProvenanceControl()
    p = dlc.preflight("https://example.com/mock/a.bam", "external",
                      expected_size_bytes=2 * 1024 ** 3, evidence_dir=d,
                      run_id="dl3", total_pending_bytes=19 * 1024 ** 3)
    check("dltotal.exceeds_total", p.exceeds_total)
    check("dltotal.ask_human", p.decision == "ask_human")
    check("dltotal.not_single", not p.exceeds_single)


def test_download_record():
    d = tempdir("tools_dl_rec_")
    dlc = DownloadProvenanceControl()
    e = dlc.record("https://example.com/mock/data.h5ad", "zenodo", expected_size_bytes=500,
                   evidence_dir=d, run_id="dl4", status="planned")
    check("dlrec.provenance", os.path.isfile(os.path.join(d, "download_provenance.json")))
    with open(os.path.join(d, "download_provenance.jsonl"), "r", encoding="utf-8") as f:
        lines = [json.loads(l) for l in f if l.strip()]
    check("dlrec.logged", len(lines) == 1 and lines[0]["url"].endswith("data.h5ad"))
    check("dlrec.entry_url", e.url == "https://example.com/mock/data.h5ad")


def test_python_env():
    d = tempdir("tools_pyenv_")
    env = PythonEnvironment()
    snap = env.snapshot(evidence_dir=d)
    check("pyenv.version", bool(snap.get("python_version")))
    check("pyenv.executable", bool(snap.get("executable")) and os.path.isfile(snap["executable"]))
    check("pyenv.platform", bool(snap.get("platform")))
    check("pyenv.packages_dict", isinstance(snap.get("packages"), dict))
    check("pyenv.evidence", os.path.isfile(os.path.join(d, "python_environment.json")))
    check("pyenv.has_stdlib", any(k.lower() in ("pip", "setuptools") or "pip" in k.lower()
                                  for k in snap.get("packages", {})))


def test_r_env_data():
    d = tempdir("tools_renv_data_")
    env = REnvironment()
    snap = env.snapshot(evidence_dir=d, data={"version": "4.3.2",
                                              "packages": {"ggplot2": "3.5.0"}})
    check("renv_data.evidence", os.path.isfile(os.path.join(d, "r_environment.json")))
    check("renv_data.version", snap["r"].get("version") == "4.3.2")
    check("renv_data.packages", snap["r"].get("packages", {}).get("ggplot2") == "3.5.0")


def test_r_env_bad_rscript():
    d = tempdir("tools_renv_miss_")
    env = REnvironment()
    snap = env.snapshot(evidence_dir=d, rscript="definitely_not_rscript_xyz")
    check("renv_miss.available_false", snap["r"].get("available") is False)
    check("renv_miss.evidence", os.path.isfile(os.path.join(d, "r_environment.json")))


test_runner_success()
test_runner_failure()
test_runner_timeout()
test_runner_not_found()
test_verifier_existing()
test_verifier_missing()
test_download_small_ok()
test_download_single_large()
test_download_total_large()
test_download_record()
test_python_env()
test_r_env_data()
test_r_env_bad_rscript()

failed = [r for r in results if not r["pass"]]
print()
print("TOTAL: %d  PASS: %d  FAIL: %d" % (len(results), len(results) - len(failed), len(failed)))

with open(os.path.join(os.path.dirname(__file__), "shared_tools_test_results.json"), "w", encoding="utf-8") as f:
    json.dump({"total": len(results), "passed": len(results) - len(failed), "failed": len(failed),
               "results": results}, f, ensure_ascii=False, indent=2)

sys.exit(1 if failed else 0)
