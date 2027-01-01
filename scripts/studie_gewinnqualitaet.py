"""Hätte „Wie echt ist der Gewinn?“ früher gewarnt? Rückschau über US-Firmen ab 1 Mrd. $ Streubesitz, einschließlich der verschwundenen.

Geprüft werden dieselben sechs Punkte und Grenzen wie auf der Seite (egPunkte in web/index.html), mit den Zahlen, die am Stichtag schon
veröffentlicht waren. Gemessen: Kurs ein Jahr später gegen den Schnitt aller Firmen desselben Jahres (Punkte), Anteil halbierter Kurse
und ob sich das in beiden Hälften des Zeitraums zeigt. Die Grenzen wurden vor dieser Rechnung festgelegt und danach nicht verändert.
Aufruf mit einem Ordner aus studie_tenbagger.py, dessen SEC-Dateien zusätzlich die Felder unten enthalten:
PYTHONPATH=src python scripts/studie_gewinnqualitaet.py ORDNER
Ergebnis: Feld „echt“ in src/aktien_radar/rueckschau.json, danach rueckschau_kurz.py aufrufen
"""

from __future__ import annotations

import json
import sys
from datetime import date
from multiprocessing import Pool
from pathlib import Path

import pandas as pd
from studie_perlen import messen, zeichen, zusatz, gipfel
from studie_tenbagger import boersenwerte
from studie_verkauf import DECKEL, JAHRE, ZIEL, firmenjahre
from studie_warnung import anteil

from aktien_radar import secdaten as sec
from aktien_radar.gewinnqualitaet import messen as echt

AKTIENGEHALT = ("ShareBasedCompensation", "AllocatedShareBasedCompensationExpense")
RECHNUNGEN = ("AccountsReceivableNetCurrent", "ReceivablesNetCurrent", "AccountsNotesAndLoansReceivableNetCurrent")
LAGER, FIRMENWERT = ("InventoryNet",), ("Goodwill",)
ZINSEN = ("InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt", "InterestPaidNet")
D = date.fromisoformat
GRENZEN = {"gg": lambda z: z.gg < 80, "sf": lambda z: (z.sf > 25) | (z.sf.isna() & (z.sb > 10)), "to": lambda z: (z.to - z.tv >= 10) & (z.to >= z.tv * 1.15),
           "lo": lambda z: (z.lo - z.lv >= 15) & (z.lo >= z.lv * 1.15), "gw": lambda z: z.gw > 40, "zd": lambda z: z.zd < 3}


def jahre(g: dict, tag: str) -> dict[str, dict]:
    """Die letzten drei Geschäftsjahre im Format von fundamente.laden, so wie sie am Stichtag bekannt waren."""
    um = sec.gesamtumsatz(g, tag)
    if not um:
        return {}
    reihe = {k: sec.jahreswerte(g, f, tag) for k, f in {
        "NetIncome": sec.GEWINN, "OperatingCashFlow": sec.CASHFLOW, "invest": sec.INVEST, "TotalAssets": sec.VERMOEGEN, "CostOfRevenue": sec.KOSTEN,
        "OperatingIncome": sec.OPERATIV, "StockBasedCompensation": AKTIENGEHALT, "AccountsReceivable": RECHNUNGEN, "Inventory": LAGER,
        "Goodwill": FIRMENWERT, "InterestExpense": ZINSEN}.items()}
    out = {}
    for n in range(3):
        e = sec.nahe(um, sec.jahre_vor(max(um), n), 20)
        if not e:
            continue
        j = {"TotalRevenue": um[e][0]}
        for k, r in reihe.items():
            if x := sec.nahe(r, D(e), 10):
                j[k] = r[x][0]
        if "OperatingCashFlow" in j:
            j["FreeCashFlow"] = j["OperatingCashFlow"] - (j.pop("invest", 0) or 0)
        out[e] = j
    return out


def firma(datei: str) -> list[dict]:
    daten, out = json.loads(Path(datei).read_text()), []
    p = boersenwerte(daten["dei"])
    for jahr in JAHRE:
        tage = [e for e in p if D(e).year == jahr]
        if tage and (z := echt(jahre(daten["g"], min(tage)))):
            out.append({"cik": int(Path(datei).stem), "j": jahr, **{k: z.get(k) for k in ("gg", "sb", "sf", "to", "tv", "lo", "lv", "gw", "zd")}})
    return out


def main(ordner: str) -> int:
    d, rueckschau, index = firmenjahre(ordner)
    dateien = [str(f) for f in Path(ordner).glob("*.json") if f.stem.isdigit()]
    with Pool(4) as pool:
        z = pd.DataFrame([x for l in pool.imap_unordered(firma, dateien, chunksize=50) for x in l])
        y = pd.DataFrame([x for l in pool.imap_unordered(zusatz, dateien, chunksize=50) for x in l])
    d = d.merge(z, on=["cik", "j"], how="inner").merge(y, on=["cik", "j"], how="left")
    d["pk"] = gipfel(d)
    d = d[d.f.notna() & (d.w >= 1)].copy()
    d["r"] = d.f.clip(upper=DECKEL) - 1
    d["x"] = d.r - d.groupby("j").r.transform("mean")
    for k in ("gg", "sb", "sf", "to", "tv", "lo", "lv", "gw", "zd"):
        d[k] = pd.to_numeric(d[k])
    ja = pd.DataFrame({k: f(d) for k, f in GRENZEN.items()})
    da = pd.DataFrame({k: d[k].notna() for k in GRENZEN})
    da["sf"] |= d.sb >= 5  # ohne freies Geld zählt wie auf der Seite der Anteil am Umsatz
    n, perlen = ja.sum(axis=1), zeichen(d).sum(axis=1)
    aus = {"stand": date.today().isoformat(), "faelle": len(d), "firmen": int(d.cik.nunique()), "von": int(d.j.min()), "bis": int(d.j.max()) + 1,
           "punkte": {k: {"mit": messen(d[ja[k]], index), "ohne": messen(d[da[k] & ~ja[k]], index), "halb": anteil(d[da[k]], ja[k][da[k]], .5)} for k in GRENZEN},
           "halb": {k: anteil(d[m | (n == 0)], m[m | (n == 0)], .5) for k, m in {"1": n == 1, "2": n >= 2}.items()},
           "zahl": {k: messen(d[m], index) for k, m in {"0": n == 0, "1": n == 1, "2": n == 2, "3": n >= 3}.items()},
           "gute": {k: messen(d[(perlen >= 6) & m], index) for k, m in {"0": n == 0, "1": n >= 1, "gg": ja.gg, "sf": ja.sf}.items() if ((perlen >= 6) & m).sum() >= 30}}
    ZIEL.write_text(json.dumps({**rueckschau, "echt": aus}, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(aus, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
