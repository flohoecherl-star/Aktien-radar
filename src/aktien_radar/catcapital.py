"""Drittes, getrenntes Profil: „catCapital-ähnlich“.

Nachbau aus der öffentlichen Beschreibung in der catCapital-App (Screenshots vom 2. Dezember 2026), mit eigenen Daten.
Fünf Faktoren auf einer Skala 0 bis 10, relativ zum gesamten Universum (DE und US zusammen):

- Qualität   (hoch = gut):    Verschuldung, Verhältnis Aktiva zu Verbindlichkeiten, Verlässlichkeit der Gewinne
- Wachstum   (hoch = gut):    Umsatz, operatives Ergebnis (EBIT), Nettogewinn, EPS, mit Konsistenz und Richtung
- Momentum   (hoch = gut):    RSI, Abstand zur 200-Tage-Linie, kurz- und mittelfristige Kursentwicklung
- Risiko     (hoch = schlecht): realisierte Schwankung, maximaler Rückgang über 3 Jahre, überdehnter RSI
- Bewertung  (hoch = teuer):  EV/EBITDA, KGV, KUV, Kurs/Free-Cashflow, eingeordnet nach dem Wachstum

NICHT bekannt sind die Gewichte und die genauen Formeln. Angenommen: alle Kennzahlen innerhalb eines Faktors
gleich gewichtet und Gesamtscore = Mittel aus Qualität, Wachstum, Momentum, 10 − Risiko und 10 − Bewertung.
Das ist eine Annäherung, kein Abbild des Originals.

Kritik: Der RSI ist als Momentum-Signal kaum belegt (eher kurzfristige Umkehr als Fortsetzung). Er steht hier
nur, weil catCapital ihn nennt. Er zählt im Momentum positiv und im Risiko (über 70) negativ, das hebt sich teils auf.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .factors import _pct_rank

# Kennzahl -> (Faktor, True wenn ein hoher Wert den Faktor ERHÖHT)
CC_METRICS: dict[str, tuple[str, bool]] = {
    "debt_to_equity": ("cc_qualitaet", False),
    "aktiva_passiva": ("cc_qualitaet", True),
    "gewinn_positiv": ("cc_qualitaet", True),
    "marge_stabil": ("cc_qualitaet", True),
    "umsatz_cagr": ("cc_wachstum", True),
    "ebit_cagr": ("cc_wachstum", True),
    "gewinn_cagr": ("cc_wachstum", True),
    "eps_cagr": ("cc_wachstum", True),
    "wachstum_konsistenz": ("cc_wachstum", True),
    "revenue_growth": ("cc_wachstum", True),
    "rsi14": ("cc_momentum", True),
    "trend_200": ("cc_momentum", True),
    "ret_3m": ("cc_momentum", True),
    "ret_6m": ("cc_momentum", True),
    "volatility": ("cc_risiko", True),
    "max_drawdown_3j": ("cc_risiko", False),   # negativer Wert, stärkerer Einbruch = riskanter
    "rsi_ueberdehnt": ("cc_risiko", True),
    "ev_ebitda": ("cc_bewertung", True),
    "kgv": ("cc_bewertung", True),
    "kuv": ("cc_bewertung", True),
    "kurs_fcf": ("cc_bewertung", True),
}
CC_FACTORS = ["cc_qualitaet", "cc_wachstum", "cc_momentum", "cc_risiko", "cc_bewertung"]
CC_MIN_DATA = 12  # so viele der 21 Kennzahlen müssen da sein, sonst kein Gesamtscore


def _cagr(werte: list[float]) -> float:
    """Jährliche Wachstumsrate von erstem zu letztem Jahr. NaN bei weniger als 2 Jahren oder nicht positivem Start."""
    if len(werte) < 2 or werte[0] <= 0 or werte[-1] <= 0:
        if len(werte) >= 2 and werte[0] > 0 and werte[-1] <= 0:
            return -1.0  # von Gewinn in Verlust gerutscht
        return math.nan
    return (werte[-1] / werte[0]) ** (1 / (len(werte) - 1)) - 1


def statement_metrics(st: dict | None) -> dict[str, float]:
    st = st or {}
    umsatz, ebit, gewinn, eps = (st.get(k, []) for k in ("umsatz", "ebit", "gewinn", "eps"))
    aktiva, passiva = st.get("aktiva", []), st.get("passiva", [])
    anstiege = []
    for reihe in (umsatz, ebit, gewinn, eps):
        anstiege += [b > a for a, b in zip(reihe, reihe[1:])]
    margen = [g / u for g, u in zip(gewinn, umsatz) if u and u > 0]
    return {
        "umsatz_cagr": _cagr(umsatz), "ebit_cagr": _cagr(ebit), "gewinn_cagr": _cagr(gewinn), "eps_cagr": _cagr(eps),
        "wachstum_konsistenz": float(np.mean(anstiege)) if anstiege else math.nan,
        "gewinn_positiv": float(np.mean([g > 0 for g in gewinn])) if gewinn else math.nan,
        "marge_stabil": -float(np.std(margen)) if len(margen) >= 3 else math.nan,
        "aktiva_passiva": aktiva[-1] / passiva[-1] if aktiva and passiva and passiva[-1] > 0 else math.nan,
    }


def rsi(close: pd.Series, n: int = 14) -> float:
    d = close.diff()
    gain = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    loss = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    if loss.iloc[-1] == 0:
        return 100.0
    return float(100 - 100 / (1 + gain.iloc[-1] / loss.iloc[-1]))


def price_metrics_cc(close: pd.Series) -> dict[str, float]:
    close = close.dropna()
    if len(close) < 130:
        return {k: math.nan for k in ("rsi14", "ret_3m", "ret_6m", "max_drawdown_3j", "rsi_ueberdehnt")}
    r = rsi(close)
    teil = close.iloc[-756:]
    return {
        "rsi14": r,
        "ret_3m": close.iloc[-1] / close.iloc[-64] - 1,
        "ret_6m": close.iloc[-1] / close.iloc[-127] - 1,
        "max_drawdown_3j": float((teil / teil.cummax() - 1).min()),
        "rsi_ueberdehnt": max(r - 70, 0.0),
    }


def info_multiples(info: dict) -> dict[str, float]:
    def num(key):
        v = info.get(key)
        return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else math.nan

    ev, ebitda, mcap, fcf = num("enterpriseValue"), num("ebitda"), num("marketCap"), num("freeCashflow")
    pe, ps = num("trailingPE"), num("priceToSalesTrailing12Months")
    return {
        "ev_ebitda": ev / ebitda if ebitda > 0 and ev > 0 else math.nan,
        "kgv": pe if pe > 0 else math.nan,
        "kuv": ps if ps > 0 else math.nan,
        "kurs_fcf": mcap / fcf if fcf > 0 and mcap > 0 else math.nan,
    }


def cc_score(df: pd.DataFrame) -> pd.DataFrame:
    """Gibt ticker, market, die fünf Faktoren (0-10), cc_score (0-10) und cc_rang je Markt zurück."""
    out = df[["ticker", "market"]].copy()
    have = pd.Series(0, index=df.index)
    for metric, (_, higher) in CC_METRICS.items():
        col = pd.to_numeric(df[metric], errors="coerce") if metric in df else pd.Series(np.nan, index=df.index)
        have += col.notna().astype(int)
        out[f"cc_p_{metric}"] = _pct_rank(col, higher) / 10  # ganzes Universum, 0-10, Lücke = 5
    for f in CC_FACTORS:
        cols = [f"cc_p_{m}" for m, (fac, _) in CC_METRICS.items() if fac == f]
        out[f] = out[cols].mean(axis=1)
    # Bewertung „eingeordnet nach Wachstum“: Teuer ist, wer teurer ist, als sein Wachstum erwarten lässt.
    roh, w = out["cc_bewertung"], out["cc_wachstum"]
    if w.std() > 0:
        steigung = np.polyfit(w, roh, 1)
        rest = roh - np.polyval(steigung, w)
        out["cc_bewertung"] = _pct_rank(rest, True) / 10
    for f in CC_FACTORS:
        out[f] = out[f].round(2)
    total = (out["cc_qualitaet"] + out["cc_wachstum"] + out["cc_momentum"]
             + (10 - out["cc_risiko"]) + (10 - out["cc_bewertung"])) / 5
    out["cc_score"] = total.where(have >= CC_MIN_DATA).round(2)
    out["cc_rang"] = out.groupby("market")["cc_score"].rank(ascending=False, method="min")
    return out[["ticker", "market", *CC_FACTORS, "cc_score", "cc_rang"]]
