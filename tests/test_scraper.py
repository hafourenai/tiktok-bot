"""Unit and integration tests for Web Scraper & Place Research Skill (100% offline)."""
import csv
import io
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("ALLOWED_TELEGRAM_USER_ID", "123")
sys.path.insert(0, str(Path(__file__).parents[1]))

import bot
from src.scraper.extractor import extract_page_intelligence, extract_page_intelligence_from_html, parse_patterns_from_text
from src.scraper.handlers import (
    cancel_scraper_prompt,
    extract_command_body,
    format_scrape_record,
    handle_scraper_prompt,
    is_web_url,
    parse_place_query,
    parse_research_input,
    riset_command,
    scrape_clear_command,
    scrape_command,
    scrape_export_command,
    scrape_history_command,
    scraper_callback,
    split_message,
)
from src.scraper.models import ScrapeRecord
from src.scraper.search import clean_ddg_url, is_ddg_challenge, parse_ddg_results, search_duckduckgo
from src.scraper.security import FetchError, ScraperError, UnsafeURLError, is_safe_public_url, safe_http_get
from src.scraper.service import ScraperService
from src.scraper.storage import ScraperStorage


# ---------------------------------------------------------------------------
# Security tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "file:///etc/passwd",
        "ftp://example.com/file.txt",
        "javascript:alert(1)",
        "http://127.0.0.1:8080/health",
        "http://localhost:8080/v1/chat/completions",
        "http://10.0.0.1/admin",
        "http://172.16.0.1/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]:8080/",
        "https://user:pass@93.184.216.34/",
        "http://printer.local/",
    ],
)
async def test_unsafe_urls_are_rejected(bad_url):
    is_safe, _reason = await is_safe_public_url(bad_url)
    assert is_safe is False


@pytest.mark.asyncio
async def test_dns_resolving_to_private_ip_is_rejected():
    with patch("src.scraper.security.resolve_host_ips", AsyncMock(return_value=["127.0.0.1"])):
        is_safe, reason = await is_safe_public_url("https://rebind.example.com/")
    assert is_safe is False
    assert "non-publik" in reason


@pytest.mark.asyncio
async def test_public_url_redirecting_to_loopback_is_blocked():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "public.example":
            return httpx.Response(302, headers={"Location": "http://127.0.0.1:8080/v1/models"})
        return httpx.Response(200, text="should never reach")

    with patch("src.scraper.security.resolve_host_ips", AsyncMock(return_value=["93.184.216.34"])):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(UnsafeURLError):
                await safe_http_get("https://public.example/page", client=client)


@pytest.mark.asyncio
async def test_safe_http_get_rejects_binary_and_oversized_pages():
    def binary_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Type": "application/pdf"}, content=b"%PDF-1.7")

    def large_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Type": "text/html"}, text="A" * 2048)

    with patch("src.scraper.security.resolve_host_ips", AsyncMock(return_value=["93.184.216.34"])):
        async with httpx.AsyncClient(transport=httpx.MockTransport(binary_handler)) as client:
            with pytest.raises(FetchError, match="bukan halaman teks"):
                await safe_http_get("https://public.example/doc.pdf", client=client)

        async with httpx.AsyncClient(transport=httpx.MockTransport(large_handler)) as client:
            with pytest.raises(FetchError, match="melebihi batas"):
                await safe_http_get("https://public.example/huge", max_bytes=512, client=client)


# ---------------------------------------------------------------------------
# Search & Extractor tests
# ---------------------------------------------------------------------------


def test_clean_ddg_url_extracts_uddg_and_protocol():
    raw = "//duckduckgo.com/l/?uddg=https%3A%2F%2Fbmbcanteen.com%2Fmenu&rut=abc"
    assert clean_ddg_url(raw) == "https://bmbcanteen.com/menu"
    assert clean_ddg_url("//example.com/a") == "https://example.com/a"


