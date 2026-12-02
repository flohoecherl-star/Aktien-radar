"""Erstellt die Datengrundlage für das Morgenbriefing als Markdown. Aufruf: python -m aktien_radar.briefing

Regeln aus der Recherche:
- Die Rangliste kommt nur aus dem Faktor-Score. News heben eine Aktie nie nach oben,
  sie erscheinen nur als Warnhinweis.
- Die Charttechnik liefert Risikomarken (200-Tage-Linie), keine Kursprognosen.
"""

from __future__ import annotations

import logging
import sys
from datetime import date

import pandas as pd

from . import db
from .collect import setup_logging
from .config import DATA_DIR

log = logging.getLogger("aktien_radar")
BRIEFING_DIR = DATA_DIR / "briefings"
TOP_N = 10
MAX_PER_SECTOR = 2  # Streuung: höchstens 2 Werte je Sektor in der Top-Liste


def diversified_top(df: pd.DataFrame, n: int = TOP_N, per_sector: int = MAX_PER_SECTOR) -> pd.DataFrame:
    """Beste n nach Rang, aber höchstens per_sector je Sektor. Das Ranking selbst bleibt unverändert."""
    picked, counts = [], {}
    for r in df.sort_values("rang").itertuples():
        sector = r.sector or "Unbekannt"
        if counts.get(sector, 0) < per_sector:
            picked.append(r.Index)
            counts[sector] = counts.get(sector, 0) + 1
        if len(picked) == n:
            break
    return df.loc[picked]


def _fmt(v, pct=False):
    if v is None or pd.isna(v):
        return "–"
    return f"{v * 100:+.0f} %" if pct else f"{v:.0f}"


def load_frames(conn):
    datum = db.latest_ranking_date(conn)
    if not datum:
        return None, None, None, None, None
    today = pd.read_sql_query("SELECT * FROM rankings WHERE datum=?", conn, params=(datum,))
    prev_date = conn.execute("SELECT MAX(datum) AS d FROM rankings WHERE datum < ?", (datum,)).fetchone()["d"]
    prev = pd.read_sql_query("SELECT * FROM rankings WHERE datum=?", conn, params=(prev_date,)) if prev_date else None
    themes = pd.read_sql_query("SELECT ticker, market, thema, staerke FROM company_themes", conn)
    warnings = pd.read_sql_query(
        """SELECT n.ticker, n.headline, n.url, n.published_at, s.relevanz, s.begruendung
           FROM news n JOIN news_scores s USING (uid)
           WHERE s.richtung='negativ' AND s.relevanz >= 6 AND n.published_at >= datetime('now','-3 days')
           ORDER BY s.relevanz DESC""",
        conn,
    )
    return datum, today, prev, themes, warnings


def build_markdown(datum, today: pd.DataFrame, prev: pd.DataFrame | None, themes: pd.DataFrame,
                   warnings: pd.DataFrame, names: dict[tuple[str, str], str]) -> str:
    lines = [f"# Aktien-Radar · Datengrundlage {datum}", "",
             "Persönliches Analysewerkzeug, keine Anlageberatung. Score 0–100 aus Bewertung, Qualität, "
             "Momentum und niedrigem Risiko, jeweils im Vergleich zu Sektor und Markt.", ""]
    theme_map = (themes.sort_values("staerke", ascending=False).groupby(["ticker", "market"])["thema"]
                 .apply(lambda s: ", ".join(s.head(2))).to_dict()) if not themes.empty else {}
    warn_set = set(warnings["ticker"]) if warnings is not None and not warnings.empty else set()

    for market, label in (("DE", "Deutschland"), ("US", "USA")):
        top = diversified_top(today[today["market"] == market])
        if top.empty:
            continue
        lines += [f"## Top {TOP_N} {label} (höchstens {MAX_PER_SECTOR} je Sektor)", "",
                  "| Rang | Aktie | Sektor | Score | Bew. | Qual. | Mom. | Risiko | 200-T-Linie | Lücken | Themen | Hinweis |",
                  "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in top.itertuples():
            hints = []
            if r.ticker in warn_set:
                hints.append("⚠ negative News")
            trend = getattr(r, "trend_200", None)
            if trend is not None and not pd.isna(trend) and trend < 0:
                hints.append("unter 200-T-Linie")
            hint = ", ".join(hints)
            name = names.get((r.ticker, r.market), r.ticker)
            lines.append(f"| {r.rang} | {name} ({r.ticker}) | {r.sector or '–'} | {_fmt(r.score)} | {_fmt(r.bewertung)} | "
                         f"{_fmt(r.qualitaet)} | {_fmt(r.momentum)} | {_fmt(r.risiko)} | {_fmt(trend, pct=True)} | "
                         f"{r.daten_luecken} | {theme_map.get((r.ticker, r.market), '')} | {hint} |")
        if prev is not None and not prev.empty:
            old_top = set(diversified_top(prev[prev["market"] == market])["ticker"])
            new = [t for t in top["ticker"] if t not in old_top]
            if new:
                lines += ["", f"Neu in den Top {TOP_N}: " + ", ".join(new)]
        lines.append("")

    if not themes.empty:
        lines += ["## Beste Werte pro Thema (Themenstärke ≥ 6)", ""]
        merged = themes[themes["staerke"] >= 6].merge(today, on=["ticker", "market"])
        for thema, grp in merged.sort_values("score", ascending=False).groupby("thema", sort=True):
            best = ", ".join(f"{names.get((r.ticker, r.market), r.ticker)} ({_fmt(r.score)})" for r in grp.head(3).itertuples())
            lines.append(f"- **{thema}:** {best}")
        lines.append("")

    if warnings is not None and not warnings.empty:
        lines += ["## Warnhinweise aus Nachrichten (letzte 3 Tage)", ""]
        for w in warnings.head(15).itertuples():
            lines.append(f"- **{w.ticker}** (Relevanz {w.relevanz}): [{w.headline}]({w.url}). {w.begruendung}")
        lines.append("")
    return "\n".join(lines)


def run() -> int:
    from .universe import load_universe

    names = {(u["ticker"], u["market"]): u["name"] for u in load_universe()}
    with db.connect() as conn:
        datum, today, prev, themes, warnings = load_frames(conn)
    if datum is None:
        log.error("Noch kein Ranking vorhanden. Zuerst 'python -m aktien_radar.rank' ausführen")
        return 1
    md = build_markdown(datum, today, prev, themes, warnings, names)
    BRIEFING_DIR.mkdir(parents=True, exist_ok=True)
    path = BRIEFING_DIR / f"briefing_{datum}.md"
    path.write_text(md, encoding="utf-8")
    print(path)
    return 0


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
