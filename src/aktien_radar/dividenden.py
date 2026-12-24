"""Dividenden je Aktie aus dem Wochenkurs-Abruf (data/web/dividenden.json, reine Anzeige).

Kein eigener Abruf: Yahoo liefert die Ausschüttungen mit den Kursen mit, um Aktiensplits bereinigt und in der Währung des Kurses.
Sonderausschüttungen sind nicht getrennt ausgewiesen und zählen mit.
"""

from __future__ import annotations

from datetime import date, timedelta
from fractions import Fraction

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
    k: Zahl der Kürzungen in vollen Jahren, e: eine Zahlung war ungewöhnlich hoch}. None ohne jede Zahlung. ab: erster Tag der Kursreihe."""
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
    return {"y": None if rendite is None else round(rendite, 2), "s": None if summe is None else float(f"{summe:.4g}"),
            "j": reihe, "k": kuerzungen, **({"e": 1} if sonder else {})}
