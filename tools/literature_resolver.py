"""Scientific literature, OA/preprint, and repository discovery helpers for PaperPlotxyAgent.

Uses public scholarly APIs (Europe PMC, OpenAlex, Crossref, Zenodo, GitHub REST API)
with honest status reporting—never fabricates DOIs, repository links, or full-text content.
"""
from __future__ import annotations

import hashlib
from html import unescape
import json
from pathlib import Path
import tempfile
import os
import re
import xml.etree.ElementTree as ET
from typing import Any

import requests
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit
from tools.attachment_citations import citation_identity, table_citations
from tools.repo_scanner import figure_key
from tools.repository_terms import repository_queries
from bs4 import BeautifulSoup

USER_AGENT = (
    "PaperPlotxyAgent/1.1 (scientific-figure-reproduction; "
    "https://github.com/xiangyu-star/PaperPlotxyAgent)"
)

_CELL_HOSTS = {"cell.com", "www.cell.com"}
_SCIENCE_DIRECT = {"sciencedirect.com", "www.sciencedirect.com"}
_ARTICLE_HOSTS = _CELL_HOSTS | _SCIENCE_DIRECT
_ELSEVIER_HOSTS = _ARTICLE_HOSTS | {"api.elsevier.com", "linkinghub.elsevier.com"}
_COMPACT_PII = re.compile(r"S\d{15}[\dX]", re.I)
_CELL_ARTICLE = re.compile(r"/([a-z][a-z0-9-]*)/(fulltext|abstract|supplemental|retrieve/pii)/([^/]+)/?$", re.I)
_SUPPLEMENT_LABEL = re.compile(
    r"^(?:source[ -]data|supplement(?:ary|al)?|additional[ -](?:file|material)|(?:table|data|document)\s+S\d+)\b",
    re.I,
)
_SUPPLEMENT_CONTEXT = re.compile(r"supplement|source[ _-]*data|attachment", re.I)
_TABULAR_FILE = re.compile(r"\.(?:xlsx?|csv|tsv|zip|rds|h5ad)(?:[?#]|$)", re.I)
_ATTACHMENT_FILE = re.compile(
    r"\.(?:xlsx?|xlsm|ods|csv|tsv|txt|json|zip|gz|tar|7z|rds|h5ad|pdf|docx?|pptx?|tiff?|png|jpe?g|svg|mp4)"
    r"(?:[?&#]|$)", re.I,
)
_PUBLISHED_MMC = re.compile(r"(?:^|[/_-])mmc\d+\.[a-z0-9]+(?:[?#]|$)", re.I)
_PMC_CLOUD = "pmc-oa-opendata.s3.amazonaws.com"
_FIGURE_TITLE = re.compile(
    r"^(?:(?:extended[ ._-]*data|ed|supp(?:lementary|lemental)?)[ ._-]*)?"
    r"fig(?:ure)?s?[ ._-]*s?[ ._-]*\d+[a-z]?\b", re.I,
)


def _pii(value: str) -> str:
    """Normalize a serial publication PII from an explicit identifier field."""
    value = unquote(value).strip().upper().removeprefix("PII:").strip().removeprefix("1-S2.0-")
    if re.fullmatch(r"S\d{4}-\d{4}\(\d{2}\)\d{5}-[\dX]", value):
        value = re.sub(r"[-()]", "", value)
    return value if _COMPACT_PII.fullmatch(value) else ""


