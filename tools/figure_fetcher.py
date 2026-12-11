import json
import re
from pathlib import Path

import requests
from bs4 import BeautifulSoup


class FigureFetcher:
    def fetch_figure(self, figure_page_url: str, figure_id: str, job_dir: Path) -> Path:
        input_dir = job_dir / "input"
        input_dir.mkdir(parents=True, exist_ok=True)

        html = self._fetch_page(figure_page_url)
        image_urls = self._find_figure_images(html, figure_id)

        downloaded = []
        for url in image_urls:
            dest = input_dir / f"publication_{figure_id.replace(' ', '_').lower()}.png"
            self._download_image(url, dest)
            if dest.exists() and dest.stat().st_size > 1000:
                downloaded.append(dest)

        if not downloaded:
            fallback = self._try_any_figure_image(html, input_dir, figure_id)
            downloaded.extend(fallback)

        if not downloaded:
            fallback_links = self._try_highres_links(html, figure_id, input_dir)
            downloaded.extend(fallback_links)

        if downloaded:
            with open(input_dir / "figure_sources.json", "w", encoding="utf-8") as f:
                json.dump({
                    "figure_id": figure_id,
                    "page_url": figure_page_url,
                    "image_urls": image_urls,
                    "downloaded_files": [str(p) for p in downloaded],
                }, f, indent=2)
            return downloaded[0]

        raise FileNotFoundError(f"Could not download figure {figure_id} from {figure_page_url}")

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

    def _normalize_url(self, url: str) -> str:
        if url.startswith("//"):
            return "https:" + url
        if url.startswith("/"):
            return "https://www.nature.com" + url
        return url

    def _find_figure_images(self, html: str, figure_id: str) -> list[str]:
        soup = BeautifulSoup(html, "html.parser")
        urls = []

        fig_id_normalized = figure_id.lower().replace(" ", "").replace("-", "")

        for img in soup.find_all("img"):
            src = img.get("src", "")
            alt = (img.get("alt", "") or "")
            class_names = " ".join(img.get("class", []))

            alt_normalized = alt.lower().replace(" ", "").replace("-", "")
            class_normalized = class_names.lower().replace(" ", "").replace("-", "")

            is_figure = (
                fig_id_normalized in alt_normalized
                or fig_id_normalized in class_normalized
                or "figure" in alt_normalized
                or "figure" in class_normalized
                or "fig" in alt_normalized
            )

            if is_figure and src.endswith((".jpg", ".jpeg", ".png", ".gif", ".webp")):
                urls.append(self._normalize_url(src))

            if not is_figure and "fig" in src.lower() and figure_id.split()[-1] in src:
                urls.append(self._normalize_url(src))

        return urls

    def _download_image(self, url: str, dest: Path) -> None:
        try:
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
            resp = requests.get(url, headers=headers, timeout=60)
            resp.raise_for_status()
            dest.write_bytes(resp.content)
        except Exception:
            pass

    def _try_any_figure_image(self, html: str, input_dir: Path, figure_id: str) -> list[Path]:
        soup = BeautifulSoup(html, "html.parser")
        downloaded = []
        candidates = []

        for img in soup.find_all("img"):
            src = img.get("src", "")
            if "Fig" in src or "figure" in src.lower():
                if src.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
                    candidates.append(self._normalize_url(src))

        # De-duplicate, keep unique
        seen = set()
        unique = []
        for c in candidates:
            if c not in seen:
                seen.add(c)
                unique.append(c)

        for url in unique:
            dest = input_dir / f"publication_{figure_id.replace(' ', '_').lower()}.png"
            self._download_image(url, dest)
            if dest.exists() and dest.stat().st_size > 1000:
                downloaded.append(dest)
                break

        return downloaded

    def _try_highres_links(self, html: str, figure_id: str, input_dir: Path) -> list[Path]:
        soup = BeautifulSoup(html, "html.parser")
        downloaded = []
        for a in soup.find_all("a"):
            href = a.get("href", "")
            text = a.text or ""
            if "download" in href.lower() and figure_id.lower().replace(" ", "") in text.lower().replace(" ", ""):
                href = self._normalize_url(href)
                ext = href.split(".")[-1].split("?")[0]
                dest = input_dir / f"publication_{figure_id.replace(' ', '_').lower()}.{ext}"
                self._download_image(href, dest)
                if dest.exists():
                    downloaded.append(dest)
        return downloaded