def test_parse_ddg_results_skips_ads_and_extracts_snippets():
    sample_html = """
    <html><body>
      <div class="result result--ad">
        <h2 class="result__title"><a class="result__a" href="https://duckduckgo.com/y.js?ad=1">Sponsored Ad</a></h2>
        <a class="result__snippet">Buy now</a>
      </div>
      <div class="result results_links">
        <h2 class="result__title"><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fbmbcanteen.com%2F">BMB <b>Canteen</b> Bandung</a></h2>
        <a class="result__snippet">Alamat Jl. Suryani No. 12 Bandung, buka 08.00 - 22.00 WIB, mulai Rp 25.000.</a>
      </div>
    </body></html>
    """
    results = parse_ddg_results(sample_html, max_results=5)
    assert len(results) == 1
    assert results[0].title == "BMB Canteen Bandung"
    assert results[0].url == "https://bmbcanteen.com/"
    assert "Rp 25.000" in results[0].snippet


@pytest.mark.asyncio
async def test_search_duckduckgo_detects_challenge():
    def challenge_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(202, text="<form id='challenge-form'>Unfortunately, bots use DuckDuckGo</form>")

    assert is_ddg_challenge("<div class='anomaly-modal'></div>", 200) is True
    with patch("src.scraper.security.resolve_host_ips", AsyncMock(return_value=["52.142.124.215"])):
        async with httpx.AsyncClient(transport=httpx.MockTransport(challenge_handler)) as client:
            results, err = await search_duckduckgo("BMB Canteen", client=client)
    assert results == []
    assert err is not None and "anti-bot" in err


def test_extract_page_intelligence_from_html_ignores_script_noise_and_parses_jsonld():
    sample_html = """
    <html>
      <head>
        <title>Kopi Contoh Bandung</title>
        <meta property="og:description" content="Kedai kopi santai di Bandung" />
        <script type="application/ld+json">
        {
          "@context": "https://schema.org",
          "@graph": [
            {
              "@type": "CafeOrCoffeeShop",
              "address": {
                "streetAddress": "Jl. Cipaganti No. 88",
                "addressLocality": "Bandung",
                "addressRegion": "Jawa Barat"
              },
              "openingHoursSpecification": [
                {"dayOfWeek": "https://schema.org/Monday", "opens": "07:00", "closes": "22:00"}
              ],
              "priceRange": "Rp 25.000 - Rp 55.000",
              "aggregateRating": {"ratingValue": "4.8", "reviewCount": "312"}
            }
          ]
        }
        </script>
        <style>.banner { content: "Rp 999.000"; }</style>
        <script>var hiddenPrice = "Rp 888.000";</script>
      </head>
      <body>
        <nav>Menu Rp 777.000</nav>
        <main>
          <h1>Kopi Contoh</h1>
          <p>Buka pukul 07.00 - 22.00 WIB. Es Kopi Susu Rp 28.000, Pastry Rp 35rb.</p>
          <p>Rating 4.8 di Jl. Cipaganti No. 88, Bandung.</p>
        </main>
        <footer>Copyright Rp 666.000</footer>
      </body>
    </html>
    """
    info = extract_page_intelligence_from_html("https://kopicontoh.example/", sample_html)
    assert info.title == "Kopi Contoh Bandung"
    assert info.description == "Kedai kopi santai di Bandung"
    assert info.json_ld["address"] == "Jl. Cipaganti No. 88, Bandung, Jawa Barat"
    assert "Monday 07:00-22:00" in info.json_ld["hours"]
    assert info.json_ld["price_range"] == "Rp 25.000 - Rp 55.000"
    assert info.json_ld["rating"] == "4.8/5 (312 ulasan)"
    # Script/style/nav/footer text must not leak into extracted prices
    assert "Rp 28.000" in info.prices
    assert "Rp 35rb" in info.prices
    assert all(noise not in info.prices for noise in ("Rp 999.000", "Rp 888.000", "Rp 777.000", "Rp 666.000"))


def test_parse_patterns_from_text_handles_indonesian_entities():
    text = "Lokasi di Jalan Riau No. 45, Bandung. Jam 09.00 - 21.30 WIB, harga IDR 45.000 atau Rp 30k, rating 4.7/5."
    patterns = parse_patterns_from_text(text)
    assert any("Jalan Riau No. 45" in a for a in patterns["addresses"])
    assert any("09.00 - 21.30 WIB" in h for h in patterns["hours"])
    assert "IDR 45.000" in patterns["prices"]
    assert "Rp 30k" in patterns["prices"]
    assert any("4.7/5" in r for r in patterns["ratings"])


