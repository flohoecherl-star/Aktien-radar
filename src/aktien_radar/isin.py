"""ISIN je Aktie: nur ausgeben, was sicher ist. Nie raten.

Sicher heißt: (1) Prüfziffer stimmt, (2) laut amtlichem EU-Register (ESMA FIRDS) aktuell an
einer deutschen Börse gelistet, dort unter einem passenden Firmennamen, (3) eine zweite Quelle
ordnet die ISIN unserem Kürzel zu: Wikidata, die Yahoo-Suche nach der ISIN oder bei US-Firmen
die amtlichen Listen der SEC (isin_us.py).
(2) erkennt veraltete ISINs: Yahoo und Wikidata allein führen auch ausgelaufene noch.

Die Grundliste liegt in config/isin.csv. Der Wochenlauf schreibt Änderungen nach
data/isin_stand.csv (Branch `daten`); je Aktie gilt der jüngere Eintrag. An die Dienste
gehen nur Kürzel, Firmennamen und ISINs.
"""
from __future__ import annotations

import csv
import io
import logging
import random
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import requests

from . import config

log = logging.getLogger("aktien_radar")

BASIS = config.ROOT / "config" / "isin.csv"
STAND = config.ROOT / "data" / "isin_stand.csv"
FELDER = ["ticker", "market", "isin", "quelle", "geprueft_am", "status"]

FIRDS = "https://registers.esma.europa.eu/solr/esma_registers_firds/select"
WIKIDATA = "https://query.wikidata.org/sparql"
YAHOO = "https://query1.finance.yahoo.com/v1/finance/search"
AGENT = {"User-Agent": "aktien-radar/1.0"}
DEUTSCH = ("FRAA", "FRAB", "MUNB", "XGAT", "HAMB", "DUSB", "STUB", "XETB", "XETA")

ALTER_SICHER = 28     # Tage, bis eine sichere ISIN neu gegen das Register geprüft wird
ALTER_UNSICHER = 28   # Tage, bis eine unsichere Aktie neu gesucht wird
MAX_SUCHEN = 40       # neue Suchen je Lauf
ZEIT_MAX = 120        # Sekunden je Lauf
JE_ABFRAGE = 25       # ISINs je Abfrage im Register; mit 50 bricht der Dienst zeitweise ab (504)

# Börsenzusatz -> Teil des englischen Börsennamens bei Wikidata; US muss genau passen
BOERSEN = {"DE": ("frankfurt", "xetra"), "L": ("london stock",), "PA": ("paris",), "AS": ("amsterdam",),
           "BR": ("brussels",), "LS": ("lisbon",), "IR": ("dublin", "irish"), "SW": ("six swiss", "swiss exchange"),
           "ST": ("stockholm",), "CO": ("copenhagen",), "HE": ("helsinki",), "OL": ("oslo",),
           "MI": ("italiana", "milan"), "MC": ("madrid",), "WA": ("warsaw",), "AT": ("athens",),
           "VI": ("vienna", "wiener"), "TO": ("toronto stock",), "AX": ("australian",), "HK": ("hong kong",)}
US_BOERSEN = {"new york stock exchange", "nasdaq"}
# Heimatland je Börsenzusatz (Anfang der ISIN)
LAND = {"US": "US", "DE": "DE", "L": "GB", "PA": "FR", "AS": "NL", "BR": "BE", "LS": "PT", "IR": "IE",
        "SW": "CH", "ST": "SE", "CO": "DK", "HE": "FI", "OL": "NO", "MI": "IT", "MC": "ES", "WA": "PL",
        "AT": "GR", "VI": "AT", "TO": "CA", "AX": "AU", "HK": "HK"}
# Nachweislich dieselbe Aktie an zwei Börsen: Airbus, HSBC (London/Hongkong), Shopify (New York/Toronto)
GLEICHE_AKTIE = {"NL0000235190", "GB0005405286", "CA82509L1076"}
# Hinterlegungsscheine zählen beim Gattungsvergleich nicht mit
_SCHEIN = re.compile(r"\b(ADRs?|ADS|GDRs?|CDRs?|BDRs?)\b|Dep(os)?\.|Deposit|Receipt|Rcpt", re.I)

_RECHTSFORM = set("""ag se sa s a nv n v plc inc corp corporation co company ltd limited ab asa oyj
spa s p holding holdings group groupe the class cl namens aktien inhaber vorzugsaktien registered
reg shares share shs ord act actions acciones port akt aktier namn anteile o n vz st adr ads
gmbh kgaa and und de of""".split())


