"""Data models for Web Scraper & Place Research Skill."""
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class SearchResult:
    """Single search engine result."""

    title: str
    url: str
    snippet: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "title": self.title,
            "url": self.url,
            "snippet": self.snippet,
        }


@dataclass
class PageIntelligence:
    """Structured intelligence extracted deterministically from a web page."""

    url: str
    title: str = ""
    description: str = ""
    json_ld: dict[str, str] = field(default_factory=dict)
    prices: list[str] = field(default_factory=list)
    hours: list[str] = field(default_factory=list)
    addresses: list[str] = field(default_factory=list)
    ratings: list[str] = field(default_factory=list)
    error: Optional[str] = None
    place: dict[str, str] = field(default_factory=dict)


@dataclass
class ScrapeRecord:
    """Consolidated research or direct URL scrape record."""

    created_at: str
    target_name: str
    category: str
    address: str
    opening_hours: str
    price_range: str
    rating: str
    highlights: str
    source_title: str
    source_url: str
    id: Optional[int] = None
    all_sources: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "created_at": self.created_at,
            "target_name": self.target_name,
            "category": self.category,
            "address": self.address,
            "opening_hours": self.opening_hours,
            "price_range": self.price_range,
            "rating": self.rating,
            "highlights": self.highlights,
            "source_title": self.source_title,
            "source_url": self.source_url,
            "all_sources": self.all_sources,
        }
