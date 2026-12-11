import json
import re
from pathlib import Path

import requests
from bs4 import BeautifulSoup


class PaperDiscovery:
    def __init__(self, deepseek_provider=None):
        self.deepseek = deepseek_provider

    def discover(self, paper_url: str, doi: str, figure_id: str, job_dir: Path) -> dict:
        discovery_dir = job_dir / "discovery"
        discovery_dir.mkdir(parents=True, exist_ok=True)
        notes_dir = job_dir / "notes"
        notes_dir.mkdir(parents=True, exist_ok=True)

        html = self._fetch_page(paper_url)
        meta = self._parse_meta(html, doi)
        caption_text = self._extract_figure_caption(html, figure_id)
        methods_text = self._extract_methods(html)
        data_avail = self._extract_data_availability(html)
        code_avail = self._extract_code_availability(html)

        paper_record = {
            "paper_title": meta.get("title", ""),
            "doi": doi,
            "journal": meta.get("journal", ""),
            "year": meta.get("year"),
            "authors": meta.get("authors", []),
            "figure_id": figure_id,
            "caption_text": caption_text,
            "methods_text": methods_text,
            "data_availability": data_avail,
            "code_availability": code_avail,
            "context_summary": "",
            "figure_purpose": "",
            "encoding_notes": "",
            "conclusions_supported": "",
            "understanding_limitations": "",
        }

        paper_sources = {
            "paper_url": paper_url,
            "doi": doi,
            "figure_id": figure_id,
            "sources": {
                "title": {"url": paper_url, "method": "html_meta", "text": meta.get("title", "")},
                "caption": {"url": paper_url, "method": "html_extraction", "text": caption_text},
                "methods": {"url": paper_url, "method": "html_extraction", "text": methods_text[:2000]},
                "data_availability": {"url": paper_url, "method": "html_extraction", "text": data_avail},
                "code_availability": {"url": paper_url, "method": "html_extraction", "text": code_avail},
            },
        }

        with open(discovery_dir / "paper_record.json", "w", encoding="utf-8") as f:
            json.dump(paper_record, f, indent=2, ensure_ascii=False)
        with open(discovery_dir / "paper_sources.json", "w", encoding="utf-8") as f:
            json.dump(paper_sources, f, indent=2, ensure_ascii=False)

        notes = f"""# Figure Context Note

## Figure
{figure_id}

## Paper
{meta.get("title", "")}

## DOI
{doi}

## Authors
{", ".join(meta.get("authors", []))}

## Journal
{meta.get("journal", "")} ({meta.get("year", "")})

## Caption
{caption_text[:1000]}

## Methods (first 2000 chars)
{methods_text[:2000]}

## Data Availability
{data_avail[:500]}

## Code Availability
{code_avail[:500]}

## Purpose of this Figure
*To be filled after review*

## Why this plot type was chosen
*To be filled*

## Encoding
*To be filled*

## Conclusions supported
*To be filled*

## Limitations
*To be filled*
"""
        with open(notes_dir / "figure_context_note.md", "w", encoding="utf-8") as f:
            f.write(notes)

        return paper_record

    def _fetch_page(self, url: str) -> str:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        }
        resp = requests.get(url, headers=headers, timeout=30)
        resp.raise_for_status()
        return resp.text

    def _parse_meta(self, html: str, doi: str) -> dict:
        soup = BeautifulSoup(html, "html.parser")
        title_tag = soup.find("title")
        title = title_tag.text.strip() if title_tag else ""

        authors = []
        for tag in soup.find_all(["meta", "span", "a"]):
            if tag.get("name") == "author" or tag.get("itemprop") == "author":
                content = tag.get("content", tag.text).strip()
                if content and content not in authors:
                    authors.append(content)

        journal = ""
        for tag in soup.find_all("meta"):
            if tag.get("name") in ("citation_journal_title", "journal"):
                journal = tag.get("content", "")

        year = None
        for tag in soup.find_all("meta"):
            if tag.get("name") == "citation_publication_date":
                val = tag.get("content", "")
                m = re.search(r"(\d{4})", val)
                if m:
                    year = int(m.group(1))

        return {"title": title, "authors": authors, "journal": journal, "year": year}

    def _extract_figure_caption(self, html: str, figure_id: str) -> str:
        soup = BeautifulSoup(html, "html.parser")
        for fig in soup.find_all(["figure", "div"]):
            if fig.get("id") and figure_id.lower().replace(" ", "") in fig.get("id").lower().replace(" ", ""):
                return fig.get_text(strip=True)
        for figcaption in soup.find_all("figcaption"):
            text = figcaption.get_text(strip=True)
            if figure_id.lower().replace(" ", "") in text.lower().replace(" ", ""):
                return text
        for p in soup.find_all("p", class_=re.compile("caption|legend|fig", re.I)):
            text = p.get_text(strip=True)
            if figure_id.lower().replace(" ", "") in text.lower().replace(" ", ""):
                return text
        return ""

    def _extract_methods(self, html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")
        for section in soup.find_all(["section", "div"]):
            header = section.find(["h2", "h3", "h4"])
            if header and "method" in header.get_text(strip=True).lower():
                return section.get_text(strip=True)[:5000]
        for div in soup.find_all("div", class_=re.compile("method", re.I)):
            return div.get_text(strip=True)[:5000]
        return ""

    def _extract_data_availability(self, html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")
        for section in soup.find_all(["section", "div"]):
            header = section.find(["h2", "h3", "h4"])
            if header and "data availability" in header.get_text(strip=True).lower():
                return section.get_text(strip=True)
        return ""

    def _extract_code_availability(self, html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")
        for section in soup.find_all(["section", "div"]):
            header = section.find(["h2", "h3", "h4"])
            if header and "code availability" in header.get_text(strip=True).lower():
                return section.get_text(strip=True)
        return ""