def luhn_ok(isin: str) -> bool:
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", isin or ""):
        return False
    ziffern = "".join(str(int(c, 36)) for c in isin)
    summe = 0
    for i, c in enumerate(reversed(ziffern)):
        n = int(c) * (2 if i % 2 else 1)
        summe += n // 10 + n % 10
    return summe % 10 == 0


def woerter(name: str) -> list[str]:
    """Firmenname ohne Rechtsform und Gattung, z. B. „AENA, S.M.E., S.A.“ -> ["aena", "sme"]."""
    s = (name or "").replace("ø", "o").replace("Ø", "O").replace("ł", "l").replace("Ł", "L").replace("ß", "ss")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(\w)\.(?=\w\b)", r"\1", s)  # s.m.e. -> sme
    s = re.sub(r"[’']", "", s)
    return [w for w in re.findall(r"[a-z0-9]+", s) if w not in _RECHTSFORM]


def name_passt(firma: str, register: str) -> bool:
    """Die ersten (bis zu zwei) tragenden Wörter müssen ganz übereinstimmen: „Next“ ist nicht
    „NextDC“, „Deutsche Bank“ nicht „Deutsche Telekom“. Mehrzahl-s zählt nicht."""
    a, b = ([w[:-1] if len(w) > 3 and w.endswith("s") else w for w in woerter(n)] for n in (firma, register))
    if not a or not b:
        return False
    m = min(len(a), len(b), 2)
    return "".join(a[:m]) == "".join(b[:m]) or "".join(a) == "".join(b)


def lade(basis: Path | None = None, stand: Path | None = None) -> dict[tuple[str, str], dict]:
    """(ticker, market) -> Zeile; bei beiden Dateien gewinnt das jüngere Prüfdatum. Ausnahme: Eine
    erfolglose Suche (unsicher, ohne ISIN) verdeckt keine sichere ISIN. Wird eine sichere ISIN
    zurückgezogen, steht sie noch in der Zeile und gilt."""
    aus: dict[tuple[str, str], dict] = {}
    for pfad in (basis or BASIS, stand or STAND):
        if not pfad.exists():
            continue
        with pfad.open(newline="", encoding="utf-8") as f:
            for z in csv.DictReader(f):
                k = (z["ticker"], z["market"])
                alt = aus.get(k)
                if alt and not z["isin"] and alt["status"] == "sicher":
                    continue
                if not alt or z["geprueft_am"] >= alt["geprueft_am"] or (z["status"] == "sicher" and not alt["isin"]):
                    aus[k] = z
    return aus


def speichern(zeilen: dict, pfad: Path) -> None:
    pfad.parent.mkdir(parents=True, exist_ok=True)
    with pfad.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FELDER, lineterminator="\n")
        w.writeheader()
        for k in sorted(zeilen):
            w.writerow(zeilen[k])


def boersenzusatz(ticker: str, markt: str) -> str:
    s = yahoo_symbol(ticker, markt)
    return "US" if markt == "US" else s.rsplit(".", 1)[-1] if "." in s else ""


def boerse_passt(ticker: str, markt: str, boerse: str) -> bool:
    z, b = boersenzusatz(ticker, markt), (boerse or "").lower().strip()
    return b in US_BOERSEN if z == "US" else any(t in b for t in BOERSEN.get(z, ()))


def doppelte(zeilen: dict) -> set[tuple[str, str]]:
    """Bremse: Steht dieselbe ISIN bei mehreren Aktien und ist es nicht nachweislich dieselbe,
    bleibt höchstens die eine Zeile, deren Börse im Heimatland der ISIN liegt."""
    je: dict[str, list] = {}
    for k, z in zeilen.items():
        if z["status"] == "sicher":
            je.setdefault(z["isin"], []).append(k)
    weg: set = set()
    for i, ks in je.items():
        if len(ks) < 2 or i in GLEICHE_AKTIE:
            continue
        heimat = [k for k in ks if LAND.get(boersenzusatz(*k)) == i[:2]]
        weg.update(k for k in ks if len(heimat) != 1 or k != heimat[0])
    return weg


# Von Hand auf der Produktseite des Brokers (ING) geprüft; ersetzt nur eine fehlende ISIN, nie eine automatisch bestätigte
HAND = {("AENA.MC", "EU"): "ES0105046017", ("NXT.L", "EU"): "GB0032089863"}


