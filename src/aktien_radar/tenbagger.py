"""Tenbagger-Bereich der Seite: Firmen, die heute die Merkmale früherer Verzehnfacher zeigen.

Regel (alle drei, nur aus dem letzten Jahresabschluss): Gewinn, Forschung ab 8 % vom Umsatz, Bruttogewinn ab 30 %
der Bilanzsumme. Sie stammt aus der eigenen Rückschau mit SEC-Zahlen (scripts/studie_tenbagger.py, Ergebnis in
tenbagger_studie.json) und ist fest: Änderungen nur mit neuer Rückschau. Ändert keinen Score, Rang und kein Depot.

Geprüft werden alle Aktien des Radars, die Firmen aus S&P 400 und S&P 600 und alle übrigen Firmen an NYSE und Nasdaq, die
nach einer Vorauswahl mit den Sammelabfragen der SEC passen könnten. US-Firmen mit amtlichen Zahlen
der SEC, alle anderen mit den Yahoo-Jahreswerten. Ausgabe: data/web/tenbagger.json
"""

from __future__ import annotations

import io
import json
import logging
import math
import re
import sqlite3
import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import requests

from . import db, fundamente, secdaten as sec, zahlen
from .config import DATA_DIR
from .meine import fester_preis
from .sources import yahoo
from .universe import USER_AGENT
from .web import mit_abstand, uebernahmen

log = logging.getLogger("aktien_radar")
FORSCHUNG_AB, BRUTTO_AB = 0.08, 0.30
VERLUST_BIS = -0.20  # „Wetten mit Verlust“: höchstens 20 % vom Umsatz (scripts/studie_kombi.py)
LISTEN = {"S&P 500": "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies",
          "S&P 400": "https://en.wikipedia.org/wiki/List_of_S%26P_400_companies",
          "S&P 600": "https://en.wikipedia.org/wiki/List_of_S%26P_600_companies"}
STUDIE = Path(__file__).with_name("tenbagger_studie.json")
TEXTE = Path(__file__).with_name("tenbagger_texte.json")  # {Aktie: {d: Beschreibung, q: Quelle}} für Firmen außerhalb des Radars
DOSSIERS = Path(__file__).with_name("tenbagger_dossiers.json")  # recherchierte Fakten je Firma, jeder Satz mit Quelle und Datum
ZIEL = DATA_DIR / "web" / "tenbagger.json"
ALT_TAGE = 550  # ältere Jahresabschlüsse zählen nicht
KURS_ALT = 10  # Tage ohne Kurs: übernommen oder von der Börse genommen, kommt nicht in die Liste
MIN_WERT = 50e6  # $ Börsenwert, wie in der Rückschau
BOERSEN = {"NYSE", "Nasdaq"}
SIC = (("Health Care", ((2833, 2836), (3826, 3826), (3841, 3851), (5047, 5047), (8000, 8099), (8731, 8734))),
       ("Information Technology", ((3570, 3579), (3661, 3699), (3825, 3825), (7370, 7379))),
       ("Communication Services", ((2700, 2741), (4800, 4899), (7800, 7841))),
       ("Consumer Discretionary", ((2300, 2399), (3630, 3651), (3711, 3716), (3940, 3949), (5200, 5399), (5500, 5999), (7000, 7299))),
       ("Consumer Staples", ((100, 299), (2000, 2199), (2840, 2844), (5400, 5499))), ("Energy", ((1300, 1389), (2900, 2999))),
       ("Materials", ((1000, 1299), (2600, 2699), (2800, 2829), (2850, 2899), (3300, 3399))), ("Financials", ((6000, 6799),)))
MIN_GEPRUEFT = 1000  # weniger geprüfte Firmen: Quelle ausgefallen, alte Liste bleibt stehen
_FUELL = re.compile(r"\b(the|inc|incorporated|corp|corporation|co|company|companies|ltd|limited|plc|llc|lp|nv|sa|"
                    r"group|holdings?|trust|reit|class [abc])\b|\[\d+\]|[^a-z0-9 ]")


def berichtsjahr(heute: date) -> int:
    """Jahr für die Sammelabfragen der SEC: Jahresabschlüsse kommen bis Ende März. Bis Anfang April zählt deshalb noch das
    Vorjahr, sonst fände die Vorauswahl nach Neujahr nur die wenigen Firmen, die schon berichtet haben."""
    return (heute - timedelta(days=100)).year


