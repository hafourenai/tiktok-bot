"""SQLite storage and CSV/JSON export for Web Scraper Skill."""
import csv
import io
import json
import logging
import sqlite3
from contextlib import closing
from pathlib import Path

from src.scraper.models import ScrapeRecord

logger = logging.getLogger(__name__)


class ScraperStorage:
    """SQLite persistence for scraped place research and direct URL records."""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS scrape_records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        target_name TEXT NOT NULL,
        category TEXT,
        address TEXT,
        opening_hours TEXT,
        price_range TEXT,
        rating TEXT,
        highlights TEXT,
        source_title TEXT,
        source_url TEXT,
        raw_json TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_scrape_records_created_at ON scrape_records(created_at);
    """

    def __init__(self, db_path: str | Path):
        self.raw_db_path = str(db_path)
        self.db_path = Path(db_path)
        if self.raw_db_path != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.raw_db_path)

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript(self.SCHEMA)
            conn.commit()
        logger.info("Scraper database initialized at %s", self.raw_db_path)

    def save_record(self, record: ScrapeRecord) -> int:
        payload = record.to_dict()
        with closing(self._connect()) as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO scrape_records (
                    created_at, target_name, category, address, opening_hours,
                    price_range, rating, highlights, source_title, source_url, raw_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.created_at,
                    record.target_name,
                    record.category,
                    record.address,
                    record.opening_hours,
                    record.price_range,
                    record.rating,
                    record.highlights,
                    record.source_title,
                    record.source_url,
                    json.dumps(payload, ensure_ascii=False),
                ),
            )
            row_id = cur.lastrowid or 0
            conn.commit()
        record.id = row_id
        return row_id

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> ScrapeRecord:
        all_sources: list[dict[str, str]] = []
        raw_json = row["raw_json"]
        if raw_json:
            try:
                parsed = json.loads(raw_json)
                if isinstance(parsed, dict) and isinstance(parsed.get("all_sources"), list):
                    all_sources = parsed["all_sources"]
            except Exception:
                all_sources = []
        return ScrapeRecord(
            id=row["id"],
            created_at=row["created_at"] or "",
            target_name=row["target_name"] or "",
            category=row["category"] or "",
            address=row["address"] or "",
            opening_hours=row["opening_hours"] or "",
            price_range=row["price_range"] or "",
            rating=row["rating"] or "",
            highlights=row["highlights"] or "",
            source_title=row["source_title"] or "",
            source_url=row["source_url"] or "",
            all_sources=all_sources,
        )

    def get_records(self, limit: int = 20) -> list[ScrapeRecord]:
        safe_limit = max(1, min(int(limit), 500))
        with closing(self._connect()) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM scrape_records ORDER BY id DESC LIMIT ?",
                (safe_limit,),
            ).fetchall()
        return [self._row_to_record(row) for row in rows]

    def count_records(self) -> int:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT COUNT(*) FROM scrape_records").fetchone()
        return int(row[0]) if row else 0

    def clear_records(self) -> int:
        with closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM scrape_records")
            deleted = cur.rowcount or 0
            conn.commit()
        return deleted

    def export_csv_bytes(self, limit: int = 500) -> bytes:
        records = self.get_records(limit=limit)
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(
            [
                "ID",
                "Waktu Scrape",
                "Nama Target",
                "Kota/Kategori",
                "Alamat",
                "Jam Buka",
                "Estimasi Harga",
                "Rating",
                "Highlight",
                "Judul Sumber",
                "URL Sumber",
            ]
        )
        for rec in records:
            writer.writerow(
                [
                    rec.id,
                    rec.created_at,
                    rec.target_name,
                    rec.category,
                    rec.address,
                    rec.opening_hours,
                    rec.price_range,
                    rec.rating,
                    rec.highlights,
                    rec.source_title,
                    rec.source_url,
                ]
            )
        return output.getvalue().encode("utf-8-sig")

    def export_json_bytes(self, limit: int = 500) -> bytes:
        records = [rec.to_dict() for rec in self.get_records(limit=limit)]
        return json.dumps(records, ensure_ascii=False, indent=2).encode("utf-8")
