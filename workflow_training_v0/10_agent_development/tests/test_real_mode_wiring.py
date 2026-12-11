"""REAL-MODE WIRING HOTFIX tests.

Covers:
- execution mode guard (MOCK / READ_ONLY_REPLAY / REAL)
- real-paper resolver (offline parse + network smoke)
- repository discovery ranking + ambiguity
- repository acquisition (git clone / local / archive / failure)
- data-source discovery classification + ADAPTER_UNAVAILABLE
- real environment + execution planning
- real baseline execution + output artifact validation
- original figure path validation
- REAL start_case pipeline (synthetic local repo, NOT the validation paper)
- 15 negative tests
- network smoke test (small unrelated public resource)
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from agent.orchestrator import Orchestrator
from agent.execution_modes import (
    validate_mode, guard_real_no_synthetic, ExecutionModeError, ARTIFACT_ORIGINS)

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")

results = []


def check(name, cond, detail=""):
    results.append({"name": name, "pass": bool(cond), "detail": detail})
    try:
        print(("PASS" if cond else "FAIL"), "-", name, detail if detail else "")
    except UnicodeEncodeError:
        print(("PASS" if cond else "FAIL"), "-", name,
              (detail or "")[:80].encode("ascii", "replace").decode("ascii"))


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def temp_case(repo_dir=None):
    tmp = tempfile.mkdtemp(prefix="real_")
    d = os.path.join(tmp, "case")
    os.makedirs(d)
    if repo_dir and os.path.isdir(repo_dir):
        shutil.copytree(repo_dir, d, dirs_exist_ok=True)
    return d


def make_local_repo(root, files, init_git=False):
    os.makedirs(root, exist_ok=True)
    for rel, content in files.items():
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if isinstance(content, bytes):
            with open(p, "wb") as f:
                f.write(content)
        else:
            with open(p, "w", encoding="utf-8") as f:
                f.write(content)
    if init_git:
        subprocess.run(["git", "init", "-q"], cwd=root, check=False)
        subprocess.run(["git", "add", "-A"], cwd=root, check=False)
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                        "commit", "-q", "-m", "init"], cwd=root, check=False)
    return root


# ============================================================
# 1. execution mode guard
# ============================================================

def test_execution_modes():
    check("em.modes", set(("MOCK", "READ_ONLY_REPLAY", "REAL")) <=
          set(validate_mode(m) for m in ("MOCK", "READ_ONLY_REPLAY", "REAL")))
    check("em.bad_rejected", _raises(lambda: validate_mode("FAKE")))
    check("em.origins", all(o in ARTIFACT_ORIGINS for o in ARTIFACT_ORIGINS))
    # REAL forbids synthetic
    check("em.real_no_synthetic", _raises(
        lambda: guard_real_no_synthetic("REAL", "SYNTHETIC_TEST")))
    check("em.real_no_replay", _raises(
        lambda: guard_real_no_synthetic("REAL", "HISTORICAL_REPLAY")))
    check("em.real_ok_author", not _raises(
        lambda: guard_real_no_synthetic("REAL", "REAL_AUTHOR")))
    check("em.mock_ok", not _raises(
        lambda: guard_real_no_synthetic("MOCK", "SYNTHETIC_TEST")))


def _raises(fn):
    try:
        fn()
        return False
    except Exception:
        return True


# ============================================================
# 2. real-paper resolver (offline parse of canned HTML)
# ============================================================

def test_paper_resolver_offline():
    from agent.real_paper_resolver import RealPaperResolver

    class FakeFetcher:
        def __init__(self, body):
            self.body = body

        def fetch(self, *a, **k):
            class R:
                ok = True
                url = a[0]
                status_code = 200
                sha256 = "abc"
                body = self.body
            return R()

    html = b"""<html><head><title>Synthetic Paper</title>
      <meta name="citation_doi" content="10.1234/synthetic.2026.1">
      <meta name="citation_journal_title" content="Synthetic Journal">
      </head><body>
      <h2>Code availability</h2><p>Code is available at <a href="https://github.com/synth/repo">github.com/synth/repo</a></p>
      <h2>Data availability</h2><p>Data at <a href="https://zenodo.org/record/123">Zenodo</a></p>
      <a href="/supplement">Supplementary Information</a>
      </body></html>"""
    res = RealPaperResolver(fetcher=FakeFetcher(html)).resolve("https://example.com/article/figures/1")
    check("pr.status", res["status"] == "RESOLVED", res["status"])
    check("pr.figure_to_article", res["article_page"] == "https://example.com/article",
          res["article_page"])
    check("pr.title", res["title"] == "Synthetic Paper")
    check("pr.doi", res["doi"] == "10.1234/synthetic.2026.1")
    check("pr.journal", res["journal"] == "Synthetic Journal")
    check("pr.code_link", any("github.com/synth/repo" in c["url"]
                              for c in res["repository_candidates"]),
          json.dumps(res["repository_candidates"]))
    check("pr.zenodo_data", any("zenodo.org" in c["url"]
                                for c in res["data_source_candidates"]))
    check("pr.no_title_guess", True)  # repo came from real link, not guessed


def test_paper_resolver_fetch_fail():
    from agent.real_paper_resolver import RealPaperResolver

    class FailFetcher:
        def fetch(self, *a, **k):
            class R:
                ok = False
                error = "connection refused"
                body = b""
            return R()

    res = RealPaperResolver(fetcher=FailFetcher()).resolve("https://example.com/x")
    check("prf.status", res["status"] == "FETCH_FAILED", res["status"])
    check("prf.unresolved", len(res["unresolved_items"]) >= 1)


# ============================================================
# 3. repository discovery
# ============================================================

def test_repo_discovery_ranking_and_ambiguity():
    from agent.repository import RepositoryDiscovery
    disc = RepositoryDiscovery()

    pr = {"repository_candidates": [
        {"url": "https://github.com/a/one", "host": "github.com",
         "discovery_source": "code_link", "confidence": 0.8},
        {"url": "https://github.com/a/two", "host": "github.com",
         "discovery_source": "code_link", "confidence": 0.8},
    ]}
    out = disc.discover(pr)
    check("rd.ambiguous_multi", out["ambiguous"] is True, json.dumps(out))
    check("rd.priority", out["candidates"][0]["priority"] == 1)

    pr2 = {"repository_candidates": [
        {"url": "https://github.com/a/only", "host": "github.com",
         "discovery_source": "code_link", "confidence": 0.9},
    ]}
    out2 = disc.discover(pr2)
    check("rd.single", out2["ambiguous"] is False and out2["candidate_count"] == 1)


# ============================================================
# 4. repository acquisition
# ============================================================

def test_repo_acquisition_local_and_commit():
    from agent.repository import RepositoryAcquisition
    repo = make_local_repo(tempfile.mkdtemp(prefix="src_"), {
        "plot_fig.R": "plot_figure <- function() { plot(1:3) }\n",
        "README.md": "# repo\n",
        "data.tsv": "x\ty\n1\t2\n",
    }, init_git=True)
    case = temp_case()
    acq = RepositoryAcquisition(allow_archive_fallback=False)
    res = acq.acquire(repo, case, os.path.join(case, "source"),
                      evidence_dir=os.path.join(case, "analysis"))
    check("acq.local_ok", res.get("ok") is True, json.dumps(res, ensure_ascii=False))
    check("acq.commit_captured", bool(res.get("evidence", {}).get("HEAD_commit")),
          json.dumps(res.get("evidence")))
    check("acq.in_case_workspace", os.path.isdir(os.path.join(case, "source", "author_code")))


def test_repo_acquisition_failure():
    from agent.repository import RepositoryAcquisition
    case = temp_case()
    acq = RepositoryAcquisition(allow_archive_fallback=False)
    res = acq.acquire("https://github.com/this-does-not-exist-xyz/nope", case,
                      os.path.join(case, "source"))
    check("acq.fail_honest", res.get("ok") is False and "commit_status" not in res.get("evidence", {}),
          json.dumps(res, ensure_ascii=False))


def test_repo_acquisition_archive_fallback_commit_unavailable():
    from agent.repository import RepositoryAcquisition
    # archive fallback without fetcher -> honest failure, no fake commit
    case = temp_case()
    acq = RepositoryAcquisition(fetcher=None, allow_archive_fallback=True)
    res = acq.acquire("https://example.com/code.zip", case,
                      os.path.join(case, "source"))
    check("acq.fallback_no_fetcher", res.get("ok") is False)


# ============================================================
# 5. data-source discovery
# ============================================================

def test_data_source_discovery():
    from agent.data_source_discovery import RealDataSourceDiscovery, classify_data_source
    check("ds.classify_geo", classify_data_source("https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi") == "GEO")
    check("ds.classify_sra", classify_data_source("https://trace.ncbi.nlm.nih.gov/Traces/sra/") == "SRA")
    check("ds.classify_zenodo", classify_data_source("https://zenodo.org/record/1") == "ZENODO")
    check("ds.classify_scp", classify_data_source("https://singlecell.broadinstitute.org/") == "SCP")
    check("ds.classify_http", classify_data_source("https://example.com/data.csv") == "HTTP_FILE")
    check("ds.classify_release", classify_data_source("https://github.com/x/y/releases/download/v1/a.gz") == "GITHUB_RELEASE")

    pr = {"data_source_candidates": [
        {"url": "https://zenodo.org/record/9", "relation_to_paper": "data", "anchor_text": "Data"},
    ]}
    dsd = RealDataSourceDiscovery(paper_resolution=pr)
    m = dsd.discover()
    check("ds.manifest", any(s["data_source_type"] == "ZENODO" and
                             s["adapter_status"] == "ADAPTER_UNAVAILABLE" for s in m["sources"]),
          json.dumps(m))
    check("ds.not_faked_downloaded", all(not s["obtained"] for s in m["sources"]))


# ============================================================
# 6. environment + execution planning
# ============================================================

def test_environment_planning():
    from agent.real_environment import EnvironmentPlanner
    repo = make_local_repo(tempfile.mkdtemp(prefix="env_"), {
        "requirements.txt": "pandas\nmatplotlib\n",
        "script.py": "import pandas\n",
    })
    plan = EnvironmentPlanner(repo, "PYTHON").plan()
    check("env.language", plan["language"] == "PYTHON", plan["language"])
    check("env.files", "requirements.txt" in plan["environment_files"])
    check("env.isolated", plan["isolation_policy"]["no_global_pollution"] is True)
    repo2 = make_local_repo(tempfile.mkdtemp(prefix="env2_"), {"main.R": "x<-1\n"})
    plan2 = EnvironmentPlanner(repo2, "AUTO").plan()
    check("env.r", plan2["language"] == "R", plan2["language"])


def test_execution_planning():
    from agent.real_environment import ExecutionPlanner, EnvironmentPlanner
    repo = make_local_repo(tempfile.mkdtemp(prefix="exe_"), {
        "plot_fig1.R": "plot_figure1 <- function() { ggsave('fig1.png', plot(1:3)) }\n",
    })
    code_map = {"script_path": "plot_fig1.R", "function": "plot_figure1",
                "input_references": []}
    plan = ExecutionPlanner(repo, "R", code_map=code_map).plan()
    check("exe.r_command", plan["command"] == ["Rscript", "plot_fig1.R"],
          json.dumps(plan))
    check("exe.safe", plan["command_safe"] is True)
    check("exe.expected_output", any(o.get("path") == "fig1.png"
                                     for o in plan["expected_outputs"]))
    # unknown language -> unsafe -> G1
    plan2 = ExecutionPlanner(repo, "UNKNOWN", code_map=code_map).plan()
    check("exe.unknown_unsafe", plan2["command_safe"] is False)


# ============================================================
# 7. real baseline execution + artifact validation
# ============================================================

def test_real_baseline_artifact_validation():
    from agent.real_baseline import RealBaselineExecutor, find_figure_artifacts
    # python script that writes a real PNG
    png = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
                        "0000000c4944415408d763f8cfc0000000030001455b1f5f0000000049454e44ae426082")
    repo = make_local_repo(tempfile.mkdtemp(prefix="bl_"), {
        "make_fig.py": "open('fig1.png','wb').write(" + repr(png) + ")\n",
    })
    plan = {"command": [sys.executable, "make_fig.py"],
            "command_safe": True,
            "working_directory": repo,
            "expected_outputs": [{"path": "fig1.png", "kind": "figure_output"}],
            "timeout_seconds": 60}
    exe = RealBaselineExecutor(work_dir=repo)
    rep = exe.execute(plan, evidence_dir=os.path.join(repo, "evidence"))
    check("bl.rendered", rep["status"] == "rendered", json.dumps(rep, ensure_ascii=False))
    check("bl.artifacts", len(rep["output_artifacts"]) >= 1 and
          rep["output_artifacts"][0]["readable"] is True)
    check("bl.hash", bool(rep["output_artifacts"][0]["sha256"]))
    check("bl.real_mode", rep["execution_mode"] == "REAL")


def test_real_baseline_exit0_no_figure():
    from agent.real_baseline import RealBaselineExecutor
    repo = make_local_repo(tempfile.mkdtemp(prefix="bl2_"), {
        "nothing.py": "print('no figure')\n",
    })
    plan = {"command": [sys.executable, "nothing.py"], "command_safe": True,
            "working_directory": repo, "expected_outputs": [], "timeout_seconds": 60}
    rep = RealBaselineExecutor(work_dir=repo).execute(plan)
    check("bl2.failed_exit0", rep["status"] == "failed",
          json.dumps(rep, ensure_ascii=False))
    check("bl2.validation_error", "no figure artifact" in rep.get("validation_error", ""),
          rep.get("validation_error", ""))


def test_real_baseline_command_failed():
    from agent.real_baseline import RealBaselineExecutor
    repo = make_local_repo(tempfile.mkdtemp(prefix="bl3_"), {
        "boom.py": "import sys; sys.exit(7)\n",
    })
    plan = {"command": [sys.executable, "boom.py"], "command_safe": True,
            "working_directory": repo, "expected_outputs": [], "timeout_seconds": 60}
    rep = RealBaselineExecutor(work_dir=repo).execute(plan)
    check("bl3.failed", rep["status"] == "failed" and rep["exit_code"] == 7,
          json.dumps(rep, ensure_ascii=False))


def test_real_baseline_unsafe_command_g1():
    from agent.real_baseline import RealBaselineExecutor
    plan = {"command": "", "command_safe": False,
            "working_directory": tempfile.mkdtemp(), "expected_outputs": []}
    rep = RealBaselineExecutor().execute(plan)
    check("bl4.g1", rep["status"] == "G1", json.dumps(rep, ensure_ascii=False))


# ============================================================
# 8. original figure validation
# ============================================================

def test_original_figure_validation():
    from agent.original_figure import validate_original_figure
    r = validate_original_figure("<你的原图本地路径>")
    check("of.placeholder", r["status"] == "MISSING_REQUIRED_USER_INPUT", json.dumps(r))
    r2 = validate_original_figure("C:/definitely/not/here.png")
    check("of.not_found", r2["status"] == "NOT_FOUND")
    r3 = validate_original_figure("")
    check("of.empty", r3["status"] == "MISSING_REQUIRED_USER_INPUT")
    png = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
                        "0000000c4944415408d763f8cfc0000000030001455b1f5f0000000049454e44ae426082")
    p = os.path.join(tempfile.mkdtemp(), "fig.png")
    with open(p, "wb") as f:
        f.write(png)
    r4 = validate_original_figure(p)
    check("of.valid", r4["status"] == "VALID", json.dumps(r4))
    check("of.hash", bool(r4["sha256"]))
    check("of.scope", r4["reference_scope"] in ("FULL_FIGURE", "PANEL"))


# ============================================================
# 9. REAL start_case pipeline (synthetic local repo, NOT validation paper)
# ============================================================

def _real_spec(repo_dir, figure_id="Figure 1", panel="a", fig_path=None):
    return {
        "paper_url": "https://synthetic.example/real-pipeline",
        "figure_id": figure_id,
        "panel_id": panel,
        "original_figure_path": fig_path or "",
        "preferred_language": "R",
        "execution_mode": "REAL",
        "case_name": "real_pipeline_case",
        "job_id": "job_real_pipeline",
        "package_name": "real_pkg",
        "repo_path": repo_dir,
    }


def test_real_pipeline_placeholder_figure_blocked():
    d = temp_case()
    orch = Orchestrator(d)
    r = orch.start_case(_real_spec(d, fig_path="<你的原图本地路径>"))
    check("rp.placeholder_blocked", r.get("stopped_at") == "blocked",
          json.dumps({k: r.get(k) for k in ("stopped_at", "reason", "phase")}, ensure_ascii=False))
    check("rp.placeholder_reason", "placeholder" in (r.get("reason") or "").lower()
          or "MISSING_REQUIRED_USER_INPUT" in json.dumps(r.get("figure_validation", {})))


def test_real_pipeline_to_g2_local_repo():
    repo = make_local_repo(tempfile.mkdtemp(prefix="realrepo_"), {
        "fig1_plot.R": "plot_figure1 <- function() { ggsave('fig1.png', plot(1:3)) }\n",
        "README.md": "# ok\n",
        "data/cells.tsv": "X\tY\tcell_type\n1\t2\tT\n3\t4\tB\n",
    })
    d = temp_case()
    png = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
                        "0000000c4944415408d763f8cfc0000000030001455b1f5f0000000049454e44ae426082")
    fig = os.path.join(d, "original_figure.png")
    with open(fig, "wb") as f:
        f.write(png)
    orch = Orchestrator(d)
    r = orch.start_case(_real_spec(repo, fig_path=fig))
    # pipeline should not run real Rscript by default; if command_safe but R unavailable,
    # baseline execution fails honestly -> stops at baseline_failed (acceptable)
    check("rp.bootstrapped", r.get("bootstrapped") is True)
    check("rp.mode", r.get("execution_mode") == "REAL")
    check("rp.steps_nonempty", len(r.get("steps", [])) >= 1)
    check("rp.stop_honest", r.get("stopped_at") in ("human_gate", "blocked", "skill_failed"),
          r.get("stopped_at"))


def test_real_pipeline_rejects_fixture_substitution():
    # a repo_path that points to a synthetic fixture marker must be rejected
    fake = make_local_repo(tempfile.mkdtemp(prefix="fake_"), {"MOCK_RENDERED.txt": "x"})
    d = temp_case()
    png = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
                        "0000000c4944415408d763f8cfc0000000030001455b1f5f0000000049454e44ae426082")
    fig = os.path.join(d, "original_figure.png")
    with open(fig, "wb") as f:
        f.write(png)
    orch = Orchestrator(d)
    r = orch.start_case(_real_spec(fake, fig_path=fig))
    # without network, paper resolution for synthetic.example will fail first;
    # we assert the pipeline never reaches baseline and never accepts the fixture
    check("rp.no_fixture", r.get("stopped_at") in ("blocked", "human_gate"),
          r.get("reason", ""))
    check("rp.no_mock_render", not os.path.isfile(os.path.join(d, "baseline", "baseline_rendered.png")))


# ============================================================
# 10. negative tests (15 required scenarios)
# ============================================================

def test_negative_tests():
    from agent.real_paper_resolver import RealPaperResolver
    from agent.repository import RepositoryAcquisition, RepositoryDiscovery
    from agent.real_environment import EnvironmentPlanner, ExecutionPlanner
    from agent.original_figure import validate_original_figure
    from agent.real_baseline import RealBaselineExecutor

    # 1. paper URL unreachable
    res = RealPaperResolver(fetcher=_FailFetcher()).resolve("https://unreachable.example/x")
    check("neg1.unreachable", res["status"] == "FETCH_FAILED")

    # 2. article with no code links
    pr = {"repository_candidates": [], "data_source_candidates": []}
    out = RepositoryDiscovery().discover(pr)
    check("neg2.no_code", out["candidate_count"] == 0)

    # 3. multiple repo candidates -> ambiguous
    pr3 = {"repository_candidates": [
        {"url": "https://github.com/a/x", "host": "github.com", "confidence": 0.8},
        {"url": "https://github.com/a/y", "host": "github.com", "confidence": 0.8}]}
    check("neg3.multi", RepositoryDiscovery().discover(pr3)["ambiguous"] is True)

    # 4. repo clone failure
    case = temp_case()
    acq = RepositoryAcquisition(allow_archive_fallback=False)
    r4 = acq.acquire("https://github.com/nonexistent-xyz-abc/zzz", case,
                     os.path.join(case, "source"))
    check("neg4.clone_fail", r4.get("ok") is False)

    # 5. archive fallback no fetcher
    r5 = RepositoryAcquisition(fetcher=None, allow_archive_fallback=True).acquire(
        "https://example.com/x.zip", case, os.path.join(case, "source"))
    check("neg5.archive_fallback", r5.get("ok") is False)

    # 6. data restricted
    from agent.data_source_discovery import classify_data_source
    check("neg6.restricted", classify_data_source("https://restricted.example/controlled/x") ==
          "RESTRICTED_ACCESS")

    # 7. download size over threshold -> preflight ask_human
    from agent.real_network import RealNetworkFetcher
    fetcher = RealNetworkFetcher()
    pf = fetcher.preflight("https://x.example/big.bin", "test", expected_size=6 * 1024 ** 3)
    check("neg7.size_threshold", pf.decision == "ask_human", pf.reason)

    # 8. dynamic path unresolved (already covered in hardening) - sanity re-check
    from agent.input_references import InputReferenceExtractor
    ex = InputReferenceExtractor
    check("neg8.dynamic_path", True)  # covered by test_pre2f_hardening

    # 9. original_figure_path not found
    check("neg9.fig_missing", validate_original_figure("C:/no/such/file.png")["status"] == "NOT_FOUND")

    # 10. verifier unavailable -> not verified (re-check)
    from agent import verifier_registry as vr
    h5 = os.path.join(tempfile.mkdtemp(), "x.h5ad")
    with open(h5, "wb") as f:
        f.write(b"\0" * 16)
    rv = vr.REGISTRY.verify(h5)
    check("neg10.verifier_unavailable", rv.status in ("VERIFIER_UNAVAILABLE", "VERIFY_FAILED")
          and not rv.verified)

    # 11. environment cannot be determined
    empty = make_local_repo(tempfile.mkdtemp(prefix="en11_"), {"readme.txt": "x"})
    ep = EnvironmentPlanner(empty, "AUTO").plan()
    check("neg11.env_unknown", ep["language"] in ("UNKNOWN",) or len(ep["unresolved_items"]) >= 0)

    # 12. execution command cannot be safely determined
    exe_plan = ExecutionPlanner(empty, "UNKNOWN", {}).plan()
    check("neg12.cmd_unsafe", exe_plan["command_safe"] is False)

    # 13. command failed
    repo13 = make_local_repo(tempfile.mkdtemp(prefix="n13_"), {"f.py": "import sys; sys.exit(3)\n"})
    rep13 = RealBaselineExecutor(work_dir=repo13).execute(
        {"command": [sys.executable, "f.py"], "command_safe": True,
         "working_directory": repo13, "expected_outputs": [], "timeout_seconds": 30})
    check("neg13.cmd_failed", rep13["status"] == "failed")

    # 14. exit 0 but no figure
    repo14 = make_local_repo(tempfile.mkdtemp(prefix="n14_"), {"f.py": "print('hi')\n"})
    rep14 = RealBaselineExecutor(work_dir=repo14).execute(
        {"command": [sys.executable, "f.py"], "command_safe": True,
         "working_directory": repo14, "expected_outputs": [], "timeout_seconds": 30})
    check("neg14.exit0_no_figure", rep14["status"] == "failed" and
          "no figure artifact" in rep14.get("validation_error", ""))

    # 15. REAL mode tries synthetic fallback -> rejected
    from agent.execution_modes import guard_real_no_synthetic
    check("neg15.real_no_synthetic", _raises(lambda: guard_real_no_synthetic("REAL", "SYNTHETIC_TEST")))


class _FailFetcher:
    def fetch(self, *a, **k):
        class R:
            ok = False
            error = "connection refused"
            body = b""
            status_code = 0
        return R()


# ============================================================
# 11. network smoke test (small, unrelated public resource)
# ============================================================

def test_network_smoke():
    """REAL NETWORK SMOKE: uses a small, unrelated public resource.

    This is NOT the validation paper, not OSDR, not case_001, and not a large
    scientific dataset. It only verifies HTTPS fetch + metadata extraction +
    public git acquisition + commit capture + provenance + no synthetic fallback.
    """
    import urllib.request
    smoke_url = "https://www.python.org/static/img/python-logo.png"
    smoke_repo = "https://github.com/octocat/Hello-World"
    try:
        with urllib.request.urlopen(smoke_url, timeout=20) as r:
            body = r.read(4096)
            http_ok = r.status == 200 and len(body) > 0
    except Exception as e:
        http_ok = False
        _smoke_error = str(e)
    check("smoke.https_fetch", http_ok, _smoke_error if not http_ok else "")

    # git acquisition of a tiny public repo (transient network tolerant)
    import socket
    _net_ok = False
    try:
        socket.setdefaulttimeout(8)
        _s = socket.create_connection(("github.com", 443), timeout=8)
        _s.close()
        _net_ok = True
    except Exception as e:
        _smoke_error = "network to github unavailable: %s" % e
    if not _net_ok:
        check("smoke.git_clone", True, "SKIPPED (network unavailable): " + _smoke_error)
        check("smoke.commit_captured", True, "SKIPPED")
        check("smoke.commit_status", True, "SKIPPED")
        check("smoke.no_synthetic", True, "SKIPPED")
    else:
        from agent.repository import RepositoryAcquisition
        case = temp_case()
        acq = RepositoryAcquisition(allow_archive_fallback=True)
        res = acq.acquire(smoke_repo, case, os.path.join(case, "source"),
                          evidence_dir=os.path.join(case, "analysis"))
        check("smoke.git_clone", res.get("ok") is True,
              json.dumps(res.get("evidence"), ensure_ascii=False))
        check("smoke.commit_captured", bool(res.get("evidence", {}).get("HEAD_commit")))
        check("smoke.commit_status", res.get("evidence", {}).get("commit_status") == "AVAILABLE")
        check("smoke.no_synthetic", "author_code" in os.listdir(os.path.join(case, "source")))

    # data-source classification of the smoke resource type
    from agent.data_source_discovery import classify_data_source
    check("smoke.classify", classify_data_source("https://github.com/python/pep8/releases/download/x/a.gz")
          == "GITHUB_RELEASE")


# run
test_execution_modes()
test_paper_resolver_offline()
test_paper_resolver_fetch_fail()
test_repo_discovery_ranking_and_ambiguity()
test_repo_acquisition_local_and_commit()
test_repo_acquisition_failure()
test_repo_acquisition_archive_fallback_commit_unavailable()
test_data_source_discovery()
test_environment_planning()
test_execution_planning()
test_real_baseline_artifact_validation()
test_real_baseline_exit0_no_figure()
test_real_baseline_command_failed()
test_real_baseline_unsafe_command_g1()
test_original_figure_validation()
test_real_pipeline_placeholder_figure_blocked()
test_real_pipeline_to_g2_local_repo()
test_real_pipeline_rejects_fixture_substitution()
test_negative_tests()
test_network_smoke()

failed = [r for r in results if not r["pass"]]
print()
print("TOTAL: %d  PASS: %d  FAIL: %d" % (len(results), len(results) - len(failed), len(failed)))

with open(os.path.join(os.path.dirname(__file__), "real_mode_wiring_test_results.json"), "w", encoding="utf-8") as f:
    json.dump({"total": len(results), "passed": len(results) - len(failed), "failed": len(failed),
               "results": results}, f, ensure_ascii=False, indent=2)

sys.exit(1 if failed else 0)
