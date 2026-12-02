"""Prüft die Kaufzonen-Regel aus technik.py an der Kurshistorie des ganzen Universums.
Aufruf: PYTHONPATH=src python scripts/backtest_technik.py [Jahre]
Schreibt data/backtest_technik.md.
"""

import sys
from datetime import date

from aktien_radar import technik
from aktien_radar.config import DATA_DIR
from aktien_radar.sources import yahoo
from aktien_radar.universe import load_universe

KOSTEN = 0.0025  # Gebühren und Slippage je Kauf und Verkauf zusammen (Annahme 0,25 %)
jahre = int(sys.argv[1]) if len(sys.argv) > 1 else 5
symbole = sorted({yahoo.yahoo_symbol(u["ticker"], u["market"]) for u in load_universe()})
kerzen = yahoo.fetch_ohlc(symbole, period=f"{jahre}y")
erg = technik.backtest(kerzen)

zeilen = [f"# Backtest Kaufzone ({date.today()}, {jahre} Jahre, {len(kerzen)} von {len(symbole)} Aktien)", "",
          "Vorsicht: überlappende Zeiträume, nur heutige Indexmitglieder (Survivorship-Bias: Absteiger und Pleiten fehlen, das schönt jede Kaufregel). "
          "Deshalb zählt vor allem der Abstand zur Vergleichsregel „Aufwärtstrend“, nicht die absolute Rendite. "
          f"Kosten: {KOSTEN*100:.2f} % je Kauf und Verkauf, keine Steuern.", ""]
for h, grp in erg.groupby("horizont"):
    zeilen += [f"## {h} Handelstage danach", "", "| Gruppe | Fälle | Aktien | Mittel | Mittel nach Kosten | Median | Trefferquote | Abstand zu Aufwärtstrend |", "|---|---|---|---|---|---|---|---|"]
    ref = grp.loc[grp["gruppe"] == "Aufwärtstrend", "mittel"]
    ref = ref.iloc[0] if len(ref) else float("nan")
    for r in grp.itertuples():
        zeilen.append(f"| {r.gruppe} | {r.n} | {r.aktien} | {r.mittel*100:+.2f} % | {(r.mittel-KOSTEN)*100:+.2f} % | "
                      f"{r.median*100:+.2f} % | {r.treffer*100:.0f} % | {(r.mittel-ref)*100:+.2f} Pp |")
    zeilen.append("")
out = DATA_DIR / "backtest_technik.md"
out.write_text("\n".join(zeilen), encoding="utf-8")
print("\n".join(zeilen))
