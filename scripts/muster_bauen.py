"""Wählt die Aktien der Musterdepots nach festen Regeln aus. Einmaliger Lauf vor dem Start, danach bleibt die Liste eingefroren
(src/aktien_radar/musterdepots.json). Die Regeln stehen auch auf der Seite. Eigene Kriterien des Nutzers kommen hier nicht vor.
Aufruf: python scripts/muster_bauen.py ORDNER   (Ordner mit ranking.json, dividenden.json und kurse/NN.json)
"""
import json
import math
import sys
from pathlib import Path

LANDBOERSE = {"L": "GB", "PA": "FR", "AS": "NL", "OL": "NO", "IR": "IE", "BR": "BE", "MC": "ES", "WA": "PL", "CO": "DK", "ST": "SE", "HE": "FI",
              "VI": "AT", "SW": "CH", "LS": "PT", "AT": "GR", "MI": "IT", "TO": "CA", "AX": "AU", "HK": "HK", "T": "JP", "KS": "KR", "NZ": "NZ"}
# Was nach ausländischem Abzug, Abgeltungsteuer und Soli von 100 bleibt (Sätze wie QST auf der Seite; fehlt ein Land, wird vorsichtig gerechnet)
ABZUG = {"DE": (0, 0), "US": (15, 15), "CA": (25, 15), "GB": (0, 0), "FR": (25, 12.8), "NL": (15, 15), "NO": (25, 0), "IE": (25, 0), "BE": (30, 0),
         "ES": (19, 15), "PL": (19, 15), "DK": (27, 15), "SE": (30, 15), "FI": (35, 15), "AT": (27.5, 15), "CH": (35, 15), "PT": (28, 15),
         "IT": (26, 15), "AU": (15, 15)}
LAENDER = {*ABZUG, "JP", "LU"}  # Sitz in einem Land mit verlässlichen Berichten und bekannter Steuer
RECHENZENTRUM = {"Künstliche Intelligenz": 4, "Halbleiter": 6}  # Thema ab dieser Stärke zählt als Wette auf Rechenzentren

MEGATRENDS = json.loads((Path(__file__).parents[1] / "src/aktien_radar/megatrends.json").read_text(encoding="utf-8"))["trends"]
KUEHLUNG = {f[0] for t in MEGATRENDS if t["id"] == "kuehlung" for f in t["firmen"] if f[1] in ("kern", "teil")}


def key(r):
    return f"{r['m']}:{r['t']}"


def land(r):
    i = r.get("isin") or ""
    return i[:2] if len(i) == 12 else "DE" if r["m"] == "DE" else "US" if r["m"] == "US" else LANDBOERSE.get(r["t"].split(".")[-1], "??")


def netto(r):
    e, c = ABZUG.get(land(r), (30, 0))
    return 100 - e - (25 - c) * 1.055


def risiko(r):
    """Zahl der sechs Absturz-Merkmale (wie auf der Seite), None bei Banken oder zu vielen Lücken."""
    z = r.get("kz") or {}
    if z.get("fin") or z.get("am"):
        return None
    l = [None if z.get("mg") is None and z.get("om") is None else (z.get("mg") or 0) < 0 or (z.get("om") or 0) < 0,
         True if z.get("ev") else None if z.get("nd") is None else z["nd"] > 4, None if r.get("ak") is None else r["ak"] >= 5,
         None if z.get("ccs") is None else z["ccs"] == 0, None if z.get("mc") is None else z["mc"] < 2, None if r.get("l1") is None else r["l1"] <= -30]
    return None if l.count(None) > 2 else sum(1 for x in l if x)


def rechenzentrum(r):  # laut Themen-Einschätzung oder im Megatrend Hochleistungskühlung
    return key(r) in KUEHLUNG or any(t[1] >= RECHENZENTRUM.get(t[0], 99) for t in r.get("th", []))


def wochen(k):
    """{Woche: Änderung} der letzten drei Jahre."""
    if not k or not k.get("wc"):
        return {}
    c, n = k["wc"], len(k["wc"])
    return {round((k["w0"] + i * 7) / 7): c[i] / c[i - 1] - 1 for i in range(max(1, n - 157), n) if c[i] and c[i - 1]}


def gleichlauf(a, b):
    t = a.keys() & b.keys()
    if len(t) < 52:
        return None
    x, y = [a[i] for i in t], [b[i] for i in t]
    mx, my = sum(x) / len(x), sum(y) / len(y)
    xx, yy = sum((v - mx) ** 2 for v in x), sum((v - my) ** 2 for v in y)
    return sum((p - mx) * (q - my) for p, q in zip(x, y)) / math.sqrt(xx * yy) if xx and yy else None


def waehlen(kandidaten, W, n, je_sektor, je_land, nah, rz=2, weitere=lambda r, da: True):
    """Der Reihe nach, bis n Aktien da sind; übersprungen wird, was eine Grenze verletzt."""
    da = []
    for r in kandidaten:
        if (sum(x["s"] == r["s"] for x in da) >= je_sektor or sum(land(x) == land(r) for x in da) >= je_land.get(land(r), je_land["sonst"])
                or rechenzentrum(r) and sum(map(rechenzentrum, da)) >= rz or not weitere(r, da)):
            continue
        c = [gleichlauf(W(r), W(x)) for x in da]
        if len(W(r)) < 100 or any(v is None or v > nah for v in c):
            continue
        da.append(r)
        if len(da) == n:
            break
    return da