# ---------------------------------------------------------------------------
# Storage & Export tests
# ---------------------------------------------------------------------------


def test_storage_crud_and_exports(tmp_path):
    db_path = tmp_path / "scraper.db"
    storage = ScraperStorage(db_path)

    rec = ScrapeRecord(
        created_at="2026-12-02 10:00:00",
        target_name="Masagi Koffee",
        category="Bandung",
        address="Jl. Gunung Kareumbi No. 1-B",
        opening_hours="07.00 - 21.00 WIB",
        price_range="Rp 25.000 - Rp 50.000",
        rating="4.7/5",
        highlights="Kopi dan taman asri di Ciumbuleuit.",
        source_title="Masagi Koffee Official",
        source_url="https://masagi.example/",
        all_sources=[{"title": "Masagi Koffee Official", "url": "https://masagi.example/", "snippet": "..."}],
    )
    row_id = storage.save_record(rec)
    assert row_id > 0
    assert storage.count_records() == 1

    fetched = storage.get_records(limit=10)
    assert len(fetched) == 1
    assert fetched[0].target_name == "Masagi Koffee"
    assert fetched[0].all_sources[0]["url"] == "https://masagi.example/"

    csv_bytes = storage.export_csv_bytes()
    assert csv_bytes.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Excel
    rows = list(csv.reader(io.StringIO(csv_bytes.decode("utf-8-sig"))))
    assert rows[0][2] == "Nama Target"
    assert rows[1][2] == "Masagi Koffee"

    json_data = json.loads(storage.export_json_bytes().decode("utf-8"))
    assert len(json_data) == 1
    assert json_data[0]["source_url"] == "https://masagi.example/"

    deleted = storage.clear_records()
    assert deleted == 1
    assert storage.count_records() == 0

    with sqlite3.connect(db_path) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert "scrape_records" in tables


# ---------------------------------------------------------------------------
# Service orchestration tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_service_research_target_consolidates_and_tolerates_partial_page_failure(tmp_path):
    service = ScraperService(db_path=tmp_path / "scraper.db", default_city="Bandung")

    ddg_html = """
    <html><body>
      <div class="result">
        <h2 class="result__title"><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fgood.example%2F">Good Place</a></h2>
        <a class="result__snippet">Menu lezat mulai Rp 20.000 di Bandung.</a>
      </div>
      <div class="result">
        <h2 class="result__title"><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fbroken.example%2F">Broken Place</a></h2>
        <a class="result__snippet">Ulasan lainnya.</a>
      </div>
    </body></html>
    """
    good_page_html = """
    <html><head><title>Good Place</title>
    <script type="application/ld+json">
    {"address": "Jl. Braga No. 10, Bandung", "openingHours": "09:00-22:00", "priceRange": "Rp 20.000 - Rp 45.000", "aggregateRating": {"ratingValue": "4.9"}}
    </script></head><body><p>Mantap</p></body></html>
    """

    def transport_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "html.duckduckgo.com":
            return httpx.Response(200, text=ddg_html)
        if request.url.host == "good.example":
            return httpx.Response(200, text=good_page_html)
        if request.url.host == "broken.example":
            return httpx.Response(500, text="Server Error")
        return httpx.Response(404, text="Not Found")

    orig_async_client = httpx.AsyncClient
    with patch("src.scraper.security.resolve_host_ips", AsyncMock(return_value=["93.184.216.34"])), \
         patch("src.scraper.service.httpx.AsyncClient", lambda **kw: orig_async_client(transport=httpx.MockTransport(transport_handler), **kw)):
        record = await service.research_target("Braga Cafe", city_context="Bandung")

    assert record.id is not None
    assert record.target_name == "Braga Cafe"
    assert record.category == "Bandung"
    assert record.address == "Jl. Braga No. 10, Bandung"
    assert record.opening_hours == "09:00-22:00"
    assert "Rp 20.000" in record.price_range
    assert record.rating == "4.9/5"
    assert record.source_url == "https://good.example/"
    assert await service.count_records() == 1


