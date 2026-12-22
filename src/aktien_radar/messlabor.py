"""Messlabor: Sagen die Scores etwas über die spätere Kursentwicklung? Aufruf: python -m aktien_radar.messlabor

Für jeden gespeicherten Wochenlauf wird nach 1, 3, 6 und 12 Monaten verglichen:
- Rang-IC (Spearman): Rangkorrelation zwischen Signal am Lauftag und Rendite danach, je Markt. 0 = kein
  Zusammenhang, 0,05 wäre für ein einzelnes Signal schon viel, negativ = das Signal lag falsch herum.
- Spitze minus Markt: mittlere Rendite der 20 höchsten Werte minus Mittel aller Aktien des Markts.

Regeln, damit nichts schöngerechnet wird:
- Nur das, was am Lauftag gespeichert wurde (Tabelle rankings), Kauf zum Schlusskurs des Lauftags.
- Ein Lauf je Kalenderwoche. Ergebnisse erst, wenn der Zeitraum ganz abgelaufen ist.
- t-Wert nur aus Zeiträumen, die sich nicht überlappen, und erst ab 12 davon.
- Kurse in Euro mit Dividenden. Firmen, für die es später keinen Kurs mehr gibt (Übernahme, Insolvenz), fehlen:
  Das verzerrt die Messung leicht und wird mit angezeigt (Spalte abdeckung).
"""

from __future__ import annotations

import json
import logging
import math
import sys
from datetime import date, timedelta

import numpy as np
import pandas as pd

from . import db
from .collect import setup_logging
from .config import DATA_DIR, MARKETS
from .depot import bereinigen, in_euro, symbol, waehrung, wochen_erste

log = logging.getLogger("aktien_radar")
WEB_PATH = DATA_DIR / "web" / "messlabor.json"

HORIZONTE = (1, 3, 6, 12)  # Monate
MIN_AKTIEN = 30            # je Markt und Lauf
TOP = 20
MIN_T = 12                 # nicht überlappende Zeiträume

# (Schlüssel, Spalte in rankings, Vorzeichen, Bezeichnung, Gruppe)
SIGNALE = [
    ("score", "score", 1, "Score Defensiv", "Score"),
    ("score_ausgewogen", "score_ausgewogen", 1, "Score Ausgewogen", "Score"),
    ("score_offensiv", "score_offensiv", 1, "Score Offensiv", "Score"),
    ("neu_defensiv", "neu_score_defensiv", 1, "Neu Defensiv", "Vergleichs-Score"),
    ("neu_ausgewogen", "neu_score_ausgewogen", 1, "Neu Ausgewogen", "Vergleichs-Score"),
    ("neu_offensiv", "neu_score_offensiv", 1, "Neu Offensiv", "Vergleichs-Score"),
    ("bewertung", "bewertung", 1, "Bewertung", "Säule"),
    ("qualitaet", "qualitaet", 1, "Qualität", "Säule"),
    ("momentum", "momentum", 1, "Momentum", "Säule"),
    ("risiko", "risiko", 1, "Niedrige Schwankung", "Säule"),
    ("gp_assets", "gp_assets", 1, "Bruttogewinn/Bilanzsumme", "Neue Kennzahl"),
    ("aktien_aenderung", "aktien_aenderung", -1, "Wenig neue Aktien", "Neue Kennzahl"),
    ("rev_90t", "rev_90t", 1, "Schätzungen angehoben (90 Tage)", "Neue Kennzahl"),
    ("rev_breite", "rev_breite", 1, "Mehr Anhebungen als Senkungen", "Neue Kennzahl"),
]


def lauftage(rankings: pd.DataFrame) -> list[str]:
    return wochen_erste(sorted(rankings["datum"].unique()))