def _publisher_pdf_pii(url: str) -> str:
    """Read an explicitly listed article PDF. A PII alone is never a PDF URL."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    path = unquote(parts.path)
    if parts.hostname in _CELL_HOSTS:
        if path.casefold() == "/action/showpdf":
            values = [v for k, items in parse_qs(parts.query).items() if k.lower() == "pii" for v in items]
            return _pii(values[0]) if len(values) == 1 else ""
        match = re.fullmatch(r"/[a-z][a-z0-9-]*/pdf/([^/]+)\.pdf", path, re.I)
    elif parts.hostname in _SCIENCE_DIRECT:
        match = re.fullmatch(r"/science/article/(?:abs/)?pii/([^/]+)/pdf/?", path, re.I)
    else:
        return ""
    return _pii(match[1]) if match else ""


def _publisher_pii(url: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    path = unquote(parts.path)
    if parts.hostname in _CELL_HOSTS:
        match = _CELL_ARTICLE.fullmatch(path)
    elif parts.hostname in _ELSEVIER_HOSTS:
        match = re.search(r"/pii[:/]([^/]+)/?$", path, re.I)
    else:
        return ""
    return _pii(match.group(match.lastindex)) if match else _publisher_pdf_pii(url)


def _publisher_routes(urls, identifiers=()) -> dict[str, Any]:
    """Report article-resolution routes separately from attachments actually listed."""
    base = urls[0] if urls else ""
    anchor = _publisher_pii(base)
    piids = [anchor] if anchor else list(dict.fromkeys(pii for value in identifiers if (pii := _pii(str(value)))))
    expected = set(piids)
    links = {}
    indexes = {}
    pdfs = {}
    for url in dict.fromkeys(urls):
        if not url:
            continue
        identifier = _publisher_pii(url)
        if not identifier or (expected and identifier not in expected):
            continue
        if _publisher_pdf_pii(url):
            if url != base:
                pdfs[url] = {"url": url, "source_url": base, "discovery_method": "publisher_pdf_link"}
            continue
        if identifier not in piids:
            piids.append(identifier)
        parts = urlsplit(url)
        if (url != base and parts.hostname == "api.elsevier.com"
                and urlsplit(base).hostname == parts.hostname
                and parts.path.lower().startswith("/content/article/")
                and urlsplit(base).path.lower().startswith("/content/article/")):
            continue
        if parts.hostname in _CELL_HOSTS:
            journal, page, _ = _CELL_ARTICLE.fullmatch(unquote(parts.path)).groups()
            if page.lower() != "supplemental":
                token = f"{identifier[:5]}-{identifier[5:9]}({identifier[9:11]}){identifier[11:16]}-{identifier[16]}"
                index_url = f"https://www.cell.com/{journal}/supplemental/{token}"
                indexes[index_url] = {"url": index_url, "kind": "index", "status": "candidate",
                                      "source_url": url, "discovery_method": "known_cell_article_route"}
        links[url] = {"url": url, "pii": identifier, "status": "observed"}
    for identifier in piids:
        if not any(item["pii"] == identifier and "/science/article/" in url for url, item in links.items()):
            landing = f"https://www.sciencedirect.com/science/article/pii/{identifier}"
            links[landing] = {"url": landing, "pii": identifier, "status": "candidate"}
    return {
        **({"article_identifiers": {"pii": piids[:8]}} if piids else {}),
        **({"publisher_links": list(links.values())[:10]} if links else {}),
        **({"supplementary_indexes": list(indexes.values())[:8]} if indexes else {}),
        **({"article_pdf_links": list(pdfs.values())[:8]} if pdfs else {}),
    }


def _matches_attachment(label: str, figure_id: str) -> bool:
    target = figure_key(figure_id)
    if not target:
        return False
    title = re.sub(r"^source\s+data\s*(?:for\s+)?[:\-–]?\s*", "", label, flags=re.I)
    candidates = [title]
    relation = re.search(r"\b(?:related to|associated with|source data for)\s+(.+)", label, re.I)
    if relation:
        # In the publisher's "Related to Figures N, M, and S1" label, later
        # identifiers inherit the figure prefix from the first one.
        parts = re.split(r"\s*(?:,|\band\b)\s*", relation[1], flags=re.I)
        candidates.extend(f"Figure {part}" if re.fullmatch(r"S?\d+[A-Z]?", part, re.I) else part
                          for part in parts if part)
    for title in candidates:
        match = _FIGURE_TITLE.match(title)
        if match:
            key = figure_key(re.sub(r"(?i)\b(fig(?:ure)?)s\b", r"\1", match[0]))
            if key and key[:2] == target[:2] and (not key[2] or not target[2] or key[2] == target[2]):
                return True
    return False


def _attachment_field(href, label, *, base, figure_id, method, explicit=False, xml_member=False):
    """Keep the published locator or URL, with its evidence and access meaning."""
    if not isinstance(href, str) or not href.strip():
        return None
    href = href.strip()
    url = _web_link(base, href)
    if not url and (not xml_member or re.match(r"^[a-z][a-z0-9+.-]*:", href, re.I)
                    or href.startswith(("#", "//"))):
        return None
    filename = unquote(url or href)
    if _TABULAR_FILE.search(filename) or _PUBLISHED_MMC.search(filename):
        kind = "file"
    elif explicit or _SUPPLEMENT_LABEL.match(label):
        kind = "file" if xml_member or _ATTACHMENT_FILE.search(filename) else "index"
    else:
        return None
    return {
        "href": href if xml_member else url,
        "label": label[:300],
        "matches_figure": _matches_attachment(label, figure_id),
        "kind": kind,
        "source_url": base,
        "discovery_method": method,
        **({"url": url, "status": "listed"} if kind == "index" else {}),
        **({"url": url} if xml_member and url and href.startswith(("http://", "https://", "/")) else {}),
    }


def _belongs_to_article(url, identifiers):
    """Reject foreign article and CDN links when the response has an article identity."""
    if not identifiers or not url:
        return True
    identifier = _publisher_pii(url)
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if not identifier and parts.hostname == "ars.els-cdn.com":
        match = re.match(r"/content/image/1-s2\.0-(S\d{15}[\dX])-", unquote(parts.path), re.I)
        identifier = _pii(match[1]) if match else ""
    return not identifier or identifier in identifiers


def _attachment_inventory(entries, existing_indexes=(), *, article_ids=()) -> dict[str, Any]:
    files, indexes = {}, {index["url"]: index for index in existing_indexes}
    for entry in filter(None, entries):
        if not _belongs_to_article(entry["href"], article_ids):
            continue
        if entry["kind"] == "index":
            indexes[entry["url"]] = entry
            continue
        href = entry["href"]
        previous = files.get(href)
        if previous is None or entry["matches_figure"] or (entry["label"] and not previous["label"]):
            files[href] = entry
    ordered = sorted(files.values(), key=lambda entry: (
        not entry["matches_figure"], not _PUBLISHED_MMC.search(unquote(entry["href"])),
    ))
    highlighted = [entry for entry in ordered
                   if entry["matches_figure"] or _PUBLISHED_MMC.search(unquote(entry["href"]))]
    return {"attachment_count": len(ordered), "supplementary_files": ordered[:40],
            **({"supplementary_candidates": highlighted[:8]} if highlighted else {}),
            **({"supplementary_indexes": list(indexes.values())[:12]} if indexes else {})}


def _merge_article_resources(result, evidence):
    known = result.get("article_identifiers", {}).get("pii", [])
    incoming = evidence.get("article_identifiers", {}).get("pii", [])
    if known and incoming and set(known).isdisjoint(incoming):
        return
    current_doi = _doi_key(result.get("source_article_doi"))
    incoming_doi = _doi_key(evidence.get("source_article_doi") or evidence.get("doi"))
    if current_doi and incoming_doi and current_doi != incoming_doi:
        return
    # Keep each source's claim separate. Do not change the status of the request
    # or promote a metadata record to a retrieved document when merging it.
    for key in ("publisher_access", "europepmc_access", "crossref_licenses"):
        if evidence.get(key):
            result.setdefault(key, evidence[key])
    for key in ("publisher_links", "supplementary_indexes", "article_pdf_links", "article_fulltext_links"):
        merged = {item.get("url") or item["href"]: item for item in result.get(key, [])}
        for item in evidence.get(key, []):
            link = item.get("url") or item["href"]
            if not _belongs_to_article(link, known):
                continue
            if link not in merged or item.get("status") in {"listed", "observed"}:
                merged[link] = item
        if merged:
            result[key] = list(merged.values())[:12]
    identifiers = known or incoming
    if identifiers:
        result["article_identifiers"] = {"pii": list(dict.fromkeys(identifiers))[:8]}
    if evidence.get("supplementary_files"):
        entries = result.get("supplementary_files", []) + evidence["supplementary_files"]
        inventory = _attachment_inventory(entries, article_ids=identifiers)
        result["attachment_count"] = max(result.get("attachment_count", 0),
                                         evidence.get("attachment_count", 0), inventory["attachment_count"])
        result["supplementary_files"] = inventory["supplementary_files"]
        if inventory.get("supplementary_candidates"):
            result["supplementary_candidates"] = inventory["supplementary_candidates"]


def _follow_supplementary_index(result, metadata, target_url, figure_id, evidence_dir):
    """Check one public listing and, if necessary, one PII article landing."""
    _merge_article_resources(result, _publisher_routes([target_url, result.get("source_url", "")]))
    _merge_article_resources(result, metadata)
    if result.get("access_status") not in {"html_ok", "xml_ok", "json_ok", "metadata_only", "locator_only", "redirect_only"}:
        return
    fetched_url = result.get("source_url") or target_url
    visited = {target_url.split("#")[0], fetched_url.split("#")[0]}
    checks = []
    identifiers = result.get("article_identifiers", {}).get("pii", [])
    owner = _publisher_pii(target_url) or _publisher_pii(fetched_url)
    if not owner and len(identifiers) == 1:
        owner = identifiers[0]

    def eligible(candidate, source):
        parts = urlsplit(candidate)
        origin = urlsplit(source)
        if parts.scheme != "https" or not parts.hostname or candidate.split("#")[0] in visited:
            return False
        if owner and not _belongs_to_article(candidate, [owner]):
            return False
        return parts.hostname == origin.hostname or (
            parts.hostname in _ELSEVIER_HOSTS and origin.hostname in _ELSEVIER_HOSTS
        )

    def open_public_page(url, role):
        visited.add(url.split("#")[0])
        page = fetch_url(url, max_chars=5000, figure_id=figure_id, evidence_dir=evidence_dir,
                         collect_article_sources=True, follow_redirects=False)
        checks.append({"url": url, "kind": role, **{key: page[key] for key in (
            "access_status", "source_url", "http_status", "saved_html", "saved_xml", "redirect_url"
        ) if key in page}})
        _merge_article_resources(result, page)
        return page

    def index_url(source):
        candidates = [item for item in result.get("supplementary_indexes", [])
                      if item["kind"] == "index" and eligible(item["url"], source)]
        candidates.sort(key=lambda item: item["status"] != "listed")
        return candidates[0]["url"] if candidates else ""

    index = index_url(fetched_url)
    unresolved = result.get("access_status") in {"metadata_only", "locator_only", "redirect_only"}
    inferred_index = index and not any(row.get("url") == index and row.get("status") == "listed"
                                       for row in result.get("supplementary_indexes", []))
    if (not index or (inferred_index and result["access_status"] == "metadata_only")) and (
            not result.get("attachment_count") and unresolved):
        destination = result.get("redirect_url")
        # Elsevier's prism:url and rel=self are aliases of the API request.
        # Spend the single landing-page check on an observed public article,
        # ahead of an inferred landing, never on another representation of self.
        links = [{"url": destination, "status": "observed"}] if destination else []
        links.extend(result.get("publisher_links", []))
        links.sort(key=lambda item: (item["status"] != "observed",
                                     urlsplit(item["url"]).hostname not in _ARTICLE_HOSTS))
        for item in links:
            link = item["url"]
            if urlsplit(link).hostname == "api.elsevier.com" or _publisher_pdf_pii(link):
                continue
            link_pii = _publisher_pii(link)
            if link_pii and link_pii != owner:
                continue
            if eligible(link, fetched_url) and (link == destination or link_pii):
                article = open_public_page(link, "article_landing")
                index = ""
                if article["access_status"] in {"html_ok", "xml_ok", "json_ok"}:
                    index = index_url(article["source_url"])
                break
    if index:
        open_public_page(index, "supplementary_index")
    if checks:
        result["supplementary_index_checks"] = checks


_ATTACHMENT_COLLECTIONS = {
    "supplementarymaterial", "supplementalmaterial", "supplementaryfiles", "supplementalfiles",
    "supplements", "attachments", "supportinginformation",
}
_URL_FIELDS = ("contentUrl", "content_url", "downloadUrl", "download_url", "fileUrl", "file_url",
               "download", "href", "@href", "url", "URL")


def _structured_resources(payload, base, figure_id="") -> tuple[list, list, list]:
    """Read explicit links and identifiers from article metadata and attachment records."""
    attachments, urls, identifiers = [], [], []
    pending = [(payload, False, "")]
    while pending:
        node, in_collection, label = pending.pop()
        if isinstance(node, list):
            pending.extend((item, in_collection, label) for item in reversed(node))
        elif isinstance(node, dict):
            label = next((node[key] for key in ("name", "title", "label", "caption", "description")
                          if isinstance(node.get(key), str) and node[key].strip()), label)
            mime_record = "DataDownload" in str(node.get("@type", ""))
            for key in _URL_FIELDS:
                value = node.get(key)
                if not isinstance(value, str):
                    continue
                link = _web_link(base, value)
                if link and _publisher_pii(link):
                    urls.append(link)
                if in_collection or _SUPPLEMENT_LABEL.match(label) or mime_record or _PUBLISHED_MMC.search(value):
                    attachments.append(_attachment_field(
                        value, label, base=base, figure_id=figure_id, method="structured_metadata",
                        explicit=in_collection or mime_record,
                    ))
            for key, value in reversed(list(node.items())):
                name = re.sub(r"[^a-z]", "", key.lower())
                if name in {"pii", "dcidentifier", "alternativeid", "eid", "articleeid"}:
                    identifiers.extend(value if isinstance(value, list) else [value])
                # fullTextUrlList carries per-link restrictions. Only the dedicated
                # handler below may expose those URLs as possible article sources.
                if name in {"citation", "reference", "references", "bibliography", "relatedarticles",
                            "relatedarticle", "recommendations", "fulltexturllist", "license"} or key in _URL_FIELDS:
                    continue
                collection = in_collection or name in _ATTACHMENT_COLLECTIONS
                if isinstance(value, (dict, list)) or (collection and isinstance(value, str) and name in _ATTACHMENT_COLLECTIONS):
                    pending.append((value, collection, label))
        elif in_collection and isinstance(node, str):
            # Bare strings in a file list must themselves be locators, not captions.
            if node.startswith(("https://", "http://", "/", "./")) or _ATTACHMENT_FILE.search(node):
                attachments.append(_attachment_field(
                    node, label, base=base, figure_id=figure_id, method="structured_metadata", explicit=True,
                ))
    return attachments, urls, identifiers


def _doi_key(value) -> str:
    if not isinstance(value, str):
        return ""
    value = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value.strip(), flags=re.I)
    return value.casefold() if re.fullmatch(r"10\.\d{4,9}/\S+", value) else ""


def _search_scope(payload, url, paper_query):
    """Keep a search page available for browsing, but attribute leads to one paper only."""
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    if parts.hostname == "api.crossref.org" and path == "/works":
        fields = ("message", "items")
    elif parts.hostname == "api.openalex.org" and path == "/works":
        fields = ("results",)
    elif parts.hostname in {"www.ebi.ac.uk", "europepmc.org"} and path.endswith("/rest/search"):
        fields = ("resultList", "result")
    else:
        return payload, {}

    records = payload
    for field in fields:
        records = records.get(field) if isinstance(records, dict) else None
    if not isinstance(records, list):
        return None, {"search_scope": "unparsed_search"}
    target = _doi_key(paper_query)
    matches, candidates = [], []
    for row in records:
        if not isinstance(row, dict):
            continue
        doi = _doi_key(row.get("DOI") or row.get("doi"))
        if target and doi == target:
            matches.append(row)
        title = row.get("title") or row.get("display_name") or ""
        if isinstance(title, list):
            title = next((item for item in title if isinstance(item, str)), "")
        if len(candidates) < 8:
            candidates.append({"doi": doi, "title": str(title)[:220]})
    if len(matches) == 1:
        return matches[0], {"search_scope": "exact_doi", "selected_article_doi": target,
                            "search_result_count": len(records)}
    if not target and len(records) == 1 and isinstance(records[0], dict):
        return records[0], {"search_scope": "single_candidate", "search_result_count": 1}
    return None, {"search_scope": "candidates_only", "search_result_count": len(records),
                  "search_candidates": candidates}


def _publisher_core(fields, base):
    """Use only article-level declarations, distinct from actual full-text access."""
    publisher = {}
    if doi := _doi_key(fields.get("doi")):
        publisher["source_article_doi"] = doi
    access = str(fields.get("openaccessArticle", fields.get("openaccess", ""))).lower()
    if access in {"1", "true", "0", "false"}:
        publisher["is_open_access"] = access in {"1", "true"}
    license_url = fields.get("openaccessUserLicense", "")
    if isinstance(license_url, str) and license_url.startswith(("http://", "https://")) and _web_link(base, license_url):
        publisher["open_access_license"] = license_url
    if "is_open_access" in publisher or "open_access_license" in publisher:
        publisher["publisher_access"] = {"is_open_access": publisher.get("is_open_access"),
                                         "license": publisher.get("open_access_license"), "source_url": base}
    return publisher


def _index_access(payload, base):
    """Describe an index record. Missing local holdings say nothing about other hosts."""
    if not isinstance(payload, dict):
        return {}
    parts = urlsplit(base)
    if parts.hostname == "europepmc.org" or (
            parts.hostname == "www.ebi.ac.uk" and parts.path.startswith("/europepmc/")):
        def flag(key):
            return {"Y": True, "N": False}.get(str(payload.get(key, "")).strip().upper())

        fulltext = payload.get("fullTextUrlList")
        links = fulltext.get("fullTextUrl") if isinstance(fulltext, dict) else None
        codes = sorted({row["availabilityCode"] for row in links if isinstance(row, dict)
                        and isinstance(row.get("availabilityCode"), str)}) if isinstance(links, list) else []
        license_text = payload.get("license")
        local = {"is_open_access": flag("isOpenAccess"), "has_pdf": flag("hasPDF"),
                 "has_supplement": flag("hasSuppl"),
                 "license": license_text[:300] if isinstance(license_text, str) else None,
                 "availability_codes": codes}
        return {"europepmc_access": local, "is_open_access": True if local["is_open_access"] else None}
    if parts.hostname != "api.crossref.org":
        return {}
    record = payload.get("message", payload)
    if not isinstance(record, dict) or not _doi_key(record.get("DOI")):
        return {}
    # Crossref can mix text-mining terms, future licenses and version-specific
    # declarations. None of these is itself an OA status or a PDF download.
    licenses = []
    rows = record.get("license")
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict):
            continue
        url = row.get("URL")
        if not isinstance(url, str) or not url.startswith(("https://", "http://")) or not _web_link(base, url):
            continue
        start = row.get("start")
        licenses.append({"url": url, "content_version": row.get("content-version"),
                         "start": start.get("date-time") if isinstance(start, dict) else None})
    return {"is_open_access": None, **({"crossref_licenses": licenses[:12]} if licenses else {})}


def _biostudies_metadata(payload, base):
    """Handle public Europe PMC deposits separately from arbitrary JSON file lists.

    Do not infer a parent directory from an accession suffix. BioStudies uses
    several historical path formats and publishes the actual location in info.
    """
    parts = urlsplit(base)
    if parts.netloc != "www.ebi.ac.uk" or not parts.path.startswith("/biostudies/api/v1/studies/"):
        return None
    matched = re.fullmatch(r"/biostudies/api/v1/studies/(S-EPMC([1-9]\d{0,11}))(/info)?/?", parts.path)
    if not matched:
        return None
    if parts.scheme != "https" or parts.query or parts.fragment or not isinstance(payload, dict):
        return {}
    accession, number, info = matched.groups()
    pmcid = "PMC" + number
    if info:
        rel = payload.get("relPath")
        link = payload.get("httpLink")
        if (payload.get("isPublic") is not True or not isinstance(rel, str)
                or not re.fullmatch(r"S-EPMC/[\w-]{1,44}/" + accession, rel, re.ASCII)
                or link != "https://ftp.ebi.ac.uk/pub/databases/biostudies/" + rel):
            return {}
        return {"biostudies_file_directory": link + "/Files/", "biostudies_accession": accession}
    section = payload.get("section")
    if (payload.get("accno") != accession or not isinstance(section, dict)
            or not isinstance(section.get("subsections"), list)
            or not isinstance(section.get("files"), list)):
        return {}
    publications = [s for s in section["subsections"] if isinstance(s, dict) and s.get("type") == "Publication"]
    if len(publications) != 1 or not isinstance(publications[0].get("links"), list):
        return {}
    ids, dois = set(), set()
    for group in publications[0]["links"]:
        for item in group if isinstance(group, list) else [group]:
            if not isinstance(item, dict) or not isinstance(item.get("attributes"), list):
                continue
            value = item.get("url")
            if not isinstance(value, str):
                continue
            for key in item["attributes"]:
                if not isinstance(key, dict) or key.get("name") != "Type":
                    continue
                if key.get("value") == "PMC":
                    ids.add(value)
                if key.get("value") == "DOI" and _doi_key(value):
                    dois.add(_doi_key(value))
    if ids != {pmcid} or len(dois) > 1:
        return {}
    listed = {}
    for group in section["files"]:
        for item in group if isinstance(group, list) else [group]:
            if not isinstance(item, dict) or item.get("type") != "file":
                continue
            path = item.get("path")
            if (not isinstance(path, str) or len(path) > 220 or not path.isprintable()
                    or not path.strip() or path.strip() != path or re.search(r"[\\/:?#%]", path)
                    or path in {".", ".."}):
                continue
            href = f"https://www.ebi.ac.uk/biostudies/files/{accession}/" + quote(path, safe="")
            listed[href] = {"kind": "file", "href": href, "label": path, "matches_figure": False,
                            "source_url": base, "discovery_method": "biostudies_study_file",
                            "status": "candidate"}
    if not listed:
        return {}
    info_link = {"kind": "index", "status": "candidate", "source_url": base,
                 "url": base.rstrip("/") + "/info", "discovery_method": "biostudies_public_location"}
    return {"biostudies_accession": accession, "pmcid": pmcid,
            **({"source_article_doi": next(iter(dois))} if dois else {}),
            **_attachment_inventory(listed.values(), [info_link])}


def _metadata_sources(payload, base, figure_id="") -> dict[str, Any]:
    study = _biostudies_metadata(payload, base)
    if study is not None:
        return study
    entries, urls, ids = _structured_resources(payload, base, figure_id)
    routes = _publisher_routes([base, *urls], ids)
    article_ids = routes.get("article_identifiers", {}).get("pii", [])
    resources = _attachment_inventory(entries, routes.get("supplementary_indexes", []), article_ids=article_ids)
    if not resources["attachment_count"] and "supplementary_indexes" not in resources:
        resources = {}
    resources.update(_index_access(payload, base))
    if isinstance(payload, dict) and urlsplit(base).hostname == "api.elsevier.com":
        record = payload.get("full-text-retrieval-response") or payload.get("attachment-metadata-response")
        if isinstance(record, dict) and isinstance(record.get("coredata"), dict):
            fields = {key.rsplit(":", 1)[-1]: value for key, value in record["coredata"].items()}
            resources.update(_publisher_core(fields, base))
            if not any(record.get(key) for key in ("originalText", "body", "figure", "fig")):
                resources["access_status"] = "metadata_only"
    fulltext = payload.get("fullTextUrlList") if isinstance(payload, dict) else None
    links = fulltext.get("fullTextUrl") if isinstance(fulltext, dict) else None
    if isinstance(links, list):
        for entry in links:
            if not isinstance(entry, dict) or entry.get("availabilityCode") not in {"OA", "F"}:
                continue
            url = _web_link(base, entry.get("url"))
            if url and _belongs_to_article(url, article_ids):
                key = "article_pdf_links" if str(entry.get("documentStyle")).lower() == "pdf" else "article_fulltext_links"
                resources.setdefault(key, []).append({"url": url, "source_url": base, "status": "listed",
                                                      "availability_code": entry["availabilityCode"],
                                                      "discovery_method": "europepmc_fulltext"})
    return {**routes, **resources}


def _repository_files(payload, source_url) -> dict[str, Any]:
    """Expose the actual file list in an opened Zenodo record's public API."""
    parts = urlsplit(source_url)
    if (parts.hostname != "zenodo.org" or not re.fullmatch(r"/api/records/\d+/?", parts.path)
            or not isinstance(payload, dict) or not isinstance(payload.get("files"), list)):
        return {}
    files = []
    for row in payload["files"]:
        if not isinstance(row, dict):
            continue
        links = row.get("links") or {}
        if not isinstance(links, dict):
            continue
        url = _web_link(source_url, links.get("content") or links.get("download") or links.get("self") or "")
        if url and row.get("key"):
            files.append({"name": row["key"], "url": url, "size_bytes": row.get("size"), "source_url": source_url})
    return {"repository_file_count": len(files), "repository_files": files[:40]}


