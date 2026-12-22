"""Faktor-Ranking in drei wählbaren Profilen, getrennt nach Markt (DE/US).

Säulen:
- Bewertung:   EBITDA/Unternehmenswert, Free-Cashflow-Rendite, Gewinnrendite; Banken/Versicherer: Gewinnrendite, Buchwertrendite
- Qualität:    Bruttomarge, Kapitalrendite (ROA), niedrige Verschuldung; Banken/Versicherer: ROA, Eigenkapitalrendite
- Momentum:    12-Monats-Rendite ohne letzten Monat
- Risiko:      niedrige Schwankung (1 Jahr, täglich)
- Wachstum:    Umsatz-, Gewinn- und erwartetes Gewinnwachstum (nur Profil Offensiv)

Profile (Recherche 2026-12-03, reports/Robuste Faktoren und Datenquellen.md):
- Defensiv:    alle vier Säulen je 25 %. Schützt im Crash, kostet in Hausse-Phasen Rendite.
- Ausgewogen:  Bewertung, Qualität, Momentum je ein Drittel. Schwankung ist Bremse statt Belohnung:
               die volatilsten 15 % je Markt kommen nicht nach oben.
- Offensiv:    Momentum 40 %, Wachstum 30 %, Qualität 30 %. Schwankung wird zugelassen, aber nicht belohnt,
               denn die schwankungsreichsten Aktien schneiden historisch im Schnitt schlechter ab
               (Low-Volatility-/Lotterie-Effekt). Ausgeschlossen: volatilste 5 % und Verlustfirmen mit hoher Schwankung.

Rechenregeln (behebt die defensive Schlagseite der ersten Version):
- Bewertung und Qualität werden im Sektor verglichen, Momentum und Risiko marktweit (Branchen-Momentum bleibt erhalten).
- Jede Säule wird nach dem Mitteln erneut in Perzentile umgerechnet. Sonst bestimmt die Säule mit den wenigsten
  Kennzahlen (Risiko, eine Kennzahl) die Rangfolge, obwohl alle gleich gewichtet sind.
- Fehlende Kennzahlen bleiben Lücken. Eine Säule zählt, wenn mindestens die Hälfte ihrer Kennzahlen vorliegt,
  sonst neutral (50). Verluste und negatives Eigenkapital sind keine Lücken, sondern schlechte Werte.
- In allen Profilen kommt kein Wert mit schwachem Trend (Momentum-Perzentil unter 30) nach oben.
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
    "book_yield": ("bewertung", True),
    "gross_margin": ("qualitaet", True),
    "roa": ("qualitaet", True),
    "debt_to_equity": ("qualitaet", False),
    "roe": ("qualitaet", True),
    "mom_12_1": ("momentum", True),
    "volatility": ("risiko", False),
}
GROWTH_METRICS = ["revenue_growth", "earnings_growth", "eps_forward_growth"]
# Bei Banken und Versicherern sind EBITDA, freier Cashflow, Bruttomarge und Verschuldungsgrad nicht aussagekräftig
NOT_FOR_FIN = {"ebitda_ev", "fcf_yield", "gross_margin", "debt_to_equity"}
FIN_ONLY = {"book_yield", "roe"}
PILLARS = ["bewertung", "qualitaet", "momentum", "risiko"]
# Vergleichs-Score „Neu“ (seit 21.12.2026, läuft parallel, der bisherige Score bleibt maßgeblich):
# Qualität mit Bruttogewinn/Bilanzsumme statt Bruttomarge und mit der Aktienausgabe; Momentum zusätzlich mit
# den Revisionen der Gewinnschätzungen. Bewertung, Risiko, Gewichte und Ausschlüsse sind gleich.
NEU_QUALITAET = {"gp_assets": True, "roa": True, "debt_to_equity": False, "roe": True, "aktien_aenderung": False}
NEU_EINGABEN = ["gp_assets", "aktien_aenderung", "rev_90t", "rev_breite"]
SCORE_VERSION = "1.1"  # 1.1: Plausibilitätsprüfung der Eingaben (datencheck.py); Rechenregeln unverändert
SECTOR_RELATIVE = {"bewertung", "qualitaet"}
MIN_GROUP = 15  # kleinere Sektorgruppen werden marktweit verglichen
NEG_EQUITY_DE = 1e6  # negatives Eigenkapital zählt als höchster Verschuldungsgrad
MIN_MOMENTUM = 30  # darunter kommt ein Wert in keinem Profil nach oben

PROFILES: dict[str, dict] = {
    "defensiv": {"label": "Defensiv", "score": "score", "rang": "rang",
                 "gewichte": {"bewertung": 0.25, "qualitaet": 0.25, "momentum": 0.25, "risiko": 0.25}, "je_sektor": 2,
                 "text": "Bewertung, Qualität, Momentum und niedrige Schwankung je 25 %. Schützt im Crash, "
                         "bleibt in starken Aufwärtsphasen eher zurück."},
    "ausgewogen": {"label": "Ausgewogen", "score": "score_ausgewogen", "rang": "rang_ausgewogen",
                   "gewichte": {"bewertung": 1 / 3, "qualitaet": 1 / 3, "momentum": 1 / 3}, "max_volatil": 15, "je_sektor": 2,
                   "text": "Bewertung, Qualität und Momentum je ein Drittel. Schwankung wird nicht belohnt, "
                           "nur die volatilsten 15 % je Markt kommen nicht nach oben."},
    "offensiv": {"label": "Offensiv", "score": "score_offensiv", "rang": "rang_offensiv",
                 "gewichte": {"momentum": 0.40, "o_wachstum": 0.30, "qualitaet": 0.30}, "max_volatil": 5,
                 "verlust_volatil": 20, "je_sektor": 3,
                 "text": "Momentum 40 %, Wachstum 30 %, Qualität 30 %. Höheres Risiko, mehr Schwankung und Klumpen in "
                         "Wachstumsbranchen. Schwankung selbst wird nicht belohnt (stark schwankende Aktien schneiden "
                         "im Schnitt schlechter ab); ausgeschlossen sind die volatilsten 5 % und Verlustfirmen mit hoher "
                         "Schwankung."},
}


DEFAULT_PROFILE = "ausgewogen"
PILLAR_LABELS = {"bewertung": "Bew.", "qualitaet": "Qual.", "momentum": "Mom.", "risiko": "Risiko",
                 "o_wachstum": "Wachst."}


def profile_pillars(name: str) -> list[str]:
    """Säulen, die zu einem Profil angezeigt werden: seine gewichteten Säulen, Risiko immer dabei."""
    cols = list(PROFILES[name]["gewichte"])
    return cols + ([] if "risiko" in cols else ["risiko"])


def fin_kind(industry) -> str | None:
    """Banken und Versicherer werden getrennt und mit eigenen Kennzahlen verglichen (Yahoo-Branche)."""
    s = industry if isinstance(industry, str) else ""
    if s.startswith("Banks") or s == "Mortgage Finance":
        return "Banken"
    if s.startswith("Insurance") and "Broker" not in s:
        return "Versicherungen"
    return None


def fix_unit_jumps(close: pd.Series) -> pd.Series:
    """Yahoo wechselt bei Londoner Werten manchmal tageweise zwischen Pence und Pfund (Kurs springt um
    Faktor 100, z. B. Rosebank: Schwankung 9.900 %). Sprünge ab Faktor 30 werden als Einheitenfehler
    behandelt und auf die Einheit des letzten Kurses umgerechnet."""
    if len(close) < 2:
        return close
    step = np.log10(close / close.shift(1))
    k = np.where(step.abs() > 1.5, np.round(step / 2), 0)  # +1 = Sprung um Faktor 100 nach oben
    if not k.any():
        return close
    offset = pd.Series(np.cumsum(k), index=close.index)
    return close * 100.0 ** (offset.iloc[-1] - offset)


def price_metrics(close: pd.Series) -> dict[str, float]:
    """Momentum- und Risiko-Kennzahlen aus täglichen Schlusskursen (mind. ~1 Jahr)."""
    close = fix_unit_jumps(close.dropna())
    if len(close) < 200:
        return {"mom_12_1": math.nan, "near_52w_high": math.nan, "volatility": math.nan, "trend_200": math.nan}
    last = close.iloc[-1]
    month_ago = close.iloc[-22]
    year_ago = close.iloc[-253] if len(close) >= 253 else close.iloc[0]
    high_52w = close.iloc[-252:].max()
    rets = close.pct_change().iloc[-252:].dropna()
    return {
        "mom_12_1": month_ago / year_ago - 1,
        # nur noch im Chancen-Profil: misst in großen Aktien vor allem geringe Schwankung (ρ ≈ −0,6)
        "near_52w_high": last / high_52w,
        "volatility": float(rets.std() * np.sqrt(252)),
        # Risiko-Overlay, nicht Teil des Scores: Abstand zur 200-Tage-Linie
        "trend_200": last / close.iloc[-200:].mean() - 1,
    }


MINOR_UNITS = {"GBp": "GBP", "GBX": "GBP", "ZAc": "ZAR", "ILA": "ILS"}  # Kurs in Pence/Cent statt Pfund/Rand


def currencies(info: dict) -> tuple[str | None, str | None]:
    """(Abschlusswährung, Handelswährung in Haupteinheit). Shell: ('USD', 'GBP')."""
    trade = info.get("currency")
    trade = MINOR_UNITS.get(trade, trade)
    return info.get("financialCurrency") or trade, trade


def fundamental_metrics(info: dict, fx: float = 1.0) -> dict[str, float]:
    """Bewertungs- und Qualitätskennzahlen aus einem Yahoo-ähnlichen Info-Dict.

    Yahoo mischt Währungen (geprüft an Shell, AstraZeneca, HSBC, STMicro, Novo Nordisk, Dez. 2026):
    - Kurs in der Handelswährung, in London aber in Pence (GBp) statt Pfund.
    - Je-Aktie-Werte (Gewinn, Buchwert) und KGV in der Handelswährung (Haupteinheit), also stimmig.
    - Börsenwert in der Handelswährung, EBITDA, freier Cashflow, Schulden und Kasse aber in der
      Abschlusswährung. Yahoos Unternehmenswert ist bei abweichender Abschlusswährung unbrauchbar
      (ASML-ADR: 27 Billionen).
    fx rechnet 1 Einheit Abschlusswährung in Handelswährung um; bei gleicher Währung 1."""

    def num(key):
        v = info.get(key)
        return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else math.nan

    fin, trade = currencies(info)
    if not (isinstance(fx, (int, float)) and fx > 0):
        fx = 1.0 if fin == trade else math.nan
    mcap, pe = num("marketCap"), num("trailingPE")
    ebitda, fcf = num("ebitda") * fx, num("freeCashflow") * fx
    if fin == trade:
        ev = num("enterpriseValue")
    else:  # selbst rechnen: Börsenwert + (Schulden - Kasse) in Handelswährung
        debt, cash = num("totalDebt"), num("totalCash")
        ev = mcap + (np.nan_to_num(debt) - np.nan_to_num(cash)) * fx if not (math.isnan(debt) and math.isnan(cash)) else math.nan
    price = num("currentPrice")
    if not price > 0:
        price = num("regularMarketPrice")
    if info.get("currency") in MINOR_UNITS:
        price = price / 100  # Pence -> Pfund, passend zu Gewinn und Buchwert je Aktie
    eps, book, de = num("trailingEps"), num("bookValue"), num("debtToEquity")
    if pe > 0:
        earnings_yield = 1 / pe
    elif eps < 0 and price > 0:
        earnings_yield = eps / price  # Verlust: negative Gewinnrendite, landet hinten statt neutral
    else:
        earnings_yield = math.nan
    if math.isnan(de) and book < 0:
        de = NEG_EQUITY_DE  # negatives Eigenkapital: Yahoo liefert keinen Wert, wirtschaftlich höchste Verschuldung
    return {
        "ebitda_ev": ebitda / ev if ev and ev > 0 else math.nan,
        "fcf_yield": fcf / mcap if mcap and mcap > 0 else math.nan,
        "earnings_yield": earnings_yield,
        "book_yield": book / price if price > 0 and not math.isnan(book) else math.nan,
        "gross_margin": num("grossMargins"),
        "roa": num("returnOnAssets"),
        "debt_to_equity": de,
        "roe": num("returnOnEquity"),
        # Wachstum (Profil Offensiv und Chancen-Profil)
        "revenue_growth": num("revenueGrowth"),
        "earnings_growth": num("earningsGrowth"),
        "eps_forward_growth": num("forwardEps") / num("trailingEps") - 1 if num("trailingEps") > 0 else math.nan,
    }


def _pct_rank(s: pd.Series, higher_better: bool) -> pd.Series:
    r = s.rank(pct=True, ascending=higher_better) * 100
    return r.fillna(50.0)


def _pillar(pcts: pd.DataFrame, applicable: pd.DataFrame, market: pd.Series) -> pd.Series:
    """Mittel der vorhandenen Perzentile, erneut je Markt in Perzentile umgerechnet (gleiche Streuung je Säule).
    Weniger als die Hälfte der anwendbaren Kennzahlen vorhanden: neutral 50."""
    have = pcts.notna().sum(axis=1)
    need = np.ceil(applicable.sum(axis=1) / 2).clip(lower=1)
    raw = pcts.mean(axis=1).where(have >= need)
    return raw.groupby(market).rank(pct=True).mul(100).fillna(50.0)


def _rank_with_exclusion(score: pd.Series, excluded: pd.Series, market: pd.Series) -> pd.Series:
    """Rang je Markt; ausgeschlossene Werte stehen hinter allen anderen."""
    key = score.where(~excluded, score - 1000)
    return key.groupby(market).rank(ascending=False, method="first").astype(int)


def _neue_saeulen(out: pd.DataFrame, fin: pd.Series) -> None:
    """Qualität und Momentum des Vergleichs-Scores (NEU_QUALITAET), in out ergänzt."""
    nur_fin, nicht_fin = {"roe"}, {"gp_assets", "debt_to_equity"}
    pcts, applicable = {}, {}
    for metric, higher in NEU_QUALITAET.items():
        gilt = fin if metric in nur_fin else ~fin if metric in nicht_fin else pd.Series(True, index=out.index)
        pcts[metric] = out[metric].where(gilt).groupby([out["market"], out["vergleich"]]).rank(pct=True, ascending=higher) * 100
        applicable[metric] = gilt
    out["qualitaet_neu"] = _pillar(pd.DataFrame(pcts), pd.DataFrame(applicable), out["market"]).round(1)
    revision = pd.DataFrame({m: out[m].groupby(out["market"]).rank(pct=True) * 100
                             for m in ("rev_90t", "rev_breite")}).mean(axis=1)
    mom = pd.DataFrame({"preis": out["p_mom_12_1"], "revision": revision})
    out["momentum_neu"] = _pillar(mom, pd.DataFrame(True, index=out.index, columns=mom.columns),
                                  out["market"]).round(1)


def score(df: pd.DataFrame) -> pd.DataFrame:
    """Erwartet Spalten ticker, market, sector (optional industry) und die Kennzahlen aus METRICS.
    Gibt pro Aktie Säulenwerte und für jedes Profil Score (0-100) und Rang je Markt zurück."""
    out = df.copy()
    for m in [*METRICS, *GROWTH_METRICS, *NEU_EINGABEN]:
        if m not in out:
            out[m] = np.nan
    out["sector"] = out["sector"].fillna("Unbekannt")
    kind = out["industry"].map(fin_kind) if "industry" in out else pd.Series(None, index=out.index, dtype=object)
    fin = kind.notna()
    out.loc[fin, sorted(NOT_FOR_FIN)] = np.nan
    out.loc[~fin, sorted(FIN_ONLY)] = np.nan
    applicable = pd.DataFrame({m: (fin if m in FIN_ONLY else ~fin if m in NOT_FOR_FIN else True) for m in METRICS},
                              index=out.index)
    out["gruppe"] = kind.fillna(out["sector"])
    group_size = out.groupby(["market", "gruppe"])["ticker"].transform("size")
    out["vergleich"] = np.where(group_size >= MIN_GROUP, out["gruppe"], "(Markt)")

    for metric, (pillar, higher) in METRICS.items():
        keys = [out["market"], out["vergleich"]] if pillar in SECTOR_RELATIVE else [out["market"]]
        out[f"p_{metric}"] = out[metric].groupby(keys).rank(pct=True, ascending=higher) * 100
    for pillar in PILLARS:
        ms = [m for m, (p, _) in METRICS.items() if p == pillar]
        out[pillar] = _pillar(out[[f"p_{m}" for m in ms]], applicable[ms], out["market"]).round(1)
    g = pd.DataFrame({m: out[m].groupby(out["market"]).rank(pct=True) * 100 for m in GROWTH_METRICS})
    out["o_wachstum"] = _pillar(g, pd.DataFrame(True, index=out.index, columns=GROWTH_METRICS), out["market"]).round(1)

    _neue_saeulen(out, fin)
    weak_trend = out["momentum"] < MIN_MOMENTUM
    for name, prof in PROFILES.items():
        raw = sum(out[p] * w for p, w in prof["gewichte"].items())
        out[prof["score"]] = raw.round(1)
        reasons = pd.DataFrame({"schwacher Trend": weak_trend})
        if "max_volatil" in prof:
            reasons["sehr hohe Schwankung"] = out["risiko"] < prof["max_volatil"]
        if "verlust_volatil" in prof:
            reasons["Verlust bei hoher Schwankung"] = (out["roa"] < 0) & (out["risiko"] < prof["verlust_volatil"])
        excluded = reasons.any(axis=1)
        out[f"ax_{name}"] = [", ".join(c for c in reasons.columns if row[c]) for _, row in reasons.iterrows()]
        out[prof["rang"]] = _rank_with_exclusion(raw, excluded, out["market"])
        neu = sum(out[{"qualitaet": "qualitaet_neu", "momentum": "momentum_neu"}.get(p, p)] * w
                  for p, w in prof["gewichte"].items())
        out[f"neu_score_{name}"] = neu.round(1)
        out[f"neu_rang_{name}"] = _rank_with_exclusion(neu, excluded, out["market"])

    out["daten_luecken"] = (out[list(METRICS)].isna() & applicable).sum(axis=1)
    keep = ["ticker", "name", "market", "sector", *PILLARS, "o_wachstum",
            *[c for p in PROFILES.values() for c in (p["score"], p["rang"])], *[f"ax_{n}" for n in PROFILES],
            "daten_luecken", "trend_200", *METRICS, "near_52w_high", *GROWTH_METRICS,
            *NEU_EINGABEN, "qualitaet_neu", "momentum_neu",
            *[f"neu_{a}_{n}" for n in PROFILES for a in ("score", "rang")], "datenfehler"]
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