def vorwaerts(kurse: pd.DataFrame, datum: str, monate: int, heute: date) -> pd.Series | None:
    """Rendite je Spalte vom ersten Schlusskurs ab datum bis zum ersten ab datum + monate. None, wenn noch offen."""
    ende = pd.Timestamp(datum) + pd.DateOffset(months=monate)
    if ende >= pd.Timestamp(heute) or kurse.empty:
        return None
    a, b = kurse.index.searchsorted(pd.Timestamp(datum)), kurse.index.searchsorted(ende)
    if b >= len(kurse.index) or a >= b:
        return None
    F = kurse.ffill(limit=5)
    r = F.iloc[b] / F.iloc[a] - 1
    return r.where(r.between(-0.99, 10))  # darüber hinaus: fast sicher Datenfehler


def _ic(signal: pd.Series, rendite: pd.Series) -> float | None:
    paar = pd.concat([signal, rendite], axis=1, keys=["s", "r"]).dropna()
    if len(paar) < MIN_AKTIEN or paar["s"].nunique() < 5:
        return None
    v = paar["s"].rank().corr(paar["r"].rank())
    return None if pd.isna(v) else float(v)


def _getrennt(daten: list[str], monate: int) -> list[str]:
    """Lauftage, deren Zeiträume sich nicht überlappen."""
    out: list[str] = []
    for d in sorted(daten):
        if not out or pd.Timestamp(d) >= pd.Timestamp(out[-1]) + pd.DateOffset(months=monate) - pd.Timedelta(days=4):
            out.append(d)
    return out


def auswerten(rankings: pd.DataFrame, kurse: pd.DataFrame, heute: date) -> dict:
    """rankings: Zeilen der Tabelle rankings. kurse: Euro-Kurse, Spalten "Markt:Ticker"."""
    tage = lauftage(rankings)
    ergebnisse = {}
    for h in HORIZONTE:
        ics: dict[str, dict[str, dict[str, float]]] = {s[0]: {} for s in SIGNALE}   # signal -> datum -> markt -> ic
        spreads: dict[str, dict[str, list[float]]] = {s[0]: {} for s in SIGNALE}
        fertig, abdeckung = [], []
        for d in tage:
            r = vorwaerts(kurse, d, h, heute)
            if r is None:
                continue
            tag = rankings[rankings["datum"] == d]
            fertig.append(d)
            for market in MARKETS:
                m = tag[tag["market"] == market]
                if m.empty:
                    continue
                ren = pd.Series(r.reindex([f"{market}:{t}" for t in m["ticker"]]).to_numpy(), index=m["ticker"])
                abdeckung.append(float(ren.notna().mean()))
                for key, col, vz, *_ in SIGNALE:
                    if col not in m or m[col].isna().all():
                        continue
                    sig = pd.Series(pd.to_numeric(m[col], errors="coerce").to_numpy() * vz, index=m["ticker"])
                    ic = _ic(sig, ren)
                    if ic is None:
                        continue
                    ics[key].setdefault(d, {})[market] = ic
                    top = sig[ren.notna()].dropna().nlargest(TOP).index
                    if len(top) == TOP:
                        spreads[key].setdefault(d, []).append(float(ren[top].mean() - ren.mean()))
        signale = {}
        for key, *_ in SIGNALE:
            je_tag = {d: float(np.mean(list(v.values()))) for d, v in ics[key].items()}
            if not je_tag:
                continue
            maerkte: dict[str, list[float]] = {}
            for v in ics[key].values():
                for market, x in v.items():
                    maerkte.setdefault(market, []).append(x)
            eintrag = {"ic": round(float(np.mean(list(je_tag.values()))), 4), "n": len(je_tag),
                       "maerkte": {m: round(float(np.mean(x)), 4) for m, x in maerkte.items()}}
            if spreads[key]:
                eintrag["spread"] = round(float(np.mean([np.mean(v) for v in spreads[key].values()])), 4)
            frei = [je_tag[d] for d in _getrennt(list(je_tag), h)]
            eintrag["n_getrennt"] = len(frei)
            if len(frei) >= MIN_T and np.std(frei, ddof=1) > 0:
                eintrag["t"] = round(float(np.mean(frei) / np.std(frei, ddof=1) * math.sqrt(len(frei))), 2)
            signale[key] = eintrag
        naechste = None
        if not fertig and tage:
            ende = (pd.Timestamp(tage[0]) + pd.DateOffset(months=h)).date()
            naechste = (ende + timedelta(days=1 + (6 - ende.weekday()) % 7)).isoformat()  # Montag danach
        ergebnisse[str(h)] = {"laeufe": len(fertig), "signale": signale, "erste_messung": naechste,
                              "abdeckung": round(float(np.mean(abdeckung)), 3) if abdeckung else None}
    return {"stand": heute.isoformat(), "start": tage[0] if tage else None, "wochen": len(tage),
            "signale": [{"key": k, "label": label, "gruppe": g} for k, _, _, label, g in SIGNALE],
            "ergebnisse": ergebnisse, "top": TOP}


