"""Zweite Quelle für Firmen außerhalb der USA, die auch in New York gehandelt werden (ASML, SAP, Novo Nordisk, Shell …).

Sie müssen ihren Jahresbericht zusätzlich bei der US-Börsenaufsicht einreichen (20-F oder 40-F, einige den 10-K), meist nach den
Regeln der IFRS und in ihrer eigenen Währung. Daraus kommen Umsatz, Gewinn und freies Geld je Jahr, im selben Format wie sec_jahre in
zahlen.py. Genutzt für die Gegenprobe der Kriterien (gegenprobe.py) und für ältere Jahre auf der Aktienseite (zahlen.py).

sec_ausland.csv nennt je Aktie die Nummer bei der SEC, die Währung und den Umsatzposten. Aufgenommen ist nur, wer am 31.12.2026 in
mindestens zwei Geschäftsjahren denselben Umsatz auswies wie Yahoo (höchstens 1 % Abstand). Gleiche Namen allein reichen nicht.
Reine Anzeige: ändert weder Messwerte noch Kriterien, Note oder Rang.
"""

from __future__ import annotations

import csv
import json
import logging
import sqlite3
from datetime import date
from pathlib import Path

from . import db, secdaten as sec

log = logging.getLogger("aktien_radar")
LISTE = Path(__file__).with_name("sec_ausland.csv")
NEU_NACH_TAGEN = 6

# IFRS-Posten -> Namen, unter denen secdaten.py sie kennt. Reihenfolge: der erste vorhandene Posten zählt
GEWINN = ("ProfitLossAttributableToOwnersOfParent", "ProfitLossAttributableToOrdinaryEquityHoldersOfParentEntity", "ProfitLoss")
CASHFLOW = ("CashFlowsFromUsedInOperatingActivities", "CashFlowsFromUsedInOperatingActivitiesContinuingOperations")
INVEST_ALLES = "PurchaseOfPropertyPlantAndEquipmentIntangibleAssetsOtherThanGoodwillInvestmentPropertyAndOtherNoncurrentAssets"
INVEST_TEILE = ("PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities", "PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities")
AKTIEN = ("AdjustedWeightedAverageShares", "WeightedAverageShares")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sec_ausland (   -- wie sec_jahre, für Firmen außerhalb der USA: {Geschäftsjahresende: {u, v, g, f, x}} in Berichtswährung
    ticker TEXT NOT NULL, market TEXT NOT NULL, abgerufen TEXT NOT NULL, daten TEXT NOT NULL,
    PRIMARY KEY (ticker, market)
);
"""


def liste() -> list[dict]:
    with LISTE.open(encoding="utf-8", newline="") as f:
        return [{**z, "cik": int(z["cik"])} for z in csv.DictReader(f)]


def _zeilen(einheiten: dict, einheit: str) -> list[list]:
    return [[x.get("start"), x["end"], x["val"], x["filed"], x["form"], x.get("accn", "")]
            for x in einheiten.get(einheit, []) if x["form"].startswith(sec.FORMULARE)]


def uebersetzen(roh: dict, feld: str, waehrung: str) -> dict:
    """Antwort der SEC -> {Feldname wie in secdaten.py: {Einheit: Zeilen}}. feld „us-gaap“: Firma berichtet nach US-Regeln, die Namen
    stimmen schon. Sonst ist feld der IFRS-Posten für den Umsatz."""
    fakten = roh.get("facts", {})
    if feld == "us-gaap":
        g = fakten.get("us-gaap", {})
        return {k: {w: z for w in (waehrung, "shares") if (z := _zeilen(g[k]["units"], w))} for k in sec.FELDER if k in g}
    g = fakten.get("ifrs-full", {})
    zeilen = lambda k, einheit=waehrung: _zeilen(g[k]["units"], einheit) if k in g else []
    out = {"Revenues": {waehrung: zeilen(feld)}}
    for ziel, quellen in (("NetIncomeLoss", GEWINN), ("NetCashProvidedByUsedInOperatingActivities", CASHFLOW)):
        out[ziel] = {waehrung: _erster(zeilen(k) for k in quellen)}
    # Yahoo zieht vom Geld aus dem Geschäft Anlagen und Software ab. Manche Firmen melden beides in einer Summe, die meisten getrennt.
    summe: dict[tuple, list] = {}
    for k in INVEST_TEILE:
        gesehen = set()
        for z in zeilen(k):
            s = (z[0], z[1], z[5])
            if s in gesehen:
                continue
            gesehen.add(s)
            if s in summe:
                summe[s][2] += z[2]
            elif k == INVEST_TEILE[0]:  # ohne die Anlagen wäre die Summe zu klein
                summe[s] = list(z)
    out["PaymentsToAcquirePropertyPlantAndEquipment"] = {waehrung: _erster([zeilen(INVEST_ALLES), list(summe.values())])}
    out[sec.AKTIEN[0]] = {"shares": next((z for k in AKTIEN if (z := zeilen(k, "shares"))), [])}
    return out


def _erster(reihen) -> list[list]:
    """Je Zeitraum und Bericht zählt der erste Posten, der ihn nennt."""
    da, out = set(), []
    for reihe in reihen:
        neu = [z for z in reihe if (z[0], z[1], z[5]) not in da]
        da |= {(z[0], z[1], z[5]) for z in neu}
        out += neu
    return out


def laden(conn) -> dict[tuple[str, str], dict]:
    try:
        return {(r["ticker"], r["market"]): json.loads(r["daten"]) for r in conn.execute("SELECT * FROM sec_ausland")}
    except (sqlite3.Error, ValueError):  # vor dem ersten Lauf mit dieser Tabelle
        return {}


def run(heute: date | None = None) -> int:
    """Holt fällige Berichte. Was die SEC nicht liefert, bleibt auf dem Stand des letzten Laufs."""
    from . import zahlen  # erst hier: zahlen.py benutzt laden() von oben
    heute = heute or date.today()
    with db.connect() as conn:
        conn.executescript(SCHEMA)
        stand = {(r["ticker"], r["market"]): r["abgerufen"] for r in conn.execute("SELECT ticker, market, abgerufen FROM sec_ausland")}
        faellig = [z for z in liste() if (a := stand.get((z["ticker"], z["markt"]))) is None
                   or (heute - date.fromisoformat(a)).days >= NEU_NACH_TAGEN]
        je = {z["cik"]: z for z in faellig}
        daten = sec.laden(list(je), lesen=lambda roh, cik: uebersetzen(roh, je[cik]["feld"], je[cik]["waehrung"])) if je else {}
        n = 0
        for z in faellig:
            j = zahlen.sec_jahre(daten[z["cik"]], z["waehrung"]) if z["cik"] in daten else {}
            if j:
                conn.execute("INSERT OR REPLACE INTO sec_ausland VALUES (?,?,?,?)",
                             (z["ticker"], z["markt"], heute.isoformat(), json.dumps(j, separators=(",", ":"))))
                n += 1
    log.info("Jahresberichte an die SEC von Firmen außerhalb der USA: %d von %d fälligen geladen", n, len(faellig))
    return n
