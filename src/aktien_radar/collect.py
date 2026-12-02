"""Holt neue Nachrichten und lässt sie bewerten. Aufruf: python -m aktien_radar.collect"""

from __future__ import annotations

import logging
import sys
import time

from . import db
from .config import DATA_DIR, WatchItem, load_settings, load_watchlist
from .scoring import NewsScorer
from .sources import finnhub, rss

log = logging.getLogger("aktien_radar")


def setup_logging() -> None:
    logdir = DATA_DIR / "logs"
    logdir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler(logdir / "collect.log", encoding="utf-8")],
    )


def run(tickers: list[tuple] | None = None) -> int:
    """tickers: Liste aus (Ticker, Name, Markt). Ohne Angabe wird die Fokusliste config/watchlist.csv genutzt.

    Finnhub wird nur für US-Werte gefragt: Ein deutsches Kürzel ohne Börsenzusatz trifft dort
    sonst eine US-Firma (MRK ist bei Finnhub Merck & Co, nicht Merck KGaA)."""
    settings = load_settings()
    watchlist = load_watchlist()
    if tickers:
        watchlist = [WatchItem(t[0], t[1], (t[1],), t[2] if len(t) > 2 else "") for t in tickers]
    names = {(w.ticker, w.market): w.name for w in watchlist}
    collected = []

    if settings.finnhub_api_key:
        for w in watchlist:
            if w.market == "DE":
                continue
            try:
                collected += finnhub.fetch(w.ticker, settings.finnhub_api_key, settings.news_lookback_days)
            except Exception as e:  # eine kaputte Abfrage darf den Lauf nicht stoppen
                log.error("Finnhub %s fehlgeschlagen: %s", w.ticker, e)
            time.sleep(1.1)  # Gratis-Limit: 60 Abfragen pro Minute
    else:
        log.warning("Kein FINNHUB_API_KEY gesetzt, Finnhub wird übersprungen")

    for url in settings.rss_feeds:
        try:
            collected += rss.parse(url, watchlist)
        except Exception as e:
            log.error("RSS %s fehlgeschlagen: %s", url, e)

    with db.connect() as conn:
        new = db.insert_news(conn, collected)
        log.info("%d Meldungen geholt, davon %d neu", len(collected), new)

        if not settings.anthropic_api_key:
            log.warning("Kein Claude-Key gesetzt (AKTIENRADAR_CLAUDE_KEY), Bewertung wird übersprungen")
            return 0
        scorer = NewsScorer(settings.scoring_model, settings.scoring_effort, api_key=settings.anthropic_api_key)
        done = 0
        for row in db.unscored_news(conn, limit=200):
            key = (row["ticker"], row["market"] or "")
            score = scorer.score(row["ticker"], names.get(key, row["ticker"]),
                                 row["headline"], row["summary"] or "", row["source"])
            if score:
                db.save_score(conn, row["uid"], settings.scoring_model, score)
                conn.commit()
                done += 1
        log.info("%d Meldungen bewertet", done)
    return 0


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
