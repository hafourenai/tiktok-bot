"""Async orchestration service for Web Scraper & Place Research Skill."""
import asyncio
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

import httpx

from src.scraper.extractor import extract_page_intelligence, parse_patterns_from_text
from src.scraper.models import PageIntelligence, ScrapeRecord, SearchResult
from src.scraper.search import search_duckduckgo
from src.scraper.security import DEFAULT_MAX_PAGE_BYTES, ScraperError, is_safe_public_url
from src.scraper.storage import ScraperStorage
from src.scraper.errors import TorProxyError
from src.scraper.network import DEFAULT_TOR_PROXY_URL, ScraperNetwork

logger = logging.getLogger(__name__)


class ScraperService:
    """Main async service orchestrating multi-source research, direct URL scraping, and storage."""

    def __init__(
        self,
        db_path: str | Path,
        default_city: str = "",
        http_timeout: float = 12.0,
        max_page_bytes: int = DEFAULT_MAX_PAGE_BYTES,
        concurrency: int = 3,
        use_tor_proxy: bool = False,
        tor_proxy_url: str = DEFAULT_TOR_PROXY_URL,
    ):
        self.storage = ScraperStorage(db_path)
        # Retained for compatibility; queries use only explicit city_context.
        self.default_city = default_city.strip()
        self.http_timeout = http_timeout
        self.max_page_bytes = max_page_bytes
        self._semaphore = asyncio.Semaphore(max(1, concurrency))
        self.network = ScraperNetwork(use_tor_proxy, tor_proxy_url)

    async def _bounded_search(
        self,
        query: str,
        max_results: int,
        client: httpx.AsyncClient,
    ) -> tuple[list[SearchResult], Optional[str]]:
        async with self._semaphore:
            return await search_duckduckgo(
                query,
                max_results=max_results,
                timeout=self.http_timeout,
                client=client,
                network=self.network,
            )

    async def _bounded_extract(
        self,
        url: str,
        client: httpx.AsyncClient,
    ) -> PageIntelligence:
        async with self._semaphore:
            return await extract_page_intelligence(
                url,
                timeout=self.http_timeout,
                max_bytes=self.max_page_bytes,
                client=client,
                network=self.network,
            )

    async def research_target(
        self,
        target_name: str,
        city_context: Optional[str] = None,
    ) -> ScrapeRecord:
        """
        Execute parallel multi-query search + deep page extraction for a place/topic.
        """
        clean_target = (target_name or "").strip()
        if not clean_target:
            raise ScraperError("Nama target riset tidak boleh kosong")

        city = (city_context or "").strip()
        q_main = f"{clean_target} {city} alamat jam buka harga tiket menu".strip()
        q_review = f"{clean_target} {city} review rekomendasi menu wajib".strip()

        await self.network.check_available()
        async with self.network.create_client(self.http_timeout) as client:
            (res_main, err_main), (res_rev, err_rev) = await asyncio.gather(
                self._bounded_search(q_main, 4, client),
                self._bounded_search(q_review, 3, client),
            )

            combined = res_main + res_rev
            if not combined:
                if err_main or err_rev:
                    raise ScraperError(err_main or err_rev or "Pencarian gagal")
                raise ScraperError(f"Tidak ditemukan hasil yang relevan untuk \"{clean_target}\".")

            seen_urls: set[str] = set()
            unique_results: list[SearchResult] = []
            for item in combined:
                if item.url and item.url not in seen_urls:
                    seen_urls.add(item.url)
                    unique_results.append(item)

            top_urls = [item.url for item in unique_results[:3] if item.url]
            page_details: list[PageIntelligence] = []
            if top_urls:
                fetched = await asyncio.gather(
                    *(self._bounded_extract(u, client) for u in top_urls),
                    return_exceptions=True,
                )
                for item in fetched:
                    if isinstance(item, TorProxyError):
                        raise item
                    if isinstance(item, PageIntelligence) and not item.error:
                        page_details.append(item)

        combined_snippets = " | ".join(
            f"{item.title}: {item.snippet}" for item in unique_results
        )
        snippet_patterns = parse_patterns_from_text(combined_snippets)

        all_addresses = list(snippet_patterns["addresses"])
        all_hours = list(snippet_patterns["hours"])
        all_prices = list(snippet_patterns["prices"])
        all_ratings = list(snippet_patterns["ratings"])

        for page in page_details:
            jld = page.json_ld
            if jld.get("address"):
                all_addresses.insert(0, jld["address"])
            if jld.get("hours"):
                all_hours.insert(0, jld["hours"])
            if jld.get("price_range"):
                all_prices.insert(0, jld["price_range"])
            if jld.get("rating"):
                all_ratings.insert(0, jld["rating"])

            all_addresses.extend(page.addresses)
            all_hours.extend(page.hours)
            all_prices.extend(page.prices)
            all_ratings.extend(page.ratings)

        best_address = next((a for a in all_addresses if a), "Cek detail di tautan sumber")
        best_hours = ", ".join(list(dict.fromkeys(all_hours))[:2]) or "Cek jam buka di sumber"
        best_prices = ", ".join(list(dict.fromkeys(all_prices))[:4]) or "Harga bervariasi (cek sumber)"
        best_rating = next((r for r in all_ratings if r), "-")

        primary_source = unique_results[0]
        highlights_list = [r.snippet for r in unique_results[:3] if r.snippet]
        highlights_text = " • ".join(highlights_list)[:420] or "Ringkasan tersedia di tautan sumber."

        record = ScrapeRecord(
            created_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            target_name=clean_target,
            category=city or "Umum",
            address=best_address,
            opening_hours=best_hours,
            price_range=best_prices,
            rating=best_rating,
            highlights=highlights_text,
            source_title=primary_source.title,
            source_url=primary_source.url,
            all_sources=[item.to_dict() for item in unique_results[:5]],
        )
        await asyncio.to_thread(self.storage.save_record, record)
        return record

    async def search_places(self, target: str, city: str = "") -> list[ScrapeRecord]:
        """Return independent, attributed candidates instead of a merged place record.

        Only an unambiguous structured business supplies place fields. Other pages
        remain web references; their snippets must not become addresses or ratings.
        """
        await self.network.check_available()
        async with self.network.create_client(self.http_timeout) as client:
            query = f"{target} {city}".strip() if city else target.strip()
            results, error = await self._bounded_search(query, 5, client)
            if not results:
                raise ScraperError(error or "Tidak ditemukan hasil. Coba lokasi yang lebih spesifik.")
            unique: list[SearchResult] = []
            seen: set[str] = set()
            for result in results:
                parsed = urlsplit(result.url)
                key = urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"), parsed.query, ""))
                if key not in seen:
                    seen.add(key)
                    unique.append(result)
            pages = await asyncio.gather(
                *(self._bounded_extract(item.url, client) for item in unique),
                return_exceptions=True,
            )

        records: list[ScrapeRecord] = []
        for page in pages:
            if isinstance(page, TorProxyError):
                raise page
        seen_places: set[tuple[str, str]] = set()
        for source, page in zip(unique, pages):
            place = page.place if isinstance(page, PageIntelligence) and not page.error else {}
            if place:
                key = (place["name"].casefold(), place.get("address", "").casefold())
                if key in seen_places:
                    continue
                seen_places.add(key)
            record = ScrapeRecord(
                created_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                target_name=place.get("name") or source.title,
                category=("Kandidat tempat" if place else "Referensi web") + (f": {city}" if city else ""),
                address=place.get("address", "Belum terverifikasi"),
                opening_hours=place.get("hours", "Belum terverifikasi"),
                price_range=place.get("price_range", "Belum terverifikasi"),
                rating=place.get("rating", "-"),
                highlights=("Data terstruktur dari sumber, bukan verifikasi Google Maps. " if place
                            else "Halaman referensi; belum mengidentifikasi satu tempat. ") + source.snippet[:250],
                source_title=source.title,
                source_url=source.url,
                all_sources=[source.to_dict()],
            )
            await asyncio.to_thread(self.storage.save_record, record)
            records.append(record)
        return records

    async def scrape_direct_url(self, url: str) -> ScrapeRecord:
        """Validate and deterministically extract structured fields from a single public URL."""
        clean_url = (url or "").strip()
        is_safe, reason = await is_safe_public_url(clean_url, network=self.network, timeout=self.http_timeout)
        if not is_safe:
            raise ScraperError(reason)

        await self.network.check_available()
        async with self.network.create_client(self.http_timeout) as client:
            info = await self._bounded_extract(clean_url, client)

        if info.error:
            raise ScraperError(info.error)

        jld = info.json_ld
        record = ScrapeRecord(
            created_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            target_name=info.title or info.url,
            category="Direct URL",
            address=jld.get("address") or (", ".join(info.addresses[:1]) or "-"),
            opening_hours=jld.get("hours") or (", ".join(info.hours[:2]) or "-"),
            price_range=jld.get("price_range") or (", ".join(info.prices[:3]) or "-"),
            rating=jld.get("rating") or (", ".join(info.ratings[:1]) or "-"),
            highlights=info.description or "Ekstraksi langsung dari URL.",
            source_title=info.title or info.url,
            source_url=info.url,
        )
        await asyncio.to_thread(self.storage.save_record, record)
        return record

    async def get_history(self, limit: int = 10) -> list[ScrapeRecord]:
        return await asyncio.to_thread(self.storage.get_records, limit)

    async def count_records(self) -> int:
        return await asyncio.to_thread(self.storage.count_records)

    async def clear_history(self) -> int:
        return await asyncio.to_thread(self.storage.clear_records)

    async def export_csv(self, limit: int = 500) -> bytes:
        return await asyncio.to_thread(self.storage.export_csv_bytes, limit)

    async def export_json(self, limit: int = 500) -> bytes:
        return await asyncio.to_thread(self.storage.export_json_bytes, limit)
