"""Was machen Wechselkurse für Anleger mit Euro aus?

Für jede Handelswährung der Seite: Änderung in zwölf Monaten aus Sicht des Euro, gemessen an jedem Quartalsende. Die Seite rechnet daraus
im Browser aus, was die eigene Mischung in der Vergangenheit gebracht oder gekostet hätte. Dazu der S&P 500 in Dollar und in Euro.
Quelle: Monatskurse von Yahoo. Einzelne Fehlkurse (Sprung um über 15 % und sofort zurück) fallen weg.
Aufruf: PYTHONPATH=src python scripts/studie_waehrung.py
Ergebnis: Feld „waehrung“ in src/aktien_radar/rueckschau.json
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import pandas as pd

ZIEL = Path(__file__).resolve().parents[1] / "src/aktien_radar/rueckschau.json"
CODES = ["USD", "GBP", "CHF", "SEK", "NOK", "PLN", "CAD", "AUD", "HKD"]  # die dänische Krone ist fest an den Euro gebunden
KRISEN = {"Finanzkrise": ("2007-10", "2009-02"), "Corona": ("2020-01", "2020-03"), "Zinswende": ("2021-12", "2022-09"), "Zollschock": ("2025-01", "2025-04")}


def ohne_fehlkurse(s: pd.Series) -> pd.Series:
    s = s.dropna()
    mitte = s.rolling(5, center=True, min_periods=3).median()
    return s[(s / mitte - 1).abs() < 0.15]


def main() -> int:
    import yfinance as yf

    h = yf.download([f"EUR{c}=X" for c in CODES] + ["^GSPC"], period="max", interval="1mo", progress=False, auto_adjust=False)["Close"]
    h.index = pd.to_datetime(h.index).to_period("M")
    h = h[h.index < pd.Period(date.today(), "M")]  # der laufende Monat ist nicht voll
    k = pd.DataFrame({c: ohne_fehlkurse(h[f"EUR{c}=X"]) for c in CODES}).reindex(h.index).ffill(limit=2)
    jahr = (k.shift(12) / k - 1).dropna() * 100
    jahr = jahr[jahr.index.month % 3 == 0]
    zehn = ((k.USD.shift(120) / k.USD) ** 0.1 - 1).dropna() * 100
    x = pd.DataFrame({"usd": h["^GSPC"], "eur": h["^GSPC"] / k.USD}).dropna()
    x = x[x.index >= pd.Period("2003-12", "M")]
    vol = (x.pct_change().std() * 12 ** 0.5 * 100).round(1)
    aus = {"stand": date.today().isoformat(), "t": [str(t) for t in jahr.index], "r": {c: [round(float(v), 1) for v in jahr[c]] for c in CODES},
           "zehn": [round(float(zehn.min()), 1), round(float(zehn.max()), 1)], "vol": [float(vol.usd), float(vol.eur)],
           "krisen": {n: [round(float(x[w][b] / x[w][a] - 1) * 100, 1) for w in ("usd", "eur")] for n, (a, b) in KRISEN.items()},
           "krise": {c: [round(float(k[c][pd.Period(a, "M")] / k[c][pd.Period(b, "M")] - 1) * 100, 1) for a, b in KRISEN.values()] for c in CODES}}
    ZIEL.write_text(json.dumps({**json.loads(ZIEL.read_text()), "waehrung": aus}, separators=(",", ":")), encoding="utf-8")
    print({c: (jahr[c].min().round(1), jahr[c].quantile(.05).round(1), jahr[c].quantile(.95).round(1), jahr[c].max().round(1)) for c in CODES})
    print({a: b for a, b in aus.items() if a not in ("r", "t")}, len(jahr), jahr.index[0], jahr.index[-1])
    return 0


if __name__ == "__main__":
    sys.exit(main())
