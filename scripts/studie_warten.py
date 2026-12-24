"""Gleich kaufen oder auf einen Rücksetzer warten? Schreibt `warten` in rueckschau.json.

Alle Aktien des Radars, Wochenschlüsse der letzten zehn Jahre, ein Start je Quartal. „Gleich“ kauft zum heutigen Kurs. „Warten“ legt eine
Kaufzone x % tiefer und kauft dort, sobald ein Wochenschluss sie erreicht; nach WARTEN Wochen ohne Treffer kauft es zum dann gültigen
Kurs. Verglichen wird, wie viele Aktien man für dasselbe Geld bekommt (Kurs heute / eigener Kaufkurs), also ohne Annahme über später.
Spanne: Bootstrap über ganze Startquartale, weil alle Aktien eines Quartals denselben Markt sehen. Das wartende Geld bringt keine Zinsen.
Verzerrung: Es sind heutige Indexmitglieder, also eher Gewinner; das begünstigt den sofortigen Kauf. Deshalb zusätzlich („brems“): alle
Kurse so gebremst, dass sie im Schnitt nur um BREMSE im Jahr steigen, bei gleichem Auf und Ab.
„raten“: dasselbe Geld in sechs gleichen Teilen alle vier Wochen statt auf einmal, im Schnitt aller Aktien je Startquartal.
Aufruf: python scripts/studie_warten.py <Ordner mit ranking.json und kurse/>
"""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
ABSTAENDE, WARTEN, SCHRITT, ZIEHUNGEN, BREMSE = (5, 10, 15, 20), (26, 52), 13, 4000, 0.06


def messen(P, w: int, x: int):
    """(Fälle, Anteil mit Kauf in der Zone, Vorteil je Startquartal, mittlerer Aufschlag ohne Treffer)."""
    je, treffer, spaet = [], [], []
    for s in range(0, P.shape[1] - w - 1, SCHRITT):
        f = P[:, s:s + w + 1]
        f = f[np.isfinite(f).all(axis=1)]
        f = f / f[:, :1]
        hit = (f[:, 1:] <= 1 - x / 100).any(axis=1)
        kauf = np.where(hit, 1 - x / 100, f[:, -1])  # Limit: Kauf zum Zonenkurs
        je.append((1 / kauf - 1).mean())  # mehr (oder weniger) Stücke für dasselbe Geld
        treffer.append(hit)
        spaet.append(f[~hit, -1] - 1)
    t = np.concatenate(treffer)
    return len(t), float(t.mean()), np.array(je), float(np.median(np.concatenate(spaet)))


def main(web: str) -> None:
    reihen = [v for f in sorted((Path(web) / "kurse").glob("*.json")) for v in json.loads(f.read_text()).values() if v.get("wc")]
    n, w0 = max(len(v["wc"]) for v in reihen), min(v["w0"] for v in reihen)
    P = np.full((len(reihen), n + 1), np.nan)
    for i, v in enumerate(reihen):
        a = (v["w0"] - w0) // 7
        P[i, a:a + len(v["wc"])] = [x or np.nan for x in v["wc"]]
    erg = {"stand": date.today().isoformat(), "aktien": len(reihen), "von": (date(1970, 1, 1) + timedelta(days=w0)).isoformat()[:4], "f": {}}
    rng = np.random.default_rng(5)
    jahr = [np.nanmean(P[:, s + 52] / P[:, s]) - 1 for s in range(0, P.shape[1] - 52, SCHRITT)]
    erg["anstieg"] = round(float(np.mean(jahr)) * 100, 1)
    gebremst = P * ((1 + BREMSE) / (1 + np.mean(jahr))) ** (np.arange(P.shape[1]) / 52)
    for w in WARTEN:
        for x in ABSTAENDE:
            v, t, je, spaet = messen(P, w, x)
            zieh = np.sort([rng.choice(je, len(je)).mean() for _ in range(ZIEHUNGEN)])
            erg["f"][f"{x}-{w}"] = {"n": int(v), "treffer": round(t * 100), "mittel": round(float(je.mean()) * 100, 1),
                                    "von": round(float(zieh[ZIEHUNGEN // 40]) * 100, 1), "bis": round(float(zieh[-ZIEHUNGEN // 40]) * 100, 1),
                                    "teurer": round(spaet * 100), "brems": round(float(messen(gebremst, w, x)[2].mean()) * 100, 1)}
            print(w, x, erg["f"][f"{x}-{w}"])
    wochen = np.arange(0, 21, 4)
    def raten(Q):
        out = []
        for s in range(0, Q.shape[1] - 21, SCHRITT):
            f = Q[:, s + wochen] / Q[:, s:s + 1]
            f = f[np.isfinite(f).all(axis=1)]
            out.append((1 / f).mean() - 1)
        return np.array(out)
    je = raten(P)
    zieh = np.sort([rng.choice(je, len(je)).mean() for _ in range(ZIEHUNGEN)])
    erg["raten"] = {"mittel": round(float(je.mean()) * 100, 1), "von": round(float(zieh[ZIEHUNGEN // 40]) * 100, 1), "bis": round(float(zieh[-ZIEHUNGEN // 40]) * 100, 1),
                    "starts": len(je), "besser": int((je > 0).sum()), "beste": round(float(je.max()) * 100, 1), "schlecht": round(float(je.min()) * 100, 1),
                    "brems": round(float(raten(gebremst).mean()) * 100, 1)}
    print(erg["raten"])
    ziel = ROOT / "src/aktien_radar/rueckschau.json"
    alt = json.loads(ziel.read_text(encoding="utf-8"))
    ziel.write_text(json.dumps({**alt, "warten": erg}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1])
