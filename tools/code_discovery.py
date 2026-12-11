import json
import os
import re
from pathlib import Path

import requests


class CodeDiscovery:
    def __init__(self, deepseek_provider=None, github_token: str | None = None):
        self.deepseek = deepseek_provider
        self.github_token = github_token or os.environ.get("GITHUB_TOKEN", "")

    def discover(self, paper_record: dict, job_dir: Path) -> dict:
        discovery_dir = job_dir / "discovery"
        discovery_dir.mkdir(parents=True, exist_ok=True)

        # Generate search queries
        queries = self._generate_queries(paper_record)

        # Find candidates
        candidates = self._search_candidates(queries, paper_record)

        # Select best candidate
        selected = self._select_best(candidates, paper_record)

        result = {
            "queries": queries,
            "candidates": candidates,
            "selected_repository": selected.get("url", ""),
            "selection_reason": selected.get("reason", ""),
        }

        with open(discovery_dir / "code_sources.json", "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)

        return result

    def _generate_queries(self, paper_record: dict) -> list[str]:
        queries = []
        doi = paper_record.get("doi", "")
        title = paper_record.get("paper_title", "")
        authors = paper_record.get("authors", [])
        first_author = authors[0] if authors else ""

        # From DOI
        if doi:
            queries.append(doi)
            short_doi = doi.replace("10.1038/", "").replace("10.1016/", "")
            queries.append(short_doi)

        # From title fragments
        for word in re.findall(r"\b[A-Z][a-z]+\b", title):
            if len(word) > 3:
                queries.append(word)
                break

        # From first author
        if first_author:
            last_name = first_author.split()[-1]
            queries.append(last_name)

        # From figure context
        if "figure_id" in paper_record:
            queries.append(f"Figure {paper_record['figure_id']}")

        # Remove duplicates, keep max 5
        seen = set()
        unique = []
        for q in queries:
            if q not in seen:
                seen.add(q)
                unique.append(q)
        return unique[:5]

    def _search_candidates(self, queries: list[str], paper_record: dict) -> list[dict]:
        candidates = []

        # Try code availability from paper record
        code_avail = paper_record.get("code_availability", "")
        urls = re.findall(r"https?://github\.com/[^\s\)]+", code_avail)
        for url in urls:
            url = url.rstrip(".,)")
            candidates.append({
                "url": url,
                "source": "paper_code_availability",
                "evidence": [f"Found in paper: {url}"],
                "confidence": 0.95,
            })

        # Try GitHub search
        for query in queries[:3]:
            repo_url = f"{query}/Figure-1-e"
            gh_results = self._github_search(query)
            for r in gh_results:
                candidates.append({
                    "url": r["html_url"],
                    "source": "github_search",
                    "evidence": [f"GitHub search for '{query}': {r['description'][:200]}" if r.get('description') else f"GitHub search for '{query}'"],
                    "confidence": 0.5,
                })

        # Deduplicate
        seen_urls = set()
        deduped = []
        for c in candidates:
            if c["url"] not in seen_urls:
                seen_urls.add(c["url"])
                deduped.append(c)

        return deduped[:10]

    def _github_search(self, query: str) -> list[dict]:
        headers = {"Accept": "application/vnd.github.v3+json"}
        if self.github_token:
            headers["Authorization"] = f"token {self.github_token}"

        try:
            resp = requests.get(
                "https://api.github.com/search/repositories",
                params={"q": query, "sort": "stars", "per_page": 5},
                headers=headers,
                timeout=15,
            )
            if resp.status_code == 200:
                return resp.json().get("items", [])
        except Exception:
            pass
        return []

    def _select_best(self, candidates: list[dict], paper_record: dict) -> dict:
        if not candidates:
            return {"url": "", "reason": "No candidates found"}

        # Prefer paper code availability links
        for c in candidates:
            if c.get("source") == "paper_code_availability":
                return {"url": c["url"], "reason": "Found in paper's Code Availability section"}

        # Otherwise take highest confidence
        best = max(candidates, key=lambda x: x.get("confidence", 0))
        return {"url": best["url"], "reason": f"Best candidate from {best['source']}"}