def _pmc_cloud_records(root, source_url) -> dict[str, Any]:
    parts = urlsplit(source_url)
    prefix = next(iter(parse_qs(parts.query).get("prefix", [])), "")
    match = re.fullmatch(r"metadata/(PMC\d+)\.", prefix)
    if parts.hostname != _PMC_CLOUD or not match or root.tag.rsplit("}", 1)[-1] != "ListBucketResult":
        return {}
    records = []
    for node in root.iter():
        key = node.text or ""
        if node.tag.rsplit("}", 1)[-1] == "Key" and re.fullmatch(re.escape(prefix) + r"\d+\.json", key):
            records.append({"pmcid": match[1], "version": key.split(".")[-2],
                            "url": f"https://{_PMC_CLOUD}/{key}", "source_url": source_url})
    return {"article_archive_records": records[:20]}


def _pmc_cloud_metadata(payload, source_url) -> dict[str, Any]:
    parts = urlsplit(source_url)
    match = re.fullmatch(r"/metadata/(PMC\d+)\.(\d+)\.json", parts.path)
    if parts.hostname != _PMC_CLOUD or not match or not isinstance(payload, dict):
        return {}
    if payload.get("pmcid") != match[1] or str(payload.get("version")) != match[2]:
        return {}

    def https_asset(value):
        if not isinstance(value, str):
            return ""
        try:
            asset = urlsplit(value)
        except ValueError:
            return ""
        if asset.scheme == "s3" and asset.netloc == "pmc-oa-opendata":
            asset = asset._replace(scheme="https", netloc=_PMC_CLOUD)
        if (asset.scheme == "https" and asset.netloc == _PMC_CLOUD
                and asset.path.startswith(f"/{match[1]}.{match[2]}/")
                and ".." not in unquote(asset.path).split("/")):
            return asset.geturl()
        return ""

    pdf = https_asset(payload.get("pdf_url"))
    xml = https_asset(payload.get("xml_url"))
    media = payload.get("media_urls")
    if not isinstance(media, list):
        media = []
    return {
        "article_archive_metadata": {"pmcid": match[1], "version": match[2], "doi": payload.get("doi"),
                                     "license": payload.get("license_code"), "source_url": source_url,
                                     **({"xml_url": xml} if xml else {})},
        **({"article_pdf_links": [{"href": payload["pdf_url"], "url": pdf, "source_url": source_url,
                                   "discovery_method": "pmc_public_archive_metadata"}]} if pdf else {}),
        "repository_files": [
            {"name": urlsplit(url).path.rsplit("/", 1)[-1], "url": url, "source_url": source_url}
            for asset in media if (url := https_asset(asset))
        ][:40],
    }


