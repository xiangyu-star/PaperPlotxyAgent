"""Real data-source discovery: paper data availability + source data links +
repo input_references -> real_data_source_manifest.json.

Recognizes data source types; does NOT implement full API downloaders for every
platform. When no adapter exists, ADAPTER_UNAVAILABLE is recorded — never faked
as downloaded.
"""

import datetime
import json
import os

DATA_SOURCE_TYPES = [
    "HTTP_FILE", "ZENODO", "FIGSHARE", "GEO", "SRA", "SCP", "OSF",
    "GITHUB_RELEASE", "REPOSITORY_FILE", "RESTRICTED_ACCESS", "UNKNOWN",
]


def _now():
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


def _host(url):
    try:
        from urllib.parse import urlparse
        return urlparse(url).netloc.lower()
    except Exception:
        return ""


def classify_data_source(url, note=""):
    host = _host(url)
    low = (url or "").lower()
    full = host + (url or "").split("?")[0].lower()
    if "zenodo.org" in host:
        return "ZENODO"
    if "figshare.com" in host:
        return "FIGSHARE"
    if "ncbi.nlm.nih.gov" in host and "geo" in low:
        return "GEO"
    if "trace.ncbi.nlm.nih.gov" in host or ("ncbi.nlm.nih.gov" in host and "sra" in low):
        return "SRA"
    if "singlecell.broadinstitute.org" in host or "cellxgene" in low:
        return "SCP"
    if "osf.io" in host:
        return "OSF"
    if "github.com" in host and ("/releases/" in low or "releases/download" in low):
        return "GITHUB_RELEASE"
    if "restricted" in low or "controlled" in low:
        return "RESTRICTED_ACCESS"
    if low.startswith("http") or low.startswith("ftp"):
        return "HTTP_FILE"
    return "UNKNOWN"


class RealDataSourceDiscovery:
    def __init__(self, paper_resolution=None, code_map=None, case_dir=None):
        self.paper_resolution = paper_resolution or {}
        self.code_map = code_map or {}
        self.case_dir = case_dir

    def discover(self):
        manifest = {
            "schema": "real_data_source_manifest.v1",
            "generated_at": _now(),
            "sources": [],
            "unresolved_items": [],
        }

        # from paper data-source candidates + source data links
        for c in (self.paper_resolution.get("data_source_candidates") or []):
            url = c.get("url", "")
            dsrc = classify_data_source(url, c.get("anchor_text", ""))
            manifest["sources"].append({
                "logical_relation": c.get("relation_to_paper", "data_link"),
                "url": url,
                "provider": _host(url),
                "public_restricted": "UNKNOWN",
                "expected_artifact": c.get("anchor_text", ""),
                "expected_size_bytes": None,
                "acquisition_method": dsrc,
                "license_access_note": "",
                "evidence": {"discovery_source": "paper_data_link",
                             "anchor_text": c.get("anchor_text", "")},
                "data_source_type": dsrc,
                "adapter_status": "ADAPTER_UNAVAILABLE" if dsrc in (
                    "GEO", "SRA", "SCP", "OSF", "FIGSHARE", "ZENODO") else "HTTP_FETCHABLE",
                "obtained": False,
            })

        # from source_data_links
        for c in (self.paper_resolution.get("source_data_links") or []):
            url = c.get("url", "")
            dsrc = classify_data_source(url, c.get("anchor_text", ""))
            manifest["sources"].append({
                "logical_relation": "source_data",
                "url": url,
                "provider": _host(url),
                "public_restricted": "UNKNOWN",
                "expected_artifact": c.get("anchor_text", ""),
                "expected_size_bytes": None,
                "acquisition_method": dsrc,
                "license_access_note": "",
                "evidence": {"discovery_source": "source_data_link",
                             "anchor_text": c.get("anchor_text", "")},
                "data_source_type": dsrc,
                "adapter_status": "HTTP_FETCHABLE" if dsrc == "HTTP_FILE" else "ADAPTER_UNAVAILABLE",
                "obtained": False,
            })

        # from code input_references (relative paths inside the acquired repo)
        for ref in (self.code_map.get("input_references") or []):
            path = ref.get("path") or ref.get("referenced_path_or_object") or ""
            if not path:
                continue
            if path.startswith(("http://", "https://", "ftp://")):
                dsrc = classify_data_source(path)
                manifest["sources"].append({
                    "logical_relation": ref.get("logical_name", "input"),
                    "url": path,
                    "provider": _host(path),
                    "public_restricted": "UNKNOWN",
                    "expected_artifact": os.path.basename(path.split("?")[0]),
                    "expected_size_bytes": None,
                    "acquisition_method": dsrc,
                    "license_access_note": "",
                    "evidence": {"discovery_source": "figure_code_input_reference",
                                 "reference_id": ref.get("reference_id", "")},
                    "data_source_type": dsrc,
                    "adapter_status": "HTTP_FETCHABLE" if dsrc == "HTTP_FILE"
                    else "ADAPTER_UNAVAILABLE",
                    "obtained": False,
                })
            else:
                manifest["sources"].append({
                    "logical_relation": ref.get("logical_name", "input"),
                    "url": "",
                    "provider": "",
                    "public_restricted": "UNKNOWN",
                    "expected_artifact": path,
                    "expected_size_bytes": None,
                    "acquisition_method": "REPOSITORY_FILE",
                    "license_access_note": "",
                    "evidence": {"discovery_source": "figure_code_input_reference",
                                 "reference_id": ref.get("reference_id", ""),
                                 "required_or_optional": ref.get("required_or_optional", "required")},
                    "data_source_type": "REPOSITORY_FILE",
                    "adapter_status": "REPOSITORY_LOCAL",
                    "obtained": False,
                })

        # dedupe by url or artifact
        seen = set()
        out = []
        for s in manifest["sources"]:
            key = (s["url"] or s["expected_artifact"])
            if key in seen:
                continue
            seen.add(key)
            out.append(s)
        manifest["sources"] = out

        if not out:
            manifest["unresolved_items"].append("no data sources discovered")
        return manifest

    def write_report(self, out_path):
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        data = self.discover()
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return data
