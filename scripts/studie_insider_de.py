"""Liefen deutsche Aktien besser, nachdem mehrere Führungskräfte gekauft hatten? Schreibt `insider_de` in rueckschau.json.

Fall: Der Kauf-Cluster (insider_de.cluster) ist an einem Freitag erstmals aus den bis dahin GEMELDETEN Geschäften erkennbar; je Aktie
frühestens nach 90 Tagen wieder ein neuer Fall. Gemessen ab dem Schlusskurs dieser Woche gegen den Schnitt aller deutschen Aktien des
Radars, ohne Dividenden. Die BaFin hält nur zwölf Monate vor: kurz, eine einzige Marktphase.
Aufruf: python scripts/studie_insider_de.py <aktien_radar.db> <Ordner mit ranking.json und kurse/>
"""
import collections
import json
import random
import sqlite3
import statistics as st
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from aktien_radar import insider_de  # noqa: E402

NULL, WOCHEN, ZIEHUNGEN = date(1970, 1, 1), (4, 13, 26), 4000


def main(db: str, web: str) -> None:
    web = Path(web)
    aktien = [r for r in json.loads((web / "ranking.json").read_text(encoding="utf-8"))["rows"] if r["m"] == "DE" and r.get("isin")]
    kurse = {k[3:]: v for f in (web / "kurse").glob("*.json") for k, v in json.loads(f.read_text()).items() if k.startswith("DE:")}
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    je = collections.defaultdict(list)
    for r in c.execute("SELECT * FROM bafin_geschaefte"):
        je[r["isin"]].append(dict(r))
    erster = date.fromisoformat(min(z["datum"] for l in je.values() for z in l))
    letzte = NULL + timedelta(days=max(v["w0"] + 7 * (len(v["wc"]) - 1) for v in kurse.values()))

    def rendite(t, tag, w):
        v = kurse.get(t)
        a = -(-((tag - NULL).days - v["w0"]) // 7) if v else -1
        return v["wc"][a + w] / v["wc"][a] - 1 if v and 0 <= a and a + w < len(v["wc"]) and v["wc"][a] and v["wc"][a + w] else None

    faelle = []
    for r in aktien:
        z, an, zuletzt = je.get(r["isin"], []), False, NULL
        tag = letzte - timedelta(days=(letzte - erster).days // 7 * 7)
        while tag <= letzte:
            da = insider_de.cluster([x for x in z if (x["gemeldet"] or x["datum"]) <= tag.isoformat()], tag)
            if da and not an and (tag - zuletzt).days > 90:
                faelle.append((r["t"], tag))
                zuletzt = tag
            an, tag = bool(da), tag + timedelta(days=7)
    erg = {"stand": date.today().isoformat(), "faelle": len(faelle), "ab": erster.isoformat()}
    random.seed(1)
    for w in WOCHEN:
        x = []
        for t, tag in faelle:
            a, alle = rendite(t, tag, w), [y for y in (rendite(k, tag, w) for k in kurse) if y is not None]
            if a is not None and alle:
                x.append((a - st.mean(alle)) * 100)
        b = sorted(st.mean(random.choices(x, k=len(x))) for _ in range(ZIEHUNGEN))
        erg[str(w)] = {"n": len(x), "schnitt": round(st.mean(x), 1), "mitte": round(st.median(x), 1), "von": round(b[ZIEHUNGEN // 40], 1),
                       "bis": round(b[-ZIEHUNGEN // 40], 1), "besser": sum(y > 0 for y in x)}
    ziel = ROOT / "src/aktien_radar/rueckschau.json"
    alt = json.loads(ziel.read_text(encoding="utf-8"))
    ziel.write_text(json.dumps({**alt, "insider_de": erg}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(erg)


if __name__ == "__main__":
    main(*sys.argv[1:3])