def sichere() -> dict[tuple[str, str], str]:
    alle = lade()
    weg = doppelte(alle)
    auto = {k: z["isin"] for k, z in alle.items()
            if z["status"] == "sicher" and k not in weg and luhn_ok(z["isin"])}
    vergeben = set(auto.values())
    return {**{k: i for k, i in HAND.items() if i not in vergeben}, **auto}


# --- Abfragen -------------------------------------------------------------

def _get(url: str, params: dict, versuche: int = 3, timeout: int = 45) -> requests.Response:
    for i in range(versuche):
        try:
            r = requests.get(url, params=params, headers=AGENT, timeout=timeout)
            if r.status_code == 200:
                return r
            fehler = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            fehler = type(e).__name__
        time.sleep(2 * (i + 1))
    raise RuntimeError(f"{url.split('/')[2]}: {fehler}")


def _register(q: str, rows: int) -> list[dict]:
    r = _get(FIRDS, {
        "wt": "json", "q": q, "rows": rows,
        "fq": ["type_s:parent", "latest_received_flag:1", "status:(NEW OR UNCH OR MODI)",
               f"mic:({' OR '.join(DEUTSCH)})", "gnr_cfi_code:(ES* OR EP* OR ED* OR CB*)"],  # CB: Immobilienfirmen (REITs) wie Realty Income
        "fl": "isin,gnr_full_name,mrkt_trdng_trmination_date",
    })
    heute = date.today().isoformat()
    return [d for d in r.json()["response"]["docs"]
            if d.get("mrkt_trdng_trmination_date", "9999")[:10] > heute]


def register_nach_isin(isins: list[str]) -> dict[str, set[str]]:
    """ISIN -> Namen im Register, nur für aktuell gelistete."""
    aus: dict[str, set[str]] = {}
    for i in range(0, len(isins), JE_ABFRAGE):
        teil = isins[i:i + JE_ABFRAGE]
        for d in _register(f"isin:({' OR '.join(teil)})", 2000):
            aus.setdefault(d["isin"], set()).add(d.get("gnr_full_name", ""))
    return aus


def _seite(mic: str, gattung: str, start: int, seite: int) -> list[list[str]]:
    r = _get(FIRDS, {
        "wt": "csv", "q": "*:*", "rows": seite, "start": start, "sort": "id asc",
        "fq": ["type_s:parent", "latest_received_flag:1", "status:(NEW OR UNCH OR MODI)",
               f"mic:{mic}", f"gnr_cfi_code:{gattung}"],
        "fl": "isin,gnr_full_name"}, versuche=12, timeout=180)
    return list(csv.reader(io.StringIO(r.content.decode("utf-8"))))[1:]


def register_liste(seite: int = 1000) -> dict[str, set[str]]:
    """Alle in Frankfurt gelisteten Aktien (rund 15.000, wenige Minuten). Große Antworten
    bricht der Dienst ab, deshalb in kleinen Seiten."""
    aus: dict[str, set[str]] = {}
    with ThreadPoolExecutor(3) as pool:
        # je Marktkürzel einzeln: die gemeinsame Abfrage bricht der Dienst ab
        for mic, gattung in [(m, g) for m in ("FRAA", "FRAB") for g in ("ES*", "EP*", "ED*", "CB*")]:
            start, voll = 0, True
            while voll:  # je drei Seiten gleichzeitig, bis eine nicht mehr voll ist
                for zeilen in pool.map(lambda x: _seite(mic, gattung, x, seite), [start, start + seite, start + 2 * seite]):
                    for z in zeilen:
                        aus.setdefault(z[0], set()).add(z[1])
                    voll = voll and len(zeilen) == seite
                start += 3 * seite
    return aus


def nach_name(liste: dict[str, set[str]]):
    """Sucht in der Liste nach dem ersten tragenden Wort bzw. dem zusammengeschriebenen Anfang."""
    index: dict[str, set[str]] = {}
    for isin, namen in liste.items():
        for n in namen:
            if w := woerter(n):
                index.setdefault("".join(w)[:3], set()).add(isin)

    def finde(firma: str) -> dict[str, set[str]]:
        w = woerter(firma)
        treffer = index.get("".join(w)[:3], set()) if w else set()
        return {i: liste[i] for i in treffer if any(name_passt(firma, n) for n in liste[i])}
    return finde


def yahoo_kuerzel(isin: str) -> set[str]:
    time.sleep(0.3)  # Yahoo drosselt schnelle Folgen
    return {q.get("symbol", "") for q in _get(YAHOO, {"q": isin}).json().get("quotes", [])}


