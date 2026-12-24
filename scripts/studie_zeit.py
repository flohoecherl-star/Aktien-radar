"""Wie lange musste Geld in Aktien liegen, bis kaum noch Verluste übrig blieben?

Alle Startmonate seit 1988 für DAX (in Euro) und S&P 500 (in Dollar), beide mit wieder angelegten Dividenden, Monatsschlüsse von Yahoo.
Die Zeiträume überlappen sich stark: Von 15 Jahren gibt es nur zwei bis drei unabhängige. Als Gegenbeispiel der Nikkei ohne Dividenden.
Aufruf: PYTHONPATH=src python scripts/studie_zeit.py, danach python scripts/rueckschau_kurz.py
Ergebnis: Feld „zeit“ in src/aktien_radar/rueckschau.json
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import pandas as pd

ZIEL = Path(__file__).resolve().parents[1] / "src/aktien_radar/rueckschau.json"
JAHRE = (1, 3, 5, 10, 15, 20)


def reihe(h: pd.DataFrame, name: str, ab: str = "1988-01") -> pd.Series:
    s = h[name].dropna()
    return s[(s.index >= pd.Period(ab, "M")) & (s.index < pd.Period(date.today(), "M"))]


def main() -> int:
    import yfinance as yf

    h = yf.download(["^GDAXI", "^SP500TR", "^N225"], period="max", interval="1mo", progress=False, auto_adjust=False)["Close"]
    h.index = pd.to_datetime(h.index).to_period("M")
    h = h.groupby(level=0).last()
    aus = {"stand": date.today().isoformat(), "von": 1988}
    for kurz, name in (("dax", "^GDAXI"), ("sp", "^SP500TR")):
        s = reihe(h, name)
        d = s / s.cummax() - 1
        lang = lauf = 0
        for x in d:
            lauf = lauf + 1 if x < 0 else 0
            lang = max(lang, lauf)
        zeilen = []
        for j in JAHRE:
            r = (s.shift(-12 * j) / s).dropna()
            zeilen.append({"j": j, "verlust": round(float((r < 1).mean()) * 100), "tief": round(float(r.min() - 1) * 100), "mitte": round(float(r.median() ** (1 / j) - 1) * 100, 1)})
        aus[kurz] = {"zeilen": zeilen, "tief": round(float(d.min()) * 100), "tief_am": str(d.idxmin()), "durst": lang}
    n = reihe(h, "^N225", "1980-01")
    hoch = n[:"1995-12"].idxmax()
    zurueck = n[(n.index > hoch) & (n >= n[hoch])]
    aus["nikkei"] = {"hoch": str(hoch), "zurueck": str(zurueck.index[0]) if len(zurueck) else None}
    ZIEL.write_text(json.dumps({**json.loads(ZIEL.read_text()), "zeit": aus}, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(aus))
    return 0


if __name__ == "__main__":
    sys.exit(main())
