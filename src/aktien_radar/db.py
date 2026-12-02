"""SQLite-Datenbank. Eine Datei unter data/, keine Installation nötig."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .config import DB_PATH
from .models import NewsItem, NewsScore

SCHEMA = """
CREATE TABLE IF NOT EXISTS news (
    uid TEXT PRIMARY KEY,
    ticker TEXT NOT NULL,
    source TEXT NOT NULL,
    headline TEXT NOT NULL,
    summary TEXT,
    url TEXT,
    published_at TEXT NOT NULL,
    fetched_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_news_ticker_time ON news(ticker, published_at);

CREATE TABLE IF NOT EXISTS news_scores (
    uid TEXT PRIMARY KEY REFERENCES news(uid),
    model TEXT NOT NULL,
    relevanz INTEGER, richtung TEXT, ueberraschung INTEGER, quellenqualitaet INTEGER,
    kategorie TEXT, begruendung TEXT, signal REAL,
    scored_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


@contextmanager
def connect(path: Path = DB_PATH) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
        yield conn
        conn.commit()
    finally:
        conn.close()


def insert_news(conn: sqlite3.Connection, items: list[NewsItem]) -> int:
    """Speichert neue Meldungen, Duplikate werden ignoriert. Gibt die Zahl neuer Zeilen zurück."""
    before = conn.total_changes
    conn.executemany(
        "INSERT OR IGNORE INTO news(uid,ticker,source,headline,summary,url,published_at) VALUES (?,?,?,?,?,?,?)",
        [(n.uid, n.ticker, n.source, n.headline, n.summary, n.url, n.published_at.isoformat()) for n in items],
    )
    return conn.total_changes - before


def unscored_news(conn: sqlite3.Connection, limit: int = 100) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT n.* FROM news n LEFT JOIN news_scores s ON s.uid = n.uid
           WHERE s.uid IS NULL ORDER BY n.published_at DESC LIMIT ?""",
        (limit,),
    ).fetchall()


def save_score(conn: sqlite3.Connection, uid: str, model: str, score: NewsScore) -> None:
    conn.execute(
        """INSERT OR REPLACE INTO news_scores
           (uid,model,relevanz,richtung,ueberraschung,quellenqualitaet,kategorie,begruendung,signal)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (uid, model, score.relevanz, score.richtung.value, score.ueberraschung,
         score.quellenqualitaet, score.kategorie, score.begruendung, score.signal),
    )
