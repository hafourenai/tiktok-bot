"""Async DuckDuckGo HTML search client and parser."""
import html
import logging
import re
from html.parser import HTMLParser
from typing import Optional
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import httpx

from src.scraper.models import SearchResult
from src.scraper.errors import TorProxyError
from src.scraper.network import ScraperNetwork
from src.scraper.security import ScraperError, is_safe_public_url, safe_http_get

try:
    from bs4 import BeautifulSoup
    HAS_BS4 = True
except ImportError:
    HAS_BS4 = False

logger = logging.getLogger(__name__)

DDG_HTML_ENDPOINT = "https://html.duckduckgo.com/html/?q="

CHALLENGE_MARKERS = (
    "anomaly-modal",
    "challenge-form",
    "bots use duckduckgo",
    "please complete the following challenge",
    "select all squares",
)


def clean_ddg_url(raw_href: str) -> str:
    """Clean DuckDuckGo redirect URLs (`uddg=`) and protocol-relative links."""
    href = html.unescape((raw_href or "").strip())
    if not href:
        return ""
    if "uddg=" in href:
        parsed = urlparse(href)
        qs = parse_qs(parsed.query)
        if "uddg" in qs and qs["uddg"]:
            return unquote(qs["uddg"][0])
    if href.startswith("//"):
        return "https:" + href
    return href


def _is_ad_url(url: str) -> bool:
    parsed = urlparse(url)
    return "duckduckgo.com" in (parsed.hostname or "").lower() and parsed.path.startswith("/y.js")


class _DuckDuckGoHTMLParser(HTMLParser):
    """Stdlib HTMLParser for DuckDuckGo HTML results."""

    VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self._stack: list[tuple[str, bool]] = []  # (tag, is_ad_container)
        self._in_title = False
        self._in_snippet = False
        self._title_depth = 0
        self._snippet_depth = 0
        self._current_href = ""
        self._title_parts: list[str] = []
        self._snippet_parts: list[str] = []

    def _in_ad(self) -> bool:
        return any(is_ad for _, is_ad in self._stack)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        classes = set(attr_map.get("class", "").split())
        is_ad = "result--ad" in classes or "badge--ad" in classes
        if tag not in self.VOID_TAGS:
            self._stack.append((tag, is_ad))

        if self._in_ad():
            return

        if tag == "a" and "result__a" in classes:
            self._in_title = True
            self._title_depth = len(self._stack)
            self._current_href = attr_map.get("href", "")
            self._title_parts = []
        elif "result__snippet" in classes and self.results:
            self._in_snippet = True
            self._snippet_depth = len(self._stack)
            self._snippet_parts = []

    def handle_endtag(self, tag: str) -> None:
        if self._in_title and len(self._stack) <= self._title_depth and tag == "a":
            self._in_title = False
            title = re.sub(r"\s+", " ", "".join(self._title_parts)).strip()
            href = clean_ddg_url(self._current_href)
            if href.startswith(("http://", "https://")) and not _is_ad_url(href):
                self.results.append({"title": title or href, "url": href, "snippet": ""})

        if self._in_snippet and len(self._stack) <= self._snippet_depth:
            self._in_snippet = False
            if self.results and not self.results[-1]["snippet"]:
                self.results[-1]["snippet"] = re.sub(r"\s+", " ", "".join(self._snippet_parts)).strip()

        while self._stack:
            popped_tag, _ = self._stack.pop()
            if popped_tag == tag:
                break

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)
        elif self._in_snippet:
            self._snippet_parts.append(data)


def parse_ddg_results(raw_html: str, max_results: int = 5) -> list[SearchResult]:
    """Parse DuckDuckGo HTML response into SearchResult items."""
    if not raw_html:
        return []

    parsed_items: list[SearchResult] = []
    if HAS_BS4:
        soup = BeautifulSoup(raw_html, "html.parser")
        for block in soup.select(".result"):
            classes = block.get("class", [])
            if "result--ad" in classes:
                continue
            a_tag = block.select_one(".result__title a") or block.select_one("a.result__a")
            snip_tag = block.select_one(".result__snippet")
            if not a_tag:
                continue
            href = clean_ddg_url(a_tag.get("href", ""))
            if not href.startswith(("http://", "https://")) or _is_ad_url(href):
                continue
            parsed_items.append(
                SearchResult(
                    title=a_tag.get_text(" ", strip=True) or href,
                    url=href,
                    snippet=snip_tag.get_text(" ", strip=True) if snip_tag else "",
                )
            )
            if len(parsed_items) >= max_results:
                break
        return parsed_items

    parser = _DuckDuckGoHTMLParser()
    parser.feed(raw_html)
    parser.close()
    for item in parser.results[:max_results]:
        parsed_items.append(
            SearchResult(
                title=item["title"],
                url=item["url"],
                snippet=item["snippet"],
            )
        )
    return parsed_items


def is_ddg_challenge(raw_html: str, status_code: int) -> bool:
    """Detect whether DuckDuckGo responded with an anti-bot challenge or rate limit."""
    if status_code in {202, 403, 429}:
        return True
    lowered = (raw_html or "").lower()
    return any(marker in lowered for marker in CHALLENGE_MARKERS)


async def search_duckduckgo(
    query: str,
    max_results: int = 5,
    timeout: float = 12.0,
    client: Optional[httpx.AsyncClient] = None,
    network: Optional[ScraperNetwork] = None,
) -> tuple[list[SearchResult], Optional[str]]:
    """
    Search DuckDuckGo HTML asynchronously and return safe public URLs.

    Returns: (results, error_message)
    """
    clean_query = (query or "").strip()
    if not clean_query:
        return [], "Kueri pencarian kosong"

    url = DDG_HTML_ENDPOINT + quote_plus(clean_query)
    try:
        _final_url, raw_html, status_code = await safe_http_get(
            url,
            timeout=timeout,
            client=client,
            network=network,
        )
    except TorProxyError:
        raise
    except ScraperError as exc:
        return [], str(exc)
    except Exception as exc:
        logger.warning("DuckDuckGo search error for %r: %s", clean_query, type(exc).__name__)
        return [], f"Gagal mencari ({type(exc).__name__})"

    if status_code == 429:
        return [], "Mesin pencari membatasi permintaan sementara (HTTP 429). Coba lagi beberapa saat."

    results = parse_ddg_results(raw_html, max_results=max_results * 2)
    if not results:
        if is_ddg_challenge(raw_html, status_code):
            return [], "Mesin pencari menampilkan tantangan anti-bot; coba lagi nanti atau gunakan /scrape <url>."
        if status_code >= 400:
            return [], f"Pencarian gagal (HTTP {status_code})"
        return [], None

    safe_results: list[SearchResult] = []
    for item in results:
        is_safe, _reason = await is_safe_public_url(item.url, network=network, timeout=timeout)
        if is_safe:
            safe_results.append(item)
            if len(safe_results) >= max_results:
                break

    return safe_results, None
