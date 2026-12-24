"""Eigengeschäfte von Führungskräften deutscher Firmen (Directors' Dealings, Art. 19 MAR) aus der öffentlichen Datenbank der BaFin.

Ein Abruf je Lauf: die amtliche CSV-Ausgabe der letzten ABRUF_TAGE Tage. Die BaFin hält nur zwölf Monate vor, deshalb sammelt die
Datenbank weiter. Es zählen Käufe von Aktien; Zuteilungen, Schenkungen und Ähnliches heißen dort „Sonstiges“ und bleiben außen vor.
Reine Anzeige, ändert keinen Rang.
"""

from __future__ import annotations

import hashlib
import io
import logging
import re
from datetime import date, timedelta

import pandas as pd
import requests

from .kongress import UA

log = logging.getLogger("aktien_radar")
URL = "https://portal.mvp.bafin.de/database/DealingsInfo/sucheForm.do"
ABRUF_TAGE, FENSTER_TAGE, CLUSTER_TAGE = 100, 90, 30  # wie in den USA: Käufe binnen 30 Tagen, höchstens 90 Tage her
MIN_PERSONEN, MIN_EUR = 2, 50_000
SCHEMA = """
CREATE TABLE IF NOT EXISTS bafin_geschaefte (  -- person: nur eine Kennung; art: K Kauf, V Verkauf; eur: Volumen in Euro
    isin TEXT, firma TEXT, person TEXT, rolle TEXT, art TEXT, datum TEXT, gemeldet TEXT, preis REAL, eur REAL,
    PRIMARY KEY (isin, person, art, datum, preis, eur));
"""
RECHTSFORM = re.compile(r"\b(AKTIENGESELLSCHAFT|AG|SE|KGAA|GMBH|CO|N\.?V\.?|S\.?A\.?|PLC|HOLDING|GROUP|INC)\b|[^A-Z0-9ÄÖÜß ]")


def zahl(v) -> float | None:
    """„16.450,20 EUR“ -> 16450.2; andere Währungen und Leeres: None."""
    m = re.fullmatch(r"\s*([\d.]+(?:,\d+)?)\s*EUR\s*", str(v))
    return float(m.group(1).replace(".", "").replace(",", ".")) if m else None


def kennung(name: str) -> str:
    """Zum Zählen verschiedener Personen genügt eine Kennung. Die Datenbank liegt in einem öffentlichen Repository: keine Namen."""
    return hashlib.sha256(" ".join(name.upper().split()).encode("utf-8")).hexdigest()[:12]


def lesen(csv: str) -> list[dict]:
    t = pd.read_csv(io.StringIO(csv.lstrip("\ufeff")), sep=";", dtype=str, keep_default_na=False)
    tag = lambda v: pd.to_datetime(v, format="%d.%m.%Y", errors="coerce")
    out = []
    for r in t.to_dict("records"):
        art, d = {"Kauf": "K", "Verkauf": "V"}.get(r["Art des Geschäfts"]), tag(r["Datum des Geschäfts"])
        if art and r["Art des Instruments"] == "Aktie" and pd.notna(d) and re.fullmatch(r"[A-Z]{2}[A-Z0-9]{10}", r["ISIN"]):
            g = tag(r["Mitteilungsdatum"])
            out.append({"isin": r["ISIN"], "firma": r["Emittent"], "person": kennung(r["Meldepflichtiger"]), "rolle": r["Position / Status"], "art": art,
                        "datum": d.date().isoformat(), "gemeldet": g.date().isoformat() if pd.notna(g) else None,
                        "preis": zahl(r["Durchschnittspreis"]) or 0.0, "eur": zahl(r["Aggregiertes Volumen"]) or 0.0})
    return out


def sammeln(conn, heute: date, holen=None) -> int:
    conn.executescript(SCHEMA)
    holen = holen or (lambda **p: requests.get(URL, params=p, headers={"User-Agent": UA}, timeout=60))
    erster = not conn.execute("SELECT 1 FROM bafin_geschaefte LIMIT 1").fetchone()
    zeit = ({"zeitraum": "0"} if erster else  # beim ersten Mal alles, was die BaFin vorhält
            {"zeitraum": "3", "zeitraumVon": f"{heute - timedelta(days=ABRUF_TAGE):%d.%m.%Y}", "zeitraumBis": f"{heute:%d.%m.%Y}"})
    r = holen(**zeit, emittentIsin="", emittentName="", emittentButton="Suche Emittent", **{"6578706f7274": "1", "d-4000784-e": "1"})
    r.raise_for_status()
    zeilen = lesen(r.content.decode("utf-8-sig"))
    conn.executemany("INSERT OR REPLACE INTO bafin_geschaefte VALUES (:isin,:firma,:person,:rolle,:art,:datum,:gemeldet,:preis,:eur)", zeilen)
    return len(zeilen)


