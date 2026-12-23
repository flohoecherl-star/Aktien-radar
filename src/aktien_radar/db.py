"""SQLite-Datenbank. Eine Datei unter data/, keine Installation nötig."""

from __future__ import annotations

import json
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

CREATE TABLE IF NOT EXISTS companies (
    ticker TEXT NOT NULL, market TEXT NOT NULL,
    beschreibung TEXT, model TEXT,
    tagged_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (ticker, market)
);
CREATE TABLE IF NOT EXISTS company_themes (
    ticker TEXT NOT NULL, market TEXT NOT NULL,
    thema TEXT NOT NULL, staerke INTEGER NOT NULL, begruendung TEXT,
    PRIMARY KEY (ticker, market, thema)
);
CREATE INDEX IF NOT EXISTS idx_themes_thema ON company_themes(thema, staerke);

-- Protokoll: jedes Tagesranking bleibt erhalten, damit sich die Trefferquote später messen lässt
CREATE TABLE IF NOT EXISTS rankings (
    datum TEXT NOT NULL, ticker TEXT NOT NULL, market TEXT NOT NULL,
    sector TEXT, bewertung REAL, qualitaet REAL, momentum REAL, risiko REAL,
    score REAL, rang INTEGER, daten_luecken INTEGER, trend_200 REAL,
    wachstum REAL, erwartung REAL, trend REAL, innovation REAL, chance REAL, chance_rang INTEGER,
    risiko_marken TEXT,
    cc_qualitaet REAL, cc_wachstum REAL, cc_momentum REAL, cc_risiko REAL, cc_bewertung REAL,
    cc_score REAL, cc_rang INTEGER,  -- catCapital-ähnliches Profil, bis 3.12.2026 (entfernt)
    o_wachstum REAL, score_ausgewogen REAL, rang_ausgewogen INTEGER, score_offensiv REAL, rang_offensiv INTEGER,
    ax_defensiv TEXT, ax_ausgewogen TEXT, ax_offensiv TEXT, volatility REAL,
    rendite_10j REAL, rendite_10j_perz REAL, rendite_1j REAL, abstand_ath REAL, ath_jahr INTEGER,
    -- ab 21.12.2026: für das Messlabor (Kurs, Version, Vergleichs-Score) und die Datenprüfung
    kurs REAL, waehrung TEXT, kurs_eur REAL, market_cap REAL, score_version TEXT, datenfehler TEXT,
    gp_assets REAL, aktien_aenderung REAL, rev_90t REAL, rev_breite REAL, qualitaet_neu REAL, momentum_neu REAL,
    neu_score_defensiv REAL, neu_rang_defensiv INTEGER, neu_score_ausgewogen REAL, neu_rang_ausgewogen INTEGER,
    neu_score_offensiv REAL, neu_rang_offensiv INTEGER,
    -- ab 22.12.2026: für den Kriterien-Check (eignung.py), ohne Einfluss auf den Rang
    revenue_growth REAL, kgv_erwartet REAL, kgv_laufend REAL, kgv_letzte12 REAL,
    PRIMARY KEY (datum, ticker, market)
);

CREATE TABLE IF NOT EXISTS rd_cache (   -- F&E-Quote ändert sich nur jährlich, daher zwischengespeichert
    ticker TEXT NOT NULL, market TEXT NOT NULL, rd_intensity REAL, updated TEXT NOT NULL,
    PRIMARY KEY (ticker, market)
);

CREATE TABLE IF NOT EXISTS technik (    -- Charttechnik der besten Werte, je Tag
    datum TEXT NOT NULL, ticker TEXT NOT NULL, market TEXT NOT NULL,
    kurs REAL, trend TEXT, status TEXT, zone_lo REAL, zone_hi REAL, stop REAL,
    rsi REAL, abstand_hoch52_pct REAL, kurztext TEXT,
    PRIMARY KEY (datum, ticker, market)
);

