"""Langfrist-Kennzahlen als reine Anzeige: 10-Jahres-Rendite, 1-Jahres-Rendite, Abstand zum Allzeithoch.

Diese Werte fließen NICHT in Score oder Rang. Grund (Rücktest 20.12.2026, 1.185 Indexwerte US/DE/EU,
2006–2026): Die 10-Jahres-Rendite als Faktor brachte zwischen oberem und unterem Fünftel −3,0 Prozentpunkte
pro Jahr (t −1,0), die Trendstabilität −3,7 (t −1,6). Das 12-1-Momentum, die Nähe zum 52-Wochen-Hoch und
der 200-Tage-Trend stecken schon im Score; ein 10-Jahres-Baustein würde vor allem doppelt zählen.

Quelle: Yahoo-Monatskurse (dividendenbereinigt) über die ganze verfügbare Historie. Das Allzeithoch ist
deshalb das höchste Monatsschlussniveau inklusive Dividenden und kann vom Hoch im Kurschart abweichen.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from .sources import yahoo

log = logging.getLogger(__name__)

SPALTEN = ["rendite_10j", "rendite_10j_perz", "rendite_1j", "abstand_ath", "ath_jahr"]
MIN_MONATE_10J = 120
BRUCH = 80.0   # Faktor von Monat zu Monat: So etwas sind Datenfehler (Yahoo rechnet bei italienischen Aktien Lira-Dividenden gegen
               # Euro-Kurse), keine Kursbewegungen. Der härteste echte Fall im Radar, eine griechische Bank 2015, war Faktor 53.


def ohne_bruch(s: pd.Series) -> pd.Series:
    """Nur die Kurse nach dem letzten unmöglichen Sprung; sonst stünde bei UniCredit ein Hoch von 124.791 €."""
    q = (s / s.shift(1)).to_numpy()
    stellen = np.flatnonzero((q > BRUCH) | (q < 1 / BRUCH))
    return s.iloc[stellen[-1]:] if len(stellen) else s


def kennzahlen(monat: pd.Series, tag: pd.Series | None = None) -> dict:
    """Kennzahlen einer Aktie aus Monatsschlusskursen (Index = Monatsanfang, letzte Zeile = laufender Monat)
    und optional Tageskursen für die 1-Jahres-Rendite."""
    s = monat.dropna()
    s = ohne_bruch(s[s > 0])
    out = {"rendite_10j": np.nan, "rendite_1j": np.nan, "abstand_ath": np.nan, "ath_jahr": np.nan}
    if s.empty:
        return out
    letzter = float(s.iloc[-1])
    ziel = s.index[-1] - pd.DateOffset(months=MIN_MONATE_10J)
    if s.index[0] <= ziel:
        out["rendite_10j"] = letzter / float(s[s.index <= ziel].iloc[-1]) - 1
    hoch = float(s.max())
    out["abstand_ath"] = letzter / hoch - 1
    out["ath_jahr"] = int(s.idxmax().year)
    t = tag.dropna() if tag is not None else pd.Series(dtype=float)
    if len(t) >= 240:  # rund ein Jahr Handelstage
        vorher = t[t.index <= t.index[-1] - pd.DateOffset(years=1)]
        if not vorher.empty and vorher.iloc[-1] > 0:
            out["rendite_1j"] = float(t.iloc[-1]) / float(vorher.iloc[-1]) - 1
    elif len(s) > 12:
        out["rendite_1j"] = letzter / float(s.iloc[-13]) - 1
    return out


def tabelle(universe: list[dict], monate: pd.DataFrame, tage: pd.DataFrame | None = None) -> pd.DataFrame:
    """Eine Zeile je Aktie mit SPALTEN. Das Perzentil der 10-Jahres-Rendite (0–100) gilt je Markt."""
    rows = []
    for u in universe:
        sym = yahoo.yahoo_symbol(u["ticker"], u["market"])
        m = monate[sym] if sym in monate else pd.Series(dtype=float)
        t = tage[sym] if tage is not None and sym in tage else None
        rows.append({"ticker": u["ticker"], "market": u["market"], **kennzahlen(m, t)})
    df = pd.DataFrame(rows, columns=["ticker", "market", *[c for c in SPALTEN if c != "rendite_10j_perz"]])
    df["rendite_10j_perz"] = df.groupby("market")["rendite_10j"].rank(pct=True) * 100
    return df[["ticker", "market", *SPALTEN]]


def berechnen(universe: list[dict], tage: pd.DataFrame | None = None) -> pd.DataFrame:
    """Lädt die Monatskurse über die ganze Historie und rechnet die Kennzahlen (ca. 2–3 Minuten)."""
    symbole = [yahoo.yahoo_symbol(u["ticker"], u["market"]) for u in universe]
    monate = yahoo.fetch_prices(symbole, period="max", interval="1mo")
    log.info("Langfrist-Kurse für %d von %d Aktien", monate.shape[1], len(symbole))
    df = tabelle(universe, monate, tage)
    log.info("Langfrist: 10-Jahres-Rendite für %d, Allzeithoch für %d Aktien",
             df["rendite_10j"].notna().sum(), df["abstand_ath"].notna().sum())
    return df
