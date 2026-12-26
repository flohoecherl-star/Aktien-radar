"""„Perlen“: Laufen Aktien besser, wenn mehr von acht einfachen Zeichen zutreffen? Rückschau über US-Firmen ab 1 Mrd. $
Börsenwert, einschließlich der verschwundenen (die zählen im letzten Jahr mit 0 %).

Zeichen: Forschung ab 8 % vom Umsatz, Bruttogewinn ab 30 % der Bilanzsumme, Kapitalrendite ab 12 %, Umsatzwachstum ab 5 % im
Jahr über drei Jahre und auch im letzten Jahr, höchstens 1 % neue Aktien, Wachstum mindestens so hoch, wie der Kurs verlangt (3 Punkte Spielraum), kein Risikomerkmal
(studie_sturz.py), Schulden bis 2,5 EBITDA. Runde Grenzen. Die Zeichen wurden mit denselben Jahren ausgesucht, in denen hier
gemessen wird: Der wahre Vorsprung ist eher kleiner. Aufruf nach rueckschau_regeln.py mit demselben Arbeitsordner:
PYTHONPATH=src python scripts/studie_perlen.py ORDNER
Ergebnis: Feld „perlen“ in src/aktien_radar/rueckschau.json, danach rueckschau_kurz.py aufrufen
"""

from __future__ import annotations

import json
import sys
from datetime import date
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd
from studie_note import noten
from studie_note2 import messen as note_messen
from studie_sturz import merkmale
from studie_tenbagger import boersenwerte
from studie_verkauf import DECKEL, JAHRE, ZIEL, firmenjahre

from aktien_radar import secdaten as sec

STUFEN = {"0": (0, 2), "3": (3, 4), "5": (5, 6), "7": (7, 8)}
SOLL, KGV_ENDE, SPIELRAUM, HAELFTE = 8, 16, 3, 2017  # wie erwartung() in web/index.html
KGV_FALLE, SPRUNG = 15, 5
D = date.fromisoformat


def zusatz(datei: str) -> list[dict]:
    """Bruttogewinn zur Bilanzsumme und Forschung zum Umsatz, so wie sie zur Jahresmitte bekannt waren."""
    daten, out = json.loads(Path(datei).read_text()), []
    p = boersenwerte(daten["dei"])
    for jahr in JAHRE:
        tage = [e for e in p if D(e).year == jahr]
        m = sec.merkmale(daten["g"], min(tage), ganz=True) if tage else None
        if m and m["umsatz"] > 0:
            out.append({"cik": int(Path(datei).stem), "j": jahr, "fe": (m["forschung"] or 0) / m["umsatz"],
                        "ba": m["brutto"] / m["vermoegen"] if m["brutto"] and m["vermoegen"] else None})
    return out


def gipfel(d: pd.DataFrame) -> pd.Series:
    """Operative Marge geteilt durch den Schnitt der bis zu vier Vorjahre (wie „pk“ in fundamente.py), 999 ohne Gewinn davor."""
    d = d.sort_values(["cik", "j"])
    vor = pd.concat([d.groupby("cik").om.shift(k).where(d.groupby("cik").j.shift(k) >= d.j - 4) for k in range(1, 5)], axis=1)
    schnitt = vor.mean(axis=1)
    return (d.om / schnitt).where(schnitt > 0, 999.0).where((vor.notna().sum(axis=1) >= 2) & d.om.notna())


def falle(d: pd.DataFrame) -> pd.Series:
    """Billig nur durch einen Gewinnsprung: KGV bis 15 und Marge mindestens 5-mal so hoch wie früher. Wie billigSchein() in web/index.html"""
    return (d.kg > 0) & (d.kg <= KGV_FALLE) & (d.pk >= SPRUNG)


def zeichen(d: pd.DataFrame) -> pd.DataFrame:
    noetig = ((1 + SOLL / 100) * (d.kg.clip(lower=1, upper=400) / KGV_ENDE) ** 0.1 - 1) * 100
    return pd.DataFrame({"forschung": d.fe >= 0.08, "brutto": d.ba >= 0.3, "rendite": d.ro >= 12, "wachstum": (d.ug >= 5) & (d.w1 >= 5), "aktien": d.ak <= 1,
                         "luft": (d.kg > 0) & (d.ug - noetig >= -SPIELRAUM) & ~falle(d), "sicher": merkmale(d).sum(axis=1) == 0, "schulden": d.nd <= 2.5})


def messen(t: pd.DataFrame, index: dict) -> dict:
    je, roh = t.groupby("j").x.mean() * 100, t.groupby("j").r.mean()
    s, rng = t.groupby("cik").x.agg(["sum", "count"]).to_numpy(), np.random.default_rng(1)
    proben = [(lambda q: q[0] / q[1] * 100)(s[rng.integers(0, len(s), len(s))].sum(0)) for _ in range(1000)]
    gegen = (roh - pd.Series(index)).dropna() * 100
    return {"n": len(t), "firmen": len(s), "u": round(float(t.x.mean()) * 100, 1), "von": round(float(np.percentile(proben, 2.5)), 1),
            "bis": round(float(np.percentile(proben, 97.5)), 1), "besser": int((je > 0).sum()), "jahre": len(je),
            "erste": round(float(je[je.index <= HAELFTE].mean()), 1), "zweite": round(float(je[je.index > HAELFTE].mean()), 1),
            "halb": round(float((t.f <= 0.5).mean()) * 100, 1), "index": round(float(gegen.mean()), 1), "vorindex": int((gegen > 0).sum())}


