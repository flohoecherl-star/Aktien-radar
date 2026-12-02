"""Kompletter Tageslauf für das Morgenbriefing. Aufruf: python -m aktien_radar.daily

1. Universum auffrischen (wenn älter als 7 Tage)
2. Themen für neue Firmen zuordnen (nur mit AKTIENRADAR_CLAUDE_KEY)
3. Faktor-Ranking für alle Aktien
4. Nachrichten für die besten 30 holen und bewerten
5. Charttechnik der besten Werte und Daten für die Ranglisten-Seite
6. Briefing-Datengrundlage schreiben
Ein fehlgeschlagener Schritt stoppt nur, wenn ohne ihn nichts Sinnvolles mehr entstehen kann.
"""

from __future__ import annotations

import logging
import sys
import time
from datetime import datetime, timezone

from . import briefing, collect, db, rank, themes, universe, web
from .collect import setup_logging
from .config import load_settings
from .usage import EUR_PER_USD, TRACKER

log = logging.getLogger("aktien_radar")
NEWS_TOP_N = 30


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
        top = conn.execute(
            "SELECT ticker, market FROM rankings WHERE datum=? AND daten_luecken < ? ORDER BY score DESC LIMIT ?",
            (datum, briefing.MAX_LUECKEN, NEWS_TOP_N)
        ).fetchall()
    names = {(u["ticker"], u["market"]): u["name"] for u in universe.load_universe()}
    collect.run([(r["ticker"], names.get((r["ticker"], r["market"]), r["ticker"]), r["market"]) for r in top])

    try:  # Charttechnik und Seiten-Daten; ein Fehler hier darf das Briefing nicht verhindern
        web.run()
    except Exception as e:
        log.error("Charttechnik/Webdaten fehlgeschlagen: %s", e)

    save_usage()
    return briefing.run()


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
