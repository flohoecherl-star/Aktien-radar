"""Aktien-Universum: Bestandteile von DAX, MDAX, SDAX, S&P 500, Nasdaq 100 und STOXX Europe 600.

Märkte: DE (deutsche Indizes, Xetra-Kürzel), US (US-Kürzel), EU (STOXX Europe 600 ohne deutsche
Firmen) und INT (Welt: S&P/TSX 60, S&P/ASX 50, Hang Seng). In EU und INT ist das Kürzel das
vollständige Yahoo-Symbol mit Börsenzusatz, z. B. NESN.SW, RY.TO, BHP.AX, 0005.HK.

TecDAX wird nicht eigens geladen: Seine Werte sind Teil von DAX, MDAX oder SDAX, und die
englische Wikipedia-Seite führt sie nur als Namensliste ohne Kürzel.
Für Tabellen ohne Kürzel (SDAX) wird das Kürzel über die Yahoo-Suche ermittelt und in
config/ticker_lookup.csv zwischengespeichert.

Quelle sind die Index-Listen auf Wikipedia (frei nutzbar, CC BY-SA). Die Seiten ändern
gelegentlich ihr Tabellenformat. Deshalb sucht der Code die passende Tabelle anhand der
Spaltennamen, prüft die Zeilenzahl und behält bei Fehlern die zuletzt gespeicherte Liste.

Aufruf: python -m aktien_radar.universe
"""

from __future__ import annotations

import csv
import io
import logging
import re
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd
import requests

from .config import ROOT

log = logging.getLogger(__name__)
UNIVERSE_PATH = ROOT / "config" / "universe.csv"
USER_AGENT = "aktien-radar/0.1 (persoenliches Analysewerkzeug)"


@dataclass(frozen=True)
class IndexSource:
    index: str
    url: str
    market: str  # "US", "DE", "EU", "INT" oder "NEB"
    expected: tuple[int, int]  # plausible Anzahl Werte (min, max)
    lookup_names: bool = False  # Tabelle hat keine Kürzel, nur Namen
    stoxx: bool = False  # Tabelle mit Land je Firma, Kürzel bekommt den Yahoo-Börsenzusatz
    suffix: str | None = None  # fester Yahoo-Börsenzusatz, z. B. "TO" für Toronto
    pad: int = 0  # Kürzel mit Nullen auffüllen (Hongkong: 5 -> 0005)
    ohne_fonds: bool = False  # Beteiligungs-/Immobilienfonds auslassen (keine Firmen mit Geschäft)


SOURCES = [
    IndexSource("S&P 500", "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies", "US", (490, 510)),
    # Die Bestandteile stehen seit 2026 auf einer eigenen Seite, /wiki/Nasdaq-100 hat keine Tabelle mehr
    IndexSource("Nasdaq 100", "https://en.wikipedia.org/wiki/List_of_NASDAQ-100_companies", "US", (95, 110)),
    IndexSource("DAX", "https://en.wikipedia.org/wiki/DAX", "DE", (38, 42)),
    IndexSource("MDAX", "https://en.wikipedia.org/wiki/MDAX", "DE", (45, 55)),
    IndexSource("SDAX", "https://en.wikipedia.org/wiki/SDAX", "DE", (50, 75), lookup_names=True),
    # 600 Werte, davon rund 68 deutsche: die stecken schon in DAX/MDAX/SDAX und werden ausgelassen
    IndexSource("STOXX Europe 600", "https://en.wikipedia.org/wiki/STOXX_Europe_600", "EU", (480, 560), stoxx=True),
    # Welt: drei kleine Indizes als ein gemeinsamer Markt, einzeln wären die Vergleichsgruppen zu klein
    IndexSource("S&P/TSX 60", "https://en.wikipedia.org/wiki/S%26P/TSX_60", "INT", (55, 65), suffix="TO"),
    IndexSource("S&P/ASX 50", "https://en.wikipedia.org/wiki/S%26P/ASX_50", "INT", (45, 55), suffix="AX"),
    IndexSource("Hang Seng", "https://en.wikipedia.org/wiki/Hang_Seng_Index", "INT", (75, 100), suffix="HK", pad=4),
    # Europäische Nebenwerte: was davon schon im STOXX 600 steckt, bleibt im Markt Europa (merge)
    IndexSource("FTSE 250", "https://en.wikipedia.org/wiki/FTSE_250_Index", "NEB", (130, 260), suffix="L", ohne_fonds=True),
    IndexSource("SMI Mid", "https://en.wikipedia.org/wiki/SMI_MID", "NEB", (24, 36), suffix="SW"),
    IndexSource("AMX", "https://en.wikipedia.org/wiki/AMX_index", "NEB", (20, 30), suffix="AS"),
    IndexSource("FTSE Italia Mid Cap", "https://en.wikipedia.org/wiki/FTSE_Italia_Mid_Cap", "NEB", (40, 75), suffix="MI"),
]
FONDS = re.compile(r"investment trust|investment compan|closed.end|collective investment|equity investment|hedge fund", re.I)
FONDS_NAME = re.compile(r"\b(trust|fund|infrastructure|investment company)\b", re.I)

