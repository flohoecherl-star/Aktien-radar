"""Vergleicht die neue Rangliste mit der vorigen und schreibt Auffälligkeiten nach data/web/status.json.

Findet, was einzelne Grenzen (datencheck.py) nicht sehen: Kurssprünge durch Aktiensplits oder falsche Währung, Börsenwerte,
die nicht zum Kurs passen, plötzlich fehlende Werte. Ändert nichts an Rang oder Kennzahlen; die Seite zeigt die Punkte unter
„Datenstand“, der Wochenlauf nennt sie im Briefing.
"""

from __future__ import annotations

import json
import logging
from datetime import date
from pathlib import Path

from .config import DATA_DIR

log = logging.getLogger("aktien_radar")
WEB = DATA_DIR / "web"
SPRUNG = 0.6        # so stark ändert sich ein Kurs zwischen zwei Läufen selten ohne Split oder Datenfehler
WERT_SPIEL = 1.6    # Börsenwert und Kurs dürfen sich höchstens um diesen Faktor verschieden entwickeln
NAMEN = 6


def lesen(pfad: Path | None = None) -> dict:
    """{datum, rows: {Aktie: Zeile}}; leer, wenn es noch keine Rangliste gibt."""
    try:
        j = json.loads((pfad or WEB / "ranking.json").read_text(encoding="utf-8"))
        return {"datum": j["datum"], "rows": {f"{r['m']}:{r['t']}": r for r in j["rows"]}}
    except (OSError, ValueError, KeyError):
        return {}


def _liste(zeilen: list[dict]) -> str:
    namen = [z["n"] for z in zeilen]
    return ", ".join(namen[:NAMEN]) + (f" und {len(namen) - NAMEN} weitere" if len(namen) > NAMEN else "")


def punkte(alt: dict, neu: dict) -> list[str]:
    """Sätze zu allem, was gegenüber dem vorigen Lauf auffällt."""
    if not alt or not neu or not neu.get("rows"):
        return []
    a, n, out = alt["rows"], neu["rows"], []
    beide = [(a[k], n[k]) for k in n if k in a]
    if abs(len(n) - len(a)) > 0.03 * len(a):
        out.append(f"Die Zahl der Aktien hat sich von {len(a)} auf {len(n)} geändert.")
    tage = (date.fromisoformat(neu["datum"]) - date.fromisoformat(alt["datum"])).days
    if tage <= 21:
        for x, y in beide:
            if x.get("k") and y.get("k") and not 1 - SPRUNG < y["k"] / x["k"] < 1 / (1 - SPRUNG):
                von, auf = (f"{v:.2f}".replace(".", ",") for v in (x["k"], y["k"]))
                out.append(f"{y['n']}: Kurs von {von} auf {auf} €. Das kann echt sein, aber auch ein Aktiensplit oder ein Datenfehler.")
        schief = []
        for x, y in beide:
            mx, my = (x.get("kz") or {}).get("mc"), (y.get("kz") or {}).get("mc")
            if mx and my and x.get("k") and y.get("k"):
                q = (my / mx) / (y["k"] / x["k"])
                if not 1 / WERT_SPIEL < q < WERT_SPIEL:
                    schief.append(y)
        if schief:
            out.append(f"Börsenwert passt nicht zur Kursänderung: {_liste(schief)}. Aktienzahl oder Währung prüfen.")
    for text, fehlt in (("ohne Kurs", lambda r: r.get("k") is None), ("ohne Kennzahlen", lambda r: not r.get("kz") or r.get("kzv") == "fehlt"),
                        ("ohne Branche", lambda r: r.get("s") in (None, "", "Unbekannt"))):
        va, vn = sum(map(fehlt, a.values())) / len(a), sum(map(fehlt, n.values())) / len(n)
        if vn - va > 0.02:
            out.append(f"{round(vn * len(n))} Aktien sind {text}, vorher waren es {round(va * len(a))}.")
    alte = [y["kzv"] for y in n.values() if y.get("kzv") and y["kzv"] != "fehlt"]
    if len(alte) > 0.05 * len(n):
        out.append(f"{len(alte)} Aktien haben Kennzahlen aus einem früheren Lauf (ab {'.'.join(reversed(min(alte).split('-')))}), weil Yahoo nicht "
                   "geantwortet hat. KGV und Börsenwert sind auf den neuen Kurs umgerechnet.")
    weg = [y for x, y in beide if y.get("lk") is not None and x.get("lk") is None]
    if weg:
        out.append(f"Neu ohne aktuellen Kurs: {_liste(weg)}.")
    fest = [y for x, y in beide if (y.get("fp") or y.get("ue")) and not (x.get("fp") or x.get("ue"))]
    if fest:
        out.append(f"Neu mit Zeichen einer Übernahme: {_liste(fest)}.")
    return out


def pruefen(alt: dict, web: Path | None = None) -> list[str]:
    """Nach dem Lauf: vergleicht mit dem Stand davor (alt = lesen() vor dem Lauf) und schreibt status.json."""
    web = web or WEB
    neu = lesen(web / "ranking.json")
    p = punkte(alt, neu)
    for ordner, name in (("kurse", "Kursverläufe"), ("zahlen", "Jahreszahlen")):
        da = len(list((web / ordner).glob("*.json"))) if (web / ordner).exists() else 0
        if da < 48:
            p.append(f"{name}: nur {da} von 48 Dateien geschrieben.")
    (web / "status.json").write_text(json.dumps({"stand": neu.get("datum"), "vorher": alt.get("datum"), "punkte": p[:15]}, ensure_ascii=False),
                                     encoding="utf-8")
    for t in p:
        log.warning("Datenprüfung: %s", t)
    return p