def _forscht_und_verdient(m: dict) -> bool:
    u, v = m.get("umsatz"), m.get("vermoegen")
    if not u or u <= 0 or not v or v <= 0 or None in (m.get("gewinn"), m.get("forschung"), m.get("brutto")):
        return False
    return m["forschung"] / u >= FORSCHUNG_AB and m["brutto"] / v >= BRUTTO_AB


def erfuellt(m: dict) -> bool:
    return _forscht_und_verdient(m) and m["gewinn"] > 0


def wette(m: dict) -> bool:
    """Dieselben Merkmale, aber mit kleinem Verlust. Große Verluste brachten in der Rückschau deutlich weniger Treffer."""
    return _forscht_und_verdient(m) and VERLUST_BIS < m["gewinn"] / m["umsatz"] <= 0


def _name(s: str) -> str:
    return " ".join(_FUELL.sub(" ", str(s).lower().replace("'", "").replace("&", " ")).split())


def us_firmen(holen=None) -> list[dict]:
    """[{t, n, s, i, cik}] aus den drei Wikipedia-Listen. Beim S&P 400 fehlt teils die SEC-Nummer: dann über den
    Namen aus dem SEC-Verzeichnis, nur bei genau einem Treffer."""
    holen = holen or (lambda url: requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=60))
    namen: dict[str, set[int]] = {}
    out, offen = [], []
    for index, url in LISTEN.items():
        html = holen(url).text
        tabelle = next(t for t in pd.read_html(io.StringIO(html)) if "Symbol" in t.columns and len(t) > 300)
        links = [] if "CIK" in tabelle else re.findall(r'sec\.gov[^"]*CIK=(\w+)', html)
        for i, r in enumerate(tabelle.to_dict("records")):
            cik = str(r.get("CIK") or (links[i] if len(links) == len(tabelle) else ""))
            z = {"t": str(r["Symbol"]).replace(".", "-"), "n": re.sub(r"\[\d+\]", "", str(r["Security"])).strip(),
                 "s": r["GICS Sector"], "u": re.sub(r"\[\d+\]", "", str(r["GICS Sub-Industry"])), "i": index}
            if cik.isdigit():
                out.append({**z, "cik": int(cik)})
            else:
                offen.append(z)
    if offen:
        jahr = berichtsjahr(date.today())
        for q in (f"CY{jahr - 1}Q4I", f"CY{jahr}Q2I"):
            r = holen(f"https://data.sec.gov/api/xbrl/frames/us-gaap/Assets/USD/{q}.json")
            for x in r.json()["data"] if r.ok else []:
                namen.setdefault(_name(x["entityName"]), set()).add(int(x["cik"]))
        for z in offen:
            treffer = namen.get(_name(z["n"]), set())
            if len(treffer) == 1:
                out.append({**z, "cik": next(iter(treffer))})
    gesehen: set[str] = set()
    return [z for z in out if not (z["t"] in gesehen or gesehen.add(z["t"]))]


def _branche(sic) -> str:
    """Grobe Branche aus dem SIC-Schlüssel der SEC, in den Namen der S&P-Listen."""
    n = int(sic) if str(sic).isdigit() else 0
    for name, bereiche in SIC:
        if any(a <= n <= b for a, b in bereiche):
            return name
    return "Industrials"


def vorauswahl(holen, jahr: int) -> set[int]:
    """SEC-Nummern aller Firmen, die die Merkmale nach den Sammelabfragen der SEC ungefähr erfüllen. Die Grenzen sind
    absichtlich weiter: Genau gerechnet wird danach mit dem vollen Bericht."""
    def rahmen(feld, zeit):
        r = holen(f"https://data.sec.gov/api/xbrl/frames/us-gaap/{feld}/USD/{zeit}.json")
        return {int(x["cik"]): float(x["val"]) for x in r.json()["data"]} if r.ok else {}

    def zusammen(felder, zeiten):  # das erste vorhandene Feld zählt
        out: dict[int, float] = {}
        for feld in felder:
            for zeit in zeiten:
                for c, v in rahmen(feld, zeit).items():
                    out.setdefault(c, v)
        return out
    treffer: set[int] = set()
    for j in (jahr - 1, jahr):
        forschung = zusammen(sec.FORSCHUNG, [f"CY{j}"])
        umsatz, brutto, kosten = (zusammen(f, [f"CY{j}"]) for f in (sec.UMSATZ, sec.BRUTTO, sec.KOSTEN))
        gewinn = zusammen(sec.GEWINN, [f"CY{j}"])
        vermoegen = zusammen(sec.VERMOEGEN, [f"CY{j}Q{q}I" for q in (4, 3, 2, 1)])
        for c, f in forschung.items():
            u, v, g = umsatz.get(c), vermoegen.get(c), gewinn.get(c)
            b = brutto.get(c, u - kosten[c] if u and c in kosten else None)
            if u and u > 0 and v and v > 0 and g is not None and b is not None \
                    and f / u >= FORSCHUNG_AB * 0.8 and b / v >= BRUTTO_AB * 0.6 and g / u > VERLUST_BIS * 1.5:
                treffer.add(c)
    return treffer


