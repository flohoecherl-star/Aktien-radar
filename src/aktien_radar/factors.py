"""Faktor-Ranking: vier gleichgewichtete Säulen, getrennt nach Markt (DE/US), sektorrelativ.

Säulen (laut Recherche am besten belegt):
- Bewertung:   EBITDA/Unternehmenswert, Free-Cashflow-Rendite, Gewinnrendite (1/KGV)
- Qualität:    Bruttomarge, Kapitalrendite (ROA), niedrige Verschuldung
- Momentum:    12-Monats-Rendite ohne letzten Monat, Nähe zum 52-Wochen-Hoch
- Risiko:      niedrige Schwankung (1 Jahr, täglich)

Jede Kennzahl wird innerhalb von Markt und Sektor in Perzentile (0-100) umgerechnet.
Fehlende Werte zählen neutral (50), damit Datenlücken eine Aktie weder heben noch versenken.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

# Kennzahl -> (Säule, True wenn höher besser)
METRICS: dict[str, tuple[str, bool]] = {
    "ebitda_ev": ("bewertung", True),
    "fcf_yield": ("bewertung", True),
    "earnings_yield": ("bewertung", True),
    "gross_margin": ("qualitaet", True),
    "roa": ("qualitaet", True),
    "debt_to_equity": ("qualitaet", False),
    "mom_12_1": ("momentum", True),
    "near_52w_high": ("momentum", True),
    "volatility": ("risiko", False),
}
PILLARS = ["bewertung", "qualitaet", "momentum", "risiko"]
MIN_GROUP = 8  # kleinere Sektorgruppen werden marktweit verglichen


def price_metrics(close: pd.Series) -> dict[str, float]:
    """Momentum- und Risiko-Kennzahlen aus täglichen Schlusskursen (mind. ~1 Jahr)."""
    close = close.dropna()
    if len(close) < 200:
        return {"mom_12_1": math.nan, "near_52w_high": math.nan, "volatility": math.nan, "trend_200": math.nan}
    last = close.iloc[-1]
    month_ago = close.iloc[-22]
    year_ago = close.iloc[-253] if len(close) >= 253 else close.iloc[0]
    high_52w = close.iloc[-252:].max()
    rets = close.pct_change().iloc[-252:].dropna()
    return {
        "mom_12_1": month_ago / year_ago - 1,
        "near_52w_high": last / high_52w,
        "volatility": float(rets.std() * np.sqrt(252)),
        # Risiko-Overlay, nicht Teil des Scores: Abstand zur 200-Tage-Linie
        "trend_200": last / close.iloc[-200:].mean() - 1,
    }


def fundamental_metrics(info: dict) -> dict[str, float]:
    """Bewertungs- und Qualitätskennzahlen aus einem Yahoo-ähnlichen Info-Dict."""

    def num(key):
        v = info.get(key)
        return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else math.nan

    ev, ebitda, mcap, fcf, pe = num("enterpriseValue"), num("ebitda"), num("marketCap"), num("freeCashflow"), num("trailingPE")
    return {
        "ebitda_ev": ebitda / ev if ev and ev > 0 else math.nan,
        "fcf_yield": fcf / mcap if mcap and mcap > 0 else math.nan,
        "earnings_yield": 1 / pe if pe and pe > 0 else math.nan,  # Verlustfirmen: Lücke, nicht Bestnote
        "gross_margin": num("grossMargins"),
        "roa": num("returnOnAssets"),
        "debt_to_equity": num("debtToEquity"),
        # für das Chancen-Profil
        "revenue_growth": num("revenueGrowth"),
        "earnings_growth": num("earningsGrowth"),
        "eps_forward_growth": num("forwardEps") / num("trailingEps") - 1 if num("trailingEps") > 0 else math.nan,
    }


def _pct_rank(s: pd.Series, higher_better: bool) -> pd.Series:
    r = s.rank(pct=True, ascending=higher_better) * 100
    return r.fillna(50.0)


def score(df: pd.DataFrame) -> pd.DataFrame:
    """Erwartet Spalten ticker, market, sector und die Kennzahlen aus METRICS.
    Gibt pro Aktie Säulenwerte, Gesamtscore (0-100) und Rang je Markt zurück."""
    out = df.copy()
    out["sector"] = out["sector"].fillna("Unbekannt")
    group_size = out.groupby(["market", "sector"])["ticker"].transform("size")
    out["vergleich"] = np.where(group_size >= MIN_GROUP, out["sector"], "(Markt)")
    for metric, (_, higher) in METRICS.items():
        col = out[metric] if metric in out else pd.Series(np.nan, index=out.index)
        out[f"p_{metric}"] = col.groupby([out["market"], out["vergleich"]]).transform(
            lambda s, h=higher: _pct_rank(s, h)
        )
    for pillar in PILLARS:
        cols = [f"p_{m}" for m, (p, _) in METRICS.items() if p == pillar]
        out[pillar] = out[cols].mean(axis=1).round(1)
    out["score"] = out[PILLARS].mean(axis=1).round(1)
    out["daten_luecken"] = df[list(METRICS)].isna().sum(axis=1) if set(METRICS) <= set(df) else len(METRICS)
    out["rang"] = out.groupby("market")["score"].rank(ascending=False, method="min").astype(int)
    keep = ["ticker", "name", "market", "sector", *PILLARS, "score", "rang", "daten_luecken", "trend_200", *METRICS]
    return out[[c for c in keep if c in out]].sort_values(["market", "rang"]).reset_index(drop=True)


# ---------------------------------------------------------------------------
# Zweites, getrenntes Profil „Chance“: Wo könnte am meisten Wachstum stecken?
#
# Belegt sind vor allem Momentum, Gewinnerwartungen (Revisionen/Gewinnüberraschungen) und
# F&E-Intensität (Chan, Lakonishok, Sougiannis 2001). NICHT belegt bzw. negativ: hohes
# Investitions- und Bilanzwachstum (Asset-Growth-/Investment-Effekt) und hohe Schwankung
# (Low-Volatility-/Lotterie-Effekt). Deshalb fließen Verschuldung und Schwankung nicht als
# Abzug ein, sondern werden als Warnmarke angezeigt. Das Profil ist riskanter als der Hauptscore
# und wird nie mit ihm vermischt.
# ---------------------------------------------------------------------------
CHANCE_METRICS: dict[str, str] = {
    "revenue_growth": "wachstum",
    "earnings_growth": "wachstum",
    "eps_forward_growth": "erwartung",
    "mom_12_1": "trend",
    "near_52w_high": "trend",
    "rd_intensity": "innovation",
}
CHANCE_PILLARS = ["wachstum", "erwartung", "trend", "innovation"]
CHANCE_MIN_DATA = 4  # so viele der 6 Kennzahlen müssen vorhanden sein
RISK_FLAG_PCT = 80  # oberste 20 % bei Verschuldung oder Schwankung gelten als Warnmarke


def chance_score(df: pd.DataFrame) -> pd.DataFrame:
    """Chancen-Score 0-100 je Markt (marktweit, nicht sektorrelativ, damit Wachstumsbranchen sichtbar bleiben).
    Gibt ticker, market, Säulen, chance, chance_rang (nur bei genug Daten), Warnmarken zurück."""
    out = df[["ticker", "market"]].copy()
    have = pd.Series(0, index=df.index)
    for metric in CHANCE_METRICS:
        col = df[metric] if metric in df else pd.Series(np.nan, index=df.index)
        have += col.notna().astype(int)
        out[f"c_{metric}"] = col.groupby(df["market"]).transform(lambda s: _pct_rank(s, True))
    for pillar in CHANCE_PILLARS:
        cols = [f"c_{m}" for m, p in CHANCE_METRICS.items() if p == pillar]
        out[pillar] = out[cols].mean(axis=1).round(1)
    out["chance"] = out[CHANCE_PILLARS].mean(axis=1).round(1)
    out["chance_daten"] = have
    ok = have >= CHANCE_MIN_DATA
    out.loc[~ok, "chance"] = np.nan
    out["chance_rang"] = out.groupby("market")["chance"].rank(ascending=False, method="min")

    def flag(metric):
        col = df[metric] if metric in df else pd.Series(np.nan, index=df.index)
        return col.groupby(df["market"]).rank(pct=True) * 100 >= RISK_FLAG_PCT

    debt, vol = flag("debt_to_equity"), flag("volatility")
    out["risiko_marken"] = [", ".join(m for m, f in (("hohe Schulden", d), ("hohe Schwankung", v)) if f)
                            for d, v in zip(debt, vol)]
    keep = ["ticker", "market", *CHANCE_PILLARS, "chance", "chance_rang", "chance_daten", "risiko_marken"]
    return out[keep]
