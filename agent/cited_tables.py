"""Join article-local table references to independently listed public files, never to guessed URLs."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import re
from urllib.parse import quote, unquote, urlsplit

from tools.attachment_citations import table_name
from tools.literature_resolver import _doi_key
from tools.repo_scanner import figure_key


_STUDIES = "https://www.ebi.ac.uk/biostudies/api/v1/studies/"
_FILES = "https://www.ebi.ac.uk/biostudies/files/"
_FTP = "https://ftp.ebi.ac.uk/pub/databases/biostudies/S-EPMC/"


def _records(values):
    return [v for v in values if isinstance(v, dict)] if isinstance(values, list) else []


def _version(value):
    return value if isinstance(value, str) and re.fullmatch(r"[1-9]\d{0,6}", value) else ""


@dataclass
class CitedTables:
    citations: dict = field(default_factory=dict)
    listings: dict = field(default_factory=dict)
    directories: dict = field(default_factory=dict)
    received: set = field(default_factory=set)

    def observe(self, tool, args, result, paper, figure):
        if tool == "download_to_job" and result.get("ok") is True:
            for value in (args.get("url"), result.get("url"), result.get("source_url")):
                try:
                    url = urlsplit(value) if isinstance(value, str) else None
                    if not url or url.hostname not in {"www.ebi.ac.uk", "ftp.ebi.ac.uk", "pmc.ncbi.nlm.nih.gov",
                                                       "europepmc.org"}:
                        continue
                    path = url.path
                except ValueError:
                    continue
                if match := re.search(r"/(?:S-EPMC|PMC|instance/)(\d{1,12})/(?:Files/|bin/)?([^/]+)$", path):
                    self.received.add(("PMC" + match[1], unquote(match[2])))
            return
        if tool not in {"extract_paper_sources", "fetch_url"} or result.get("ok") is False:
            return
        pmcid = result.get("pmcid") or ""
        doi = _doi_key(result.get("source_article_doi"))
        target = _doi_key(paper)
        accession = result.get("biostudies_accession")
        version = _version(result.get("source_article_version"))
        if isinstance(accession, str) and re.fullmatch(r"S-EPMC[1-9]\d{0,11}", accession):
            index = _STUDIES + accession
            directory = result.get("biostudies_file_directory")
            if (result.get("source_url") == index + "/info" and isinstance(directory, str)
                    and re.fullmatch(re.escape(_FTP) + r"[\w-]{1,44}/" + accession + "/Files/", directory, re.ASCII)):
                self.directories.setdefault(accession[3:], set()).add(directory)
            if (pmcid != accession[3:] or not doi or (target and target != doi)
                    or result.get("source_url") != index):
                return
            files = _records(result.get("supplementary_files"))
            names = Counter(f["label"].casefold() for f in files if table_name(f.get("label")))
            listed = {}
            for item in files:
                name = item.get("label")
                if (table_name(name) and names[name.casefold()] == 1 and item.get("source_url") == index
                        and item.get("discovery_method") == "biostudies_study_file"
                        and item.get("href") == _FILES + accession + "/" + quote(name, safe="")):
                    listed[name] = item["href"]
            self.listings[doi, pmcid] = (version, listed)
            return

        scope = result.get("table_citation_scope")
        if (not doi or (target and target != doi) or not isinstance(scope, dict) or _doi_key(scope.get("doi")) != doi
                or (pmcid and pmcid != scope.get("pmcid")) or (version and scope.get("version", version) != version)):
            return
        label = args.get("figure_id") or result.get("figure_id")
        if not isinstance(label, str) or len(label) > 256 or not figure_key(label):
            return
        if figure and figure_key(label) != figure_key(figure):
            return
        pmcid = scope.get("pmcid", "")
        if not isinstance(pmcid, str) or (pmcid and not re.fullmatch(r"PMC[1-9]\d{0,11}", pmcid)):
            return
        version = version or _version(scope.get("version"))
        files = _records(result.get("supplementary_files"))
        listed = Counter(f["href"] for f in files if table_name(f.get("href"))
                         and f.get("discovery_method") == "xml_supplement")
        for item in _records(result.get("table_citations"))[:4]:
            name, basis, context = (item.get(key) for key in ("name", "basis", "context"))
            if (not table_name(name) or listed[name] != 1 or not isinstance(context, str)
                    or basis not in ("panel_citation", "figure_citation", "shared_terms")
                    or item.get("status") != "candidate"):
                continue
            key = (doi, pmcid, version, name)
            if len(self.citations) < 24:
                self.citations[key] = {"name": name, "basis": basis, "context": context[:340], "doi": doi}

    def outstanding(self, tried):
        hits = []
        for (doi, pmcid, version, name), note in self.citations.items():
            if (pmcid, name) in self.received:
                continue
            index_version, listing = self.listings.get((doi, pmcid), ("", {}))
            if index_version and version and index_version != version:
                continue
            row = dict(note)
            if pmcid:
                row["pmcid"] = pmcid
            # An unversioned catalogue cannot resolve a revised deposit. Keep the
            # citation visible and let the planner check the version explicitly.
            if version:
                row["version"] = version
            if (not version or version == "1" or index_version) and (url := listing.get(name)):
                folders = self.directories.get(pmcid, set())
                if len(folders) == 1:
                    ftp = next(iter(folders)) + quote(name, safe="")
                    if ftp not in tried:
                        url = ftp
                if url in tried:
                    continue
                row["url"] = url
            hits.append(row)
        order = {"panel_citation": 0, "figure_citation": 1, "shared_terms": 2}
        return sorted(hits, key=lambda row: (order[row["basis"]], "url" not in row))[:4]
