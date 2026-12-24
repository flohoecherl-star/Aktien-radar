"""Gemeldete Wertpapiergeschäfte des US-Präsidenten (OGE Form 278-T), zusammengefasst je Aktie. Reine Anzeige.

Die US-Ethikbehörde OGE veröffentlicht jede Meldung als eingescanntes PDF mit automatisch erkanntem Text. Der ist fehlerhaft
(„salo“ statt „sale“, „lourchaso“ statt „purchase“). Deshalb zählt eine Zeile nur, wenn Art und Firma eindeutig sind; alles andere
wird gezählt, aber nicht geraten. Beträge gibt es nur als gesetzliche Spannen. Anleihen und Fonds bleiben außen vor.
Die Berichte dürfen nicht für kommerzielle Zwecke genutzt werden (5 U.S.C. § 13107); dieses Werkzeug ist privat.
"""

from __future__ import annotations

import html
import json
import logging
import re
import tempfile
from datetime import date, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import quote

import requests

from .kongress import UA, pdf_to_text

log = logging.getLogger("aktien_radar")
BASIS = "https://extapps2.oge.gov"
LISTE = BASIS + "/201/Presiden.nsf/President%20and%20Vice%20President%20Index?OpenView"
TAGE = 365
JE_LAUF = 14
SPANNEN = [(1001, 15000), (15001, 50000), (50001, 100000), (100001, 250000), (250001, 500000), (500001, 1000000),
           (1000001, 5000000), (5000001, 25000000), (25000001, 50000000)]
ZEILE = re.compile(r"^\s*(\d{1,4})\s{2,}(\S.*?)\s{2,}(\S.*)$")
KURZ = {"HLDGS": "HOLDINGS", "HLDG": "HOLDINGS", "INDS": "INDUSTRIES", "TECHNOL": "TECHNOLOGIES", "SVCS": "SERVICES", "INTL": "INTERNATIONAL",
        "GRP": "GROUP", "FINL": "FINANCIAL", "PHARMS": "PHARMACEUTICALS", "MTRS": "MOTORS", "LABS": "LABORATORIES", "SYS": "SYSTEMS", "MGMT": "MANAGEMENT"}
FUELLWORT = {"INC", "CORP", "CORPORATION", "CO", "COMPANY", "LTD", "PLC", "THE", "NV", "SA", "AG", "CL", "CLASS", "A", "B", "C", "COM", "NEW", "AND", "INCORPORATED",
             "LIMITED", "SE", "LP", "DEL", "ADR", "SHS", "STOCK", "COMMON", "HOLDINGS", "GROUP", "UNSOLICITED", "SOLICITED", "CMN", "I", "IN"}