def wikidata() -> list[tuple[str, str, str, str]]:
    """(Börsenkürzel, ISIN, Firmenname, Börse) aller Einträge mit beidem; dient nur als Vorschlag."""
    q = ('SELECT ?t ?isin ?cLabel ?exLabel WHERE { ?c wdt:P946 ?isin ; p:P414 ?s . ?s ps:P414 ?ex ; pq:P249 ?t . '
         'SERVICE wikibase:label { bd:serviceParam wikibase:language "en,de". } }')
    r = _get(WIKIDATA, {"query": q, "format": "json"}, timeout=120)
    return [(b["t"]["value"], b["isin"]["value"], b["cLabel"]["value"], b["exLabel"]["value"])
            for b in r.json()["results"]["bindings"]]


def vorschlaege_je_kuerzel(eintraege) -> dict[str, list[tuple[str, str, str]]]:
    aus: dict[str, list] = {}
    for t, isin, name, boerse in eintraege:
        aus.setdefault(re.sub(r"[^A-Z0-9]", "", t.upper()), []).append((isin, name, boerse))
    return aus


def vorschlaege(ticker: str, markt: str, firma: str, je: dict) -> tuple[list[str], set[str]]:
    """(alle ISINs zu Kürzel und Firma, davon die mit passender Börse)."""
    treffer = [(i, b) for i, n, b in je.get(kuerzel_kern(ticker), []) if name_passt(firma, n)]
    return [i for i, _ in treffer], {i for i, b in treffer if boerse_passt(ticker, markt, b)}


# --- Prüfen ---------------------------------------------------------------

def kuerzel_kern(ticker: str) -> str:
    """Yahoo-Symbol ohne Börsenzusatz und Trennzeichen, z. B. „VOLV-B.ST“ -> „VOLVB“."""
    return re.sub(r"[^A-Z0-9]", "", ticker.rsplit(".", 1)[0].upper())


def yahoo_symbol(ticker: str, markt: str) -> str:
    """Wie auf der Seite: „SAP“ (DE) -> SAP.DE, „BRK.B“ (US) -> BRK-B."""
    if markt == "DE" and not ticker.endswith(".DE"):
        return ticker + ".DE"
    return ticker.replace(".", "-") if markt == "US" else ticker


def pruefe(symbol: str, firma: str, kandidaten: dict[str, set[str]], yahoo) -> str | None:
    """Die eine sichere ISIN aus Register-Kandidaten {isin: Namen}, sonst None."""
    passend = [i for i, namen in kandidaten.items()
               if luhn_ok(i) and any(name_passt(firma, n) for n in namen)]
    w = set(woerter(firma))
    passend.sort(key=lambda i: (-max(len(w & set(woerter(n))) for n in kandidaten[i]), i))
    treffer = [i for i in passend[:12] if symbol in yahoo(i)]
    return treffer[0] if len(treffer) == 1 else None


class Gesperrt(RuntimeError):
    """Yahoo antwortet in diesem Lauf nicht mehr."""


def suche(symbol: str, firma: str, vor: list[str], boerse: set[str], finde, yahoo=None) -> tuple[str | None, str]:
    """vor: ISINs, die Wikidata unter diesem Kürzel und Firmennamen führt; boerse: davon die mit
    passender Börse. Ohne Yahoo gilt eine ISIN nur, wenn Börse passt UND das Register unter dem
    Firmennamen keine zweite Aktie führt (andere Firma gleichen Namens, Vorzug, Gattung A/B).
    Sonst muss Yahoo bestätigen. finde: Namenssuche in der Registerliste. -> (isin, quelle)"""
    vor = [i for i in dict.fromkeys(vor) if luhn_ok(i)]
    yahoo = yahoo or yahoo_kuerzel
    namensvettern = finde(firma)
    if vor:
        gelistet = register_nach_isin(vor[:50])
        passend = [i for i, namen in gelistet.items() if any(name_passt(firma, n) for n in namen)]
        aktien = {i for i, namen in namensvettern.items() if not any(_SCHEIN.search(n) for n in namen)}
        if len(passend) == 1 and passend[0] in boerse and aktien <= {passend[0]}:
            return passend[0], "wikidata+firds"
        if passend and (isin := pruefe(symbol, firma, {**namensvettern, **gelistet}, yahoo)):
            return isin, "wikidata+firds+yahoo"
    isin = pruefe(symbol, firma, namensvettern, yahoo)
    return isin, "firds+yahoo" if isin else ""


