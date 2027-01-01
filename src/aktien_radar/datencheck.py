"""Plausibilitätsprüfung der Yahoo-Kennzahlen, bevor sie in den Score gehen.

Yahoo liefert vereinzelt Unsinn (Free-Cashflow-Rendite −744 %, Buchwertrendite 93.100 %, Umsatzwachstum +360 %).
Ein solcher Wert landet ganz oben oder ganz unten in seiner Rangfolge und kann eine Aktie allein nach vorn schieben.

Regel: Werte außerhalb weiter, bewusst großzügiger Grenzen werden zur Lücke (nicht gerundet, nicht geschätzt) und
je Aktie protokolliert. Eine Lücke zählt neutral, und ab 4 Lücken fällt der Wert aus den Top-Listen (briefing.py).
Die Grenzen sind eine Setzung, keine Forschung: Sie sollen nur das klar Unmögliche oder Unbrauchbare treffen.
Grenzfälle gibt es (junge Biotech-Firmen mit +500 % Umsatz), deshalb wird jede Streichung angezeigt.
"""

from __future__ import annotations

import math

import pandas as pd

# Kennzahl: (Bezeichnung, Untergrenze, Obergrenze, als Prozent anzeigen)
GRENZEN: dict[str, tuple[str, float, float, bool]] = {
    "ebitda_ev": ("EBITDA/Unternehmenswert", -0.5, 1.0, True),
    "fcf_yield": ("Free-Cashflow-Rendite", -1.0, 0.5, True),
    "earnings_yield": ("Gewinnrendite", -1.0, 0.5, True),
    "book_yield": ("Buchwert/Kurs", -5.0, 10.0, False),
    "gross_margin": ("Bruttomarge", -0.5, 0.995, True),
    "roa": ("Kapitalrendite", -1.0, 0.8, True),
    "roe": ("Eigenkapitalrendite", -5.0, 5.0, True),
    "revenue_growth": ("Umsatzwachstum", -0.95, 3.0, True),
    "earnings_growth": ("Gewinnwachstum", -10.0, 20.0, True),
    "eps_forward_growth": ("erwartetes Gewinnwachstum", -5.0, 10.0, True),
    "mom_12_1": ("12-Monats-Rendite", -0.99, 30.0, True),
    "volatility": ("Schwankung", 0.0, 4.0, True),
}


def _text(label: str, v: float, prozent: bool) -> str:
    zahl = f"{v * 100:,.0f} %" if prozent else f"{v:,.1f}"
    return f"{label} {zahl.replace(',', '.')}"


def pruefen(metrics: pd.DataFrame) -> pd.DataFrame:
    """Kopie der Kennzahlen mit Lücken statt unplausibler Werte und der Spalte datenfehler (Klartext je Aktie)."""
    out = metrics.copy()
    # Vorher erkannte Währungsfehler (rank.waehrung_bereinigt) stehen in derselben Spalte
    vorher = out["waehrungsfehler"] if "waehrungsfehler" in out else [""] * len(out)
    notizen: list[list[str]] = [[v] if isinstance(v, str) and v else [] for v in vorher]
    for col, (label, lo, hi, prozent) in GRENZEN.items():
        if col not in out:
            continue
        werte = pd.to_numeric(out[col], errors="coerce")
        # Bruttomarge exakt 0 ist bei Yahoo ein Platzhalter für „unbekannt“
        schlecht = (werte < lo) | (werte > hi) | ((col == "gross_margin") & (werte == 0))
        for pos, (v, s) in enumerate(zip(werte, schlecht)):
            if s and math.isfinite(v):
                notizen[pos].append(_text(label, v, prozent))
        out[col] = werte.mask(schlecht)
    out["datenfehler"] = ["; ".join(n) for n in notizen]
    return out