@pytest.mark.asyncio
async def test_service_scrape_direct_url_rejects_unsafe_and_saves_valid(tmp_path):
    service = ScraperService(db_path=tmp_path / "scraper.db")

    with pytest.raises(ScraperError):
        await service.scrape_direct_url("http://127.0.0.1:8080/")

    page_html = "<html><head><title>Direct Cafe</title><meta name='description' content='Kopi enak'></head><body><p>Buka 08.00 - 20.00 WIB, Rp 30.000</p></body></html>"

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=page_html)

    orig_async_client = httpx.AsyncClient
    with patch("src.scraper.security.resolve_host_ips", AsyncMock(return_value=["93.184.216.34"])), \
         patch("src.scraper.service.httpx.AsyncClient", lambda **kw: orig_async_client(transport=httpx.MockTransport(handler), **kw)):
        rec = await service.scrape_direct_url("https://direct.example/cafe")

    assert rec.category == "Direct URL"
    assert rec.target_name == "Direct Cafe"
    assert "08.00 - 20.00 WIB" in rec.opening_hours
    assert "Rp 30.000" in rec.price_range


# ---------------------------------------------------------------------------
# Telegram Handlers & Bot Integration tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("command,handler", [
    ("/riset Bandung | Cafe", riset_command),
    ("/scrape https://example.com", scrape_command),
    ("/scrape tempat makan sekitaran Depok", scrape_command),
])
async def test_handlers_show_tor_unavailable_message(tmp_path, command, handler):
    from src.scraper.network import ScraperNetwork

    update, context, service, status = _make_scraper_context(tmp_path)
    service.network = ScraperNetwork(True)
    update.effective_message.text = command
    with patch("src.scraper.network.asyncio.open_connection", AsyncMock(side_effect=ConnectionRefusedError)):
        await handler(update, context)
    calls = update.effective_message.reply_text.call_args_list + status.edit_text.call_args_list
    replies = " ".join(str(call.args[0]) for call in calls)
    assert "tor &amp;" in replies or "tor &" in replies
    assert "9050" in replies
    assert not context.application.bot_data["scraper_active_chats"]


def test_parse_place_query_and_url_detection():
    assert parse_place_query("tempat makan sekitaran Depok", "Bandung") == ("tempat makan", "Depok")
    assert parse_place_query("coffee shop di Beji, Depok", "Bandung") == ("coffee shop", "Beji, Depok")
    assert parse_place_query("restoran keluarga", "Depok") == ("restoran keluarga", "Depok")
    assert is_web_url("https://example.com/") is True
    assert is_web_url("tempat makan sekitaran Depok") is False


def test_parse_research_input_formats():
    assert parse_research_input("kuliner di margonda depok") == ("", ["kuliner di margonda depok"])
    assert parse_research_input("BMB Canteen", "Bandung") == ("Bandung", ["BMB Canteen"])
    assert parse_research_input("Jakarta | Kopi Tuku", "Bandung") == ("Jakarta", ["Kopi Tuku"])
    assert parse_research_input("kota: Yogyakarta\nGudeg Yu Djum\nTempo Gelato\ngudeg yu djum", "Bandung") == (
        "Yogyakarta",
        ["Gudeg Yu Djum", "Tempo Gelato"],
    )
    assert extract_command_body("/riset@mybot Jakarta | Kopi Tuku\nBakmi GM", "riset") == "Jakarta | Kopi Tuku\nBakmi GM"


def test_format_scrape_record_escapes_html_and_split_message():
    rec = ScrapeRecord(
        id=1,
        created_at="2026-12-02 10:00:00",
        target_name="Cafe <XSS>",
        category="Bandung",
        address="Jl. <Test> No. 1",
        opening_hours="08:00-22:00",
        price_range="Rp 25.000",
        rating="4.8/5",
        highlights="Promo <script>alert(1)</script>",
        source_title="Site <B>",
        source_url="https://example.com/?a=1&b=2",
    )
    formatted = format_scrape_record(rec, index=1)
    assert "&lt;XSS&gt;" in formatted
    assert "<script>" not in formatted
    assert 'href="https://example.com/?a=1&amp;b=2"' in formatted
    assert "google.com/maps/search" in formatted

    chunks = split_message("A" * 5000)
    assert len(chunks) == 2
    assert all(len(c) <= 4096 for c in chunks)