def _archive_index(pmcid, xml_url):
    return {"url": f"https://{_PMC_CLOUD}/?list-type=2&prefix=metadata%2F{pmcid}.",
            "pmcid": pmcid, "source_url": xml_url, "discovery_method": "pmc_public_archive_index"}


def _resolve_archive_pdf(parsed, *, missing_xml=False):
    """Resolve a relative JATS self-uri or recover a public copy after an XML outage."""
    index = parsed["article_archive_indexes"][0]
    doi = parsed.get("source_article_doi", "").strip().casefold()
    version = parsed.get("source_article_version", "")
    if not missing_xml and (not doi or any(link.get("url") for link in parsed["article_pdf_links"])):
        return
    checks = parsed["article_archive_checks"] = []

    def request(url):
        result = fetch_url(url, max_chars=500, follow_redirects=False)
        checks.append({"url": url, "access_status": result.get("access_status", "unavailable")})
        return result

    records = request(index["url"]).get("article_archive_records", [])
    if not records:
        return
    parsed["article_archive_records"] = records
    # An ambiguous version remains an explicit choice for the investigator.
    candidates = [r for r in records if not version or r["version"] == version]
    if len(candidates) != 1:
        return
    entry = request(candidates[0]["url"])
    metadata = entry.get("article_archive_metadata") or {}
    if (metadata.get("pmcid") != index["pmcid"] or metadata.get("version") != candidates[0]["version"]
            or (doi and str(metadata.get("doi")).strip().casefold() != doi)):
        checks[-1]["identity"] = "unconfirmed"
        return
    checks[-1]["identity"] = "matched"
    parsed["article_archive_metadata"] = metadata
    parsed["article_pdf_links"] = entry.get("article_pdf_links", []) + parsed.get("article_pdf_links", [])
    if missing_xml:
        parsed["repository_files"] = entry.get("repository_files", [])
    files = {row["name"]: row["url"] for row in entry.get("repository_files", [])}
    for figure in parsed.get("matched_figures", []):
        graphic = figure.get("graphic")
        if graphic in files:
            figure["url"] = files[graphic]


def _archive_fulltext(pmcid, doi, xml_url, figure_id, evidence_dir):
    """Keep the public PDF and metadata available if either XML server is down."""
    parsed = {"article_archive_indexes": [_archive_index(pmcid, xml_url)], "source_article_doi": doi}
    _resolve_archive_pdf(parsed, missing_xml=True)
    metadata = parsed.get("article_archive_metadata", {})
    if not metadata:
        return {}
    parsed.update(access_status="metadata_only", source_url=metadata["source_url"], pmcid=pmcid,
                  source_article_doi=metadata["doi"], source_article_version=metadata["version"],
                  figure_id=figure_id)
    if not metadata.get("xml_url"):
        return parsed
    page = fetch_url(metadata["xml_url"], figure_id=figure_id, evidence_dir=evidence_dir,
                     follow_redirects=False)
    if ("saved_xml" not in page
            or (page.get("source_article_version") and page["source_article_version"] != metadata["version"])
            or (metadata["doi"] and str(page.get("source_article_doi")).casefold() != str(metadata["doi"]).casefold())):
        return parsed
    files = {row["name"]: row["url"] for row in parsed.pop("repository_files")}
    for figure in page.get("matched_figures", []):
        graphic = figure.get("graphic")
        if graphic in files:
            figure["url"] = files[graphic]
    page.pop("content", None)
    page["article_pdf_links"] = parsed["article_pdf_links"] + [
        row for row in page.get("article_pdf_links", []) if row not in parsed["article_pdf_links"]
    ]
    return {**parsed, **page, "access_status": "open_access_xml"}


_XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
_XML_SUPPLEMENTS = {
    "supplementary-material", "inline-supplementary-material", "supplementary-file",
    "supplementary-files", "supplemental-material", "supplemental-file", "attachment",
}


def _jats_byline(metadata, doi):
    """Use only a direct article byline. Do not borrow a surname from a reference or editor."""
    if not _doi_key(doi) or len(metadata) != 1:
        return {}

    def children(node, name):
        return [c for c in node if c.tag.rsplit("}", 1)[-1] == name]

    block = metadata[0]
    article_ids = [c for c in children(block, "article-id") if c.get("pub-id-type") == "doi"]
    authors = [c for group in children(block, "contrib-group") for c in children(group, "contrib")
               if c.get("contrib-type") == "author"]
    if len(article_ids) != 1 or not authors:
        return {}
    names = children(authors[0], "name")
    if len(names) != 1 or children(authors[0], "collab"):
        return {}
    family = children(names[0], "surname")
    if len(family) != 1:
        return {}
    surname = " ".join(_xml_text(family[0]).split())
    if not 1 <= len(surname) <= 80 or not all(c.isalpha() or c in " ’'-." for c in surname):
        return {}
    titles = [c for g in children(block, "title-group") for c in children(g, "article-title")]
    title = " ".join(_xml_text(titles[0]).split())[:400] if len(titles) == 1 else ""
    return {"source_first_surname": surname, **({"source_article_title": title} if title else {})}


