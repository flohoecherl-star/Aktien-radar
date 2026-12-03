"""Vergleicht die Ranking-Profile mit echten Folgerenditen (Vorwärtstest).

Ein echter Rückblick-Backtest der Profile ist mit kostenlosen Daten nicht sauber möglich: Yahoo liefert
Bewertungskennzahlen nur für heute, nicht für frühere Stichtage. Wer heutige Kennzahlen auf alte Kurse
anwendet, schaut in die Zukunft (Look-ahead-Bias). Deshalb speichert das Tool jedes Tagesranking und
misst hier nachträglich, wie sich die Top-Werte jedes Profils danach entwickelt haben.

Aufruf: PYTHONPATH=src python scripts/profilvergleich.py
Schreibt data/profilvergleich.md. Aussagekräftig frühestens nach etwa drei Monaten Ranking-Historie.
"""

from datetime import date

import pandas as pd

from aktien_radar import db
from aktien_radar.briefing import MAX_LUECKEN, diversified_top
from aktien_radar.config import DATA_DIR
from aktien_radar.sources import yahoo

TOP = 20
HORIZONTE = (20, 60, 120)
KOSTEN = 0.0025  # Kauf und Verkauf zusammen
# Profil -> (Rangspalte, Höchstzahl je Sektor). Gemessen wird die Top-Liste so, wie sie im Briefing steht.
PROFILE = {"Defensiv": ("rang", 4), "Ausgewogen": ("rang_ausgewogen", 4), "Offensiv": ("rang_offensiv", 6),
           "catCapital-ähnlich": ("cc_rang", 4), "Chance (alt)": ("chance_rang", 6)}

with db.connect() as conn:
    hist = pd.read_sql_query("SELECT * FROM rankings", conn)
hist = hist[hist["daten_luecken"] < MAX_LUECKEN]
tage = sorted(hist["datum"].unique())
symbole = sorted({yahoo.yahoo_symbol(t, m) for t, m in zip(hist["ticker"], hist["market"])})
kurse = yahoo.fetch_prices(symbole, period="2y")
kurse.index = pd.to_datetime(kurse.index).tz_localize(None)

zeilen = []
for d in tage:
    start = kurse.index.searchsorted(pd.Timestamp(d))
    tag = hist[hist["datum"] == d]
    for h in HORIZONTE:
        if start + h >= len(kurse):
            continue
        ret = kurse.iloc[start + h] / kurse.iloc[start] - 1
        for market in ("DE", "US"):
            m = tag[tag["market"] == market]
            syms = lambda df: [yahoo.yahoo_symbol(t, market) for t in df["ticker"]]
            alle = ret.reindex(syms(m)).dropna()
            for name, (col, je_sektor) in PROFILE.items():
                if col not in m or m[col].isna().all():
                    continue
                if name == "Defensiv" and ("rang_ausgewogen" not in m or m["rang_ausgewogen"].isna().all()):
                    continue  # „rang“ vor Dezember 2026 war die alte, verzerrte Rechnung
                top = diversified_top(m, TOP, je_sektor, col)
                r = ret.reindex(syms(top)).dropna()
                if len(r):
                    zeilen.append({"datum": d, "horizont": h, "markt": market, "profil": name,
                                   "rendite": r.mean() - KOSTEN, "markt_schnitt": alle.mean()})

out = [f"# Profilvergleich (Stand {date.today()}, {len(tage)} Ranking-Tage)", "",
       f"Top {TOP} je Markt und Profil (mit Sektordeckel wie im Briefing), gleich gewichtet, nach {KOSTEN*100:.2f} % Kosten. „Vorsprung“ = Rendite minus "
       "Durchschnitt aller bewerteten Aktien desselben Markts. Überlappende Zeiträume: aufeinanderfolgende Tage sind "
       "nicht unabhängig, wenige Monate Historie sagen wenig.", ""]
if not zeilen:
    out.append("Noch keine Auswertung möglich: Die Rankings sind jünger als 20 Handelstage.")
else:
    df = pd.DataFrame(zeilen)
    df["vorsprung"] = df["rendite"] - df["markt_schnitt"]
    for h, g in df.groupby("horizont"):
        out += [f"## {h} Handelstage danach", "", "| Markt | Profil | Stichtage | Rendite | Vorsprung | Anteil Tage mit Vorsprung |",
                "|---|---|---|---|---|---|"]
        for (markt, profil), x in g.groupby(["markt", "profil"]):
            out.append(f"| {markt} | {profil} | {len(x)} | {x['rendite'].mean()*100:+.2f} % | "
                       f"{x['vorsprung'].mean()*100:+.2f} Pp | {(x['vorsprung'] > 0).mean()*100:.0f} % |")
        out.append("")
(DATA_DIR / "profilvergleich.md").write_text("\n".join(out), encoding="utf-8")
print("\n".join(out))
