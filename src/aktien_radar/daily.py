"""Kompletter Tageslauf für das Morgenbriefing. Aufruf: python -m aktien_radar.daily

1. Universum auffrischen (wenn älter als 6 Tage; Ausgeschiedene bleiben, solange sie gehandelt werden)
2. Themen für neue Firmen zuordnen (nur bei KI_MODUS=api; sonst Auftrag in Schritt 7)
3. Faktor-Ranking für alle Aktien
4. Nachrichten für die Spitze holen (je Profil und Markt; bei KI_MODUS=api gleich bewerten)
5. Strategie-Screens aus Driftwerk und ETF-Labor (eigene Listen, ändern keinen Rang)
5b. Top-5-Depot: Kaufliste festschreiben, Depots mit Kursen bewerten (ohne KI)
5b2. Messlabor: frühere Ranglisten gegen die spätere Kursentwicklung (ohne KI)
5c. Zusatzprüfungen der Spitzenwerte (ohne KI, ändern keinen Rang): Quartals-Check, 8-K, Kongress-Trades
    (Insider-Kauf-Cluster laufen schon in Schritt 5 als Strategie-Screen und werden nur mit angezeigt)
6. Charttechnik der besten Werte und Daten für die Ranglisten-Seite
6b. Jahreswerte und Kursverläufe für alle Aktien (ohne KI, ändert keinen Rang; fundamente.py)
6c. Tenbagger-Bereich: Firmen mit den Merkmalen früherer Verzehnfacher (ohne KI, ändert keinen Rang; tenbagger.py)
6c1. Jahresberichte an die SEC von Firmen außerhalb der USA (reine Anzeige; sec_ausland.py)
6c2. Besondere Lagen: Rauswürfe aus dem S&P 500, Abspaltungen, Kongress-Trades (reine Anzeige; sonderlagen.py)
6d. Jahreszahlen und Bewertungsgeschichte für die Aktienseite (reine Anzeige; zahlen.py)
7. KI-Texte: Standard ist ein Auftrag in data/ki/, den die Wochenaufgabe selbst bearbeitet (ki.py, keine
   API-Kosten). Nur bei KI_MODUS=api: Dossiers über die bezahlte Schnittstelle, danach Seiten-Daten
8. Briefing-Datengrundlage schreiben
Ein fehlgeschlagener Schritt stoppt nur, wenn ohne ihn nichts Sinnvolles mehr entstehen kann.
"""

from __future__ import annotations

import logging
import sys
import time
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from . import (briefing, collect, datenpruefung, db, depot, dividenden, dossier, fundamente, insider_de, isin, ki, kongress, meine, messlabor, muster, quartale, rank, sec8k, sec_ausland, sonderlagen,
               strategien_lauf, tenbagger, themes, universe, web, zahlen)
from .collect import setup_logging
from .config import DATA_DIR, MARKETS, load_settings
from .factors import PROFILES
from .usage import DAILY_BUDGET_EUR, EUR_PER_USD, RESERVEN_EUR, TRACKER, VERSCHOBEN

log = logging.getLogger("aktien_radar")
NEWS_TOP_N = 75  # je Markt und Profil 5 Werte (5 Märkte x 3 Profile)


