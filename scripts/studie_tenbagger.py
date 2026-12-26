"""Rückschau: Welche US-Firmen haben ihren Kurs in rund 10 Jahren verzehnfacht, und woran war es vorher erkennbar?

Quelle ist nur die SEC, damit auch Firmen zählen, die es heute nicht mehr gibt (kein „Survivorship Bias“):
- Grundgesamtheit: alle Firmen, die 2010 bis 2015 (Gegenprobe: 2016 bis 2018) einen Streubesitz ab 50 Mio. $ gemeldet haben (EntityPublicFloat).
- Kursentwicklung: echte Kurse von Yahoo (splitbereinigt, ohne Dividenden), wo es die Aktie noch gibt. Sonst Wachstum
  des Streubesitzwerts geteilt durch das Wachstum der Aktienzahl. Diese Rechnung allein überschätzt junge
  Börsengänge, weil dort der Streubesitz wächst; deshalb wurde jeder berechnete Treffer mit Kursen nachgeprüft (NACHGEPRUEFT).
- Merkmale: nur Jahreszahlen, die am Starttag schon veröffentlicht waren.
- Gegenprobe: Jahrgänge 2016 bis 2018, Stand 2025, mit der vorher festgelegten Regel.
Aufruf (rund 20 Minuten): PYTHONPATH=src python scripts/studie_tenbagger.py ARBEITSORDNER
Ergebnis: src/aktien_radar/tenbagger_studie.json
"""

from __future__ import annotations

import json
import math
import random
import statistics
import sys
import time
from datetime import date
from pathlib import Path

import pandas as pd
import requests

from aktien_radar import secdaten as sec
from aktien_radar.sources import yahoo
from aktien_radar.tenbagger import BRUTTO_AB, FORSCHUNG_AB, erfuellt, us_firmen

START, PROBE = range(2010, 2016), range(2016, 2019)
MIN_WERT = 50e6
FRAMES = "https://data.sec.gov/api/xbrl/frames/dei/EntityPublicFloat/USD/CY{}Q{}I.json"
# Berechnete Treffer außerhalb der S&P-Listen: SEC-Nummer -> Kürzel, damit auch hier echte Kurse zählen.
# Ohne Kürzel: Aktie nicht mehr an der Börse, es bleibt bei der Rechnung.
NACHGEPRUEFT = {
    1032975: "LOGI", 1050446: "MSTR", 1084869: "FLWS", 1091907: "TKO", 1099590: "MELI", 1130713: "BBBY",
    1293282: "TTGT", 1316835: "BLDR", 1320414: "SEM", 1376339: "MDXG", 1397911: "LPLA", 1402436: "SSNC",
    1511737: "UI", 1534675: "TGLS", 1561680: "TPH", 1590364: "FTAI", 1633931: "BLD", 67347: "MOD", 704532: "ONTO",
    724004: "MLAB", 750004: "LNW", 788329: "JOUT", 796505: "CLFD", 880807: "AMSC", 896264: "USNA", 903651: "INOD",
    910329: "MED", 916789: "HELE", 949870: "SAM", 99302: "TRNS", 1018164: "WLFC", 1053706: "CRAI", 1113809: "BBW",
    1286613: "LINC", 1326200: "GNK", 1364479: "HRI", 1468174: "H", 1528356: "GNE", 1547459: "NGVC", 1589526: "BLBD",
    1604821: "NTRA", 310522: "FNMA", 317788: "APPS", 4281: "HWM", 1021561: "NUS", 1280263: "AMBA", 818686: "TEVA", 46619: "HEI", 708821: "PAR", 720672: "SF",
    763532: "LYTS", 892553: "GTLS", 944148: "CBZ", 945983: "CLMB", 1053369: "ELTP"}
FALSCH = {1019671}  # SeaChange: Börsenwert 2022 im Bericht um den Faktor 1.000 falsch, Kurs ist gefallen
D = date.fromisoformat


def grundgesamtheit() -> dict[int, str]:
    out: dict[int, str] = {}
    for jahr in (*START, *PROBE):
        for q in range(1, 5):
            r = requests.get(FRAMES.format(jahr, q), headers=sec.KOPF, timeout=60)
            time.sleep(0.3)
            for x in r.json()["data"] if r.ok else []:
                if x["val"] and x["val"] >= MIN_WERT:
                    out.setdefault(int(x["cik"]), x["entityName"].replace("\xa0", " "))
    return out