def _xml_resources(root, base, figure_id):
    entries, urls, ids, pdfs = [], [], [], []
    article = next((node for node in root.iter() if node.tag.rsplit("}", 1)[-1] == "article"), None)
    front = [child for child in article if child.tag.rsplit("}", 1)[-1] == "front"] if article is not None else []
    metadata = [child for prefix in front for child in prefix if child.tag.rsplit("}", 1)[-1] == "article-meta"]
    pdf_parents = ([article] if article is not None else []) + metadata
    paper_locators = {child for parent in pdf_parents for child in parent
                      if child.tag.rsplit("}", 1)[-1] == "self-uri"}
    article_doi = next((_xml_text(child) for parent in metadata for child in parent
                        if child.tag.rsplit("}", 1)[-1] == "article-id" and child.get("pub-id-type") == "doi"), "")
    version = next((_xml_text(child).strip() for parent in metadata for child in parent
                    if child.tag.rsplit("}", 1)[-1] == "article-version"), "")
    # Publisher API metadata lives directly under coredata, not inside a JATS
    # article. Only the article's own fields can describe its identity or rights.
    core = next((node for node in root if node.tag.rsplit("}", 1)[-1] == "coredata"), None)
    fields = {child.tag.rsplit("}", 1)[-1]: _xml_text(child) for child in core} if core is not None else {}
    publisher = _publisher_core(fields, base)
    if fields:
        ids.extend(fields.get(name, "") for name in ("identifier", "eid", "article-eid", "pii"))
    excluded = {item for group in root.iter()
                if group.tag.rsplit("}", 1)[-1] in {"ref-list", "bibliography", "bib-reference", "sub-article"}
                for item in group.iter()}
    relationships = []
    for node in root.iter():
        if node in excluded:
            continue
        tag = node.tag.rsplit("}", 1)[-1]
        href = node.get(_XLINK_HREF) or node.get("href") or node.get("locator")
        kind = node.get("pub-id-type") or node.get("id-type") or node.get("object-id-type")
        if tag == "pii" or (tag in {"article-id", "object-id"} and (kind or "").lower() == "pii"):
            ids.append(_xml_text(node))
        link = _web_link(base, href or (_xml_text(node) if tag == "url" else ""))
        if link and _publisher_pii(link) and (core is None or node in core):
            urls.append(link)
        content_type = (node.get("content-type") or node.get("specific-use") or "").lower()
        if node in paper_locators and href and content_type in {"pdf", "application/pdf", "pmc-pdf"}:
            if link or not re.match(r"^[a-z][a-z0-9+.-]*:", href, re.I):
                pdfs.append({"href": href, "source_url": base, "discovery_method": "jats_pdf_self_uri",
                             **({"url": link} if link and href.startswith(("http://", "https://", "/")) else {})})
        if tag == "related-article" and node.get("related-article-type"):
            for item in node.iter():
                identifier = item.get(_XLINK_HREF) or item.get("href") or ""
                id_type = (item.get("ext-link-type") or item.get("pub-id-type") or "").lower()
                if id_type == "pmid" and identifier.isdigit():
                    url = f"https://pubmed.ncbi.nlm.nih.gov/{identifier}/"
                elif id_type == "doi" and re.fullmatch(r"10\.\d{4,9}/\S+", identifier, re.I):
                    url = f"https://doi.org/{identifier}"
                else:
                    url = _web_link(base, identifier) if identifier.startswith(("http://", "https://")) else ""
                if url:
                    relationships.append({"relationship": node.get("related-article-type"), "url": url,
                                          "label": _xml_text(item)[:300], "source_url": base})
        if tag in _XML_SUPPLEMENTS:
            label = " ".join(_xml_text(child) for child in node
                             if child.tag.rsplit("}", 1)[-1] in {"label", "caption", "title"}).strip()
            for item in node.iter():
                item_tag = item.tag.rsplit("}", 1)[-1]
                if item_tag not in _XML_SUPPLEMENTS | {"file", "link", "ext-link", "media", "graphic", "self-uri"}:
                    continue
                item_href = item.get(_XLINK_HREF) or item.get("href") or item.get("locator") or item.get("src")
                item_label = " ".join(_xml_text(child) for child in item
                                      if child.tag.rsplit("}", 1)[-1] in {"label", "caption", "title"}).strip()
                entries.append(_attachment_field(item_href, item_label or label or _xml_text(item),
                                                 base=base, figure_id=figure_id, method="xml_supplement",
                                                 explicit=True, xml_member=True))
        elif href and (_SUPPLEMENT_CONTEXT.search(node.get("rel", "")) or _PUBLISHED_MMC.search(href)):
            entries.append(_attachment_field(href, _xml_text(node), base=base, figure_id=figure_id,
                                             method="xml_link", explicit=True, xml_member=True))
    routes = _publisher_routes([base, *urls], ids)
    article_ids = routes.get("article_identifiers", {}).get("pii", [])
    pdfs = [pdf for pdf in pdfs if _belongs_to_article(pdf.get("url"), article_ids)]
    pdfs.extend(row for row in routes.pop("article_pdf_links", [])
                if not any(pdf.get("url") == row["url"] for pdf in pdfs))
    return {**routes, **publisher, **_jats_byline(metadata, article_doi),
            **({"source_article_doi": article_doi} if article_doi else {}),
            **({"source_article_version": version} if version.isdigit() else {}),
            **({"related_articles": relationships[:8]} if relationships else {}),
            **({"article_pdf_links": pdfs[:8]} if pdfs else {}),
            **_attachment_inventory(entries, routes.get("supplementary_indexes", []), article_ids=article_ids)}


def _pmc_supplements(pmcid, source_url) -> list[dict[str, str]]:
    return [{
        "url": f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/supplementaryFiles",
        "kind": "archive",
        "status": "candidate",
        "source_url": source_url,
        "discovery_method": "europe_pmc_supplement_bundle",
    }, {
        "url": "https://www.ebi.ac.uk/biostudies/api/v1/studies/S-E" + pmcid,
        "kind": "index",
        "status": "candidate",
        "source_url": source_url,
        "discovery_method": "biostudies_europe_pmc",
    }]


def listed_pmc_attachment(url, evidence, work, lookup):
    """Resolve one failed public attachment only from matching article records.

    Bind the PMC route to an intact same-task XML receipt, then require an
    independent accession, publication ID, DOI and exact file listing. Never
    guess supplementary numbering or an archive directory.
    """
    route = urlsplit(url)
    if (route.scheme != "https" or route.netloc not in {"pmc.ncbi.nlm.nih.gov", "europepmc.org"}
            or route.query or route.fragment):
        return {}
    match = re.fullmatch(r"/articles/(?:instance/|PMC)([1-9]\d{0,11})/bin/([^/]{1,480})", route.path)
    if not match:
        return {}
    pmcid, name = "PMC" + match[1], unquote(match[2])
    if (not name.isprintable() or name.strip() != name or re.search(r"[\\/:?#%]", name)
            or not re.search(r"\.(?:xlsx|xls|zip|pdf|csv|tsv|gz)$", name, re.I)):
        return {}
    identifiers = set()
    for doc in evidence:
        if not isinstance(doc, dict) or doc.get("pmcid") != pmcid:
            continue
        record = doc.get("saved_xml")
        doi = _doi_key(doc.get("source_article_doi"))
        if (not isinstance(record, dict) or not doi or not isinstance(record.get("file_path"), str)
                or not any(isinstance(f, dict) and f.get("discovery_method") == "xml_supplement"
                           and unquote(f.get("href", "")) == name for f in doc.get("supplementary_files", []))):
            continue
        try:
            path = Path(record["file_path"])
            if (path.parent != work / "paper" or path.resolve(strict=True) != path
                    or not path.is_file() or not 0 < path.stat().st_size <= 16 << 20):
                continue
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != record.get("sha256"):
                continue
            meta = ET.fromstring(raw).find("./front/article-meta")
            if meta is None:
                continue
            ids = {n.text for n in meta.findall("article-id") if n.get("pub-id-type") in ("pmcid", "pmc")}
            if not ids or not ids.issubset({pmcid, match[1]}):
                continue
            identifiers.add(doi)
        except (OSError, ValueError, RuntimeError, ET.ParseError):
            continue
    if len(identifiers) != 1:
        return {}
    accession = "S-E" + pmcid
    index = "https://www.ebi.ac.uk/biostudies/api/v1/studies/" + accession
    result = lookup(index, max_chars=1000)
    if (not result.get("ok") or result.get("biostudies_accession") != accession
            or result.get("pmcid") != pmcid or _doi_key(result.get("source_article_doi")) not in identifiers):
        return {}
    expected = "https://www.ebi.ac.uk/biostudies/files/" + accession + "/" + quote(name, safe="")
    if not any(f.get("href") == expected and f.get("label") == name
               and f.get("discovery_method") == "biostudies_study_file" and f.get("source_url") == index
               for f in result.get("supplementary_files", []) if isinstance(f, dict)):
        return {}
    evidence = {"url": expected, "catalogue": index, "pmcid": pmcid, "doi": next(iter(identifiers)), "file": name}
    info = lookup(index + "/info", max_chars=1000)
    directory = info.get("biostudies_file_directory")
    if (info.get("ok") and info.get("biostudies_accession") == accession and isinstance(directory, str)
            and re.fullmatch(r"https://ftp\.ebi\.ac\.uk/pub/databases/biostudies/S-EPMC/[\w-]{1,44}/"
                             + accession + "/Files/", directory, re.ASCII)):
        evidence.update(public_location=index + "/info", listed_url=expected,
                        url=directory + quote(name, safe=""))
    return evidence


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
    text = re.sub(r"(?i)\b10\.5281/\s*zenodo\.\s*(?=\d)", "10.5281/zenodo.", text)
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
        "OMIX": sorted(set(re.findall(r"(?<![A-Za-z0-9])OMIX\d{6,}(?![A-Za-z0-9])", text))),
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


