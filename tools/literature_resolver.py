"""Scientific literature and repository discovery helpers for PaperPlotxyAgent.

Uses public scholarly APIs (Europe PMC, Crossref, GitHub REST API) with honest
status reporting—never fabricates DOIs, repository links, or full-text content.
"""
from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from typing import Any

import requests
from bs4 import BeautifulSoup

USER_AGENT = (
    "PaperPlotxyAgent/1.0 (scientific-figure-reproduction; "
    "https://github.com/PaperPlotxyAgent)"
)


def _http_get(url: str, params: dict | None = None, headers: dict | None = None, timeout: int = 25) -> requests.Response:
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    return requests.get(url, params=params, headers=req_headers, timeout=timeout)


def resolve_paper_metadata(query: str) -> dict[str, Any]:
    """Resolve a paper title or DOI via Europe PMC (primary) and Crossref (fallback)."""
    cleaned = query.strip().strip('"').strip("'")
    if not cleaned:
        return {"found": False, "error": "Empty query"}

    is_doi = bool(re.match(r"^10\.\d{4,9}/\S+$", cleaned))
    epmc_queries = (
        [f'DOI:"{cleaned}"']
        if is_doi
        else [f'TITLE:"{cleaned}"', cleaned]
    )

    candidates: list[dict[str, Any]] = []
    source_api = ""

    for q in epmc_queries:
        try:
            resp = _http_get(
                "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                params={"query": q, "format": "json", "resultType": "core", "pageSize": 3},
            )
            if resp.status_code == 200:
                results = resp.json().get("resultList", {}).get("result", [])
                if results:
                    source_api = "europepmc"
                    for item in results:
                        authors = []
                        for a in (item.get("authorList") or {}).get("author", [])[:8]:
                            name = a.get("fullName") or a.get("lastName") or ""
                            if name:
                                authors.append(name)
                        doi = item.get("doi", "")
                        pmcid = item.get("pmcid", "")
                        pmid = item.get("pmid", "")
                        candidates.append(
                            {
                                "title": (item.get("title") or "").rstrip("."),
                                "authors": authors,
                                "journal": (item.get("journalInfo") or {}).get("journal", {}).get("title")
                                or item.get("journalTitle", ""),
                                "year": item.get("pubYear", ""),
                                "doi": doi,
                                "pmid": pmid,
                                "pmcid": pmcid,
                                "is_open_access": item.get("isOpenAccess") == "Y",
                                "doi_url": f"https://doi.org/{doi}" if doi else "",
                                "europepmc_url": (
                                    f"https://europepmc.org/article/PMC/{pmcid}"
                                    if pmcid
                                    else (f"https://europepmc.org/article/MED/{pmid}" if pmid else "")
                                ),
                                "abstract_excerpt": re.sub(r"<[^>]+>", "", item.get("abstractText") or "")[:600],
                            }
                        )
                    break
        except Exception as e:
            candidates = []
            source_api = f"europepmc_error:{e}"

    if not candidates:
        try:
            params = {"rows": 3}
            if is_doi:
                url = f"https://api.crossref.org/works/{cleaned}"
                resp = _http_get(url)
                items = [resp.json().get("message", {})] if resp.status_code == 200 else []
            else:
                params["query.title"] = cleaned
                resp = _http_get("https://api.crossref.org/works", params=params)
                items = resp.json().get("message", {}).get("items", []) if resp.status_code == 200 else []

            if items:
                source_api = "crossref"
                for item in items:
                    titles = item.get("title") or []
                    doi = item.get("DOI", "")
                    authors = [
                        f"{a.get('given', '')} {a.get('family', '')}".strip()
                        for a in (item.get("author") or [])[:8]
                    ]
                    issued = (item.get("issued") or {}).get("date-parts", [[""]])
                    year = str(issued[0][0]) if issued and issued[0] else ""
                    journals = item.get("container-title") or []
                    candidates.append(
                        {
                            "title": titles[0] if titles else "",
                            "authors": [a for a in authors if a],
                            "journal": journals[0] if journals else "",
                            "year": year,
                            "doi": doi,
                            "pmid": "",
                            "pmcid": "",
                            "is_open_access": False,
                            "doi_url": f"https://doi.org/{doi}" if doi else "",
                            "europepmc_url": "",
                            "abstract_excerpt": "",
                        }
                    )
        except Exception as e:
            return {"found": False, "query": query, "error": f"Lookup failed: {e}"}

    if not candidates:
        return {"found": False, "query": query, "source_api": source_api, "candidates": []}

    return {
        "found": True,
        "query": query,
        "source_api": source_api,
        "best_match": candidates[0],
        "candidates": candidates,
    }