def kurse_laden(rankings: pd.DataFrame, heute: date) -> pd.DataFrame:
    """Euro-Kurse aller je bewerteten Aktien ab kurz vor dem ersten Lauf, auch ausgeschiedener."""
    from .sources import yahoo

    ab = date.fromisoformat(min(rankings["datum"])) - timedelta(days=10)
    paare = sorted({(t, m) for t, m in zip(rankings["ticker"], rankings["market"])})
    sym = {symbol(t, m): (t, m) for t, m in paare}
    roh = bereinigen(yahoo.fetch_prices(list(sym), start=ab), heute)
    cur = {s: waehrung(t, m) for s, (t, m) in sym.items()}
    codes = sorted({c for c in cur.values() if c != "EUR"})
    fx = yahoo.fetch_fx_history(codes, ab) if codes else pd.DataFrame()
    eur, fehlt = in_euro(roh, cur, fx)
    if fehlt:  # ohne Wechselkurs lieber keine Rendite als eine mit Währungsfehler
        eur = eur[[s for s in eur.columns if cur[s] not in fehlt]]
        log.warning("Messlabor: Wechselkurs fehlt für %s, diese Werte ausgelassen", ", ".join(fehlt))
    return eur.rename(columns={s: f"{sym[s][1]}:{sym[s][0]}" for s in eur.columns})


def run(heute: date | None = None, laden=kurse_laden) -> int:
    heute = heute or date.today()
    with db.connect() as conn:
        rankings = pd.read_sql_query("SELECT * FROM rankings", conn)
    if rankings.empty:
        log.info("Messlabor: noch keine Rangliste")
        return 0
    faellig = date.fromisoformat(min(rankings["datum"])) + timedelta(days=28) < heute
    kurse = laden(rankings, heute) if faellig else pd.DataFrame()  # vorher gibt es nichts zu messen
    daten = auswerten(rankings, kurse, heute)
    WEB_PATH.parent.mkdir(parents=True, exist_ok=True)
    WEB_PATH.write_text(json.dumps(daten, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    log.info("Messlabor: %d Wochen gespeichert, ausgewertet: %s", daten["wochen"], ", ".join(
        f"{h} Monate {e['laeufe']} Läufe" for h, e in daten["ergebnisse"].items()))
    return 0


# ------------------------------------------------------------------ Briefing

def _datum(iso: str) -> str:
    return ".".join(reversed(iso.split("-")))


def briefing_lines() -> list[str]:
    if not WEB_PATH.exists():
        return []
    try:
        d = json.loads(WEB_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    lines = ["## Messlabor: Sagen die Scores etwas voraus?", ""]
    erg = d["ergebnisse"]["1"]
    if not erg["laeufe"]:
        lines.append(f"{d['wochen']} Wochen gespeichert. Erste Auswertung (1 Monat) am "
                     f"{_datum(erg['erste_messung']) if erg['erste_messung'] else 'noch offen'}.")
    else:
        teile = []
        for key in ("score_ausgewogen", "neu_ausgewogen"):
            s = erg["signale"].get(key)
            if s:
                label = next(x["label"] for x in d["signale"] if x["key"] == key)
                teile.append(f"{label}: Rang-IC {s['ic']:+.3f} aus {s['n']} Läufen".replace(".", ","))
        lines.append("; ".join(teile) + ". Unter 12 getrennten Monaten ist das Rauschen, kein Beleg.")
    lines.append("")
    return lines


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