def _pubmed_summary(pmid: str) -> dict:
    """Ask NCBI for one exact record. Never search for an identifier as title text."""
    if not re.fullmatch(r"[1-9]\d{0,8}", pmid, re.ASCII):
        return {}
    response = _http_get("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
                         params={"db": "pubmed", "id": pmid, "retmode": "json"},
                         headers={"Accept": "application/json"}, timeout=9)
    if response.status_code != 200:
        return {}
    result = response.json().get("result") or {}
    item = result.get(pmid)
    if (result.get("uids") != [pmid] or not isinstance(item, dict) or item.get("error")
            or str(item.get("uid")) != pmid or not isinstance(item.get("title"), str)
            or not item["title"].strip()):
        return {}
    title = " ".join(BeautifulSoup(item["title"], "html.parser").get_text().split()).rstrip(".").strip()
    if not title:
        return {}
    ids = {}
    for row in item.get("articleids", []):
        if not isinstance(row, dict):
            continue
        key, value = row.get("idtype"), row.get("value")
        if key in ("pubmed", "doi", "pmc", "pii") and isinstance(value, str) and value:
            if ids.setdefault(key, value) != value:
                return {}
    if ids.get("pubmed") != pmid:
        return {}
    doi = _doi_key(ids.get("doi"))
    pmcid = ids.get("pmc", "")
    if not re.fullmatch(r"PMC[1-9]\d{0,10}", pmcid, re.ASCII):
        pmcid = ""
    year = re.match(r"^(?:18|19|20)\d\d\b", str(item.get("pubdate") or item.get("epubdate") or ""))
    authors = [a["name"] for a in item.get("authors", []) if isinstance(a, dict)
               and isinstance(a.get("name"), str) and a["name"].strip()]
    base = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
    return {"title": title,
            "authors": authors[:10], "journal": item.get("fulljournalname") or item.get("source") or "",
            "year": year[0] if year else "", "doi": doi, "pmid": pmid, "pmcid": pmcid,
            "doi_url": f"https://doi.org/{doi}" if doi else "", "pubmed_url": base,
            "europepmc_url": (f"https://europepmc.org/article/PMC/{pmcid}" if pmcid else
                              f"https://europepmc.org/article/MED/{pmid}"),
            "abstract_excerpt": "", **_metadata_sources({"pii": ids["pii"]} if "pii" in ids else {}, base)}


def resolve_paper_metadata(query: str) -> dict[str, Any]:
    """Use exact biomedical identifiers, or Europe PMC and Crossref for title/DOI."""
    cleaned = query.strip().strip('"').strip("'")
    if not cleaned:
        return {"found": False, "error": "Empty query"}

    cleaned = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", cleaned, flags=re.I)
    is_doi = bool(_doi_key(cleaned))
    pmid_match = re.fullmatch(r"(?:PMID\s*:?\s*([1-9]\d{0,8})|([1-9]\d{4,8}))", cleaned, re.I)
    requested_pmid = (pmid_match[1] or pmid_match[2]) if pmid_match else ""
    if requested_pmid:
        epmc_queries = [f"EXT_ID:{requested_pmid} AND SRC:MED"]
    else:
        epmc_queries = [f'DOI:"{cleaned}"'] if is_doi else [f'TITLE:"{cleaned}"', cleaned]

    candidates: list[dict[str, Any]] = []
    source_api = ""
    retry_pmid = False

    for q in epmc_queries:
        try:
            resp = _http_get(
                "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                params={"query": q, "format": "json", "resultType": "core", "pageSize": 3},
                headers={"Accept": "application/json"},
                timeout=7 if requested_pmid else 25,
            )
            retry_pmid = resp.status_code != 200
            if resp.status_code == 200:
                results = resp.json().get("resultList", {}).get("result", [])
                retry_pmid = not results
                if is_doi:
                    results = [item for item in results if _doi_key(item.get("doi")) == cleaned.casefold()]
                if requested_pmid:
                    results = [item for item in results if isinstance(item, dict)
                               and str(item.get("pmid")) == requested_pmid and item.get("source") == "MED"]
                if results:
                    source_api = "europepmc"
                    for item in results:
                        authors = []
                        for a in (item.get("authorList") or {}).get("author", [])[:10]:
                            name = a.get("fullName") or a.get("lastName") or ""
                            if name:
                                authors.append(name)
                        doi = item.get("doi", "")
                        pmcid = item.get("pmcid") or ""
                        pmid = item.get("pmid", "")
                        resources = _metadata_sources(item, "https://europepmc.org")
                        if re.fullmatch(r"PMC\d+", pmcid) and item.get("hasSuppl") == "Y":
                            resources.setdefault("supplementary_indexes", []).extend(
                                _pmc_supplements(pmcid, f"https://europepmc.org/article/PMC/{pmcid}"))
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
                                "doi_url": f"https://doi.org/{doi}" if doi else "",
                                "europepmc_url": (
                                    f"https://europepmc.org/article/PMC/{pmcid}"
                                    if pmcid
                                    else (f"https://europepmc.org/article/MED/{pmid}" if pmid else "")
                                ),
                                "abstract_excerpt": re.sub(r"<[^>]+>", "", item.get("abstractText") or "")[:700],
                                **resources,
                            }
                        )
                    break
        except Exception as e:
            candidates = []
            retry_pmid = True
            source_api = f"europepmc_error:{type(e).__name__}"

    if requested_pmid and not candidates and retry_pmid:
        try:
            record = _pubmed_summary(requested_pmid)
            if record:
                candidates = [record]
                source_api = "pubmed_esummary"
            else:
                source_api = "pubmed_esummary_unconfirmed"
        except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError) as error:
            source_api = f"pubmed_esummary_error:{type(error).__name__}"

    if not candidates and not requested_pmid:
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

            if is_doi:
                items = [item for item in items if _doi_key(item.get("DOI")) == cleaned.casefold()]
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
                            "doi_url": f"https://doi.org/{doi}" if doi else "",
                            "europepmc_url": "",
                            "abstract_excerpt": "",
                            **_metadata_sources(item, "https://api.crossref.org"),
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


