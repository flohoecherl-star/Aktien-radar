"""Waren gute Firmen mit niedrigem KGV die besseren Käufe? Rückschau über US-Firmen, einschließlich der verschwundenen.

„Gut“ wie in studie_verkauf.py: drei Jahre Gewinn, Umsatz über drei Jahre nicht gesunken, Kapitalrendite ab 8 %. KGV auf den letzten
Jahresgewinn. Verglichen wird mit allen guten Firmen desselben Jahres, nach einem Jahr und nach drei Jahren. Stufen neutral gewählt.
Aufruf nach rueckschau_regeln.py mit demselben Arbeitsordner: PYTHONPATH=src python scripts/studie_kgv.py ORDNER
Ergebnis: Feld „kgv“ in src/aktien_radar/rueckschau.json
"""

from __future__ import annotations

import json
import sys
from datetime import date

import numpy as np
import pandas as pd
from studie_verkauf import DECKEL, ZIEL, firmenjahre

STUFEN = [0, 10, 15, 20, 30, 50, 1e9]
DECKEL3 = 5.0


def vorsprung(g: pd.DataFrame, spalte: str, deckel: float, m: pd.Series) -> dict:
    x = g[spalte].clip(upper=deckel) - 1
    x = x - x.groupby(g.j).transform("mean")
    s = pd.DataFrame({"a": x.where(m, 0), "n": m}).groupby(g.cik).sum().to_numpy(float)
    rng = np.random.default_rng(1)
    proben = [(lambda q: q[0] / q[1] * 100)(s[rng.integers(0, len(s), len(s))].sum(0)) for _ in range(1000)]
    return {"u": round(float(x[m].mean()) * 100, 1), "von": round(float(np.percentile(proben, 2.5)), 1), "bis": round(float(np.percentile(proben, 97.5)), 1)}


def main(ordner: str) -> int:
    d, rueckschau, _ = firmenjahre(ordner)
    d = d[d.f.notna()].sort_values(["cik", "j"]).copy()
    g = d.groupby("cik")
    d["f3"] = d.f.clip(upper=DECKEL3)
    da = pd.Series(True, index=d.index)
    for n in (1, 2):  # verschwindet die Firma unterwegs, bleibt ihr Wert stehen
        da &= g.j.shift(-n) == d.j + n
        d["f3"] *= g.f.shift(-n).clip(upper=DECKEL3).where(da, 1.0)
    gut = d[(d.g3 == 1) & (d.ug >= 0) & (d.ro >= 8) & (d.kg > 0)]
    lang = gut[gut.j <= gut.j.max() - 2]
    zeilen = []
    for a, b in zip(STUFEN, STUFEN[1:]):
        m, m3 = (gut.kg > a) & (gut.kg <= b), (lang.kg > a) & (lang.kg <= b)
        zeilen.append({"ab": a, "bis": None if b > 1e6 else b, "n": int(m.sum()), "eins": vorsprung(gut, "f", DECKEL, m), "drei": vorsprung(lang, "f3", DECKEL3, m3),
                       "halb": round(float((gut.f[m] <= 0.5).mean()) * 100, 1)})
    aus = {"stand": date.today().isoformat(), "faelle": len(gut), "firmen": int(gut.cik.nunique()), "von": int(gut.j.min()), "bis": int(gut.j.max()) + 1, "stufen": zeilen}
    ZIEL.write_text(json.dumps({**rueckschau, "kgv": aus}, separators=(",", ":")), encoding="utf-8")
    print(*zeilen, sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
