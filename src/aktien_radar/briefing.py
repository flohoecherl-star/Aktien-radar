"""Erstellt die Datengrundlage für das Morgenbriefing als Markdown. Aufruf: python -m aktien_radar.briefing

Regeln aus der Recherche:
- Die Rangliste kommt nur aus dem Faktor-Score. News heben eine Aktie nie nach oben,
  sie erscheinen nur als Warnhinweis.
- Die Charttechnik liefert Risikomarken und eine regelbasierte Kaufzone, keine Kursprognosen.
"""

from __future__ import annotations

import logging
import sys
from datetime import date

import pandas as pd

from . import db
from .collect import setup_logging
from .config import DATA_DIR
from .usage import DAILY_BUDGET_EUR, EUR_PER_USD

log = logging.getLogger("aktien_radar")
BRIEFING_DIR = DATA_DIR / "briefings"
TOP_N = 10
MAX_PER_SECTOR = 2  # Streuung: höchstens 2 Werte je Sektor in der Top-Liste
# Ab so vielen fehlenden Kennzahlen (von 9) ist der Score zu sehr aus neutralen Ersatzwerten gebaut:
# Der Wert bleibt im Ranking, erscheint aber nicht in Top-Listen und bekommt keine News-Bewertung.
MAX_LUECKEN = 4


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
        """SELECT n.ticker, n.market, n.headline, n.url, n.published_at, s.relevanz, s.begruendung
           FROM news n JOIN news_scores s USING (uid)
           WHERE s.richtung='negativ' AND s.relevanz >= 6 AND COALESCE(n.market,'') != '' AND n.published_at >= datetime('now','-3 days')
           ORDER BY s.relevanz DESC""",
        conn,
    )
    return datum, today, prev, themes, warnings


def _tok(n) -> str:
    return f"{int(n):,}".replace(",", ".")


def _eur(v) -> str:
    return f"{v:.2f}".replace(".", ",")


def usage_section(usage: pd.DataFrame | None) -> list[str]:
    """Kostenblock: dieser Lauf, Schnitt der letzten 7 Läufe, Summe im laufenden Monat."""
    if usage is None or usage.empty:
        return []
    last = usage["lauf"].max()
    run = usage[(usage["lauf"] == last) & (usage["calls"] > 0)]
    per_run = usage.groupby("lauf")["est_usd"].sum().sort_index()
    month = per_run[per_run.index.str[:7] == last[:7]].sum()
    eur = lambda usd: usd * EUR_PER_USD  # noqa: E731
    lines = ["## KI-Kosten (Schätzung)", ""]
    if run.empty:
        lines.append("Dieser Lauf: keine KI-Aufrufe.")
    else:
        lines += ["| Aufgabe | Modell | Aufrufe | Input-Token | Output-Token | ca. € |", "|---|---|---|---|---|---|"]
        for r in run.itertuples():
            lines.append(f"| {r.task} | {r.model} | {r.calls} | {_tok(r.input_tokens)} | {_tok(r.output_tokens)} | {_eur(eur(r.est_usd))} |")
    total = eur(per_run.iloc[-1])
    avg7 = eur(per_run.tail(7).mean())
    status = "im Rahmen" if total <= DAILY_BUDGET_EUR else "ÜBER dem Tagesbudget"
    lines += ["", f"Dieser Lauf: ca. {_eur(total)} € ({status}, Ziel ca. {_eur(DAILY_BUDGET_EUR)} € pro Tag). "
                  f"Schnitt der letzten {min(7, len(per_run))} Läufe: ca. {_eur(avg7)} €. Monat bisher: ca. {_eur(eur(month))} €.",
              f"Listenpreise, Kurs {_eur(EUR_PER_USD)} € je $ angenommen. Maßgeblich ist die Abrechnung in der Claude Console.", ""]
    return lines


