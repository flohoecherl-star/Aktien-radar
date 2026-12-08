"""Quartalszahlen (Termin, erwarteter und gemeldeter Gewinn je Aktie) für den Screen „Nach Zahlen“.

Warum nicht einfach yfinance get_earnings_dates? Das liest die Webseite finance.yahoo.com, und die ist in der
Cloud-Umgebung gesperrt (Proxy antwortet 403, geprüft Dezember 2026). Deshalb drei Quellen nacheinander:

1. Finnhub-Kalender (nur US-Werte; Gratiszugang reicht etwa einen Monat zurück, genug für Kurslücken der letzten
   Tage). Liefert den genauen Meldetag mit Schätzung und Ist-Wert.
2. Yahoo über die Daten-Schnittstelle (query1/query2, in der Cloud erreichbar): Meldetermin aus den Kursdaten
   (earningsTimestamp für den nächsten, earningsCallTimestampStart behält oft den letzten Termin), Schätzung und
   Ist-Wert aus der Gewinnhistorie je Quartal. Geprüft 7.12.2026: Siemens 12.11., ASML 14.10., Royal Bank 3.12.
   Halbjahresmelder (z. B. Nestlé) haben keine Quartalshistorie und fallen heraus.
   Ein Treffer zählt nur, wenn ein Meldetermin bis 4 Tage vor der Kurslücke liegt und das passende Quartal
   höchstens 100 Tage vor dem Termin endete. Kein bestätigter Termin heißt: kein Treffer (lieber eine Lücke als
   eine falsche Zuordnung).
3. Yahoo-Webseite (get_earnings_dates), falls finance.yahoo.com doch erreichbar ist, z. B. am eigenen PC.

Alle Quellen liefern dasselbe Format wie get_earnings_dates: Index = Meldetag, Spalten „EPS Estimate“, „Reported EPS“.
"""

from __future__ import annotations

import logging
import math
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import requests

log = logging.getLogger(__name__)
FINNHUB_URL = "https://finnhub.io/api/v1/calendar/earnings"
FINNHUB_MAX_ZEILEN = 1500   # mehr liefert der Kalender je Abfrage nicht; dann wird das Zeitfenster geteilt
MAX_TAGE_NACH_QUARTAL = 100  # Quartalsende bis Meldetag; länger heißt meist: das gemeldete Quartal fehlt noch
SPALTEN = ["EPS Estimate", "Reported EPS"]


def _zahl(v) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return math.nan
    return f if math.isfinite(f) else math.nan


def rahmen(zeilen: list[tuple]) -> pd.DataFrame:
    """[(Meldetag, Schätzung, Ist)] -> DataFrame im Format von get_earnings_dates, neuester Termin zuerst."""
    if not zeilen:
        return pd.DataFrame(columns=SPALTEN)
    df = pd.DataFrame([(pd.Timestamp(d), _zahl(e), _zahl(a)) for d, e, a in zeilen], columns=["datum", *SPALTEN])
    return df.drop_duplicates("datum").set_index("datum").sort_index(ascending=False)


# ------------------------------------------------------------------ 1. Finnhub (US)

def finnhub_kalender(api_key: str, von: date, bis: date, session=None, _tiefe: int = 0) -> dict[str, list[tuple]]:
    """Alle US-Quartalsmeldungen zwischen von und bis: {Symbol: [(Meldetag, Schätzung, Ist)]}.
    Ist das Fenster voll (1.500 Zeilen), wird es geteilt, damit nichts abgeschnitten wird."""
    http = session or requests
    resp = http.get(FINNHUB_URL, params={"from": von.isoformat(), "to": bis.isoformat(), "token": api_key}, timeout=30)
    if resp.status_code == 429:
        log.warning("Finnhub-Limit beim Zahlenkalender erreicht")
        return {}
    resp.raise_for_status()
    zeilen = (resp.json() or {}).get("earningsCalendar") or []
    if len(zeilen) >= FINNHUB_MAX_ZEILEN and von < bis and _tiefe < 6:
        mitte = von + (bis - von) // 2
        a = finnhub_kalender(api_key, von, mitte, session, _tiefe + 1)
        b = finnhub_kalender(api_key, mitte + timedelta(days=1), bis, session, _tiefe + 1)
        for k, v in b.items():
            a.setdefault(k, []).extend(v)
        return a
    if len(zeilen) >= FINNHUB_MAX_ZEILEN:
        log.warning("Finnhub-Zahlenkalender %s voll, einzelne Meldungen können fehlen", von)
    out: dict[str, list[tuple]] = {}
    for z in zeilen:
        sym, tag = z.get("symbol"), z.get("date")
        if sym and tag:
            out.setdefault(sym, []).append((tag, z.get("epsEstimate"), z.get("epsActual")))
    return out


# ------------------------------------------------------------------ 2. Yahoo-Schnittstelle (alle Märkte)