CREATE TABLE IF NOT EXISTS dossiers (   -- Pro und Contra der Spitzenwerte, das jeweils neueste je Aktie
    ticker TEXT NOT NULL, market TEXT NOT NULL,
    erstellt TEXT NOT NULL, model TEXT, profil TEXT,
    inhalt TEXT NOT NULL,            -- JSON (dossier.Dossier)
    news TEXT NOT NULL,              -- JSON: die Meldungen, auf die sich die Nummern beziehen
    PRIMARY KEY (ticker, market)
);

CREATE TABLE IF NOT EXISTS sektor_performance (  -- eigene Sektor-Indizes je Lauf (sektoren.py), Veränderung in %
    datum TEXT NOT NULL, market TEXT NOT NULL, sektor TEXT NOT NULL,
    gewichtung TEXT NOT NULL,        -- eq = gleichgewichtet, cap = nach Börsenwert
    waehrung TEXT NOT NULL,          -- eur = in Euro, lok = ohne Währungseffekt
    n INTEGER, stand TEXT,           -- Anzahl Aktien, letzter Handelstag der Kurse
    chg_1t REAL, chg_1m REAL, chg_3m REAL, chg_1j REAL,
    PRIMARY KEY (datum, market, sektor, gewichtung, waehrung)
);

-- Marktregime je Markt und Handelstag (strategien_lauf.regime_speichern): gleichgewichteter Markt über 200-Tage-Linie
CREATE TABLE IF NOT EXISTS markt_regime (
    datum TEXT NOT NULL, market TEXT NOT NULL, ueber_200 INTEGER NOT NULL, abstand REAL,
    PRIMARY KEY (datum, market)
);

-- Top-5-Depot (depot.py): die Kaufliste je Lauf wird einmal festgeschrieben und danach nicht mehr geändert
CREATE TABLE IF NOT EXISTS depot_signale (
    datum TEXT NOT NULL, profil TEXT NOT NULL, market TEXT NOT NULL,
    tickers TEXT NOT NULL,           -- Top 5, Komma-getrennt, in Rangfolge
    liste TEXT,                      -- Briefing-Liste bis Rang 15 (Haltepuffer)
    liste_bremse TEXT,               -- Nebenlinie „Handelsbremse“: Liste bis Rang 30 (ab 22.12.2026)
    liste_breit TEXT,                -- Nebenlinie „Breit“: Liste bis Rang 50, höchstens 5 je Sektor (ab 22.12.2026)
    regime INTEGER,                  -- Marktregime vor dem Kauftag: 1 über, 0 unter der 200-Tage-Linie, NULL unbekannt
    regime_stand TEXT,               -- Handelstag, von dem das Regime stammt
    regime_abstand REAL,             -- gleichgewichteter Markt / 200-Tage-Linie - 1 (Band der Kasse-Regel)
    erstellt TEXT NOT NULL,
    PRIMARY KEY (datum, profil, market)
);
-- Ergebnis jedes Laufs (Protokoll; die Kurve selbst steht in data/web/depot.json und in der Git-Historie)
CREATE TABLE IF NOT EXISTS depot_stand (
    lauf TEXT NOT NULL, market TEXT NOT NULL, profil TEXT NOT NULL, variante TEXT NOT NULL,
    kurs_stand TEXT, tage INTEGER, wert REAL, rendite REAL, bench_rendite REAL, max_dd REAL,
    kosten REAL, orders INTEGER,
    PRIMARY KEY (lauf, market, profil, variante)
);

CREATE TABLE IF NOT EXISTS pruefungen (  -- Zusatzprüfungen der Spitzenwerte (quartale, insider, sec8k), neuester Stand je Aktie
    art TEXT NOT NULL, ticker TEXT NOT NULL, market TEXT NOT NULL,
    abgerufen TEXT NOT NULL,         -- Datum JJJJ-MM-TT
    inhalt TEXT NOT NULL,            -- JSON
    PRIMARY KEY (art, ticker, market)
);

