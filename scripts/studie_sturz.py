"""Welche Firmen halbieren sich binnen eines Jahres? Rückschau über US-Firmen, einschließlich der verschwundenen.

Sechs Merkmale, ausgewählt an den Käufen von 2011 bis 2017 und geprüft an denen von 2018 bis 2024. Gezählt wird, wie viele zutreffen.
Verworfen, weil sie in der ersten Hälfte kaum etwas zeigten: gesunkener Umsatz und ein KGV über 50.
Verschwundene Firmen ohne Endkurs zählen mit 0 % Änderung, echte Pleiten sind also eher unterschätzt. Runde Grenzen, keine persönlichen.
Aufruf nach rueckschau_regeln.py mit demselben Arbeitsordner: PYTHONPATH=src python scripts/studie_sturz.py ORDNER
Ergebnis: Feld „sturz“ in src/aktien_radar/rueckschau.json. Die Merkmale stehen gleich in web/index.html (STURZM).
"""

from __future__ import annotations

import json
import sys
from datetime import date

import numpy as np
import pandas as pd
from studie_verkauf import ZIEL, firmenjahre

HALB, PLUS = 0.5, 1.5


def merkmale(d: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({"verlust": (d.mg < 0) | (d.om < 0), "schulden": d.nd > 4, "aktien": d.ak >= 5, "geld": d.fc == 0,
                         "klein": d.w < 2, "kurs": (d.v_f <= 0.7) & (d.v_j == d.j - 1)})


def quote(t: pd.DataFrame, m: pd.Series) -> dict:
    s = pd.DataFrame({"a": (t.f <= HALB) & m, "n": m}).groupby(t.cik).sum().to_numpy()
    rng = np.random.default_rng(1)
    proben = [(lambda q: q[0] / q[1] * 100)(s[rng.integers(0, len(s), len(s))].sum(0)) for _ in range(1000)]
    return {"n": int(m.sum()), "halb": round(float((t.f[m] <= HALB).mean()) * 100, 1), "von": round(float(np.percentile(proben, 2.5)), 1),
            "bis": round(float(np.percentile(proben, 97.5)), 1), "plus": round(float((t.f[m] >= PLUS).mean()) * 100, 1)}


def main(ordner: str) -> int:
    d, rueckschau, _ = firmenjahre(ordner)
    d = d[d.f.notna()].copy()
    z = merkmale(d)
    n = z.sum(axis=1)
    gruppen = {"0": n == 0, "1": n == 1, "2": n == 2, "3": n >= 3}
    zeit = {"alle": d.j > 0, "erste": d.j <= 2017, "zweite": d.j >= 2018}
    je = pd.DataFrame({"j": d.j, "h": d.f <= HALB, "a": n == 0, "b": n >= 3})
    aus = {"stand": date.today().isoformat(), "faelle": len(d), "firmen": int(d.cik.nunique()), "von": int(d.j.min()), "bis": int(d.j.max()) + 1,
           "stufen": {k: {g: quote(d[m], x[m]) for g, x in gruppen.items()} for k, m in zeit.items()},
           "einzeln": {k: {"mit": round(float((d.f[z[k]] <= HALB).mean()) * 100, 1), "ohne": round(float((d.f[~z[k]] <= HALB).mean()) * 100, 1)} for k in z},
           "jahre": len(je.j.unique()), "oefter": int((je[je.b].groupby("j").h.mean() > je[je.a].groupby("j").h.mean()).sum())}
    ZIEL.write_text(json.dumps({**rueckschau, "sturz": aus}, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(aus, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
