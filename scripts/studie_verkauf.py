"""Lohnt es sich zu verkaufen, wenn die Zahlen schlecht werden? Rückschau über US-Firmen, einschließlich der verschwundenen.

Ausgangspunkt sind Firmen, die im Vorjahr gut dastanden (drei Jahre Gewinn, Umsatz über drei Jahre nicht gesunken, Kapitalrendite ab 8 %).
Kommt ein neuer Jahresbericht, wird geprüft, ob ein Warnzeichen auftritt, und wie die Aktie im Jahr danach lief, verglichen mit den
Firmen desselben Jahres ohne dieses Zeichen. Die Grenzen sind bewusst rund und nicht die persönlichen Werte des Nutzers.
Unsicherheit: 1.000 Ziehungen ganzer Firmen (95 von 100 liegen in der Spanne).
Aufruf nach rueckschau_regeln.py mit demselben Arbeitsordner: PYTHONPATH=src python scripts/studie_verkauf.py ORDNER (unter einer Minute)
Ergebnis: Feld „verkauf“ in src/aktien_radar/rueckschau.json
"""

from __future__ import annotations

import json
import sys
from datetime import date
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd
from rueckschau_regeln import SPRUNG, kennzahlen
from studie_tenbagger import FALSCH, NACHGEPRUEFT, boersenwerte, kursfaktor

from aktien_radar import secdaten as sec
from aktien_radar.tenbagger import us_firmen

JAHRE = range(2011, 2025)
MIN_WERT = 5e8
DECKEL = 3.0  # Kursfaktor eines Jahres höchstens 3, damit einzelne Ausreißer nicht den Mittelwert machen
D = date.fromisoformat
ZIEL = Path(__file__).resolve().parents[1] / "src/aktien_radar/rueckschau.json"


def firma(auftrag) -> list[dict]:
    datei, kurs = auftrag
    daten = json.loads(Path(datei).read_text())
    p, g, cik = boersenwerte(daten["dei"]), daten["g"], int(Path(datei).stem)
    if cik in FALSCH or not p or max(p.values()) < 2 * MIN_WERT:
        return []
    umsatz, out = sec.jahreswerte(g, sec.UMSATZ), []
    for jahr in JAHRE:
        tage = [e for e in p if D(e).year == jahr]
        if not tage or p[min(tage)] < MIN_WERT:
            continue
        tag = min(tage)
        z = kennzahlen(g, tag, p[tag])
        if z is None:
            continue
        m = sec.merkmale(g, tag, ganz=True)
        ziel = date(jahr + 1, D(tag).month, min(D(tag).day, 28))
        ende = sec.nahe(p, ziel, 100)
        f = kursfaktor(kurs, tag, ende or ziel.isoformat())
        if not f and ende is None:
            f = 1.0  # übernommen, von der Börse genommen oder pleite: 0 % Änderung
        elif not f:
            n0 = [x for x in umsatz if 0 < (D(x) - D(tag)).days <= 370]
            n1 = [x for x in umsatz if 0 < (D(x) - D(ende)).days <= 370]
            a = sec.aktienfaktor(g, min(n0), min(n1)) if n0 and n1 else None
            f = p[ende] / p[tag] / a if a else None
            f = f if f and SPRUNG[0] <= f <= SPRUNG[1] else None
        out.append({"cik": cik, "j": jahr, "ende": m["ende"], "ug": z["ug"], "ro": z["ro"], "mg": z["mg"], "g3": z["g3"], "om": m["operativ"] / m["umsatz"] * 100, "ak": z["ak"], "fc": z["fc"],
                    "nd": z["nd"], "kg": z["kg"], "w": p[tag] / 1e9,
                    "w1": None if m.get("wachstum1") is None else m["wachstum1"] * 100, "f": f})
    return out


def vergleich(b: pd.DataFrame, zeichen: pd.Series) -> dict:
    """Unterschied der Rendite im Folgejahr in Prozentpunkten, je Jahr zentriert, mit Spanne."""
    r = b.x - b.groupby("j").x.transform("mean")
    t = pd.DataFrame({"a": r.where(zeichen, 0), "na": zeichen.astype(int), "b": r.where(~zeichen, 0), "nb": (~zeichen).astype(int)})
    s = t.groupby(b.cik).sum().to_numpy()
    rng = np.random.default_rng(1)
    zieh = lambda q: q[0] / q[1] - q[2] / q[3]
    proben = [zieh(s[rng.integers(0, len(s), len(s))].sum(0)) for _ in range(1000)]
    je = b[zeichen].groupby("j").x.mean() - b[~zeichen].groupby("j").x.mean()
    return {"n": int(zeichen.sum()), "u": round(zieh(s.sum(0)) * 100, 1), "von": round(float(np.percentile(proben, 2.5)) * 100, 1),
            "bis": round(float(np.percentile(proben, 97.5)) * 100, 1), "jahre": len(je.dropna()), "schlechter": int((je < 0).sum()),
            "index": round(float(b[zeichen].x.mean()) * 100, 1)}


def firmenjahre(ordner: str) -> tuple[pd.DataFrame, dict, dict]:
    """Alle Firmenjahre mit den Werten des Vorjahres (v_…), dazu rueckschau.json und die Rendite des S&P 500 je Jahr."""
    ordner = Path(ordner)
    kuerzel = {**{u["cik"]: u["t"] for u in us_firmen()}, **NACHGEPRUEFT}
    kurse = pd.read_pickle(ordner / "kurse.pkl")
    auftraege = [(str(d), kurse[t].dropna() if (t := kuerzel.get(int(d.stem))) in kurse else None) for d in sorted(ordner.glob("*.json"))]
    with Pool(4) as pool:
        d = pd.DataFrame([z for l in pool.imap_unordered(firma, auftraege, chunksize=50) for z in l]).sort_values(["cik", "j"])
    rueckschau = json.loads(ZIEL.read_text())
    index = {int(k): v / 100 for k, v in rueckschau["index"].items()}
    vor = d.groupby("cik")[["j", "ende", "ug", "ro", "mg", "g3", "f"]].shift(1).add_prefix("v_")
    return pd.concat([d, vor], axis=1), rueckschau, index


def main(ordner: str) -> int:
    d, rueckschau, index = firmenjahre(ordner)
    b = d[(d.v_j == d.j - 1) & (d.ende != d.v_ende) & (d.v_g3 == 1) & (d.v_ug >= 0) & (d.v_ro >= 8) & d.w1.notna() & d.f.notna()].copy()
    b["x"] = b.f.clip(upper=DECKEL) - 1 - b.j.map(index)
    zeichen = {"umsatz": b.w1 < 0, "umsatz5": b.w1 < -5, "marge": b.mg < b.v_mg * 0.67, "rendite": b.ro < 5, "verlust": b.mg < 0,
               "kurs": b.v_f <= 0.75, "kursgut": (b.v_f <= 0.75) & (b.w1 >= 0) & (b.mg >= b.v_mg * 0.67)}
    aus = {"stand": date.today().isoformat(), "faelle": len(b), "firmen": int(b.cik.nunique()), "von": min(JAHRE) + 1, "bis": max(JAHRE) + 1,
           "zeichen": {k: vergleich(b, m) for k, m in zeichen.items()},
           "haelften": [vergleich(b[b.j.between(*h)], b.w1[b.j.between(*h)] < 0) for h in ((2012, 2017), (2018, 2024))]}
    ZIEL.write_text(json.dumps({**rueckschau, "verkauf": aus}, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(aus, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