def boersenwerte(dei: dict) -> dict[str, float]:
    """{Tag: Streubesitz in $} aus den 10-K; Eingabefehler um Faktor 1.000 oder 1.000.000 an der eigenen Reihe erkannt."""
    p: dict[str, float] = {}
    for _b, ende, wert, _f, form, _a in dei.get("EntityPublicFloat", {}).get("USD", []):
        if form.startswith("10-K") and wert and wert > 0:
            p.setdefault(ende, float(wert))
    if len(p) >= 3:
        mitte = statistics.median(math.log10(v) for v in p.values())
        for k, v in list(p.items()):
            if abs(math.log10(v) - mitte) > 2.3:
                f = min((1e-6, 1e-3, 1e3, 1e6), key=lambda x: abs(math.log10(v * x) - mitte))
                if abs(math.log10(v * f) - mitte) < 1.3:
                    p[k] = v * f
                else:
                    del p[k]
    return {k: v for k, v in p.items() if v < 6e12}


def kursfaktor(kurs, von: str, bis: str) -> float | None:
    """Faktor aus Monatsschlusskursen; None, wenn die Aktie am Starttag noch keinen Kurs hatte."""
    if kurs is None:
        return None
    a, b = kurs[kurs.index <= pd.Timestamp(von)], kurs[kurs.index <= pd.Timestamp(bis)]
    return float(b.iloc[-1] / a.iloc[-1]) if len(a) and len(b) > len(a) else None


def ende_finden(p: dict[str, float], kurs, tag: str, ziel: date) -> tuple[str | None, float | None]:
    """(Tag des Börsenwerts beim Ziel, echter Kursfaktor bis dahin). Beides None: Aktie nicht mehr an der Börse.
    Eine fehlende oder verschobene SEC-Meldung heißt noch nicht verschwunden: Es zählt zuerst der echte Kurs am Zieltag,
    ab 5 Jahren Haltedauer auch ein Börsenwert, der bis zu ein halbes Jahr daneben liegt."""
    ende = sec.nahe(p, ziel, 100)
    lebt = kurs is not None and len(kurs) and kurs.index[-1] >= pd.Timestamp(ziel) - pd.Timedelta(days=40)
    echt = kursfaktor(kurs, tag, ende or ziel.isoformat()) if ende or lebt else None
    if ende is None and echt is None and (ziel - D(tag)).days > 1800:
        ende = sec.nahe(p, ziel, 190)
    return ende, echt


def beobachtungen(cik: int, daten: dict, jahre, ziel=None, kurs=None) -> list[dict]:
    """ziel: Endjahr (2025) oder Haltedauer in Jahren (1); ohne Angabe 10 Jahre."""
    g, p, out = daten["g"], boersenwerte(daten["dei"]), []
    umsatz = sec.jahreswerte(g, sec.UMSATZ)
    for jahr in jahre:
        tage = [e for e in p if D(e).year == jahr and p[e] >= MIN_WERT]
        if not tage:
            continue
        tag = min(tage)
        z = {"cik": cik, "jahr": jahr, "wert": p[tag]}
        m = sec.merkmale(g, tag)
        if m and (D(tag) - D(m["ende"])).days <= 460 and m["umsatz"] > 0 and m["gewinn"] is not None:
            z["m"] = m
        nach = jahr + 10 if ziel is None else ziel if ziel > 1000 else jahr + ziel
        ende, echt = ende_finden(p, kurs, tag, date(nach, D(tag).month, min(D(tag).day, 28)))
        z["weg"] = ende is None and echt is None
        if echt:
            z["faktor"], z["echt"] = echt, True
        elif ende:
            n0 = [x for x in umsatz if 0 < (D(x) - D(tag)).days <= 370]
            n1 = [x for x in umsatz if 0 < (D(x) - D(ende)).days <= 370]
            a = sec.aktienfaktor(g, min(n0), min(n1)) if n0 and n1 else None
            if cik in FALSCH:
                continue
            elif a:
                z["faktor"] = p[ende] / p[tag] / a
            elif p[ende] / p[tag] >= 5:
                continue  # Aktienzahl unbekannt und Wert stark gestiegen: nicht zu entscheiden
        out.append(z)
    return out


