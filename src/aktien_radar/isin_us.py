"""ISIN für US-Aktien aus zwei amtlichen Listen der US-Börsenaufsicht SEC.

Die SEC veröffentlicht jedes Quartal, welche Wertpapiere große Verwalter melden müssen (Section 13(f)): Nummer, Firma, Gattung.
Die ISIN einer US-Aktie ist „US“ + diese neunstellige Nummer + Prüfziffer. Welche Firma hinter einem Kürzel steht, sagt die zweite
Liste (company_tickers.json). Das ergibt nur Vorschläge: Als sicher gilt eine ISIN erst, wenn auch das EU-Register sie unter dem
Firmennamen führt (isin.py). Firmen mit Sitz außerhalb der USA haben dort Nummern mit einem Buchstaben am Anfang, aus denen sich
keine ISIN ableiten lässt; sie bleiben außen vor.

Probe am 01.01.2027 an 362 US-Aktien mit schon gesicherter ISIN: 315 gleich, 46 ohne Vorschlag, einer falsch (Shopify sitzt in Kanada, die
ISIN beginnt mit CA). Der falsche steht nicht im EU-Register und fällt damit weg.
"""

from __future__ import annotations

import logging
import re

import requests

from . import sec8k

log = logging.getLogger("aktien_radar")
SEITE = "https://www.sec.gov/rules-regulations/staff-guidance/official-list-section-13f-securities"
KUERZEL = "https://www.sec.gov/files/company_tickers.json"

_WEG = set("inc corp corporation co company ltd plc the new del group grp hldgs holdings hldg holding sa nv se ag cl class com common stock "
           "int trust tr and of md wis pa ohio oh mass va minn n v s a reit".split())
_AKTIE = re.compile(r"^(COM|CAP STK|SHS|CL |CLASS|ORD|SH BEN|STK|NEW COM|REG|SUB VTG)", re.I)
_KEINE = re.compile(r"PFD|PREF|PERP|CNV|NOTE|DBCV|WARRANT|\*W|\bWT|RIGHT|\bDEP|DEBT|FRNT|SDCV|ETF|\bFD\b|UNIT", re.I)
ABGESCHNITTEN = 22  # ab so vielen Zeichen ohne Rechtsform kann ein Name in der Liste gekürzt sein
# Firmen mit mehreren Aktien: Welche Gattung hinter dem Kürzel steht
GATTUNG = {"GOOG": "CL C", "GOOGL": "CL A", "BRK-B": "CL B", "BF-B": "CL B", "FOXA": "CL A", "FOX": "CL B", "NWSA": "CL A", "NWS": "CL B",
           "LEN": "CL A", "MKC": "NON VTG"}


def teile(name: str) -> list[str]:
    """Tragende Wörter eines Namens: „HORTON D R INC /DE/“ -> ["horton", "d", "r"]."""
    n = re.sub(r"\(.*?\)|/.*?(/|$)", " ", name.lower()).replace("&", " ").replace("'", "").replace(".", "")
    return [w for w in re.findall(r"[a-z0-9]+", n) if w not in _WEG]


def _kurz(a: str, b: str) -> bool:
    """Ist das eine Wort eine Abkürzung des anderen? Die SEC kürzt: MGMT, INTL, TECHNOLOGI."""
    if a == b:
        return True
    if len(b) > len(a):
        a, b = b, a
    if len(b) < 2 or a[0] != b[0]:
        return False
    if len(b) >= 3 and a.startswith(b):
        return True
    rest = iter(a)
    return len(a) >= len(b) + 2 and a[-1] == b[-1] and all(c in rest for c in b)


def _aehnlich(x: list[str], y: list[str]) -> bool:
    """y: Name in der Liste, dort nach 30 Zeichen abgeschnitten. Nur dann dürfen Wörter fehlen: „Coca-Cola Europacific Partners“ ist
    nicht „Coca Cola Co“."""
    if len(x) != len(y) and not (2 <= len(y) < len(x) and len(" ".join(y)) >= ABGESCHNITTEN):
        return False
    return x == y if len(x) == 1 else all(_kurz(a, b) for a, b in zip(x, y))  # ein einziges Wort muss ganz stimmen (Steris, Stereotaxis)