def weitere_us(bekannt: set[int], heute: date, holen=None) -> list[dict]:
    """Alle übrigen Firmen an NYSE und Nasdaq, die nach der Vorauswahl passen könnten. Die S&P-Listen nehmen nur Firmen
    mit Gewinn neu auf, junge Firmen mit Verlust fehlen dort. Kürzel und Börse stehen in den Firmendaten der SEC."""
    def langsam(url):
        time.sleep(sec.ABSTAND)
        return requests.get(url, headers=sec.KOPF, timeout=60)
    holen, out = holen or langsam, []
    for c in sorted(vorauswahl(holen, berichtsjahr(heute)) - bekannt):
        r = holen(f"https://data.sec.gov/submissions/CIK{c:010d}.json")
        if r.status_code in (403, 429):  # Sperre nicht umgehen: mit dem weitermachen, was da ist
            log.warning("SEC lehnt weitere Abfragen ab (%d)", r.status_code)
            break
        if not r.ok:
            continue
        d = r.json()
        kuerzel = [t for t, b in zip(d.get("tickers") or [], d.get("exchanges") or []) if b in BOERSEN]
        if kuerzel:
            name = re.sub(r"\s*/\w+/?$", "", str(d["name"]).strip())  # „ARM HOLDINGS PLC /UK“
            out.append({"t": kuerzel[0].replace(".", "-"), "n": name.title() if name.isupper() else name, "s": _branche(d.get("sic")),
                        "u": d.get("sicDescription") or None, "i": "US gesamt", "cik": c})
    return out


def aus_yahoo(jahre: dict[str, dict], forschung: float | None) -> dict | None:
    """Merkmale aus den Yahoo-Jahreswerten (fundamente.py) und der F&E-Quote (rd_cache)."""
    enden = [e for e in sorted(jahre) if jahre[e].get("NetIncome") is not None]
    if not enden or forschung is None:
        return None
    um = {e: zahlen.umsatz(jahre[e]) for e in enden}
    ende, j = enden[-1], jahre[enden[-1]]
    if not um[ende]:
        return None
    out = {"ende": ende, "umsatz": um[ende], "gewinn": j["NetIncome"], "brutto": j.get("GrossProfit"),
           "forschung": forschung * um[ende], "vermoegen": j.get("TotalAssets"), "fcf": j.get("FreeCashFlow"),
           "operativ": j.get("EBIT")}
    for n in (1, 3):
        k = sec.nahe([e for e in enden if um[e]], sec.jahre_vor(ende, n), 20)
        if k and um[k] > 0:
            out[f"wachstum{n}"] = (um[ende] / um[k]) ** (1 / n) - 1
    out["verlauf"] = [[e, round(um[e] / 1e6, 1), round(jahre[e]["NetIncome"] / 1e6, 1)] for e in enden if um[e]]
    k = sec.nahe([e for e in enden if jahre[e].get("OrdinarySharesNumber")], sec.jahre_vor(ende, 3), 20)
    if k and j.get("OrdinarySharesNumber"):
        out["aktien3"] = j["OrdinarySharesNumber"] / jahre[k]["OrdinarySharesNumber"] - 1
    return out


