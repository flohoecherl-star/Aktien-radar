"""Rückschau: Welche Kennzahlen helfen zusätzlich, und schaden Verluste? Alle Kombinationen, mit Gegenprobe.

Gesucht wird in den Jahrgängen 2010 bis 2015 (Kurs in 10 Jahren verzehnfacht), geprüft in 2016 bis 2018 (bis 2025
verfünffacht). Dazu die beste Regel, wenn die Kursentwicklung unter den Firmen zufällig vertauscht wird: Nur was darüber
liegt, ist mehr als Glück beim Probieren.
Aufruf: PYTHONPATH=src python scripts/studie_kombi.py ARBEITSORDNER (zuerst studie_tenbagger.py mit demselben Ordner)
Ergebnis: Feld „kombi“ in src/aktien_radar/tenbagger_studie.json
"""

from __future__ import annotations

import itertools
import json
import statistics
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

import studie_tenbagger as t
from aktien_radar import secdaten as sec
from aktien_radar.tenbagger import BRUTTO_AB, FORSCHUNG_AB, VERLUST_BIS, us_firmen

MIN_FIRMEN, ZUFALL, KARTE_UMSATZ, KARTE_GELD = 100, 200, 500e6, .15


def laden(ordner: Path) -> tuple[list[dict], list[dict]]:
    kuerzel = {**{u["cik"]: u["t"] for u in us_firmen()}, **t.NACHGEPRUEFT}
    kurse = pd.read_pickle(ordner / "kurse.pkl")
    reihe = {c: kurse[x].dropna() for c, x in kuerzel.items() if x in kurse and kurse[x].notna().any()}
    suche, probe = [], []
    for datei in sorted(p for p in ordner.glob("*.json") if p.stem.isdigit()):
        c, d = int(datei.stem), json.loads(datei.read_text())
        um = sec.jahreswerte(d["g"], sec.UMSATZ)
        for ziel, liste, jahre in ((None, suche, t.START), (2025, probe, t.PROBE)):
            for z in t.beobachtungen(c, d, jahre, ziel, reihe.get(c)):
                if "m" not in z:
                    continue
                m, e = z["m"], z["m"]["ende"]
                u = m["umsatz"]
                f = sec.aktienfaktor(d["g"], sec.jahre_vor(e, 3).isoformat(), e)
                spaeter = date.fromisoformat(e)
                k = sec.nahe(um, date(spaeter.year + 3, spaeter.month, min(spaeter.day, 28)), 25)
                z.update(verw=f - 1 if f else None, kuv=z["wert"] / u, gm=m["gewinn"] / u, w=m.get("wachstum3"), cf=m["cashflow"],
                         brm=(m["brutto"] or 0) / u, ba=(m["brutto"] or 0) / m["vermoegen"] if m["vermoegen"] else 0,
                         fe=(m["forschung"] or 0) / u, fm=((m["cashflow"] or 0) - (m["invest"] or 0)) / u,
                         danach=(um[k][0] / u) ** (1 / 3) - 1 if k and um[k][0] > 0 else None)
                liste.append(z)
    return suche, probe


def ab(feld, wert):
    return lambda z: z[feld] is not None and z[feld] >= wert


BAUSTEINE = [
    [None, lambda z: z["gm"] > 0, lambda z: z["gm"] <= 0],
    [None, ab("w", .1), ab("w", .2), ab("w", .3)],
    [None, ab("fe", .08), ab("fe", .15)],
    [None, ab("ba", .3), ab("ba", .5)],
    [None, ab("brm", .5), ab("brm", .7)],
    [None, lambda z: (z["cf"] or 0) > 0, lambda z: z["cf"] is not None and z["cf"] <= 0],
    [None, lambda z: z["wert"] < 2e9, lambda z: z["wert"] < 5e8],
    [None, lambda z: z["kuv"] <= 2, lambda z: z["kuv"] <= 5, lambda z: z["kuv"] > 5],
    [None, lambda z: z["verw"] is not None and z["verw"] <= .15]]


def matrix(zeilen: list[dict], kombis: list[tuple]) -> np.ndarray:
    masken = [[np.ones(len(zeilen), bool) if f is None else np.array([bool(f(z)) for z in zeilen]) for f in teil] for teil in BAUSTEINE]
    out = np.empty((len(kombis), len(zeilen)), np.float32)
    for i, k in enumerate(kombis):
        out[i] = np.logical_and.reduce([m[j] for m, j in zip(masken, k)])
    return out


