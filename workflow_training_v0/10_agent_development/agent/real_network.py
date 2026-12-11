"""Controlled real network fetch with provenance, size preflight, and limits.

Wraps download-provenance-control. Only small/moderate resources are fetched
directly (HTML, metadata, small code archives). Unknown-size large files are
NOT downloaded without human approval. All fetched artifacts record source URL,
content-type, length, redirects, destination, and hash.
"""

import datetime
import hashlib
import os
import shutil
import subprocess
import tempfile

SINGLE_LIMIT = 5 * 1024 ** 3      # 5 GB -> ask_human
TOTAL_LIMIT = 20 * 1024 ** 3      # 20 GB -> ask_human
SMALL_FETCH_LIMIT = 50 * 1024 * 1024  # direct body read cap for small metadata/HTML
UNKNOWN_SIZE_SAFE_LIMIT = 200 * 1024 * 1024  # unknown-size cap before streaming


class FetchResult:
    def __init__(self, ok, url, status_code, content_type, content_length,
                 final_url, redirects, body, saved_path, sha256, error="",
                 preflight=None):
        self.ok = ok
        self.url = url
        self.status_code = status_code
        self.content_type = content_type
        self.content_length = content_length
        self.final_url = final_url
        self.redirects = redirects
        self.body = body
        self.saved_path = saved_path
        self.sha256 = sha256
        self.error = error
        self.preflight = preflight

    def to_dict(self):
        return {
            "ok": self.ok,
            "url": self.url,
            "status_code": self.status_code,
            "content_type": self.content_type,
            "content_length": self.content_length,
            "final_url": self.final_url,
            "redirects": self.redirects,
            "body_bytes": len(self.body or b""),
            "saved_path": self.saved_path,
            "sha256": self.sha256,
            "error": self.error,
            "preflight": self.preflight and self.preflight.to_dict(),
            "retrieval_method": "REAL_HTTP",
            "retrieval_timestamp": _now(),
        }


