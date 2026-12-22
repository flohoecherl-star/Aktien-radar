"""Lädt Einstellungen aus .env und die Watchlist aus config/watchlist.csv."""

from __future__ import annotations

import csv
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
# Märkte des Universums; Ranglisten werden nur innerhalb eines Marktes verglichen
MARKETS = {"DE": "Deutschland", "EU": "Europa", "US": "USA", "INT": "Welt (Kanada, Australien, Hongkong)",
           "NEB": "Europa Nebenwerte"}
FULL_SYMBOL_MARKETS = {"EU", "INT", "NEB"}  # Kürzel im Universum ist schon das Yahoo-Symbol
DB_PATH = DATA_DIR / "aktien_radar.db"
WATCHLIST_PATH = ROOT / "config" / "watchlist.csv"


@dataclass(frozen=True)
class WatchItem:
    ticker: str
    name: str
    keywords: tuple[str, ...]
    market: str = ""

    def matches(self, text: str) -> bool:
        """True, wenn eines der Stichwörter im Text vorkommt (Groß/klein egal)."""
        low = text.lower()
        return any(k.lower() in low for k in self.keywords if k)


@dataclass(frozen=True)
class Settings:
    anthropic_api_key: str | None
    finnhub_api_key: str | None
    scoring_model: str = "claude-opus-5-5"
    # Zweistufig: ein günstiges Modell bewertet alles vor, nur auffällige Meldungen gehen an scoring_model.
    # Leer = alles mit scoring_model (einstufig).
    prefilter_model: str = "claude-haiku-5-5"
    escalate_min_relevanz: int = 4
    scoring_effort: str = "low"
    rss_feeds: tuple[str, ...] = field(default_factory=tuple)
    google_news_de: bool = True  # deutsche und europäische Werte über Google-News-RSS (Finnhub gratis liefert nur US)
    news_lookback_days: int = 3
    profil: str = "ausgewogen"  # Anlageprofil fürs Briefing: defensiv | ausgewogen | offensiv
    # "aufgabe" (Standard): Die geplante Wochenaufgabe schreibt die KI-Texte selbst (ki.py), keine API-Kosten.
    # "api": bezahlte Claude-Schnittstelle mit Schlüssel, nur wenn KI_MODUS=api ausdrücklich gesetzt ist.
    ki_modus: str = "aufgabe"
    # Pro-und-Contra-Dossiers der Spitzenwerte (dossier.py)
    dossier_model: str = "claude-opus-5-5"
    dossier_effort: str = "low"


def load_settings() -> Settings:
    load_dotenv(ROOT / ".env")
    feeds = tuple(u.strip() for u in os.getenv("RSS_FEEDS", "").split(",") if u.strip())
    ki_modus = "api" if (os.getenv("KI_MODUS") or "").strip().lower() == "api" else "aufgabe"
    # AKTIENRADAR_CLAUDE_KEY zuerst: In Claude-Cloud-Sitzungen ist ANTHROPIC_API_KEY reserviert und kommt nicht an
    key = os.getenv("AKTIENRADAR_CLAUDE_KEY") or os.getenv("ANTHROPIC_API_KEY") or None
    return Settings(
        ki_modus=ki_modus,
        # Ohne KI_MODUS=api wird der Schlüssel nie weitergereicht, damit kein Programmteil kostenpflichtig aufruft
        anthropic_api_key=key if ki_modus == "api" else None,
        finnhub_api_key=os.getenv("FINNHUB_API_KEY") or None,
        scoring_model=os.getenv("SCORING_MODEL") or "claude-opus-5-5",
        prefilter_model=os.getenv("PREFILTER_MODEL", "claude-haiku-5-5").strip(),
        escalate_min_relevanz=int(os.getenv("ESCALATE_MIN_RELEVANZ") or 4),
        scoring_effort=os.getenv("SCORING_EFFORT") or "low",
        rss_feeds=feeds,
        google_news_de=(os.getenv("GOOGLE_NEWS_DE") or "1") != "0",
        news_lookback_days=int(os.getenv("NEWS_LOOKBACK_DAYS") or 3),
        profil=(os.getenv("RADAR_PROFIL") or "ausgewogen").strip().lower(),
        dossier_model=os.getenv("DOSSIER_MODEL") or "claude-opus-5-5",
        dossier_effort=os.getenv("DOSSIER_EFFORT") or "low",
    )


def load_watchlist(path: Path = WATCHLIST_PATH) -> list[WatchItem]:
    items: list[WatchItem] = []
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            ticker = (row.get("ticker") or "").strip().upper()
            if not ticker:
                continue
            name = (row.get("name") or ticker).strip()
            kws = tuple(k.strip() for k in (row.get("keywords") or "").split(";") if k.strip())
            items.append(WatchItem(ticker, name, kws or (name,)))
    return items
