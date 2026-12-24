"""Bringen Aktienrückkäufe etwas, und schaden neue Aktien? Rückschau über US-Firmen, einschließlich der verschwundenen.

Rückkauf: Die verwässerte Aktienzahl aus dem Jahresbericht ist um mindestens 2 % kleiner als im Vorjahr, bei Schulden bis zum
3-Fachen des EBITDA. Es zählt also, was wirklich weniger wurde, nicht was angekündigt oder mit Mitarbeiteraktien verrechnet war.
Verwässerung: mindestens 4 % mehr Aktien. Gemessen wird das Jahr danach gegen die übrigen Firmen desselben Jahres.
Die Grenzen sind bewusst rund und nicht die persönlichen Werte des Nutzers.
„depot“: Zufallsdepots wie in studie_halten.py (zwölf Firmen, nach Steuer), einmal aus allen guten, einmal nur aus guten Firmen mit
Rückkäufen, gegen einen S&P-500-ETF: ganzer Zeitraum und beide Hälften. Nur wenn beide Hälften vorn liegen, wäre es ein Vorsprung.
Aufruf nach rueckschau_regeln.py mit demselben Arbeitsordner: PYTHONPATH=src python scripts/studie_rueckkauf.py ORDNER
Ergebnis: Feld „rueckkauf“ in src/aktien_radar/rueckschau.json
"""

from __future__ import annotations

import json
import sys
from datetime import date
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd
import studie_halten
from studie_tenbagger import boersenwerte
from studie_verkauf import DECKEL, JAHRE, ZIEL, firmenjahre, vergleich

from aktien_radar import secdaten as sec

WENIGER, MEHR, SCHULDEN, MIN_MRD = -0.02, 0.04, 3, 2
D = date.fromisoformat


def aktienzahl(datei: str) -> list[dict]:
    """Veränderung der Aktienzahl zum Vorjahr, so wie sie zur Jahresmitte bekannt war (Splits herausgerechnet)."""
    daten, out = json.loads(Path(datei).read_text()), []
    p, g = boersenwerte(daten["dei"]), daten["g"]
    for jahr in JAHRE:
        tage = [e for e in p if D(e).year == jahr]
        m = sec.merkmale(g, min(tage), ganz=True) if tage else None
        if not m:
            continue
        bekannt = {"shares": [z for z in g.get(sec.AKTIEN[0], {}).get("shares", []) if z[3] <= min(tage)]}
        a = sec.aktienfaktor({sec.AKTIEN[0]: bekannt}, sec.jahre_vor(m["ende"], 1).isoformat(), m["ende"])
        if a:
            out.append({"cik": int(Path(datei).stem), "j": jahr, "akt": a - 1})
    return out


def depots(b: pd.DataFrame, faktor: dict, umsatz: dict, index: dict, jahre: list[int]) -> dict:
    """Mittleres Zufallsdepot aus b und ETF, je Jahr nach Steuer in %, dazu der Anteil der Depots vor dem ETF."""
    sinkt = lambda c, j: umsatz[c, j] is not None and umsatz[c, j] == umsatz[c, j] and umsatz[c, j] < 0
    gut, rng, alle = {j: list(b[b.j == j].cik) for j in jahre}, np.random.default_rng(7), studie_halten.JAHRE
    studie_halten.JAHRE = jahre
    try:
        ende = np.array([studie_halten.depot(gut, sinkt, faktor, index, rng)[0] for _ in range(studie_halten.LAEUFE)])
    finally:
        studie_halten.JAHRE = alle
    z = float(np.prod([1 + index[j] for j in jahre]))
    etf, prozent = z - (z - 1) * studie_halten.STEUER * (1 - studie_halten.FREI_ETF), lambda w: round((float(w) ** (1 / len(jahre)) - 1) * 100, 1)
    return {"von": jahre[0], "bis": jahre[-1] + 1, "mitte": prozent(np.median(ende)), "etf": prozent(etf), "vor": round(float((ende > etf).mean()) * 100)}


def main(ordner: str) -> int:
    d, rueckschau, index = firmenjahre(ordner)
    with Pool(4) as pool:
        a = pd.DataFrame([z for l in pool.imap_unordered(aktienzahl, [str(x) for x in sorted(Path(ordner).glob("*.json"))], chunksize=50) for z in l])
    ganz = d.merge(a, on=["cik", "j"], how="left")
    faktor = {(c, j): f for c, j, f in zip(ganz.cik, ganz.j, ganz.f.astype(float).clip(upper=DECKEL))}
    umsatz = {(c, j): w for c, j, w in zip(ganz.cik, ganz.j, ganz.w1)}
    d = d.merge(a, on=["cik", "j"])
    d = d[d.f.notna()].copy()
    d["x"] = d.f.astype(float).clip(upper=DECKEL) - 1 - d.j.map(index)
    kauf, mehr = lambda b: (b.akt <= WENIGER) & (b.nd <= SCHULDEN), lambda b: b.akt >= MEHR
    gross, gute = d[d.w >= MIN_MRD], d[(d.g3 == 1) & (d.ug >= 0) & (d.ro >= 8)]
    haelfte = lambda b, von, bis: b[b.j.between(von, bis)]
    aus = {"stand": date.today().isoformat(), "von": int(d.j.min()), "bis": int(d.j.max()) + 1, "faelle": len(gross),
           "alle": vergleich(gross, kauf(gross)), "gute": vergleich(gute, kauf(gute)), "mehr": vergleich(gross, mehr(gross)),
           "haelften": [vergleich(b, kauf(b)) for b in (haelfte(gross, 2011, 2017), haelfte(gross, 2018, 2024))]}
    gute = ganz[(ganz.g3 == 1) & (ganz.ug >= 0) & (ganz.ro >= 8)]
    zeiten = [list(JAHRE), [j for j in JAHRE if j <= 2017], [j for j in JAHRE if j > 2017]]
    aus["depot"] = {k: [depots(b, faktor, umsatz, index, z) for z in zeiten] for k, b in (("gute", gute), ("kauf", gute[kauf(gute)]))}
    ZIEL.write_text(json.dumps({**rueckschau, "rueckkauf": aus}, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(aus, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