def zerlegen(text: str) -> list[tuple[str, list[str], str]]:
    """Zeilen der Liste mit fester Breite -> (Nummer, Wörter der Firma, Gattung), nur Aktien von US-Firmen."""
    out = []
    for z in text.splitlines():
        if "*D*" in z[40:]:  # seit dieser Ausgabe gestrichen, oft die alte Nummer einer umgebauten Firma
            continue
        nummer, firma, gattung = z[:9], z[10:40].strip(), re.split(r"\s{3,}", z[40:70].strip())[0]
        if re.fullmatch(r"\d[0-9A-Z]{8}", nummer) and _AKTIE.match(gattung) and not _KEINE.search(gattung) and (t := teile(firma)):
            out.append((nummer, t, gattung.upper()))
    return out


def isin_aus(nummer: str) -> str:
    from .isin import luhn_ok

    return next(i for d in "0123456789" if luhn_ok(i := f"US{nummer}{d}"))


def vorschlag(ticker: str, firma: str, liste: list[tuple[str, list[str], str]]) -> str | None:
    """firma: Name, unter dem die SEC das Kürzel führt. Bei mehr als einer passenden Aktie kein Vorschlag."""
    x = teile(firma)
    if not x:
        return None
    treffer = ([z for z in liste if "".join(z[1]) == "".join(x)] or [z for z in liste if sorted(z[1]) == sorted(x)]
               or [z for z in liste if _aehnlich(x, z[1])])
    if g := GATTUNG.get(ticker):
        treffer = [z for z in treffer if g in z[2] and (g != "CL A" or "CL A" == z[2][:4] or z[2].endswith("CL A"))]
    elif len({tuple(z[1]) for z in treffer}) == 1 and any(re.search(r"\bCL [B-Z]\b", z[2]) for z in treffer):
        return None  # mehrere Gattungen und keine Regel, welche gemeint ist
    return isin_aus(treffer[0][0]) if len(treffer) == 1 else None


def laden() -> tuple[dict[str, str], list]:
    """({Kürzel: Firmenname laut SEC}, Zeilen der neuesten Liste). Fehler als RuntimeError."""
    ua = sec8k.user_agent()
    if not ua:
        raise RuntimeError("SEC_USER_AGENT fehlt")

    def hol(url):
        try:
            r = requests.get(url, headers={"User-Agent": ua}, timeout=90)
        except requests.RequestException as e:
            raise RuntimeError(f"sec.gov: {type(e).__name__}") from e
        if r.status_code != 200:
            raise RuntimeError(f"sec.gov: HTTP {r.status_code}")
        return r
    links = re.findall(r'href="(/files/investment/13flist(\d{4}q\d)[^"]*\.txt)"', hol(SEITE).text)
    if not links:
        raise RuntimeError("sec.gov: Liste nicht gefunden")
    pfad = max(links, key=lambda x: x[1])[0]
    liste = zerlegen(hol("https://www.sec.gov" + pfad).content.decode("latin-1"))
    namen = {v["ticker"].upper(): v["title"] for v in hol(KUERZEL).json().values()}
    if len(liste) < 3000 or len(namen) < 3000:  # Format geändert: lieber nichts als Falsches
        raise RuntimeError(f"sec.gov: Liste unvollständig ({len(liste)} Aktien, {len(namen)} Kürzel)")
    return namen, liste


def vorschlaege(tickers: list[str]) -> dict[str, str]:
    namen, liste = laden()
    out = {}
    for t in tickers:
        k = t.upper().replace(".", "-")
        if k in namen and (i := vorschlag(k, namen[k], liste)):
            out[t] = i
    return out
