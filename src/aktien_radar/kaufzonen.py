"""Prüft, ob gemerkte Aktien in ihrer Kaufzone liegen. Für die tägliche Prüfaufgabe (docs/tagespruefung.md).

Die Zonen stehen nur im privaten Speicher der Seite. Die Aufgabe legt sie in eine Datei außerhalb des Repos und
ruft auf: python -m aktien_radar.kaufzonen /tmp/privat/favoriten.json  (Ausgabe nur auf dem Bildschirm).
Verglichen werden Tagesschlusskurse in Euro, ohne Dividendenbereinigung, wie auf der Seite.
"""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta

import pandas as pd

from .config import DATA_DIR
from .factors import MINOR_UNITS
from .sektoren import waehrung
from .sources import yahoo

ALT_TAGE = 5  # älter als das ist kein aktueller Kurs


def in_zone(z: dict, kurs: float) -> bool:
    return kurs <= z["o"] and (z.get("u") is None or kurs >= z["u"])


def pruefe(favoriten: dict, kurse: dict[str, list[tuple[date, float]]], heute: date) -> dict:
    """favoriten: {"EU:XYZ": {n, z: {u, o, d}}}; kurse: {"EU:XYZ": [(Tag, Kurs in Euro), …]}, älteste zuerst.
    neu = heute erstmals darin (oder heute festgelegt und schon darin): dafür gibt es eine Nachricht."""
    out = {"neu": [], "darin": [], "ohne_kurs": []}
    for k, f in favoriten.items():
        z = f.get("z")
        if not z or z.get("o") is None:
            continue
        reihe = kurse.get(k) or []
        if not reihe or (heute - reihe[-1][0]).days > ALT_TAGE:
            out["ohne_kurs"].append(f.get("n", k))
            continue
        tag, kurs = reihe[-1]
        if not in_zone(z, kurs):
            continue
        eintrag = {"name": f.get("n", k), "kurs": round(kurs, 2), "tag": tag.isoformat(), "u": z.get("u"), "o": z["o"]}
        out["darin"].append(eintrag)
        frisch = len(reihe) < 2 or not in_zone(z, reihe[-2][1])
        heute_gesetzt = len(reihe) > 1 and str(z.get("d", "")) > reihe[-2][0].isoformat()
        if tag == heute and (frisch or heute_gesetzt):  # an Börsenfeiertagen keine Wiederholung
            out["neu"].append(eintrag)
    return out


def kurse_in_euro(schluessel: list[str], cur: dict[str, str], heute: date,
                  holen=None, holen_fx=None) -> dict[str, list[tuple[date, float]]]:
    """Die letzten Schlusskurse je Aktie in Euro. cur: Handelswährung laut ranking.json (London: GBp)."""
    holen = holen or (lambda s: yahoo.fetch_prices(s, period="1mo", bereinigt=False))
    holen_fx = holen_fx or yahoo.fetch_fx_history
    symbol = {k: yahoo.yahoo_symbol(k.split(":", 1)[1], k.split(":", 1)[0]) for k in schluessel}
    code = {k: waehrung(k.split(":", 1)[1], k.split(":", 1)[0], cur.get(k)) for k in schluessel}
    preise = holen(list(symbol.values()))
    codes = sorted({c for c in code.values() if c != "EUR"})
    fx = holen_fx(codes, heute - timedelta(days=45)) if codes else pd.DataFrame()
    out = {}
    for k, s in symbol.items():
        if s not in preise:
            continue
        p = preise[s].dropna() / (100 if cur.get(k) in MINOR_UNITS else 1)
        if code[k] != "EUR":
            if code[k] not in fx:
                continue
            p = (p / fx[code[k]].dropna().reindex(p.index, method="ffill")).dropna()
        out[k] = [(t.date(), float(v)) for t, v in p.iloc[-2:].items()]
    return out


def main(datei: str, heute: date | None = None) -> int:
    heute = heute or date.today()
    favoriten = json.loads(open(datei, encoding="utf-8").read()).get("f", {})
    mit = {k: f for k, f in favoriten.items() if f.get("z")}
    if not mit:
        print("Keine Kaufzonen eingetragen.")
        return 0
    rows = json.loads((DATA_DIR / "web" / "ranking.json").read_text(encoding="utf-8"))["rows"]
    cur = {f"{r['m']}:{r['t']}": r.get("cur") for r in rows}
    out = pruefe(mit, kurse_in_euro(list(mit), cur, heute), heute)
    print(json.dumps({"geprueft": len(mit), **out}, ensure_ascii=False, indent=1))
    return 1 if len(out["ohne_kurs"]) == len(mit) else 0  # gar kein Kurs: Fehler, nicht „alles ruhig“


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
