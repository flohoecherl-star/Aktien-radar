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
from .config import DATA_DIR, load_settings
from .factors import DEFAULT_PROFILE, PILLAR_LABELS, PROFILES, profile_pillars
from .usage import DAILY_BUDGET_EUR, EUR_PER_USD

log = logging.getLogger("aktien_radar")
BRIEFING_DIR = DATA_DIR / "briefings"
TOP_N = 10
OTHER_TOP_N = 5  # Kurzliste der beiden anderen Profile
MAX_PER_SECTOR = 2  # Streuung: höchstens 2 Werte je Sektor in der Top-Liste (Offensiv: 3, siehe factors.PROFILES)
# Ab so vielen fehlenden Kennzahlen (von 8, bei Banken/Versicherern von 6) ist der Score zu sehr aus neutralen Ersatzwerten gebaut:
# Der Wert bleibt im Ranking, erscheint aber nicht in Top-Listen und bekommt keine News-Bewertung.
MAX_LUECKEN = 4


def diversified_top(df: pd.DataFrame, n: int = TOP_N, per_sector: int = MAX_PER_SECTOR,
                    rank_col: str = "rang") -> pd.DataFrame:
    """Beste n nach Rang, aber höchstens per_sector je Sektor. Das Ranking selbst bleibt unverändert."""
    picked, counts = [], {}
    if rank_col not in df or df[rank_col].isna().all():
        return df.iloc[0:0]
    for r in df.dropna(subset=[rank_col]).sort_values(rank_col).itertuples():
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


def profile_top(df: pd.DataFrame, profil: str, n: int = TOP_N) -> pd.DataFrame:
    """Top-Liste eines Profils mit dessen Sektordeckel."""
    prof = PROFILES[profil]
    return diversified_top(df, n, prof["je_sektor"], prof["rang"])


def other_profiles_section(reliable: pd.DataFrame, profil: str, names: dict, warn_set: set) -> list[str]:
    """Kurzliste der beiden anderen Profile, damit der Vergleich im Briefing sichtbar bleibt."""
    lines = ["## Die anderen Profile (Kurzliste)", ""]
    for other, prof in PROFILES.items():
        if other == profil or prof["score"] not in reliable:
            continue
        lines += [f"**{prof['label']}:** {prof['text']}", ""]
        for market, label in (("DE", "Deutschland"), ("US", "USA")):
            top = profile_top(reliable[reliable["market"] == market], other, OTHER_TOP_N)
            if top.empty:
                continue
            items = [f"{names.get((r.ticker, r.market), r.ticker)} ({_fmt(getattr(r, prof['score']))}"
                     + (", ⚠ News" if (r.ticker, r.market) in warn_set else "") + ")" for r in top.itertuples()]
            lines.append(f"- {label}: " + ", ".join(items))
        lines.append("")
    return lines