def quote(zeilen: list[dict], ab: float) -> dict:
    """Anteil der Beobachtungen mit Faktor ab …, dazu 90-%-Spanne aus Stichproben ganzer Firmen."""
    treffer = lambda z: z.get("faktor", 0) >= ab
    je: dict[int, list[int]] = {}
    for z in zeilen:
        t = je.setdefault(z["cik"], [0, 0])
        t[0] += treffer(z)
        t[1] += 1
    werte, zufall = list(je.values()), random.Random(1)
    proben = []
    for _ in range(500):
        s = zufall.choices(werte, k=len(werte))
        proben.append(sum(x[0] for x in s) / sum(x[1] for x in s))
    proben.sort()
    return {"n": len(zeilen), "firmen": len(je), "treffer": sum(x[0] > 0 for x in werte),
            "quote": round(100 * sum(map(treffer, zeilen)) / len(zeilen), 1),
            "von": round(100 * proben[25], 1), "bis": round(100 * proben[474], 1),
            "weg": round(100 * sum(z["weg"] for z in zeilen) / len(zeilen)),
            "halbiert": round(100 * sum(z.get("faktor", 9) <= 0.5 for z in zeilen) / len(zeilen))}


def jahr_fuer_jahr(daten: dict[int, dict], reihe: dict, index: pd.Series) -> dict:
    """Jedes Jahr Mitte des Jahres alle Regel-Firmen ab 2 Mrd. $ zu gleichen Teilen, nach einem Jahr neu gewählt, gegen
    den S&P 500 (beide ohne Dividenden und Kosten). Meldet eine Firma keinen Wert mehr, zählt sie mit 0 % Änderung."""
    je: dict[int, list[float]] = {}
    for cik, d in daten.items():
        for z in beobachtungen(cik, d, range(2011, 2025), 1, reihe.get(cik)):
            if "m" in z and z["wert"] >= 2e9 and erfuellt(z["m"]):
                je.setdefault(z["jahr"], []).append(1.0 if z["weg"] else z.get("faktor", 1.0))
    out = []
    for j, f in sorted(je.items()):
        i = index[index.index == f"{j + 1}-06-01"].iloc[0] / index[index.index == f"{j}-06-01"].iloc[0]
        out.append({"j": j, "n": len(f), "regel": round(100 * (statistics.mean(f) - 1), 1), "index": round(100 * (i - 1), 1)})
    pa = lambda k: round(100 * (math.prod(1 + z[k] / 100 for z in out) ** (1 / len(out)) - 1), 1)
    return {"jahre": out, "regel": pa("regel"), "index": pa("index")}


def anzahl(ja: list[dict]) -> list[dict]:
    """Chance auf mindestens einen Verzehnfacher, wenn man zufällig n Regel-Firmen desselben Startjahrs gekauft hätte
    (Startjahre nach ihrer Größe gewichtet; von/bis: schwächstes und stärkstes Startjahr mit mindestens 50 Firmen)."""
    je: dict[int, list[bool]] = {}
    for z in ja:
        je.setdefault(z["jahr"], []).append(z.get("faktor", 0) >= 10)
    chance = lambda t, n: 100 * (1 - math.comb(len(t) - sum(t), n) / math.comb(len(t), n))
    gross = [t for t in je.values() if len(t) >= 50]
    return [{"n": n, "chance": round(sum(len(t) * chance(t, n) for t in gross) / sum(map(len, gross))),
             "von": round(min(chance(t, n) for t in gross)), "bis": round(max(chance(t, n) for t in gross))} for n in (1, 5, 10, 20)]


