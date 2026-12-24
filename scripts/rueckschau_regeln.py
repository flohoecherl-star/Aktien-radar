"""Daten für den Regel-Check der Seite: Kennzahlen und Kursentwicklung aller größeren US-Firmen, Jahr für Jahr.

Die Seite rechnet damit im Browser aus, was die eigenen Kriterien früher gebracht hätten. Hier steht keine Schwelle,
nur neutrale Messwerte. Quelle SEC (auch verschwundene Firmen), Kurse wie in studie_tenbagger.py:
echte Kurse, wo es sie gibt, sonst Streubesitzwert geteilt durch Aktienzahl.
Aufruf nach studie_tenbagger.py mit demselben Arbeitsordner: PYTHONPATH=src python scripts/rueckschau_regeln.py ORDNER
Ergebnis: src/aktien_radar/rueckschau.json
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import pandas as pd
from studie_tenbagger import FALSCH, NACHGEPRUEFT, boersenwerte, kursfaktor

from aktien_radar import secdaten as sec
from aktien_radar.fundamente import STEUERFAKTOR
from aktien_radar.tenbagger import erfuellt, us_firmen

JAHRE = range(2011, 2025)
MIN_WERT = 1e9
SPRUNG = (0.25, 3.0)  # berechnete Kurse außerhalb davon sind meist Börsengang oder Eingabefehler: Beobachtung zählt nicht
SPALTEN = ["j", "w", "ug", "mg", "ro", "nd", "kg", "ak", "g3", "fc", "tb", "f", "c", "u1"]  # c: laufende Nummer der Firma, u1: Umsatz zum Vorjahr in %
D = date.fromisoformat


def kennzahlen(g: dict, tag: str, wert: float) -> dict | None:
    m = sec.merkmale(g, tag, ganz=True)  # ganzer Umsatz wie bei den Kennzahlen der Seite
    if not m or (D(tag) - D(m["ende"])).days > 460 or m["umsatz"] <= 0 or m["gewinn"] is None:
        return None
    reihen = {}

    def hole(felder, vor=0):
        if felder not in reihen:
            reihen[felder] = sec.jahreswerte(g, felder, tag)
        k = sec.nahe(reihen[felder], sec.jahre_vor(m["ende"], vor) if vor else D(m["ende"]), 20)
        return reihen[felder][k][0] if k else None

    u, ek, bar = m["umsatz"], hole(sec.EIGENKAPITAL), hole(sec.BARGELD)
    if m["operativ"] is None or ek is None or bar is None:
        return None  # Banken, Versicherer, unvollständige Berichte: Kapitalrendite und Schulden nicht prüfbar
    schulden, ab = hole(sec.SCHULDEN) or 0, hole(sec.ABSCHREIBUNG) or 0
    kapital, ebitda = ek + schulden - bar, m["operativ"] + ab
    gewinne = [hole(sec.GEWINN, n) for n in range(3)]
    fcf = [None if hole(sec.CASHFLOW, n) is None else hole(sec.CASHFLOW, n) - (hole(sec.INVEST, n) or 0) for n in range(3)]
    ak = sec.aktienfaktor({sec.AKTIEN[0]: _bis(g, tag)}, sec.jahre_vor(m["ende"], 1).isoformat(), m["ende"])
    grenze = lambda v, lo, hi: None if v is None else round(min(max(v, lo), hi), 1)
    return {"ug": grenze(m["wachstum3"] * 100 if m.get("wachstum3") is not None else None, -99, 999),
            "mg": grenze(m["gewinn"] / u * 100, -999, 999),
            "ro": grenze((m["operativ"] * STEUERFAKTOR / kapital * 100) if kapital > 0 else (999 if m["operativ"] > 0 else 0), -99, 999),
            "nd": grenze((schulden - bar) / ebitda if ebitda > 0 else 99, -99, 99),
            "kg": grenze(wert / m["gewinn"] if m["gewinn"] > 0 else -1, -1, 999),
            "ak": grenze((ak - 1) * 100 if ak else None, -99, 999),
            "g3": None if None in gewinne else int(min(gewinne) > 0),
            "fc": None if None in fcf else int(sum(fcf) > 0), "tb": int(erfuellt(sec.merkmale(g, tag)))}


def _bis(g: dict, tag: str) -> dict:
    return {"shares": [z for z in g.get(sec.AKTIEN[0], {}).get("shares", []) if z[3] <= tag]}


def main(ordner: str) -> int:
    ordner = Path(ordner)
    kuerzel = {**{u["cik"]: u["t"] for u in us_firmen()}, **NACHGEPRUEFT}
    kurse = pd.read_pickle(ordner / "kurse.pkl")
    nummern: dict[int, int] = {}
    zeilen, zahl = [], {"echt": 0, "berechnet": 0, "weg": 0, "ohne": 0}
    for datei in sorted(ordner.glob("*.json")):
        cik = int(datei.stem)
        daten = json.loads(datei.read_text())
        p = boersenwerte(daten["dei"])
        if cik in FALSCH or not p or max(p.values()) < MIN_WERT:
            continue
        g, t = daten["g"], kuerzel.get(cik)
        kurs = kurse[t].dropna() if t in kurse else None
        umsatz = sec.jahreswerte(g, sec.UMSATZ)
        for jahr in JAHRE:
            tage = [e for e in p if D(e).year == jahr]
            if not tage or p[min(tage)] < MIN_WERT:
                continue
            tag = min(tage)
            z = kennzahlen(g, tag, p[tag])
            if z is None:
                continue
            ziel = date(jahr + 1, D(tag).month, min(D(tag).day, 28))
            ende = sec.nahe(p, ziel, 100)
            f = kursfaktor(kurs, tag, ende or ziel.isoformat())
            if f:
                zahl["echt"] += 1
            elif ende is None:
                f = 1.0  # übernommen, von der Börse genommen oder pleite: zählt mit 0 % Änderung
                zahl["weg"] += 1
            else:
                n0 = [x for x in umsatz if 0 < (D(x) - D(tag)).days <= 370]
                n1 = [x for x in umsatz if 0 < (D(x) - D(ende)).days <= 370]
                a = sec.aktienfaktor(g, min(n0), min(n1)) if n0 and n1 else None
                f = p[ende] / p[tag] / a if a else None
                if f is None or not SPRUNG[0] <= f <= SPRUNG[1]:
                    zahl["ohne"] += 1
                    continue
                zahl["berechnet"] += 1
            u1 = sec.merkmale(g, tag, ganz=True).get("wachstum1")
            z.update(j=jahr, w=round(p[tag] / 1e9, 1), f=round((f - 1) * 100), c=nummern.setdefault(cik, len(nummern)),
                     u1=None if u1 is None else round(min(u1, 9.99) * 100, 1))
            zeilen.append([z[s] for s in SPALTEN])
    s = kurse["^GSPC"].dropna()
    index = {j: round(100 * (s[s.index == f"{j + 1}-06-01"].iloc[0] / s[s.index == f"{j}-06-01"].iloc[0] - 1), 1) for j in JAHRE}
    zeilen.sort(key=lambda z: (z[0], z[1]))
    ziel = Path(__file__).resolve().parents[1] / "src/aktien_radar/rueckschau.json"
    alt = json.loads(ziel.read_text(encoding="utf-8")) if ziel.exists() else {}  # Ergebnisse der anderen Studien bleiben
    ziel.write_text(json.dumps({**alt, "stand": date.today().isoformat(), "spalten": SPALTEN, "index": index, "zahl": zahl,
                                "zeilen": zeilen}, separators=(",", ":")), encoding="utf-8")
    print(len(zeilen), zahl, ziel.stat().st_size)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