def _extract_links_and_accessions(text: str) -> dict[str, list[str]]:
    code_urls = sorted(
        set(
            u.rstrip(".,;)]}\"'")
            for u in re.findall(
                r"https?://(?:github\.com|gitlab\.com|bitbucket\.org|zenodo\.org|codeocean\.com|figshare\.com|data\.mendeley\.com)/[^\s<>\"'\\)]+",
                text,
                re.I,
            )
        )
    )
    accessions = {
        "GEO": sorted(set(re.findall(r"\bGSE\d+\b", text))),
        "GSA": sorted(set(re.findall(r"\b(?:HRA\d+|CRA\d+|PRJCA\d+)\b", text))),
        "BioProject_EGA": sorted(set(re.findall(r"\b(?:PRJNA\d+|EGAS\d+|EGAD\d+|SRP\d+)\b", text))),
        "ArrayExpress": sorted(set(re.findall(r"\bE-MTAB-\d+\b", text))),
        "Zenodo_DOI": sorted(set(re.findall(r"10\.5281/zenodo\.\d+", text, re.I))),
    }
    return {
        "code_and_data_urls": code_urls[:30],
        "accessions": {k: v for k, v in accessions.items() if v},
    }


def _xml_text(elem: ET.Element) -> str:
    return " ".join("".join(elem.itertext()).split())


def _parse_epmc_xml(xml_text: str, figure_id: str = "") -> dict[str, Any]:
    root = ET.fromstring(xml_text)

    fig_num_match = re.search(r"(\d+)", figure_id or "")
    target_num = fig_num_match.group(1) if fig_num_match else ""
    is_supp = any(k in (figure_id or "").lower() for k in ("s", "supp", "extended"))

    figures: list[dict[str, str]] = []
    matched_figures: list[dict[str, str]] = []
    for fig in root.iter("fig"):
        label_el = fig.find("label")
        label = _xml_text(label_el) if label_el is not None else fig.attrib.get("id", "")
        cap_el = fig.find("caption")
        caption = _xml_text(cap_el) if cap_el is not None else _xml_text(fig)
        entry = {"id": fig.attrib.get("id", ""), "label": label, "caption": caption[:2500]}
        figures.append(entry)
        if target_num:
            lbl_low = f"{label} {entry['id']}".lower()
            has_num = bool(re.search(rf"\b(?:fig(?:ure)?\.?\s*|s)?{target_num}\b", lbl_low))
            looks_supp = any(k in lbl_low for k in ("s" + target_num, "supp", "extended"))
            if has_num and (looks_supp == is_supp):
                matched_figures.append(entry)

    availability_sections: list[dict[str, str]] = []
    keywords = (
        "availability",
        "resource",
        "code",
        "software",
        "key resources",
        "deposition",
        "statistical",
    )
    for sec in root.iter("sec"):
        title_el = sec.find("title")
        sec_title = _xml_text(title_el) if title_el is not None else ""
        if sec_title and any(k in sec_title.lower() for k in keywords):
            sec_text = _xml_text(sec)
            if 20 <= len(sec_text) <= 8000:
                availability_sections.append({"title": sec_title, "text": sec_text[:2500]})

    # Also grab all explicit external URIs inside <ext-link>
    ext_links = sorted(
        set(
            (el.attrib.get("{http://www.w3.org/1999/xlink}href") or _xml_text(el)).strip()
            for el in root.iter("ext-link")
            if (el.attrib.get("{http://www.w3.org/1999/xlink}href") or _xml_text(el)).strip().startswith("http")
        )
    )
    full_plain = " ".join(root.itertext()) + "\n" + "\n".join(ext_links)
    extracted = _extract_links_and_accessions(full_plain)

    return {
        "figure_count": len(figures),
        "matched_figures": matched_figures[:3],
        "all_figure_labels": [f["label"] or f["id"] for f in figures[:25]],
        "availability_sections": availability_sections[:8],
        "code_and_data_urls": extracted["code_and_data_urls"],
        "accessions": extracted["accessions"],
    }


