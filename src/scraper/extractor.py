"""Deterministic HTML, Schema.org JSON-LD, OpenGraph, and pattern extractor."""
import json
import logging
import re
from html.parser import HTMLParser
from typing import Any, Optional

import httpx

from src.scraper.models import PageIntelligence
from src.scraper.errors import TorProxyError
from src.scraper.network import ScraperNetwork
from src.scraper.security import DEFAULT_MAX_PAGE_BYTES, ScraperError, safe_http_get

try:
    from bs4 import BeautifulSoup
    HAS_BS4 = True
except ImportError:
    HAS_BS4 = False

logger = logging.getLogger(__name__)

_PRICE_RE = re.compile(
    r"(?:Rp|IDR)[\s\.]?\d{1,3}(?:[\.,]\d{3})+(?:\s?(?:ribu|rb|jt|juta|k)\b)?|"
    r"(?:Rp|IDR)[\s\.]?\d+(?:[\.,]\d+)?\s?(?:ribu|rb|jt|juta|k)\b",
    re.IGNORECASE,
)
_HOURS_RE = re.compile(
    r"(?:pukul\s*)?\b(?:[01]?\d|2[0-3])[\.:][0-5]\d\s*(?:WIB|WITA|WIT)?\s*(?:-|–|—|s/d|sampai|hingga)\s*"
    r"(?:[01]?\d|2[0-3])[\.:][0-5]\d\s*(?:WIB|WITA|WIT)?|\bBuka\s+24\s+jam\b",
    re.IGNORECASE,
)
_ADDRESS_RE = re.compile(
    r"(?:Jl\.|Jalan)\s+[A-Z0-9][A-Za-z0-9\.\-\s,\/]{8,75}"
    r"(?:No\.?\s*\d+[A-Za-z0-9\-\/]*)?(?:,\s*[A-Za-z\s]+){0,3}"
)
_RATING_RE = re.compile(
    r"\b(?:rating\s+)?[345][\.,]\d\s*\/\s*5\b|\brating\s+[345][\.,]\d\b",
    re.IGNORECASE,
)


def parse_patterns_from_text(text: str) -> dict[str, list[str]]:
    """Extract Indonesian prices (Rp/IDR), opening hours, street addresses, and ratings."""
    source = text or ""
    prices = list(dict.fromkeys(m.strip() for m in _PRICE_RE.findall(source)))[:6]
    hours = list(dict.fromkeys(re.sub(r"\s+", " ", m).strip() for m in _HOURS_RE.findall(source)))[:4]
    addresses = list(
        dict.fromkeys(
            re.sub(r"\s+", " ", m).strip(" ,.;")
            for m in _ADDRESS_RE.findall(source)
        )
    )[:3]
    ratings = list(dict.fromkeys(re.sub(r"\s+", " ", m).strip() for m in _RATING_RE.findall(source)))[:2]

    return {
        "prices": prices,
        "hours": hours,
        "addresses": [a for a in addresses if a],
        "ratings": ratings,
    }


def _format_opening_hours_spec(spec: Any) -> list[str]:
    entries = spec if isinstance(spec, list) else [spec]
    formatted: list[str] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        opens = str(item.get("opens", "")).strip()
        closes = str(item.get("closes", "")).strip()
        if not opens and not closes:
            continue
        time_part = f"{opens}-{closes}" if opens and closes else (opens or closes)
        days = item.get("dayOfWeek")
        if isinstance(days, list):
            day_names = [str(d).rsplit("/", 1)[-1] for d in days if d]
            day_prefix = ", ".join(day_names[:3]) + ("..." if len(day_names) > 3 else "")
        elif days:
            day_prefix = str(days).rsplit("/", 1)[-1]
        else:
            day_prefix = ""
        formatted.append(f"{day_prefix} {time_part}".strip())
    return formatted