VORZUG = re.compile(r"vorz|\bvz\b|vz\.|\bprf", re.I)
SONDERLINIE = re.compile(r"verkauf|\being|\bumt|\bnachr|\bjunge|bezug|angedient|\btender|anspr", re.I)  # z. B. „z.Verkauf eing.Namens-Aktien“


def gattung_passt(ticker: str, namen: set[str]) -> bool:
    """Meint die ISIN dieselbe Aktiengattung wie das Kürzel? Deutsche Vorzugsaktien enden auf 3 (SIX3), Stammaktien nicht (SIX2)."""
    if not namen or any(SONDERLINIE.search(n) for n in namen):
        return False
    return any(VORZUG.search(n) for n in namen) == (len(ticker) >= 4 and ticker.endswith("3"))


def aus_bafin(kandidaten: dict[tuple[str, str], str]) -> int:
    """Übernimmt ISINs aus den Meldungen der BaFin (insider_de.isins) für Aktien ohne sichere ISIN: nur wenn das Register sie als
    gehandelt führt und die Gattung passt. Sonst öffnete die Seite beim Broker die falsche Aktie."""
    da, heute = sichere(), date.today().isoformat()
    offen = {k: i for k, i in kandidaten.items() if k not in da and i not in da.values() and luhn_ok(i)}
    if not offen:
        return 0
    register = register_nach_isin(sorted(set(offen.values())))
    neu = {k: {"ticker": k[0], "market": k[1], "isin": i, "quelle": "bafin+firds", "geprueft_am": heute, "status": "sicher"}
           for k, i in offen.items() if gattung_passt(k[0], register.get(i, set()))}
    if neu:
        stand = lade(STAND, STAND)
        stand.update(neu)
        speichern(stand, STAND)
    log.info("ISIN: %d von %d Angaben der BaFin im Register bestätigt", len(neu), len(offen))
    return len(neu)


def us_pruefen(offen: list[tuple[str, str, str]], vor: dict[str, str]) -> dict[tuple[str, str], str]:
    """vor: Vorschläge aus den Listen der SEC (isin_us.py). Es bleibt, was das EU-Register heute unter diesem Firmennamen führt und
    was noch keiner anderen Aktie gehört."""
    kandidaten = {(t, m): (vor[t], firma) for t, m, firma in offen if m == "US" and t in vor}
    register = register_nach_isin(sorted({i for i, _ in kandidaten.values()})) if kandidaten else {}
    vergeben = set(sichere().values())
    return {k: i for k, (i, firma) in kandidaten.items() if i not in vergeben and any(name_passt(firma, n) for n in register.get(i, ()))}


def us_ergaenzen(aktien: list[tuple[str, str, str]]) -> int:
    """US-Aktien ohne sichere ISIN: Nummer aus den amtlichen Listen der SEC, bestätigt durch das EU-Register."""
    from . import isin_us

    da, alle, heute = sichere(), lade(), date.today()
    grenze = (heute - timedelta(days=ALTER_UNSICHER)).isoformat()
    offen = [a for a in aktien if a[1] == "US" and a[:2] not in da and alle.get(a[:2], {"geprueft_am": ""})["geprueft_am"] <= grenze]
    if not offen:
        return 0
    try:
        neu = us_pruefen(offen, isin_us.vorschlaege([a[0] for a in offen]))
    except (RuntimeError, ValueError, KeyError) as e:
        log.warning("ISIN: Listen der SEC nicht nutzbar (%s)", e)
        return 0
    if neu:
        stand = lade(STAND, STAND)
        stand.update({k: {"ticker": k[0], "market": k[1], "isin": i, "quelle": "sec13f+firds", "geprueft_am": heute.isoformat(), "status": "sicher"}
                      for k, i in neu.items()})
        speichern(stand, STAND)
    log.info("ISIN: %d von %d offenen US-Aktien aus den Listen der SEC bestätigt", len(neu), len(offen))
    return len(neu)


