"""Tagesstand für Favoriten und Depot: Schlusskurse in Euro und neue Meldungen (docs/tagespruefung.md).

Aufruf: python -m aktien_radar.tagesstand /tmp/privat/speicher.json /tmp/privat/ranking.json
speicher.json ist {Dokumentname: Daten} aus dem privaten Speicher der Seite und liegt außerhalb des Repos.
Schreibt daneben tag.json, das die Aufgabe als Dokument `_tag` in den privaten Speicher legt:
{d: Tag, k: {Aktie: {p: Kurs in Euro, t: Kurstag, v: Schlusskurs davor}}, ohne: [Namen], m: [{k, n, t: Satz, q: Quelle, url, d: Tag}]}
Ob ein Kurs in einer Kaufzone liegt, entscheidet die Seite. Kurse ohne Dividendenbereinigung, wie auf der Seite.
"""

from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from .config import load_settings
from .factors import MINOR_UNITS
from .nachrichten import aktien, sammeln
from .sektoren import waehrung
from .sources import yahoo

ALT_TAGE = 5       # älter als das ist kein aktueller Kurs
MELDUNG_TAGE = 7   # so lange bleibt eine Meldung auf der Seite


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


def tagesstand(liste: dict[str, dict], kurse: dict[str, list[tuple[date, float]]], woche: dict[str, float],
               alt: dict, heute: date) -> dict:
    """woche: Kurs aus dem Wochenlauf. Mehr als Halbierung oder Verdopplung dagegen ist fast immer ein
    Aktiensplit oder Datenfehler und wird nicht gezeigt."""
    k, ohne = {}, []
    for s, a in liste.items():
        reihe = kurse.get(s) or []
        if not reihe or (heute - reihe[-1][0]).days > ALT_TAGE or (woche.get(s) and not 0.5 < reihe[-1][1] / woche[s] < 2):
            ohne.append(a["name"])
            continue
        k[s] = {"p": round(reihe[-1][1], 4), "t": reihe[-1][0].isoformat()}
        if len(reihe) > 1 and (reihe[-1][0] - reihe[-2][0]).days <= ALT_TAGE and 0.5 < reihe[-1][1] / reihe[-2][1] < 2:
            k[s]["v"] = round(reihe[-2][1], 4)  # für die Tagesänderung; über lange Lücken wäre sie irreführend
    ab = (heute - timedelta(days=MELDUNG_TAGE)).isoformat()
    return {"d": heute.isoformat(), "k": k, "ohne": ohne,
            "m": [m for m in alt.get("m", []) if m.get("d", "") >= ab and m.get("k") in liste]}


def neue_kuerzel(liste: dict[str, dict], rows: dict[str, dict]) -> dict[str, dict]:
    """Firmen wechseln ihr Börsenkürzel (Air France-KLM: AF.AS, dann AF.PA). Wer nicht mehr in der Rangliste steht, gilt unter dem Kürzel
    weiter, das dort jetzt denselben Namen trägt. Nur bei genau einem Treffer; die Seite macht es genauso (kuerzelAngleichen)."""
    namen: dict[str, list[str]] = {}
    for k, r in rows.items():
        namen.setdefault(r.get("n", ""), []).append(k)
    out = {}
    for s, a in liste.items():
        treffer = namen.get(a["name"], []) if s not in rows else []
        out[treffer[0] if len(treffer) == 1 and treffer[0] not in liste else s] = a
    return out


def main(speicher: str, ranking: str, heute: date | None = None) -> int:
    heute = heute or date.today()
    docs = json.loads(Path(speicher).read_text(encoding="utf-8"))
    rows = {f"{r['m']}:{r['t']}": r for r in json.loads(Path(ranking).read_text(encoding="utf-8"))["rows"]}
    # Offene Käufe im Trading-Topf (nur Papier) brauchen auch einen Tageskurs, zählen aber nicht als Depot
    topf = {x["k"]: {"n": x.get("n")} for x in docs.get("_papier", {}).get("l", []) if x.get("k") and not x.get("x")}
    liste = aktien({**topf, **docs.get("_favoriten", {}).get("f", {})}, [d for n, d in docs.items() if not n.startswith("_")])
    liste = neue_kuerzel(liste, rows)
    if not liste:
        print("Keine Favoriten und keine Käufe eingetragen.")
        return 0
    kurse = kurse_in_euro(list(liste), {s: rows.get(s, {}).get("cur") for s in liste}, heute)
    tag = tagesstand(liste, kurse, {s: rows[s].get("k") for s in liste if s in rows}, docs.get("_tag", {}), heute)
    ziel = Path(speicher).with_name("tag.json")
    ziel.write_text(json.dumps(tag, ensure_ascii=False), encoding="utf-8")
    neu = sammeln(liste, 74 if heute.weekday() == 0 else 26, datetime.now(timezone.utc), load_settings().finnhub_api_key)
    print(json.dumps({"datei": str(ziel), "kurse": len(tag["k"]), "ohne_kurs": tag["ohne"],
                      "schon_auf_der_seite": tag["m"], "neue_meldungen": neu}, ensure_ascii=False, indent=1))
    return 0 if tag["k"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
