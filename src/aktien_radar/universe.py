"""Aktien-Universum: Bestandteile von DAX, MDAX, TecDAX, SDAX, S&P 500 und Nasdaq 100.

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
    market: str  # "US" oder "DE"
    expected: tuple[int, int]  # plausible Anzahl Werte (min, max)


SOURCES = [
    IndexSource("S&P 500", "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies", "US", (490, 510)),
    IndexSource("Nasdaq 100", "https://en.wikipedia.org/wiki/Nasdaq-100", "US", (95, 105)),
    IndexSource("DAX", "https://en.wikipedia.org/wiki/DAX", "DE", (38, 42)),
    IndexSource("MDAX", "https://en.wikipedia.org/wiki/MDAX", "DE", (45, 55)),
    IndexSource("TecDAX", "https://en.wikipedia.org/wiki/TecDAX", "DE", (28, 32)),
    IndexSource("SDAX", "https://en.wikipedia.org/wiki/SDAX", "DE", (65, 75)),
]

SYMBOL_COL = re.compile(r"^(symbol|ticker|ticker symbol|kürzel)$", re.I)
NAME_COL = re.compile(r"^(security|company|name|unternehmen)$", re.I)
FIELDS = ["ticker", "name", "market", "indices"]


def _clean_symbol(raw: str, market: str) -> str:
    s = str(raw).strip().upper()
    s = re.sub(r"\[.*?\]", "", s)  # Fußnoten wie [1]
    s = s.split(":")[-1].strip()  # "XETRA: ADS" -> "ADS"
    if market == "DE":
        s = re.sub(r"\.(DE|F|XETRA)$", "", s)
    return s.replace(".", "-") if market == "US" else s  # BRK.B -> BRK-B


def extract_constituents(html: str, src: IndexSource) -> list[dict]:
    """Findet in einer Wikipedia-Seite die Tabelle der Indexwerte."""
    tables = pd.read_html(io.StringIO(html))
    for t in tables:
        cols = [str(c[-1] if isinstance(c, tuple) else c).strip() for c in t.columns]
        sym = next((c for c in cols if SYMBOL_COL.match(c)), None)
        name = next((c for c in cols if NAME_COL.match(c)), None)
        if not sym or not name:
            continue
        t.columns = cols
        rows = [
            {"ticker": _clean_symbol(r[sym], src.market), "name": str(r[name]).strip(), "market": src.market}
            for _, r in t.iterrows()
            if str(r[sym]).strip() and str(r[sym]).lower() != "nan"
        ]
        lo, hi = src.expected
        if lo <= len(rows) <= hi:
            return rows
        log.warning("%s: Tabelle mit %d Zeilen passt nicht zu erwarteten %d-%d", src.index, len(rows), lo, hi)
    raise ValueError(f"{src.index}: keine passende Tabelle gefunden")


def merge(per_index: dict[str, list[dict]]) -> list[dict]:
    """Fasst die Indizes zusammen. Eine Aktie in mehreren Indizes erscheint einmal."""
    merged: dict[tuple[str, str], dict] = {}
    for index, rows in per_index.items():
        for r in rows:
            key = (r["market"], r["ticker"])
            entry = merged.setdefault(key, {**r, "indices": []})
            entry["indices"].append(index)
    out = [{**e, "indices": ";".join(e["indices"])} for e in merged.values()]
    return sorted(out, key=lambda e: (e["market"], e["ticker"]))


def load_universe() -> list[dict]:
    if not UNIVERSE_PATH.exists():
        return []
    with open(UNIVERSE_PATH, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def save_universe(rows: list[dict]) -> None:
    UNIVERSE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(UNIVERSE_PATH, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows({k: r[k] for k in FIELDS} for r in rows)


def update(session: requests.Session | None = None) -> list[dict]:
    """Lädt alle Indizes neu. Fällt ein Index aus, bleiben seine Werte aus der alten Liste erhalten."""
    http = session or requests.Session()
    old = load_universe()
    per_index: dict[str, list[dict]] = {}
    for src in SOURCES:
        try:
            resp = http.get(src.url, headers={"User-Agent": USER_AGENT}, timeout=30)
            resp.raise_for_status()
            per_index[src.index] = extract_constituents(resp.text, src)
            log.info("%s: %d Werte", src.index, len(per_index[src.index]))
        except Exception as e:
            kept = [r for r in old if src.index in r.get("indices", "").split(";")]
            log.error("%s nicht aktualisiert (%s), behalte %d Werte aus der alten Liste", src.index, e, len(kept))
            if kept:
                per_index[src.index] = [{k: r[k] for k in ("ticker", "name", "market")} for r in kept]
    rows = merge(per_index)
    if rows:
        save_universe(rows)
    return rows


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    result = update()
    print(f"Universum: {len(result)} Aktien gespeichert in {UNIVERSE_PATH}")
    sys.exit(0 if result else 1)
