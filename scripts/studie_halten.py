"""Wie lange halten? Ein Depot aus zwölf zufällig gewählten guten US-Firmen, 2011 bis 2025, mit Steuer und Gebühren.

Zur Jahresmitte werden freie Plätze mit zufälligen guten Firmen gefüllt (drei Jahre Gewinn, Umsatz über drei Jahre nicht gesunken,
Kapitalrendite ab 8 %). Vier Regeln entscheiden, wann eine Aktie wieder geht. Gewinner werden nicht zurückgestutzt.
Steuer: 26,375 % auf Gewinne beim Verkauf und am Ende, Verluste mindern spätere Gewinne, ohne Freibetrag. Gebühr: 0,25 % je Kauf und Verkauf.
Verschwindet eine Firma, zählt ihr letzter Wert (Übernahmen brachten oft mehr, Pleiten weniger). Ohne Dividenden, auch beim Index.
Aufruf nach rueckschau_regeln.py mit demselben Arbeitsordner: PYTHONPATH=src python scripts/studie_halten.py ORDNER
Ergebnis: Feld „halten“ in src/aktien_radar/rueckschau.json
"""

from __future__ import annotations

import json
import sys
from datetime import date

import numpy as np
from studie_verkauf import DECKEL, JAHRE, ZIEL, firmenjahre

STEUER, GEBUEHR, PLAETZE, LAEUFE, FREI_ETF = 0.26375, 0.0025, 12, 1000, 0.3
ANZAHLEN = (3, 5, 8, 12, 20, 40)
REGELN = {"jahr": "geht, sobald die Firma nicht mehr als gut gilt", "umsatz": "geht, wenn der Jahresumsatz sinkt",
          "umsatz5": "geht, wenn der Jahresumsatz um mehr als 5 % sinkt", "nie": "bleibt immer"}


def depot(gut: dict, geht, faktor: dict, index: dict, rng, plaetze: int = PLAETZE) -> tuple[float, float]:
    """Endwert von 1 nach Steuer und Zahl der Verkäufe."""
    bar, stand, verlust, verkaeufe = 1.0, {}, 0.0, 0
    for j in JAHRE:
        for c in [c for c in stand if (c, j) not in faktor or geht(c, j)]:
            wert, einstand = stand.pop(c)
            gewinn = wert * (1 - GEBUEHR) - einstand
            anrechenbar = min(verlust, max(gewinn, 0))
            verlust += max(-gewinn, 0) - anrechenbar
            bar += wert * (1 - GEBUEHR) - max(gewinn - anrechenbar, 0) * STEUER
            verkaeufe += 1
        wahl = [c for c in gut[j] if c not in stand]
        frei = min(plaetze - len(stand), len(wahl))
        if frei > 0:
            je = bar / frei
            for i in rng.choice(len(wahl), frei, replace=False):
                stand[wahl[i]] = [je * (1 - GEBUEHR), je]
            bar = 0.0
        for c, x in stand.items():
            f = faktor[c, j]
            x[0] *= f if f == f else 1 + index[j]  # Kurs unbekannt: entwickelt sich wie der Index
    gewinn = sum(w * (1 - GEBUEHR) - e for w, e in stand.values())
    return bar + sum(w * (1 - GEBUEHR) for w, _ in stand.values()) - max(gewinn - verlust, 0) * STEUER, verkaeufe


def main(ordner: str) -> int:
    d, rueckschau, index = firmenjahre(ordner)
    faktor = {(c, j): f for c, j, f in zip(d.cik, d.j, d.f.astype(float).clip(upper=DECKEL))}
    umsatz = {(c, j): w for c, j, w in zip(d.cik, d.j, d.w1)}
    ok = d[(d.g3 == 1) & (d.ug >= 0) & (d.ro >= 8)]
    gut = {j: list(ok[ok.j == j].cik) for j in JAHRE}
    menge = {(c, j) for j, l in gut.items() for c in l}
    sinkt = lambda grenze: lambda c, j: umsatz[c, j] == umsatz[c, j] and umsatz[c, j] is not None and umsatz[c, j] < grenze
    geht = {"jahr": lambda c, j: (c, j) not in menge, "umsatz": sinkt(0), "umsatz5": sinkt(-5), "nie": lambda c, j: False}
    n, prozent = len(JAHRE), lambda w: round((w ** (1 / n) - 1) * 100, 1)
    aus = {"stand": date.today().isoformat(), "von": min(JAHRE), "bis": max(JAHRE) + 1, "plaetze": PLAETZE, "laeufe": LAEUFE, "regeln": {}}
    for k in REGELN:
        rng = np.random.default_rng(7)
        werte = [depot(gut, geht[k], faktor, index, rng) for _ in range(LAEUFE)]
        end = np.array([w for w, _ in werte])
        aus["regeln"][k] = {"mitte": prozent(np.median(end)), "pech": prozent(np.percentile(end, 5)), "glueck": prozent(np.percentile(end, 95)),
                            "verkaeufe": round(float(np.mean([v for _, v in werte])) / n, 1)}
    aus["anzahl"] = {}
    for zahl in ANZAHLEN:  # dieselbe Regel „Umsatz sinkt“, nur mit mehr oder weniger Aktien
        rng = np.random.default_rng(7)
        end = np.array([depot(gut, geht["umsatz"], faktor, index, rng, zahl)[0] for _ in range(LAEUFE)])
        aus["anzahl"][str(zahl)] = {"mitte": prozent(np.median(end)), "pech": prozent(np.percentile(end, 5)), "glueck": prozent(np.percentile(end, 95))}
    ziel = float(np.prod([1 + index[j] for j in JAHRE]))
    etf = ziel - (ziel - 1) * STEUER * (1 - FREI_ETF)  # Aktien-ETF: 30 % des Gewinns steuerfrei, Verkauf am Ende
    aus["etf"] = prozent(etf)
    ZIEL.write_text(json.dumps({**rueckschau, "halten": aus}, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(aus, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
