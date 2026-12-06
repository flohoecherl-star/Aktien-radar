"""Rückblick der Momentum-Rotation auf dem eigenen Universum, je Markt.
Aufruf: PYTHONPATH=src python scripts/backtest_strategien.py [Jahre]   (Standard 5)
Schreibt data/backtest_strategien.md.

Je Monatsende das Depot nach der Regel bilden (inklusive Pufferzone und Marktregime), den Folgemonat gleichgewichtet
messen und mit dem gleichgewichteten Universum vergleichen. Kosten: 0,25 % je umgeschichtetem Anteil.
Vorsicht: nur heutige Indexmitglieder (Survivorship-Bias). Die absolute Rendite ist zu hoch; aussagekräftig ist
nur der Abstand zum Universum, und auch der ist leicht geschönt. Hürde wegen 4 getesteter Märkte: t > 3.
"""

import sys
from datetime import date

import numpy as np
import pandas as pd

from aktien_radar import statistik as ST
from aktien_radar import strategien as S
from aktien_radar.config import DATA_DIR, MARKETS
from aktien_radar.sources import yahoo
from aktien_radar.universe import load_universe

KOSTEN = 0.0025
jahre = int(sys.argv[1]) if len(sys.argv) > 1 else 5
uni = load_universe()
zeilen = [f"# Rückblick Momentum-Rotation ({date.today()}, {jahre} Jahre Kurse)", "", __doc__.split("\n\n", 1)[1], ""]
n_tests = len(MARKETS)
for market, label in MARKETS.items():
    syms = {yahoo.yahoo_symbol(u["ticker"], u["market"]): u["ticker"] for u in uni if u["market"] == market}
    closes = yahoo.fetch_prices(list(syms), period=f"{jahre}y").rename(columns=syms).sort_index().ffill(limit=5)
    if closes.shape[1] < 30:
        continue
    sig = [t for t in S.signal_positions(closes.index) if t >= S.LOOKBACK]
    held: set[str] = set()
    monate = []
    for a, b in zip(sig[:-1], sig[1:]):
        res = S.momentum_rotation(closes, held, t=a)
        picks = {p["symbol"] for p in res["picks"]} if res["regime"] is not False else set()
        r_all = (closes.iloc[b] / closes.iloc[a] - 1).dropna()
        r_dep = r_all.reindex(sorted(picks)).dropna().mean() if picks else 0.0
        wechsel = len(picks ^ held) / max(1, len(picks | held))
        monate.append({"monat": str(closes.index[b].date())[:7], "depot": r_dep - wechsel * KOSTEN, "markt": r_all.mean()})
        held = picks
    m = pd.DataFrame(monate)
    if len(m) < 12:
        continue
    x = m["depot"] - m["markt"]
    t = float(x.mean() / x.std(ddof=1) * np.sqrt(len(x))) if x.std(ddof=1) > 0 else None
    mt = ST.multitest(t, n_tests)
    zeilen += [f"## {label} ({closes.shape[1]} Aktien, {len(m)} Monate)", "",
               f"- Depot nach Kosten: {m['depot'].mean() * 1200:+.1f} % p. a. (einfach hochgerechnet)",
               f"- Gleichgewichtetes Universum: {m['markt'].mean() * 1200:+.1f} % p. a.",
               f"- Mehrrendite: {x.mean() * 1200:+.1f} % p. a., Monate besser: {(x > 0).mean() * 100:.0f} %",
               f"- {mt['text']}", ""]
out = DATA_DIR / "backtest_strategien.md"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text("\n".join(zeilen), encoding="utf-8")
print("\n".join(zeilen))