# Yahoo-Börsenzusatz je Land der Hauptnotiz (Wikipedia nennt für Euronext nur „Euronext“)
YAHOO_SUFFIX = {
    "United Kingdom": "L", "France": "PA", "Switzerland": "SW", "Sweden": "ST", "Italy": "MI",
    "Netherlands": "AS", "Spain": "MC", "Denmark": "CO", "Norway": "OL", "Poland": "WA", "Finland": "HE",
    "Belgium": "BR", "Greece": "AT", "Austria": "VI", "Ireland": "IR", "Portugal": "LS", "Luxembourg": "AS",
}
SKIP_COUNTRIES = {"Germany"}
# Einzelfälle, in denen Land und Börse nicht zusammenpassen (geprüft gegen Yahoo-Kurse)
SYMBOL_FIX = {"MT.PA": "MT.AS",     # ArcelorMittal: Hauptnotiz Amsterdam
              "AF.AS": "AF.PA",     # Air France-KLM: Kurse nur in Paris
              "FAGR.AS": "FAGR.BR",  # Fagron: in Amsterdam steht der Kurs still
              "WDP.AS": "WDP.BR",   # Warehouses De Pauw: Brüssel
              "GLPG.AS": "LKFT.AS",  # Galapagos heißt seit Mai 2026 Lakefront Biotherapeutics
              "BIP-UN.TO": "BIP.TO"}  # Brookfield Infrastructure: neues Kürzel seit Dezember 2026

# SDAX-Werte, die die Yahoo-Suche nicht findet (Wikipedia nennt dort nur Namen; Kürzel und Firmenname am 24.12.2026 geprüft)
XETRA = {"1&1 AG": "1U1", "Drägerwerk AG & Co. KGaA": "DRW3", "Dürr AG": "DUE",
         "Eckert & Ziegler Strahlen- und Medizintechnik AG": "EUZ", "KSB SE & Co. KGaA": "KSB3", "KWS Saat SE & Co. KGaA": "KWS",
         "MLP": "MLP", "Mutares SE & Co. KGaA": "MUX", "Schott Pharma AG & Co. KGaA": "1SXP", "Sto SE & Co. KGaA": "STO3",
         "Südzucker AG": "SZU", "Thyssenkrupp Nucera AG & Co. KGaA": "NCH2", "Wüstenrot & Württembergische AG": "WUW"}
STAND_PATH = ROOT / "config" / "universum_stand.txt"  # Tag der letzten Erneuerung; das Dateidatum taugt in der Cloud nicht

KEINE_AKTIE = {"VAS.AX"}  # steht in der Wikipedia-Liste des ASX 50, ist aber ein Indexfonds

TREND_PATH = Path(__file__).with_name("trendfirmen.csv")  # Firmen der Megatrends, die in keinem der Indizes stehen
LOOKUP_PATH = ROOT / "config" / "ticker_lookup.csv"
SYMBOL_COL = re.compile(r"^(symbol|ticker|ticker symbol|kürzel)$", re.I)
NAME_COL = re.compile(r"^(security|company|name|unternehmen)$", re.I)
FIELDS = ["ticker", "name", "market", "indices"]


def _clean_symbol(raw: str, market: str) -> str:
    s = str(raw).strip().upper()
    s = re.sub(r"\[.*?\]", "", s)  # Fußnoten wie [1]
    s = s.split(":")[-1].strip()  # "XETRA: ADS" -> "ADS"
    if market == "DE":
        s = re.sub(r"\.[A-Z]{1,5}$", "", s)  # ADS.DE -> ADS, AIR.PA -> AIR (Xetra-Kürzel)
    return s.replace(".", "-") if market == "US" else s  # BRK.B -> BRK-B


def stoxx_symbol(raw: str, country: str) -> str | None:
    """Yahoo-Symbol aus Wikipedia-Kürzel und Land: „VOLV B“ + Schweden -> VOLV-B.ST, „BP.“ -> BP.L."""
    suffix = YAHOO_SUFFIX.get(str(country).strip())
    if not suffix:
        return None
    s = re.sub(r"\[.*?\]", "", str(raw)).strip().upper().rstrip(".")
    s = re.sub(r"[\s.]+", "-", s)
    sym = f"{s}.{suffix}"
    return SYMBOL_FIX.get(sym, sym)


