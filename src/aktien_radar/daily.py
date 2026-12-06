"""Kompletter Tageslauf für das Morgenbriefing. Aufruf: python -m aktien_radar.daily

1. Universum auffrischen (wenn älter als 7 Tage)
2. Themen für neue Firmen zuordnen (nur mit AKTIENRADAR_CLAUDE_KEY)
3. Faktor-Ranking für alle Aktien
4. Nachrichten für die besten 30 holen und bewerten (je Profil und Markt die Spitze)
5. Strategie-Screens aus Driftwerk und ETF-Labor (eigene Listen, ändern keinen Rang)
6. Charttechnik der besten Werte und Daten für die Ranglisten-Seite
7. Pro und Contra (Dossier) für die Spitze des Briefing-Profils, danach Seiten-Daten mit Dossiers
8. Briefing-Datengrundlage schreiben
Ein fehlgeschlagener Schritt stoppt nur, wenn ohne ihn nichts Sinnvolles mehr entstehen kann.
"""

from __future__ import annotations

import logging
import sys
import time
from datetime import datetime, timezone

import pandas as pd

from . import briefing, collect, db, dossier, rank, strategien_lauf, themes, universe, web
from .collect import setup_logging
from .config import MARKETS, load_settings
from .factors import PROFILES
from .usage import EUR_PER_USD, TRACKER

log = logging.getLogger("aktien_radar")
NEWS_TOP_N = 60  # je Markt und Profil 5 Werte (4 Märkte x 3 Profile)


def run() -> int:
    settings = load_settings()
    path = universe.UNIVERSE_PATH
    stale = not path.exists() or time.time() - path.stat().st_mtime > 7 * 86400
    missing = universe.missing_indices(universe.load_universe())
    if stale or missing:
        if missing:
            log.info("Fehlende Indizes, lade neu: %s", ", ".join(missing))
        rows = universe.update()
        log.info("Universum: %d Aktien", len(rows))
    if not universe.load_universe():
        log.error("Kein Universum verfügbar, Abbruch")
        return 1

    if settings.anthropic_api_key:
        themes.run()
    else:
        log.warning("Kein Claude-Key (AKTIENRADAR_CLAUDE_KEY): Themen und News-Bewertung werden übersprungen")

    if rank.run() != 0:
        save_usage()  # Themen-Kosten auch bei Abbruch festhalten
        return 1

    with db.connect() as conn:
        datum = db.latest_ranking_date(conn)
        today = pd.read_sql_query("SELECT * FROM rankings WHERE datum=? AND daten_luecken < ?", conn,
                                  params=(datum, briefing.MAX_LUECKEN))
    top = news_auswahl(today)
    names = {(u["ticker"], u["market"]): u["name"] for u in universe.load_universe()}
    collect.run([(t, names.get((t, m), t), m) for t, m in top])

    try:  # Strategie-Screens (Driftwerk): eigene Listen, kein Teil des Rankings; ein Fehler stoppt den Lauf nicht
        strategien_lauf.run()
    except Exception as e:
        log.error("Strategie-Screens fehlgeschlagen: %s", e)

    try:  # Charttechnik und Seiten-Daten; ein Fehler hier darf das Briefing nicht verhindern
        web.run()
    except Exception as e:
        log.error("Charttechnik/Webdaten fehlgeschlagen: %s", e)

    try:  # Dossiers sind eine Erklärung, kein Teil des Rankings: ein Fehler stoppt den Lauf nicht
        dossier.run()
        web.export(datum)  # ranking.json neu, damit die Seite die Dossiers zeigt (charts.json bleibt)
    except Exception as e:
        log.error("Dossiers fehlgeschlagen: %s", e)

    save_usage()
    return briefing.run()


def news_auswahl(today: pd.DataFrame, n: int = NEWS_TOP_N) -> list[tuple[str, str]]:
    """News nur für die Spitze: je Profil und Markt die besten Werte, zusammen höchstens n."""
    per = max(1, n // (len(PROFILES) * len(MARKETS)))
    picked: list[tuple[str, str]] = []
    for market in MARKETS:
        m = today[today["market"] == market]
        for prof in PROFILES.values():
            if prof["rang"] not in m:
                continue
            for r in m.dropna(subset=[prof["rang"]]).sort_values(prof["rang"]).head(per).itertuples():
                if (r.ticker, r.market) not in picked:
                    picked.append((r.ticker, r.market))
    return picked[:n]


def save_usage() -> None:
    """Schreibt den KI-Verbrauch dieses Laufs in die Datenbank und ins Log."""
    lauf = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = TRACKER.rows()
    with db.connect() as conn:
        db.save_usage(conn, lauf, rows)
    for r in rows:
        log.info("KI-Verbrauch %s/%s: %d Aufrufe, %d In, %d Out, ca. %.2f $",
                 r["task"], r["model"], r["calls"], r["input_tokens"], r["output_tokens"], r["est_usd"])
    log.info("KI-Kosten dieses Laufs: ca. %.2f € (Schätzung)", TRACKER.total_usd() * EUR_PER_USD)


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
