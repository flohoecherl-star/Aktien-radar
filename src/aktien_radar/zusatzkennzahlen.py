"""Zusätzliche Kennzahlen für den Vergleichs-Score (factors.score, „Neu“):

- Bruttogewinn / Bilanzsumme (Novy-Marx 2013), aus den schon zwischengespeicherten Jahresabschlüssen.
- Veränderung der Aktienzahl zum Vorjahr (Pontiff & Woodgate 2008; Fama & French 2008): neue Aktien verwässern,
  Rückkäufe sind tendenziell günstig. Ebenfalls aus den Jahresabschlüssen.
- Revisionen der Gewinnschätzungen der Analysten (Chan, Jegadeesh & Lakonishok 1996), von Yahoo je Aktie.

Keine der drei ändert den bisherigen Score.
"""

from __future__ import annotations

import io
import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from . import db
from .sources.yahoo import yahoo_symbol

log = logging.getLogger("aktien_radar")

# Sprünge der Aktienzahl, die fast sicher ein Split, eine Umstellung oder ein Datenfehler sind, keine Ausgabe
AKTIEN_MAX = 0.8
AKTIEN_MIN = -0.4
REVISION_THREADS = 4


# ------------------------------------------------------------------ Jahresabschlüsse

def aus_abschluessen(fin: pd.DataFrame) -> dict[str, float]:
    """fin: eine Zeile je Geschäftsjahr, älteste zuerst (strategien.tidy)."""
    out = {"gp_assets": math.nan, "aktien_aenderung": math.nan}
    if fin is None or fin.empty:
        return out
    if {"gross", "assets"} <= set(fin):
        k = fin[["gross", "assets"]].apply(pd.to_numeric, errors="coerce").dropna()
        k = k[k["assets"] > 0]
        if len(k):
            wert = float(k["gross"].iloc[-1] / k["assets"].iloc[-1])
            if -1 <= wert <= 3:
                out["gp_assets"] = wert
    if "shares" in fin:
        s = pd.to_numeric(fin["shares"], errors="coerce").dropna()
        s = s[s > 0]
        if len(s) >= 2:
            jahre = (s.index[-1] - s.index[-2]).days / 365.25
            if 0.7 <= jahre <= 1.3:
                wert = float(s.iloc[-1] / s.iloc[-2] - 1)
                if AKTIEN_MIN <= wert <= AKTIEN_MAX:
                    out["aktien_aenderung"] = wert
    return out


def abschluss_kennzahlen(universe: list[dict]) -> pd.DataFrame:
    """Aus bilanz_cache (füllt strategien_lauf, je Lauf 400 Firmen). Fehlt ein Abschluss, bleibt die Lücke."""
    with db.connect() as conn:
        try:
            cache = {(r["ticker"], r["market"]): r["daten"]
                     for r in conn.execute("SELECT ticker, market, daten FROM bilanz_cache")}
        except Exception:  # erster Lauf: Tabelle gibt es noch nicht
            cache = {}
    rows = []
    for u in universe:
        daten = cache.get((u["ticker"], u["market"]))
        fin = pd.DataFrame()
        if daten:
            try:
                fin = pd.read_json(io.StringIO(daten))
                fin.index = pd.to_datetime(fin.index)
                fin = fin.sort_index()
            except ValueError:
                fin = pd.DataFrame()
        rows.append({"ticker": u["ticker"], "market": u["market"], **aus_abschluessen(fin)})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ Schätzungs-Revisionen

def revision_aus_tabellen(trend: pd.DataFrame | None, revisions: pd.DataFrame | None) -> dict[str, float]:
    """rev_90t: Änderung der Gewinnschätzung (laufendes und nächstes Jahr) in 90 Tagen, auf ±50 % begrenzt.
    rev_breite: (Anhebungen − Senkungen) / alle Änderungen der letzten 30 Tage, −1 bis +1."""
    out = {"rev_90t": math.nan, "rev_breite": math.nan}
    jahre = ("0y", "+1y")
    if trend is not None and not trend.empty and {"current", "90daysAgo"} <= set(trend.columns):
        werte = []
        for j in jahre:
            if j not in trend.index:
                continue
            neu, alt = (pd.to_numeric(trend.at[j, c], errors="coerce") for c in ("current", "90daysAgo"))
            if pd.notna(neu) and pd.notna(alt) and alt > 0:  # Verlust-Basis: Prozentzahl wäre sinnlos
                werte.append(float(np.clip(neu / alt - 1, -0.5, 0.5)))
        if werte:
            out["rev_90t"] = float(np.mean(werte))
    if revisions is not None and not revisions.empty and {"upLast30days", "downLast30days"} <= set(revisions.columns):
        r = revisions.loc[[j for j in jahre if j in revisions.index]]
        rauf = pd.to_numeric(r["upLast30days"], errors="coerce").sum()
        runter = pd.to_numeric(r["downLast30days"], errors="coerce").sum()
        if rauf + runter >= 2:  # eine einzelne Änderung sagt nichts
            out["rev_breite"] = float((rauf - runter) / (rauf + runter))
    return out


def _holen(symbol: str, retries: int = 1) -> dict[str, float]:
    import yfinance as yf

    for versuch in range(retries + 1):
        try:
            t = yf.Ticker(symbol)
            trend = t.eps_trend
            if trend is not None and not trend.empty:
                return revision_aus_tabellen(trend, t.eps_revisions)
        except Exception as e:  # Yahoo 401/429 sind vorübergehend
            log.debug("Revisionen %s: %s", symbol, e)
        if versuch < retries:
            time.sleep(2)
    return {"rev_90t": math.nan, "rev_breite": math.nan}


def revisionen(universe: list[dict], holen=_holen, threads: int = REVISION_THREADS) -> pd.DataFrame:
    """Je Aktie ein zusätzlicher Abruf, parallel, damit der Wochenlauf nur wenige Minuten länger dauert."""
    symbole = [yahoo_symbol(u["ticker"], u["market"]) for u in universe]
    start = time.time()
    with ThreadPoolExecutor(max_workers=threads) as pool:
        werte = list(pool.map(holen, symbole))
    out = pd.DataFrame([{"ticker": u["ticker"], "market": u["market"], **w} for u, w in zip(universe, werte)])
    da = int((out["rev_90t"].notna() | out["rev_breite"].notna()).sum()) if len(out) else 0
    log.info("Schätzungs-Revisionen: %d von %d Aktien, %.0f s", da, len(universe), time.time() - start)
    return out