def _clean_col(c) -> str:
    c = str(c[-1] if isinstance(c, tuple) else c)
    return re.sub(r"\[.*?\]|\^.*", "", c).replace("\xa0", " ").strip()


def extract_constituents(html: str, src: IndexSource, resolve=None) -> list[dict]:
    """Findet in einer Wikipedia-Seite die Tabelle der Indexwerte.
    resolve(name) -> Kürzel oder None; nur für Tabellen ohne Kürzelspalte."""
    tables = pd.read_html(io.StringIO(html))
    seen = []
    for t in tables:
        cols = [_clean_col(c) for c in t.columns]
        seen.append(cols)
        if len(set(cols)) < len(cols):  # z. B. Tabelle der Indexänderungen (Added/Removed: Ticker, Security doppelt)
            continue
        sym = next((c for c in cols if SYMBOL_COL.match(c)), None)
        name = next((c for c in cols if NAME_COL.match(c)), None)
        if not name or (not sym and not (src.lookup_names and resolve)):
            continue
        if src.stoxx and "Country" not in cols:
            continue
        t.columns = cols
        rows = []
        for _, r in t.iterrows():
            n = re.sub(r"\[.*?\]", "", str(r[name])).strip()
            if src.stoxx:
                if str(r["Country"]).strip() in SKIP_COUNTRIES:
                    continue
                raw = stoxx_symbol(r[sym], r["Country"]) if sym else None
                if raw is None:
                    log.warning("%s: kein Börsenzusatz für %s (%s)", src.index, n, r["Country"])
            else:
                raw = r[sym] if sym else resolve(n)
            if src.ohne_fonds and (FONDS_NAME.search(n) or any(
                    FONDS.search(str(r[c])) for c in cols if re.search("sector|industry|classification", c, re.I))):
                continue
            if not n or n.lower() == "nan" or raw is None or str(raw).strip().lower() in ("", "nan"):
                continue
            if src.stoxx:
                ticker = raw
            elif src.suffix:
                raw = str(raw).split(" / ")[-1]  # zwei Gattungen („SCHN / SCHP“): die liquidere zweite
                ticker = f"{_clean_symbol(raw, 'US').rstrip('-').zfill(src.pad)}.{src.suffix}"  # BBD.B -> BBD-B.TO
            else:
                ticker = _clean_symbol(raw, src.market)
            if ticker not in KEINE_AKTIE:
                rows.append({"ticker": ticker, "name": n, "market": src.market})
        lo, hi = src.expected
        if lo <= len(rows) <= hi:
            return rows
        log.warning("%s: Tabelle mit %d Zeilen passt nicht zu erwarteten %d-%d", src.index, len(rows), lo, hi)
    raise ValueError(f"{src.index}: keine passende Tabelle gefunden, Spalten: {seen[:6]}")


def merge(per_index: dict[str, list[dict]]) -> list[dict]:
    """Fasst die Indizes zusammen. Eine Aktie in mehreren Indizes erscheint einmal."""
    merged: dict[tuple[str, str], dict] = {}
    for index, rows in sorted(per_index.items(), key=lambda kv: any(r["market"] == "NEB" for r in kv[1])):
        for r in rows:
            r = {**r, "ticker": SYMBOL_FIX.get(r["ticker"], r["ticker"])}
            key = (r["market"], r["ticker"])
            if r["market"] == "NEB" and ("EU", r["ticker"]) in merged:  # nicht doppelt führen
                key = ("EU", r["ticker"])
            entry = merged.setdefault(key, {**r, "indices": []})
            entry["indices"].append(index)
    out = [{**e, "indices": ";".join(e["indices"])} for e in merged.values()]
    return sorted(out, key=lambda e: (e["market"], e["ticker"]))


def missing_indices(rows: list[dict]) -> list[str]:
    """Indizes, die in der gespeicherten Liste fehlen."""
    present = {i for r in rows for i in r.get("indices", "").split(";")}
    return [s.index for s in SOURCES if s.index not in present]