def _make_scraper_context(tmp_path):
    service = ScraperService(db_path=tmp_path / "scraper.db", default_city="Bandung")
    status = SimpleNamespace(edit_text=AsyncMock(), delete=AsyncMock())
    message = SimpleNamespace(
        text="",
        reply_text=AsyncMock(return_value=status),
        reply_document=AsyncMock(),
    )
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=123),
        effective_chat=SimpleNamespace(id=123, type="private"),
        effective_message=message,
        message=message,
        callback_query=None,
    )
    context = SimpleNamespace(
        args=[],
        user_data={},
        bot=SimpleNamespace(set_my_commands=AsyncMock()),
        application=SimpleNamespace(
            bot_data={
                "scraper_service": service,
                "scraper_total_timeout": 30,
                "scraper_max_batch_targets": 5,
                "scraper_default_city": "Bandung",
                "scraper_active_chats": set(),
            }
        ),
    )
    return update, context, service, status


@pytest.mark.asyncio
async def test_riset_and_scrape_handlers_and_export_clear_flow(tmp_path):
    update, context, service, status = _make_scraper_context(tmp_path)

    sample_rec = ScrapeRecord(
        id=1,
        created_at="2026-12-02 10:00:00",
        target_name="Masagi Koffee",
        category="Bandung",
        address="Jl. Gunung Kareumbi",
        opening_hours="07.00-21.00",
        price_range="Rp 30.000",
        rating="4.7/5",
        highlights="Enak",
        source_title="Masagi",
        source_url="https://masagi.example/",
    )

    async def fake_research(target, city_context=None):
        rec = ScrapeRecord(**{**sample_rec.to_dict(), "target_name": target, "category": city_context or "Bandung"})
        service.storage.save_record(rec)
        return rec

    async def fake_direct(url):
        return await fake_research(url, "Direct URL")

    service.research_target = AsyncMock(side_effect=fake_research)
    service.scrape_direct_url = AsyncMock(side_effect=fake_direct)

    async def fake_places(target, city):
        return [await fake_research(target, city)]

    service.search_places = AsyncMock(side_effect=fake_places)

    # Batch /riset command
    update.effective_message.text = "/riset Jakarta | Kopi Tuku\nBakmi GM"
    await riset_command(update, context)
    assert service.research_target.await_count == 2
    assert await service.count_records() == 2
    status.delete.assert_awaited_once()

    # /scrape command
    update.effective_message.text = "/scrape https://direct.example/"
    await scrape_command(update, context)
    service.scrape_direct_url.assert_awaited_once_with("https://direct.example/")
    assert await service.count_records() == 3

    # /scrape also accepts a free-form place query and keeps it out of the direct URL path.
    update.effective_message.text = "/scrape tempat makan sekitaran Depok"
    await scrape_command(update, context)
    service.search_places.assert_awaited_once_with("tempat makan sekitaran Depok", "")
    assert service.scrape_direct_url.await_count == 1

    # /scrape_history
    context.args = ["2"]
    await scrape_history_command(update, context)
    assert "Riwayat Scraping (2 terbaru dari total 4)" in update.effective_message.reply_text.call_args.args[0]

    # /scrape_export csv & json
    context.args = ["csv"]
    await scrape_export_command(update, context)
    assert update.effective_message.reply_document.call_args.kwargs["filename"] == "hasil_scrape.csv"
    context.args = ["json"]
    await scrape_export_command(update, context)
    assert update.effective_message.reply_document.call_args.kwargs["filename"] == "hasil_scrape.json"

    # /scrape_clear -> confirm callback
    context.args = []
    await scrape_clear_command(update, context)
    markup = update.effective_message.reply_text.call_args.kwargs["reply_markup"]
    assert markup.inline_keyboard[0][0].callback_data == "scraper:confirm_clear"

    cq = SimpleNamespace(
        data="scraper:confirm_clear",
        answer=AsyncMock(),
        edit_message_text=AsyncMock(),
        message=update.effective_message,
    )
    update.callback_query = cq
    await scraper_callback(update, context)
    assert await service.count_records() == 0
    assert "4 data riwayat" in cq.edit_message_text.call_args.args[0]


