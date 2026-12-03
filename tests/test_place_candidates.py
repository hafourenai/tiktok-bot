import json
from unittest.mock import AsyncMock

import pytest

from src.scraper.extractor import extract_page_intelligence_from_html
from src.scraper.models import SearchResult, PageIntelligence
from src.scraper.service import ScraperService
from src.scraper.security import ScraperError


def page_with_entities(entities):
    return extract_page_intelligence_from_html(
        "https://example.com", '<script type="application/ld+json">'
        + json.dumps({"@graph": entities}) + '</script>',
    )


def test_single_business_uses_its_own_fields_only():
    page = page_with_entities([
        {"@type": "Article", "aggregateRating": {"ratingValue": 5}},
        {"@type": "Restaurant", "name": "Cafe A", "address": "Depok"},
    ])
    assert page.place == {"name": "Cafe A", "address": "Depok"}


def test_multiple_businesses_are_not_merged():
    page = page_with_entities([
        {"@type": "Restaurant", "name": "Cafe A", "address": "Depok"},
        {"@type": "Restaurant", "name": "Cafe B", "priceRange": "Rp 50.000"},
    ])
    assert page.place == {}


@pytest.mark.asyncio
async def test_candidates_keep_data_separate_and_handle_failed_pages(tmp_path, monkeypatch):
    service = ScraperService(tmp_path / "places.db")
    monkeypatch.setattr(service, "_bounded_search", AsyncMock(return_value=([
        SearchResult("Cafe A", "https://a.example", "Sumber A"),
        SearchResult("Cafe B", "https://b.example", "Sumber B"),
        SearchResult("Rekomendasi", "https://list.example", "Daftar tempat"),
        SearchResult("Duplikat", "https://a.example/#top"),
    ], None)))
    monkeypatch.setattr(service, "_bounded_extract", AsyncMock(side_effect=[
        PageIntelligence(url="https://a.example", place={"name": "Cafe A", "address": "Jl. A Depok"}),
        PageIntelligence(url="https://b.example", place={"name": "Cafe B", "rating": "4/5"}),
        RuntimeError("unavailable"),
    ]))
    records = await service.search_places("tempat makan", "Depok")
    assert len(records) == 3
    assert records[0].address == "Jl. A Depok" and records[0].rating == "-"
    assert records[1].address == "Belum terverifikasi" and records[1].rating == "4/5"
    assert records[2].category == "Referensi web: Depok"
    assert all(len(record.all_sources) == 1 for record in records)
    assert await service.count_records() == 3


@pytest.mark.asyncio
async def test_blocked_search_reports_error_without_saving(tmp_path, monkeypatch):
    service = ScraperService(tmp_path / "blocked.db")
    monkeypatch.setattr(service, "_bounded_search", AsyncMock(return_value=([], "anti-bot")))
    with pytest.raises(ScraperError, match="anti-bot"):
        await service.search_places("tempat makan", "Depok")
    assert await service.count_records() == 0