def termine_aus_info(info: dict) -> list[date]:
    """Meldetermine aus den Yahoo-Kursdaten (Sekunden seit 1970)."""
    out = []
    for k in ("earningsTimestamp", "earningsTimestampStart", "earningsTimestampEnd", "earningsCallTimestampStart"):
        v = info.get(k)
        if isinstance(v, (int, float)) and v > 0:
            out.append(datetime.fromtimestamp(v, tz=timezone.utc).date())
    return out


def kombinieren(termine: list[date], historie: pd.DataFrame | None,
                max_tage: int = MAX_TAGE_NACH_QUARTAL) -> pd.DataFrame:
    """Ordnet jedem Meldetermin das Quartal zu, das zuletzt vor ihm endete (höchstens max_tage davor).
    historie: Yahoo earnings_history, Index = Quartalsende, Spalten epsEstimate, epsActual."""
    if historie is None or historie.empty or not {"epsEstimate", "epsActual"} <= set(historie.columns):
        return rahmen([])
    h = historie.copy()
    h.index = pd.to_datetime(h.index)
    if h.index.tz is not None:
        h.index = h.index.tz_localize(None)
    h = h.sort_index()
    zeilen = []
    for t in sorted(set(termine)):
        ts = pd.Timestamp(t)
        vorher = h[h.index < ts]
        if vorher.empty:
            continue
        q = vorher.iloc[-1]
        if (ts - vorher.index[-1]).days > max_tage:
            continue
        zeilen.append((t, q["epsEstimate"], q["epsActual"]))
    return rahmen(zeilen)


def yahoo_schnittstelle(symbol: str, gap_datum: date | None = None, fenster_tage: int = 4) -> pd.DataFrame:
    """Mit gap_datum wird die Gewinnhistorie nur geholt, wenn ein Meldetermin bis fenster_tage davor liegt."""
    import yfinance as yf

    from .yahoo import fetch_info

    termine = termine_aus_info(fetch_info(symbol, retries=1))
    if gap_datum is not None:
        termine = [t for t in termine if gap_datum - timedelta(days=fenster_tage) <= t <= gap_datum]
    if not termine:
        return rahmen([])
    return kombinieren(termine, yf.Ticker(symbol).earnings_history)


# ------------------------------------------------------------------ 3. Yahoo-Webseite (Rückfall)

def yahoo_webseite(symbol: str) -> pd.DataFrame | None:
    import yfinance as yf

    return yf.Ticker(symbol).get_earnings_dates(limit=8)


# ------------------------------------------------------------------ Zusammenspiel

class Quartalszahlen:
    """Holt Quartalszahlen über die erste Quelle, die etwas Passendes liefert. Zählt, welche Quelle wie oft half."""

    def __init__(self, finnhub_key: str | None, heute: date, tage_zurueck: int = 21, session=None):
        self.us: dict[str, list[tuple]] = {}
        self.webseite_aus = False  # nach dem ersten Proxy-Fehler nicht für jede Aktie neu versuchen
        self.zaehler = {"finnhub": 0, "yahoo": 0, "webseite": 0, "keine": 0}
        if finnhub_key:
            try:
                self.us = finnhub_kalender(finnhub_key, heute - timedelta(days=tage_zurueck), heute, session)
                log.info("Finnhub-Zahlenkalender: %d US-Firmen mit Meldung seit %s", len(self.us),
                         heute - timedelta(days=tage_zurueck))
            except Exception as e:
                log.warning("Finnhub-Zahlenkalender nicht verfügbar: %s", e)

    def holen(self, ticker: str, market: str, symbol: str,
              gap_datum: date | None = None) -> tuple[pd.DataFrame | None, str | None]:
        if market == "US" and self.us:
            # Der Kalender deckt alle US-Meldungen des Zeitfensters ab: fehlt die Firma, gab es keine Zahlen
            df = rahmen(self.us.get(ticker, []))
            if df["Reported EPS"].notna().any():
                self.zaehler["finnhub"] += 1
                return df, "Finnhub"
            self.zaehler["keine"] += 1
            return None, None
        try:
            df = yahoo_schnittstelle(symbol, gap_datum)
            if not df.empty:
                self.zaehler["yahoo"] += 1
                return df, "Yahoo"
        except Exception as e:
            log.info("Quartalszahlen %s über Yahoo-Schnittstelle nicht verfügbar: %s", ticker, e)
        if not self.webseite_aus:
            try:
                df = yahoo_webseite(symbol)
                if df is not None and not df.empty:
                    self.zaehler["webseite"] += 1
                    return df, "Yahoo-Webseite"
            except Exception as e:
                if "403" in str(e) or "CONNECT" in str(e):
                    self.webseite_aus = True
                    log.info("finance.yahoo.com gesperrt, Webseite wird in diesem Lauf nicht mehr gefragt")
                else:
                    log.info("Quartalszahlen %s über Yahoo-Webseite nicht verfügbar: %s", ticker, e)
        self.zaehler["keine"] += 1
        return None, None
