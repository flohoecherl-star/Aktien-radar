"""Sektor-Performance: eigene Sektor-Indizes je Markt, Basis 100. Aufruf läuft im Ranking mit (rank.run).

Methode (Begründung im PR und in README.md):
- Quelle ist das eigene Universum mit der Yahoo-Branche, nicht Sektor-ETFs. So passen die Sektoren genau zu den
  Sektoren der Rangliste, es gibt sie für jeden Markt (für DAX/MDAX/SDAX gibt es keine Sektor-ETFs) und es
  braucht keinen zusätzlichen Kursabruf: die Kurse lädt das Ranking ohnehin.
- Gleichgewichtet (Standard): Index = Durchschnitt der Kursentwicklung aller Aktien des Sektors seit dem
  Startdatum (kaufen und halten, nicht täglich neu gewichtet). Endwert = Rendite der durchschnittlichen Aktie.
  Antwort auf „läuft die Breite des Sektors?“, unabhängig von ein, zwei Schwergewichten.
- Nach Börsenwert: Gewicht am Startdatum = heutiger Börsenwert in Euro zurückgerechnet auf das Startdatum
  (Börsenwert heute × Kurs Start / Kurs heute; Aktienzahl als konstant angenommen). Kein Blick in die Zukunft,
  bildet ab, was ein Sektor-ETF zeigen würde.
- Währung: „in Euro“ rechnet jede Kursreihe mit dem Tageskurs EUR/Fremdwährung um (Sicht eines Anlegers in Euro,
  Märkte untereinander vergleichbar). „Ohne Währungseffekt“ nimmt die Kursentwicklung in Heimatwährung.
- Kurse sind dividendenbereinigt (yfinance auto_adjust), es zählen nur abgeschlossene Handelstage vor dem Lauftag
  (um 6:34 Uhr laufen in Hongkong und Australien noch Sitzungen).
- Sektoren mit weniger als MIN_WERTE Aktien je Markt werden nicht gezeigt (ein Wert allein ist kein Sektor).
- Grenze: Universum = heutige Indexmitglieder. Firmen, die im Zeitraum aus dem Index gefallen sind, fehlen; das
  schönt schwache Sektoren über ein Jahr leicht (Survivorship), über 90 Tage kaum.

Kein Teil des Scores: Das Momentum der Rangliste wird marktweit gerankt und enthält das Branchen-Momentum schon
(Moskowitz/Grinblatt 1999). Ein zusätzlicher Sektor-Faktor würde es doppelt zählen. Die Werte werden aber täglich
gespeichert (Tabelle sektor_performance), damit sich später prüfen lässt, ob sie etwas vorhersagen.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, timedelta

import numpy as np
import pandas as pd

from .config import DATA_DIR, MARKETS
from .factors import MINOR_UNITS, fix_unit_jumps

log = logging.getLogger("aktien_radar")

WEB_PATH = DATA_DIR / "web" / "sektoren.json"
FENSTER = {"1M": 30, "3M": 90, "1J": 365}  # Kalendertage
MIN_WERTE = 5
GESAMT = "_gesamt"  # Vergleichslinie: alle Aktien des Marktes
ALLE = "ALL"
MIN_ABDECKUNG = 0.5  # ein Tag zählt, wenn mindestens die Hälfte der Aktien eines Marktes einen Kurs hat
MAX_ALT_TAGE = 7  # Kursreihen, die so viele Tage vor dem Stichtag enden, gelten als veraltet
MIN_BOERSENWERT_ANTEIL = 0.8  # „nach Börsenwert“ nur, wenn für so viele Aktien des Sektors ein Börsenwert vorliegt
SUFFIX_WAEHRUNG = {"L": "GBP", "SW": "CHF", "ST": "SEK", "CO": "DKK", "OL": "NOK", "WA": "PLN",
                   "TO": "CAD", "AX": "AUD", "HK": "HKD"}  # alle übrigen europäischen Börsen: Euro
SEKTOR_DE = {
    "Technology": "Technologie", "Healthcare": "Gesundheit", "Financial Services": "Finanzen",
    "Consumer Cyclical": "Zyklischer Konsum", "Consumer Defensive": "Defensiver Konsum", "Industrials": "Industrie",
    "Basic Materials": "Grundstoffe", "Energy": "Energie", "Utilities": "Versorger", "Real Estate": "Immobilien",
    "Communication Services": "Kommunikation",
}


def waehrung(ticker: str, market: str, info_currency=None) -> str:
    """Handelswährung (Haupteinheit). Yahoo-Angabe zuerst, sonst aus Markt und Börsenkürzel."""
    if isinstance(info_currency, str) and info_currency.strip():
        return MINOR_UNITS.get(info_currency, info_currency).upper()
    if market == "DE":
        return "EUR"
    if market == "US":
        return "USD"
    suffix = ticker.rsplit(".", 1)[-1] if "." in ticker else ""
    return SUFFIX_WAEHRUNG.get(suffix, "EUR")


def _bereinigen(prices: pd.DataFrame, bis: date) -> pd.DataFrame:
    """Nur abgeschlossene Tage vor dem Lauftag, Pence/Pfund-Sprünge repariert, letzte ~13 Monate."""
    p = prices.copy()
    p.index = pd.to_datetime(p.index).tz_localize(None) if getattr(p.index, "tz", None) else pd.to_datetime(p.index)
    p.index = p.index.normalize()
    p = p[~p.index.duplicated(keep="last")].sort_index()
    p = p[(p.index < pd.Timestamp(bis)) & (p.index >= pd.Timestamp(bis) - pd.Timedelta(days=400))]
    out = {}
    for col in p.columns:
        s = p[col].dropna()
        s = s[s > 0]
        if len(s) >= 2:
            out[col] = fix_unit_jumps(s)
    return pd.DataFrame(out).reindex(p.index)


def _marktkurse(raw: pd.DataFrame) -> pd.DataFrame:
    """Handelstage des Marktes (genug Kurse), Lücken bis 5 Tage aufgefüllt, veraltete Reihen entfernt."""
    if raw.empty:
        return raw
    tage = raw.notna().sum(axis=1) >= max(1, MIN_ABDECKUNG * raw.shape[1])
    df = raw.loc[tage]
    if df.empty:
        return df
    stichtag = df.index[-1]
    letzte = df.apply(lambda s: s.last_valid_index())
    frisch = letzte.notna() & (letzte >= stichtag - pd.Timedelta(days=MAX_ALT_TAGE))
    return df.loc[:, frisch].ffill(limit=5)


def _fx_faktor(fx: pd.DataFrame, cur: pd.Series, index: pd.DatetimeIndex) -> pd.DataFrame:
    """Je Aktie und Tag: Einheiten Heimatwährung pro Euro (1 bei Euro). Währung ohne Wechselkurs -> NaN."""
    if fx.empty:
        fx = pd.DataFrame(index=index)
    fx = fx.copy()
    fx.index = pd.to_datetime(fx.index)
    if fx.index.tz is not None:
        fx.index = fx.index.tz_localize(None)
    fx.index = fx.index.normalize()
    fx = fx[~fx.index.duplicated(keep="last")].sort_index()
    fx = fx.reindex(fx.index.union(index)).ffill().reindex(index)
    cols = {}
    for sym, c in cur.items():
        cols[sym] = pd.Series(1.0, index=index) if c == "EUR" else (
            fx[c] if c in fx else pd.Series(np.nan, index=index))
    return pd.DataFrame(cols, index=index)


def _gewichte(mcap_eur: pd.Series, rel_eur_ende: pd.Series) -> pd.Series:
    """Börsenwert am Startdatum = heute / Kursentwicklung seither (Aktienzahl konstant)."""
    w = mcap_eur / rel_eur_ende
    return w.where(w > 0)


def _index(rel: pd.DataFrame, w: pd.Series | None) -> pd.Series:
    if w is None:
        return rel.mean(axis=1) * 100
    w = w.dropna()
    w = w[w.index.isin(rel.columns)]
    if w.empty or w.sum() <= 0:
        return pd.Series(np.nan, index=rel.index)
    return (rel[w.index] * (w / w.sum())).sum(axis=1) * 100


def _cap_ok(w: pd.Series) -> bool:
    """Ohne Börsenwert fällt eine Aktie aus der Gewichtung; fehlen zu viele, bestimmt der Rest den Sektor (im Test:
    Moderna mit 44 % in US-Gesundheit, weil die Großen fehlten). Dann gibt es die Variante für diesen Sektor nicht."""
    return w.notna().sum() >= max(MIN_WERTE, MIN_BOERSENWERT_ANTEIL * len(w))


def _r(v, n=2):
    return None if v is None or not np.isfinite(v) else round(float(v), n)


def firmen_anteil(meta: pd.DataFrame) -> pd.Series:
    """Mehrere Aktiengattungen einer Firma (Alphabet A und C, Fox, News Corp) zählen zusammen wie eine Firma:
    je Gattung 1/k. Yahoo meldet bei jeder Gattung den Börsenwert der ganzen Firma; ohne diese Korrektur
    stünde Alphabet in Kommunikation USA doppelt im Index."""
    namen = meta["name"].fillna("").astype(str) if "name" in meta else pd.Series("", index=meta.index)
    basis = namen.str.replace(r"\s*\((Class|Series)\s+\w+\)\s*$", "", regex=True, flags=re.I).str.strip()
    basis = basis.where(basis != "", pd.Series(meta.index, index=meta.index))
    k = basis.groupby([meta["market"], basis]).transform("size")
    return 1.0 / k


def markt_berechnen(lok: pd.DataFrame, eur: pd.DataFrame, sektor: pd.Series, mcap_eur: pd.Series,
                    namen: dict[str, str], anteil: pd.Series | None = None) -> dict | None:
    """Sektor-Indizes eines Marktes. lok/eur: Kurse (Tage x Symbole) in Heimatwährung bzw. Euro, gleiche Form.
    anteil: Gewicht je Aktie innerhalb ihrer Firma (1, bei k Aktiengattungen 1/k)."""
    if lok.empty or len(lok) < 3:
        return None
    anteil = (anteil if anteil is not None else pd.Series(1.0, index=lok.columns)).reindex(lok.columns).fillna(1.0)
    mcap_eur = mcap_eur * anteil
    stichtag = lok.index[-1]
    gruppen = {s: list(g.index) for s, g in sektor[sektor.index.isin(lok.columns)].groupby(sektor)}
    gruppen = {s: c for s, c in gruppen.items() if s and s != "Unbekannt"}
    gross = {s: c for s, c in gruppen.items() if len(c) >= MIN_WERTE}
    klein = {s: len(c) for s, c in gruppen.items() if len(c) < MIN_WERTE}
    alle = [c for cs in gross.values() for c in cs]
    if not alle:
        return None
    gruppen_mit_gesamt = {**gross, GESAMT: alle}

    fenster_out: dict[str, dict] = {}
    for key, tage in FENSTER.items():
        vor = lok.index[lok.index <= stichtag - pd.Timedelta(days=tage)]
        start = vor[-1] if len(vor) else lok.index[0]
        sub_l, sub_e = lok.loc[start:], eur.loc[start:]
        ok = sub_l.iloc[0].notna() & sub_e.iloc[0].notna() & sub_l.iloc[-1].notna() & sub_e.iloc[-1].notna()
        sub_l, sub_e = sub_l.loc[:, ok].ffill(), sub_e.loc[:, ok].ffill()
        rel_l, rel_e = sub_l / sub_l.iloc[0], sub_e / sub_e.iloc[0]
        w_cap = _gewichte(mcap_eur.reindex(rel_e.columns), rel_e.iloc[-1])
        w_eq = anteil.reindex(rel_e.columns)
        reihen = {}
        for s, cols in gruppen_mit_gesamt.items():
            cols = [c for c in cols if c in rel_l.columns]
            if len(cols) < MIN_WERTE:
                continue
            v = {}
            for gew, w in (("eq", w_eq.reindex(cols)), ("cap", w_cap.reindex(cols))):
                if gew == "cap" and not _cap_ok(w):
                    continue
                v[gew] = {"eur": [_r(x) for x in _index(rel_e[cols], w)],
                          "lok": [_r(x) for x in _index(rel_l[cols], w)]}
            reihen[s] = v
        fenster_out[key] = {"d": [d.strftime("%Y-%m-%d") for d in sub_l.index], "s": reihen}

    # Letzter Tag: Durchschnitt der Tagesveränderungen (gleichgewichtet) bzw. nach Börsenwert vom Vortag
    t1_l = (lok.iloc[-1] / lok.iloc[-2] - 1) if len(lok) >= 2 else pd.Series(dtype=float)
    t1_e = (eur.iloc[-1] / eur.iloc[-2] - 1) if len(eur) >= 2 else pd.Series(dtype=float)
    w_vortag = mcap_eur.reindex(lok.columns) / (1 + t1_e.reindex(lok.columns))
    sektoren = {}
    for s, cols in gruppen_mit_gesamt.items():
        werte = {}
        for gew in ("eq", "cap"):
            w = anteil.reindex(cols) if gew == "eq" else w_vortag.reindex(cols)
            if gew == "cap" and not _cap_ok(w):
                continue
            werte[gew] = {}
            for cur, t1 in (("eur", t1_e), ("lok", t1_l)):
                x = t1.reindex(cols)
                ok = x.notna() & w.notna() & (w > 0)
                werte[gew][cur] = _r((x[ok] * w[ok]).sum() / w[ok].sum() * 100, 2) if ok.any() else None
        mc = mcap_eur.reindex(cols).dropna()
        top = ([namen.get(mc.idxmax(), mc.idxmax()), _r(mc.max() / mc.sum(), 3)]
               if "cap" in werte and len(mc) and mc.sum() > 0 else None)
        sektoren[s] = {"n": int(round(anteil.reindex(cols).sum())), "nc": int(mc.size), "t1": werte, "top": top}
    return {"datum": stichtag.strftime("%Y-%m-%d"), "fenster": fenster_out, "sektoren": sektoren,
            "klein": klein, "fremdwaehrung": bool((lok.columns.size > 0) and not lok.equals(eur))}


def berechnen(prices: pd.DataFrame, meta: pd.DataFrame, fx: pd.DataFrame, bis: date) -> dict:
    """prices: Schlusskurse (Tage x Yahoo-Symbole). meta: Spalten symbol, market, sector, currency, market_cap
    (Börsenwert in Handelswährung, Haupteinheit), name. fx: Einheiten Fremdwährung pro Euro (Spalte = Währung)."""
    meta = meta.drop_duplicates("symbol").set_index("symbol")
    meta = meta[meta.index.isin(prices.columns)]
    p = _bereinigen(prices[list(meta.index)], bis)
    namen = meta["name"].fillna(pd.Series(meta.index, index=meta.index)).to_dict() if "name" in meta else {}
    anteil = firmen_anteil(meta)
    maerkte: dict[str, dict] = {}
    teile_l, teile_e = [], []
    fx_letzt = None
    for markt in MARKETS:
        syms = [s for s in meta.index[meta["market"] == markt] if s in p.columns]
        lok = _marktkurse(p[syms]) if syms else pd.DataFrame()
        if lok.empty:
            continue
        cur = meta.loc[lok.columns, "currency"]
        faktor = _fx_faktor(fx, cur, lok.index)
        # Fehlt ein Wechselkurs (Yahoo gestört), bleibt der Markt sichtbar: diese Aktien gehen ohne Umrechnung ein,
        # die Seite und das Briefing sagen das dazu. Besser als ein ganzer Markt, der stillschweigend fehlt.
        ohne_fx = sorted(set(cur[faktor.isna().all()]))
        faktor = faktor.fillna(1.0)
        eur = lok / faktor
        fx_letzt = faktor.iloc[-1]
        mcap_eur = pd.to_numeric(meta.loc[lok.columns, "market_cap"], errors="coerce") / fx_letzt.reindex(lok.columns)
        erg = markt_berechnen(lok, eur, meta.loc[lok.columns, "sector"], mcap_eur, namen, anteil)
        if erg:
            erg["ohne_fx"] = ohne_fx
            maerkte[markt] = erg
            teile_l.append(lok)
            teile_e.append(eur)
    if teile_l:  # alle Märkte zusammen (nur sinnvoll in Euro, „ohne Währungseffekt“ = Durchschnitt der Heimatrenditen)
        lok = pd.concat(teile_l, axis=1).sort_index().ffill(limit=5)
        eur = pd.concat(teile_e, axis=1).sort_index().ffill(limit=5)
        faktor = _fx_faktor(fx, meta.loc[lok.columns, "currency"], lok.index).fillna(1.0)
        mcap_eur = pd.to_numeric(meta.loc[lok.columns, "market_cap"], errors="coerce") / faktor.iloc[-1]
        erg = markt_berechnen(lok, eur, meta.loc[lok.columns, "sector"], mcap_eur, namen, anteil)
        if erg:
            erg["ohne_fx"] = sorted({c for m in maerkte.values() for c in m.get("ohne_fx", [])})
            maerkte[ALLE] = erg
    for m in maerkte.values():  # nur Euro-Aktien: „ohne Währungseffekt“ wäre identisch, spart ein Drittel der Datei
        if not m["fremdwaehrung"]:
            _ohne_lok(m)
    return {"erstellt": bis.isoformat(), "min_werte": MIN_WERTE, "sektor_de": SEKTOR_DE, "maerkte": maerkte}


def _ohne_lok(m: dict) -> None:
    for f in m["fenster"].values():
        for g in f["s"].values():
            for v in g.values():
                v.pop("lok", None)
    for info in m["sektoren"].values():
        for v in info["t1"].values():
            v.pop("lok", None)


def zusammenfassung(daten: dict) -> list[dict]:
    """Eine Zeile je Markt, Sektor, Gewichtung und Währung mit den Veränderungen in Prozent (für die Datenbank)."""
    rows = []
    for markt, m in daten["maerkte"].items():
        for s, info in m["sektoren"].items():
            for gew, t1 in info["t1"].items():
                for cur, v1 in t1.items():
                    row = {"market": markt, "sektor": s, "gewichtung": gew, "waehrung": cur, "n": info["n"],
                           "stand": m["datum"], "chg_1t": v1}
                    for key in FENSTER:
                        reihe = m["fenster"][key]["s"].get(s, {}).get(gew, {}).get(cur)
                        row[f"chg_{key.lower()}"] = _r(reihe[-1] - 100) if reihe and reihe[-1] is not None else None
                    rows.append(row)
    return rows


def run(prices: pd.DataFrame, metrics: pd.DataFrame, today: date | None = None) -> dict | None:
    """Berechnet die Sektor-Indizes aus den Kursen des Rankings, schreibt data/web/sektoren.json und die
    Tabelle sektor_performance. metrics braucht ticker, market, name, sector, currency, market_cap."""
    from . import db
    from .sources import yahoo

    today = today or date.today()
    meta = metrics[["ticker", "market", "name", "sector"]].copy()
    meta["symbol"] = [yahoo.yahoo_symbol(t, m) for t, m in zip(meta["ticker"], meta["market"])]
    info_cur = metrics["currency"] if "currency" in metrics else pd.Series(None, index=metrics.index)
    meta["currency"] = [waehrung(t, m, c) for t, m, c in zip(meta["ticker"], meta["market"], info_cur)]
    meta["market_cap"] = metrics["market_cap"] if "market_cap" in metrics else np.nan
    fremd = sorted(set(meta["currency"]) - {"EUR"})
    fx = yahoo.fetch_fx_history(fremd, start=today - timedelta(days=420))
    fehlend = [c for c in fremd if c not in fx]
    if fehlend:
        log.warning("Keine Wechselkurse für %s: diese Aktien gehen ohne Euro-Umrechnung ein", ", ".join(fehlend))
    daten = berechnen(prices, meta, fx, today)
    if not daten["maerkte"]:
        log.error("Sektor-Performance: keine Daten")
        return None
    WEB_PATH.parent.mkdir(parents=True, exist_ok=True)
    WEB_PATH.write_text(json.dumps(daten, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    with db.connect() as conn:
        db.save_sektoren(conn, today.isoformat(), zusammenfassung(daten))
    log.info("Sektor-Performance: %s", ", ".join(f"{m} {len(d['sektoren']) - 1} Sektoren"
                                                  for m, d in daten["maerkte"].items()))
    return daten