def load_universe() -> list[dict]:
    if not UNIVERSE_PATH.exists():
        return []
    with open(UNIVERSE_PATH, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    gibt = {(r["market"], r["ticker"]) for r in rows}
    out = []
    for r in rows:  # neue Kürzel gelten sofort, nicht erst mit der nächsten Listenaktualisierung
        neu = SYMBOL_FIX.get(r["ticker"], r["ticker"])
        if neu in KEINE_AKTIE:
            continue
        if neu != r["ticker"] and {(m, neu) for m in (r["market"], "EU")} & gibt:
            continue
        out.append({**r, "ticker": neu})
    return mit_trendfirmen(out)


def mit_trendfirmen(rows: list[dict]) -> list[dict]:
    """Ergänzt die Firmen aus trendfirmen.csv, damit auch sie Kurse, Kennzahlen und die eigenen Kriterien bekommen.
    Kommt eine davon später in einen Index, gilt der Eintrag aus dem Index."""
    if not rows:
        return rows
    gibt = {r["ticker"] for r in rows}
    with open(TREND_PATH, newline="", encoding="utf-8") as f:
        neu = [{**r, "indices": "Megatrend"} for r in csv.DictReader(f) if r["ticker"] not in gibt]
    return rows + neu


def save_universe(rows: list[dict]) -> None:
    UNIVERSE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(UNIVERSE_PATH, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows({k: r[k] for k in FIELDS} for r in rows)


def load_lookup() -> dict[str, str]:
    if not LOOKUP_PATH.exists():
        return {}
    with open(LOOKUP_PATH, newline="", encoding="utf-8") as f:
        return {r["name"]: r["ticker"] for r in csv.DictReader(f)}


def save_lookup(cache: dict[str, str]) -> None:
    with open(LOOKUP_PATH, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["name", "ticker"])
        w.writerows(sorted(cache.items()))


def make_resolver(cache: dict[str, str]):
    """Kürzel für einen deutschen Firmennamen über die Yahoo-Suche, mit Zwischenspeicher."""
    from .sources.yahoo import search_xetra_symbol

    def resolve(name: str) -> str | None:
        if name in XETRA:
            return XETRA[name]
        if name not in cache:
            sym = search_xetra_symbol(name)
            if sym:
                cache[name] = sym
            else:
                log.warning("Kein Xetra-Kürzel gefunden für %s", name)
        return cache.get(name)

    return resolve


def veraltet(heute: date, tage: int = 6) -> bool:
    """Ist die letzte Erneuerung der Liste mindestens so viele Tage her (oder unbekannt)?"""
    try:
        return (heute - date.fromisoformat(STAND_PATH.read_text(encoding="utf-8").strip())).days >= tage
    except (OSError, ValueError):
        return True


def ausgeschieden(alt: list[dict], neu: list[dict], lebt) -> list[dict]:
    """Aktien, die aus ihrem Index gefallen sind, aber noch gehandelt werden. Sie bleiben im Radar (ohne Index): Wer eine davon
    besitzt oder beobachtet, soll nicht plötzlich ohne Kurs dastehen. lebt(aktie) sagt, ob es noch frische Kurse gibt."""
    gibt = {r["ticker"] for r in neu}  # Kürzel statt Markt und Kürzel: ein Wechsel vom Nebenwerte- in den großen Index zählt nicht doppelt
    return [{**r, "indices": ""} for r in alt if r["ticker"] not in gibt | KEINE_AKTIE and lebt(r)]


def update(session: requests.Session | None = None, resolve=None, lebt=None) -> list[dict]:
    """Lädt alle Indizes neu. Fällt ein Index aus, bleiben seine Werte aus der alten Liste erhalten."""
    http = session or requests.Session()
    cache = load_lookup()
    resolve = resolve or make_resolver(cache)
    old = load_universe()
    per_index: dict[str, list[dict]] = {}
    for src in SOURCES:
        try:
            resp = http.get(src.url, headers={"User-Agent": USER_AGENT}, timeout=30)
            resp.raise_for_status()
            per_index[src.index] = extract_constituents(resp.text, src, resolve)
            log.info("%s: %d Werte", src.index, len(per_index[src.index]))
        except Exception as e:
            kept = [r for r in old if src.index in r.get("indices", "").split(";")]
            log.error("%s nicht aktualisiert (%s), behalte %d Werte aus der alten Liste", src.index, e, len(kept))
            if kept:
                per_index[src.index] = [{k: r[k] for k in ("ticker", "name", "market")} for r in kept]
    if cache:
        save_lookup(cache)
    rows = merge(per_index)
    if rows and lebt:
        weg = ausgeschieden(old, rows, lebt)
        if weg:
            log.info("Nicht mehr im Index, bleiben im Radar: %s", ", ".join(r["ticker"] for r in weg))
        rows = sorted(rows + weg, key=lambda e: (e["market"], e["ticker"]))
    if rows:
        save_universe(rows)
        STAND_PATH.write_text(date.today().isoformat() + "\n", encoding="utf-8")
    return rows


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    result = update()
    print(f"Universum: {len(result)} Aktien gespeichert in {UNIVERSE_PATH}")
    sys.exit(0 if result else 1)
