"""Was sagt ein Kurszeichen über das Jahr danach? Alle Aktien des Radars, Wochenkurse der letzten zehn Jahre.

Zeichen: zum n-ten Mal in Folge ein Wochenschluss unter dem Schnitt der letzten 40 Wochen (entspricht der 200-Tage-Linie) oder erstmals
ein bestimmter Abstand zum höchsten Wochenschluss der letzten zwei Jahre. Gemessen wird die Rendite der 52 Wochen danach gegen den Schnitt
aller Aktien derselben Woche. Unsicherheit: Ziehungen ganzer Jahre, weil benachbarte Wochen fast dieselben Fälle enthalten.
Grenze: nur heutige Indexmitglieder. Pleiten fehlen, und wer stark stieg, kam eher in den Index. Beides verzerrt.
Aufruf: python scripts/studie_linie.py [Ordner mit kurse/ und ranking.json, sonst data/web]
Ergebnis: Feld „linie“ in src/aktien_radar/rueckschau.json
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
ZIEL = REPO / "src/aktien_radar/rueckschau.json"
WOCHEN, SCHNITT, HOCH, DECKEL = 52, 40, 104, 2.0  # Deckel: höchstens +200 % je Fall, damit Ausreißer nicht den Schnitt machen
FREITAGE, ABSTAENDE = (1, 4, 13), (0.2, 0.3, 0.4, 0.5)


def wochenkurse(ordner: Path) -> pd.DataFrame:
    firma = {f"{r['m']}:{r['t']}": r.get("dl") or f"{r['m']}:{r['t']}" for r in json.loads((ordner / "ranking.json").read_text())["rows"]}
    reihen, da = {}, set()
    for datei in sorted((ordner / "kurse").glob("*.json")):
        for k, x in json.loads(datei.read_text()).items():
            if k in firma and firma[k] not in da:
                da.add(firma[k])
                reihen[k] = pd.Series(x["wc"], index=[round((x["w0"] + 7 * i) / 7) for i in range(len(x["wc"]))], dtype=float)
    p = pd.DataFrame(reihen).sort_index()
    return p.where(p > 0)


def in_folge(unter: pd.DataFrame) -> pd.DataFrame:
    a = unter.to_numpy().astype(int)
    for i in range(1, len(a)):
        a[i] = (a[i - 1] + 1) * a[i]
    return pd.DataFrame(a, unter.index, unter.columns)


def messen(zeichen: pd.DataFrame, rel: pd.DataFrame, danach: pd.DataFrame) -> dict:
    wert = rel.where(zeichen)
    je = pd.DataFrame({"s": wert.sum(axis=1), "n": wert.notna().sum(axis=1), "j": np.arange(len(wert)) // 52}).groupby("j").sum()
    je = je[je.n > 0]
    rng, zahl = np.random.default_rng(1), je[["s", "n"]].to_numpy()
    proben = [np.divide(*zahl[rng.integers(0, len(zahl), len(zahl))].sum(axis=0)) for _ in range(2000)]
    return {"n": int(je.n.sum()), "u": round(float(je.s.sum() / je.n.sum()) * 100, 1), "von": round(float(np.percentile(proben, 2.5)) * 100, 1),
            "bis": round(float(np.percentile(proben, 97.5)) * 100, 1), "jahre": len(je), "schlechter": int((je.s < 0).sum()),
            "median": round(float(danach.where(zeichen & rel.notna()).stack().median() - danach.where(rel.notna()).stack().median()) * 100, 1)}


def main(ordner: str | None = None) -> int:
    p = wochenkurse(Path(ordner) if ordner else REPO / "data/web")
    schnitt = p.rolling(SCHNITT, min_periods=SCHNITT).mean()
    danach = (p.shift(-WOCHEN) / p - 1).clip(upper=DECKEL).where(schnitt.notna())
    rel = danach.sub(danach.mean(axis=1), axis=0)
    folge, abstand = in_folge((p < schnitt) & schnitt.notna()), p / p.rolling(HOCH, min_periods=26).max() - 1
    aus = {"stand": date.today().isoformat(), "aktien": p.shape[1],
           "linie": {str(n): messen(folge == n, rel, danach) for n in FREITAGE},
           "hoch": {str(round(a * 100)): messen((abstand <= -a) & (abstand.shift(1) > -a), rel, danach) for a in ABSTAENDE}}
    ZIEL.write_text(json.dumps({**json.loads(ZIEL.read_text()), "linie": aus}, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(aus, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:2]))