def extract_paper_sources(
    pmcid: str = "",
    doi: str = "",
    url: str = "",
    figure_id: str = "",
) -> dict[str, Any]:
    """Fetch full-text XML (via Europe PMC) or HTML fallback to extract captions, code repos, and data accessions."""
    resolved_pmcid = pmcid.strip()
    if not resolved_pmcid and doi.strip():
        meta = resolve_paper_metadata(doi.strip())
        if meta.get("found"):
            resolved_pmcid = meta["best_match"].get("pmcid", "")

    if resolved_pmcid:
        if not resolved_pmcid.upper().startswith("PMC"):
            resolved_pmcid = f"PMC{resolved_pmcid}"
        xml_url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{resolved_pmcid}/fullTextXML"
        try:
            resp = _http_get(xml_url, timeout=30)
            if resp.status_code == 200 and "<article" in resp.text[:1000]:
                parsed = _parse_epmc_xml(resp.text, figure_id=figure_id)
                return {
                    "access_status": "open_access_xml",
                    "source_url": xml_url,
                    "pmcid": resolved_pmcid,
                    "doi": doi,
                    "figure_id": figure_id,
                    **parsed,
                }
        except Exception as e:
            xml_err = str(e)
        else:
            xml_err = f"HTTP {resp.status_code}"
    else:
        xml_err = "no_pmcid"

    target_url = url.strip() or (f"https://doi.org/{doi.strip()}" if doi.strip() else "")
    if not target_url:
        return {
            "access_status": "unavailable",
            "error": f"No accessible full-text XML ({xml_err}) and no URL/DOI provided.",
        }

    try:
        resp = _http_get(
            target_url,
            headers={"Accept": "text/html,application/xhtml+xml"},
            timeout=25,
        )
        if resp.status_code != 200:
            return {
                "access_status": "blocked_or_paywalled",
                "source_url": target_url,
                "http_status": resp.status_code,
                "xml_fallback_reason": xml_err,
            }
        soup = BeautifulSoup(resp.text, "html.parser")
        plain = soup.get_text(" ", strip=True)
        hrefs = [a["href"] for a in soup.find_all("a", href=True) if a["href"].startswith("http")]
        extracted = _extract_links_and_accessions(plain + "\n" + "\n".join(hrefs))
        return {
            "access_status": "html_fallback",
            "source_url": resp.url,
            "xml_fallback_reason": xml_err,
            "page_title": soup.title.get_text(strip=True) if soup.title else "",
            "code_and_data_urls": extracted["code_and_data_urls"],
            "accessions": extracted["accessions"],
            "text_excerpt": plain[:2000],
        }
    except Exception as e:
        return {
            "access_status": "fetch_failed",
            "source_url": target_url,
            "xml_fallback_reason": xml_err,
            "error": str(e),
        }


def search_github_repos(query: str, per_page: int = 5) -> dict[str, Any]:
    """Search public GitHub repositories by keyword/author/paper title."""
    headers = {"Accept": "application/vnd.github.v3+json"}
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"token {token}"

    try:
        resp = _http_get(
            "https://api.github.com/search/repositories",
            params={"q": query, "per_page": min(max(per_page, 1), 10)},
            headers=headers,
            timeout=20,
        )
        if resp.status_code != 200:
            return {"ok": False, "query": query, "http_status": resp.status_code, "error": resp.text[:300]}
        items = resp.json().get("items", [])
        repos = [
            {
                "full_name": r.get("full_name", ""),
                "html_url": r.get("html_url", ""),
                "description": (r.get("description") or "")[:300],
                "language": r.get("language") or "",
                "stars": r.get("stargazers_count", 0),
                "updated_at": r.get("updated_at", ""),
                "default_branch": r.get("default_branch", "main"),
            }
            for r in items
        ]
        return {"ok": True, "query": query, "count": len(repos), "repositories": repos}
    except Exception as e:
        return {"ok": False, "query": query, "error": str(e)}