def weg_der_treffer(daten: dict[int, dict], reihe: dict) -> dict:
    """Wie holprig war der Weg? Nur Verzehnfacher mit echten Kursen, Monatsschlusskurse der 10 Jahre ab dem ersten Starttag.
    tief: Anteil mit einem Rückgang vom Hoch um mindestens x %; stopp: Anteil, der bei „Verkauf x % unter dem Hoch“ vor dem
    Zehnfachen verkauft worden wäre, dazu der mittlere Faktor beim Verkauf."""
    wege = []
    for cik, d in daten.items():
        z = next((z for z in beobachtungen(cik, d, START, kurs=reihe.get(cik)) if z.get("echt") and z["faktor"] >= 10), None)
        if z:
            tag = min(e for e, w in boersenwerte(d["dei"]).items() if D(e).year == z["jahr"] and w >= MIN_WERT)
            ab, k = pd.Timestamp(tag).replace(day=1), reihe[cik]
            wege.append(k[(k.index >= ab) & (k.index <= ab + pd.DateOffset(years=10))].tolist())
    tiefe, wartezeit = [], []
    for k in wege:
        hoch, tief, unten, laengste = k[0], 0.0, 0, 0
        for x in k:
            unten = 0 if x >= hoch else unten + 1
            hoch, laengste = max(hoch, x), max(laengste, unten)
            tief = min(tief, x / hoch - 1)
        tiefe.append(tief)
        wartezeit.append(laengste)
    anteil = lambda n: round(100 * n / len(wege))
    stopp = []
    for ab in (0.2, 0.3, 0.5):
        aus = []
        for k in wege:
            hoch = k[0]
            for x in k:
                hoch = max(hoch, x)
                if x >= 10 * k[0]:
                    break
                if x <= hoch * (1 - ab):
                    aus.append(x / k[0])
                    break
        stopp.append({"ab": round(100 * ab), "raus": anteil(len(aus)), "faktor": round(statistics.median(aus), 1)})
    return {"n": len(wege), "tief": {str(g): anteil(sum(t <= -g / 100 for t in tiefe)) for g in (20, 30, 50, 70)},
            "median": round(-100 * statistics.median(tiefe)), "monate": round(statistics.median(wartezeit)), "stopp": stopp}


def nach_halbierung(daten: dict[int, dict], reihe: dict) -> dict:
    """Was wurde fünf Jahre später aus Aktien, die sich gegenüber dem höchsten Jahreswert der drei Jahre davor mindestens
    halbiert hatten? Mit verschwundenen Firmen. Je Firma nur ein Fall in fünf Jahren. Zum Vergleich: alle übrigen Aktien.
    gut: Umsatz gewachsen und Gewinn im letzten Jahresbericht, der an dem Tag schon veröffentlicht war."""
    halb, rest = [], []
    for cik, d in daten.items():
        g, p, kurs, zuletzt, zuletzt_rest = d["g"], boersenwerte(d["dei"]), reihe.get(cik), None, None
        umsatz = sec.jahreswerte(g, sec.UMSATZ)
        folge = lambda e: min((x for x in umsatz if 0 < (D(x) - D(e)).days <= 370), default=None)

        def faktor(a, b):
            echt = kursfaktor(kurs, a, b)
            if echt:
                return echt
            x, y = folge(a), folge(b)
            f = sec.aktienfaktor(g, x, y) if x and y and x != y else None
            return p[b] / p[a] / f if f else None

        tage = sorted(p)
        for i, e in enumerate(tage):
            if not 2010 <= D(e).year <= 2019 or p[e] < MIN_WERT:
                continue
            vorher = [f for x in tage[:i] if (D(e) - D(x)).days <= 1140 and (f := faktor(x, e))]
            if not vorher or min(vorher) < 0.02:
                continue
            nach, r = ende_finden(p, kurs, e, date(D(e).year + 5, D(e).month, min(D(e).day, 28)))
            r = r or (faktor(e, nach) if nach else None)
            if nach and r is None:
                continue
            m = sec.merkmale(g, e)
            m = m if m and (D(e) - D(m["ende"])).days <= 460 and m.get("wachstum1") is not None and m["gewinn"] is not None else None
            z = {"cik": cik, "weg": r is None, "faktor": r or 0.0, "zurueck": (r or 0) * min(vorher) >= 1, "m": m}
            if min(vorher) <= 0.5:
                if not zuletzt or (D(e) - D(zuletzt)).days >= 1800:
                    halb.append(z)
                    zuletzt = e
            elif not zuletzt_rest or (D(e) - D(zuletzt_rest)).days >= 1800:
                rest.append(z)
                zuletzt_rest = e

    def teil(zeilen):
        if not zeilen:
            return {"n": 0}
        q = quote(zeilen, 2)
        z = quote([{**x, "faktor": float(x["zurueck"])} for x in zeilen], 1)
        return {"n": q["n"], "zurueck": z["quote"], "von": z["von"], "bis": z["bis"], "verdoppelt": q["quote"],
                "verdoppelt_von": q["von"], "verdoppelt_bis": q["bis"], "weg": q["weg"]}

    gut = lambda z: z["m"]["wachstum1"] > 0 and z["m"]["gewinn"] > 0
    mit = [z for z in halb if z["m"]]
    return {"halb": teil(halb), "gut": teil([z for z in mit if gut(z)]), "schlecht": teil([z for z in mit if not gut(z)]),
            "rest": {k: v for k, v in teil(rest).items() if k in ("n", "verdoppelt", "verdoppelt_von", "verdoppelt_bis", "weg")}}


