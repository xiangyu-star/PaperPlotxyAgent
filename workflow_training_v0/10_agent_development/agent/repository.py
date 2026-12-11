"""Real repository discovery + acquisition.

Discovery: rank candidates from paper_resolution (code-availability links,
methods/supplement links, article anchors, Zenodo, official project page,
web/search fallback). Never default to the first GitHub candidate; multiple
strong candidates that cannot be uniquely resolved -> G1.

Acquisition: prefer safe git clone into case/source; archive/zip fallback with
commit_status=UNAVAILABLE (never fake a commit). All real repos live in the
case workspace; author repo content is never modified.
"""

import datetime
import hashlib
import os
import re
import shutil
import subprocess
import tempfile

_REPO_HOSTS = ("github.com", "gitlab.com", "bitbucket.org", "codeberg.org", "gitlab.")


def _now():
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _git(*args, timeout=120, cwd=None):
    return subprocess.run(["git"] + list(args), capture_output=True, text=True,
                          timeout=timeout, cwd=cwd)


class RepositoryDiscovery:
    def __init__(self, fetcher=None):
        self.fetcher = fetcher

    def discover(self, paper_resolution, evidence_dir=None, search=None):
        """Return ranked repository candidates."""
        pr = paper_resolution or {}
        candidates = []

        # 1. direct code-availability links (already collected by resolver)
        for c in pr.get("repository_candidates") or []:
            c = dict(c)
            c["priority"] = 1
            candidates.append(c)

        # 2. methods/supplement links + source data links that look like repos
        for link in (pr.get("supplementary_links") or []) + (pr.get("source_data_links") or []):
            url = link.get("url", "")
            if _is_repo_url(url):
                candidates.append({
                    "url": url, "host": _host(url), "discovery_source": "supplement_link",
                    "anchor_text": link.get("anchor_text", ""),
                    "surrounding_evidence": link.get("anchor_text", ""),
                    "relation_to_paper": "supplement_code",
                    "repository_type": "GIT_REPOSITORY" if _is_git_host(url)
                    else "CODE_ARCHIVE", "confidence": 0.6, "priority": 2,
                })

        # 3. article anchor links on page (generic anchor discovery)
        for a in pr.get("evidence") or []:
            pass  # anchors are embedded in candidates above

        # 4. Zenodo / software archive associations
        for c in pr.get("data_source_candidates") or []:
            url = c.get("url", "")
            host = _host(url)
            if "zenodo.org" in host:
                candidates.append({
                    "url": url, "host": host, "discovery_source": "data_source_link",
                    "anchor_text": c.get("anchor_text", ""),
                    "surrounding_evidence": c.get("anchor_text", ""),
                    "relation_to_paper": "software_archive",
                    "repository_type": "ZENODO_ARCHIVE", "confidence": 0.7, "priority": 4,
                })

        # 5. official project page: only from real links already found; do NOT guess
        # 6. web/search fallback: only when explicitly enabled and with source evidence
        if search and not candidates:
            for s in self._search_candidates(search, evidence_dir=evidence_dir):
                candidates.append(s)

        ranked = sorted(candidates, key=lambda c: (c.get("priority", 9),
                                                   -float(c.get("confidence", 0))))

        # ambiguity: multiple strong candidates (confidence>=0.6) that can't be unified
        strong = [c for c in ranked if float(c.get("confidence", 0)) >= 0.6]
        unique_urls = {c["url"] for c in strong if c.get("url")}
        ambiguous = len(unique_urls) > 1

        # ---- repository role classification + disambiguation before G1 ----
        # When several strong candidates remain, do a content probe (README +
        # repo tree via GitHub API) to classify each repo's role for the target
        # figure. A single clear FIGURE_REPRODUCTION winner resolves the case;
        # otherwise the role assessments are attached as evidence for G1.
        disambiguation = self._disambiguate(strong, evidence_dir=evidence_dir)
        if disambiguation.get("resolved"):
            winner = disambiguation["winner"]
            ranked = [winner] + [c for c in ranked if c["url"] != winner["url"]]
            ambiguous = False
            note = "role classification selected %s (%s)" % (
                winner.get("url"), winner.get("role", ""))

        return {
            "candidates": ranked,
            "ambiguous": ambiguous,
            "candidate_count": len(ranked),
            "strong_candidate_count": len(strong),
            "disambiguation": disambiguation,
            "note": ("multiple strong candidates; G1 needed" if ambiguous
                     else note if disambiguation.get("resolved")
                     else "candidates ranked; proceed to acquisition"),
        }

    def _disambiguate(self, candidates, evidence_dir=None):
        """Content-probe strong candidates and pick a figure-reproduction winner.

        Uses the GitHub API (unauthenticated) to read each candidate's README +
        top-level tree, then classifies role via repository_role vocabulary.
        Only returns resolved=True when exactly one candidate is classified as a
        figure-reproduction/mixed repo and the rest are data/method-only.
        """
        result = {"resolved": False, "winner": None, "assessments": []}
        if not candidates:
            return result
        assessments = []
        for c in candidates:
            url = c.get("url", "")
            probe = self._probe_github(url, evidence_dir=evidence_dir)
            assessments.append({"url": url, "probe": probe})
            if probe.get("role"):
                cc = dict(c)
                cc["role"] = probe["role"]
                cc["role_confidence"] = probe.get("confidence", 0.0)
                cc["role_evidence"] = probe.get("evidence", {})
                assessments[-1]["candidate"] = cc
        if not assessments:
            return result

        def fit(c):
            return 1 if c.get("role") in ("FIGURE_REPRODUCTION_REPOSITORY",
                                          "MIXED_REPOSITORY") else 0

        fit_ok = [a for a in assessments if fit(a.get("candidate", {}))]
        if len(fit_ok) == 1 and len(assessments) > 1:
            result["resolved"] = True
            result["winner"] = fit_ok[0]["candidate"]
        result["assessments"] = assessments
        return result

    def _probe_github(self, url, evidence_dir=None):
        """Read README + tree from a github repo via API (content evidence only)."""
        from urllib.parse import urlparse
        probe = {"role": "", "confidence": 0.0, "evidence": {}, "error": ""}
        host = urlparse(url).netloc.lower()
        if "github.com" not in host:
            probe["error"] = "not a github.com candidate; skip probe"
            return probe
        parts = [p for p in urlparse(url).path.split("/") if p]
        if len(parts) < 2:
            probe["error"] = "cannot parse github path"
            return probe
        owner, repo = parts[0], parts[1]
        repo = repo.rstrip(".git")
        api_repo = "https://api.github.com/repos/%s/%s" % (owner, repo)
        try:
            import requests
            headers = {"User-Agent": "PaperPlotxyAgent/0.1",
                       "Accept": "application/vnd.github+json"}
            r = requests.get(api_repo, headers=headers, timeout=30)
            if r.status_code != 200:
                probe["error"] = "repo api status %d" % r.status_code
                return probe
            meta = r.json()
            default_branch = meta.get("default_branch", "main")
            # read README
            readme = ""
            for rname in ("README.md", "README.rst", "README", "readme.md"):
                rr = requests.get("%s/readme/%s" % (api_repo, rname),
                                  headers=headers, timeout=30)
                if rr.status_code == 200 and rr.json().get("content"):
                    import base64
                    try:
                        readme = base64.b64decode(rr.json()["content"])
                        readme = readme.decode("utf-8", "replace")
                    except Exception:
                        readme = ""
                    break
            # top-level tree
            tree = []
            tr = requests.get("%s/git/trees/%s?recursive=0"
                              % (api_repo, default_branch), headers=headers, timeout=30)
            if tr.status_code == 200:
                tree = [t.get("path", "") for t in tr.json().get("tree", [])]
        except Exception as e:
            probe["error"] = "probe exception: %s" % e
            return probe

        text = (readme + "\n" + "\n".join(tree)).lower()
        import re as _re
        figure_hits = len(_re.findall(r"\bfig(?:ure)?[_\s-]?\d+[a-z]?\b|panel\s*[a-z]",
                                      text))
        script_hits = sum(1 for p in tree if p.endswith((".R", ".r", ".py", ".rmd",
                                                         ".ipynb")))
        data_hits = sum(1 for p in tree if "data" in p.lower())
        method_hits = sum(1 for w in ("method", "algorithm", "implementation",
                                      "compute", "regression", "enrichment")
                          if w in text)
        plot_hits = sum(1 for w in ("plot", "figure", "ggsave", "savefig",
                                    "manhattan", "visual")
                        if w in text)

        evidence = {
            "default_branch": default_branch,
            "readme_present": bool(readme),
            "top_level_entries": tree[:40],
            "figure_token_hits": figure_hits,
            "script_file_hits": script_hits,
            "data_dir_hits": data_hits,
            "method_word_hits": method_hits,
            "plot_word_hits": plot_hits,
        }
        if figure_hits >= 2 or (script_hits >= 3 and plot_hits >= 2):
            role = "FIGURE_REPRODUCTION_REPOSITORY"
            confidence = 0.8
        elif method_hits >= 3 and script_hits >= 2 and plot_hits == 0:
            role = "METHOD_IMPLEMENTATION_REPOSITORY"
            confidence = 0.7
        elif (figure_hits >= 1 and method_hits >= 2):
            role = "MIXED_REPOSITORY"
            confidence = 0.6
        elif data_hits >= 2 and script_hits == 0:
            role = "DATA_OR_RESULTS_REPOSITORY"
            confidence = 0.5
        else:
            role = "UNRESOLVED"
            confidence = 0.0
        probe["role"] = role
        probe["confidence"] = confidence
        probe["evidence"] = evidence
        return probe

    def _search_candidates(self, query, evidence_dir=None):
        """Search fallback: only used when enabled; returns candidates with evidence."""
        try:
            import requests
        except ImportError:
            return []
        try:
            r = requests.get("https://api.github.com/search/repositories",
                             params={"q": query}, timeout=30,
                             headers={"User-Agent": "PaperPlotxyAgent/0.1",
                                      "Accept": "application/vnd.github+json"})
            if r.status_code != 200:
                return []
            items = r.json().get("items", [])[:3]
            return [{
                "url": it["html_url"], "host": "github.com",
                "discovery_source": "github_search",
                "anchor_text": it.get("full_name", ""),
                "surrounding_evidence": (it.get("description") or "")[:120],
                "relation_to_paper": "search_candidate",
                "repository_type": "GIT_REPOSITORY",
                "confidence": 0.4, "priority": 6,
            } for it in items]
        except Exception:
            return []


