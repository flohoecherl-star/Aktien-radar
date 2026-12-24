"""Was brachten Rauswürfe aus dem S&P 500 und Abspaltungen? Rückschau ab 2005 gegen den S&P 500, ohne Dividenden.

Ereignisse wie in sonderlagen.py. Gemessen wird ab dem zweiten Handelstag nach dem Stichtag über ein und zwei Jahre. Wird eine Firma
vorher übernommen oder verschwindet, zählt ihr letzter Kurs. Aktien, für die Yahoo gar keine Kurse mehr hat, fehlen; ihre Zahl steht dabei.
Aufruf: PYTHONPATH=src python scripts/studie_sonderlagen.py   (drei Wikipedia-Seiten und rund 250 Kursreihen)
Ergebnis: Feld „sonder“ in src/aktien_radar/rueckschau.json
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from aktien_radar import sonderlagen as s
from aktien_radar.sources import yahoo

ZIEL = Path(__file__).resolve().parents[1] / "src/aktien_radar/rueckschau.json"
AB = "2005-01-01"
TAGE = {"1": 252, "2": 504}


def messen(liste: list[dict], p: pd.DataFrame, tage: int) -> dict:
    index, werte, ohne = p["^GSPC"].dropna(), [], 0
    for e in liste:
        tag = pd.Timestamp(e["datum"])
        k = p[e["ticker"]].dropna() if e["ticker"] in p else pd.Series(dtype=float)
        k = k[k.index >= tag]
        if len(k) <= s.START_NACH or (k.index[0] - tag).days > 10:
            ohne += 1
            continue
        k = k.iloc[s.START_NACH:]
        if len(k) <= tage and (p.index[-1] - k.index[-1]).days < 20:
            continue  # noch keine volle Zeit vergangen
        ende = k.iloc[:tage + 1]
        werte.append(ende.iloc[-1] / k.iloc[0] - index.asof(ende.index[-1]) / index.asof(k.index[0]))
    x, rng = np.array(werte) * 100, np.random.default_rng(1)
    b = [x[rng.integers(0, len(x), len(x))].mean() for _ in range(2000)]
    return {"n": len(x), "ohne": ohne, "schnitt": round(float(x.mean()), 1), "von": round(float(np.percentile(b, 2.5)), 1),
            "bis": round(float(np.percentile(b, 97.5)), 1),
            "mitte": round(float(np.median(x)), 1), "ohne1": round(float(np.sort(x)[:-1].mean()), 1), "besser": round(float((x > 0).mean() * 100))}


def main() -> int:
    alle: dict[tuple, dict] = {}
    for index, seite in s.SEITEN.items():
        r = requests.get(s.WIKI + seite, headers={"User-Agent": s.USER_AGENT}, timeout=40)
        r.raise_for_status()
        for e in s.ereignisse(index, s.tabelle(r.text)):
            k = (e["art"], e["ticker"])
            if e["datum"] >= AB and (k not in alle or (e["datum"] < alle[k]["datum"])):
                alle[k] = e
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    p = yahoo.fetch_prices(sorted({e["ticker"] for e in alle.values()}) + ["^GSPC"], start="2004-12-01")
    aus = {"stand": date.today().isoformat(), "ab": int(AB[:4])}
    for art in ("raus", "ab"):
        liste = [e for e in alle.values() if e["art"] == art]
        aus["r" if art == "raus" else "a"] = {j: messen(liste, p, t) for j, t in TAGE.items()}
    ZIEL.write_text(json.dumps({**json.loads(ZIEL.read_text(encoding="utf-8")), "sonder": aus}, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(aus, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