CREATE TABLE IF NOT EXISTS kongress_dokumente (  -- gelesene Meldungen (PTR) des US-Repräsentantenhauses
    doc_id TEXT PRIMARY KEY, gemeldet TEXT, abgeordneter TEXT, wahlkreis TEXT,
    status TEXT NOT NULL,            -- ok, kein_text (eingescannt), fehler
    zeilen INTEGER NOT NULL DEFAULT 0, gelesen TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kongress_trades (
    doc_id TEXT NOT NULL, nr INTEGER NOT NULL, abgeordneter TEXT, wahlkreis TEXT, besitzer TEXT,
    ticker TEXT, wertpapier TEXT, art TEXT, datum TEXT, gemeldet TEXT,
    betrag_von INTEGER, betrag_bis INTEGER, tage_bis_meldung INTEGER,
    PRIMARY KEY (doc_id, nr)
);

CREATE TABLE IF NOT EXISTS api_usage (
    lauf TEXT NOT NULL,              -- Zeitpunkt des Laufs (UTC, ISO)
    task TEXT NOT NULL,              -- themen | news | dossier | keine
    model TEXT NOT NULL,
    calls INTEGER, input_tokens INTEGER, output_tokens INTEGER,
    est_usd REAL,
    PRIMARY KEY (lauf, task, model)
);
"""


# Spalten ab 21.12.2026 (Messlabor, Vergleichs-Score, Datenprüfung)
NEUE_SPALTEN = (("kurs", "REAL"), ("waehrung", "TEXT"), ("kurs_eur", "REAL"), ("market_cap", "REAL"),
                ("score_version", "TEXT"),
                ("datenfehler", "TEXT"), ("gp_assets", "REAL"), ("aktien_aenderung", "REAL"), ("rev_90t", "REAL"),
                ("rev_breite", "REAL"), ("qualitaet_neu", "REAL"), ("momentum_neu", "REAL"),
                ("neu_score_defensiv", "REAL"), ("neu_rang_defensiv", "INTEGER"), ("neu_score_ausgewogen", "REAL"),
                ("neu_rang_ausgewogen", "INTEGER"), ("neu_score_offensiv", "REAL"), ("neu_rang_offensiv", "INTEGER"),
                # Kriterien-Check (eignung.py), ab 22.12.2026
                ("revenue_growth", "REAL"), ("kgv_erwartet", "REAL"), ("kgv_laufend", "REAL"), ("kgv_letzte12", "REAL"),
                # Herkunft der Kennzahlen (rank.py): leer = vom Lauftag, Datum = übernommen, „fehlt“
                ("kennzahlen_vom", "TEXT"))


def _migrate(conn: sqlite3.Connection) -> None:
    """Ergänzt Spalten, die in älteren Datenbanken fehlen."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(rankings)")}
    for col, typ in (("trend_200", "REAL"), ("wachstum", "REAL"), ("erwartung", "REAL"), ("trend", "REAL"),
                     ("innovation", "REAL"), ("chance", "REAL"), ("chance_rang", "INTEGER"), ("risiko_marken", "TEXT"),
                     ("cc_qualitaet", "REAL"), ("cc_wachstum", "REAL"), ("cc_momentum", "REAL"), ("cc_risiko", "REAL"),
                     ("cc_bewertung", "REAL"), ("cc_score", "REAL"), ("cc_rang", "INTEGER"),
                     ("o_wachstum", "REAL"), ("score_ausgewogen", "REAL"), ("rang_ausgewogen", "INTEGER"),
                     ("score_offensiv", "REAL"), ("rang_offensiv", "INTEGER"), ("ax_defensiv", "TEXT"),
                     ("ax_ausgewogen", "TEXT"), ("ax_offensiv", "TEXT"), ("volatility", "REAL"),
                     ("rendite_10j", "REAL"), ("rendite_10j_perz", "REAL"), ("rendite_1j", "REAL"),
                     ("abstand_ath", "REAL"), ("ath_jahr", "INTEGER"), *NEUE_SPALTEN):
        if col not in cols:
            conn.execute(f"ALTER TABLE rankings ADD COLUMN {col} {typ}")
    dep_cols = {r[1] for r in conn.execute("PRAGMA table_info(depot_signale)")}
    for col, typ in (("liste", "TEXT"), ("regime_abstand", "REAL"), ("liste_bremse", "TEXT"), ("liste_breit", "TEXT")):
        if col not in dep_cols:
            conn.execute(f"ALTER TABLE depot_signale ADD COLUMN {col} {typ}")
    news_cols = {r[1] for r in conn.execute("PRAGMA table_info(news)")}
    if "market" not in news_cols:
        conn.execute("ALTER TABLE news ADD COLUMN market TEXT")
    # Finnhub liefert US-Meldungen. Altbestände ohne Markt (z. B. MRK = Merck & Co, nicht Merck KGaA) zuordnen
    conn.execute("UPDATE news SET market='US' WHERE (market IS NULL OR market='') AND uid LIKE 'finnhub:%'")