def _parse_epmc_xml(xml_text: str, figure_id: str = "", *, source_url: str = "") -> dict[str, Any]:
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
    matched_nodes = []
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
                matched_nodes.append(fig)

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
    queries = repository_queries(" ".join(_xml_text(node) for node in root.iter() if node.tag in {"abstract", "body"}))
    article_type = root.get("article-type", "") if root.tag == "article" else ""
    citations = table_citations(root, matched_nodes, target)

    return {
        **({"source_article_type": article_type} if article_type else {}),
        "figure_count": len(figures),
        **({"table_citations": citations, "table_citation_scope": citation_identity(root)} if citations else {}),
        **({"repository_queries": queries} if queries else {}),
        **_xml_resources(root, source_url, figure_id),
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
    meta: dict[str, Any] = {}
    if not resolved_pmcid and doi.strip() and not url.strip():
        lookup = resolve_paper_metadata(doi.strip())
        if lookup.get("found"):
            meta = lookup["best_match"]
            if (meta.get("doi") or "").casefold() == doi.strip().casefold():
                resolved_pmcid = meta.get("pmcid", "")
            else:
                meta = {}

    xml_err = "no_pmcid"
    if resolved_pmcid:
        resolved_pmcid = resolved_pmcid.upper()
        if not resolved_pmcid.startswith("PMC"):
            resolved_pmcid = f"PMC{resolved_pmcid}"
        xml_url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{resolved_pmcid}/fullTextXML"
        try:
            resp = _http_get(xml_url, headers={"Accept": "application/xml, text/xml, */*"}, timeout=30)
            if resp.status_code == 200 and "<article" in resp.text[:1000]:
                parsed = _parse_epmc_xml(resp.text, figure_id=figure_id, source_url=xml_url)
                if parsed["attachment_count"] and re.fullmatch(r"PMC\d+", resolved_pmcid):
                    parsed.setdefault("supplementary_indexes", []).extend(_pmc_supplements(resolved_pmcid, xml_url))
                if parsed.get("article_pdf_links") and re.fullmatch(r"PMC\d+", resolved_pmcid):
                    parsed["article_archive_indexes"] = [_archive_index(resolved_pmcid, xml_url)]
                if evidence_dir is not None:
                    _save_evidence(parsed, evidence_dir, resp.content, "xml")
                    if parsed.get("article_archive_indexes"):
                        _resolve_archive_pdf(parsed)
                if meta:
                    _merge_article_resources(parsed, meta)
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
        if evidence_dir is not None and re.fullmatch(r"PMC\d+", resolved_pmcid):
            alternate = _archive_fulltext(resolved_pmcid, doi, xml_url, figure_id, evidence_dir)
            if alternate and (alternate.get("saved_xml") or alternate.get("article_pdf_links")):
                if meta:
                    _merge_article_resources(alternate, meta)
                return {**alternate, "doi": doi, "xml_fallback_reason": xml_err}

    identifier = _pii(url.strip())
    target_url = (f"https://www.sciencedirect.com/science/article/pii/{identifier}" if identifier else url.strip())
    target_url = target_url or (f"https://doi.org/{doi.strip()}" if doi.strip() else "")
    if not target_url:
        return {
            "access_status": "unavailable",
            "error": f"No accessible full-text XML ({xml_err}) and no URL/DOI provided.",
        }

    fetched = fetch_url(target_url, max_chars=5000, figure_id=figure_id, evidence_dir=evidence_dir, paper_query=doi,
                        collect_article_sources=True)
    fetched["figure_id"] = figure_id
    fetched["xml_fallback_reason"] = xml_err
    excerpt = fetched.pop("content", None)
    _follow_supplementary_index(fetched, meta, target_url, figure_id, evidence_dir)
    if excerpt is not None:
        fetched["content"] = excerpt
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
    if not isinstance(href, str) or not href.strip() or href.strip().startswith("#"):
        return ""
    try:
        url = urljoin(base, href.strip())
        parts = urlsplit(url)
        if parts.scheme in ("http", "https") and parts.hostname and not parts.username:
            return url
    except ValueError:
        pass
    return ""


def _html_redirect_url(soup, base):
    """Read an openly declared navigation target without running page scripts."""
    for meta in soup.find_all("meta", content=True):
        if meta.get("http-equiv", "").casefold() != "refresh":
            continue
        match = re.match(r"\s*\d+(?:\.\d+)?\s*;\s*url\s*=\s*(.+)", meta["content"], re.I)
        url = _web_link(base, match[1].strip().strip("\"'")) if match else ""
        parts = urlsplit(url)
        if (urlsplit(base).hostname == "linkinghub.elsevier.com"
                and parts.hostname == "linkinghub.elsevier.com"
                and parts.path.startswith("/retrieve/articleSelectPrefs")):
            destination = next(iter(parse_qs(parts.query).get("Redirect", [])), "")
            direct_url = _web_link(base, destination)
            if _publisher_pii(direct_url) == _publisher_pii(base) and _publisher_pii(direct_url):
                return urlsplit(direct_url)._replace(query="", fragment="").geturl()
            return ""
        if url:
            return url
    return ""


_ELSEVIER_CDN_ATTACHMENT = re.compile(
    r"""https://ars\.els-cdn\.com/content/image/1-s2\.0-(S\d{15}[\dX])-mmc\d+\.[a-z0-9]+"""
    r"""(?:\?[^\s<>"'\\]*)?(?=[\s<>"'\\]|$)""", re.I,
)
_HTML_ATTACHMENT_ATTRS = ("data-download-url", "data-supplementary-url", "href", "data-href")


def _html_resources(soup, base, figure_id, *, locator=False):
    entries, urls, ids, pdfs = [], [], [], {}
    listed_pdfs = {}
    for meta in soup.find_all("meta", content=True):
        key = (meta.get("name") or meta.get("property") or "").lower()
        if key in {"citation_pii", "dc.identifier.pii", "prism.pii"}:
            ids.append(meta["content"])
        elif key in {"og:url", "citation_public_url", "dc.identifier.uri"}:
            urls.append(_web_link(base, meta["content"]))
        elif key == "citation_pdf_url":
            pdf_url = _web_link(base, meta["content"])
            if pdf_url:
                pdfs[pdf_url] = {"href": meta["content"], "url": pdf_url, "source_url": base,
                                 "discovery_method": "html_citation_pdf_url"}
    for canonical in soup.select("link[rel=canonical][href]"):
        urls.append(_web_link(base, canonical["href"]))
    for node in soup.select("a[href], link[href], [data-href], [data-download-url], [data-supplementary-url]"):
        href = next((node[attr] for attr in _HTML_ATTACHMENT_ATTRS if node.get(attr)), "")
        link = _web_link(base, href)
        if link and _publisher_pdf_pii(link):
            listed_pdfs[link] = {"href": href, "url": link, "source_url": base,
                                  "discovery_method": "publisher_pdf_link"}
            continue
        label = node.get_text(" ", strip=True) or node.get("aria-label") or node.get("title") or ""
        context = node.find_parent(["li", "tr"])
        if context and (not label or re.fullmatch(r"(?:download|file|view|open)(?:\s+file)?", label, re.I)):
            label = context.get_text(" ", strip=True)
        marker = " ".join(" ".join(parent.get("class", [])) + " " + parent.get("id", "")
                          for parent in (node, *list(node.parents)[:3]))
        relations = " ".join(node.get("rel", []))
        explicit = bool(node.has_attr("data-supplementary-url") or _SUPPLEMENT_CONTEXT.search(marker + " " + relations))
        if locator:
            urls.append(link)
        entries.append(_attachment_field(href, label, base=base, figure_id=figure_id,
                                         method="html_link", explicit=explicit))
    for script in soup.find_all("script", type=lambda value: value in {"application/ld+json", "application/json"}):
        try:
            payload = json.loads(script.string or "")
        except (ValueError, RecursionError):
            continue
        files, public_urls, piids = _structured_resources(payload, base, figure_id)
        entries.extend(files)
        urls.extend(public_urls)
        ids.extend(piids)
    routes = _publisher_routes([base, *urls], ids)
    article_ids = set(routes.get("article_identifiers", {}).get("pii", []))
    pdfs = {url: row for url, row in pdfs.items() if _belongs_to_article(url, article_ids)}
    for record in [*listed_pdfs.values(), *routes.pop("article_pdf_links", [])]:
        if _publisher_pdf_pii(record["url"]) in article_ids:
            pdfs.setdefault(record["url"], record)
    if urlsplit(base).hostname in _ELSEVIER_HOSTS:
        # Only complete, article-bound URLs already present in the response
        # qualify. A PII by itself never proves a particular asset exists.
        for match in _ELSEVIER_CDN_ATTACHMENT.finditer(unescape(str(soup)).replace(r"\/", "/")):
            if _pii(match[1]) in article_ids:
                entries.append(_attachment_field(match[0], "", base=base, figure_id=figure_id,
                                                 method="publisher_cdn_url_in_html"))
    return {**routes, **({"article_pdf_links": list(pdfs.values())[:8]} if pdfs else {}),
            **_attachment_inventory(entries, routes.get("supplementary_indexes", []), article_ids=article_ids)}


def _html_sources(soup, base, figure_id):
    """Use the visible figure label. Internal figure numbers may count all families together."""
    target = figure_key(figure_id)
    heading = re.compile(r"(?i)^(?:(?:extended[ ._-]*data|ed|supp(?:lementary|lemental)?)[ ._-]*)?"
                         r"fig(?:ure)?[ ._-]*s?[ ._-]*\d+[a-z]?\b")
    figures = {}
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

    return {"figure_count": len(figures), "matched_figures": [v for k, v in figures.items()
            if target and k[:2] == target[:2] and (not k[2] or not target[2] or k[2] == target[2])][:3],
            "all_figure_labels": [v["label"] for v in figures.values()][:25],
            **_html_resources(soup, base, figure_id)}


def fetch_url(url: str, max_chars: int = 8000, *, figure_id: str = "", paper_query: str = "", evidence_dir: Path | None = None,
              collect_article_sources: bool = False, follow_redirects: bool = True) -> dict[str, Any]:
    """Cleanly fetch a JSON, XML, Markdown, plain-text, or HTML URL with Accept: */*."""
    target = url.strip()
    if not target.startswith(("http://", "https://")):
        return {"ok": False, "error": f"Invalid URL: {url}"}

    try:
        with requests.get(target, headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
                          timeout=(10, 25), stream=True, allow_redirects=follow_redirects) as resp:
            requested_pii = _publisher_pii(target)
            if requested_pii and not _belongs_to_article(resp.url, [requested_pii]):
                return {"ok": False, "access_status": "invalid_response", "source_url": resp.url,
                        "http_status": resp.status_code, "note": "Publisher redirected to a different article PII."}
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
                }.get(resp.status_code, "server_error" if resp.status_code >= 500 else
                      "redirect_only" if 300 <= resp.status_code < 400 else "http_error")
                destination = _web_link(resp.url, resp.headers.get("Location", "")) if status == "redirect_only" else ""
                return {"ok": False, "access_status": status,
                        "source_url": resp.url, "http_status": resp.status_code,
                        "error_excerpt": excerpt.decode("utf-8", errors="replace")[:300],
                        **_publisher_routes([target, resp.url, destination]),
                        **({"redirect_url": destination} if destination else {})}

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
        try:
            payload = json.loads(raw_text) if not capped else None
        except (ValueError, RecursionError):
            payload = None
        selected, scope = _search_scope(payload, resp.url, paper_query)
        # A truncated result list is still a list. Do not let accession regexes
        # over its raw prefix sidestep the record-level identity check.
        evidence_text = json.dumps(selected, ensure_ascii=False) if scope else raw_text
        extracted = _extract_links_and_accessions(evidence_text)
        try:
            resources = {
                **_metadata_sources(selected, resp.url, figure_id),
                **_repository_files(payload, resp.url),
                **_pmc_cloud_metadata(payload, resp.url),
            }
        except (ValueError, RecursionError):
            resources = {}
        return {
            **scope,
            **resources,
            "ok": True,
            "access_status": resources.get("access_status", "json_ok"),
            "source_url": resp.url,
            "content_type": ctype,
            "code_and_data_urls": extracted["code_and_data_urls"],
            "accessions": extracted["accessions"],
            "content": raw_text[:limit],
            "truncated": capped or len(raw_text) > limit,
        }

    xml_payload = (media in {"text/xml", "application/xml"} or media.endswith("+xml")
                   or (urlsplit(resp.url).path.lower().endswith(".xml") and raw_text.lstrip().startswith("<"))
                   or re.match(r"(?i)^\s*<(?:\?xml\b|full-text-retrieval-response\b)", raw_text))
    if xml_payload and "xhtml" not in media and not re.search(r"(?i)<html\b", raw_text[:800]):
        response = {"ok": True, "access_status": "xml_ok", "source_url": resp.url,
                    "content_type": ctype,
                    "truncated": capped or len(raw_text) > limit}
        if capped:
            return {**response, "content": raw_text[:limit]}
        try:
            root = ET.fromstring(raw_text)
        except ET.ParseError:
            return {**response, "ok": False, "access_status": "invalid_xml", "content": raw_text[:limit]}
        tags = {node.tag.rsplit("}", 1)[-1] for node in root.iter()}
        # Some publisher "full text" APIs return a citation-only core even
        # with HTTP 200. Never register that response as full-text evidence.
        if "coredata" in tags and not tags.intersection({"body", "originalText", "figure", "fig"}):
            return {**response, **_xml_resources(root, resp.url, figure_id), "access_status": "metadata_only",
                    "note": "Citation metadata only. No article body or figure was returned.",
                    "content": raw_text[:limit]}
        if "article" in tags and tags.intersection({"body", "fig"}):
            response.update(_parse_epmc_xml(raw_text, figure_id=figure_id, source_url=resp.url))
            if evidence_dir is not None:
                _save_evidence(response, evidence_dir, bytes(data), "xml")
        else:
            response.update(_extract_links_and_accessions(raw_text))
            response.update(_pmc_cloud_records(root, resp.url))
            resources = _xml_resources(root, resp.url, figure_id)
            if resources["attachment_count"] or len(resources) > 2:
                response.update(resources)
        return {**response, "content": raw_text[:limit]}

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
        destination = _html_redirect_url(soup, resp.url) if issue["access_status"] == "redirect_only" else ""
        routes = (_html_resources(soup, resp.url, figure_id, locator=True) if issue["access_status"] == "locator_only"
                  else _publisher_routes([target, resp.url, destination]))
        return {"ok": False, "source_url": resp.url, "page_title": title, **issue, **routes,
                **({"redirect_url": destination} if destination else {})}

    norm_urls = [_web_link(resp.url, node.get("href") or node.get("src"))
                 for node in soup.select("a[href], img[src]")]
    extracted = _extract_links_and_accessions(plain + "\n" + "\n".join(norm_urls))
    queries = []
    if figure_id or collect_article_sources:
        # Publisher menus can use the same "Introducing ..." wording as method names.
        body = soup.find("article") or soup.find("main") or soup
        prose = " ".join(text.strip() for text in body.strings
                         if not text.find_parent(["nav", "aside", "header", "footer"]))
        queries = repository_queries(prose)
    if figure_id or evidence_dir or collect_article_sources:
        details = _html_sources(soup, resp.url, figure_id)
    else:
        details = _html_resources(soup, resp.url, figure_id)
        if not details["attachment_count"] and "supplementary_indexes" not in details:
            details.pop("attachment_count")
            details.pop("supplementary_files")
    if evidence_dir is not None and not capped:
        _save_evidence(details, evidence_dir, bytes(data), "html")
    return {
        **({"repository_queries": queries} if queries else {}),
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
            oa = work.get("open_access") or {}
            for loc in (work.get("locations") or [])[:8]:
                locs.append(
                    {
                        "is_oa": loc.get("is_oa"),
                        "landing_page_url": loc.get("landing_page_url"),
                        "pdf_url": loc.get("pdf_url") if loc.get("is_oa") is not False else None,
                        "source_name": (loc.get("source") or {}).get("display_name"),
                    }
                )
            out["openalex"] = {
                "id": work.get("id", ""),
                "title": work.get("title", ""),
                "is_oa": oa.get("is_oa"),
                "oa_status": oa.get("oa_status"),
                "oa_url": oa.get("oa_url") if oa.get("is_oa") is not False else None,
                "locations": locs,
            }
    except (KeyError, TypeError, ValueError, AttributeError):
        checks["openalex"]["status"] = "invalid_response"

    # 2. Europe PMC Preprints (bioRxiv / medRxiv)
    title_hits = []
    search_title = title.strip() or out["openalex"].get("title")
    if search_title and isinstance(search_title, str):
        try:
            plain_title = BeautifulSoup(unescape(search_title), "html.parser").get_text(" ", strip=True)
            short_title = " ".join(plain_title.split()[:10])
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
                    title_hits.append(
                        {
                            "title": item.get("title", ""),
                            "doi": item.get("doi", ""),
                            "matched_by": "title_search",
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
                    **_metadata_sources(msg, "https://api.crossref.org"),
                }
                if str(msg.get("DOI", "")).casefold() == doi.strip().casefold():
                    for relation in (msg.get("relation") or {}).get("has-preprint", [])[:5]:
                        if not isinstance(relation, dict) or relation.get("id-type") != "doi":
                            continue
                        linked = str(relation.get("id", "")).strip()
                        if re.fullmatch(r"10\.\d{4,9}/\S+", linked, re.I) and linked.casefold() != doi.strip().casefold():
                            out["preprints"].append({
                                "doi": linked, "url": f"https://doi.org/{linked}", "published_doi": doi.strip(),
                                "matched_by": "crossref_relation", "source_url": f"https://api.crossref.org/works/{doi.strip()}",
                            })
        except (KeyError, TypeError, ValueError, AttributeError):
            checks["crossref"]["status"] = "invalid_response"

    # A short title match may be unrelated. Never let it suppress an explicit DOI link.
    published_doi = doi.strip()
    if (re.fullmatch(r"10\.\d{4,9}/\S+", published_doi, re.I) and not out["preprints"]
            and (out["openalex"] or out["crossref_summary"])):
        for server in ("biorxiv", "medrxiv"):
            checks[server] = {"status": "not_queried"}
            url = f"https://api.biorxiv.org/pubs/{server}/{published_doi}"
            records = query(server, url, ("collection",)) or []
            used = set()
            for item in records:
                preprint_doi = item.get("biorxiv_doi") or item.get("medrxiv_doi") or ""
                if ((item.get("published_doi") or "").casefold() != published_doi.casefold()
                        or not re.fullmatch(r"10\.\d{4,9}/\S+", preprint_doi, re.I)
                        or preprint_doi.casefold() in used):
                    continue
                used.add(preprint_doi.casefold())
                out["preprints"].append({
                    "title": item.get("preprint_title") or "",
                    "doi": preprint_doi,
                    "publisher": item.get("preprint_platform") or server,
                    "url": f"https://doi.org/{preprint_doi}",
                    "published_doi": published_doi,
                    "matched_by": "published_doi",
                    "source_url": url,
                })
            if records and not used:
                checks[server]["status"] = "no_exact_match"
            if used:
                break

    # OpenAlex may already have associated a changed-title preprint with this
    # published work even before the preprint server adds the reverse link.
    if published_doi and not out["preprints"]:
        openalex = out["openalex"]
        for location in openalex.get("locations", []):
            server = (location.get("source_name") or "").split("(", 1)[0].strip().casefold()
            landing = location.get("landing_page_url") or ""
            parts = urlsplit(landing)
            preprint_doi = parts.path.lstrip("/")
            if (not location.get("is_oa") or server not in {"biorxiv", "medrxiv"}
                    or parts.hostname != "doi.org" or parts.scheme != "https"
                    or not re.fullmatch(r"10\.\d{4,9}/\S+", preprint_doi, re.I)
                    or preprint_doi.casefold() == published_doi.casefold()):
                continue
            candidate = {
                "title": "",
                "doi": preprint_doi,
                "publisher": location["source_name"],
                "url": landing,
                "published_doi": published_doi,
                "matched_by": "openalex_work_location",
                "source_url": openalex["id"],
            }
            checks[f"{server}_details"] = {"status": "not_queried"}
            details_url = f"https://api.biorxiv.org/details/{server}/{preprint_doi}"
            details = query(f"{server}_details", details_url, ("collection",)) or []
            versions = [row for row in details if (row.get("doi") or "").casefold() == preprint_doi.casefold()]
            if versions:
                latest = max(versions, key=lambda row: int(row["version"]) if str(row.get("version")).isdigit() else 0)
                candidate.update(title=latest.get("title") or "", version=latest.get("version"), details_url=details_url)
                if xml_url := _web_link(details_url, latest.get("jatsxml") or ""):
                    candidate["jats_xml_url"] = xml_url
            if pdf_url := _web_link(landing, location.get("pdf_url") or ""):
                candidate["pdf_url"] = pdf_url
            out["preprints"].append(candidate)
            break
    linked_dois = {record["doi"].casefold() for record in out["preprints"]}
    for hit in title_hits:
        if str(hit.get("doi") or "").casefold() not in linked_dois:
            out["preprints"].append(hit)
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
