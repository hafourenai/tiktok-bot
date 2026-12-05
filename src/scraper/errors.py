"""User-facing scraper errors shared by network and validation code."""


class ScraperError(Exception):
    """Base user-facing error for scraper operations."""


class TorProxyError(ScraperError):
    """Tor is unavailable or unable to complete a proxy operation."""
