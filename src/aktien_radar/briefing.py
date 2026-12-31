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
from .config import DATA_DIR, MARKETS, load_settings
from .factors import DEFAULT_PROFILE, PILLAR_LABELS, PROFILES, profile_pillars
from .usage import DAILY_BUDGET_EUR, EUR_PER_USD, VERSCHOBEN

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
    weg = usage[usage["task"].str.startswith(VERSCHOBEN)]
    usage = usage[~usage["task"].str.startswith(VERSCHOBEN)]
    if usage.empty:
        return []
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
    total = eur(per_run.get(last, 0.0))
    avg7 = eur(per_run.tail(7).mean())
    status = "im Rahmen" if total <= DAILY_BUDGET_EUR else "ÜBER dem Tagesbudget"
    lines += ["", f"Dieser Lauf: ca. {_eur(total)} € ({status}, Ziel ca. {_eur(DAILY_BUDGET_EUR)} € pro Tag). "
                  f"Schnitt der letzten {min(7, len(per_run))} Läufe: ca. {_eur(avg7)} €. Monat bisher: ca. {_eur(eur(month))} €.",
              f"Listenpreise, Kurs {_eur(EUR_PER_USD)} € je $ angenommen. Maßgeblich ist die Abrechnung in der Claude Console."]
    weg = weg[weg["lauf"] == last]
    if not weg.empty:
        teile = [f"{VERSCHOBEN_TEXT.get(r.task[len(VERSCHOBEN):], r.task[len(VERSCHOBEN):])} {r.calls}" for r in weg.itertuples()]
        lines.append(f"Budgetgrenze erreicht, auf den nächsten Lauf verschoben: {', '.join(teile)}.")
    lines.append("")
    return lines


VERSCHOBEN_TEXT = {"themen": "Themen-Zuordnungen", "dossier": "Dossiers", "news": "News-Bewertungen (Aufrufe)"}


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
        for market, label in MARKETS.items():
            top = profile_top(reliable[reliable["market"] == market], other, OTHER_TOP_N)
            if top.empty:
                continue
            items = [f"{names.get((r.ticker, r.market), r.ticker)} ({_fmt(getattr(r, prof['score']))}"
                     + (", ⚠ News" if (r.ticker, r.market) in warn_set else "") + ")" for r in top.itertuples()]
            lines.append(f"- {label}: " + ", ".join(items))
        lines.append("")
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


BELEG_KURZ = {"Kennzahl": "Kennzahl", "News": "News", "KI-Wissen": "KI-Wissen, ungeprüft"}


def _punkt(p: dict) -> str:
    nr = ", ".join(str(i) for i in p.get("news_nr") or [])
    return f"- {p['text']} ({BELEG_KURZ.get(p['beleg'], p['beleg'])}{' ' + nr if nr else ''})"


def dossier_section(reliable: pd.DataFrame, profil: str, names: dict, dossiers: dict | None) -> list[str]:
    """Pro und Contra der Spitzenwerte in der Reihenfolge der Top-Listen."""
    if not dossiers:
        return []
    lines = ["## Pro und Contra der Spitzenwerte (KI-Dossier)", "",
             "Erklärt den Rang, ändert ihn nicht. Belege: Kennzahl = aus den Daten, News = Nummer der Meldung, "
             "KI-Wissen = Modellwissen, ungeprüft und eventuell veraltet. Keine Anlageberatung.", ""]
    for market, label in MARKETS.items():
        top = profile_top(reliable[reliable["market"] == market], profil)
        for r in top.itertuples():
            k = (r.ticker, r.market)
            if k not in dossiers:
                continue
            d, news = dossiers[k]["dossier"], dossiers[k]["news"]
            lines += [f"### {names.get(k, r.ticker)} ({r.ticker}, {label}) · Stand {dossiers[k]['erstellt']}", "",
                      d["kurzfassung"], ""]
            if d.get("alt"):
                lines += [f"Vorsicht: {d['alt']} zitierte Meldung(en) sind vermutlich alte Artikel mit neuem Datum. Dieser Text wird neu geschrieben.", ""]
            if d.get("kennzahlen"):
                lines += ["| Kennzahl | Wert | Einordnung |", "|---|---|---|",
                          *[f"| {kz['name']} | {kz['wert']} | {kz['einordnung']} |" for kz in d["kennzahlen"]], ""]
            for teil, titel in (("chance", "Chance"), ("risiko", "Risiko")):
                if d.get(teil):
                    x = d[teil]
                    lines += [f"**{titel}: {x['schlagwort']}** {_punkt(x)[2:]}", ""]
            lines += ["**Was sie besonders macht:**", *map(_punkt, d["besonderheit"]),
                      "", "**Dafür:**", *map(_punkt, d["dafuer"]), "", "**Dagegen:**", *map(_punkt, d["dagegen"]),
                      "", f"**Warum der Markt sie günstig bewertet:** {d['warum_guenstig']}", "",
                      "**Die positive Lesart wäre widerlegt, wenn:**", *[f"- {t}" for t in d["these_falsch_wenn"]],
                      "", f"*Datenlage:* {d['datenlage']}"]
            teile = [p for t in ("besonderheit", "dafuer", "dagegen") for p in d[t]] + [d[t] for t in ("chance", "risiko") if d.get(t)]
            genutzt = sorted({i for p in teile for i in p.get("news_nr") or []})
            if genutzt:
                lines += ["", "Meldungen: " + " · ".join(
                    f"{i}: [{news[i - 1]['h']}]({news[i - 1]['u']}) ({news[i - 1]['d']})" for i in genutzt if i <= len(news))]
            lines.append("")
    return lines


