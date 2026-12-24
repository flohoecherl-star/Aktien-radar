"""Liefen Dividendenaktien besser? US-Firmen mit drei Jahren Gewinn, einschließlich der verschwundenen, Rendite MIT Dividende.

Dividenden aus den Jahresberichten (SEC, Frames-Schnittstelle: eine Datei je Jahr für alle Firmen). Zur Jahresmitte zählt die Dividende
des letzten Kalenderjahres geteilt durch den Börsenwert als Rendite; danach ein Jahr halten. Zur Kursänderung kommt die im laufenden
Kalenderjahr gezahlte Dividende dazu. Vergleich gegen die übrigen Firmen desselben Jahres, Spanne per Bootstrap über Firmen.
Vor Steuern. Der S&P 500 steht hier ohne Dividende und taugt deshalb nicht zum Vergleich.
Aufruf: PYTHONPATH=src python scripts/studie_dividende.py ORDNER [CACHE-ORDNER]. Ergebnis: Feld „dividende“ in rueckschau.json
"""

from __future__ import annotations

import json
import sys
import time
from datetime import date
from pathlib import Path

import pandas as pd
import requests
from studie_verkauf import DECKEL, JAHRE, ZIEL, firmenjahre, vergleich

from aktien_radar.universe import USER_AGENT

FELDER = ("PaymentsOfDividendsCommonStock", "PaymentsOfDividends", "PaymentsOfOrdinaryDividends")
URL = "https://data.sec.gov/api/xbrl/frames/us-gaap/{}/USD/CY{}.json"
MIN_MRD, UNSINN = 2, 0.25  # über 25 % ist eine Sonderausschüttung oder ein Datenfehler


def gezahlt(cache: Path) -> dict[tuple[int, int], float]:
    """{(CIK, Kalenderjahr): gezahlte Dividende in Mrd. $}. Das erste Feld, das eine Firma nennt, zählt."""
    out: dict = {}
    for jahr in range(min(JAHRE) - 1, max(JAHRE) + 1):
        for feld in FELDER:
            datei = cache / f"{feld}_{jahr}.json"
            if not datei.exists():
                r = requests.get(URL.format(feld, jahr), headers={"User-Agent": USER_AGENT}, timeout=60)
                r.raise_for_status()
                datei.write_text(json.dumps([[x["cik"], x["val"]] for x in r.json()["data"]]))
                time.sleep(0.3)
            for cik, wert in json.loads(datei.read_text()):
                out.setdefault((int(cik), jahr), max(wert, 0) / 1e9)
    return out


def main(ordner: str, cache: str | None = None) -> int:
    d, rueckschau, index = firmenjahre(ordner)
    div = gezahlt(Path(cache or ordner))
    d = d[d.f.notna() & (d.w >= MIN_MRD) & (d.g3 == 1)].copy()
    d["y"] = [div.get((c, j - 1), 0.0) / w for c, j, w in zip(d.cik, d.j, d.w)]
    d["zahlt"] = [div.get((c, j), div.get((c, j - 1), 0.0)) / w for c, j, w in zip(d.cik, d.j, d.w)]
    d = d[(d.y < UNSINN) & (d.zahlt < UNSINN)]
    d["x"] = d.f.astype(float).clip(upper=DECKEL) - 1 + d.zahlt
    gruppen = {"keine": d.y == 0, "klein": (d.y > 0) & (d.y < 0.03), "ab3": d.y >= 0.03, "ab5": d.y >= 0.05}
    zeile = lambda b, m: {**vergleich(b, m), "rendite": round(float(b.y[m].mean()) * 100, 1), "gesamt": round(float(b[m].groupby("j").x.mean().mean()) * 100, 1),
                          "streu": round(float(b[m].groupby("j").x.std().mean()) * 100)}
    aus = {"stand": date.today().isoformat(), "von": min(JAHRE), "bis": max(JAHRE) + 1, "faelle": len(d), "firmen": int(d.cik.nunique()),
           "gruppen": {k: zeile(d, m) for k, m in gruppen.items()}, "haelften": {}}
    for k, m in gruppen.items():
        aus["haelften"][k] = [vergleich(d[t], m[t])["u"] for t in (d.j <= 2017, d.j > 2017)]
    ZIEL.write_text(json.dumps({**rueckschau, "dividende": aus}, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(aus, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
