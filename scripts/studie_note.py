"""Sortiert die Note gute Firmen richtig? Rückschau über US-Firmen, einschließlich der verschwundenen.

Nachbau der Note der Seite aus dem, was damals bekannt war: Qualität (Kapitalrendite, Marge, wenig Schulden), Kurstrend (Rendite der
zwölf Monate davor) und Preis (Gewinn im Verhältnis zum Börsenwert), jeweils als Rang von 0 bis 100 unter den guten Firmen des Jahres.
Verglichen werden die zehn besten je Jahr mit allen guten Firmen desselben Jahres und mit zehn zufällig gezogenen.
Anders als auf der Seite: letzter statt erwarteter Gewinn und Ränge über alle Branchen, weil es alte Schätzungen und Branchen nicht frei gibt.
Aufruf nach rueckschau_regeln.py mit demselben Arbeitsordner: PYTHONPATH=src python scripts/studie_note.py ORDNER
Ergebnis: Feld „note“ in src/aktien_radar/rueckschau.json
"""

from __future__ import annotations

import json
import sys
from datetime import date

import numpy as np
import pandas as pd
from studie_verkauf import DECKEL, ZIEL, firmenjahre

TEILE = {"note": "Note", "q": "Qualität", "mo": "Kurstrend", "b": "Preis"}


def noten(x: pd.DataFrame) -> pd.DataFrame:
    rang = lambda s, auf=True: s.groupby(x.j).rank(pct=True, ascending=auf) * 100
    x["q"] = rang((rang(x.ro) + rang(x.mg) + rang(x.nd, False)) / 3)
    x["mo"] = rang(x.v_f)
    x["b"] = rang((1 / x.kg.clip(lower=1)).where(x.kg > 0, -0.01))
    x["note"] = (x.q + x.mo + x.b) / 3
    return x


def besten(x: pd.DataFrame, spalte: str, n: int) -> dict:
    """Vorsprung der n besten je Jahr vor allen guten Firmen des Jahres, mit t-Wert über die Jahre."""
    y = x[x.groupby("j")[spalte].rank(ascending=False, method="first") <= n].groupby("j").x.mean()
    return {"u": round(float(y.mean()) * 100, 1), "t": round(float(y.mean() / (y.std() / len(y) ** 0.5)), 1),
            "besser": int((y > 0).sum()), "jahre": len(y)}


def main(ordner: str) -> int:
    d, rueckschau, _ = firmenjahre(ordner)
    x = noten(d[(d.v_j == d.j - 1) & (d.g3 == 1) & (d.ug >= 0) & (d.ro >= 8) & d.v_f.notna()].copy())
    x = x[x.f.notna()].copy()
    x["r"] = x.f.clip(upper=DECKEL) - 1
    x["x"] = x.r - x.groupby("j").r.transform("mean")
    rng = np.random.default_rng(1)
    jahre = [k.x.to_numpy() for _, k in x.groupby("j")]
    zufall = np.array([[v[rng.choice(len(v), 10, replace=False)].mean() for v in jahre] for _ in range(2000)]) * 100
    aus = {"stand": date.today().isoformat(), "faelle": len(x), "firmen": int(x.cik.nunique()), "von": int(x.j.min()), "bis": int(x.j.max()) + 1,
           "teile": {k: besten(x, k, 10) for k in TEILE}, "gross": besten(noten(x[x.w >= 5].copy()), "note", 10), "top50": besten(x, "note", 50),
           "zufall": [round(float(np.percentile(zufall.mean(axis=1), p)), 1) for p in (2.5, 97.5)],
           "zufall1": [round(float(np.percentile(zufall, p)), 1) for p in (2.5, 97.5)]}
    ZIEL.write_text(json.dumps({**rueckschau, "note": aus}, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(aus, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
