"""Holt neue Nachrichten und lässt sie bewerten. Aufruf: python -m aktien_radar.collect"""

from __future__ import annotations

import logging
import sys
import time

from . import db
from .config import DATA_DIR, WatchItem, load_settings, load_watchlist
from .scoring import NewsScorer
from .sources import finnhub, googlenews, rss
from .usage import TRACKER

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
    sonst eine US-Firma (MRK ist bei Finnhub Merck & Co, nicht Merck KGaA), und der Gratiszugang
    liefert keine Firmennachrichten außerhalb der USA. Deutsche und europäische Werte kommen über Google News."""
    settings = load_settings()
    watchlist = load_watchlist()
    if tickers:
        watchlist = [WatchItem(t[0], t[1], (t[1],), t[2] if len(t) > 2 else "") for t in tickers]
    names = {(w.ticker, w.market): w.name for w in watchlist}
    collected = []

    if settings.finnhub_api_key:
        for w in watchlist:
            if w.market != "US":
                continue
            try:
                collected += finnhub.fetch(w.ticker, settings.finnhub_api_key, settings.news_lookback_days)
            except Exception as e:  # eine kaputte Abfrage darf den Lauf nicht stoppen
                log.error("Finnhub %s fehlgeschlagen: %s", w.ticker, e)
            time.sleep(1.1)  # Gratis-Limit: 60 Abfragen pro Minute
    else:
        log.warning("Kein FINNHUB_API_KEY gesetzt, Finnhub wird übersprungen")

    if settings.google_news_de:
        for w in watchlist:
            if w.market not in googlenews.LOCALE:
                continue
            try:
                collected += googlenews.fetch(w.ticker, w.name, settings.news_lookback_days, market=w.market)
            except Exception as e:
                log.error("Google News %s fehlgeschlagen: %s", w.ticker, e)
            time.sleep(1.0)

    for url in settings.rss_feeds:
        try:
            collected += rss.parse(url, watchlist)
        except Exception as e:
            log.error("RSS %s fehlgeschlagen: %s", url, e)

    with db.connect() as conn:
        new = db.insert_news(conn, collected)
        log.info("%d Meldungen geholt, davon %d neu", len(collected), new)

        if not settings.anthropic_api_key:
            if settings.ki_modus == "api":
                log.warning("Kein Claude-Key gesetzt (AKTIENRADAR_CLAUDE_KEY), Bewertung wird übersprungen")
            else:
                log.info("Bewertung der Meldungen übernimmt die Wochenaufgabe (ki.py)")
            return 0
        main = NewsScorer(settings.scoring_model, settings.scoring_effort, api_key=settings.anthropic_api_key)
        pre = (NewsScorer(settings.prefilter_model, settings.scoring_effort, api_key=settings.anthropic_api_key)
               if settings.prefilter_model and settings.prefilter_model != settings.scoring_model else None)
        done = escalated = 0
        for row in db.unscored_news(conn, limit=200):
            key = (row["ticker"], row["market"] or "")
            args = (row["ticker"], names.get(key, row["ticker"]), row["headline"], row["summary"] or "", row["source"])
            score, model = score_two_stage(args, main, pre, settings.escalate_min_relevanz)
            if model == settings.scoring_model and pre:
                escalated += 1
            if score:
                db.save_score(conn, row["uid"], model, score)
                conn.commit()
                done += 1
        log.info("%d Meldungen bewertet, davon %d mit %s nachbewertet", done, escalated, settings.scoring_model)
        if TRACKER.verschoben.get("news"):
            log.info("KI-Budget: %d News-Aufrufe auf den nächsten Lauf verschoben", TRACKER.verschoben["news"])
    return 0


def score_two_stage(args: tuple, main: NewsScorer, pre: NewsScorer | None, escalate_min: int):
    """Vorbewertung mit dem günstigen Modell. Auffällige Meldungen (Relevanz ab escalate_min oder negativ)
    bewertet das Hauptmodell neu, denn nur dort entstehen Warnhinweise. Gibt (Bewertung, Modell) zurück."""
    if pre is None:
        return main.score(*args), main.model
    first = pre.score(*args)
    if first is None or first.relevanz >= escalate_min or first.richtung.value == "negativ":
        if not TRACKER.erlaubt("news", main.model):
            # Nachbewertung passt nicht mehr ins Tagesbudget: nicht das Vorurteil speichern (Warnhinweise sollen
            # vom Hauptmodell kommen), sondern unbewertet lassen; der nächste Lauf holt es nach
            return None, main.model
        second = main.score(*args)
        if second is not None:
            return second, main.model
    return first, pre.model


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
