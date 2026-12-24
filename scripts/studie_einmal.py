"""Sind Aktien, die nur wegen eines Einmalgewinns günstig aussehen, schlechtere Käufe? Rückschau über US-Firmen, einschließlich der verschwundenen.

„Günstig“ ist das Drittel eines Jahres mit dem niedrigsten KGV auf den letzten Gewinn. Ein Einmalgewinn liegt vor, wenn der Nettogewinn
mindestens das 1,3-Fache des operativen Ergebnisses beträgt: Normal ist wegen Steuern und Zinsen weniger als das 1-Fache.
Verglichen wird die Rendite im Folgejahr mit den übrigen günstigen Firmen desselben Jahres. Grenzen vor der Auswertung festgelegt.
Aufruf nach rueckschau_regeln.py mit demselben Arbeitsordner: PYTHONPATH=src python scripts/studie_einmal.py ORDNER
Ergebnis: Feld „einmal“ in src/aktien_radar/rueckschau.json
"""

from __future__ import annotations

import json
import sys
from datetime import date

import pandas as pd
from studie_verkauf import DECKEL, ZIEL, firmenjahre, vergleich

FAKTOR = 1.3


def guenstig(b: pd.DataFrame, spalte: str) -> pd.Series:
    return b.groupby("j")[spalte].rank(pct=True) <= 1 / 3


def main(ordner: str) -> int:
    d, rueckschau, index = firmenjahre(ordner)
    b = d[(d.kg > 0) & d.f.notna()].copy()
    b["x"] = b.f.clip(upper=DECKEL) - 1 - b.j.map(index)
    b["einmal"] = b.mg >= FAKTOR * b.om.clip(lower=0)
    # KGV aus dem laufenden Geschäft: operatives Ergebnis nach 21 % Steuern statt Nettogewinn; Verlust landet hinten
    b["kgo"] = (b.kg * b.mg / (b.om * 0.79)).where(b.om > 0, 9999)
    g, gut = b[guenstig(b, "kg")], b[(b.g3 == 1) & (b.ug >= 0) & (b.ro >= 8)]
    gg = gut[guenstig(gut, "kg")]
    nur_a, nur_b = guenstig(b, "kg") & ~guenstig(b, "kgo"), guenstig(b, "kgo") & ~guenstig(b, "kg")
    tausch = b[nur_a | nur_b]
    aus = {"stand": date.today().isoformat(), "faelle": len(g), "firmen": int(g.cik.nunique()), "von": int(b.j.min()) , "bis": int(b.j.max()) + 1,
           "anteil": round(float(g.einmal.mean()) * 100, 1), "guenstig": vergleich(g, g.einmal), "gegen_alle": vergleich(b, guenstig(b, "kg") & b.einmal),
           "echt_guenstig": vergleich(b, guenstig(b, "kg") & ~b.einmal), "gute": vergleich(gg, gg.einmal),
           "haelften": [vergleich(k, k.einmal) for h in ((2011, 2017), (2018, 2024)) for k in [g[g.j.between(*h)]]],
           "tausch": vergleich(tausch, nur_a[tausch.index])}
    ZIEL.write_text(json.dumps({**rueckschau, "einmal": aus}, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(aus, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
