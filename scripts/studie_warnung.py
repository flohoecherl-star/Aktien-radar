"""Sind Warnhinweise etwas wert? Rückschau über gute US-Firmen (Abgrenzung wie in studie_note.py).

Vier Hinweise, die sich für früher nachrechnen lassen: wenig freies Geld je Gewinn, sehr unruhiger Kurs, Kurs unter der
10-Monats-Linie, ungewöhnlich hohe Marge. Gemessen wird das Jahr danach: Rendite gegen andere gute Firmen desselben Jahres
und wie oft der Kurs um mehr als 30 % fiel. Die Grenzen sind bewusst rund und nicht die persönlichen Werte des Nutzers.
Unruhe und Trend gibt es nur für Firmen mit Kursreihe, also vor allem für heute noch gehandelte: Das beschönigt die Rendite
der unruhigen Aktien. Beim Absturzrisiko wirkt die Lücke in die andere Richtung, der echte Unterschied ist eher größer.
Aufruf nach rueckschau_regeln.py mit demselben Arbeitsordner: PYTHONPATH=src python scripts/studie_warnung.py ORDNER
Ergebnis: Feld „warnung“ in src/aktien_radar/rueckschau.json
"""

from __future__ import annotations

import json
import sys
from datetime import date
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd
from studie_tenbagger import FALSCH, NACHGEPRUEFT, boersenwerte
from studie_verkauf import DECKEL, JAHRE, MIN_WERT, ZIEL, firmenjahre, vergleich

from aktien_radar import secdaten as sec
from aktien_radar.tenbagger import us_firmen

GELD, UNRUHE, MARGE, ABSTURZ = 0.6, 0.75, 2.0, 0.7
D = date.fromisoformat


def hinweise(auftrag) -> list[dict]:
    datei, kurs = auftrag
    daten, out = json.loads(Path(datei).read_text()), []
    p, g, cik = boersenwerte(daten["dei"]), daten["g"], int(Path(datei).stem)
    if cik in FALSCH or not p or max(p.values()) < 2 * MIN_WERT:
        return out
    for jahr in JAHRE:
        tage = [e for e in p if D(e).year == jahr]
        m = sec.merkmale(g, min(tage), ganz=True) if tage and p[min(tage)] >= MIN_WERT else None
        if not m:
            continue

        def drei(felder):
            reihe = sec.jahreswerte(g, felder, min(tage))
            enden = [sec.nahe(reihe, sec.jahre_vor(m["ende"], n) if n else D(m["ende"]), 20) for n in range(3)]
            return [reihe[e][0] if e else None for e in enden]

        geld, invest, gewinn = drei(sec.CASHFLOW), drei(sec.INVEST), drei(sec.GEWINN)
        z = {"cik": cik, "j": jahr, "geld": None, "unruhe": None, "trend": None}
        if None not in geld and None not in gewinn and sum(gewinn) > 0:
            z["geld"] = (sum(geld) - sum(x or 0 for x in invest)) / sum(gewinn)
        if kurs is not None:
            s = kurs[(kurs.index <= f"{jahr}-06-01") & (kurs.index >= f"{jahr - 3}-06-01")]
            if len(s) >= 24:
                z["unruhe"], z["trend"] = float(s.pct_change().std()), float(s.iloc[-1] / s.iloc[-10:].mean() - 1)
        out.append(z)
    return out


def anteil(b: pd.DataFrame, zeichen: pd.Series, grenze: float = ABSTURZ) -> dict:
    """Wie oft der Kurs unter die Grenze fiel (sonst um mehr als 30 %), mit und ohne Zeichen; Verhältnis mit Spanne aus Ziehungen ganzer Firmen."""
    tief = (b.f.astype(float) <= grenze).astype(int)
    s = pd.DataFrame({"a": tief * zeichen, "na": zeichen.astype(int), "b": tief * ~zeichen, "nb": (~zeichen).astype(int)}).groupby(b.cik).sum().to_numpy()
    rng, v = np.random.default_rng(1), []
    for _ in range(1000):
        q = s[rng.integers(0, len(s), len(s))].sum(0)
        v.append((q[0] / q[1]) / (q[2] / q[3]) if q[1] and q[2] else np.nan)
    q = s.sum(0)
    return {"mit": round(q[0] / q[1] * 100, 1), "ohne": round(q[2] / q[3] * 100, 1), "mal": round((q[0] / q[1]) / (q[2] / q[3]), 1),
            "malvon": round(float(np.nanpercentile(v, 2.5)), 1), "malbis": round(float(np.nanpercentile(v, 97.5)), 1)}


def main(ordner: str) -> int:
    d, rueckschau, index = firmenjahre(ordner)
    ordner = Path(ordner)
    kuerzel, kurse = {**{u["cik"]: u["t"] for u in us_firmen()}, **NACHGEPRUEFT}, pd.read_pickle(ordner / "kurse.pkl")
    auftraege = [(str(x), kurse[kuerzel[int(x.stem)]].dropna() if kuerzel.get(int(x.stem)) in kurse else None) for x in sorted(ordner.glob("*.json"))]
    with Pool(4) as pool:
        h = pd.DataFrame([z for l in pool.imap_unordered(hinweise, auftraege, chunksize=50) for z in l])
    g = d.groupby("cik")
    d["hoch"] = (d.mg / ((g.mg.shift(1) + g.mg.shift(2) + g.mg.shift(3)) / 3)).where(g.j.shift(3) == d.j - 3)
    d = d.merge(h, on=["cik", "j"], how="left")
    b = d[(d.g3 == 1) & (d.ug >= 0) & (d.ro >= 8) & d.f.notna()].copy()
    b["x"] = b.f.astype(float).clip(upper=DECKEL) - 1 - b.j.map(index)
    rang = b.groupby("j").unruhe.rank(pct=True)
    zeichen = {"geld": (b.geld < GELD, b.geld.notna()), "unruhe": (rang > UNRUHE, rang.notna()), "trend": (b.trend < 0, b.trend.notna()),
               "marge": (b.hoch > MARGE, b.hoch.notna())}
    alle = b.geld.notna() & rang.notna()
    zahl = sum(z.fillna(False).astype(int) for z, _ in zeichen.values())
    zeichen["eine"], zeichen["zwei"] = (zahl >= 1, alle), (zahl >= 2, alle)
    aus = {"stand": date.today().isoformat(), "faelle": len(b), "von": int(b.j.min()), "bis": int(b.j.max()) + 1,
           "zeichen": {k: {**vergleich(b[da], z[da]), **anteil(b[da], z[da])} for k, (z, da) in zeichen.items()}}
    ZIEL.write_text(json.dumps({**rueckschau, "warnung": aus}, separators=(",", ":")), encoding="utf-8")
    for k, z in aus["zeichen"].items():
        print(k, z)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