def gewinnwachstum(daten: dict[int, dict]) -> dict:
    """Wie viele Firmen haben ihren Gewinn 10 Jahre lang im Schnitt um mindestens x % im Jahr gesteigert?
    Start 2010 bis 2015 mit mindestens 10 Mio. $ Jahresgewinn, je Firma nur der erste Start. Wer nach 10 Jahren keinen
    Jahresbericht mehr abgibt oder Verlust macht, hat es nicht geschafft."""
    raten, weg = [], 0
    for d in daten.values():
        g = sec.jahreswerte(d["g"], sec.GEWINN)
        start = next((e for e in sorted(g) if 2010 <= D(e).year <= 2015 and g[e][0] >= 10e6), None)
        if not start:
            continue
        ende = sec.nahe(g, date(D(start).year + 10, D(start).month, min(D(start).day, 28)), 20)
        weg += ende is None
        raten.append((g[ende][0] / g[start][0]) ** 0.1 - 1 if ende and g[ende][0] > 0 else -1.0)
    return {"n": len(raten), "weg": round(100 * weg / len(raten)),
            "ab": {str(x): round(100 * sum(r >= x / 100 for r in raten) / len(raten), 1) for x in (0, 5, 10, 15, 20, 25, 30)}}


def umsatzwachstum(daten: dict[int, dict]) -> list[dict]:
    """Wie viele Firmen haben ihren Umsatz 10 Jahre lang um mindestens 25,9 % (Verzehnfachung) und 15 % im Jahr gesteigert?"""
    klassen = [(50e6, 5e8), (5e8, 1e9), (1e9, 5e9), (5e9, 2e10), (2e10, math.inf)]
    zahl = {k: [0, 0, 0] for k in klassen}
    for d in daten.values():
        u = sec.jahreswerte(d["g"], sec.UMSATZ)
        for jahr in range(2011, 2016):
            tage = [e for e in u if D(e).year == jahr and u[e][0] >= 50e6]
            if not tage:
                continue
            a = max(tage)
            e = sec.nahe(u, date(jahr + 10, D(a).month, min(D(a).day, 28)), 20)
            k = next(k for k in klassen if k[0] <= u[a][0] < k[1])
            zahl[k][0] += 1
            if e and u[e][0] > 0:
                zahl[k][1] += u[e][0] / u[a][0] >= 10
                zahl[k][2] += (u[e][0] / u[a][0]) ** 0.1 >= 1.15
    return [{"von": a, "bis": None if b == math.inf else b, "n": z[0], "zehnfach": round(100 * z[1] / z[0], 1),
             "ab15": round(100 * z[2] / z[0], 1)} for (a, b), z in zahl.items()]