def aus_sec(daten: dict) -> dict | None:
    m = sec.merkmale(daten["g"])
    if m is None:
        return None
    if m["cashflow"] is not None:
        m["fcf"] = m["cashflow"] - (m["invest"] or 0)
        bar = sec.jahreswerte(daten["g"], sec.BARGELD)
        if m["fcf"] < 0 and m["ende"] in bar:  # so viele Jahre reicht das Bargeld beim heutigen Verbrauch
            m["reicht"] = bar[m["ende"]][0] / -m["fcf"]
    m["verlauf"] = sec.verlauf(daten["g"])
    qw = sec.quartalswachstum(daten.get("q", {}))
    if qw and qw[0] > m["ende"]:
        m["quartal"] = qw
    f = sec.aktienfaktor(daten["g"], sec.jahre_vor(m["ende"], 3).isoformat(), m["ende"])
    if f:
        m["aktien3"] = f - 1
    stueck = [(ende, wert) for _b, ende, wert, *_ in daten["dei"].get("EntityCommonStockSharesOutstanding", {}).get("shares", [])]
    verw = sec.jahreswerte(daten["g"], sec.AKTIEN, einheit="shares")
    # Bei mehreren Aktiengattungen steht auf dem Deckblatt oft nur eine: Es zählt die größere Zahl
    m["stueck"] = max([max(stueck)[1] if stueck and max(stueck)[0] >= m["ende"] else 0,
                       verw[max(verw)][0] if verw and max(verw) >= m["ende"] else 0]) or None
    return m


def verlauf(s: pd.Series) -> dict:
    """Monatsschlusskurse (ohne Dividenden, in Heimatwährung) und was daraus folgt."""
    s = s.dropna()
    s = s[s > 0]
    if len(s) < 13:
        return {}
    out = {"px": [float(f"{v:.4g}") for v in s], "p0": s.index[0].strftime("%Y-%m")}
    out["tief"] = round(float((s / s.cummax() - 1).min()) * 100)  # größter Absturz auf Monatsbasis
    if len(s) >= 120:
        out["f10"] = round(float(s.iloc[-1] / s.iloc[-120]), 1)
    return out


def zeile(k: str, u: dict, m: dict, mc_eur: float | None, in_eur, in_usd) -> dict:
    p = lambda v, n=1: None if v is None or not math.isfinite(v) else round(v * 100, n)
    um = m["umsatz"]
    out = {"k": k, "n": u["n"], "s": u["s"], "i": u.get("i", ""), "gj": m["ende"], "fe": p(m["forschung"] / um),
           "ba": p(m["brutto"] / m["vermoegen"]), "ma": p(m["gewinn"] / um),
           "om": p(m["operativ"] / um) if m.get("operativ") is not None else None, "u": u.get("u"),
           "w1": p(m.get("wachstum1")),
           "w3": p(m.get("wachstum3")), "ak3": p(m.get("aktien3")), "mc": mc_eur and round(mc_eur / 1e9, 2),
           "umu": in_usd and round(um * in_usd / 1e6)}
    if m.get("fcf") is not None:
        out["fm"] = p(m["fcf"] / um)
    if m.get("reicht") is not None:
        out["rj"] = round(m["reicht"], 1)
    if m.get("steuer") is not None and m["steuer"] < 0:  # Steuergutschrift statt Steuerzahlung
        out["st"] = round(-m["steuer"] / 1e6, 1)
        out["gw"] = round(m["gewinn"] / 1e6, 1)
    if m.get("quartal"):
        out["qe"], out["wq"] = m["quartal"][0], p(m["quartal"][1])
    if len(m.get("verlauf", [])) >= 3:
        out["v"] = m["verlauf"]
        out["vw"] = u.get("w") or "USD"
    if mc_eur and in_eur:
        out["ps"] = round(mc_eur / (um * in_eur), 1)
        if m.get("fcf") is not None:
            out["fcf"] = p(m["fcf"] * in_eur / mc_eur)
    if u.get("cik") and m.get("akte"):
        out["q"] = f"https://www.sec.gov/Archives/edgar/data/{u['cik']}/{m['akte'].replace('-', '')}/{m['akte']}-index.htm"
    return {a: b for a, b in out.items() if b is not None}


