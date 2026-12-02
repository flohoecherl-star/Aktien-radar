"""Charttechnik für die besten Werte: Trend, Unterstützungen, Widerstände und eine regelbasierte Kaufzone.

Was die Forschung trägt und was nicht:
- Trendfolge (Kurs über der 200-Tage-Linie) und Momentum sind gut belegt
  (Jegadeesh/Titman 1993, Moskowitz/Ooi/Pedersen 2012), Gleitende-Durchschnitt-Regeln schwächer
  und nach Kosten oft nicht mehr (Brock/Lakonishok/LeBaron 1992, Sullivan/Timmermann/White 1999).
- Unterstützungen, Widerstände und RSI-Grenzen sind kaum belegt. Sie dienen hier nur als Orientierung.

Deshalb ist die Kaufzone eine feste, nachprüfbare Regel und keine Prognose:
Nur im intakten Aufwärtstrend (Kurs und 50-Tage-Linie über der steigenden 200-Tage-Linie) gilt der
Bereich von 50-Tage-Linie minus 1 ATR bis 50-Tage-Linie plus 0,5 ATR als Kaufzone, also ein
Rücksetzer an die 50-Tage-Linie. Ob diese Regel einen Vorteil bringt, misst `backtest`.

Ergebnis vom 2. Dezember 2026 (5 Jahre, 638 Aktien, nach Kosten): kein messbarer Vorteil gegenüber „im
Aufwärtstrend“ (20 Tage −0,04 Pp, 60 Tage +0,21 Pp). Die Zone ist deshalb nur ein Hinweis zum Einstiegszeitpunkt,
kein Renditesignal.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

ZONE_UNTEN_ATR = 1.0
ZONE_OBEN_ATR = 0.5
STOP_ATR = 2.0          # Absicherungsmarke: 50-Tage-Linie minus 2 ATR
PIVOT_FENSTER = 10      # ein Hoch/Tief gilt als Wendepunkt, wenn es 10 Tage links und rechts das Extrem ist
CHART_TAGE = 260        # etwa ein Börsenjahr im Chart


def _wilder(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def indikatoren(ohlc: pd.DataFrame) -> pd.DataFrame:
    """Erwartet Spalten Open, High, Low, Close (täglich, aufsteigend sortiert)."""
    df = ohlc[["High", "Low", "Close"]].astype(float).dropna().copy()
    c = df["Close"]
    df["sma50"] = c.rolling(50).mean()
    df["sma200"] = c.rolling(200).mean()
    prev = c.shift()
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - prev).abs(), (df["Low"] - prev).abs()], axis=1).max(axis=1)
    df["atr"] = _wilder(tr, 14)
    delta = c.diff()
    gain, loss = _wilder(delta.clip(lower=0), 14), _wilder(-delta.clip(upper=0), 14)
    df["rsi"] = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
    df.loc[loss == 0, "rsi"] = 100.0
    df["sma200_steigt"] = df["sma200"] > df["sma200"].shift(20)
    df["aufwaerts"] = (c > df["sma200"]) & (df["sma50"] > df["sma200"]) & df["sma200_steigt"]
    df["abwaerts"] = (c < df["sma200"]) & (df["sma50"] < df["sma200"])
    df["zone_lo"] = df["sma50"] - ZONE_UNTEN_ATR * df["atr"]
    df["zone_hi"] = df["sma50"] + ZONE_OBEN_ATR * df["atr"]
    df["in_zone"] = df["aufwaerts"] & (c >= df["zone_lo"]) & (c <= df["zone_hi"])
    df["abstand_atr"] = (c - df["sma50"]) / df["atr"]
    return df


def pivots(df: pd.DataFrame, fenster: int = PIVOT_FENSTER) -> tuple[list[float], list[float]]:
    """Wendepunkt-Hochs und -Tiefs der letzten 250 Tage (ohne die letzten `fenster` Tage, die noch nicht bestätigt sind)."""
    teil = df.tail(250)
    w = 2 * fenster + 1
    hochs = teil["High"][teil["High"] == teil["High"].rolling(w, center=True).max()].dropna()
    tiefs = teil["Low"][teil["Low"] == teil["Low"].rolling(w, center=True).min()].dropna()
    return hochs.tolist(), tiefs.tolist()


def _buendeln(werte: list[float], abstand: float) -> list[float]:
    """Fasst nahe beieinanderliegende Marken zusammen (innerhalb von `abstand`)."""
    gruppen: list[list[float]] = []
    for v in sorted(werte):
        if gruppen and v - gruppen[-1][-1] <= abstand:
            gruppen[-1].append(v)
        else:
            gruppen.append([v])
    return [sum(g) / len(g) for g in gruppen]


def _r(v, n=2):
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), n)


def analyse(ohlc: pd.DataFrame) -> dict | None:
    """Kennzahlen und Chartdaten für eine Aktie. None, wenn zu wenig Kurshistorie (< 220 Tage)."""
    df = indikatoren(ohlc)
    if len(df) < 220 or pd.isna(df["sma200"].iloc[-1]) or pd.isna(df["atr"].iloc[-1]):
        return None
    last = df.iloc[-1]
    kurs, atr = float(last["Close"]), float(last["atr"])
    hochs, tiefs = pivots(df)
    unter = sorted([v for v in _buendeln(tiefs, atr) if v < kurs], reverse=True)[:2]
    ueber = sorted([v for v in _buendeln(hochs, atr) if v > kurs])[:2]
    hoch52 = float(df["High"].tail(250).max())

    if last["aufwaerts"]:
        trend = "Aufwärtstrend"
    elif last["abwaerts"]:
        trend = "Abwärtstrend"
    else:
        trend = "Seitwärts/unklar"

    zone = None
    if trend == "Aufwärtstrend":
        lo, hi = float(last["zone_lo"]), float(last["zone_hi"])
        if kurs > hi:
            status = f"über der Kaufzone ({(kurs / hi - 1) * 100:.1f} % darüber)"
        elif kurs >= lo:
            status = "in der Kaufzone"
        else:
            status = "unter der Kaufzone (Trend prüfen)"
        zone = {"lo": _r(lo), "hi": _r(hi), "stop": _r(float(last["sma50"]) - STOP_ATR * atr), "status": status}
    else:
        status = "keine Kaufzone (kein intakter Aufwärtstrend)"

    rsi = float(last["rsi"])
    rsi_text = "überkauft" if rsi >= 70 else "überverkauft" if rsi <= 30 else "neutral"
    teil = df.tail(CHART_TAGE)
    return {
        "datum": teil.index[-1].strftime("%Y-%m-%d"),
        "kurs": _r(kurs), "trend": trend, "status": status, "zone": zone,
        "sma50": _r(last["sma50"]), "sma200": _r(last["sma200"]), "atr": _r(atr),
        "atr_pct": _r(atr / kurs * 100, 1), "rsi": _r(rsi, 0), "rsi_text": rsi_text,
        "abstand_sma50_atr": _r(last["abstand_atr"], 1),
        "abstand_hoch52_pct": _r((kurs / hoch52 - 1) * 100, 1), "hoch52": _r(hoch52),
        "unterstuetzungen": [_r(v) for v in unter], "widerstaende": [_r(v) for v in ueber],
        "reihe": {
            "d": [d.strftime("%Y-%m-%d") for d in teil.index],
            "c": [_r(v) for v in teil["Close"]],
            "s50": [_r(v) for v in teil["sma50"]],
            "s200": [_r(v) for v in teil["sma200"]],
        },
    }


def kurztext(a: dict) -> str:
    """Eine nüchterne Zeile fürs Briefing."""
    teile = [a["trend"]]
    if a["zone"]:
        teile.append(f"Kaufzone {a['zone']['lo']:.2f}–{a['zone']['hi']:.2f}, Kurs {a['kurs']:.2f} {a['status']}")
    else:
        teile.append(a["status"])
    teile.append(f"RSI {a['rsi']:.0f} ({a['rsi_text']})")
    if a["abstand_hoch52_pct"] is not None:
        teile.append(f"{a['abstand_hoch52_pct']:+.0f} % zum 52-W-Hoch")
    return " · ".join(teile)


# ---------------------------------------------------------------- Backtest

def backtest(ohlc_je_aktie: dict[str, pd.DataFrame], horizonte=(20, 60)) -> pd.DataFrame:
    """Prüft die Kaufzonen-Regel: Wie entwickelten sich Kurse nach Tagen in der Zone,
    verglichen mit allen Tagen im Aufwärtstrend und mit überdehnten Tagen (> 2 ATR über der 50-Tage-Linie)?

    Ergebnis je Gruppe und Horizont: Anzahl, mittlere und mediane Rendite, Trefferquote (> 0).
    Vorsicht: Überlappende Zeiträume, nur heutige Indexmitglieder (Survivorship-Bias), keine Kosten.
    """
    zeilen = []
    for sym, ohlc in ohlc_je_aktie.items():
        df = indikatoren(ohlc)
        if len(df) < 260:
            continue
        for h in horizonte:
            fwd = df["Close"].shift(-h) / df["Close"] - 1
            basis = df["sma200"].notna() & fwd.notna()
            gruppen = {
                "alle Tage": basis,
                "Aufwärtstrend": basis & df["aufwaerts"],
                "Aufwärtstrend, in Kaufzone": basis & df["in_zone"],
                "Aufwärtstrend, überdehnt (> 2 ATR)": basis & df["aufwaerts"] & (df["abstand_atr"] > 2),
                "kein Aufwärtstrend": basis & ~df["aufwaerts"],
            }
            for name, maske in gruppen.items():
                werte = fwd[maske]
                if len(werte):
                    zeilen.append(pd.DataFrame({"gruppe": name, "horizont": h, "rendite": werte.values, "aktie": sym}))
    if not zeilen:
        return pd.DataFrame()
    alle = pd.concat(zeilen, ignore_index=True)
    out = alle.groupby(["horizont", "gruppe"]).agg(
        n=("rendite", "size"), aktien=("aktie", "nunique"),
        mittel=("rendite", "mean"), median=("rendite", "median"),
        treffer=("rendite", lambda s: (s > 0).mean()),
    ).reset_index()
    return out
