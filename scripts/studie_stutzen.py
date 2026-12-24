"""Gewinner laufen lassen oder stutzen? Dieselben Zufallsdepots wie in studie_halten.py (zwölf gute US-Firmen, 2011 bis 2025, verkauft
wird bei gesunkenem Jahresumsatz), nur der Umgang mit zu groß gewordenen Positionen unterscheidet sich.

Einmal im Jahr: Was über der Obergrenze liegt, wird verkauft, versteuert und gleichmäßig auf die Aktien darunter verteilt. „gleich“ stellt
jedes Jahr alle auf denselben Anteil. Alle Regeln sehen in jedem Durchlauf dieselben Aktien (paarweiser Vergleich).
Steuer 26,375 % auf Gewinne (Durchschnittskaufkurs), Verluste angerechnet, 0,25 % je Order, ohne Dividenden und Freibetrag.
Aufruf wie studie_halten.py. Ergebnis: Feld „stutzen“ in src/aktien_radar/rueckschau.json
"""

from __future__ import annotations

import json
import sys
from datetime import date

import numpy as np
from studie_halten import GEBUEHR, PLAETZE, STEUER
from studie_verkauf import DECKEL, JAHRE, ZIEL, firmenjahre

LAEUFE = 1500
GRENZEN = {"nie": None, "g30": 0.30, "g20": 0.20, "g15": 0.15, "gleich": 1 / PLAETZE}


def depot(gut, umsatz, faktor, index, rng, grenze) -> tuple[float, float, float]:
    """(Endwert von 1 nach Steuer, größter Anteil einer Aktie je Jahr im Schnitt, schlechtestes Jahr)."""
    bar, stand, verlust, anteile, werte = 1.0, {}, 0.0, [], []

    def verkauf(c, teil):
        nonlocal bar, verlust
        wert, einstand = stand[c][0] * teil, stand[c][1] * teil
        gewinn = wert * (1 - GEBUEHR) - einstand
        an = min(verlust, max(gewinn, 0))
        verlust += max(-gewinn, 0) - an
        bar += wert * (1 - GEBUEHR) - max(gewinn - an, 0) * STEUER
        stand[c][0] -= wert
        stand[c][1] -= einstand

    for j in JAHRE:
        for c in [c for c in stand if (c, j) not in faktor or (umsatz[c, j] is not None and umsatz[c, j] == umsatz[c, j] and umsatz[c, j] < 0)]:
            verkauf(c, 1)
            del stand[c]
        wahl = [c for c in gut[j] if c not in stand]
        frei = min(PLAETZE - len(stand), len(wahl))
        neu = [wahl[i] for i in rng.choice(len(wahl), frei, replace=False)] if frei > 0 else []
        if grenze and stand:
            ganz = bar + sum(w for w, _ in stand.values())
            for c in [c for c, (w, _) in stand.items() if w > grenze * ganz * 1.001]:
                verkauf(c, 1 - grenze * ganz / stand[c][0])
        if neu or bar > 1e-12:  # freie Plätze zuerst; ohne freie Plätze zu gleichen Teilen in die Aktien unter der Grenze
            ganz = bar + sum(w for w, _ in stand.values())
            ziele = neu or [c for c, (w, _) in stand.items() if not grenze or w < grenze * ganz * 0.999] or list(stand)
            je = bar / len(ziele)
            for c in ziele:
                s = stand.setdefault(c, [0.0, 0.0])
                s[0] += je * (1 - GEBUEHR)
                s[1] += je
            bar = 0.0
        ganz = sum(w for w, _ in stand.values())
        anteile.append(max(w for w, _ in stand.values()) / ganz)
        for c, x in stand.items():
            f = faktor[c, j]
            x[0] *= f if f == f else 1 + index[j]
        werte.append(sum(w for w, _ in stand.values()) / ganz - 1)
    gewinn = sum(w * (1 - GEBUEHR) - e for w, e in stand.values())
    ende = sum(w * (1 - GEBUEHR) for w, _ in stand.values()) - max(gewinn - verlust, 0) * STEUER
    return ende, max(anteile), min(werte)


def main(ordner: str) -> int:
    d, rueckschau, index = firmenjahre(ordner)
    faktor = {(c, j): f for c, j, f in zip(d.cik, d.j, d.f.astype(float).clip(upper=DECKEL))}
    umsatz = {(c, j): w for c, j, w in zip(d.cik, d.j, d.w1)}
    ok = d[(d.g3 == 1) & (d.ug >= 0) & (d.ro >= 8)]
    gut = {j: list(ok[ok.j == j].cik) for j in JAHRE}
    n, prozent = len(JAHRE), lambda w: round((float(w) ** (1 / n) - 1) * 100, 1)
    aus = {"stand": date.today().isoformat(), "von": min(JAHRE), "bis": max(JAHRE) + 1, "laeufe": LAEUFE, "regeln": {}}
    alle = {k: np.array([depot(gut, umsatz, faktor, index, np.random.default_rng(100 + i), g) for i in range(LAEUFE)]) for k, g in GRENZEN.items()}
    jahr = {k: a[:, 0] ** (1 / n) - 1 for k, a in alle.items()}
    for k, a in alle.items():
        diff = (jahr[k] - jahr["nie"]) * 100
        aus["regeln"][k] = {"mitte": prozent(np.median(a[:, 0])), "pech": prozent(np.percentile(a[:, 0], 5)), "glueck": prozent(np.percentile(a[:, 0], 95)),
                            "gross": round(float(np.median(a[:, 1])) * 100), "schlimm": round(float(np.median(a[:, 2])) * 100, 1),
                            "diff": round(float(np.median(diff)), 1), "besser": round(float((diff > 0).mean()) * 100)}
    ZIEL.write_text(json.dumps({**rueckschau, "stutzen": aus}, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(aus, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