def cc_section(today: pd.DataFrame, names: dict, warn_set: set, profil: str = DEFAULT_PROFILE) -> list[str]:
    if "cc_score" not in today or today["cc_score"].isna().all():
        return []
    lines = ["## catCapital-ähnliches Profil (Nachbau, Gewichte angenommen)", "",
             "Eigener Nachbau aus der öffentlichen Beschreibung, nicht das Original. Skala 0–10 relativ zum ganzen Universum. "
             "Gesamt = Mittel aus Qualität, Wachstum, Momentum, 10 − Risiko, 10 − Bewertung (Gleichgewichtung angenommen). "
             "Risiko und Bewertung: hoch = schlecht. Bewusste Abweichung vom Original: ohne RSI.", ""]
    ok = today[(today["daten_luecken"] < MAX_LUECKEN) & today["cc_score"].notna()]
    if PROFILES.get(profil, {}).get("rang") not in ok:
        profil = "defensiv"
    for market, label in (("DE", "Deutschland"), ("US", "USA")):
        m = ok[ok["market"] == market].sort_values("cc_score", ascending=False).head(TOP_N)
        if m.empty:
            continue
        haupt = set(profile_top(ok[ok["market"] == market], profil)["ticker"])
        lines += [f"### {label}", "", "| Rang | Aktie | Gesamt | Qualität | Wachstum | Momentum | Risiko | Bewertung | Hinweis |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for r in m.itertuples():
            hint = "⚠ negative News" if (r.ticker, r.market) in warn_set else ""
            lines.append(f"| {int(r.cc_rang)} | {names.get((r.ticker, r.market), r.ticker)} ({r.ticker}) | {r.cc_score:.1f} | "
                         f"{r.cc_qualitaet:.1f} | {r.cc_wachstum:.1f} | {r.cc_momentum:.1f} | {r.cc_risiko:.1f} | "
                         f"{r.cc_bewertung:.1f} | {hint} |")
        both = [t for t in m["ticker"] if t in haupt]
        lines += ["", f"Auch in den Top {TOP_N} des Profils {PROFILES[profil]['label']}: {len(both)} von {len(m)}"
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
                   usage: pd.DataFrame | None = None, technik: pd.DataFrame | None = None,
                   profil: str = DEFAULT_PROFILE) -> str:
    if profil not in PROFILES:
        log.warning("Unbekanntes Profil %r, nehme %s", profil, DEFAULT_PROFILE)
        profil = DEFAULT_PROFILE
    prof = PROFILES[profil]
    if prof["score"] not in today or today[prof["score"]].isna().all():  # Ranking aus der Zeit vor den Profilen
        profil, prof = "defensiv", PROFILES["defensiv"]
    sc, cols = prof["score"], profile_pillars(profil)
    lines = [f"# Aktien-Radar · Datengrundlage {datum}", "",
             f"Persönliches Analysewerkzeug, keine Anlageberatung. Profil **{prof['label']}**: {prof['text']} "
             "Bewertung und Qualität im Vergleich zum Sektor, Momentum, Wachstum und Risiko zum ganzen Markt. "
             "Alle Säulen 0–100, hoch = gut.", ""]
    theme_map = (themes.sort_values("staerke", ascending=False).groupby(["ticker", "market"])["thema"]
                 .apply(lambda s: ", ".join(s.head(2))).to_dict()) if not themes.empty else {}
    warn_set = (set(zip(warnings["ticker"], warnings["market"])) if warnings is not None and not warnings.empty
                else set())
    reliable = today[today["daten_luecken"] < MAX_LUECKEN]

    for market, label in (("DE", "Deutschland"), ("US", "USA")):
        top = profile_top(reliable[reliable["market"] == market], profil)
        hidden = today[(today["market"] == market) & (today["daten_luecken"] >= MAX_LUECKEN)]
        if top.empty:
            continue
        head = " | ".join(PILLAR_LABELS[c] for c in cols)
        lines += [f"## Top {TOP_N} {label} · {prof['label']} (höchstens {prof['je_sektor']} je Sektor)", "",
                  f"| Rang | Aktie | Sektor | Score | {head} | 200-T-Linie | Lücken | Themen | Hinweis |",
                  "|" + "---|" * (8 + len(cols))]
        for r in top.itertuples():
            hints = []
            if (r.ticker, r.market) in warn_set:
                hints.append("⚠ negative News")
            trend = getattr(r, "trend_200", None)
            if trend is not None and not pd.isna(trend) and trend < 0:
                hints.append("unter 200-T-Linie")
            hint = ", ".join(hints)
            name = names.get((r.ticker, r.market), r.ticker)
            vals = " | ".join(_fmt(getattr(r, c, None)) for c in cols)
            lines.append(f"| {int(getattr(r, prof['rang']))} | {name} ({r.ticker}) | {r.sector or '–'} | "
                         f"{_fmt(getattr(r, sc))} | {vals} | {_fmt(trend, pct=True)} | "
                         f"{r.daten_luecken} | {theme_map.get((r.ticker, r.market), '')} | {hint} |")
        if prev is not None and not prev.empty and prof["rang"] in prev and prev[prof["rang"]].notna().any():
            prev_ok = prev[(prev["market"] == market) & (prev["daten_luecken"] < MAX_LUECKEN)]
            old_top = set(profile_top(prev_ok, profil)["ticker"])
            new = [t for t in top["ticker"] if t not in old_top]
            if new:
                lines += ["", f"Neu in den Top {TOP_N}: " + ", ".join(new)]
        if not hidden.empty:
            better = hidden[hidden[prof["rang"]] < top[prof["rang"]].max()]
            lines += ["", f"Ausgeblendet wegen Datenlücken (≥ {MAX_LUECKEN} Kennzahlen fehlen): {len(hidden)} Werte"
                      + (", darunter mit eigentlich besserem Rang: "
                         + ", ".join(better.sort_values(prof["rang"])["ticker"].head(8)) if not better.empty else "") + "."]
        lines.append("")

    lines += other_profiles_section(reliable, profil, names, warn_set)
    lines += technik_section(technik, names)
    lines += cc_section(today, names, warn_set, profil)

    if not themes.empty:
        lines += [f"## Beste Werte pro Thema (Themenstärke ≥ 6, Profil {prof['label']})", ""]
        merged = themes[themes["staerke"] >= 6].merge(reliable, on=["ticker", "market"])
        for thema, grp in merged.sort_values(prof["rang"]).groupby("thema", sort=True):
            best = ", ".join(f"{names.get((r.ticker, r.market), r.ticker)} ({_fmt(getattr(r, sc))})"
                             for r in grp.head(3).itertuples())
            lines.append(f"- **{thema}:** {best}")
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
    md = build_markdown(datum, today, prev, themes, warnings, names, usage, technik, load_settings().profil)
    BRIEFING_DIR.mkdir(parents=True, exist_ok=True)
    path = BRIEFING_DIR / f"briefing_{datum}.md"
    path.write_text(md, encoding="utf-8")
    print(path)
    return 0


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
