"""Amtliche Jahreszahlen aus den Jahresberichten (10-K, 20-F, 40-F) bei der US-Börsenaufsicht SEC.

Quelle: https://data.sec.gov/api/xbrl/companyfacts/ (frei, ohne Anmeldung, höchstens 10 Abfragen je Sekunde).
Genutzt vom Tenbagger-Bereich (tenbagger.py) und von der Rückschau (scripts/studie_tenbagger.py), damit beide
exakt gleich rechnen.
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import requests

log = logging.getLogger("aktien_radar")
URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{:010d}.json"
KOPF = {"User-Agent": "aktien-radar/1.0"}
ABSTAND = 0.16  # Sekunden zwischen zwei Abfragen: rund 6 je Sekunde
FORMULARE = ("10-K", "20-F", "40-F")

UMSATZ = ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet",
          "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueGoodsNet",
          "RevenuesNetOfInterestExpense", "SalesRevenueServicesNet")
VERSORGER = ("RegulatedAndUnregulatedOperatingRevenue",)  # ganzer Umsatz bei Strom- und Gasfirmen (NextEra, DTE, Xcel)
GEWINN = ("NetIncomeLoss", "ProfitLoss")
MINDERHEIT = ("NetIncomeLossAttributableToNoncontrollingInterest", "MinorityInterestInNetIncomeLossOfConsolidatedEntities")
STAMMGEWINN = ("NetIncomeLossAvailableToCommonStockholdersBasic",)
BRUTTO = ("GrossProfit",)
KOSTEN = ("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold")
OPERATIV = ("OperatingIncomeLoss",)
STEUER = ("IncomeTaxExpenseBenefit",)
FORSCHUNG = ("ResearchAndDevelopmentExpense",)
VERMOEGEN = ("Assets",)
CASHFLOW = ("NetCashProvidedByUsedInOperatingActivities",
            "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations")
INVEST = ("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets")
BAU = ("PaymentsForConstructionInProcess",)  # American Electric Power meldet den größten Teil der Investitionen nur hier
AKTIEN = ("WeightedAverageNumberOfDilutedSharesOutstanding",)
EIGENKAPITAL = ("StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest")
BARGELD = ("CashAndCashEquivalentsAtCarryingValue",)
SCHULDEN = ("LongTermDebt", "LongTermDebtNoncurrent")
ABSCHREIBUNG = ("DepreciationDepletionAndAmortization", "DepreciationAmortizationAndAccretionNet", "DepreciationAndAmortization")
FELDER = (*EIGENKAPITAL, *BARGELD, *SCHULDEN, *ABSCHREIBUNG, *UMSATZ, *VERSORGER, *GEWINN, *MINDERHEIT, *STAMMGEWINN, *BRUTTO, *KOSTEN, *OPERATIV, *STEUER, *FORSCHUNG, *VERMOEGEN, *CASHFLOW, *INVEST, *BAU, *AKTIEN)

_tag = date.fromisoformat


def kuerzen(roh: dict) -> dict:
    """Nur die gebrauchten Zeilen: {"g": {Feld: {Einheit: [[Beginn, Ende, Wert, eingereicht, Formular, Akte]]}}, "dei": …}"""
    def zeilen(einheiten, nur_jahr):
        return {w: [[x.get("start"), x["end"], x["val"], x["filed"], x["form"], x.get("accn", "")] for x in liste
                    if not nur_jahr or x["form"].startswith(FORMULARE)] for w, liste in einheiten.items()}
    f = roh.get("facts", {})
    gaap, dei = f.get("us-gaap", {}), f.get("dei", {})
    # Quartalsumsätze der letzten Berichte (10-Q), getrennt von den Jahreswerten: [Beginn, Ende, Wert, eingereicht]
    quartal = {k: [[x["start"], x["end"], x["val"], x["filed"]] for x in gaap[k]["units"].get("USD", [])
                   if x["form"].startswith("10-Q") and x.get("start") and 80 <= (_tag(x["end"]) - _tag(x["start"])).days <= 100][-40:]
               for k in UMSATZ if k in gaap}
    return {"g": {k: zeilen(gaap[k]["units"], True) for k in FELDER if k in gaap}, "q": quartal,
            "dei": {k: zeilen(dei[k]["units"], False) for k in ("EntityPublicFloat", "EntityCommonStockSharesOutstanding")
                    if k in dei}}


def laden(ciks: list[int], threads: int = 5, lesen=None) -> dict[int, dict]:
    """Fehlende Firmen (404, Sperre) fehlen einfach im Ergebnis. lesen(Antwort, CIK) wählt aus, was bleibt (sonst kuerzen)."""
    sperre, zuletzt, stopp = threading.Lock(), [0.0], threading.Event()

    def eine(cik: int):
        for _ in range(3):
            if stopp.is_set():
                return None
            with sperre:
                warten = zuletzt[0] + ABSTAND - time.time()
                if warten > 0:
                    time.sleep(warten)
                zuletzt[0] = time.time()
            try:
                r = requests.get(URL.format(cik), headers=KOPF, timeout=60)
            except requests.RequestException:
                continue
            if r.status_code == 200:
                return lesen(r.json(), cik) if lesen else kuerzen(r.json())
            if r.status_code in (403, 429):  # Sperre nicht umgehen: Abruf beenden
                log.warning("SEC lehnt weitere Abfragen ab (%d)", r.status_code)
                stopp.set()
                return None
            if r.status_code == 404:
                return None
        return None

    with ThreadPoolExecutor(max_workers=threads) as pool:
        return {c: d for c, d in zip(ciks, pool.map(eine, ciks)) if d}


def verbinden(neu: dict | None, alt: dict | None) -> dict | None:
    """Berichte derselben Firma unter zwei Nummern zu einem Datensatz."""
    if not neu or not alt:
        return neu or alt
    zwei = lambda a, b: {f: {w: a.get(f, {}).get(w, []) + b.get(f, {}).get(w, []) for w in {*a.get(f, {}), *b.get(f, {})}} for f in {*a, *b}}
    return {**neu, "g": zwei(alt["g"], neu["g"]), "dei": zwei(alt.get("dei", {}), neu.get("dei", {}))}


def jahreswerte(g: dict, felder: tuple[str, ...], bis: str | None = None, einheit: str = "USD") -> dict[str, tuple]:
    """{Jahresende: (Wert, eingereicht, Feld, Akte)}. Es zählt das erste passende Feld und darin die früheste
    Einreichung, also die Zahl, die damals bekannt war. bis: nur, was an diesem Tag schon veröffentlicht war."""
    out: dict[str, tuple] = {}
    for feld in felder:
        for w, liste in g.get(feld, {}).items():
            if not w.startswith(einheit):
                continue
            for beginn, ende, wert, eingereicht, _form, akte in liste:
                if wert is None or (bis and eingereicht > bis):
                    continue
                if beginn and not 340 <= (_tag(ende) - _tag(beginn)).days <= 380:
                    continue
                if ende not in out or (out[ende][2] == feld and eingereicht < out[ende][1]):
                    out[ende] = (wert, eingereicht, feld, akte)
    return out


def gesamtumsatz(g: dict, bis: str | None = None, einheit: str = "USD", felder: tuple[str, ...] = UMSATZ) -> dict[str, tuple]:
    """Wie jahreswerte, aber je Jahr der größte aller Umsatz-Posten. Viele Firmen melden Teilumsätze (etwa nur aus Kundenverträgen,
    ohne Mieten oder Zinsen) neben dem ganzen Umsatz; der ganze ist nie kleiner als ein Teil. Für die Jahreszahlen
    und den Regel-Check; die Tenbagger-Studie bleibt bei der Reihenfolge in UMSATZ."""
    out: dict[str, tuple] = {}
    for feld in felder:
        for ende, v in jahreswerte(g, (feld,), bis, einheit).items():
            if ende not in out or v[0] > out[ende][0]:
                out[ende] = v
    return out


def gewinn_eigner(g: dict, einheit: str = "USD") -> dict[str, float]:
    """{Jahresende: Gewinn, der den Aktionären gehört}. Firmen mit großen Minderheiten (Freeport, Simon Property, CF) melden statt
    „NetIncomeLoss“ nur den Gewinn samt Anteil der Mitbesitzer. Dann wird deren Anteil abgezogen; sein Vorzeichen melden die Firmen
    verschieden, der Gewinn der Stammaktionäre zeigt das richtige."""
    eigen, alle, fremd, stamm = (jahreswerte(g, f, einheit=einheit) for f in (GEWINN[:1], GEWINN[1:], MINDERHEIT, STAMMGEWINN))
    out = {e: v[0] for e, v in eigen.items()}
    for e, (ganz, *_) in alle.items():
        if e in out:
            continue
        if e in fremd:
            wege = [ganz - fremd[e][0], ganz + fremd[e][0]]
            out[e] = min(wege, key=lambda w: abs(w - stamm[e][0])) if e in stamm else wege[0]
        else:
            out[e] = stamm[e][0] if e in stamm else ganz
    return {**{e: v[0] for e, v in stamm.items()}, **out}


def nahe(reihe, ziel: date, tage: int = 45) -> str | None:
    """Das Datum aus reihe, das ziel am nächsten liegt, höchstens tage entfernt."""
    k = [e for e in reihe if abs((_tag(e) - ziel).days) <= tage]
    return min(k, key=lambda e: abs((_tag(e) - ziel).days)) if k else None


def jahre_vor(ende: str, n: int) -> date:
    d = _tag(ende)
    return date(d.year - n, d.month, min(d.day, 28))


def merkmale(g: dict, bis: str | None = None, ganz: bool = False) -> dict | None:
    """Kennzahlen des letzten Geschäftsjahres (bis Stichtag veröffentlicht). None ohne Umsatz. ganz: mit gesamtumsatz."""
    um = gesamtumsatz(g, bis) if ganz else jahreswerte(g, UMSATZ, bis)
    if not um:
        return None
    ende = max(um)
    ziel = _tag(ende)

    def wert(felder, einheit="USD"):
        reihe = jahreswerte(g, felder, bis, einheit)
        k = nahe(reihe, ziel, 10)
        return reihe[k][0] if k else None

    u = um[ende][0]
    out = {"ende": ende, "umsatz": u, "akte": um[ende][3], "eingereicht": um[ende][1], "gewinn": wert(GEWINN),
           "brutto": wert(BRUTTO), "forschung": wert(FORSCHUNG), "vermoegen": wert(VERMOEGEN),
           "cashflow": wert(CASHFLOW), "invest": wert(INVEST), "operativ": wert(OPERATIV), "steuer": wert(STEUER)}
    if out["brutto"] is None:
        k = wert(KOSTEN)
        if k is not None and 0 < k < u:
            out["brutto"] = u - k
    for n in (1, 3):
        k = nahe(um, jahre_vor(ende, n), 20)
        if k and um[k][0] > 0 and u > 0:
            out[f"wachstum{n}"] = (u / um[k][0]) ** (1 / n) - 1
    return out


def quartalswachstum(q: dict) -> tuple[str, float] | None:
    """(Quartalsende, Umsatzwachstum zum gleichen Quartal des Vorjahres) aus dem neuesten Quartalsbericht."""
    beste = None
    for liste in q.values():
        werte: dict[str, float] = {}
        for _beginn, ende, wert, _f in sorted(liste, key=lambda z: z[3]):  # die neueste Einreichung zählt
            werte[ende] = wert
        if not werte:
            continue
        ende = max(werte)
        k = nahe([e for e in werte if e != ende], jahre_vor(ende, 1), 14)
        if k and werte[k] > 0 and (beste is None or ende > beste[0]):
            beste = (ende, werte[ende] / werte[k] - 1)
    return beste


def verlauf(g: dict, jahre: int = 11) -> list[list]:
    """[[Jahresende, Umsatz, Gewinn]] der letzten Geschäftsjahre in Mio. $."""
    um, ge = jahreswerte(g, UMSATZ), jahreswerte(g, GEWINN)
    out = []
    enden = sorted(um)  # Manche Firmen nennen dasselbe Jahr mit zwei Stichtagen (31.10. und 3.11.): Der spätere zählt
    enden = [e for e, n in zip(enden, enden[1:] + ["9999-12-31"]) if (_tag(n) - _tag(e)).days > 60]
    for e in enden[-jahre:]:
        k = nahe(ge, _tag(e), 10)
        out.append([e, round(um[e][0] / 1e6, 1), None if k is None else round(ge[k][0] / 1e6, 1)])
    return out


def aktienfaktor(g: dict, von: str, bis: str) -> float | None:
    """Wachstum der verwässerten Aktienzahl zwischen zwei Geschäftsjahresenden, unabhängig von Aktiensplits:
    Je Schritt zählen zwei Jahre aus derselben Einreichung, die immer auf derselben Split-Basis stehen."""
    je: dict[str, dict[str, float]] = {}
    for beginn, ende, wert, eingereicht, *_ in g.get(AKTIEN[0], {}).get("shares", []):
        if beginn and wert and wert > 0 and 340 <= (_tag(ende) - _tag(beginn)).days <= 380:
            je.setdefault(eingereicht, {})[ende] = wert
    schritt: dict[str, tuple[str, float]] = {}
    for _, m in sorted(je.items()):
        enden = sorted(m)
        for a, b in zip(enden, enden[1:]):
            if 340 <= (_tag(b) - _tag(a)).days <= 390:
                schritt.setdefault(b, (a, m[b] / m[a]))
    x, faktor = nahe(schritt, _tag(bis), 20), 1.0
    for _ in range(20):
        if x is None:
            return None
        if abs((_tag(x) - _tag(von)).days) <= 20:
            return faktor
        if x not in schritt:
            x = nahe(schritt, _tag(x), 10)
            if x is None:
                return None
        a, r = schritt[x]
        faktor *= r
        x = a
        if (_tag(von) - _tag(a)).days > 20:
            return None
    return None