def auffrischen(aktien: list[tuple[str, str, str]], zeit_max: float = ZEIT_MAX,
                max_suchen: int = MAX_SUCHEN) -> int:
    """aktien: (ticker, market, firma). Prüft nur Neues, Unsicheres und Altes.

    Bei Ausfall eines Dienstes bleibt die alte Liste stehen. Gibt die Zahl der Änderungen zurück.
    """
    alle, heute = lade(), date.today()
    neu: dict = {}
    start = time.time()

    def alt(z: dict, tage: int) -> bool:
        return z["geprueft_am"] <= (heute - timedelta(days=tage)).isoformat()

    try:
        faellig = [k for k, z in alle.items() if z["status"] == "sicher" and alt(z, ALTER_SICHER)][:400]
        if faellig:
            gelistet = register_nach_isin([alle[k]["isin"] for k in faellig])
            for k in faellig:
                ok = alle[k]["isin"] in gelistet
                neu[k] = {**alle[k], "geprueft_am": heute.isoformat(), "status": "sicher" if ok else "unsicher"}

        offen = [a for a in aktien if (a[0], a[1]) not in alle
                 or (alle[(a[0], a[1])]["status"] != "sicher" and alt(alle[(a[0], a[1])], ALTER_UNSICHER))]
        random.Random(heute.isoformat()).shuffle(offen)  # jede Woche andere zuerst, sonst kommen die hinteren nie dran
        aus, gesucht = [], 0

        def yahoo(i: str):  # nach der ersten Sperre nicht weiter anklopfen; ohne Yahoo Belegbares geht trotzdem weiter
            if aus:
                raise Gesperrt(aus[0])
            try:
                return yahoo_kuerzel(i)
            except RuntimeError as e:
                aus.append(str(e))
                raise Gesperrt(aus[0]) from e
        je: dict = {}
        if offen:
            try:
                je = vorschlaege_je_kuerzel(wikidata())
            except (RuntimeError, ValueError, KeyError) as e:
                log.warning("ISIN: Wikidata nicht erreichbar (%s)", e)
        finde = nach_name(register_liste()) if offen else None
        start_suche = time.time()
        for ticker, markt, firma in offen:
            if time.time() - start_suche > zeit_max or gesucht >= max_suchen:
                break
            vor, boerse = vorschlaege(ticker, markt, firma, je)
            if aus and not vor:
                continue
            try:
                isin, quelle = suche(yahoo_symbol(ticker, markt), firma, vor, boerse, finde, yahoo)
            except Gesperrt:  # nicht als „unsicher“ merken, sonst fragt wochenlang niemand mehr nach
                continue
            gesucht += 1
            alte = alle.get((ticker, markt), {})
            neu[(ticker, markt)] = {
                "ticker": ticker, "market": markt, "isin": isin or alte.get("isin", ""),
                "quelle": quelle or alte.get("quelle", ""), "geprueft_am": heute.isoformat(),
                "status": "sicher" if isin else "unsicher"}
        if aus:
            log.warning("ISIN: Yahoo-Suche gesperrt (%s), nur ohne Yahoo Belegbares geprüft", aus[0])
    except (RuntimeError, ValueError, KeyError) as e:
        log.warning("ISIN: Prüfung abgebrochen, alte Liste bleibt (%s)", e)
    if neu:
        stand = lade(STAND, STAND)
        stand.update(neu)
        speichern(stand, STAND)
    log.info("ISIN: %d Einträge geprüft, %d s", len(neu), time.time() - start)
    return len(neu)


def aufbauen(aktien: list[tuple[str, str, str]], faeden: int = 4) -> None:
    """Einmalig: Grundliste config/isin.csv für alle Aktien neu erstellen."""
    finde = nach_name(register_liste())
    je = vorschlaege_je_kuerzel(wikidata())
    heute = date.today().isoformat()

    def eine(a):
        ticker, markt, firma = a
        vor, boerse = vorschlaege(ticker, markt, firma, je)
        try:
            isin, quelle = suche(yahoo_symbol(ticker, markt), firma, vor, boerse, finde)
        except (RuntimeError, ValueError, KeyError) as e:
            log.warning("ISIN %s: %s", ticker, e)
            return None
        return {"ticker": ticker, "market": markt, "isin": isin or "", "quelle": quelle,
                "geprueft_am": heute, "status": "sicher" if isin else "unsicher"}

    with ThreadPoolExecutor(faeden) as pool:
        zeilen = [z for z in pool.map(eine, aktien) if z]
    je_zeile = {(z["ticker"], z["market"]): z for z in zeilen}
    for k in doppelte(je_zeile):
        je_zeile[k]["status"] = "unsicher"
    speichern(je_zeile, BASIS)


if __name__ == "__main__":
    import json
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    daten = json.loads((config.ROOT / "data" / "web" / "ranking.json").read_text(encoding="utf-8"))
    aufbauen([(r["t"], r["m"], r["n"]) for r in daten["rows"]])