def sortiert(d: pd.DataFrame) -> dict:
    """Unter Firmen, die typische Kriterien erfüllen (runde Grenzen, nicht die des Nutzers): Reihenfolge nur nach Note oder
    zuerst nach Zahl der Zeichen und dann nach Note."""
    x = d[(d.g3 == 1) & (d.ug >= 8) & (d.ro >= 12) & (d.mg >= 5) & (d.nd <= 2.5) & (d.w >= 2) & (d.kg > 0) & (d.kg <= 35) & (d.fc == 1) & d.v_f.notna()]
    x = noten(x.copy())
    rang = lambda s: s.groupby(x.j).rank(pct=True, ascending=False).fillna(0.5) * 100
    x["x"] = x.r - x.groupby("j").r.transform("mean")
    x["neu"] = (x.q + rang(merkmale(x).sum(axis=1)) + rang(x.ak)) / 3
    x["zuerst"] = zeichen(x).sum(axis=1) * 1000 + x.neu
    return {"n": len(x)} | {str(n): {"note": note_messen(x, "neu", n), "perlen": note_messen(x, "zuerst", n)} for n in (10, 20, 30)}


def halten(d: pd.DataFrame, n: pd.Series) -> dict:
    """Einmal gekaufte Perlen liegen lassen: Vorsprung im ersten bis fünften Jahr danach. Dazu: Wie lief es, wenn eine Perle Zeichen verlor?"""
    d = d.assign(p=n).sort_values(["cik", "j"])
    x, p = (d.pivot_table(index="cik", columns="j", values=v) for v in ("x", "p"))
    jahre = []
    for h in range(5):
        je = pd.Series({j: x[j + h].reindex(p.index[p[j] >= 7]).mean() * 100 for j in p if j + h in x})
        jahre.append({"u": round(float(je.mean()), 1), "besser": int((je > 0).sum()), "jahre": len(je),
                      "erste": round(float(je[je.index <= HAELFTE - 1].mean()), 1), "zweite": round(float(je[je.index > HAELFTE - 1].mean()), 1)})
    g = d.groupby("cik")
    war = (g.p.shift(1) >= 7) & (g.j.shift(1) == d.j - 1)
    folge = lambda m: {"n": int(m.sum()), "u": round(float(d.x[m].mean()) * 100, 1), "halb": round(float((d.f[m] <= 0.5).mean()) * 100, 1)}
    return {"jahre": jahre, "bleibt": folge(war & (d.p >= 7)), "verliert": folge(war & (d.p <= 6)),
            "quote": round(float((d.p[war] >= 7).mean()) * 100)}


def main(ordner: str) -> int:
    d, rueckschau, index = firmenjahre(ordner)
    with Pool(4) as pool:
        z = pd.DataFrame([x for l in pool.imap_unordered(zusatz, [str(f) for f in Path(ordner).glob("*.json") if f.stem.isdigit()], chunksize=50) for x in l])
    d = d.merge(z, on=["cik", "j"], how="left")
    d["pk"] = gipfel(d)
    d = d[d.f.notna()].copy()
    d["r"] = d.f.clip(upper=DECKEL) - 1
    d["x"] = d.r - d.groupby("j").r.transform("mean")
    alle = zeichen(d)
    n = alle.sum(axis=1)
    ohne = alle.drop(columns="forschung").sum(axis=1)
    aus = {"stand": date.today().isoformat(), "faelle": len(d), "firmen": int(d.cik.nunique()), "von": int(d.j.min()), "bis": int(d.j.max()) + 1,
           "stufen": {k: messen(d[n.between(*v)], index) for k, v in STUFEN.items()}, "ohne_forschung": messen(d[ohne == 7], index),
           "jahrweise": [[int(j), round(float(r) * 100, 1), round(index[j] * 100, 1)] for j, r in d.r[n >= 7].groupby(d.j).mean().items()],
           "sortiert": sortiert(d), "halten": halten(d, n),
           "falle": {"mit": messen(d[falle(d)], index), "sprung": messen(d[(d.kg > KGV_FALLE) & (d.pk >= SPRUNG)], index),
                     "billig": messen(d[(d.kg > 0) & (d.kg <= KGV_FALLE) & ~falle(d)], index)},
           "bremst": messen(d[(alle.drop(columns="wachstum").sum(axis=1) + (d.ug >= 5) >= 7) & (d.w1 < 5)], index),
           "einzeln": {k: {"mit": round(float(d.x[alle[k]].mean()) * 100, 1), "ohne": round(float(d.x[~alle[k]].mean()) * 100, 1)} for k in alle}}
    ZIEL.write_text(json.dumps({**rueckschau, "perlen": aus}, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(aus, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
