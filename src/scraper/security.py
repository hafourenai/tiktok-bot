"""Security validation and bounded HTTP fetching for Web Scraper Skill."""
import asyncio
import ipaddress
import logging
import socket
import time
from typing import Optional
from urllib.parse import urljoin, urlparse

import httpx

from src.scraper.errors import ScraperError, TorProxyError
from src.scraper.network import ScraperNetwork

logger = logging.getLogger(__name__)

USER_AGENTS = [
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
]

DEFAULT_ALLOWED_CONTENT_TYPES = (
    "text/",
    "application/xhtml+xml",
    "application/xml",
    "application/json",
    "application/ld+json",
)
DEFAULT_MAX_REDIRECTS = 5
DEFAULT_MAX_PAGE_BYTES = 2 * 1024 * 1024  # 2 MB


class UnsafeURLError(ScraperError):
    """Raised when a URL fails SSRF or scheme security checks."""


class FetchError(ScraperError):
    """Raised when an HTTP fetch fails or exceeds safety limits."""


def is_public_ip_address(ip_str: str) -> bool:
    """Return True only when the IP address is globally routable and non-internal."""
    try:
        clean_ip = ip_str.split("%", 1)[0]
        addr = ipaddress.ip_address(clean_ip)
    except ValueError:
        return False

    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped

    return (
        addr.is_global
        and not addr.is_private
        and not addr.is_loopback
        and not addr.is_link_local
        and not addr.is_multicast
        and not addr.is_reserved
        and not addr.is_unspecified
    )


async def resolve_host_ips(hostname: str) -> list[str]:
    """Resolve hostname to a deduplicated list of IP address strings."""
    loop = asyncio.get_running_loop()
    addr_info = await loop.getaddrinfo(
        hostname,
        None,
        family=socket.AF_UNSPEC,
        type=socket.SOCK_STREAM,
    )
    ips: list[str] = []
    for *_meta, sockaddr in addr_info:
        if sockaddr and sockaddr[0] not in ips:
            ips.append(sockaddr[0])
    return ips


async def is_safe_public_url(
    url: str, network: Optional[ScraperNetwork] = None, timeout: float = 12.0,
) -> tuple[bool, str]:
    """
    Validate that a URL is safe for outbound scraping:
    - Scheme must be http or https
    - Must have a hostname and no embedded credentials
    - Must not target localhost, internal hostnames, or non-public IPs
    """
    raw = (url or "").strip()
    if not raw:
        return False, "URL kosong"

    try:
        parsed = urlparse(raw)
    except Exception as exc:
        return False, f"URL tidak valid: {exc}"

    if parsed.scheme.lower() not in {"http", "https"}:
        return False, f"Skema URL tidak didukung ({parsed.scheme or 'kosong'}); gunakan http/https"

    if parsed.username is not None or parsed.password is not None:
        return False, "URL tidak boleh mengandung kredensial"

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        return False, "URL tidak memiliki hostname"

    if hostname == "localhost" or hostname.endswith((".localhost", ".local", ".internal")):
        return False, f"Hostname internal ditolak: {hostname}"

    # Literal IP address check
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        if not is_public_ip_address(hostname):
            return False, f"Alamat IP non-publik ditolak: {hostname}"
        return True, "IP publik terverifikasi"

    try:
        ips = (await network.resolve(hostname, timeout=timeout)
               if network and network.proxy_url else await resolve_host_ips(hostname))
    except (socket.gaierror, OSError, ValueError):
        return False, f"Hostname tidak dapat di-resolve: {hostname}"

    if not ips:
        return False, f"Hostname tidak memiliki alamat IP: {hostname}"

    for ip in ips:
        if not is_public_ip_address(ip):
            return False, f"Hostname {hostname} mengarah ke IP non-publik"

    return True, "Hostname publik terverifikasi"


def build_default_headers() -> dict[str, str]:
    """Build realistic browser headers for public web scraping."""
    ua = USER_AGENTS[int(time.time()) % len(USER_AGENTS)]
    return {
        "User-Agent": ua,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
    }


def _is_allowed_content_type(content_type: str, allowed_prefixes: tuple[str, ...]) -> bool:
    if not content_type:
        return True
    media_type = content_type.split(";", 1)[0].strip().lower()
    if not media_type:
        return True
    return any(media_type.startswith(prefix) for prefix in allowed_prefixes)


async def safe_http_get(
    url: str,
    timeout: float = 12.0,
    max_bytes: int = DEFAULT_MAX_PAGE_BYTES,
    max_redirects: int = DEFAULT_MAX_REDIRECTS,
    allowed_content_types: tuple[str, ...] = DEFAULT_ALLOWED_CONTENT_TYPES,
    client: Optional[httpx.AsyncClient] = None,
    network: Optional[ScraperNetwork] = None,
) -> tuple[str, str, int]:
    """
    Fetch a public URL safely with manual redirect validation and size limits.

    Returns: (final_url, decoded_text, status_code)
    """
    current_url = url.strip()
    owns_client = client is None
    network = network or ScraperNetwork()
    active_client = client or network.create_client(timeout)

    try:
        for _hop in range(max_redirects + 1):
            safe, reason = await is_safe_public_url(current_url, network=network, timeout=timeout)
            if not safe:
                raise UnsafeURLError(reason)

            headers = build_default_headers()
            try:
                async with active_client.stream(
                    "GET",
                    current_url,
                    headers=headers,
                    follow_redirects=False,
                ) as response:
                    status = response.status_code
                    if status in {301, 302, 303, 307, 308}:
                        location = response.headers.get("location", "").strip()
                        if not location:
                            raise FetchError(f"Redirect kosong (HTTP {status})")
                        current_url = urljoin(current_url, location)
                        continue

                    content_type = response.headers.get("content-type", "")
                    if not _is_allowed_content_type(content_type, allowed_content_types):
                        raise FetchError(f"Tipe konten bukan halaman teks ({content_type.split(';', 1)[0].strip()})")

                    content_length = response.headers.get("content-length")
                    if content_length and content_length.isdigit() and int(content_length) > max_bytes:
                        raise FetchError(f"Ukuran halaman melebihi batas ({max_bytes // 1024} KB)")

                    chunks = bytearray()
                    async for chunk in response.aiter_bytes():
                        chunks.extend(chunk)
                        if len(chunks) > max_bytes:
                            raise FetchError(f"Ukuran halaman melebihi batas ({max_bytes // 1024} KB)")

                    encoding = response.encoding or "utf-8"
                    text = bytes(chunks).decode(encoding, errors="replace")
                    return str(response.url or current_url), text, status
            except (UnsafeURLError, FetchError):
                raise
            except httpx.TimeoutException as exc:
                await network.check_available()
                raise FetchError("Koneksi timeout saat mengambil halaman") from exc
            except httpx.HTTPError as exc:
                await network.check_available()
                if network.proxy_url and isinstance(exc, (httpx.ProxyError, httpx.ConnectError)):
                    raise TorProxyError("Tor gagal menghubungkan ke situs tujuan. Periksa koneksi Tor lalu coba lagi.") from exc
                raise FetchError(f"Gagal mengakses URL ({type(exc).__name__})") from exc

        raise FetchError("Terlalu banyak redirect")
    finally:
        if owns_client:
            await active_client.aclose()