def alle_kombinationen(suche: list[dict], probe: list[dict]) -> dict:
    kombis = list(itertools.product(*[range(len(x)) for x in BAUSTEINE]))
    a, b = matrix(suche, kombis), matrix(probe, kombis)
    ya = np.array([z.get("faktor", 0) >= 10 for z in suche], np.float32)
    yb = np.array([z.get("faktor", 0) >= 5 for z in probe], np.float32)
    firma = np.unique([z["cik"] for z in suche], return_inverse=True)[1]
    je = np.zeros((len(suche), firma.max() + 1), np.float32)
    je[np.arange(len(suche)), firma] = 1
    teile = range(0, len(kombis), 500)
    genug = np.concatenate([((a[i:i + 500] @ je) > 0).sum(1) for i in teile]) >= MIN_FIRMEN
    n = np.maximum(a.sum(1), 1)
    q = np.where(genug, a @ ya / n, 0)
    beste = int(np.argmax(q))
    anteil, zufall = np.array([ya[firma == k].mean() for k in range(firma.max() + 1)]), np.random.default_rng(1)
    y = np.stack([anteil[zufall.permutation(len(anteil))][firma] for _ in range(ZUFALL)], 1).astype(np.float32)
    p = np.concatenate([a[i:i + 500] @ y / n[i:i + 500, None] for i in teile])
    p[~genug] = 0
    return {"n": len(kombis), "beste": round(100 * float(q[beste]), 1), "beste_probe": round(100 * float((b @ yb)[beste] / b.sum(1)[beste]), 1),
            "glueck": round(100 * float(np.quantile(p.max(0), .95)), 1)}


def karte(suche: list[dict], probe: list[dict]) -> dict:
    """Vier Felder der Tenbagger-Karte: Umsatz ab 500 Mio. $ und freies Geld ab 15 % vom Umsatz, unter Firmen mit den Merkmalen und
    höchstens kleinem Verlust. Dazu, welche einfachen Filter in dieser Gruppe halfen (mit und ohne)."""
    kurz = lambda q: {x: q[x] for x in ("n", "firmen", "quote", "von", "bis", "weg")}
    kern = lambda z: z["fe"] >= FORSCHUNG_AB and z["ba"] >= BRUTTO_AB and z["gm"] > VERLUST_BIS
    aus = {}
    for name, gross, stark in (("klein_schwach", 0, 0), ("klein_stark", 0, 1), ("gross_schwach", 1, 0), ("gross_stark", 1, 1)):
        f = lambda z: kern(z) and (z["m"]["umsatz"] >= KARTE_UMSATZ) == gross and (z["fm"] >= KARTE_GELD) == stark
        aus[name] = {"suche": kurz(t.quote([z for z in suche if f(z)], 10)), "probe": kurz(t.quote([z for z in probe if f(z)], 5))}
    filter_ = {"ak": lambda z: z["verw"] is not None and z["verw"] <= .05, "wert": lambda z: 2e9 <= z["wert"] < 2e10,
               "om": lambda z: (z["m"]["operativ"] or 0) / z["m"]["umsatz"] >= .1, "w3": lambda z: z["w"] is not None and z["w"] >= .2}
    aus["filter"] = {k: {n: {"suche": kurz(t.quote([z for z in suche if kern(z) and f(z) == ja], 10)), "probe": kurz(t.quote([z for z in probe if kern(z) and f(z) == ja], 5))}
                         for n, ja in (("mit", True), ("ohne", False))} for k, f in filter_.items()}
    return aus


def main(ordner: str) -> int:
    suche, probe = laden(Path(ordner))
    kern = lambda z: z["fe"] >= FORSCHUNG_AB and z["ba"] >= BRUTTO_AB
    vierzig = lambda z: z["w"] is not None and z["w"] + z["fm"] >= .4
    gruppen = {"alle": lambda z: True, "gewinn": lambda z: z["gm"] > 0, "verlust": lambda z: z["gm"] <= 0,
               "kern_gewinn": lambda z: kern(z) and z["gm"] > 0, "kern_verlust": lambda z: kern(z) and VERLUST_BIS < z["gm"] <= 0,
               "kern_grosser_verlust": lambda z: kern(z) and z["gm"] <= VERLUST_BIS,
               "kern_40": lambda z: kern(z) and vierzig(z), "kern_nicht40": lambda z: kern(z) and z["w"] is not None and not vierzig(z)}
    kurz = lambda q: {k: q[k] for k in ("n", "firmen", "quote", "von", "bis", "weg")}
    danach = {}
    for name, von, bis in (("langsam", -9, .2), ("schnell", .2, .4), ("rasant", .4, 9e9)):
        for g in ("gewinn", "verlust"):
            w = [z["danach"] for z in suche + probe if gruppen[g](z) and z["w"] is not None and von <= z["w"] < bis and z["danach"] is not None]
            danach.setdefault(name, {})[g] = round(100 * statistics.median(w), 1)
    out = {"stand": date.today().isoformat(), "gruppen": {k: {"suche": kurz(t.quote([z for z in suche if f(z)], 10)),
           "probe": kurz(t.quote([z for z in probe if f(z)], 5))} for k, f in gruppen.items()},
           "danach": danach, "karte": karte(suche, probe), "kombinationen": alle_kombinationen(suche, probe)}
    ziel = Path(__file__).resolve().parents[1] / "src/aktien_radar/tenbagger_studie.json"
    studie = json.loads(ziel.read_text(encoding="utf-8")) | {"kombi": out}
    ziel.write_text(json.dumps(studie, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