def _pct(v) -> str:
    return "–" if v is None or pd.isna(v) else f"{v:+.1f} %".replace(".", ",")


def neu_section(reliable: pd.DataFrame, profil: str, names: dict) -> list[str]:
    """Top 5 des Vergleichs-Scores je Markt: nur zum Mitlesen, die Listen oben und das Depot bleiben beim alten Score."""
    rang, alt = f"neu_rang_{profil}", PROFILES[profil]["rang"]
    if rang not in reliable or reliable[rang].isna().all():
        return []
    lines = ["## Vergleichs-Score „Neu“ (Test, entscheidet nichts)", "",
             "Zusätzlich Bruttogewinn/Bilanzsumme, Aktienausgabe und Schätzungs-Revisionen. Ob er besser ist, zeigt erst "
             "das Messlabor nach vielen Monaten. In Klammern der Rang im bisherigen Score.", ""]
    for market, label in MARKETS.items():
        m = reliable[reliable["market"] == market]
        if m.empty:
            continue
        top = diversified_top(m, 5, PROFILES[profil]["je_sektor"], rang)
        lines.append(f"- {label}: " + ", ".join(
            f"{names.get((r.ticker, r.market), r.ticker)} ({int(getattr(r, alt))})" for r in top.itertuples()))
    lines.append("")
    return lines


def datencheck_section(today: pd.DataFrame, top_keys: list, names: dict) -> list[str]:
    if "datenfehler" not in today:
        return []
    mit = today[today["datenfehler"].fillna("") != ""]
    if mit.empty:
        return []
    lines = ["## Datenprüfung", "", f"Bei {len(mit)} von {len(today)} Aktien wurden unplausible Yahoo-Werte gestrichen "
             "(sie zählen als Lücke)."]
    spitze = mit[[(t, m) in set(top_keys) for t, m in zip(mit["ticker"], mit["market"])]]
    lines += [f"- Spitzenwert {names.get((r.ticker, r.market), r.ticker)} ({r.ticker}): {r.datenfehler}"
              for r in spitze.head(8).itertuples()]
    lines.append("")
    return lines