def run() -> int:
    settings = load_settings()
    # Hartes KI-Budget je Lauf (KI_BUDGET_EUR, Standard 1 €). Themen laufen zuerst und lassen die Reserven
    # für News und Dossiers stehen; was nicht mehr passt, holt der nächste Lauf nach.
    TRACKER.budget_setzen(DAILY_BUDGET_EUR, RESERVEN_EUR)
    if settings.ki_modus == "api":
        log.info("KI-Budget dieses Laufs: %.2f € (Reserven: %s)", DAILY_BUDGET_EUR,
                 ", ".join(f"{k} {v:.2f} €" for k, v in RESERVEN_EUR.items()))
    else:
        log.info("KI-Modus Wochenaufgabe: keine kostenpflichtigen API-Aufrufe")
    vorher = datenpruefung.lesen()  # Rangliste des vorigen Laufs, zum Vergleich am Ende
    stale = not universe.UNIVERSE_PATH.exists() or universe.veraltet(date.today())
    missing = universe.missing_indices(universe.load_universe())
    if stale or missing:
        if missing:
            log.info("Fehlende Indizes, lade neu: %s", ", ".join(missing))
        rows = universe.update(lebt=hat_kurse())
        log.info("Universum: %d Aktien", len(rows))
    if not universe.load_universe():
        log.error("Kein Universum verfügbar, Abbruch")
        return 1

    if settings.anthropic_api_key:
        themes.run()
    elif settings.ki_modus == "api":
        log.warning("Kein Claude-Key (AKTIENRADAR_CLAUDE_KEY): Themen und News-Bewertung werden übersprungen")

    if rank.run() != 0:
        save_usage()  # Themen-Kosten auch bei Abbruch festhalten
        return 1

    try:  # jetzt holen: am Ende des Laufs sperrt Yahoo diese Abfrage oft
        strategien_lauf.insider_vorab()
    except Exception as e:
        log.error("Insider-Vorabruf fehlgeschlagen: %s", e)

    with db.connect() as conn:
        datum = db.latest_ranking_date(conn)
        today = pd.read_sql_query("SELECT * FROM rankings WHERE datum=? AND daten_luecken < ?", conn,
                                  params=(datum, briefing.MAX_LUECKEN))
    top = news_auswahl(today)
    names = {(u["ticker"], u["market"]): u["name"] for u in universe.load_universe()}
    collect.run([(t, names.get((t, m), t), m) for t, m in top])
    TRACKER.reserve_freigeben("news")

    try:  # Strategie-Screens (Driftwerk): eigene Listen, kein Teil des Rankings; ein Fehler stoppt den Lauf nicht
        strategien_lauf.run()
    except Exception as e:
        log.error("Strategie-Screens fehlgeschlagen: %s", e)

    try:  # Top-5-Depot (Paper-Depot ab 8.12.2026): nur Kurse, keine KI; braucht das Marktregime der Strategien
        depot.run()
    except Exception as e:
        log.error("Top-5-Depot fehlgeschlagen: %s", e)

    try:  # Messlabor: was aus früheren Ranglisten wurde; nur Kurse, keine KI
        messlabor.run()
    except Exception as e:
        log.error("Messlabor fehlgeschlagen: %s", e)

    zusatzpruefungen()

    try:  # Charttechnik und Seiten-Daten; ein Fehler hier darf das Briefing nicht verhindern
        web.run()
    except Exception as e:
        log.error("Charttechnik/Webdaten fehlgeschlagen: %s", e)

    try:  # Quartalsumsätze für „Meine Aktien“: zuletzt, damit eine Yahoo-Sperre nichts anderes trifft
        start = time.time()
        meine.run()
        web.export(datum)  # ranking.json neu (charts.json bleibt)
        log.info("Quartalsumsätze: %.0f s", time.time() - start)
    except Exception as e:
        log.error("Quartalsumsätze fehlgeschlagen: %s", e)

    try:  # Jahreswerte und Kursverläufe für die Seite; ebenfalls nach allem, was für Rang und Briefing zählt
        start = time.time()
        fundamente.run()
        web.export(datum)
        log.info("Jahreswerte und Kursverläufe: %.0f s", time.time() - start)
    except Exception as e:
        log.error("Jahreswerte/Kursverläufe fehlgeschlagen: %s", e)

    try:  # Tenbagger-Bereich der Seite: SEC-Zahlen und Yahoo-Jahreswerte, ändert keinen Rang (rund 5 Minuten)
        tenbagger.run()
    except Exception as e:
        log.error("Tenbagger-Bereich fehlgeschlagen: %s", e)

    try:  # Jahresberichte an die SEC von Firmen außerhalb der USA: zweite Quelle für Kriterien und ältere Jahre (rund 20 Sekunden)
        sec_ausland.run()
    except Exception as e:
        log.error("Zweite Quelle für Firmen außerhalb der USA fehlgeschlagen: %s", e)

    try:  # Beobachtungsliste: Rauswürfe aus dem S&P 500, Abspaltungen, Kongress-Trades je Aktie (ändert keinen Rang)
        sonderlagen.run()
    except Exception as e:
        log.error("Besondere Lagen fehlgeschlagen: %s", e)

    try:  # Jahreszahlen und Bewertungsgeschichte in die Kursdateien der Seite; nutzt die SEC-Zahlen des Schritts davor
        zahlen.run()
        web.export(datum)  # mit den Aktienzahlen aus den neuesten SEC-Quartalsberichten
    except Exception as e:
        log.error("Zahlen für die Aktienseite fehlgeschlagen: %s", e)

    try:  # Sicherheit der Dividenden: rechnet nur mit den schon geschriebenen Dateien der Seite
        log.info("Dividenden: Sicherheit für %d Aktien", dividenden.sicherheit_schreiben(DATA_DIR / "web", date.today()))
    except Exception as e:
        log.error("Sicherheit der Dividenden fehlgeschlagen: %s", e)

    try:  # Musterdepots: eingefrorene Listen weitermessen, nur Kurse von rund 55 Aktien und Fonds
        muster.run()
    except Exception as e:
        log.error("Musterdepots fehlgeschlagen: %s", e)

    try:  # ISINs nur für Neues, Unsicheres und Altes; nach allen Kursabrufen, damit eine Yahoo-Sperre nichts trifft
        from .universe import load_universe

        aktien = load_universe()
        try:
            with db.connect() as conn:
                amtlich = insider_de.isins(conn, aktien)
            aus_bafin = isin.aus_bafin(amtlich)
        except Exception as e:
            log.warning("ISIN: Angaben der BaFin nicht prüfbar: %s", e)
            aus_bafin = 0
        firmen = [(u["ticker"], u["market"], u["name"]) for u in aktien]
        aus_sec = isin.us_ergaenzen(firmen)
        if isin.auffrischen(firmen) or aus_bafin or aus_sec:
            web.export(datum)
    except Exception as e:
        log.error("ISIN fehlgeschlagen: %s", e)

    try:  # KI-Texte sind eine Erklärung, kein Teil des Rankings: ein Fehler stoppt den Lauf nicht
        if settings.ki_modus == "api":
            dossier.run()
            web.export(datum)  # ranking.json neu, damit die Seite die Dossiers zeigt (charts.json bleibt)
        else:
            ki.auftraege_schreiben(top)
    except Exception as e:
        log.error("KI-Texte fehlgeschlagen: %s", e)
    TRACKER.reserve_freigeben("dossier")

    try:  # Auffälligkeiten gegenüber dem vorigen Lauf für die Ansicht „Datenstand“ (status.json) und das Briefing
        datenpruefung.pruefen(vorher)
    except Exception as e:
        log.error("Datenprüfung fehlgeschlagen: %s", e)

    save_usage()
    return briefing.run()


