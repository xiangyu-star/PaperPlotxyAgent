"""Real paper resolver: paper_url -> paper_resolution.json.

Reads the actual paper page (and backtracks figure URL -> article URL). Extracts
real links (code/data availability, supplementary, source data). Never guesses a
repo from the title; never treats a search-engine snippet as final evidence.
Architecture is provider-agnostic (Nature/Cell/Science/generic DOI/article page).
"""

import datetime
import json
import os
import re

try:
    from bs4 import BeautifulSoup
    _BS4 = True
except ImportError:
    _BS4 = False

_FIGURE_URL_RE = re.compile(r"/figures/\d+", re.I)


class PaperResolution:
    def __init__(self):
        self.canonical_url = ""
        self.doi = ""
        self.title = ""
        self.journal = ""
        self.publication_metadata = {}
        self.figure_page = ""
        self.article_page = ""
        self.code_availability_text = ""
        self.data_availability_text = ""
        self.supplementary_links = []
        self.source_data_links = []
        self.repository_candidates = []
        self.data_source_candidates = []
        self.evidence = []
        self.retrieval_timestamp = ""
        self.retrieval_method = ""
        self.unresolved_items = []
        self.status = "UNRESOLVED"

    def to_dict(self):
        return {
            "canonical_url": self.canonical_url,
            "doi": self.doi,
            "title": self.title,
            "journal": self.journal,
            "publication_metadata": self.publication_metadata,
            "figure_page": self.figure_page,
            "article_page": self.article_page,
            "code_availability_text": self.code_availability_text,
            "data_availability_text": self.data_availability_text,
            "supplementary_links": self.supplementary_links,
            "source_data_links": self.source_data_links,
            "repository_candidates": self.repository_candidates,
            "data_source_candidates": self.data_source_candidates,
            "evidence": self.evidence,
            "retrieval_timestamp": self.retrieval_timestamp,
            "retrieval_method": self.retrieval_method,
            "unresolved_items": self.unresolved_items,
            "status": self.status,
        }


def _normalize_url(base, href):
    import urllib.parse
    if not href:
        return ""
    if href.startswith("http://") or href.startswith("https://"):
        return href
    return urllib.parse.urljoin(base, href)


def _links_for_text(soup, text_re, base_url):
    links = []
    for a in soup.find_all("a", href=True):
        txt = (a.get_text(" ", strip=True) or "")
        if text_re.search(txt.lower()):
            links.append({
                "url": _normalize_url(base_url, a["href"]),
                "anchor_text": txt,
                "surrounding": " ".join(a.get_text(" ", strip=True).split())[:120],
            })
    return links


def _code_data_availability(soup):
    code_text = ""
    data_text = ""
    for node in soup.find_all(["h1", "h2", "h3", "h4", "p"]):
        txt = node.get_text(" ", strip=True).lower()
        if txt.startswith("code availability") or "code availability" in txt[:60]:
            code_text = node.get_text(" ", strip=True)
        if txt.startswith("data availability") or "data availability" in txt[:60]:
            data_text = node.get_text(" ", strip=True)
    # gather following siblings' text if the heading is followed by a paragraph
    def _gather(anchor):
        out = ""
        for sib in anchor.find_all_next(["p", "li"], limit=6):
            s = sib.get_text(" ", strip=True)
            if not s:
                continue
            out += " " + s
            if len(out) > 600:
                break
        return out.strip()

    if code_text:
        code_text += _gather(next((n for n in soup.find_all("h2") if
                                   "code availability" in n.get_text(" ", strip=True).lower()), None)) \
            if False else ""
    return code_text, data_text


