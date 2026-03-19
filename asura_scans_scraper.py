"""
Asura Scans scraper (Python conversion of the provided Rhai add-on).

This module targets https://asuracomic.net and exposes the same high-level
features:
  - get_source_info
  - search_series
  - get_series
  - get_chapters
  - get_chapter_pages
  - get_latest_updates

It uses HTTP scraping first and optionally falls back to browser automation
with Playwright when needed (mainly for client-rendered content).
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus, urljoin

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://asuracomic.net"


def _parse_float(value: str) -> float:
    """Best-effort float parsing for chapter numbers."""
    if not value:
        return 0.0
    try:
        return float(value)
    except ValueError:
        match = re.search(r"\d+(?:\.\d+)?", value)
        return float(match.group(0)) if match else 0.0


class AsuraScansScraper:
    """Python scraper equivalent of the Rhai Asura Scans add-on."""

    BASE_URL = BASE_URL

    def __init__(self, timeout: int = 25) -> None:
        self.timeout = timeout
        self.session = requests.Session()

    @staticmethod
    def get_headers() -> Dict[str, str]:
        return {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,"
                "image/webp,*/*;q=0.8"
            ),
            "Accept-Language": "en-US,en;q=0.5",
            "Referer": BASE_URL,
        }

    @staticmethod
    def _looks_like_next_error(html_text: str) -> bool:
        if not html_text:
            return True
        return any(
            marker in html_text
            for marker in (
                "__next_error__",
                '"FATAL"',
                "NEXT_NOT_FOUND",
                "Internal Server Error",
            )
        )

    def fetch_html(self, url: str) -> str:
        """Fetch HTML with retry path for Next.js error pages."""
        headers = self.get_headers()
        try:
            response = self.session.get(url, headers=headers, timeout=self.timeout)
            response.raise_for_status()
            text = response.text
        except requests.RequestException:
            text = ""

        if not self._looks_like_next_error(text):
            return text

        try:
            # Retry once using a fresh request object.
            response = requests.get(url, headers=headers, timeout=self.timeout)
            response.raise_for_status()
            return response.text
        except requests.RequestException:
            return text

    @staticmethod
    def get_source_info() -> Dict[str, Any]:
        return {
            "id": "asurascans",
            "name": "Asura Scans",
            "base_url": BASE_URL,
            "language": "en",
            "supported_languages": ["en"],
            "requires_authentication": False,
            "capability_level": "browser_automation",
        }

    @staticmethod
    def _extract_slug_from_href(href: str) -> str:
        if not href:
            return ""
        if "/series/" in href:
            slug = href.split("/series/", 1)[1]
        elif href.startswith("series/"):
            slug = href[7:]
        else:
            return ""
        slug = slug.split("/", 1)[0].split("?", 1)[0].strip()
        if not slug or len(slug) > 100:
            return ""
        return slug

    @staticmethod
    def _slug_to_title(slug: str) -> str:
        parts = slug.split("-")
        if len(parts) > 1:
            parts = parts[:-1]
        candidate = " ".join(parts if parts else [slug.replace("-", " ")])
        return " ".join(word.capitalize() for word in candidate.split())

    @staticmethod
    def _soup(html_text: str) -> BeautifulSoup:
        return BeautifulSoup(html_text or "", "html.parser")

    def extract_series_from_html(
        self,
        html_text: str,
        query: str = "",
        seen: Optional[Dict[str, bool]] = None,
    ) -> List[Dict[str, Any]]:
        series: List[Dict[str, Any]] = []
        query_lower = (query or "").lower()
        seen = seen or {}
        doc = self._soup(html_text)

        items = doc.select("a[href*='series/']")
        for item in items:
            href = (item.get("href") or "").strip()
            slug = self._extract_slug_from_href(href)
            if not slug or slug in seen:
                continue
            seen[slug] = True

            title = ""
            title_span = item.select_one("span.block.font-bold")
            if title_span:
                title = title_span.get_text(strip=True)

            if title in ("", "MANHWA", "MANGA"):
                for div_el in item.select("div"):
                    div_text = div_el.get_text(" ", strip=True)
                    if (
                        div_text
                        and len(div_text) < 80
                        and div_text not in ("MANHWA", "MANGA")
                        and not div_text.startswith("Chapter")
                        and "<!--" not in div_text
                    ):
                        title = div_text
                        break

            if title in ("", "MANHWA", "MANGA"):
                title = self._slug_to_title(slug)

            img = item.select_one("img")
            cover_url = img.get("src") if img else None

            if query_lower and query_lower not in title.lower():
                continue

            series.append(
                {
                    "id": slug,
                    "title": title,
                    "url": f"{BASE_URL}/series/{slug}",
                    "cover_url": cover_url,
                    "alternate_titles": [],
                    "authors": [],
                    "artists": [],
                    "status": None,
                    "genres": [],
                    "tags": [],
                    "description": None,
                }
            )
        return series

    @staticmethod
    def browser_is_available() -> bool:
        try:
            import playwright.sync_api  # noqa: F401

            return True
        except Exception:
            return False

    def _search_series_browser_fallback(self, url: str) -> List[Dict[str, Any]]:
        """
        Browser fallback for SPA/client-rendered paths.

        Requires Playwright:
            pip install playwright
            playwright install chromium
        """
        try:
            from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
            from playwright.sync_api import sync_playwright
        except Exception:
            return []

        html_text = ""
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                user_agent=self.get_headers()["User-Agent"],
                locale="en-US",
            )
            page = context.new_page()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                try:
                    page.wait_for_selector("a[href*='series/']", timeout=15000)
                except PlaywrightTimeoutError:
                    # Keep going; DOM might still contain usable links.
                    pass
                html_text = page.content()
            finally:
                context.close()
                browser.close()
        return self.extract_series_from_html(html_text, query="", seen={})

    def search_series(
        self,
        query: str = "",
        page: int = 1,
        auth: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        del auth  # kept for API compatibility with Rhai add-on signature
        if query:
            url = f"{BASE_URL}/series?name={quote_plus(query)}&page={page}"
        else:
            url = f"{BASE_URL}/series?page={page}"

        html_text = self.fetch_html(url)
        series = self.extract_series_from_html(html_text, query="", seen={})
        if series:
            return {"series": series, "has_more": len(series) >= 15, "total": None}

        if self.browser_is_available():
            series = self._search_series_browser_fallback(url)
            if series:
                return {"series": series, "has_more": len(series) >= 15, "total": None}

        return {"series": [], "has_more": False, "total": None}

    @staticmethod
    def _series_url_and_slug(id_or_url: str) -> Tuple[str, str]:
        if id_or_url.startswith("http"):
            url = id_or_url
            slug = ""
            if "/series/" in id_or_url:
                slug = id_or_url.split("/series/", 1)[1].split("/", 1)[0].split("?", 1)[0]
            return url, slug or id_or_url
        return f"{BASE_URL}/series/{id_or_url}", id_or_url

    def get_series(
        self, id_or_url: str, auth: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        del auth
        url, slug = self._series_url_and_slug(id_or_url)
        html_text = self.fetch_html(url)
        doc = self._soup(html_text)

        title = ""
        title_el = doc.select_one("span.text-xl.font-bold")
        if title_el:
            title = title_el.get_text(strip=True)
        if not title:
            m = re.search(
                r"<span[^>]*text-xl[^>]*font-bold[^>]*>([^<]+)</span>",
                html_text,
                flags=re.IGNORECASE,
            )
            if m:
                title = m.group(1).strip()
        if not title:
            m = re.search(r"<title>([^<]+)</title>", html_text, flags=re.IGNORECASE)
            if m:
                title = m.group(1).replace(" - Asura", "").strip()

        cover_url: Optional[str] = None
        cover_el = doc.select_one("img[alt='poster']")
        if cover_el:
            cover_url = cover_el.get("src")
        if not cover_url:
            m = re.search(r'alt="poster"[^>]*src="([^"]+)"', html_text, flags=re.IGNORECASE)
            if not m:
                m = re.search(r'src="([^"]+)"[^>]*alt="poster"', html_text, flags=re.IGNORECASE)
            if m:
                cover_url = m.group(1)
        if not cover_url:
            m = re.search(
                r"https://gg\.asuracomic\.net/storage/media/\d+/conversions/"
                r"[A-Za-z0-9]+-optimized\.webp",
                html_text,
            )
            if m:
                cover_url = m.group(0)

        description: Optional[str] = None
        desc_el = doc.select_one("span.font-medium.text-sm")
        if desc_el:
            description = desc_el.get_text(" ", strip=True)
        if not description:
            m = re.search(
                r"Synopsis[^<]*</[^>]+>\s*<[^>]+>([^<]{20,})",
                html_text,
                flags=re.IGNORECASE,
            )
            if m:
                description = m.group(1).strip()

        status: Optional[str] = None
        for el in doc.select("span.status"):
            text = el.get_text(strip=True).lower()
            if text == "ongoing":
                status = "Ongoing"
                break
            if text == "completed":
                status = "Completed"
                break
            if text == "hiatus":
                status = "Hiatus"
                break
        if status is None:
            m = re.search(r'class="status[^"]*">([^<]+)<', html_text, flags=re.IGNORECASE)
            if m:
                s = m.group(1).strip().lower()
                if s == "ongoing":
                    status = "Ongoing"
                elif s == "completed":
                    status = "Completed"
                elif s == "hiatus":
                    status = "Hiatus"

        genres: List[str] = []
        for link in doc.select("a[href*='genres=']"):
            genre = link.get_text(strip=True).replace(",", "").strip()
            if genre and len(genre) < 30 and genre not in genres:
                genres.append(genre)
        if not genres:
            for m in re.finditer(r'genres=\d+"[^>]*>\s*([^<]+)<', html_text):
                genre = m.group(1).replace(",", "").strip()
                if genre and len(genre) < 30 and genre not in genres:
                    genres.append(genre)

        authors: List[str] = []
        artists: List[str] = []

        author_match = re.search(
            r"(?i)Author\s*</h3>\s*<h3[^>]*>([^<]+)<",
            html_text,
        )
        if author_match:
            name = author_match.group(1).strip()
            if name and name not in ("-", "_") and name.lower() != "updating":
                authors.append(name)
        if not authors:
            auth_match = re.search(
                r"(?i)>\s*Author\s*<[^>]*>\s*<[^>]*>([^<]+)<",
                html_text,
            )
            if auth_match:
                name = auth_match.group(1).strip()
                if name and name not in ("-", "_") and name.lower() != "updating":
                    authors.append(name)

        artist_match = re.search(
            r"(?i)Artist\s*</h3>\s*<h3[^>]*>([^<]+)<",
            html_text,
        )
        if artist_match:
            name = artist_match.group(1).strip()
            if name and name not in ("-", "_") and name.lower() != "updating":
                artists.append(name)

        alternate_titles: List[str] = []
        alt_match = re.search(
            r"(?i)Alternative\s*(?:Titles?)?\s*</h3>\s*<h3[^>]*>([^<]+)<",
            html_text,
        )
        if alt_match:
            raw_alts = alt_match.group(1).strip()
            if raw_alts and raw_alts != "-":
                parts = [p.strip() for p in re.split(r"[,;]", raw_alts) if p.strip()]
                for item in parts:
                    if item != title:
                        alternate_titles.append(item)

        tags: List[str] = []
        type_match = re.search(
            r"(?i)Type\s*</h3>\s*<h3[^>]*>([^<]+)<",
            html_text,
        )
        if type_match:
            item = type_match.group(1).strip()
            if item and item != "-":
                tags.append(item)

        return {
            "id": slug,
            "title": title,
            "alternate_titles": alternate_titles,
            "description": description,
            "cover_url": cover_url,
            "authors": authors,
            "artists": artists,
            "status": status,
            "genres": genres,
            "tags": tags,
            "year": None,
            "content_rating": "suggestive",
            "url": url,
            "extra": {
                "source_name": "Asura Scans",
                "auto_match_metadata": True,
            },
        }

    @staticmethod
    def _absolute_url(href: str) -> str:
        href = (href or "").strip()
        if not href:
            return ""
        if href.startswith("http"):
            return href
        if href.startswith("/"):
            return f"{BASE_URL}{href}"
        if "chapter/" in href:
            return f"{BASE_URL}/series/{href}"
        return urljoin(f"{BASE_URL}/", href)

    def get_chapters(
        self, series_id: str, auth: Optional[Dict[str, Any]] = None
    ) -> List[Dict[str, Any]]:
        del auth
        url, _ = self._series_url_and_slug(series_id)
        html_text = self.fetch_html(url)
        doc = self._soup(html_text)

        chapter_hrefs: List[str] = []
        for a in doc.select("a[href*='chapter/']"):
            href = (a.get("href") or "").strip()
            if href:
                chapter_hrefs.append(href)

        if not chapter_hrefs:
            chapter_hrefs.extend(re.findall(r'href="([^"]*chapter/[^"]+)"', html_text))

        chapters: List[Dict[str, Any]] = []
        seen: Dict[str, bool] = {}

        for href in chapter_hrefs:
            chapter_num = ""
            if "/chapter/" in href:
                chapter_num = href.split("/chapter/", 1)[1].split("/", 1)[0].split("?", 1)[0]
            elif "chapter/" in href:
                chapter_num = href.split("chapter/", 1)[1].split("/", 1)[0].split("?", 1)[0]
            chapter_num = chapter_num.strip()
            if not chapter_num or chapter_num in seen:
                continue
            seen[chapter_num] = True

            chapter_url = self._absolute_url(href)
            if not chapter_url:
                continue

            chapters.append(
                {
                    "id": chapter_url,
                    "series_id": series_id,
                    "number": chapter_num,
                    "title": None,
                    "volume": None,
                    "language": "en",
                    "scanlator": "Asura Scans",
                    "url": chapter_url,
                    "published_at": None,
                    "page_count": None,
                    "extra": {},
                }
            )

        chapters.sort(key=lambda ch: _parse_float(ch.get("number", "")))
        return chapters

    def get_chapter_pages(
        self, chapter_id: str, auth: Optional[Dict[str, Any]] = None
    ) -> List[Dict[str, Any]]:
        del auth
        url = chapter_id if chapter_id.startswith("http") else f"{BASE_URL}/series/{chapter_id}"
        html_text = self.fetch_html(url)

        matches = re.findall(
            r"https://[a-z]+\.asuracomic\.net/storage/media/\d+/conversions/"
            r"[A-Za-z0-9]+-optimized\.webp",
            html_text,
        )
        if not matches:
            matches = re.findall(
                r"https://[^\"\s]+/storage/media/\d+/conversions/[A-Za-z0-9]+-optimized\.webp",
                html_text,
            )

        pages: List[Dict[str, Any]] = []
        seen: Dict[str, bool] = {}
        idx = 0
        for img_url in matches:
            if img_url in seen:
                continue
            seen[img_url] = True
            pages.append(
                {
                    "index": idx,
                    "url": img_url,
                    "headers": {"Referer": url},
                    "referer": url,
                }
            )
            idx += 1
        return pages

    def get_latest_updates(
        self, page: int = 1, auth: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        result = self.search_series(query="", page=page, auth=auth)
        series = [
            {
                "id": s["id"],
                "title": s["title"],
                "url": s["url"],
                "cover_url": s.get("cover_url"),
                "updated_at": None,
            }
            for s in result.get("series", [])
        ]
        return {"series": series, "has_more": result.get("has_more", False)}


# Convenience singleton + function wrappers (matching Rhai-style callable names)
_SCRAPER = AsuraScansScraper()


def get_headers() -> Dict[str, str]:
    return _SCRAPER.get_headers()


def fetch_html(url: str) -> str:
    return _SCRAPER.fetch_html(url)


def get_source_info() -> Dict[str, Any]:
    return _SCRAPER.get_source_info()


def extract_series_from_html(
    html_text: str, query: str = "", seen: Optional[Dict[str, bool]] = None
) -> List[Dict[str, Any]]:
    return _SCRAPER.extract_series_from_html(html_text, query=query, seen=seen)


def search_series(
    query: str = "", page: int = 1, auth: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    return _SCRAPER.search_series(query=query, page=page, auth=auth)


def get_series(id_or_url: str, auth: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return _SCRAPER.get_series(id_or_url=id_or_url, auth=auth)


def get_chapters(
    series_id: str, auth: Optional[Dict[str, Any]] = None
) -> List[Dict[str, Any]]:
    return _SCRAPER.get_chapters(series_id=series_id, auth=auth)


def get_chapter_pages(
    chapter_id: str, auth: Optional[Dict[str, Any]] = None
) -> List[Dict[str, Any]]:
    return _SCRAPER.get_chapter_pages(chapter_id=chapter_id, auth=auth)


def get_latest_updates(page: int = 1, auth: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return _SCRAPER.get_latest_updates(page=page, auth=auth)


if __name__ == "__main__":
    # Tiny smoke check (does not run browser fallback).
    info = get_source_info()
    print(f"{info['name']} ({info['id']}) -> {info['base_url']}")