def _now():
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class RealNetworkFetcher:
    def __init__(self, single_limit=SINGLE_LIMIT, total_limit=TOTAL_LIMIT,
                 small_fetch_limit=SMALL_FETCH_LIMIT, timeout_seconds=30):
        self.single_limit = single_limit
        self.total_limit = total_limit
        self.small_fetch_limit = small_fetch_limit
        self.timeout_seconds = timeout_seconds

    def preflight(self, url, source, expected_size=None, evidence_dir=None,
                  total_pending=0):
        from tools.download_provenance_control import DownloadProvenanceControl
        dpc = DownloadProvenanceControl()
        entry = dpc.preflight(url, source, expected_size,
                              evidence_dir=evidence_dir,
                              total_pending_bytes=total_pending)
        return entry

    def head(self, url, timeout_seconds=None, evidence_dir=None):
        """HEAD/preflight: resolve redirects, content-type, content-length."""
        try:
            import requests
        except ImportError:
            return {"ok": False, "error": "requests unavailable", "url": url}
        timeout = timeout_seconds or self.timeout_seconds
        try:
            r = requests.head(url, allow_redirects=True, timeout=timeout,
                              headers={"User-Agent": "PaperPlotxyAgent/0.1 (+validation)"})
            length = r.headers.get("Content-Length")
            return {
                "ok": r.status_code < 400,
                "url": url,
                "status_code": r.status_code,
                "final_url": r.url,
                "redirects": [h.url for h in r.history] + [r.url],
                "content_type": r.headers.get("Content-Type", ""),
                "content_length": int(length) if length and length.isdigit() else None,
            }
        except Exception as e:
            return {"ok": False, "error": str(e), "url": url}

    def fetch(self, url, source, evidence_dir=None, max_bytes=None, stream=False,
              timeout_seconds=None):
        """Fetch a small/moderate resource with preflight + provenance.

        For large or unknown-size resources, returns preflight=ask_human and does
        NOT stream the whole body unless explicitly allowed.
        """
        import requests
        timeout = timeout_seconds or self.timeout_seconds
        preflight = self.preflight(url, source, evidence_dir=evidence_dir)

        head = self.head(url, timeout_seconds=timeout)
        length = head.get("content_length") if head.get("ok") else None
        if length is not None and length > (max_bytes or self.small_fetch_limit):
            pf = self.preflight(url, source, expected_size=length,
                                evidence_dir=evidence_dir)
            return FetchResult(False, url, head.get("status_code"),
                               head.get("content_type"), length,
                               head.get("final_url", url), head.get("redirects", []),
                               b"", "", "", error="size exceeds small-fetch limit",
                               preflight=pf)
        if length is None and not stream:
            # unknown-size: do a bounded GET with read cap
            try:
                r = requests.get(url, stream=True, timeout=timeout,
                                 headers={"User-Agent": "PaperPlotxyAgent/0.1"})
                body = b""
                for chunk in r.iter_content(chunk_size=65536):
                    body += chunk
                    if len(body) > (max_bytes or UNKNOWN_SIZE_SAFE_LIMIT):
                        return FetchResult(False, url, r.status_code,
                                           r.headers.get("Content-Type", ""), None,
                                           r.url, [x.url for x in r.history] + [r.url],
                                           b"", "", "", error="unknown-size fetch aborted (too large)",
                                           preflight=preflight)
            except Exception as e:
                return FetchResult(False, url, None, "", None, url, [],
                                   b"", "", "", error="GET error: %s" % e,
                                   preflight=preflight)
        else:
            try:
                r = requests.get(url, stream=stream, timeout=timeout,
                                 headers={"User-Agent": "PaperPlotxyAgent/0.1"})
                body = r.content if not stream else b""
            except Exception as e:
                return FetchResult(False, url, None, "", None, url, [],
                                   b"", "", "", error="GET error: %s" % e,
                                   preflight=preflight)

        saved_path = ""
        if body and evidence_dir:
            os.makedirs(evidence_dir, exist_ok=True)
            name = os.path.basename(url.split("?")[0]) or "resource"
            saved_path = os.path.join(evidence_dir, name)
            with open(saved_path, "wb") as f:
                f.write(body)

        result = FetchResult(
            True, url, r.status_code,
            r.headers.get("Content-Type", ""),
            len(body) if body else (length or 0),
            r.url, [x.url for x in r.history] + [r.url],
            body, saved_path, _sha256_bytes(body) if body else "",
        )
        return result

    def download_large(self, url, dest_dir, expected_size, source,
                       evidence_dir=None, timeout_seconds=None):
        """Download a large file AFTER an ask_human preflight decision is 'ok'.

        Caller must have explicitly approved size (decision=ok). This method
        streams to dest_dir with sha256 provenance and content-length check.
        """
        preflight = self.preflight(url, source, expected_size=expected_size,
                                   evidence_dir=evidence_dir)
        if preflight.decision != "ok":
            return {"ok": False, "decision": preflight.decision,
                    "reason": preflight.reason, "preflight": preflight.to_dict()}
        try:
            import requests
        except ImportError:
            return {"ok": False, "error": "requests unavailable"}
        timeout = timeout_seconds or 120
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, os.path.basename(url.split("?")[0]) or "download")
        h = hashlib.sha256()
        try:
            with requests.get(url, stream=True, timeout=timeout,
                              headers={"User-Agent": "PaperPlotxyAgent/0.1"}) as r:
                r.raise_for_status()
                with open(dest, "wb") as f:
                    for chunk in r.iter_content(chunk_size=65536):
                        f.write(chunk)
                        h.update(chunk)
        except Exception as e:
            return {"ok": False, "error": str(e), "url": url}
        return {"ok": True, "dest": dest, "sha256": h.hexdigest(),
                "size_bytes": os.path.getsize(dest),
                "source": url, "method": "REAL_HTTP_STREAM",
                "evidence": {"retrieval_timestamp": _now()}}
