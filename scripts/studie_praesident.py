"""Hätte es sich gelohnt, den gemeldeten Geschäften des Präsidenten zu folgen? Schreibt `praesident` in rueckschau.json.

Je Meldung mit mindestens MIN gekauften und MIN verkauften Radar-Aktien: Kurs vom ersten Freitag nach der Meldung bis zum
letzten Wochenschluss, gleich gewichtet, minus Schnitt aller US-Aktien des Radars. Gekauft heißt: Mindestbeträge der Käufe über denen
der Verkäufe. Aufruf: python scripts/studie_praesident.py <aktien_radar.db> <Ordner mit ranking.json und kurse/>
"""
import collections
import json
import sqlite3
import statistics as st
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from aktien_radar import praesident  # noqa: E402

MIN = 20


def main(db: str, web: str) -> None:
    web = Path(web)
    kurse = {k[3:]: v for f in (web / "kurse").glob("*.json") for k, v in json.loads(f.read_text()).items() if k.startswith("US:")}
    firmen = praesident.firmen_aus(web / "ranking.json")
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    tag = dict(c.execute("SELECT url, datum FROM praesident_meldungen"))
    netto: dict = collections.defaultdict(lambda: collections.defaultdict(int))
    for url, name, art, von in c.execute("SELECT url, name, art, von FROM praesident_trades"):
        if t := praesident.zuordnen(name, firmen):
            netto[tag[url]][t] += (1 if art == "K" else -1) * (von or 0)
    zeilen = []
    for d in sorted(netto):
        start = (date.fromisoformat(d) - date(1970, 1, 1)).days + 1

        def rendite(t):
            v = kurse.get(t) or kurse.get(t.replace("-", "."))
            i = -(-(start - v["w0"]) // 7) if v else -1
            return v["wc"][-1] / v["wc"][i] - 1 if v and 0 <= i < len(v["wc"]) - 1 and v["wc"][i] and v["wc"][-1] else None
        werte = lambda l: [x for x in map(rendite, l) if x is not None]
        alle, k, v = werte(kurse), werte(t for t, n in netto[d].items() if n > 0), werte(t for t, n in netto[d].items() if n < 0)
        if len(k) >= MIN and len(v) >= MIN:
            zeilen.append([d, len(k), len(v), round((st.mean(k) - st.mean(alle)) * 100, 1), round((st.mean(v) - st.mean(alle)) * 100, 1)])
            print(*zeilen[-1])
    erg = {"stand": date.today().isoformat(), "n": len(zeilen), "k": round(st.mean(z[3] for z in zeilen), 1), "v": round(st.mean(z[4] for z in zeilen), 1), "zeilen": zeilen}
    ziel = ROOT / "src/aktien_radar/rueckschau.json"
    alt = json.loads(ziel.read_text(encoding="utf-8"))
    ziel.write_text(json.dumps({**alt, "praesident": erg}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(erg)


if __name__ == "__main__":
    main(*sys.argv[1:3])