def _extract_json_ld_summary(raw_json_blocks: list[str]) -> dict[str, str]:
    """Extract address, opening hours, priceRange, and rating from JSON-LD script blocks."""
    summary: dict[str, str] = {}
    for raw_json in raw_json_blocks:
        cleaned = (raw_json or "").strip()
        if not cleaned:
            continue
        if cleaned.startswith("<!--"):
            cleaned = cleaned.removeprefix("<!--").removesuffix("-->").strip()
        try:
            data = json.loads(cleaned)
        except Exception:
            continue

        queue: list[Any] = data if isinstance(data, list) else [data]
        visited = 0
        while queue and visited < 50:
            visited += 1
            obj = queue.pop(0)
            if not isinstance(obj, dict):
                continue
            graph = obj.get("@graph")
            if isinstance(graph, list):
                queue.extend(graph)

            if "address" in obj and not summary.get("address"):
                addr = obj["address"]
                if isinstance(addr, dict):
                    parts = [
                        str(addr.get("streetAddress", "")).strip(),
                        str(addr.get("addressLocality", "")).strip(),
                        str(addr.get("addressRegion", "")).strip(),
                    ]
                    joined = ", ".join(p for p in parts if p)
                    if joined:
                        summary["address"] = joined
                elif isinstance(addr, str) and addr.strip():
                    summary["address"] = addr.strip()

            if "openingHours" in obj and not summary.get("hours"):
                oh = obj["openingHours"]
                if isinstance(oh, list):
                    val = ", ".join(str(x).strip() for x in oh if str(x).strip())
                else:
                    val = str(oh).strip()
                if val:
                    summary["hours"] = val
            elif "openingHoursSpecification" in obj and not summary.get("hours"):
                specs = _format_opening_hours_spec(obj["openingHoursSpecification"])
                if specs:
                    summary["hours"] = ", ".join(list(dict.fromkeys(specs))[:3])

            if "priceRange" in obj and not summary.get("price_range"):
                pr = str(obj["priceRange"]).strip()
                if pr:
                    summary["price_range"] = pr
            elif "offers" in obj and not summary.get("price_range"):
                offers = obj["offers"]
                offer = offers[0] if isinstance(offers, list) and offers else offers
                if isinstance(offer, dict):
                    curr = str(offer.get("priceCurrency", "")).strip()
                    price = offer.get("price") or offer.get("lowPrice")
                    if price is not None and str(price).strip():
                        summary["price_range"] = f"{curr} {price}".strip()

            if "aggregateRating" in obj and isinstance(obj["aggregateRating"], dict) and not summary.get("rating"):
                agg = obj["aggregateRating"]
                rv = agg.get("ratingValue")
                rc = agg.get("reviewCount") or agg.get("ratingCount")
                if rv is not None and str(rv).strip():
                    summary["rating"] = f"{rv}/5 ({rc} ulasan)" if rc else f"{rv}/5"

    return summary


def _extract_single_place(blocks: list[str]) -> dict[str, str]:
    """Use fields from exactly one named business, never merge separate entities."""
    place_types = {"LocalBusiness", "Restaurant", "CafeOrCoffeeShop", "FoodEstablishment",
                   "Bakery", "BarOrPub", "FastFoodRestaurant", "Store", "Hotel"}
    places: dict[tuple[str, str], dict[str, str]] = {}
    for block in blocks:
        try:
            data = json.loads(block)
        except (ValueError, TypeError):
            continue
        queue = data if isinstance(data, list) else [data]
        visited = 0
        while queue and visited < 100:
            obj = queue.pop(0)
            visited += 1
            if not isinstance(obj, dict):
                continue
            if isinstance(obj.get("@graph"), list):
                queue.extend(obj["@graph"][:50])
            types = obj.get("@type", [])
            types = [types] if isinstance(types, str) else types
            if not isinstance(types, list) or not place_types.intersection(str(t).rsplit("/", 1)[-1] for t in types):
                continue
            name = obj.get("name")
            if not isinstance(name, str) or not name.strip():
                continue
            # Do not let a business's nested graph supply another entity's fields.
            own_fields = {k: v for k, v in obj.items() if k != "@graph"}
            fields = _extract_json_ld_summary([json.dumps(own_fields)])
            rating = obj.get("aggregateRating")
            if isinstance(rating, dict) and rating.get("ratingValue") is not None:
                value = str(rating["ratingValue"])
                scale = rating.get("bestRating")
                count = rating.get("reviewCount") or rating.get("ratingCount")
                fields["rating"] = value + (f"/{scale}" if scale else " (skala tidak dicantumkan)")
                if count:
                    fields["rating"] += f" ({count} ulasan)"
            fields["name"] = name.strip()
            places[(name.strip().casefold(), fields.get("address", "").casefold())] = fields
    return next(iter(places.values())) if len(places) == 1 else {}