class RealPaperResolver:
    def __init__(self, fetcher=None, network=True):
        self.fetcher = fetcher or _default_fetcher()
        self.network = network

    def resolve(self, paper_url, evidence_dir=None, max_bytes=None):
        res = PaperResolution()
        res.retrieval_timestamp = datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")
        res.canonical_url = paper_url

        if not paper_url:
            res.unresolved_items.append("empty paper_url")
            return res.to_dict()

        # figure URL -> article URL backtrack
        if _FIGURE_URL_RE.search(paper_url):
            res.figure_page = paper_url
            article = re.sub(r"/figures/\d+.*$", "", paper_url)
            res.article_page = article
            res.evidence.append({"kind": "figure_to_article", "from": paper_url, "to": article})
        else:
            res.article_page = paper_url

        if not self.network:
            res.status = "NETWORK_DISABLED"
            res.unresolved_items.append("network disabled; no real fetch")
            return res.to_dict()

        body = b""
        fetch = self.fetcher.fetch(res.article_page, "paper_article",
                                   evidence_dir=evidence_dir, max_bytes=max_bytes)
        if not fetch.ok:
            # fallback discovery: try figure page
            if res.figure_page and res.figure_page != res.article_page:
                fetch2 = self.fetcher.fetch(res.figure_page, "paper_figure",
                                            evidence_dir=evidence_dir, max_bytes=max_bytes)
                if fetch2.ok:
                    fetch = fetch2
                    body = fetch2.body
                else:
                    res.status = "FETCH_FAILED"
                    res.unresolved_items.append("article fetch failed: %s" % fetch.error)
                    res.unresolved_items.append("figure fetch failed: %s" % fetch2.error)
                    res.evidence.append({"kind": "fetch", "ok": False,
                                         "error": fetch.error, "url": res.article_page})
                    return res.to_dict()
            else:
                res.status = "FETCH_FAILED"
                res.unresolved_items.append("article fetch failed: %s" % fetch.error)
                res.evidence.append({"kind": "fetch", "ok": False, "error": fetch.error,
                                     "url": res.article_page})
                return res.to_dict()
        else:
            body = fetch.body

        res.evidence.append({"kind": "fetch", "ok": True, "url": fetch.url,
                             "status": fetch.status_code, "sha256": fetch.sha256})
        if not body:
            res.status = "FETCH_FAILED"
            res.unresolved_items.append("article page empty body")
            return res.to_dict()

        if not _BS4:
            res.status = "PARTIAL"
            res.unresolved_items.append("bs4 unavailable; link extraction skipped")
            res.retrieval_method = "REAL_HTTP_RAW"
            return res.to_dict()

        soup = BeautifulSoup(body, "html.parser")

        # title
        t = soup.find("title")
        res.title = t.get_text(" ", strip=True) if t else ""
        if not res.title:
            og = soup.find("meta", {"property": "og:title"})
            res.title = og.get("content", "") if og else ""

        # doi
        meta_doi = soup.find("meta", {"name": "citation_doi"}) or \
            soup.find("meta", {"name": "dc.identifier"})
        if meta_doi:
            res.doi = meta_doi.get("content", "")
        else:
            m = re.search(r"10\.\d{4,9}/[^\s\"<>]+", body.decode("utf-8", "ignore"))
            if m:
                res.doi = m.group(0).rstrip(".")

        # journal
        meta_j = soup.find("meta", {"name": "citation_journal_title"}) or \
            soup.find("meta", {"property": "og:site_name"})
        res.journal = meta_j.get("content", "") if meta_j else ""

        # publication metadata
        for prop in ("citation_publication_date", "citation_year", "citation_author",
                     "citation_volume", "citation_issue", "og:type", "citation_online_date"):
            el = soup.find("meta", {"name": prop}) or soup.find("meta", {"property": prop})
            if el and el.get("content"):
                key = prop.replace("citation_", "").replace("og:", "og_")
                res.publication_metadata.setdefault(key, el["content"])

        # code/data availability sections
        code_text, data_text = _code_data_availability(soup)
        res.code_availability_text = code_text
        res.data_availability_text = data_text

        # links: supplementary / source data
        for a in soup.find_all("a", href=True):
            url = _normalize_url(res.article_page, a["href"])
            txt = a.get_text(" ", strip=True).lower()
            if "supplement" in txt or "supplementary" in txt:
                res.supplementary_links.append({"url": url, "anchor_text": txt})
            if "source data" in txt:
                res.source_data_links.append({"url": url, "anchor_text": txt})
            # repository-like links (github/gitlab/zenodo/bitbucket)
            host = ""
            try:
                from urllib.parse import urlparse
                host = urlparse(url).netloc.lower()
            except Exception:
                pass
            if any(h in host for h in ("github.com", "gitlab.com", "zenodo.org",
                                       "bitbucket.org", "codeberg.org", "gitlab.")):
                res.repository_candidates.append({
                    "url": url,
                    "host": host,
                    "discovery_source": "article_link",
                    "anchor_text": txt,
                    "surrounding_evidence": " ".join(a.get_text(" ", strip=True).split())[:120],
                    "relation_to_paper": "code_link",
                    "repository_type": "GIT_REPOSITORY" if
                    ("github" in host or "gitlab" in host or "bitbucket" in host
                     or "codeberg" in host) else "CODE_ARCHIVE",
                    "confidence": 0.7,
                })

        # link to data portals
        for a in soup.find_all("a", href=True):
            url = _normalize_url(res.article_page, a["href"])
            txt = a.get_text(" ", strip=True).lower()
            host = ""
            try:
                from urllib.parse import urlparse
                host = urlparse(url).netloc.lower()
            except Exception:
                pass
            if any(h in host for h in ("zenodo.org", "figshare.com", "ncbi.nlm.nih.gov/geo",
                                       "www.ncbi.nlm.nih.gov/geo", "trace.ncbi.nlm.nih.gov",
                                       "singlecell.broadinstitute.org", "osf.io",
                                       "www.ebi.ac.uk/arrayexpress", "gsa")) \
                    or "data" in txt[:30] or "download" in txt[:30]:
                res.data_source_candidates.append({
                    "url": url, "host": host, "anchor_text": txt,
                    "discovery_source": "article_link",
                    "relation_to_paper": "data_link", "confidence": 0.5,
                })

        # dedupe
        res.repository_candidates = _dedupe_by_url(res.repository_candidates)
        res.data_source_candidates = _dedupe_by_url(res.data_source_candidates)
        res.supplementary_links = _dedupe_by_url(res.supplementary_links)
        res.source_data_links = _dedupe_by_url(res.source_data_links)

        res.status = "RESOLVED" if (res.title or res.doi) else "PARTIAL"
        if not res.repository_candidates:
            res.unresolved_items.append("no repository link found on article page")
        res.retrieval_method = "REAL_HTTP + HTML_PARSE"
        return res.to_dict()


def _dedupe_by_url(items):
    seen = set()
    out = []
    for it in items:
        u = it.get("url", "")
        if u and u not in seen:
            seen.add(u)
            out.append(it)
    return out


def _default_fetcher():
    from .real_network import RealNetworkFetcher
    return RealNetworkFetcher()
