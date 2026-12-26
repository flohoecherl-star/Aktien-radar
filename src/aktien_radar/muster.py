"""Musterdepots: eingefrorene Listen aus musterdepots.json, jede Woche ehrlich weitergemessen (data/web/muster.json).
Aufruf: python -m aktien_radar.muster (nur Kurse, keine KI)

Zwei getrennte Teile, damit sich nichts vermischt:
- „live“: ab dem Starttag, einmal gekauft und nie verändert, alles in Euro mit Dividenden, ohne Gebühren und Steuern. Vergleich: Welt-ETF.
- „frueher“: dieselben Aktien zurückgerechnet. Das ist geschönt, weil heute gute Firmen ausgewählt wurden. Es taugt für Schwankung,
  Gleichlauf und Krisen, nicht für die Rendite.
Die Listen werden nach dem Start nicht mehr geändert. Verschwindet eine Aktie von der Börse, zählt sie mit ihrem letzten Kurs weiter.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from .config import DATA_DIR

log = logging.getLogger("aktien_radar")
LISTE = Path(__file__).with_name("musterdepots.json")
WEB_PATH = DATA_DIR / "web" / "muster.json"
JAHRE = 10
WELT = "VWCE.DE"          # Vergleich ab dem Start (sammelt Dividenden an)
WELT_LANG = "VWRL.AS"     # derselbe Index mit längerer Kursreihe, für die Rückrechnung
KRISEN = [["Ende 2018", "2018-09-21", "2018-12-21"], ["Corona 2020", "2020-02-14", "2020-03-20"],
          ["Zinswende 2022", "2021-11-12", "2022-09-30"], ["Zollschock 2025", "2025-02-14", "2025-04-04"]]  # wie der Härtetest der Seite
GENUG = 0.6               # so viel Gewicht muss Kurse haben, sonst keine Zahl
SCHWANKUNG_WOCHEN = 156


def symbole(liste: dict) -> dict[str, tuple[str, str]]:
    """{Yahoo-Symbol: (Schlüssel, Währung)} aller Aktien und Fonds der Musterdepots."""
    from .depot import symbol, waehrung
    out = {}
    for d in liste["depots"]:
        for x in d["a"]:
            m, t = x[0].split(":", 1)
            out[symbol(t, m)] = (x[0], waehrung(t, m))
        for x in d.get("etf", []):
            out[x[0]] = (x[0], "EUR")
    return out


def gewichte(d: dict) -> pd.Series:
    g = pd.Series({x[0]: float(x[2]) for x in d["a"] + d.get("etf", [])})
    return g / g.sum()


def mischung(wochen: pd.DataFrame, g: pd.Series) -> pd.Series:
    """Wochenänderung der Mischung bei gleichbleibenden Gewichten. Fehlt eine Aktie noch, verteilt sich ihr Gewicht auf die anderen."""
    r = wochen.reindex(columns=g.index).pct_change(fill_method=None)
    da = r.notna().mul(g, axis=1)
    summe = da.sum(axis=1)
    return (r.mul(g, axis=1).sum(axis=1) / summe).where(summe >= GENUG).dropna()


def rueckgang(r: pd.Series) -> tuple[float, str] | None:
    if len(r) < 52:
        return None
    w = (1 + r).cumprod()
    f = w / w.cummax().clip(lower=1) - 1
    return round(float(f.min()) * 100, 1), f.idxmin().date().isoformat()


def schwankung(r: pd.Series) -> float | None:
    r = r.tail(SCHWANKUNG_WOCHEN)
    return round(float(r.std() * np.sqrt(52)) * 100, 1) if len(r) >= 52 else None


def krisen(r: pd.Series) -> list[float | None]:
    out = []
    for _, von, bis in KRISEN:
        x = r[(r.index > pd.Timestamp(von)) & (r.index <= pd.Timestamp(bis))]
        voll = len(x) >= (pd.Timestamp(bis) - pd.Timestamp(von)).days / 7 - 1
        out.append(round(float((1 + x).prod() - 1) * 100, 1) if len(x) and voll else None)
    return out


def gleichlauf(wochen: pd.DataFrame, namen: list[str]) -> float | None:
    """Mittlerer Gleichlauf aller Paare in den letzten drei Jahren."""
    r = wochen.reindex(columns=namen).pct_change(fill_method=None).tail(SCHWANKUNG_WOCHEN)
    c = r.corr(min_periods=52).to_numpy()
    paare = c[np.triu_indices(len(namen), 1)]
    paare = paare[~np.isnan(paare)]
    return round(float(paare.mean()), 2) if len(paare) else None


def im_jahr(r: pd.Series) -> float | None:
    return round((float((1 + r).prod()) ** (52 / len(r)) - 1) * 100, 1) if len(r) >= 104 else None


def live(tage: pd.DataFrame, g: pd.Series, start: pd.Timestamp) -> dict | None:
    """Einmal am Starttag gekauft, nie verändert. {d: Tage, w: Wert in % des Starts, a: Änderung je Aktie in %}; nur Wochenstände und der letzte Tag."""
    k = tage.reindex(columns=g.index).ffill()
    k = k[k.index >= start]
    if len(k) < 2:
        return None
    k = k.dropna(axis=1, how="all").bfill()
    if float(g[k.columns].sum()) < GENUG:
        return None
    rel = k / k.iloc[0]
    wert = rel.mul(g[k.columns] / g[k.columns].sum(), axis=1).sum(axis=1)
    punkte = sorted({k.index[0], k.index[-1], *wert.groupby(wert.index.to_period("W-FRI")).tail(1).index})
    return {"d": [t.date().isoformat() for t in punkte], "w": [round(float(wert[t]) * 100, 2) for t in punkte],
            "a": {c: round((float(rel[c].iloc[-1]) - 1) * 100, 1) for c in k.columns}}


def berechnen(liste: dict, tage: pd.DataFrame, heute: date) -> dict:
    """tage: Tagesschlusskurse in Euro mit Dividenden, Spalten = Schlüssel der Aktien, dazu WELT und WELT_LANG."""
    start = pd.Timestamp(liste["start"])
    wochen = tage.ffill(limit=5).resample("W-FRI").last()
    wochen = wochen[wochen.index < pd.Timestamp(heute)]
    lang = tage[WELT_LANG].dropna() if WELT_LANG in tage else pd.Series(dtype=float)
    welt_r = wochen[WELT_LANG].pct_change(fill_method=None).dropna() if len(lang) else pd.Series(dtype=float)
    ersatz = wochen.copy()  # der Welt-ETF des Musterdepots ist jünger als die Krisen: davor zählt derselbe Index aus der älteren Reihe
    if len(lang) and WELT in ersatz:
        s, l = ersatz[WELT], ersatz[WELT_LANG]
        erst = s.first_valid_index()
        if erst is not None:
            ersatz[WELT] = s.where(s.index >= erst, l * (s[erst] / l[erst]))
    out = {"stand": heute.isoformat(), "start": liste["start"], "krisen": [k[0] for k in KRISEN], "depots": {}}
    for d in liste["depots"]:
        g = gewichte(d)
        r = mischung(ersatz, g)
        gem = r.index.intersection(welt_r.index)
        out["depots"][d["id"]] = {
            "von": r.index[0].date().isoformat() if len(r) else None, "v": schwankung(r), "tief": rueckgang(r), "kr": krisen(r),
            "gl": gleichlauf(ersatz, [x[0] for x in d["a"]]), "gw": round(float(r[gem].tail(SCHWANKUNG_WOCHEN).corr(welt_r[gem].tail(SCHWANKUNG_WOCHEN))), 2) if len(gem) >= 52 else None,
            "r": im_jahr(r), "live": live(tage, g, start)}
    if len(welt_r):
        out["welt"] = {"v": schwankung(welt_r), "tief": rueckgang(welt_r), "kr": krisen(welt_r), "r": im_jahr(welt_r)}
    if WELT in tage and (w := live(tage, pd.Series({WELT: 1.0}), start)):
        out.setdefault("welt", {})["live"] = {"d": w["d"], "w": w["w"]}
    return out


def run(heute: date | None = None, ziel: Path = WEB_PATH) -> int:
    from .depot import bereinigen, in_euro
    from .sources import yahoo

    heute = heute or date.today()
    liste = json.loads(LISTE.read_text(encoding="utf-8"))
    sym = symbole(liste) | {WELT: (WELT, "EUR"), WELT_LANG: (WELT_LANG, "EUR")}
    ab = heute - timedelta(days=round(365.25 * JAHRE))
    roh = bereinigen(yahoo.fetch_prices(list(sym), start=ab), heute)
    if roh.shape[1] < 0.8 * len(sym):  # Sperre oder halbe Antwort: der alte Stand bleibt
        log.warning("Musterdepots: nur %d von %d Kursen, alter Stand bleibt", roh.shape[1], len(sym))
        return 1
    codes = sorted({c for _, c in sym.values() if c != "EUR"})
    eur, fehlt = in_euro(roh, {s: c for s, (_, c) in sym.items()}, yahoo.fetch_fx_history(codes, ab))
    if fehlt:
        log.warning("Musterdepots: Wechselkurs fehlt für %s, alter Stand bleibt", ", ".join(fehlt))
        return 1
    daten = berechnen(liste, eur.rename(columns={s: k for s, (k, _) in sym.items()}), heute)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    ziel.write_text(json.dumps(daten, separators=(",", ":")), encoding="utf-8")
    log.info("Musterdepots: %d Depots gemessen", len(daten["depots"]))
    return 0


if __name__ == "__main__":
    from .collect import setup_logging

    setup_logging()
    sys.exit(run())
