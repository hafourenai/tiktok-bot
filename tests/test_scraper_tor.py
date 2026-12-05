"""Offline integration coverage for Tor DNS and HTTP SOCKS routing."""
import asyncio
import ipaddress
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from src.scraper.errors import TorProxyError
from src.scraper.models import SearchResult
from src.scraper.network import ScraperNetwork, validate_tor_proxy_url
from src.scraper.security import UnsafeURLError, safe_http_get
from src.scraper.service import ScraperService


@asynccontextmanager
async def socks_server(address="93.184.216.34", redirect=None, status=0):
    requests = []
    tasks = set()

    async def handle(reader, writer):
        task = asyncio.current_task()
        tasks.add(task)
        try:
            version, count = await reader.readexactly(2)
            assert version == 5
            await reader.readexactly(count)
            writer.write(b"\x05\x00")
            await writer.drain()
            version, command, reserved, kind = await reader.readexactly(4)
            assert (version, reserved, kind) == (5, 0, 3)
            length = (await reader.readexactly(1))[0]
            hostname = (await reader.readexactly(length)).decode()
            port = int.from_bytes(await reader.readexactly(2), "big")
            requests.append((command, hostname, port))
            ip = ipaddress.ip_address(address)
            writer.write(bytes([5, status, 0, 1 if ip.version == 4 else 4]) + ip.packed + b"\x00\x00")
            await writer.drain()
            if command == 1 and status == 0:
                await reader.readuntil(b"\r\n\r\n")
                if redirect:
                    writer.write(f"HTTP/1.1 302 Found\r\nLocation: {redirect}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
                else:
                    writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
                await writer.drain()
        except asyncio.IncompleteReadError:
            pass  # Availability probes connect and immediately close.
        finally:
            writer.close()
            await writer.wait_closed()
            tasks.discard(task)

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield ScraperNetwork(True, f"socks5h://127.0.0.1:{port}"), requests
    finally:
        server.close()
        await server.wait_closed()
        if tasks:
            await asyncio.gather(*tasks)


@pytest.mark.asyncio
async def test_remote_dns_and_http_connect_use_socks_without_local_dns():
    async with socks_server() as (network, requests):
        with patch("socket.getaddrinfo", side_effect=AssertionError("Local DNS leaked")):
            final_url, text, status = await safe_http_get("http://blocked.example/page", network=network)
    assert (final_url, text, status) == ("http://blocked.example/page", "ok", 200)
    assert requests == [(0xF0, "blocked.example", 0), (1, "blocked.example", 80)]


@pytest.mark.asyncio
@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.1", "::1", "::ffff:192.168.1.1"])
async def test_tor_dns_non_public_results_rejected(address):
    async with socks_server(address) as (network, requests):
        with pytest.raises(UnsafeURLError, match="non-publik"):
            await safe_http_get("http://blocked.example/", network=network)
    assert len(requests) == 1
    assert requests[0][0] == 0xF0


@pytest.mark.asyncio
async def test_tor_redirect_to_internal_address_rejected():
    async with socks_server(redirect="http://127.0.0.1/admin") as (network, requests):
        with pytest.raises(UnsafeURLError):
            await safe_http_get("http://blocked.example/", network=network)
    assert len(requests) == 2


@pytest.mark.asyncio
async def test_tor_resolve_failure_has_distinct_message():
    async with socks_server(status=4) as (network, _requests):
        with pytest.raises(TorProxyError, match="Bootstrapped"):
            await network.resolve("blocked.example")


@pytest.mark.asyncio
@pytest.mark.parametrize("method,args", [
    ("research_target", ("Cafe",)),
    ("search_places", ("Cafe", "Bandung")),
    ("scrape_direct_url", ("https://blocked.example",)),
])
async def test_unavailable_tor_reaches_service_without_direct_fallback(tmp_path, method, args):
    service = ScraperService(tmp_path / "scraper.db", use_tor_proxy=True)
    with patch("src.scraper.network.asyncio.open_connection", AsyncMock(side_effect=ConnectionRefusedError)), \
            patch("src.scraper.security.resolve_host_ips", side_effect=AssertionError("DNS fallback")), \
            patch.object(service.network, "create_client", side_effect=AssertionError("HTTP fallback")):
        with pytest.raises(TorProxyError, match="tor &"):
            await getattr(service, method)(*args)


@pytest.mark.asyncio
@pytest.mark.parametrize("method,args", [
    ("research_target", ("Cafe",)), ("search_places", ("Cafe", "Bandung")),
])
async def test_proxy_failure_during_extraction_is_not_hidden(tmp_path, method, args):
    service = ScraperService(tmp_path / "scraper.db")
    results = [SearchResult(title="Cafe", url="https://example.com", snippet="Cafe")]
    with patch.object(service, "_bounded_search", AsyncMock(return_value=(results, None))), \
            patch.object(service, "_bounded_extract", AsyncMock(side_effect=TorProxyError("tor &"))):
        with pytest.raises(TorProxyError, match="tor &"):
            await getattr(service, method)(*args)
    assert await service.count_records() == 0


@pytest.mark.asyncio
async def test_proxy_disappears_after_dns():
    network = ScraperNetwork(True)

    def fail(request):
        raise httpx.ConnectError("connection refused", request=request)

    with patch.object(network, "resolve", AsyncMock(return_value=["93.184.216.34"])), \
            patch("src.scraper.network.asyncio.open_connection", AsyncMock(side_effect=ConnectionRefusedError)):
        async with httpx.AsyncClient(transport=httpx.MockTransport(fail)) as client:
            with pytest.raises(TorProxyError, match="tor &"):
                await safe_http_get("https://example.com", client=client, network=network)


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:9050", "socks5://127.0.0.1:9050", "socks5h://example.com:9050",
    "socks5h://127.0.0.1", "socks5h://127.0.0.1:99999", "socks5h://user:pass@127.0.0.1:9050",
])
def test_invalid_proxy_configuration(url):
    with pytest.raises(ValueError, match="TOR_PROXY_URL"):
        validate_tor_proxy_url(url)