@contextmanager
def connect(path: Path = DB_PATH) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
        _migrate(conn)
        yield conn
        conn.commit()
    finally:
        conn.close()


def insert_news(conn: sqlite3.Connection, items: list[NewsItem]) -> int:
    """Speichert neue Meldungen, Duplikate werden ignoriert. Gibt die Zahl neuer Zeilen zurück."""
    before = conn.total_changes
    conn.executemany(
        "INSERT OR IGNORE INTO news(uid,ticker,market,source,headline,summary,url,published_at) VALUES (?,?,?,?,?,?,?,?)",
        [(n.uid, n.ticker, n.market, n.source, n.headline, n.summary, n.url, n.published_at.isoformat()) for n in items],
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


def tagged_tickers(conn: sqlite3.Connection) -> set[tuple[str, str]]:
    return {(r["market"], r["ticker"]) for r in conn.execute("SELECT ticker, market FROM companies")}


def save_themes(conn: sqlite3.Connection, ticker: str, market: str, model: str, result) -> None:
    """Ersetzt die Themen einer Firma (result ist ein themes.CompanyThemes)."""
    conn.execute(
        "INSERT OR REPLACE INTO companies(ticker, market, beschreibung, model) VALUES (?,?,?,?)",
        (ticker, market, result.beschreibung, model),
    )
    conn.execute("DELETE FROM company_themes WHERE ticker=? AND market=?", (ticker, market))
    conn.executemany(
        "INSERT INTO company_themes(ticker, market, thema, staerke, begruendung) VALUES (?,?,?,?,?)",
        [(ticker, market, t.thema, t.staerke, t.begruendung) for t in result.themen],
    )


RANKING_COLS = ["ticker", "market", "sector", "bewertung", "qualitaet", "momentum", "risiko", "score", "rang",
                "daten_luecken", "trend_200", "wachstum", "erwartung", "trend", "innovation", "chance", "chance_rang",
                "risiko_marken", "o_wachstum", "score_ausgewogen", "rang_ausgewogen", "score_offensiv",
                "rang_offensiv", "ax_defensiv", "ax_ausgewogen", "ax_offensiv", "volatility",
                # Langfrist-Anzeige (langfrist.py), ohne Einfluss auf den Rang
                "rendite_10j", "rendite_10j_perz", "rendite_1j", "abstand_ath", "ath_jahr",
                *[n for n, _ in NEUE_SPALTEN]]


def save_ranking(conn: sqlite3.Connection, datum: str, ranked) -> None:
    """Speichert ein Tagesranking (pandas DataFrame aus factors.score). Ersetzt denselben Tag."""
    conn.execute("DELETE FROM rankings WHERE datum=?", (datum,))
    conn.executemany(
        f"INSERT INTO rankings(datum,{','.join(RANKING_COLS)}) VALUES (?{',?' * len(RANKING_COLS)})",
        [(datum, *[None if v != v else v for v in row]) for row in ranked.reindex(columns=RANKING_COLS).itertuples(index=False)],
    )


SEKTOR_COLS = ["market", "sektor", "gewichtung", "waehrung", "n", "stand", "chg_1t", "chg_1m", "chg_3m", "chg_1j"]


def save_sektoren(conn: sqlite3.Connection, datum: str, rows: list[dict]) -> None:
    """Speichert die Sektor-Performance eines Laufs (sektoren.zusammenfassung). Ersetzt denselben Tag."""
    conn.execute("DELETE FROM sektor_performance WHERE datum=?", (datum,))
    conn.executemany(
        f"INSERT INTO sektor_performance(datum,{','.join(SEKTOR_COLS)}) VALUES (?{',?' * len(SEKTOR_COLS)})",
        [(datum, *[r.get(c) for c in SEKTOR_COLS]) for r in rows],
    )


def latest_ranking_date(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT MAX(datum) AS d FROM rankings").fetchone()
    return row["d"] if row else None


def save_usage(conn: sqlite3.Connection, lauf: str, rows: list[dict]) -> None:
    """Speichert den KI-Verbrauch eines Laufs. Ein Lauf ohne KI-Aufrufe bekommt eine Nullzeile,
    damit er im Tagesschnitt mitzählt."""
    rows = rows or [{"task": "keine", "model": "-", "calls": 0, "input_tokens": 0, "output_tokens": 0, "est_usd": 0.0}]
    conn.executemany(
        "INSERT OR REPLACE INTO api_usage(lauf,task,model,calls,input_tokens,output_tokens,est_usd) VALUES (?,?,?,?,?,?,?)",
        [(lauf, r["task"], r["model"], r["calls"], r["input_tokens"], r["output_tokens"], r["est_usd"]) for r in rows],
    )


def rd_cache(conn: sqlite3.Connection, max_age_days: int = 90) -> dict[tuple[str, str], float | None]:
    rows = conn.execute(
        "SELECT ticker, market, rd_intensity FROM rd_cache WHERE updated >= date('now', ?)", (f"-{max_age_days} days",)
    ).fetchall()
    return {(r["ticker"], r["market"]): r["rd_intensity"] for r in rows}


def save_rd(conn: sqlite3.Connection, ticker: str, market: str, value: float | None) -> None:
    conn.execute("INSERT OR REPLACE INTO rd_cache(ticker,market,rd_intensity,updated) VALUES (?,?,?,date('now'))",
                 (ticker, market, value))


def save_technik(conn: sqlite3.Connection, datum: str, ticker: str, market: str, a: dict, text: str) -> None:
    z = a.get("zone") or {}
    conn.execute(
        """INSERT OR REPLACE INTO technik (datum, ticker, market, kurs, trend, status, zone_lo, zone_hi, stop,
           rsi, abstand_hoch52_pct, kurztext) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (datum, ticker, market, a["kurs"], a["trend"], a["status"], z.get("lo"), z.get("hi"), z.get("stop"),
         a["rsi"], a["abstand_hoch52_pct"], text),
    )


def save_dossier(conn: sqlite3.Connection, ticker: str, market: str, erstellt: str, model: str, profil: str,
                 inhalt: str, news: str) -> None:
    conn.execute("INSERT OR REPLACE INTO dossiers(ticker,market,erstellt,model,profil,inhalt,news) VALUES (?,?,?,?,?,?,?)",
                 (ticker, market, erstellt, model, profil, inhalt, news))


def save_pruefung(conn: sqlite3.Connection, art: str, ticker: str, market: str, abgerufen: str, inhalt: dict) -> None:
    conn.execute("INSERT OR REPLACE INTO pruefungen(art, ticker, market, abgerufen, inhalt) VALUES (?,?,?,?,?)",
                 (art, ticker, market, abgerufen, json.dumps(inhalt, ensure_ascii=False)))


def load_pruefungen(conn: sqlite3.Connection, art: str, seit: str) -> dict[tuple[str, str], dict]:
    """Gespeicherte Prüfungen einer Art ab Datum seit: {(ticker, markt): Inhalt mit "abgerufen"}."""
    return {(r["ticker"], r["market"]): {**json.loads(r["inhalt"]), "abgerufen": r["abgerufen"]}
            for r in conn.execute("SELECT * FROM pruefungen WHERE art=? AND abgerufen >= ?", (art, seit))}