AUSTAUSCHBAR = {"TECHNOLOGIES", "TECHNOLOGY", "COMMUNICATIONS", "PLATFORMS", "PRODUCTS", "ENTERPRISES", "ENTERPRISE", "COMPANIES", "COS", "REIT", "TRUST", "TR",
                "IRELAND", "F", "INTERNATIONAL", "SYSTEMS", "INDUSTRIES", "FINANCIAL", "THERAPEUTICS", "PHARMACEUTICALS", "WHOLESALE", "WHSL", "ENTMT",
                "ENTERTAINMENT", "BANK", "BANCORP", "J", "REG", "ORD", "EQUITY", "MOTOR", "MOTORS", "STORES", "BRANDS", "LABORATORIES", "PLATFORM"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS praesident_meldungen (url TEXT PRIMARY KEY, datum TEXT, status TEXT, zeilen INTEGER, offen INTEGER, gelesen TEXT);
CREATE TABLE IF NOT EXISTS praesident_trades (  -- art: K Kauf, V Verkauf; von/bis: gesetzliche Spanne in Dollar
    url TEXT, nr INTEGER, name TEXT, art TEXT, von INTEGER, bis INTEGER, PRIMARY KEY (url, nr));
"""


def meldungen(seite: str) -> list[tuple[str, str]]:
    """[(Adresse, Datum der Meldung)] aus der Übersicht der OGE."""
    out = []
    for h in re.findall(r"""<a href=['"]([^'"]+\.pdf)['"]""", html.unescape(seite), re.I):
        d = re.search(r"(\d{1,2})\.(\d{1,2})\.(20\d\d|\d\d)\b", h.rsplit("/", 1)[-1])
        if "trump" in h.lower() and "278" in h and "T" in h.rsplit("278", 1)[-1] and d:
            m, t, j = (int(x) for x in d.groups())
            out.append((BASIS + quote(h, safe="/$%+()"), date(j if j > 99 else 2000 + j, m, t).isoformat()))
    return list(dict.fromkeys(out))


def spanne(text: str) -> tuple[int, int] | None:
    """Gesetzliche Betragsspanne aus dem fehlerhaften Text; None, wenn keine klar passt."""
    m = re.search(r"[$S5s]\s?[\d,. ]*\d.*$", text)
    if not m:
        return None
    z = re.sub(r"\D", "", m.group(0).replace("O", "0").replace("D", "0").replace("$", " ").replace("S", " "))
    werte = sorted(((SequenceMatcher(None, z, f"{a}{b}").ratio(), (a, b)) for a, b in SPANNEN), reverse=True)
    return werte[0][1] if werte[0][0] >= 0.85 and werte[0][0] - werte[1][0] > 0.03 else None


def zeilen(text: str) -> tuple[list[dict], int]:
    """Einzelne Aktiengeschäfte und die Zahl der Zeilen, die keine Anleihe sind, aber keine klare Art haben."""
    out, unklar = [], 0
    for z in text.splitlines():
        m = ZEILE.match(z)
        if not m or not re.search(r"[A-Z]{2}", m.group(2)):
            continue
        name, rest = re.sub(r"\s+", " ", m.group(2)).strip(), m.group(3)
        if re.search(r"%|\bDU[EO]\b|\bREV\b|\bMUNI|\bBOND|\bETF?\b|\bFUND\b|\bTREAS|\d\.\d\d", name, re.I) or re.search(r'\d"', name):
            continue  # Anleihen und Fonds
        art = "K" if re.search(r"urch", rest, re.I) else "V" if re.search(r"\bsa[il1]?[eoc]\b|\bsale|\bsalo", rest, re.I) else None
        if art is None:
            unklar += 1
            continue
        s = spanne(rest)
        out.append({"nr": len(out) + 1, "name": name, "art": art, "von": s and s[0], "bis": s and s[1]})
    return out, unklar


def _woerter(name: str) -> list[str]:
    n = re.sub(r"[^A-Z0-9 ]", " ", name.upper().replace("'", "").replace("’", "").replace("&", " "))
    return [KURZ.get(x, x) for x in n.split()]


def schluessel(name: str) -> str:
    w = _woerter(name)
    kern = [x for x in w if x not in FUELLWORT]
    return "".join(kern or w)


def varianten(name: str, meldung: bool = True) -> list[str]:
    """Vergleichsschlüssel vom strengsten zum lockersten: ganzer Name, ohne angeklebte Rechtsform („WALMARTINC“), ohne
    austauschbare Wörter („UBER TECHNOLOGIES“ = „Uber“), Wörter sortiert („DISNEY WALT“ = „Walt Disney“)."""
    s, w = schluessel(name), _woerter(name)
    ohne = re.sub(r"(INC|CORP|CO|PLC|LTD)$", "", s) if len(w) == 1 and meldung else s  # nicht im Radar-Namen: Costco endet auf „CO“
    locker = [x for x in w if x not in FUELLWORT and x not in AUSTAUSCHBAR]
    if len(w) == 1 and ohne:
        locker = [s]
    return ["1" + s, "1" + ohne, "2" + "".join(locker), "3" + "".join(sorted(locker))]


def zuordnen(name: str, firmen: dict[str, str]) -> str | None:
    """Kürzel zu einem Namen aus der Meldung. firmen: aus firmenliste(). Nur eindeutige Treffer."""
    for v in varianten(name):
        if len(v) > 2 and firmen.get(v):
            return firmen[v]
    s, voll = schluessel(name), {k[1:]: v for k, v in firmen.items() if k[0] == "1" and v}
    if len(name) >= 22 and len(s) >= 10:  # im Formular abgeschnittene lange Namen
        t = {v for k, v in voll.items() if k.startswith(s) or (len(k) >= 10 and s.startswith(k))}
        if len(t) == 1:
            return t.pop()
    if len(s) >= 7:
        t = sorted(((SequenceMatcher(None, s, k).ratio(), v) for k, v in voll.items() if k and abs(len(k) - len(s)) <= 2 and k[0] == s[0]), reverse=True)
        if t and t[0][0] >= 0.9 and (len(t) == 1 or t[0][0] - t[1][0] > 0.05):
            return t[0][1]
    return None


def firmenliste(paare: list[tuple[str, str]]) -> dict[str, str]:
    """{Vergleichsschlüssel: Kürzel} aus [(Kürzel, Name)]. Steht ein lockerer Schlüssel für zwei Firmen, gilt er für keine."""
    out: dict[str, str] = {}
    for t, name in paare:
        for v in dict.fromkeys(varianten(name, meldung=False)):
            if len(v) <= 2:
                continue
            if v in out and out[v] != t and v[0] != "1":
                out[v] = ""
            else:
                out.setdefault(v, t)
    return out


def lesen(conn, heute: date, holen=None, to_text=pdf_to_text) -> int:
    conn.executescript(SCHEMA)
    holen = holen or (lambda url: requests.get(url, headers={"User-Agent": UA}, timeout=90))
    r = holen(LISTE)
    r.raise_for_status()
    da, n = {x["url"] for x in conn.execute("SELECT url FROM praesident_meldungen")}, 0
    ab = (heute - timedelta(days=TAGE)).isoformat()
    for url, tag in sorted((x for x in meldungen(r.text) if x[0] not in da and x[1] >= ab), key=lambda x: x[1], reverse=True)[:JE_LAUF]:
        try:
            p = holen(url)
            p.raise_for_status()
            with tempfile.TemporaryDirectory() as ordner:
                datei = Path(ordner) / "m.pdf"
                datei.write_bytes(p.content)
                text = to_text(datei)
            if text is None:
                raise RuntimeError("PDF-Werkzeug fehlt oder scheitert")
        except Exception as e:
            log.warning("Präsident: Meldung vom %s nicht lesbar: %s", tag, e)
            continue
        liste, unklar = zeilen(text)
        status = "ok" if len(text.split()) > 200 else "ohne Text"
        conn.execute("INSERT OR REPLACE INTO praesident_meldungen VALUES (?,?,?,?,?,?)", (url, tag, status, len(liste), unklar, heute.isoformat()))
        conn.executemany("INSERT OR REPLACE INTO praesident_trades VALUES (?,?,?,?,?,?)", [(url, z["nr"], z["name"], z["art"], z["von"], z["bis"]) for z in liste])
        n += 1
    return n


def zusammenfassen(conn, heute: date, firmen: dict[str, str]) -> dict | None:
    conn.executescript(SCHEMA)
    ab = (heute - timedelta(days=TAGE)).isoformat()
    docs = [dict(r) for r in conn.execute("SELECT * FROM praesident_meldungen WHERE datum >= ? ORDER BY datum DESC", (ab,))]
    if not docs:
        return None
    tag, je, offen, n = {d["url"]: d["datum"] for d in docs}, {}, 0, 0
    for r in conn.execute("SELECT * FROM praesident_trades"):
        if r["url"] not in tag:
            continue
        n += 1
        t = zuordnen(r["name"], firmen)
        if not t:
            offen += 1
            continue
        z = je.setdefault(t, [0, 0, 0, 0, ""])  # Käufe, Verkäufe, Mindestbetrag Käufe, Mindestbetrag Verkäufe, neueste Meldung
        i = 0 if r["art"] == "K" else 1
        z[i] += 1
        z[2 + i] += r["von"] or 0
        z[4] = max(z[4], tag[r["url"]])
    return {"ab": ab, "neu": docs[0]["datum"], "n": n, "offen": offen, "docs": [[d["datum"], d["url"], d["zeilen"], d["status"]] for d in docs], "aktien": je}


def firmen_aus(pfad: Path) -> dict[str, str]:
    """Vergleichsschlüssel der US-Aktien des Radars."""
    rows = json.loads(pfad.read_text(encoding="utf-8"))["rows"]
    return firmenliste([(r["t"].replace(".", "-"), r["n"]) for r in rows if r["m"] == "US"])