def chance_section(today: pd.DataFrame, names: dict, theme_map: dict, warn_set: set) -> list[str]:
    """Zweites Profil, bewusst getrennt vom Hauptscore."""
    if "chance" not in today or today["chance"].isna().all():
        return []
    lines = ["## Größte Chancen (eigenes Profil, höheres Risiko)", "",
             "Wachstum, Gewinnerwartung, Kurstrend und F&E-Quote, ohne Bewertung und ohne Risikoabzug. "
             "Historisch schneiden wachstumsstarke, stark schwankende und stark investierende Aktien im Schnitt "
             "schlechter ab als der Hauptscore. Diese Liste zeigt also Möglichkeiten, keine Favoriten. "
             "Schulden und Schwankung stehen als Warnmarke dabei.", ""]
    for market, label in (("DE", "Deutschland"), ("US", "USA")):
        sub = today[(today["market"] == market) & today["chance"].notna()].sort_values("chance", ascending=False)
        if sub.empty:
            continue
        lines += [f"### {label}", "",
                  "| Chance | Aktie | Wachst. | Erwart. | Trend | F&E | Hauptscore (Rang) | Themen | Warnmarken |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for r in sub.head(TOP_N).itertuples():
            marks = [m for m in (r.risiko_marken or "").split(", ") if m]
            if (r.ticker, r.market) in warn_set:
                marks.append("⚠ negative News")
            trend = getattr(r, "trend_200", None)
            if trend is not None and not pd.isna(trend) and trend < 0:
                marks.append("unter 200-T-Linie")
            lines.append(f"| {_fmt(r.chance)} | {names.get((r.ticker, r.market), r.ticker)} ({r.ticker}) | "
                         f"{_fmt(r.wachstum)} | {_fmt(r.erwartung)} | {_fmt(r.trend)} | {_fmt(r.innovation)} | "
                         f"{_fmt(r.score)} ({r.rang}) | {theme_map.get((r.ticker, r.market), '')} | {', '.join(marks)} |")
        lines.append("")
    return lines


def cc_section(today: pd.DataFrame, names: dict, warn_set: set) -> list[str]:
    if "cc_score" not in today or today["cc_score"].isna().all():
        return []
    lines = ["## catCapital-ähnliches Profil (Nachbau, Gewichte angenommen)", "",
             "Eigener Nachbau aus der öffentlichen Beschreibung, nicht das Original. Skala 0–10 relativ zum ganzen Universum. "
             "Gesamt = Mittel aus Qualität, Wachstum, Momentum, 10 − Risiko, 10 − Bewertung (Gleichgewichtung angenommen). "
             "Risiko und Bewertung: hoch = schlecht. Bewusste Abweichung vom Original: ohne RSI.", ""]
    ok = today[(today["daten_luecken"] < MAX_LUECKEN) & today["cc_score"].notna()]
    for market, label in (("DE", "Deutschland"), ("US", "USA")):
        m = ok[ok["market"] == market].sort_values("cc_score", ascending=False).head(TOP_N)
        if m.empty:
            continue
        haupt = set(diversified_top(ok[ok["market"] == market])["ticker"])
        lines += [f"### {label}", "", "| Rang | Aktie | Gesamt | Qualität | Wachstum | Momentum | Risiko | Bewertung | Hinweis |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for r in m.itertuples():
            hint = "⚠ negative News" if (r.ticker, r.market) in warn_set else ""
            lines.append(f"| {int(r.cc_rang)} | {names.get((r.ticker, r.market), r.ticker)} ({r.ticker}) | {r.cc_score:.1f} | "
                         f"{r.cc_qualitaet:.1f} | {r.cc_wachstum:.1f} | {r.cc_momentum:.1f} | {r.cc_risiko:.1f} | "
                         f"{r.cc_bewertung:.1f} | {hint} |")
        both = [t for t in m["ticker"] if t in haupt]
        lines += ["", f"Auch in den Top {TOP_N} des Hauptscores: {len(both)} von {len(m)}"
                  + (f" ({', '.join(both)})" if both else "") + ".", ""]
    return lines


def technik_section(technik: pd.DataFrame | None, names: dict) -> list[str]:
    if technik is None or technik.empty:
        return []
    lines = ["## Charttechnik der besten Werte (Regel, keine Prognose)", "",
             "Kaufzone nur im intakten Aufwärtstrend: 50-Tage-Linie minus 1 ATR bis plus 0,5 ATR. "
             "Unterstützungen und RSI sind kaum belegte Orientierungsmarken.", ""]
    for r in technik.sort_values(["market", "ticker"]).itertuples():
        lines.append(f"- **{names.get((r.ticker, r.market), r.ticker)} ({r.ticker}, {r.market}):** {r.kurztext}")
    zone = technik[technik["status"] == "in der Kaufzone"]
    lines += ["", f"In der Kaufzone: {len(zone)} von {len(technik)} Werten"
              + (" (" + ", ".join(zone["ticker"]) + ")" if not zone.empty else "") + ".", ""]
    return lines


def build_markdown(datum, today: pd.DataFrame, prev: pd.DataFrame | None, themes: pd.DataFrame,
                   warnings: pd.DataFrame, names: dict[tuple[str, str], str],
                   usage: pd.DataFrame | None = None, technik: pd.DataFrame | None = None) -> str:
    lines = [f"# Aktien-Radar · Datengrundlage {datum}", "",
             "Persönliches Analysewerkzeug, keine Anlageberatung. Score 0–100 aus Bewertung, Qualität, "
             "Momentum und niedrigem Risiko, jeweils im Vergleich zu Sektor und Markt.", ""]
    theme_map = (themes.sort_values("staerke", ascending=False).groupby(["ticker", "market"])["thema"]
                 .apply(lambda s: ", ".join(s.head(2))).to_dict()) if not themes.empty else {}
    warn_set = (set(zip(warnings["ticker"], warnings["market"])) if warnings is not None and not warnings.empty
                else set())
    reliable = today[today["daten_luecken"] < MAX_LUECKEN]

    for market, label in (("DE", "Deutschland"), ("US", "USA")):
        top = diversified_top(reliable[reliable["market"] == market])
        hidden = today[(today["market"] == market) & (today["daten_luecken"] >= MAX_LUECKEN)]
        if top.empty:
            continue
        lines += [f"## Top {TOP_N} {label} (höchstens {MAX_PER_SECTOR} je Sektor)", "",
                  "| Rang | Aktie | Sektor | Score | Bew. | Qual. | Mom. | Risiko | 200-T-Linie | Lücken | Themen | Hinweis |",
                  "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in top.itertuples():
            hints = []
            if (r.ticker, r.market) in warn_set:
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
            prev_ok = prev[(prev["market"] == market) & (prev["daten_luecken"] < MAX_LUECKEN)]
            old_top = set(diversified_top(prev_ok)["ticker"])
            new = [t for t in top["ticker"] if t not in old_top]
            if new:
                lines += ["", f"Neu in den Top {TOP_N}: " + ", ".join(new)]
        if not hidden.empty:
            better = hidden[hidden["rang"] < top["rang"].max()]
            lines += ["", f"Ausgeblendet wegen Datenlücken (≥ {MAX_LUECKEN} von 9 Kennzahlen fehlen): {len(hidden)} Werte"
                      + (", darunter mit eigentlich besserem Rang: " + ", ".join(better.sort_values("rang")["ticker"].head(8))
                         if not better.empty else "") + "."]
        lines.append("")

    lines += technik_section(technik, names)
    lines += chance_section(today, names, theme_map, warn_set)
    lines += cc_section(today, names, warn_set)

    if not themes.empty:
        lines += ["## Beste Werte pro Thema (Themenstärke ≥ 6)", ""]
        merged = themes[themes["staerke"] >= 6].merge(reliable, on=["ticker", "market"])
        for thema, grp in merged.sort_values("score", ascending=False).groupby("thema", sort=True):
            best = ", ".join(f"{names.get((r.ticker, r.market), r.ticker)} ({_fmt(r.score)})" for r in grp.head(3).itertuples())
            line = f"- **{thema}:** {best}"
            if "chance" in grp and grp["chance"].notna().any():
                top_c = grp.dropna(subset=["chance"]).sort_values("chance", ascending=False).head(2)
                line += " · Chance: " + ", ".join(
                    f"{names.get((r.ticker, r.market), r.ticker)} ({_fmt(r.chance)})" for r in top_c.itertuples())
            lines.append(line)
        lines.append("")

    if warnings is not None and not warnings.empty:
        lines += ["## Warnhinweise aus Nachrichten (letzte 3 Tage)", ""]
        for w in warnings.head(15).itertuples():
            lines.append(f"- **{names.get((w.ticker, w.market), w.ticker)} ({w.ticker}, {w.market})** (Relevanz {w.relevanz}): [{w.headline}]({w.url}). {w.begruendung}")
        lines.append("")
    lines += usage_section(usage)
    return "\n".join(lines)


def run() -> int:
    from .universe import load_universe

    names = {(u["ticker"], u["market"]): u["name"] for u in load_universe()}
    with db.connect() as conn:
        datum, today, prev, themes, warnings = load_frames(conn)
        usage = pd.read_sql_query("SELECT * FROM api_usage", conn)
        technik = pd.read_sql_query("SELECT * FROM technik WHERE datum=?", conn, params=(datum,)) if datum else None
    if datum is None:
        log.error("Noch kein Ranking vorhanden. Zuerst 'python -m aktien_radar.rank' ausführen")
        return 1
    md = build_markdown(datum, today, prev, themes, warnings, names, usage, technik)
    BRIEFING_DIR.mkdir(parents=True, exist_ok=True)
    path = BRIEFING_DIR / f"briefing_{datum}.md"
    path.write_text(md, encoding="utf-8")
    print(path)
    return 0


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