def sektor_section(sek: pd.DataFrame | None) -> list[str]:
    """Stärkste und schwächste Sektoren je Markt über 90 Tage (gleichgewichtet, in Euro). Nur Kontext:
    das Branchen-Momentum steckt über das marktweite Momentum schon im Score."""
    if sek is None or sek.empty:
        return []
    from .sektoren import GESAMT, SEKTOR_DE

    d = sek[(sek["gewichtung"] == "eq") & (sek["waehrung"] == "eur")]
    lines = ["## Sektoren: 90 Tage, gleichgewichtet, in Euro (Kontext, nicht im Score)", ""]
    for market, label in MARKETS.items():
        m = d[d["market"] == market]
        if m.empty:
            continue
        ges = m[m["sektor"] == GESAMT]["chg_3m"]
        sek_m = m[m["sektor"] != GESAMT].dropna(subset=["chg_3m"]).sort_values("chg_3m", ascending=False)
        k = min(3, len(sek_m) // 2)  # bei wenigen Sektoren keine Überschneidung von stärkste/schwächste
        fmt = lambda g: ", ".join(f"{SEKTOR_DE.get(r.sektor, r.sektor)} {_pct(r.chg_3m)}" for r in g.itertuples())
        lines.append(f"- **{label}** (alle Aktien {_pct(ges.iloc[0] if len(ges) else None)}, Stand {m['stand'].iloc[0]}): "
                     f"stärkste {fmt(sek_m.head(k))}; schwächste {fmt(sek_m.tail(k).iloc[::-1])}")
    lines += ["", "Gleichgewichtet = Entwicklung der durchschnittlichen Aktie des Sektors im eigenen Universum. "
              "Kein Kaufsignal: Branchentrends über 3 Monate sind wissenschaftlich nicht robust belegt.", ""]
    return lines


def build_markdown(datum, today: pd.DataFrame, prev: pd.DataFrame | None, themes: pd.DataFrame,
                   warnings: pd.DataFrame, names: dict[tuple[str, str], str],
                   usage: pd.DataFrame | None = None, technik: pd.DataFrame | None = None,
                   profil: str = DEFAULT_PROFILE, dossiers: dict | None = None,
                   sektoren: pd.DataFrame | None = None, pruef: dict | None = None,
                   kongress_stand: dict | None = None, ki_zeilen: list[str] | None = None) -> str:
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
    if "kennzahlen_vom" in today and today["kennzahlen_vom"].notna().any():
        fehlt = int((today["kennzahlen_vom"] == "fehlt").sum())
        alt = int(today["kennzahlen_vom"].notna().sum()) - fehlt
        lines += [f"Kennzahlen: Yahoo hat nicht alle geliefert. {alt} Aktien mit Zahlen aus einem früheren Lauf, "
                  f"{fehlt} ohne Kennzahlen.", ""]
    theme_map = (themes.sort_values("staerke", ascending=False).groupby(["ticker", "market"])["thema"]
                 .apply(lambda s: ", ".join(s.head(2))).to_dict()) if not themes.empty else {}
    warn_set = (set(zip(warnings["ticker"], warnings["market"])) if warnings is not None and not warnings.empty
                else set())
    reliable = today[today["daten_luecken"] < MAX_LUECKEN]
    pruef = pruef or {}
    top_keys: list[tuple[str, str]] = []

    for market, label in MARKETS.items():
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
            top_keys.append((r.ticker, r.market))
            # Zusatzprüfungen (Quartals-Check, 8-K): nur die Warnhinweise, damit die Tabelle schmal bleibt
            hints += [kurz for _, kurz, ernst in _pruef_hinweise(pruef.get((r.ticker, r.market))) if ernst]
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

    lines += neu_section(reliable, profil, names)
    lines += datencheck_section(today, top_keys, names)
    lines += dossier_section(reliable, profil, names, dossiers)
    if pruef:
        from . import pruefungen, quartale
        alle_keys = top_keys + [k for k in pruef if k not in top_keys]
        lines += quartale.briefing_lines(alle_keys, {k: v["quartale"] for k, v in pruef.items() if "quartale" in v}, names)
        lines += pruefungen.briefing_lines([k for k in alle_keys if k[1] == "US"], pruef, names, kongress_stand)
    lines += other_profiles_section(reliable, profil, names, warn_set)
    lines += technik_section(technik, names)
    lines += sektor_section(sektoren)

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
    lines += _strategien(datum)
    lines += _depot(profil)
    lines += _messlabor()
    # Ohne bezahlte Schnittstelle steht statt der Kosten, was die Wochenaufgabe geschrieben hat
    lines += usage_section(usage) if ki_zeilen is None else ki_zeilen
    return "\n".join(lines)


def run() -> int:
    from .dossier import laden  # hier statt oben: dossier nutzt selbst Funktionen aus diesem Modul
    from .universe import load_universe

    names = {(u["ticker"], u["market"]): u["name"] for u in load_universe()}
    with db.connect() as conn:
        datum, today, prev, themes, warnings = load_frames(conn)
        usage = pd.read_sql_query("SELECT * FROM api_usage", conn)
        technik = pd.read_sql_query("SELECT * FROM technik WHERE datum=?", conn, params=(datum,)) if datum else None
        dossiers = laden(conn)
        pruef, kstand = _pruefungen(conn)
        sek = pd.read_sql_query("SELECT * FROM sektor_performance WHERE datum=(SELECT MAX(datum) FROM sektor_performance)",
                                conn)
    if datum is None:
        log.error("Noch kein Ranking vorhanden. Zuerst 'python -m aktien_radar.rank' ausführen")
        return 1
    settings = load_settings()
    ki_zeilen = None
    if settings.ki_modus != "api":
        from .ki import briefing_zeilen
        ki_zeilen = briefing_zeilen()
    md = build_markdown(datum, today, prev, themes, warnings, names, usage, technik, settings.profil, dossiers, sek,
                        pruef, kstand, ki_zeilen)
    BRIEFING_DIR.mkdir(parents=True, exist_ok=True)
    path = BRIEFING_DIR / f"briefing_{datum}.md"
    path.write_text(md, encoding="utf-8")
    print(path)
    return 0


def _pruef_hinweise(p: dict | None) -> list[tuple[str, str, bool]]:
    if not p:
        return []
    from .pruefungen import hinweise
    return hinweise(p)


def _pruefungen(conn) -> tuple[dict, dict | None]:
    """Gespeicherte Zusatzprüfungen und Stand der Kongress-Meldungen; Fehler kosten nur diesen Abschnitt."""
    try:
        from . import kongress, pruefungen
        st = kongress.stand(conn, date.today())
        return pruefungen.laden(conn), (st if st["ok"] or st["kein_text"] else None)
    except Exception as e:
        log.warning("Zusatzprüfungen nicht lesbar: %s", e)
        return {}, None


def _depot(profil: str) -> list[str]:
    """Abschnitt Top-5-Depot (depot.py), falls es schon eine Bewertung gibt."""
    from .depot import briefing_lines
    return briefing_lines(profil)


def _messlabor() -> list[str]:
    from .messlabor import briefing_lines
    return briefing_lines()


def _strategien(datum) -> list[str]:
    """Abschnitt der Strategie-Screens (strategien_lauf.py), falls der Lauf heute geklappt hat."""
    from .strategien_lauf import briefing_lines
    return briefing_lines(str(datum))


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