def main(ordner: str) -> int:
    ordner = Path(ordner)
    ordner.mkdir(parents=True, exist_ok=True)
    pop = grundgesamtheit()
    offen = [c for c in pop if not (ordner / f"{c}.json").exists()]
    for i in range(0, len(offen), 200):
        for c, d in sec.laden(offen[i:i + 200]).items():
            (ordner / f"{c}.json").write_text(json.dumps(d), encoding="utf-8")
        print(f"{i + 200} von {len(offen)}", flush=True)
    daten = {c: json.loads((ordner / f"{c}.json").read_text()) for c in pop if (ordner / f"{c}.json").exists()}
    index = "^GSPC"
    kuerzel = {**{u["cik"]: u["t"] for u in us_firmen()}, **NACHGEPRUEFT}
    datei = ordner / "kurse.pkl"
    kurse = pd.read_pickle(datei) if datei.exists() else pd.DataFrame()
    fehlen = [index, *sorted(set(kuerzel.values()))] if kurse.empty else sorted(set(NACHGEPRUEFT.values()) - set(kurse))
    if fehlen:
        neu = yahoo.fetch_prices(fehlen, period="max", interval="1mo", bereinigt=False)
        kurse = pd.concat([kurse, neu], axis=1)
        kurse.to_pickle(datei)
    reihe = {c: kurse[t].dropna() for c, t in kuerzel.items() if t in kurse and kurse[t].notna().any()}
    alle = [z for c, d in daten.items() for z in beobachtungen(c, d, START, kurs=reihe.get(c))]
    probe = [z for c, d in daten.items() for z in beobachtungen(c, d, PROBE, 2025, reihe.get(c)) if "m" in z]
    mit = [z for z in alle if "m" in z]
    ja, nein = [z for z in mit if erfuellt(z["m"])], [z for z in mit if not erfuellt(z["m"])]

    def teil(f):  # ein einzelnes Merkmal: Quote mit und ohne
        a, b = [z for z in mit if f(z)], [z for z in mit if not f(z)]
        return {"mit": quote(a, 10), "ohne": quote(b, 10)}

    m = lambda z, x: z["m"].get(x)
    beste: dict[int, dict] = {}
    for z in alle:
        if z.get("faktor", 0) >= 10 and z["faktor"] > beste.get(z["cik"], {"faktor": 0})["faktor"]:
            beste[z["cik"]] = z
    regelbeste: dict[int, dict] = {}
    for z in ja:
        if z.get("faktor", 0) >= 10 and z["faktor"] > regelbeste.get(z["cik"], {"faktor": 0})["faktor"]:
            regelbeste[z["cik"]] = z
    beispiele = sorted(regelbeste.values(), key=lambda z: -z["faktor"])
    out = {
        "stand": date.today().isoformat(), "grundgesamtheit": len({z["cik"] for z in alle}),
        "geprueft": {"treffer": len({z["cik"] for z in alle if z.get("faktor", 0) >= 10}),
                     "echt": len({z["cik"] for z in alle if z.get("faktor", 0) >= 10 and z.get("echt")})}, "alle": quote(alle, 10),
        "regel": quote(ja, 10), "rest": quote(nein, 10),
        "probe_regel": quote([z for z in probe if erfuellt(z["m"])], 5),
        "probe_rest": quote([z for z in probe if not erfuellt(z["m"])], 5),
        "merkmale": {
            "gewinn": teil(lambda z: m(z, "gewinn") > 0),
            "forschung": teil(lambda z: (m(z, "forschung") or 0) / m(z, "umsatz") >= FORSCHUNG_AB),
            "brutto": teil(lambda z: bool(m(z, "brutto") and m(z, "vermoegen")) and m(z, "brutto") / m(z, "vermoegen") >= BRUTTO_AB),
            "klein": teil(lambda z: z["wert"] < 2e9),
            "wachstum": teil(lambda z: (m(z, "wachstum3") if m(z, "wachstum3") is not None else -1) >= 0.2),
            "kuv": teil(lambda z: z["wert"] / m(z, "umsatz") <= 2)},
        "startwert": {"median": round(statistics.median(z["wert"] for z in beste.values())),
                      "groesster": round(max(z["wert"] for z in beste.values()))},
        "umsatz": umsatzwachstum(daten), "gewinn": gewinnwachstum(daten), "jaehrlich": jahr_fuer_jahr(daten, reihe, kurse[index].dropna()),
        "anzahl": anzahl(ja), "weg": weg_der_treffer(daten, reihe), "halbierung": nach_halbierung(daten, reihe),
        "beispiele": [{"n": pop[z["cik"]], "jahr": z["jahr"], "wert": round(z["wert"]), "faktor": round(z["faktor"], 1), "echt": bool(z.get("echt"))}
                      for z in beispiele]}
    ziel = Path(__file__).resolve().parents[1] / "src/aktien_radar/tenbagger_studie.json"
    kombi = json.loads(ziel.read_text(encoding="utf-8")).get("kombi") if ziel.exists() else None
    if kombi:  # kommt aus studie_kombi.py
        out["kombi"] = kombi
    ziel.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "beispiele"}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