def buch_fuehren(alt: dict, liste: list[dict], kurse, heute: date) -> dict:
    """Erfolgskontrolle: jede Firma ab ihrer ersten Aufnahme, auch wenn sie später aus der Liste fällt.
    {Aktie: {n, d: aufgenommen am, raus?: seit wann nicht mehr dabei, f: Kursfaktor seit Ende des Aufnahmemonats}}"""
    drin = {z["k"]: z for z in liste}
    out = {k: dict(b) for k, b in alt.items()}
    for k, z in drin.items():
        out.setdefault(k, {"n": z["n"], "d": heute.isoformat()}).pop("raus", None)
    for k, b in out.items():
        if k not in drin:
            b.setdefault("raus", heute.isoformat())
        s = kurse.get(_symbol(k), pd.Series(dtype=float)).dropna()
        s = s[s.index >= pd.Timestamp(b["d"][:7] + "-01")] if len(s) else s
        if len(s):  # ohne neuen Kurs bleibt der letzte Faktor stehen (Firma verschwunden)
            b["f"], b["stand"] = round(float(s.iloc[-1] / s.iloc[0]), 3), heute.isoformat()
    return out


def nicht_gehandelt(tage: pd.DataFrame, symbole: dict[str, str], heute: date) -> set[str]:
    """Aktien ohne Kurs in den letzten KURS_ALT Tagen. Fehlen auffällig viele, ist es ein Ausfall der Quelle: leere Menge."""
    def alt(sym):
        s = tage[sym].dropna() if sym in tage else []
        return not len(s) or (heute - pd.Timestamp(s.index[-1]).date()).days > KURS_ALT
    out = {k for k, sym in symbole.items() if alt(sym)}
    return out if len(out) <= max(3, 0.1 * len(symbole)) else set()


def _symbol(k: str) -> str:
    markt, ticker = k.split(":", 1)
    return yahoo.yahoo_symbol(ticker, markt)