class _HTMLContentParser(HTMLParser):
    """Stdlib HTMLParser collecting title, meta tags, JSON-LD blocks, and visible text."""

    VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
    IGNORED_TAGS = {"script", "style", "noscript", "svg", "footer", "nav", "template"}
    BLOCK_TAGS = {
        "p", "div", "section", "article", "header", "main", "aside", "li", "ul", "ol",
        "h1", "h2", "h3", "h4", "h5", "h6", "tr", "td", "th", "br", "hr",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.og_title = ""
        self.description = ""
        self.json_ld_blocks: list[str] = []
        self._text_parts: list[str] = []
        self._title_parts: list[str] = []
        self._json_ld_parts: list[str] = []
        self._in_title = False
        self._in_json_ld = False
        self._ignored_stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if tag_l == "meta":
            prop = (attr_map.get("property") or attr_map.get("name") or "").strip().lower()
            content = attr_map.get("content", "").strip()
            if content:
                if prop in {"og:title", "twitter:title"} and not self.og_title:
                    self.og_title = content
                elif prop in {"description", "og:description", "twitter:description"} and not self.description:
                    self.description = content
            return

        if tag_l in self.VOID_TAGS:
            if tag_l == "br" and not self._ignored_stack:
                self._text_parts.append(" ")
            return

        if tag_l == "title" and not self._ignored_stack:
            self._in_title = True
            self._title_parts = []
            return

        if tag_l == "script":
            script_type = attr_map.get("type", "").split(";", 1)[0].strip().lower()
            if script_type == "application/ld+json":
                self._in_json_ld = True
                self._json_ld_parts = []
            self._ignored_stack.append(tag_l)
            return

        if tag_l in self.IGNORED_TAGS:
            self._ignored_stack.append(tag_l)
            return

        if not self._ignored_stack and tag_l in self.BLOCK_TAGS:
            self._text_parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l == "title" and self._in_title:
            self._in_title = False
            if not self.title:
                self.title = re.sub(r"\s+", " ", "".join(self._title_parts)).strip()
            return

        if tag_l == "script" and self._in_json_ld:
            self._in_json_ld = False
            raw_json = "".join(self._json_ld_parts).strip()
            if raw_json:
                self.json_ld_blocks.append(raw_json)

        if tag_l in self.IGNORED_TAGS:
            for idx in range(len(self._ignored_stack) - 1, -1, -1):
                if self._ignored_stack[idx] == tag_l:
                    del self._ignored_stack[idx:]
                    break
            return

        if not self._ignored_stack and tag_l in self.BLOCK_TAGS:
            self._text_parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)
        if self._in_json_ld:
            self._json_ld_parts.append(data)
            return
        if not self._ignored_stack and data:
            self._text_parts.append(data)

    @property
    def clean_text(self) -> str:
        return re.sub(r"\s+", " ", "".join(self._text_parts)).strip()


def extract_page_intelligence_from_html(url: str, raw_html: str) -> PageIntelligence:
    """Parse HTML string deterministically into PageIntelligence."""
    title = ""
    description = ""
    json_ld_blocks: list[str] = []
    clean_text = ""

    if HAS_BS4:
        soup = BeautifulSoup(raw_html, "html.parser")
        if soup.title and soup.title.string:
            title = soup.title.string.strip()

        for meta in soup.find_all("meta"):
            prop = (meta.get("property", "") or meta.get("name", "")).lower()
            content = (meta.get("content") or "").strip()
            if not content:
                continue
            if prop in ("og:title", "twitter:title") and not title:
                title = content
            elif prop in ("description", "og:description", "twitter:description") and not description:
                description = content

        for script in soup.find_all("script", type="application/ld+json"):
            raw_json = script.string or script.get_text()
            if raw_json:
                json_ld_blocks.append(raw_json)

        for tag in soup(["script", "style", "noscript", "svg", "footer", "nav", "template"]):
            tag.decompose()
        clean_text = soup.get_text(" ", strip=True)
    else:
        parser = _HTMLContentParser()
        parser.feed(raw_html)
        parser.close()
        title = parser.title or parser.og_title
        description = parser.description
        json_ld_blocks = parser.json_ld_blocks
        clean_text = parser.clean_text

    json_ld_summary = _extract_json_ld_summary(json_ld_blocks)
    patterns = parse_patterns_from_text(f"{title} {description} {clean_text[:15000]}")

    return PageIntelligence(
        url=url,
        title=title,
        description=description,
        json_ld=json_ld_summary,
        prices=patterns["prices"],
        hours=patterns["hours"],
        addresses=patterns["addresses"],
        ratings=patterns["ratings"],
        place=_extract_single_place(json_ld_blocks),
    )


async def extract_page_intelligence(
    url: str,
    timeout: float = 12.0,
    max_bytes: int = DEFAULT_MAX_PAGE_BYTES,
    client: Optional[httpx.AsyncClient] = None,
    network: Optional[ScraperNetwork] = None,
) -> PageIntelligence:
    """Fetch a public URL safely and extract structured intelligence."""
    try:
        final_url, raw_html, status_code = await safe_http_get(
            url,
            timeout=timeout,
            max_bytes=max_bytes,
            client=client,
            network=network,
        )
    except TorProxyError:
        raise
    except ScraperError as exc:
        return PageIntelligence(url=url, error=str(exc))
    except Exception as exc:
        logger.warning("Unexpected error fetching %s: %s", url, type(exc).__name__)
        return PageIntelligence(url=url, error=f"Gagal mengambil halaman ({type(exc).__name__})")

    if status_code >= 400:
        return PageIntelligence(url=final_url, error=f"Halaman mengembalikan status HTTP {status_code}")

    return extract_page_intelligence_from_html(final_url, raw_html)
