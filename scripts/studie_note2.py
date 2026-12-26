"""Alte und neue Note im Vergleich: Rückschau über gute US-Firmen, einschließlich der verschwundenen.

Alt: Qualität, Kurstrend und Preis. Neu: Qualität, Sicherheit (wenige der sechs Absturz-Merkmale, studie_sturz.py) und
Aktienzahl (wenig neue Aktien), jeweils als Rang von 0 bis 100 unter den guten Firmen des Jahres, zu je einem Drittel.
Ausgewählt aus acht Mischungen („geprueft“). Bedingung vorab: in beiden Zeithälften besser als die alte Note, und seltener
halbierte Kurse. Weil mehrere Mischungen probiert wurden, ist der Vorsprung bei der Rendite eher zu gut als zu schlecht.
Aufruf nach rueckschau_regeln.py mit demselben Arbeitsordner: PYTHONPATH=src python scripts/studie_note2.py ORDNER
Ergebnis: Feld „note2“ in src/aktien_radar/rueckschau.json, danach rueckschau_kurz.py aufrufen
"""

from __future__ import annotations

import json
import sys
from datetime import date

import numpy as np
import pandas as pd
from studie_note import noten
from studie_sturz import merkmale
from studie_verkauf import DECKEL, ZIEL, firmenjahre

GEPRUEFT, HAELFTE = 8, 2017


def messen(x: pd.DataFrame, spalte: str, n: int) -> dict:
    y = x[x.groupby("j")[spalte].rank(ascending=False, method="first") <= n]
    e = y.groupby("j").x.mean() * 100
    return {"u": round(float(e.mean()), 1), "t": round(float(e.mean() / (e.std() / len(e) ** 0.5)), 1), "besser": int((e > 0).sum()),
            "jahre": len(e), "erste": round(float(e[e.index <= HAELFTE].mean()), 1), "zweite": round(float(e[e.index > HAELFTE].mean()), 1),
            "halb": round(float((y.f <= 0.5).mean()) * 100, 1)}


def main(ordner: str) -> int:
    d, rueckschau, _ = firmenjahre(ordner)
    d["marken"] = merkmale(d).sum(axis=1)
    x = noten(d[(d.v_j == d.j - 1) & (d.g3 == 1) & (d.ug >= 0) & (d.ro >= 8) & d.v_f.notna()].copy())
    x = x[x.f.notna()].copy()
    x["x"] = x.f.clip(upper=DECKEL) - 1
    x["x"] -= x.groupby("j").x.transform("mean")
    rang = lambda s: s.groupby(x.j).rank(pct=True, ascending=False).fillna(0.5) * 100
    x["neu"] = (x.q + rang(x.marken) + rang(x.ak)) / 3
    rng, jahre = np.random.default_rng(1), [k.x.to_numpy() for _, k in x.groupby("j")]
    aus = {"stand": date.today().isoformat(), "faelle": len(x), "firmen": int(x.cik.nunique()), "von": int(x.j.min()), "bis": int(x.j.max()) + 1,
           "geprueft": GEPRUEFT, "halb": round(float((x.f <= 0.5).mean()) * 100, 1)}
    for n in (10, 25, 50):
        z = [np.mean([v[rng.choice(len(v), n, replace=False)].mean() for v in jahre]) * 100 for _ in range(2000)]
        aus[str(n)] = {"alt": messen(x, "note", n), "neu": messen(x, "neu", n), "zufall": [round(float(np.percentile(z, p)), 1) for p in (2.5, 97.5)]}
    ZIEL.write_text(json.dumps({**rueckschau, "note2": aus}, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(aus, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