class RepositoryAcquisition:
    def __init__(self, fetcher=None, allow_archive_fallback=True):
        self.fetcher = fetcher
        self.allow_archive_fallback = allow_archive_fallback

    def acquire(self, url, case_dir, source_dir, evidence_dir=None, depth=None,
                timeout_seconds=600):
        """Clone (or archive-fallback) a repository into case/source."""
        os.makedirs(source_dir, exist_ok=True)
        os.makedirs(evidence_dir or source_dir, exist_ok=True)

        # if a local repo already provided, validate + capture evidence
        if os.path.isdir(url) and os.path.isdir(os.path.join(url, ".git")):
            return self._from_local(url, source_dir, evidence_dir)

        git_ok = _git("--version").returncode == 0
        if git_ok:
            result = self._clone(url, source_dir, evidence_dir, depth, timeout_seconds)
            if result.get("ok"):
                return result

        if self.allow_archive_fallback:
            return self._archive_fallback(url, source_dir, evidence_dir)
        return {"ok": False, "error": "git clone failed and archive fallback disabled"}

    def _clone(self, url, source_dir, evidence_dir, depth, timeout_seconds):
        clone_dir = os.path.join(source_dir, "author_code")
        if os.path.exists(clone_dir):
            shutil.rmtree(clone_dir, ignore_errors=True)
        cmd = ["git", "clone", "--quiet"]
        if depth:
            cmd += ["--depth", str(depth)]
        cmd += [url, clone_dir]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "git clone timeout", "url": url}
        except Exception as e:
            return {"ok": False, "error": "git clone error: %s" % e, "url": url}
        if r.returncode != 0:
            return {"ok": False, "error": "git clone failed: %s" % r.stderr[-500:], "url": url}

        commit = ""
        branch = ""
        try:
            cr = _git("rev-parse", "HEAD", cwd=clone_dir)
            commit = cr.stdout.strip() if cr.returncode == 0 else ""
            br = _git("rev-parse", "--abbrev-ref", "HEAD", cwd=clone_dir)
            branch = br.stdout.strip() if br.returncode == 0 else ""
        except Exception:
            pass

        dirty = _git("status", "--porcelain", cwd=clone_dir).stdout.strip() != ""
        files = 0
        for _, _, fs in os.walk(clone_dir):
            files += len(fs)

        evidence = {
            "remote_url": url,
            "branch": branch,
            "HEAD_commit": commit,
            "acquisition_time": _now(),
            "acquisition_method": "GIT_CLONE",
            "dirty_status": dirty,
            "file_count": files,
            "commit_status": "AVAILABLE" if commit else "UNAVAILABLE",
        }
        self._write_evidence(evidence, evidence_dir, "repository_acquisition.json")
        return {"ok": True, "path": clone_dir, "evidence": evidence}

    def _from_local(self, local_dir, source_dir, evidence_dir):
        """Copy a provided local repo into case/source (real content, no modification)."""
        dst = os.path.join(source_dir, "author_code")
        if os.path.exists(dst):
            shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(local_dir, dst, ignore=shutil.ignore_patterns(".git"))
        commit = ""
        try:
            cr = _git("rev-parse", "HEAD", cwd=local_dir)
            commit = cr.stdout.strip() if cr.returncode == 0 else ""
        except Exception:
            pass
        files = 0
        for _, _, fs in os.walk(dst):
            files += len(fs)
        evidence = {
            "remote_url": os.path.abspath(local_dir),
            "branch": "",
            "HEAD_commit": commit,
            "acquisition_time": _now(),
            "acquisition_method": "LOCAL_COPY",
            "dirty_status": True,
            "file_count": files,
            "commit_status": "AVAILABLE" if commit else "UNAVAILABLE",
            "note": "local repo provided; copied read-only into case workspace",
        }
        self._write_evidence(evidence, evidence_dir, "repository_acquisition.json")
        return {"ok": True, "path": dst, "evidence": evidence}

    def _archive_fallback(self, url, source_dir, evidence_dir):
        """Zip/tarball fallback. commit_status=UNAVAILABLE, never faked."""
        if url.endswith((".zip", ".tar.gz", ".tgz", ".tar.bz2", ".tar")):
            if not self.fetcher:
                return {"ok": False, "error": "no fetcher for archive fallback"}
            dl = self.fetcher.download_large(url, source_dir, expected_size=None,
                                             source="repo_archive", evidence_dir=evidence_dir)
            if not dl.get("ok"):
                return {"ok": False, "error": dl.get("error", "archive download failed")}
            archive = dl["dest"]
            extract_dir = os.path.join(source_dir, "author_code")
            os.makedirs(extract_dir, exist_ok=True)
            try:
                shutil.unpack_archive(archive, extract_dir)
            except Exception as e:
                return {"ok": False, "error": "archive extract failed: %s" % e}
            evidence = {
                "remote_url": url,
                "branch": "",
                "HEAD_commit": "",
                "acquisition_time": _now(),
                "acquisition_method": "ARCHIVE_FALLBACK",
                "dirty_status": True,
                "file_count": sum(len(fs) for _, _, fs in os.walk(extract_dir)),
                "commit_status": "UNAVAILABLE",
                "archive_sha256": dl.get("sha256", ""),
                "note": "commit_status=UNAVAILABLE; commit not fabricated",
            }
            self._write_evidence(evidence, evidence_dir, "repository_acquisition.json")
            return {"ok": True, "path": extract_dir, "evidence": evidence}
        return {"ok": False, "error": "archive fallback only supports zip/tar archives"}

    def _write_evidence(self, evidence, evidence_dir, name):
        if not evidence_dir:
            return
        os.makedirs(evidence_dir, exist_ok=True)
        with open(os.path.join(evidence_dir, name), "w", encoding="utf-8") as f:
            json.dump(evidence, f, ensure_ascii=False, indent=2)


def _host(url):
    try:
        from urllib.parse import urlparse
        return urlparse(url).netloc.lower()
    except Exception:
        return ""


def _is_repo_url(url):
    return _is_git_host(url) or url.endswith((".zip", ".tar.gz", ".tgz", ".tar"))

def _is_git_host(url):
    host = _host(url)
    return any(h in host for h in _REPO_HOSTS)


import json  # noqa: E402