def schluessel(name: str) -> str:
    return "".join(RECHTSFORM.sub(" ", name.upper().replace("&", " ")).split())


def cluster(zeilen: list[dict], heute: date) -> dict | None:
    """Mehrere Personen kauften binnen CLUSTER_TAGE: {personen, eur, von, bis, vorstand} oder None; der jüngste Zeitraum zählt."""
    ab = (heute - timedelta(days=FENSTER_TAGE)).isoformat()
    neu = [z for z in zeilen if z["datum"] >= ab]
    for ende in sorted({z["datum"] for z in neu if z["art"] == "K"}, reverse=True):
        start = (date.fromisoformat(ende) - timedelta(days=CLUSTER_TAGE)).isoformat()
        if c := _fenster([z for z in neu if start <= z["datum"] <= ende or z["art"] == "V"]):
            return c
    return None


def _fenster(neu: list[dict]) -> dict | None:
    k, v = [z for z in neu if z["art"] == "K"], [z for z in neu if z["art"] == "V"]
    summe, verkauft = sum(z["eur"] for z in k), sum(z["eur"] for z in v)
    if len({z["person"] for z in k}) < MIN_PERSONEN or summe < MIN_EUR or verkauft > summe * 0.5:  # sonst Umschichtung oder unterm Strich Verkauf
        return None
    return {"personen": len({z["person"] for z in k}), "eur": round(summe), "von": min(z["datum"] for z in k), "bis": max(z["datum"] for z in k),
            "vorstand": len({z["person"] for z in k if z["rolle"] == "Vorstand"}), "verkauft": round(verkauft)}


def isins(conn, universe: list[dict]) -> dict[tuple[str, str], str]:
    """Mögliche ISINs deutscher Aktien: genau gleicher Firmenname und nur eine ISIN in den Meldungen. Nicht ungeprüft verwenden:
    Es kann die Vorzugsaktie oder eine Sonderlinie sein (isin.aus_bafin prüft das)."""
    try:
        je: dict[str, set] = {}
        for r in conn.execute("SELECT DISTINCT isin, firma FROM bafin_geschaefte"):
            je.setdefault(schluessel(r["firma"]), set()).add(r["isin"])
    except Exception:  # Tabelle gibt es erst nach dem ersten Abruf
        return {}
    out = {}
    for u in universe:
        gleich = je.get(schluessel(u["name"]), set()) if u["market"] == "DE" else set()
        if len(gleich) == 1:
            out[(u["ticker"], "DE")] = next(iter(gleich))
    return out


def treffer(conn, universe: list[dict], isin: dict[str, str], heute: date) -> list[dict]:
    """Zeilen für strategie_treffer. isin: {Kürzel: ISIN} der deutschen Aktien; ohne ISIN entscheidet der gleiche Firmenname."""
    je: dict[str, list[dict]] = {}
    for r in conn.execute("SELECT * FROM bafin_geschaefte"):
        je.setdefault(r["isin"], []).append(dict(r))
    nach_name: dict[str, set] = {}
    for i, z in je.items():
        nach_name.setdefault(schluessel(z[-1]["firma"]), set()).add(i)
    out = []
    for u in universe:
        if u["market"] != "DE":
            continue
        gleich = nach_name.get(schluessel(u["name"]), set())
        i = isin.get(u["ticker"]) or (next(iter(gleich)) if len(gleich) == 1 else None)
        c = cluster(je.get(i, []), heute) if i else None
        if c:
            punkte = lambda x: f"{x:,}".replace(",", ".")
            out.append({"strategie": "insider", "ticker": u["ticker"], "market": "DE", "wert": c["eur"], "status": "Kauf-Cluster",
                        "text": f"{c['personen']} Führungskräfte oder nahestehende Personen kauften {c['von']} bis {c['bis']} für zusammen {punkte(c['eur'])} €"
                                + (f", davon {c['vorstand']} aus dem Vorstand" if c["vorstand"] else "")
                                + (". Alle am selben Tag, das kann ein Vergütungsprogramm sein" if c["von"] == c["bis"] and c["personen"] > 2 else "")
                                + (f". Verkauft wurden im selben Zeitraum {punkte(c['verkauft'])} €" if c["verkauft"] else "") + " (BaFin)", "details": c})
    for n, r in enumerate(sorted(out, key=lambda r: -r["wert"]), 1):
        r["rang"] = n
    return out