def run(heute: date | None = None) -> int:
    heute = heute or date.today()
    rows = json.loads((DATA_DIR / "web" / "ranking.json").read_text(encoding="utf-8"))["rows"]
    radar = {f"{r['m']}:{r['t']}": r for r in rows}
    us = us_firmen()
    try:
        neu = weitere_us({u["cik"] for u in us}, heute)
    except (requests.RequestException, ValueError, KeyError) as e:  # Zusatz: Fällt er aus, bleibt es bei den S&P-Listen
        log.warning("Tenbagger: übrige US-Firmen nicht ladbar: %s", e)
        neu = []
    schon, namen = {u["t"] for u in us}, {_name(re.sub(r"\(.*?\)", "", r["n"])) for r in rows}  # ausländische Firmen stehen schon mit ihrer Heimatbörse im Radar
    neu = [u for u in neu if u["t"] not in schon and (f"US:{u['t']}" in radar or _name(u["n"]) not in namen)]
    us += neu
    log.info("Tenbagger: %d US-Firmen, davon %d außerhalb der S&P-Listen, lade Jahresberichte der SEC", len(us), len(neu))
    daten = sec.laden([u["cik"] for u in us])
    with db.connect() as conn:
        zahlen.sec_ablegen(conn, {u["t"]: daten[u["cik"]] for u in us if u["cik"] in daten}, heute)
        zahlen.sec_nachholen(conn, [r["t"] for r in rows if r["m"] == "US"], heute)
        jahre = fundamente.laden(conn)
        try:
            rd = {(r["ticker"], r["market"]): r["rd_intensity"] for r in conn.execute("SELECT * FROM rd_cache")}
            waehrung = {(r["ticker"], r["market"]): r["fin_ccy"] for r in conn.execute("SELECT ticker, market, fin_ccy FROM bilanz_cache")}
        except sqlite3.Error as e:
            log.warning("Tenbagger: F&E oder Währung nicht lesbar: %s", e)
            rd, waehrung = {}, {}
    geprueft, treffer = 0, {}
    alt = lambda m: (heute - date.fromisoformat(m["ende"])).days > ALT_TAGE
    fertig = set()
    for u in us:
        m = aus_sec(daten[u["cik"]]) if u["cik"] in daten else None
        if m is None or alt(m):
            continue
        geprueft += 1
        k = f"US:{u['t']}"
        fertig.add(k)
        if erfuellt(m) or wette(m):
            treffer[k] = (u, m, "USD")
    for k, r in radar.items():
        if k in fertig:
            continue
        m = aus_yahoo(jahre.get((r["t"], r["m"]), {}), rd.get((r["t"], r["m"])))
        if m is None or alt(m):
            continue
        geprueft += 1
        if erfuellt(m) or wette(m):
            w = waehrung.get((r["t"], r["m"])) or r.get("cur")
            treffer[k] = ({"n": r["n"], "s": r["s"], "i": r["i"], "w": w}, m, w)
            if r["kz"].get("uq") is not None:
                m["quartal"] = ("", r["kz"]["uq"] / 100)
    if geprueft < MIN_GEPRUEFT:
        log.error("Tenbagger: nur %d Firmen geprüft, alte Liste bleibt", geprueft)
        return 1
    try:
        alt_datei = json.loads(ZIEL.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        alt_datei = {}
    buch, wbuch = alt_datei.get("buch", {}), alt_datei.get("wbuch", {})
    kurse = yahoo.fetch_prices(sorted({_symbol(k) for k in {**treffer, **buch, **wbuch}}), period="10y", interval="1mo",
                               bereinigt=False)
    tage = yahoo.fetch_prices(sorted({_symbol(k) for k in treffer}), period="1y", bereinigt=False)
    weg = nicht_gehandelt(tage, {k: _symbol(k) for k in treffer}, heute)
    uebernahme = uebernahmen()
    eur = {w: yahoo.fx_rate(w, "EUR") for w in {t[2] for t in treffer.values()} | {"USD"} if w}
    groesster = json.loads(STUDIE.read_text(encoding="utf-8"))["startwert"]["groesster"]
    texte, dossiers = (json.loads(p.read_text(encoding="utf-8")) for p in (TEXTE, DOSSIERS))
    liste, zu_gross, doppelt = [], 0, set()
    for k, (u, m, w) in treffer.items():
        if k in weg:
            continue
        r, sym = radar.get(k), _symbol(k)
        s = kurse[sym] if sym in kurse else pd.Series(dtype=float)
        mc = (r or {}).get("kz", {}).get("mc")
        mc = mc * 1e9 if mc else None
        if mc is None and m.get("stueck") and len(s.dropna()) and eur["USD"]:
            mc = float(s.dropna().iloc[-1]) * m["stueck"] * eur["USD"]
        if mc and eur["USD"] and mc / eur["USD"] > groesster:  # größer als jeder spätere Verzehnfacher am Start
            zu_gross += 1
            continue
        if u["i"] == "US gesamt" and (not mc or not eur["USD"] or mc / eur["USD"] < MIN_WERT):
            continue
        firma = _name(re.sub(r"\(.*?\)", "", u["n"]))  # zwei Aktiengattungen derselben Firma zählen einmal
        if firma in doppelt:
            continue
        doppelt.add(firma)
        in_eur = eur.get(w)
        liste.append({**zeile(k, u, m, mc, in_eur, in_eur / eur["USD"] if in_eur and eur["USD"] else None), **verlauf(s)})
        kurs = (r or {}).get("k") or (float(s.dropna().iloc[-1]) * eur["USD"] if not r and len(s.dropna()) and eur["USD"] else None)
        if k in dossiers:
            liste[-1]["dos"] = dossiers[k]
        if k in uebernahme:
            tag = tage[sym].dropna() if sym in tage else []
            liste[-1]["ue"] = mit_abstand(uebernahme[k], tag.iloc[-1] if len(tag) else None, (r or {}).get("cur") or w)
        elif sym in tage and (fest := fester_preis(tage[sym])):
            liste[-1]["fp"] = fest  # Kurs steht still wie bei einem festen Kaufangebot
        if not r and k in texte:
            liste[-1].update(d=texte[k]["d"], dq=texte[k]["q"])
        if kurs:
            liste[-1]["ke"] = round(kurs, 4)
    wetten = [z for z in liste if not erfuellt(treffer[z["k"]][1])]
    liste = [z for z in liste if erfuellt(treffer[z["k"]][1])]
    if not liste:
        log.error("Tenbagger: keine Treffer, alte Liste bleibt")
        return 1
    liste.sort(key=lambda z: -(z.get("w3") if z.get("w3") is not None else -99))
    ZIEL.write_text(json.dumps({"datum": heute.isoformat(), "geprueft": geprueft, "zu_gross": zu_gross, "weg": len(weg),
                                "studie": json.loads(STUDIE.read_text(encoding="utf-8")), "buch": buch_fuehren(buch, liste, kurse, heute), "rows": liste,
                                "wetten": wetten, "wbuch": buch_fuehren(wbuch, wetten, kurse, heute)},
                               ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    log.info("Tenbagger: %d geprüft, %d Treffer, %d Wetten mit Verlust, %d zu groß", geprueft, len(liste), len(wetten), zu_gross)
    return 0
