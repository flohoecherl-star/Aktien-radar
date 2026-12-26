"""Dividenden je Aktie aus dem Wochenkurs-Abruf (data/web/dividenden.json, reine Anzeige).

Kein eigener Abruf: Yahoo liefert die Ausschüttungen mit den Kursen mit, um Aktiensplits bereinigt und in der Währung des Kurses.
Sonderausschüttungen sind nicht getrennt ausgewiesen und zählen mit.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path

import pandas as pd

FENSTER = 310        # Tage: zählt vier Quartals-, zwei Halbjahres- oder eine Jahreszahlung; Hauptversammlungen wandern um Wochen,
                     # bei 350 Tagen zählten manche Jahreszahlungen doppelt
MONATLICH = 9        # ab so vielen Zahlungen im Fenster zahlt die Firma monatlich, dann zählen zwölf
SONDER = 3.0         # eine Zahlung über dem Dreifachen der üblichen gilt als ungewöhnlich hoch
STILL = 400          # so lange nach der letzten Zahlung gilt die Dividende als ausgefallen
RENDITE_MAX = 25.0   # darüber ist es fast immer ein Datenfehler oder eine einmalige Ausschüttung
UMFELD = 800         # Tage davor und danach, aus denen die übliche Zahlung bestimmt wird
KUERZUNG = 0.95      # unter 95 % des Vorjahres zählt als Kürzung


def splits(s: pd.Series | None) -> list[list]:
    """[[Tag, Faktor], …] der Aktiensplits; 10 = aus einer Aktie werden zehn. Krumme Verhältnisse sind Abspaltungen, bei denen sich
    die Stückzahl nicht ändert; sie bleiben weg."""
    if s is None:
        return []
    out = []
    for t, f in s.dropna().items():
        if f > 0 and not 0.9 < f < 1.1:
            b = Fraction(float(f)).limit_denominator(100)
            if min(b.numerator, b.denominator) <= 10 and abs(float(b) - f) < 1e-3 * f:
                out.append([t.date().isoformat(), round(float(f), 6)])
    return out


def ohne_sonder(v: pd.Series) -> pd.Series:
    """Zahlungen ohne die ungewöhnlich hohen (über dem SONDER-Fachen der üblichen in zwei Jahren davor und danach). War es die einzige
    Zahlung des Jahres, zählt dafür die übliche. Sonst sähe jedes Jahr nach einer Sonderzahlung wie eine Kürzung aus (Costco)."""
    out = v.copy()
    for t, x in v.items():
        nah = v[(v.index >= t - timedelta(days=UMFELD)) & (v.index <= t + timedelta(days=UMFELD))]
        if len(nah) >= 4 and x > SONDER * nah.median() and (nah > x / 2).sum() == 1:
            out[t] = 0.0 if (v.index.year == t.year).sum() > 1 else float(nah.median())
    return out


def auswerten(div: pd.Series | None, kurs: float | None, heute: date, ab: date | None = None) -> dict | None:
    """{y: Rendite der letzten zwölf Monate in %, s: Summe je Aktie, j: [[Jahr, Summe], …] nur volle Jahre und das laufende,
    k: Zahl der Kürzungen in vollen Jahren, o: volle Jahre in Folge ohne Kürzung, g: Wachstum im Jahr über fünf Jahre in %, m: Monate der
    letzten Abschläge, z: zuletzt gesenkt, e: eine Zahlung war ungewöhnlich hoch}. None ohne jede Zahlung. ab: erster Tag der Kursreihe."""
    if div is None:
        return None
    v = div.dropna()
    v = v[v > 0]
    if v.empty:
        return None
    letzte = v.index[-1]
    zwoelf = v[v.index > letzte - timedelta(days=FENSTER)]
    if len(zwoelf) >= MONATLICH:
        zwoelf = v[v.index > letzte - timedelta(days=358)]
    summe = float(zwoelf.sum()) if (heute - letzte.date()).days <= STILL else 0.0
    vorher = v[(v.index <= zwoelf.index[0]) & (v.index > letzte - timedelta(days=5 * 365))]
    sonder = bool(summe and len(vorher) >= 3 and zwoelf.max() > SONDER * vorher.median()
                  and (zwoelf > zwoelf.max() / 2).sum() == 1)  # zahlt sie mehrmals so viel, wurde die Dividende dauerhaft erhöht (Nvidia)
    rendite = summe / kurs * 100 if kurs else None
    if rendite is not None and rendite > RENDITE_MAX:
        rendite = summe = None
    jahre = v.groupby(v.index.year).sum()
    erstes = (ab.year + 1) if ab else int(jahre.index[0]) + 1  # das Jahr, in dem die Reihe beginnt, ist nicht voll
    reihe = [[j, float(f"{float(jahre.get(j, 0.0)):.4g}")] for j in range(erstes, heute.year + 1)]
    while reihe and not reihe[0][1]:  # Jahre vor der ersten Dividende
        reihe.pop(0)
    ueblich = (u := ohne_sonder(v)).groupby(u.index.year).sum()
    voll = [[j, float(ueblich.get(j, 0.0))] for j, _ in reihe if j < heute.year]
    kuerzungen = sum(1 for a, b in zip(voll, voll[1:]) if a[1] and b[1] < a[1] * KUERZUNG)
    ohne = 0  # so viele volle Jahre in Folge ohne Kürzung, vom letzten rückwärts
    for a, b in zip(voll[-2::-1], voll[:0:-1]):
        if not a[1] or b[1] < a[1] * KUERZUNG:
            break
        ohne += 1
    wachstum = ((voll[-1][1] / voll[-6][1]) ** 0.2 - 1) * 100 if len(voll) >= 6 and voll[-6][1] and voll[-1][1] else None
    gesenkt = bool(summe and voll and float(u[u.index >= zwoelf.index[0]].sum()) < voll[-1][1] * KUERZUNG)
    # Wochenkurse tragen das Datum des Montags; der Tag des Abschlags liegt im Schnitt zwei Tage später
    monate = sorted({(t + timedelta(days=2)).month for t in zwoelf.index}) if summe else []
    return {"y": None if rendite is None else round(rendite, 2), "s": None if summe is None else float(f"{summe:.4g}"),
            "j": reihe, "k": kuerzungen, "o": ohne, "g": None if wachstum is None else round(wachstum, 1), "m": monate,
            **({"z": 1} if gesenkt else {}), **({"e": 1} if sonder else {})}


# ------------------------------------------------------------------ Sicherheit der Dividende (feste Regel, auf der Seite nachlesbar)

PUNKTE_MIN = 60       # erst ab so vielen prüfbaren von 100 Punkten gibt es ein Ergebnis
# (Grenze, Punkte) der Reihe nach: Der erste passende Eintrag zählt
ANTEIL_GEWINN = [(50, 25), (65, 18), (80, 10), (100, 3)]
ANTEIL_GELD = [(60, 20), (80, 14), (100, 6)]
JAHRE_OHNE = [(8, 20), (5, 14), (3, 8)]
SCHULDEN = [(1, 15), (2.5, 11), (4, 5)]


def _bis(wert: float, stufen: list) -> int:
    return next((p for g, p in stufen if wert <= g), 0)


def uebliche_rendite(w: dict, jahr: int) -> float | None:
    """War eine Zahlung ungewöhnlich hoch, zählt die übliche: mittlerer Wert der letzten drei vollen Jahre (wie divUeblich auf der Seite)."""
    if not w.get("e") or not w.get("y") or not w.get("s"):
        return w.get("y")
    j = sorted([x for y, x in w["j"] if y < jahr and x > 0][-3:])
    return min(w["y"], w["y"] * j[(len(j) - 1) // 2] / w["s"]) if j else w["y"]


def kgv_basis(z: dict) -> float | None:
    """KGV auf den Gewinn der letzten zwölf Monate; weicht er stark von der Schätzung für das laufende Jahr ab, zählt die Schätzung."""
    ok = lambda v: v if v is not None and 0 < v < 150 else None
    a, l = ok(z.get("ka")), ok(z.get("kl"))
    return a if a and (not l or max(a / l, l / a) <= 1.5) else l


def sicherheit(w: dict, r: dict, jahr: int) -> dict:
    """{si: 0 bis 100 oder None, pa: Anteil am Gewinn in %, pf: Anteil am freien Geld in %, w: Warnungen, fa: Verdacht auf Dividendenfalle}.
    w: Eintrag aus dividenden.json, r: Zeile aus ranking.json."""
    z, y = r.get("kz") or {}, uebliche_rendite(w, jahr)
    if not y:
        return {}
    haus, bank = r.get("s") == "Real Estate", bool(z.get("fin"))  # Immobilienfirmen: Abschreibungen drücken den Gewinn, der Anteil täuscht
    verlust = z.get("ni3") == 0 and (z.get("mg") is not None and z["mg"] < 0)
    kgv = kgv_basis(z)
    anteil = None if haus else y * kgv if kgv else None
    geld = None
    if not haus and not bank and not z.get("am"):
        if z.get("ccs") == 0:
            geld = 999.0
        elif anteil is not None and z.get("cc") is not None:
            geld = anteil / z["cc"] * 100 if z["cc"] > 0 else 999.0
    summe = moeglich = 0
    for wert, punkte in (
            (0 if verlust else None if anteil is None else _bis(anteil, ANTEIL_GEWINN), 25),
            (None if geld is None else _bis(geld, ANTEIL_GELD), 20),
            (next((p for g, p in JAHRE_OHNE if w.get("o", 0) >= g), 0) if not w.get("z") else 0, 20),
            (None if w.get("g") is None else 10 if w["g"] >= 5 else 6 if w["g"] >= 0 else 0, 10),
            (None if bank or z.get("am") else 0 if z.get("ev") else None if z.get("nd") is None else _bis(z["nd"], SCHULDEN), 15),
            (None if z.get("ni3") is None else 10 * z["ni3"], 10)):
        if wert is not None:
            summe, moeglich = summe + wert, moeglich + punkte
    warn = [k for k, ja in (
        ("gewinn", verlust or (anteil or 0) > 100), ("geld", (geld or 0) > 100), ("gesenkt", bool(w.get("z")) or (w.get("o") == 0 and len(w["j"]) > 2)),
        ("kurs", (r.get("l1") or 0) <= -25), ("umsatz", (z.get("u1") or 0) < 0), ("schulden", bool(z.get("ev")) or (z.get("nd") or 0) > 4 and not bank)) if ja]
    falle = (y >= 5 and len(warn) >= 2) or (y >= 8 and len(warn) >= 1) or {"gewinn", "geld"} <= set(warn)
    return {"si": round(summe + (100 - moeglich) / 2) if moeglich >= PUNKTE_MIN else None,  # nicht Prüfbares zählt halb
            "pa": None if anteil is None else round(anteil), "pf": None if geld is None else round(geld), "w": warn, **({"fa": 1} if falle else {})}


def sicherheit_schreiben(ordner: Path, heute: date) -> int:
    """Ergänzt dividenden.json um das Feld „x“ (Ergebnis von sicherheit) je Aktie. Liest nur Dateien, fragt nichts ab."""
    pfad = ordner / "dividenden.json"
    d = json.loads(pfad.read_text(encoding="utf-8"))
    zeilen = {f"{r['m']}:{r['t']}": r for r in json.loads((ordner / "ranking.json").read_text(encoding="utf-8"))["rows"]}
    n = 0
    for k, w in d["w"].items():
        if k in zeilen and "o" in w and (x := sicherheit(w, zeilen[k], heute.year)):
            w["x"] = x
            n += 1
    pfad.write_text(json.dumps(d, separators=(",", ":")), encoding="utf-8")
    return n