@pytest.mark.asyncio
async def test_interactive_scraper_prompt_and_cancel_in_bot(tmp_path):
    update, context, service, _ = _make_scraper_context(tmp_path)

    # /riset without arguments opens interactive prompt
    update.effective_message.text = "/riset"
    await riset_command(update, context)
    assert context.user_data["scraper_prompt"]["mode"] == "research"

    # /batal cancels scraper prompt without disturbing weather tests
    await bot.cancel_command(update, context)
    assert "scraper_prompt" not in context.user_data
    assert "dibatalkan" in update.effective_message.reply_text.call_args.args[0]

    # Expired prompt is handled cleanly
    context.user_data["scraper_prompt"] = {"mode": "direct", "started": time.time() - 400}
    update.effective_message.text = "https://example.com"
    assert await handle_scraper_prompt(update, context) is True
    assert "kedaluwarsa" in update.effective_message.reply_text.call_args.args[0]
    assert "scraper_prompt" not in context.user_data

    # Active prompt routes through bot.handle_message before media URL check
    service.scrape_direct_url = AsyncMock(
        return_value=ScrapeRecord(
            id=1,
            created_at="2026-12-02 10:00:00",
            target_name="Contoh",
            category="Direct URL",
            address="-",
            opening_hours="-",
            price_range="-",
            rating="-",
            highlights="Ok",
            source_title="Contoh",
            source_url="https://example.com/",
        )
    )
    update.effective_message.text = "/scrape"
    await scrape_command(update, context)
    assert context.user_data["scraper_prompt"]["mode"] == "direct"

    update.effective_message.text = "https://example.com/"
    await bot.handle_message(update, context)
    service.scrape_direct_url.assert_awaited_once_with("https://example.com/")
    assert "scraper_prompt" not in context.user_data



@pytest.mark.asyncio
async def test_bot_denies_non_owner_for_scraper_commands_and_callbacks(tmp_path):
    update, context, service, _ = _make_scraper_context(tmp_path)
    update.effective_user.id = 999  # Not ALLOWED_USER_ID (123)

    await bot.cancel_command(update, context)
    assert "Akses ditolak" in update.effective_message.reply_text.call_args.args[0]

    assert bot.is_allowed(update) is False
    assert await service.count_records() == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("use_tor", [False, True])
async def test_bot_post_init_initializes_scraper_service(tmp_path, monkeypatch, use_tor):
    monkeypatch.setattr(bot, "SCRAPER_DB_PATH", tmp_path / "bot_scraper.db")
    monkeypatch.setattr(bot, "DISCORD_BOT_TOKEN", "")
    monkeypatch.setattr(bot, "HAS_NEWS", False)
    monkeypatch.setattr(bot, "USE_TOR_PROXY", use_tor)
    monkeypatch.setattr(bot, "TOR_PROXY_URL", "socks5h://127.0.0.1:19050")

    fake_app = SimpleNamespace(
        bot=SimpleNamespace(delete_my_commands=AsyncMock(), set_my_commands=AsyncMock()),
        bot_data={},
        create_task=lambda coro, name=None: None,
    )
    await bot.post_init(fake_app)
    assert "scraper_service" in fake_app.bot_data
    assert isinstance(fake_app.bot_data["scraper_service"], ScraperService)
    assert fake_app.bot_data["scraper_service"].network.proxy_url == (
        "socks5h://127.0.0.1:19050" if use_tor else None
    )
    assert (tmp_path / "bot_scraper.db").exists()


@pytest.mark.asyncio
async def test_cancel_clears_scraper_prompt_and_active_chat_guard(tmp_path):
    update, context, service, _ = _make_scraper_context(tmp_path)
    context.user_data["scraper_prompt"] = {"mode": "research", "started": time.time()}
    await bot.cancel_command(update, context)
    assert "scraper_prompt" not in context.user_data

    # Active chat lock prevents concurrent scraping for the same chat
    context.application.bot_data["scraper_active_chats"].add(123)
    service.research_target = AsyncMock()
    update.effective_message.text = "/riset BMB Canteen"
    await riset_command(update, context)
    service.research_target.assert_not_awaited()
    assert "masih diproses" in update.effective_message.reply_text.call_args.args[0]
