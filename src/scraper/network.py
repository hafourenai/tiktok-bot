"""Explicit HTTP routing and remote DNS through Tor's SOCKS RESOLVE extension."""
import asyncio
import ipaddress
from contextlib import suppress
from urllib.parse import urlparse

import httpx

from src.scraper.errors import TorProxyError

DEFAULT_TOR_PROXY_URL = "socks5h://127.0.0.1:9050"


def validate_tor_proxy_url(url: str) -> tuple[str, int]:
    try:
        parsed = urlparse(url)
        host, port = parsed.hostname, parsed.port
        if (parsed.scheme != "socks5h" or not host or not port
                or parsed.username is not None or parsed.password is not None
                or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
            raise ValueError
        # A literal local endpoint avoids local DNS even for the proxy itself.
        if not ipaddress.ip_address(host).is_loopback:
            raise ValueError
    except ValueError as exc:
        raise ValueError("TOR_PROXY_URL harus socks5h://127.0.0.1:9050 atau IP loopback dengan port valid") from exc
    return host, port


class ScraperNetwork:
    def __init__(self, use_tor_proxy: bool = False, tor_proxy_url: str = DEFAULT_TOR_PROXY_URL):
        self.proxy_url = tor_proxy_url if use_tor_proxy else None
        self.endpoint = validate_tor_proxy_url(tor_proxy_url) if use_tor_proxy else None

    def create_client(self, timeout: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            proxy=self.proxy_url, timeout=httpx.Timeout(timeout),
            follow_redirects=False, trust_env=False,
        )

    async def _open_proxy(self):
        host, port = self.endpoint
        try:
            return await asyncio.wait_for(asyncio.open_connection(host, port), timeout=3)
        except (OSError, asyncio.TimeoutError) as exc:
            raise TorProxyError(
                f"Proxy Tor tidak dapat dihubungi di {host}:{port}. "
                'Jalankan `tor &` di terminal, tunggu hingga "Bootstrapped 100%", lalu coba lagi.'
            ) from exc

    async def check_available(self) -> None:
        if self.endpoint:
            _reader, writer = await self._open_proxy()
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()

    async def resolve(self, hostname: str, timeout: float = 30) -> list[str]:
        """Resolve at Tor's exit; never consult the operating system resolver."""
        encoded = hostname.encode("idna")
        if not 0 < len(encoded) <= 255:
            raise TorProxyError("Hostname terlalu panjang untuk resolver Tor")
        reader, writer = await self._open_proxy()

        async def exchange():
            writer.write(b"\x05\x01\x00")
            await writer.drain()
            if await reader.readexactly(2) != b"\x05\x00":
                raise TorProxyError("Proxy Tor menolak negosiasi SOCKS5 tanpa autentikasi")
            # Tor extension 0xF0: RESOLVE, domain address type, unused port.
            writer.write(b"\x05\xf0\x00\x03" + bytes([len(encoded)]) + encoded + b"\x00\x00")
            await writer.drain()
            version, status, reserved, address_type = await reader.readexactly(4)
            if version != 5 or reserved != 0 or status != 0:
                raise TorProxyError(
                    "Tor gagal me-resolve hostname. Pastikan Tor sudah Bootstrapped 100% lalu coba lagi."
                )
            size = {1: 4, 4: 16}.get(address_type)
            if size is None:
                raise TorProxyError("Respons DNS Tor tidak valid")
            address = str(ipaddress.ip_address(await reader.readexactly(size)))
            await reader.readexactly(2)
            return [address]

        try:
            return await asyncio.wait_for(exchange(), timeout=timeout)
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError) as exc:
            raise TorProxyError("Resolusi DNS melalui Tor gagal atau timeout. Periksa layanan Tor lalu coba lagi.") from exc
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()