def hat_kurse(tage: int = 45):
    """Funktion, die sagt, ob eine Aktie in den letzten Wochen noch gehandelt wurde (Kurse aus der Datenbank)."""
    try:
        with db.connect() as conn:
            meine._tabellen(conn)
            letzte = {(r["ticker"], r["market"]): r["letzter"] or (r["datum"] if (r["freitage"] or "{}") != "{}" else "")
                      for r in conn.execute("SELECT * FROM kurs_signale")}
    except Exception as e:
        log.error("Letzte Kurstage nicht lesbar: %s", e)
        letzte = {}
    grenze = (date.today() - timedelta(days=tage)).isoformat()
    return lambda r: (letzte.get((r["ticker"], r["market"])) or "") >= grenze


def zusatzpruefungen() -> None:
    """Zusatzprüfungen aus den Day-Trader-Skills (trader-analyst, trader-news, trader-pelosi). Jede für sich:
    ein Fehler oder eine gesperrte Quelle kostet nur diese Prüfung, nie den Lauf."""
    for name, modul in (("Quartals-Check", quartale), ("8-K-Meldungen", sec8k), ("Kongress-Trades", kongress)):
        start = time.time()
        try:
            modul.run()
        except Exception as e:
            log.error("%s fehlgeschlagen: %s", name, e)
        log.info("%s: %.0f s", name, time.time() - start)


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
    # Verschobene Aufgaben als eigene Zeilen ohne Kosten, damit das Briefing sie nennen kann
    extra = [{"task": f"{VERSCHOBEN}{t}", "model": "-", "calls": n, "input_tokens": 0, "output_tokens": 0,
              "est_usd": 0.0} for t, n in sorted(TRACKER.verschoben.items()) if n]
    with db.connect() as conn:
        db.save_usage(conn, lauf, rows)  # ohne Aufrufe: Nullzeile, damit der Lauf im Schnitt zählt
        if extra:
            db.save_usage(conn, lauf, extra)
    for r in rows:
        log.info("KI-Verbrauch %s/%s: %d Aufrufe, %d In, %d Out, ca. %.2f $",
                 r["task"], r["model"], r["calls"], r["input_tokens"], r["output_tokens"], r["est_usd"])
    for t, n in sorted(TRACKER.verschoben.items()):
        log.info("KI-Budget: %s, %d verschoben", t, n)
    log.info("KI-Kosten dieses Laufs: ca. %.2f € (Schätzung, Budget %s)", TRACKER.total_usd() * EUR_PER_USD,
             f"{TRACKER.budget_eur:.2f} €" if TRACKER.budget_eur is not None else "keins")


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
