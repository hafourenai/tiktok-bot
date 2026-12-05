"""User queries must not inherit a location from deployment defaults."""
from unittest.mock import AsyncMock, patch

import pytest

from test_scraper import _make_scraper_context
from src.scraper.handlers import handle_scraper_prompt, riset_command, scrape_command
from src.scraper.models import PageIntelligence, ScrapeRecord, SearchResult
from src.scraper.service import ScraperService


@pytest.mark.asyncio
@pytest.mark.parametrize("query", [
    "kuliner di margonda depok", "kuliner margonda depok", "coffee shop di Tokyo",
    "restoran keluarga", "kuliner Depok | murah", "makanan\nDepok",
])
@pytest.mark.parametrize("interactive", [False, True])
async def test_scrape_preserves_entire_query_and_never_injects_default_city(tmp_path, query, interactive):
    update, context, service, _status = _make_scraper_context(tmp_path)
    record = ScrapeRecord(
        created_at="2026-12-05 12:00:00", target_name="Sumber", category="Referensi web",
        source_title="Sumber", source_url="https://example.com",
        address="Belum terverifikasi", opening_hours="Belum terverifikasi",
        price_range="Belum terverifikasi", rating="-", highlights="Referensi web",
    )
    service.search_places = AsyncMock(return_value=[record])
    update.effective_message.text = query if interactive else f"/scrape {query}"
    if interactive:
        import time
        context.user_data["scraper_prompt"] = {"mode": "direct", "started": time.time()}
        assert await handle_scraper_prompt(update, context)
    else:
        await scrape_command(update, context)
    service.search_places.assert_awaited_once_with(query, "")
    replies = " ".join(call.args[0] for call in update.effective_message.reply_text.call_args_list)
    assert "Bandung" not in replies
    assert "Hasil pencarian" in replies
    assert query in replies


@pytest.mark.asyncio
@pytest.mark.parametrize("query,city,target", [
    ("kuliner di margonda depok", "", "kuliner di margonda depok"),
    ("Tokyo | coffee shop", "Tokyo", "coffee shop"),
    ("kota: Depok\nkuliner", "Depok", "kuliner"),
])
async def test_riset_only_uses_explicit_location(tmp_path, query, city, target):
    update, context, service, _status = _make_scraper_context(tmp_path)
    service.research_target = AsyncMock(side_effect=ValueError("test failure"))
    update.effective_message.text = f"/riset {query}"
    await riset_command(update, context)
    service.research_target.assert_awaited_once_with(target, city_context=city)
    assert all("Bandung" not in call.args[0] for call in update.effective_message.reply_text.call_args_list)


@pytest.mark.asyncio
async def test_place_service_query_and_category_have_no_implicit_city(tmp_path):
    service = ScraperService(tmp_path / "scraper.db", default_city="Bandung")
    query = "kuliner di margonda depok"
    source = SearchResult(title="Kuliner Depok", url="https://example.com", snippet="Kuliner")
    with patch.object(service, "_bounded_search", AsyncMock(return_value=([source], None))) as search, \
            patch.object(service, "_bounded_extract", AsyncMock(return_value=PageIntelligence(url=source.url))):
        records = await service.search_places(query)
    assert search.await_args.args[0] == query
    assert records[0].category == "Referensi web"


@pytest.mark.asyncio
async def test_research_service_does_not_append_configured_default_city(tmp_path):
    service = ScraperService(tmp_path / "scraper.db", default_city="Bandung")
    with patch.object(service, "_bounded_search", AsyncMock(return_value=([], "Tidak ada hasil"))) as search:
        from src.scraper.security import ScraperError
        with pytest.raises(ScraperError):
            await service.research_target("kuliner di margonda depok")
    assert all("Bandung" not in call.args[0] for call in search.await_args_list)
