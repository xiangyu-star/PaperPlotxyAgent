"""Scientific literature, OA/preprint, and repository discovery helpers for PaperPlotxyAgent.

Uses public scholarly APIs (Europe PMC, OpenAlex, Crossref, Zenodo, GitHub REST API)
with honest status reporting—never fabricates DOIs, repository links, or full-text content.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile
import os
import re
import xml.etree.ElementTree as ET
from typing import Any

import requests
from urllib.parse import urljoin, urlsplit
from tools.repo_scanner import figure_key
from bs4 import BeautifulSoup

USER_AGENT = (
    "PaperPlotxyAgent/1.1 (scientific-figure-reproduction; "
    "https://github.com/xiangyu-star/PaperPlotxyAgent)"
)


def _http_get(
    url: str,
    params: dict | None = None,
    headers: dict | None = None,
    timeout: int = 25,
) -> requests.Response:
    req_headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if headers:
        req_headers.update(headers)
    return requests.get(url, params=params, headers=req_headers, timeout=timeout)


def _extract_links_and_accessions(text: str) -> dict[str, Any]:
    code_urls = sorted(
        set(
            u.rstrip(".,;)]}\"'")
            for u in re.findall(
                r"https?://(?:github\.com|gitlab\.com|bitbucket\.org|zenodo\.org|codeocean\.com|figshare\.com|data\.mendeley\.com|static-content\.springer\.com|media\.springernature\.com)/[^\s<>\"'\\)]+",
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
        "code_and_data_urls": code_urls[:60],
        "accessions": {k: v for k, v in accessions.items() if v},
    }


def _looks_like_captcha_or_wall(title: str, plain: str) -> bool:
    low = f"{title} {plain[:800]}".lower()
    markers = (
        "checking your browser",
        "recaptcha",
        "captcha",
        "just a moment",
        "cloudflare",
        "access denied",
        "enable javascript and cookies",
    )
    return any(m in low for m in markers)


def html_access_issue(soup, title: str, plain: str) -> dict:
    """A successful HTTP response can contain only a browser handoff."""
    if _looks_like_captcha_or_wall(title, plain):
        return {"access_status": "blocked_or_captcha",
                "note": "Page requires browser/CAPTCHA verification; do not scrape."}
    if (len(plain) < 4000 and not soup.select_one("article, figure, figcaption")
            and re.search(r"(?i)\b(?:article|journal|link)\s+(?:locator|resolver)\b", title)
            and re.search(r"(?i)\b(?:select|choose)\b.{0,50}\b(?:website|provider|platform|destination)\b", plain)):
        return {"access_status": "locator_only",
                "note": "This page only selects a destination. It does not contain the article."}
    if len(plain) < 700 and not soup.select_one("article, figure, figcaption"):
        refresh = any(str(m.get("http-equiv", "")).lower() == "refresh"
                      for m in soup.find_all("meta"))
        if refresh or re.fullmatch(r"(?i)redirect(?:ing)?[ .…]*", title.strip()):
            return {"access_status": "redirect_only",
                    "note": "This is an intermediate redirect page. Check open-access metadata or an independent public repository."}
    return {}


def resolve_paper_metadata(query: str) -> dict[str, Any]:
    """Resolve a paper title or DOI via Europe PMC (primary) and Crossref (fallback)."""
    cleaned = query.strip().strip('"').strip("'")
    if not cleaned:
        return {"found": False, "error": "Empty query"}

    cleaned = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", cleaned, flags=re.I)
    is_doi = bool(re.match(r"^10\.\d{4,9}/\S+$", cleaned))
    epmc_queries = [f'DOI:"{cleaned}"'] if is_doi else [f'TITLE:"{cleaned}"', cleaned]

    candidates: list[dict[str, Any]] = []
    source_api = ""

    for q in epmc_queries:
        try:
            resp = _http_get(
                "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                params={"query": q, "format": "json", "resultType": "core", "pageSize": 3},
                headers={"Accept": "application/json"},
            )
            if resp.status_code == 200:
                results = resp.json().get("resultList", {}).get("result", [])
                if results:
                    source_api = "europepmc"
                    for item in results:
                        authors = []
                        for a in (item.get("authorList") or {}).get("author", [])[:10]:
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
                                "abstract_excerpt": re.sub(r"<[^>]+>", "", item.get("abstractText") or "")[:700],
                            }
                        )
                    break
        except Exception as e:
            candidates = []
            source_api = f"europepmc_error:{e}"

    if not candidates:
        try:
            if is_doi:
                resp = _http_get(
                    f"https://api.crossref.org/works/{cleaned}",
                    headers={"Accept": "application/json"},
                )
                items = [resp.json().get("message", {})] if resp.status_code == 200 else []
            else:
                resp = _http_get(
                    "https://api.crossref.org/works",
                    params={"query.title": cleaned, "rows": 3},
                    headers={"Accept": "application/json"},
                )
                items = resp.json().get("message", {}).get("items", []) if resp.status_code == 200 else []

            if items:
                source_api = "crossref"
                for item in items:
                    titles = item.get("title") or []
                    doi = item.get("DOI", "")
                    authors = [
                        f"{a.get('given', '')} {a.get('family', '')}".strip()
                        for a in (item.get("author") or [])[:10]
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


def _xml_text(elem: ET.Element) -> str:
    return " ".join("".join(elem.itertext()).split())


def _panel_evidence(markers, target) -> dict:
    """Caption labels are hints only. Abbreviated captions can omit real panels."""
    if not target or not target[2]:
        return {}
    letters = set()
    for marker in markers:
        label = marker.strip().lower().strip("()[] .,;:")
        if not re.fullmatch(r"[a-z](?:\s*[-–—,]\s*[a-z])*", label):
            continue
        for part in label.split(","):
            part = part.strip()
            if part[0] <= part[-1]:
                letters.update(chr(i) for i in range(ord(part[0]), ord(part[-1]) + 1))
    if len(letters) < 2:
        return {}
    info = {"caption_panels": sorted(letters), "requested_panel": target[2]}
    if target[2] not in letters:
        info["panel_check"] = ("Requested letter unconfirmed in caption. Inspect the original figure "
                               "and source labels before proceeding. Do not substitute a different panel.")
    return info


def _parse_epmc_xml(xml_text: str, figure_id: str = "") -> dict[str, Any]:
    root = ET.fromstring(xml_text)
    # JATS can use a default namespace. Preserve namespaced xlink attributes.
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]

    fig_num_match = re.search(r"(\d+)", figure_id or "")
    target_num = fig_num_match.group(1) if fig_num_match else ""
    def figure_type(label):
        if re.search(r"extended[ _.-]*data|\bedfig", label, re.I):
            return "extended"
        if re.search(r"supp|(?:fig(?:ure)?[ ._-]*|\b)s\d", label, re.I):
            return "supplementary"
        return "main"

    target_type = figure_type(figure_id or "")

    target = figure_key(figure_id)
    figures: list[dict[str, Any]] = []
    matched_figures: list[dict[str, Any]] = []
    # A separate Extended Data section may restart numbering at Fig. 1.
    sections = {}
    for section in root.iter("sec"):
        title = section.find("title")
        if title is not None and re.match(r"(?i)^(extended data|supplementary|supplemental)\b", _xml_text(title)):
            sections.update((item, figure_type(_xml_text(title))) for item in section.iter("fig"))
    for fig in root.iter("fig"):
        label_el = fig.find("label")
        label = _xml_text(label_el) if label_el is not None else fig.attrib.get("id", "")
        cap_el = fig.find("caption")
        caption = _xml_text(cap_el) if cap_el is not None else _xml_text(fig)
        family = figure_type(label)
        if family == "main":
            family = sections.get(fig, family)
        entry = {"id": fig.attrib.get("id", ""), "label": label, "family": family, "caption": caption}
        graphic = fig.find(".//graphic")
        if graphic is not None:
            entry["graphic"] = graphic.get("{http://www.w3.org/1999/xlink}href") or graphic.get("href", "")
        figures.append(entry)
        if target_num:
            number = re.search(r"\d+", label)
            if number and int(number.group()) == int(target_num) and family == target_type:
                key = figure_key(label)
                if (key and key[2] and target and target[2] and key[2] != target[2]
                        and re.search(r"\d[a-z][.:]?$", label, re.I)):
                    continue
                if cap_el is not None:
                    entry.update(_panel_evidence((_xml_text(tag) for tag in cap_el.iter()
                                                  if tag.tag in {"bold", "strong", "b"}), target))
                matched_figures.append(entry)

    # JATS stores figure source tables separately from <fig>. Report the
    # literal href (often a ZIP member), never guess an external download URL.
    attachments = []
    seen = set()
    for supplement in root.iter("supplementary-material"):
        for node in supplement.iter():
            href = node.get("{http://www.w3.org/1999/xlink}href") or node.get("href")
            if not href or node.tag not in {"supplementary-material", "media", "graphic"}:
                continue
            caption = node.find("caption")
            if caption is None:
                caption = supplement.find("caption")
            label = supplement.find("label")
            title = " ".join(_xml_text(el) for el in (label, caption) if el is not None).strip()
            if (href, title) in seen:
                continue
            seen.add((href, title))
            # A cross-reference buried in a table description is not evidence
            # that the file is source data for that figure.
            match = re.match(
                r"(?i)^(?:source\s+data\s*(?:for\s+)?[:\-–]?\s*)?"
                r"((?:(?:extended[ _.-]*data|supplement(?:al|ary)?)\s*)?"
                r"fig(?:ure)?[ ._-]*s?(\d+))(?!\d)", title)
            related = bool(match and target_num and int(match[2]) == int(target_num)
                           and figure_type(match[1]) == target_type)
            attachments.append({"href": href, "label": title[:300], "matches_figure": related})
    attachments.sort(key=lambda item: not item["matches_figure"])

    availability_sections: list[dict[str, str]] = []
    keywords = (
        "availability",
        "resource",
        "code",
        "software",
        "key resources",
        "deposition",
        "statistical",
        "method",
    )
    for sec in root.iter("sec"):
        title_el = sec.find("title")
        sec_title = _xml_text(title_el) if title_el is not None else ""
        if sec_title and any(k in sec_title.lower() for k in keywords):
            sec_text = _xml_text(sec)
            if 20 <= len(sec_text) <= 8000:
                availability_sections.append({"title": sec_title, "text": sec_text[:2500]})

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
        "attachment_count": len(attachments),
        "supplementary_files": attachments[:40],
        "matched_figures": matched_figures[:3],
        "all_figure_labels": [f["label"] or f["id"] for f in figures[:25]],
        "availability_sections": availability_sections[:10],
        "code_and_data_urls": extracted["code_and_data_urls"],
        "accessions": extracted["accessions"],
    }


def extract_paper_sources(
    pmcid: str = "",
    doi: str = "",
    url: str = "",
    figure_id: str = "",
    *,
    evidence_dir: Path | None = None,
) -> dict[str, Any]:
    """Fetch Europe PMC full-text XML (when PMCID exists) or cleanly fetch a direct URL."""
    resolved_pmcid = pmcid.strip()
    if not resolved_pmcid and doi.strip() and not url.strip():
        meta = resolve_paper_metadata(doi.strip())
        if meta.get("found"):
            resolved_pmcid = meta["best_match"].get("pmcid", "")

    xml_err = "no_pmcid"
    if resolved_pmcid:
        if not resolved_pmcid.upper().startswith("PMC"):
            resolved_pmcid = f"PMC{resolved_pmcid}"
        xml_url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{resolved_pmcid}/fullTextXML"
        try:
            resp = _http_get(xml_url, headers={"Accept": "application/xml, text/xml, */*"}, timeout=30)
            if resp.status_code == 200 and "<article" in resp.text[:1000]:
                parsed = _parse_epmc_xml(resp.text, figure_id=figure_id)
                if evidence_dir is not None:
                    _save_evidence(parsed, evidence_dir, resp.content, "xml")
                return {
                    "access_status": "open_access_xml",
                    "source_url": xml_url,
                    "pmcid": resolved_pmcid,
                    "doi": doi,
                    "figure_id": figure_id,
                    **parsed,
                }
            xml_err = f"HTTP {resp.status_code}"
        except Exception as e:
            xml_err = str(e)

    target_url = url.strip() or (f"https://doi.org/{doi.strip()}" if doi.strip() else "")
    if not target_url:
        return {
            "access_status": "unavailable",
            "error": f"No accessible full-text XML ({xml_err}) and no URL/DOI provided.",
        }

    fetched = fetch_url(target_url, max_chars=5000, figure_id=figure_id, evidence_dir=evidence_dir)
    fetched["figure_id"] = figure_id
    fetched["xml_fallback_reason"] = xml_err
    return fetched


def _save_evidence(result, directory: Path, data: bytes, kind: str):
    digest = hashlib.sha256(data).hexdigest()
    target = directory / ("fulltext-" + digest[:16] + "." + kind)
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            pending = Path(tmp) / target.name
            pending.write_bytes(data)
            pending.replace(target)
        result["saved_" + kind] = {"file_path": str(target), "sha256": digest, "size_bytes": len(data)}
    except OSError as exc:
        result[kind + "_save_error"] = type(exc).__name__


def _web_link(base, href):
    if not href or href.strip().startswith("#"):
        return ""
    try:
        url = urljoin(base, href.strip())
        parts = urlsplit(url)
        if parts.scheme in ("http", "https") and parts.hostname and not parts.username:
            return url
    except ValueError:
        pass
    return ""


def _html_sources(soup, base, figure_id):
    """Use the visible figure label. Internal figure numbers may count all families together."""
    target = figure_key(figure_id)
    heading = re.compile(r"(?i)^(?:(?:extended[ ._-]*data|ed|supp(?:lementary|lemental)?)[ ._-]*)?"
                         r"fig(?:ure)?[ ._-]*s?[ ._-]*\d+[a-z]?\b")
    figures, attachments = {}, {}
    for node in soup.select("figure, h2, h3, h4, h5, h6"):
        is_figure = node.name == "figure"
        if not is_figure and node.find_parent("figure"):
            continue
        title = node.select_one("h1,h2,h3,h4,h5,h6,figcaption") if is_figure else node
        img = node.find("img", src=True)
        label = title.get_text(" ", strip=True) if title else ""
        if is_figure and not heading.match(label) and img:
            label = img.get("alt", "").strip()
        match = heading.match(label)
        if not match:
            continue
        key = figure_key(match[0])
        if not key:
            continue
        link = node.select_one("a[data-supp-info-image], a[href*='/figures/'], a[href^='figure/']")
        if not link and title:
            link = title.find("a", href=True)
        caption = node.find("figcaption") if is_figure else node.find_next_sibling(["p", "div"])
        if is_figure and not caption and img:
            for ref in img.get("aria-describedby", "").split():
                caption = node.find(id=ref)
                if caption:
                    break
        if is_figure and not caption:
            caption = node.select_one(".c-article-figure-description, .figure-caption")
        text = caption.get_text(" ", strip=True) if caption else ""
        graphic = (link.get("data-supp-info-image") if link else "") or (img.get("src") if img else "")
        panels = {}
        if caption and target and key[:2] == target[:2]:
            panels = _panel_evidence((tag.get_text(strip=True) for tag in caption.select("b,strong")), target)
        entry = {"label": match[0], **panels, "caption": (label if text == label else label + " " + text)[:3500],
                 "graphic": _web_link(base, graphic), "page_url": _web_link(base, link.get("href") if link else "")}
        if key not in figures or (entry["graphic"] and not figures[key]["graphic"]):
            figures[key] = entry

    for anchor in soup.select("a[href]"):
        href = _web_link(base, anchor["href"])
        label = anchor.get_text(" ", strip=True)
        if not href or not (re.match(r"(?i)^(?:source data|supplement(?:ary|al)?|additional file)\b", label)
                            or re.search(r"(?i)\.(?:xlsx?|csv|tsv|zip|rds|h5ad)(?:[?#]|$)", href)):
            continue
        title = re.sub(r"(?i)^source\s+data\s*(?:for\s+)?[:\-–]?\s*", "", label)
        match = heading.match(title)
        key = figure_key(match[0]) if match else None
        related = bool(key and target and key[:2] == target[:2])
        if href not in attachments or related:
            attachments[href] = {"href": href, "label": label[:300], "matches_figure": related}
    files = sorted(attachments.values(), key=lambda item: not item["matches_figure"])
    return {"figure_count": len(figures), "matched_figures": [v for k, v in figures.items()
            if target and k[:2] == target[:2] and (not k[2] or not target[2] or k[2] == target[2])][:3],
            "all_figure_labels": [v["label"] for v in figures.values()][:25],
            "attachment_count": len(files), "supplementary_files": files[:40]}


def fetch_url(url: str, max_chars: int = 8000, *, figure_id: str = "", evidence_dir: Path | None = None) -> dict[str, Any]:
    """Cleanly fetch a JSON, XML, Markdown, plain-text, or HTML URL with Accept: */*."""
    target = url.strip()
    if not target.startswith(("http://", "https://")):
        return {"ok": False, "error": f"Invalid URL: {url}"}

    try:
        with requests.get(target, headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
                          timeout=(10, 25), stream=True) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            media = ctype.partition(";")[0].strip()
            length = resp.headers.get("Content-Length")
            length = int(length) if length and length.isdigit() else None
            if resp.status_code != 200:
                excerpt = next(resp.iter_content(512), b"")
                # A missing URL, service outage or throttled index cannot
                # establish anything about the article's access conditions.
                status = {
                    401: "authentication_required", 402: "payment_required",
                    403: "access_denied", 404: "not_found", 410: "gone",
                    408: "request_timeout", 429: "rate_limited",
                }.get(resp.status_code, "server_error" if resp.status_code >= 500 else "http_error")
                return {"ok": False, "access_status": status,
                        "source_url": resp.url, "http_status": resp.status_code,
                        "error_excerpt": excerpt.decode("utf-8", errors="replace")[:300]}

            def binary_file():
                return {"ok": False, "access_status": "binary_file", "source_url": resp.url,
                        "content_type": ctype, "content_length": length,
                        "note": "This is a file, not a text page. Check its size and use download_to_job only if needed."}

            if (media.startswith(("image/", "video/", "audio/"))
                    or media in {"application/pdf", "application/zip", "application/gzip",
                                 "application/x-gzip", "application/x-tar", "application/x-7z-compressed"}
                    or (not media.startswith("text/") and re.search(
                        r"\.(?:zip|7z|gz|tgz|tar|bz2|xz|pdf|h5ad|hdf5|rds|xlsx)(?:[?#]|$)", resp.url, re.I))):
                return binary_file()
            # Cap decoded bytes as well as the final excerpt. Large text pages
            # may contain source links well past the displayed prefix.
            cap = 2 * 1024 * 1024
            data = bytearray()
            capped = False
            for chunk in resp.iter_content(16384):
                if not data and (chunk.startswith((b"PK\x03\x04", b"\x1f\x8b", b"%PDF-", b"\x89PNG"))
                                 or b"\0" in chunk[:512] and not chunk.startswith((b"\xff\xfe", b"\xfe\xff"))):
                    return binary_file()
                data.extend(chunk[:cap + 1 - len(data)])
                if len(data) > cap:
                    capped = True
                    break
            encoding = resp.encoding or "utf-8-sig"
            if encoding.lower() == "iso-8859-1" and "charset" not in ctype:
                encoding = "utf-8-sig"
            raw_text = data[:cap].decode(encoding, errors="replace")
    except (requests.RequestException, LookupError, ValueError, OSError) as e:
        return {"ok": False, "access_status": "fetch_failed", "source_url": target, "error": str(e)}

    limit = min(max(int(max_chars), 500), 12000)

    if "json" in ctype or raw_text.lstrip().startswith(("{", "[")):
        extracted = _extract_links_and_accessions(raw_text)
        return {
            "ok": True,
            "access_status": "json_ok",
            "source_url": resp.url,
            "content_type": ctype,
            "code_and_data_urls": extracted["code_and_data_urls"],
            "accessions": extracted["accessions"],
            "content": raw_text[:limit],
            "truncated": capped or len(raw_text) > limit,
        }

    xml_payload = (media in {"text/xml", "application/xml"} or media.endswith("+xml")
                   or re.match(r"(?i)^\s*<(?:\?xml\b|full-text-retrieval-response\b)", raw_text))
    if xml_payload and "xhtml" not in media and not re.search(r"(?i)<html\b", raw_text[:800]):
        response = {"ok": True, "access_status": "xml_ok", "source_url": resp.url,
                    "content_type": ctype, "content": raw_text[:limit],
                    "truncated": capped or len(raw_text) > limit}
        if capped:
            return response
        try:
            root = ET.fromstring(raw_text)
        except ET.ParseError:
            return {**response, "ok": False, "access_status": "invalid_xml"}
        tags = {node.tag.rsplit("}", 1)[-1] for node in root.iter()}
        # Some publisher "full text" APIs return a citation-only core even
        # with HTTP 200. Never register that response as full-text evidence.
        if "coredata" in tags and not tags.intersection({"body", "originalText", "figure", "fig"}):
            return {**response, "access_status": "metadata_only",
                    "note": "Citation metadata only. No article body or figure was returned."}
        if "article" in tags and tags.intersection({"body", "fig"}):
            response.update(_parse_epmc_xml(raw_text, figure_id=figure_id))
            if evidence_dir is not None:
                _save_evidence(response, evidence_dir, bytes(data), "xml")
        else:
            response.update(_extract_links_and_accessions(raw_text))
        return response

    if "text/plain" in ctype or target.lower().endswith((".md", ".txt", ".r", ".py", ".tsv", ".csv")):
        extracted = _extract_links_and_accessions(raw_text)
        return {
            "ok": True,
            "access_status": "text_ok",
            "source_url": resp.url,
            "content_type": ctype,
            "code_and_data_urls": extracted["code_and_data_urls"],
            "accessions": extracted["accessions"],
            "content": raw_text[:limit],
            "truncated": capped or len(raw_text) > limit,
        }

    soup = BeautifulSoup(raw_text, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    plain = soup.get_text(" ", strip=True)
    issue = html_access_issue(soup, title, plain)
    if issue:
        return {"ok": False, "source_url": resp.url, "page_title": title, **issue}

    norm_urls = [_web_link(resp.url, node.get("href") or node.get("src"))
                 for node in soup.select("a[href], img[src]")]
    extracted = _extract_links_and_accessions(plain + "\n" + "\n".join(norm_urls))
    details = _html_sources(soup, resp.url, figure_id) if figure_id or evidence_dir else {}
    if evidence_dir is not None and not capped:
        _save_evidence(details, evidence_dir, bytes(data), "html")
    return {
        **details,
        "ok": True,
        "access_status": "html_ok",
        "source_url": resp.url,
        "page_title": title,
        "code_and_data_urls": extracted["code_and_data_urls"],
        "accessions": extracted["accessions"],
        "content": plain[:limit],
        "truncated": capped or len(plain) > limit,
    }


def search_preprint_and_oa(title: str = "", doi: str = "") -> dict[str, Any]:
    """Query legal open-access & preprint metadata across OpenAlex, Europe PMC Preprints, Zenodo, and Crossref."""
    checks = {name: {"status": "not_queried"} for name in ("openalex", "europepmc", "zenodo", "crossref")}
    out: dict[str, Any] = {
        "source_checks": checks,
        "doi": doi,
        "title": title,
        "openalex": {},
        "preprints": [],
        "zenodo_records": [],
        "crossref_summary": {},
    }

    def query(name, url, path=(), params=None, *, record=False):
        """Only a successfully decoded result list can establish zero hits."""
        check = checks[name]
        try:
            response = _http_get(url, params=params, headers={"Accept": "application/json"}, timeout=20)
        except requests.RequestException as exc:
            check.update(status="request_error", error_type=type(exc).__name__)
            return None
        check.update(http_status=response.status_code)
        if response.status_code != 200:
            check.update(status="http_error")
            return None
        try:
            value = response.json()
            for field in path:
                value = value[field]
            if record:
                if not isinstance(value, dict) or not (value.get("id") or value.get("DOI") or value.get("title")):
                    raise ValueError
            elif not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            check.update(status="invalid_response")
            return None
        check.update(status="found" if value else "no_matches")
        return value

    # 1. OpenAlex OA locations
    try:
        if doi.strip():
            oa_url = f"https://api.openalex.org/works/https://doi.org/{doi.strip()}"
            work = query("openalex", oa_url, record=True)
        elif title.strip():
            results = query("openalex", "https://api.openalex.org/works", ("results",),
                            params={"search": title.strip(), "per-page": 2})
            work = results[0] if results else {}
        else:
            work = {}

        if work:
            locs = []
            for loc in (work.get("locations") or [])[:8]:
                locs.append(
                    {
                        "is_oa": loc.get("is_oa"),
                        "landing_page_url": loc.get("landing_page_url"),
                        "pdf_url": loc.get("pdf_url"),
                        "source_name": (loc.get("source") or {}).get("display_name"),
                    }
                )
            out["openalex"] = {
                "id": work.get("id", ""),
                "title": work.get("title", ""),
                "is_oa": (work.get("open_access") or {}).get("is_oa"),
                "oa_status": (work.get("open_access") or {}).get("oa_status"),
                "oa_url": (work.get("open_access") or {}).get("oa_url"),
                "locations": locs,
            }
    except (KeyError, TypeError, ValueError, AttributeError):
        checks["openalex"]["status"] = "invalid_response"

    # 2. Europe PMC Preprints (bioRxiv / medRxiv)
    if title.strip():
        try:
            short_title = " ".join(title.strip().split()[:10])
            records = query(
                "europepmc", "https://www.ebi.ac.uk/europepmc/webservices/rest/search", ("resultList", "result"),
                params={
                    "query": f'SRC:PPR AND "{short_title}"',
                    "format": "json",
                    "resultType": "core",
                    "pageSize": 3,
                },
            )
            if records:
                for item in records:
                    out["preprints"].append(
                        {
                            "title": item.get("title", ""),
                            "doi": item.get("doi", ""),
                            "id": item.get("id", ""),
                            "pubYear": item.get("pubYear", ""),
                            "publisher": (item.get("bookOrReportDetails") or {}).get("publisher", "")
                            or item.get("journalTitle", ""),
                            "url": f"https://doi.org/{item['doi']}" if item.get("doi") else "",
                        }
                    )
        except (KeyError, TypeError, ValueError, AttributeError):
            checks["europepmc"]["status"] = "invalid_response"

    # 3. Zenodo search (code/data archives)
    zenodo_q = f'"{doi.strip()}"' if doi.strip() else f'"{title.strip()}"'
    if zenodo_q != '""':
        try:
            hits = query("zenodo", "https://zenodo.org/api/records", ("hits", "hits"),
                         params={"q": zenodo_q, "size": 5})
            if hits:
                for h in hits:
                    meta = h.get("metadata") or {}
                    out["zenodo_records"].append(
                        {
                            "title": meta.get("title", ""),
                            "doi": h.get("doi", ""),
                            "html_url": (h.get("links") or {}).get("self_html")
                            or f"https://zenodo.org/records/{h.get('id', '')}",
                            "resource_type": (meta.get("resource_type") or {}).get("type", ""),
                            "description_excerpt": re.sub(r"<[^>]+>", "", meta.get("description") or "")[:300],
                        }
                    )
        except (KeyError, TypeError, ValueError, AttributeError):
            checks["zenodo"]["status"] = "invalid_response"

    # 4. Crossref metadata & update/correction info
    if doi.strip():
        try:
            msg = query("crossref", f"https://api.crossref.org/works/{doi.strip()}", ("message",), record=True)
            if msg:
                out["crossref_summary"] = {
                    "publisher": msg.get("publisher", ""),
                    "container_title": (msg.get("container-title") or [""])[0],
                    "authors": [
                        f"{a.get('given', '')} {a.get('family', '')}".strip()
                        for a in (msg.get("author") or [])[:12]
                    ],
                    "has_updates": bool(msg.get("update-to") or msg.get("updated-by")),
                    "links": [l.get("URL") for l in (msg.get("link") or [])[:5] if l.get("URL")],
                }
        except (KeyError, TypeError, ValueError, AttributeError):
            checks["crossref"]["status"] = "invalid_response"

    return out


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