def main(ordner):
    ordner = Path(ordner)
    lies = lambda p: json.loads((ordner / p).read_text(encoding="utf-8"))
    alle, div = lies("ranking.json"), lies("dividenden.json")["w"]
    kurse = {}
    W = lambda r: kurse.setdefault(key(r), wochen(lies(f"kurse/{r['kf']:02d}.json").get(key(r))) if r.get("kf") is not None else {})
    gesehen, R = set(), []
    for r in alle["rows"]:  # nur handelbar, mit ISIN und Kennzahlen, jede Firma einmal
        z = r.get("kz") or {}
        if (r.get("lk") is None and r.get("k") and r.get("isin") and not r.get("kzv") and not r.get("ue") and not r.get("fp") and (z.get("mc") or 0) >= 3 and land(r) in LAENDER
                and None not in (r.get("q"), r.get("b"), r.get("mo"), r.get("ri")) and (f := r.get("dl") or key(r)) not in gesehen):
            gesehen.add(f)
            R.append(r)
    z = lambda r, f, leer: leer if r["kz"].get(f) is None else r["kz"][f]
    solide = lambda r: r["kz"].get("ni3") == 1 and not r["kz"].get("eg") and z(r, "u1", 0) >= 0 and (risiko(r) or 0) <= 0
    aus = {}

    ruhig = [r for r in R if solide(r) and r["q"] >= 50 and r["v"] <= 0.26 and z(r, "mc", 0) >= 5 and 0 < z(r, "kn", 0) <= 30 and z(r, "nd", 0) <= 3]
    aus["ruhig"] = waehlen(sorted(ruhig, key=lambda r: r["v"]), W, 14, 2, {"sonst": 2, "US": 5}, 0.5)

    x = lambda r: (div.get(key(r)) or {}).get("x") or {}
    y = lambda r: (div.get(key(r)) or {}).get("y") or 0
    dv = [r for r in R if r["kz"].get("ni3") == 1 and not r["kz"].get("eg") and (risiko(r) or 0) <= 1 and (x(r).get("si") or 0) >= 70 and not set(x(r)["w"]) - {"umsatz"} and not div[key(r)].get("e") and 2 <= y(r) <= 7
          and div[key(r)].get("o", 0) >= 5 and r["q"] >= 30 and r["v"] <= 0.4]
    aus["dividende"] = waehlen(sorted(dv, key=lambda r: -(x(r)["si"] + 6 * y(r) * netto(r) / 100)), W, 14, 2, {"sonst": 3, "US": 5}, 0.6,
                              weitere=lambda r, da: all(d["s"] != r["s"] or land(d) != land(r) for d in da))

    wachstum = [r for r in R if r["kz"].get("ni3") == 1 and not r["kz"].get("eg") and not r["kz"].get("fin") and (risiko(r) or 0) <= 1 and z(r, "ug", 0) >= 14
                and r["s"] not in ("Basic Materials", "Energy")  # dort wächst der Preis des Rohstoffs, nicht die Firma
                and z(r, "u1", 0) >= 8 and z(r, "uq", 0) >= 8 and z(r, "gg", 0) >= 10 and z(r, "mg", 0) >= 7 and 0 < z(r, "kn", 0) <= 50 and z(r, "pk", 1) <= 2]
    aus["wachstum"] = waehlen(sorted(wachstum, key=lambda r: -(r["q"] + (r.get("wo") or 0))), W, 12, 3, {"sonst": 2, "US": 7}, 0.65)

    trends = MEGATRENDS
    gewaehlt, zuk = {}, []
    paare = [(r, t["id"]) for t in trends for f in t["firmen"] if f[1] in ("kern", "teil") for r in R if key(r) == f[0]
             and r["kz"].get("ni3") == 1 and (risiko(r) or 0) <= 1 and 0 < z(r, "kn", 0) <= 50 and z(r, "ug", 0) > 0 and z(r, "uq", 0) > 0]
    for r, t in sorted(paare, key=lambda p: -(p[0]["q"] + p[0]["mo"] + p[0]["b"])):
        if t in gewaehlt or r in zuk or len(zuk) >= 14:
            continue
        neu = waehlen(zuk + [r], W, len(zuk) + 1, 6, {"sonst": 3, "US": 8}, 0.7)
        if len(neu) == len(zuk) + 1:
            zuk.append(r)
            gewaehlt[t] = key(r)
    aus["zukunft"] = zuk

    kern = [r for r in R if solide(r) and r["q"] >= 60 and r["mo"] >= 40 and r["b"] >= 30 and r["ri"] >= 35 and z(r, "mc", 0) >= 5 and 0 < z(r, "kn", 0) <= 30]
    aus["ausgewogen"] = waehlen(sorted(kern, key=lambda r: -(r["q"] + r["mo"] + r["b"])), W, 10, 1, {"sonst": 2, "US": 4}, 0.5, rz=1)

    rang = {v: k for k, v in gewaehlt.items()}
    for n, l in aus.items():
        print(f"\n== {n}: {len(l)}")
        for r in l:
            d = div.get(key(r)) or {}
            print(f"{key(r):14} {r['n'][:26]:26} {r['s'][:20]:20} {land(r)} q{r['q']:.0f} b{r['b']:.0f} mo{r['mo']:.0f} v{r['v'] * 100:.0f} KGV{r['kz'].get('kn')} ug{r['kz'].get('ug')} mg{r['kz'].get('mg')} "
                  f"mc{r['kz'].get('mc')} y{d.get('y')} si{(d.get('x') or {}).get('si')} rz{int(rechenzentrum(r))} {rang.get(key(r), '')}")
    print("\nohne Aktie:", [t["id"] for t in trends if t["id"] not in gewaehlt])
    return aus, gewaehlt


if __name__ == "__main__":
    main(sys.argv[1])
