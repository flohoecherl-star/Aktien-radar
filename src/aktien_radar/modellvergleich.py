"""Einmaliger Modellvergleich für die News-Bewertung. Aufruf: python -m aktien_radar.modellvergleich [Anzahl]

Dieselben Meldungen werden von Haiku, Sonnet und Opus nach demselben Schema bewertet,
Opus zusätzlich ein zweites Mal. Der zweite Opus-Lauf zeigt, wie stark ein Modell
schon mit sich selbst schwankt: Abweichungen eines günstigeren Modells, die nicht größer
sind als diese Eigenschwankung, sind kein Qualitätsverlust.

Ergebnis: data/vergleich/modellvergleich_DATUM.md und .csv. Die Bewertungen fließen
nicht in die Datenbank ein.
"""

from __future__ import annotations

import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pandas as pd

from . import db
from .collect import setup_logging
from .config import DATA_DIR, load_settings
from .scoring import NewsScorer
from .sources import finnhub
from .universe import load_universe
from .usage import EUR_PER_USD, TRACKER

log = logging.getLogger("aktien_radar")
OUT_DIR = DATA_DIR / "vergleich"
REFERENCE = "claude-opus-5-5"
RUNS = [  # (Spaltenname, Modell)
    ("opus", "claude-opus-5-5"),
    ("opus2", "claude-opus-5-5"),
    ("sonnet", "claude-sonnet-5-5"),
    ("haiku", "claude-haiku-5-5"),
]
MAX_PER_TICKER = 4  # Vielfalt: nicht 100 Meldungen zu derselben Firma
WARN_MIN_RELEVANZ = 6  # wie im Briefing: negativ und Relevanz >= 6 ergibt einen Warnhinweis


def pick_sample(news: pd.DataFrame, n: int) -> pd.DataFrame:
    """Neueste Meldungen, höchstens MAX_PER_TICKER je Aktie."""
    news = news.sort_values("published_at", ascending=False)
    return news.groupby("ticker", sort=False).head(MAX_PER_TICKER).head(n).reset_index(drop=True)


def _ensure_news(n: int, settings) -> pd.DataFrame:
    with db.connect() as conn:
        news = pd.read_sql_query("SELECT uid, ticker, source, headline, summary, published_at FROM news", conn)
        if len(pick_sample(news, n)) >= n or not settings.finnhub_api_key:
            return news
        datum = db.latest_ranking_date(conn)
        tickers = [r["ticker"] for r in conn.execute(
            "SELECT ticker FROM rankings WHERE datum=? AND market='US' ORDER BY score DESC LIMIT 80", (datum,))]
    log.info("Zu wenige Meldungen in der Datenbank, hole weitere bei Finnhub für %d US-Werte", len(tickers))
    items = []
    for t in tickers:
        try:
            items += finnhub.fetch(t, settings.finnhub_api_key, 7)
        except Exception as e:
            log.error("Finnhub %s: %s", t, e)
        time.sleep(1.1)  # Gratis-Limit: 60 Abfragen pro Minute
    with db.connect() as conn:
        db.insert_news(conn, items)
        return pd.read_sql_query("SELECT uid, ticker, source, headline, summary, published_at FROM news", conn)


def compare(df: pd.DataFrame, a: str, b: str) -> dict:
    """Kennzahlen der Übereinstimmung zwischen zwei Spaltengruppen (nur Zeilen, die beide bewertet haben)."""
    m = df[df[f"{a}_richtung"].notna() & df[f"{b}_richtung"].notna()]
    if m.empty:
        return {"n": 0}
    warn_a = (m[f"{a}_richtung"] == "negativ") & (m[f"{a}_relevanz"] >= WARN_MIN_RELEVANZ)
    warn_b = (m[f"{b}_richtung"] == "negativ") & (m[f"{b}_relevanz"] >= WARN_MIN_RELEVANZ)
    diff = (m[f"{a}_relevanz"] - m[f"{b}_relevanz"]).abs()
    opposite = ((m[f"{a}_richtung"] == "positiv") & (m[f"{b}_richtung"] == "negativ")) | \
               ((m[f"{a}_richtung"] == "negativ") & (m[f"{b}_richtung"] == "positiv"))
    return {
        "n": len(m),
        "richtung_gleich": (m[f"{a}_richtung"] == m[f"{b}_richtung"]).mean(),
        "richtung_gegensaetzlich": opposite.mean(),
        "relevanz_mittl_abw": diff.mean(),
        "relevanz_max1": (diff <= 1).mean(),
        "warn_beide": int((warn_a & warn_b).sum()),
        "warn_nur_a": int((warn_a & ~warn_b).sum()),
        "warn_nur_b": int((~warn_a & warn_b).sum()),
    }


def build_report(df: pd.DataFrame, costs: dict[str, float], effort: str) -> str:
    n = len(df)
    lines = [f"# Modellvergleich News-Bewertung · {date.today().isoformat()}", "",
             f"{n} echte Meldungen, jedes Modell mit demselben Prompt und Schema, Effort „{effort}“. "
             f"Referenz ist Opus. „opus2“ ist ein zweiter Opus-Lauf und zeigt die Eigenschwankung.", "",
             "## Übereinstimmung mit Opus", "",
             "| Modell | bewertet | Richtung gleich | Richtung gegensätzlich | Relevanz Ø Abweichung | Relevanz ±1 | "
             "Warnhinweis beide | nur Opus | nur Modell | Kosten je 100 Meldungen |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for col, _ in RUNS[1:]:
        c = compare(df, "opus", col)
        if not c["n"]:
            lines.append(f"| {col} | 0 | – | – | – | – | – | – | – | – |")
            continue
        per100 = costs.get(col, 0) / max(df[f"{col}_richtung"].notna().sum(), 1) * 100 * EUR_PER_USD
        lines.append(f"| {col} | {c['n']} | {c['richtung_gleich']:.0%} | {c['richtung_gegensaetzlich']:.0%} | "
                     f"{c['relevanz_mittl_abw']:.1f} | {c['relevanz_max1']:.0%} | {c['warn_beide']} | "
                     f"{c['warn_nur_a']} | {c['warn_nur_b']} | ca. {per100:.2f} € |")
    opus_per100 = costs.get("opus", 0) / max(df["opus_richtung"].notna().sum(), 1) * 100 * EUR_PER_USD
    lines += ["", f"Opus selbst: ca. {opus_per100:.2f} € je 100 Meldungen.", "",
              "## Abweichende Warnhinweise", "",
              "Meldungen, bei denen Opus und ein anderes Modell beim Warnhinweis (negativ, Relevanz ≥ 6) uneins sind.", ""]
    shown = 0
    for r in df.itertuples():
        flags = {col: (getattr(r, f"{col}_richtung") == "negativ" and (getattr(r, f"{col}_relevanz") or 0) >= WARN_MIN_RELEVANZ)
                 for col, _ in RUNS}
        if len(set(flags.values())) > 1 and shown < 15:
            shown += 1
            lines.append(f"**{r.ticker}: {r.headline}**")
            for col, _ in RUNS:
                lines.append(f"- {col}: {getattr(r, f'{col}_richtung')}, Relevanz {getattr(r, f'{col}_relevanz')}. "
                             f"{getattr(r, f'{col}_begruendung')}")
            lines.append("")
    if not shown:
        lines.append("Keine.")
    return "\n".join(lines)


WARN_PATH = DATA_DIR.parent / "config" / "warnfaelle.csv"
WARN_RUNS = [r for r in RUNS if r[0] != "opus2"]


def warn_report(df: pd.DataFrame, costs: dict[str, float], escalate_min: int = 4) -> str:
    """Trefferquote bei bekannten Warnfällen (erwartet=warn) und Fehlalarme bei Kontrollfällen (erwartet=kein).
    Zusätzlich die zweistufige Variante: Haiku bewertet vor, Opus bewertet Auffälliges nach."""
    is_warn = df["erwartet"] == "warn"

    def flags(col):
        return (df[f"{col}_richtung"] == "negativ") & (df[f"{col}_relevanz"] >= WARN_MIN_RELEVANZ)

    esc = (df["haiku_relevanz"] >= escalate_min) | (df["haiku_richtung"] == "negativ") | df["haiku_richtung"].isna()
    df = df.copy()
    df["zweistufig_richtung"] = df["opus_richtung"].where(esc, df["haiku_richtung"])
    df["zweistufig_relevanz"] = df["opus_relevanz"].where(esc, df["haiku_relevanz"])
    lines = [f"# Modelltest mit bekannten Warnfällen · {date.today().isoformat()}", "",
             f"{int(is_warn.sum())} echte Warnfälle (Gewinnwarnungen, Prognosesenkungen, Skandale) und "
             f"{int((~is_warn).sum())} Kontrollfälle (Routine, kleine Kursbewegung, positive Meldungen). "
             "Die Meldungstexte sind aus bekannten Ereignissen nachformuliert, nicht wörtlich.", "",
             "| Modell | erkannte Warnfälle | Fehlalarme | Ø Relevanz Warnfälle |", "|---|---|---|---|"]
    for col in [c for c, _ in WARN_RUNS] + ["zweistufig"]:
        f = flags(col)
        lines.append(f"| {col} | {int((f & is_warn).sum())} von {int(is_warn.sum())} | "
                     f"{int((f & ~is_warn).sum())} von {int((~is_warn).sum())} | "
                     f"{df.loc[is_warn, f'{col}_relevanz'].mean():.1f} |")
    lines += ["", f"Zweistufig: {int(esc.sum())} von {len(df)} Meldungen an Opus weitergereicht.", "",
              "## Verpasste Warnfälle und Fehlalarme", ""]
    for r in df.itertuples():
        wrong = [c for c in [c for c, _ in WARN_RUNS] + ["zweistufig"]
                 if bool((getattr(r, f"{c}_richtung") == "negativ") and (getattr(r, f"{c}_relevanz") or 0) >= WARN_MIN_RELEVANZ)
                 != (r.erwartet == "warn")]
        if wrong:
            lines.append(f"- **{r.ticker}: {r.headline}** (erwartet: {r.erwartet}); falsch bei: {', '.join(wrong)}. "
                         + "; ".join(f"{c} {getattr(r, f'{c}_richtung')}/{getattr(r, f'{c}_relevanz')}"
                                     for c, _ in WARN_RUNS))
    total = sum(costs.values())
    lines += ["", f"Kosten dieses Tests: ca. {total * EUR_PER_USD:.2f} € (Listenpreise, Schätzung)."]
    return "\n".join(lines)


def run_warnfaelle() -> int:
    settings = load_settings()
    if not settings.anthropic_api_key:
        log.error("Kein Claude-Key gesetzt (AKTIENRADAR_CLAUDE_KEY)")
        return 1
    df = pd.read_csv(WARN_PATH)
    for col, model in WARN_RUNS:
        scorer = NewsScorer(model, settings.scoring_effort, api_key=settings.anthropic_api_key)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda r, s=scorer: s.score(r.ticker, r.name, r.headline, r.summary, r.source),
                                    df.itertuples()))
        df[f"{col}_richtung"] = [r.richtung.value if r else None for r in results]
        df[f"{col}_relevanz"] = [r.relevanz if r else None for r in results]
        df[f"{col}_begruendung"] = [r.begruendung if r else None for r in results]
    costs = {row["model"]: row["est_usd"] for row in TRACKER.rows()}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stem = OUT_DIR / f"warnfaelle_{date.today().isoformat()}"
    df.to_csv(f"{stem}.csv", index=False)
    stem.with_suffix(".md").write_text(warn_report(df, costs), encoding="utf-8")
    print(stem.with_suffix(".md"))
    return 0


def run(n: int = 100) -> int:
    settings = load_settings()
    if not settings.anthropic_api_key:
        log.error("Kein Claude-Key gesetzt (AKTIENRADAR_CLAUDE_KEY)")
        return 1
    sample = pick_sample(_ensure_news(n, settings), n)
    if sample.empty:
        log.error("Keine Meldungen vorhanden")
        return 1
    names = {u["ticker"]: u["name"] for u in load_universe()}
    log.info("Vergleiche %d Meldungen mit %d Läufen", len(sample), len(RUNS))

    for col, model in RUNS:
        scorer = NewsScorer(model, settings.scoring_effort, api_key=settings.anthropic_api_key)

        def one(row, scorer=scorer):
            return scorer.score(row.ticker, names.get(row.ticker, row.ticker), row.headline, row.summary or "", row.source)

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(one, sample.itertuples()))
        sample[f"{col}_richtung"] = [r.richtung.value if r else None for r in results]
        sample[f"{col}_relevanz"] = [r.relevanz if r else None for r in results]
        sample[f"{col}_begruendung"] = [r.begruendung if r else None for r in results]
        log.info("%s fertig: %d von %d bewertet", col, sum(r is not None for r in results), len(results))

    # Kosten je Lauf: der globale Zähler sammelt je Modell, Opus läuft zweimal und wird halbiert
    costs = {}
    for row in TRACKER.rows():
        if row["task"] != "news":
            continue
        cols = [c for c, m in RUNS if m == row["model"]]
        for c in cols:
            costs[c] = row["est_usd"] / len(cols)
    total = sum(costs.values())
    log.info("Kosten des Vergleichs: ca. %.2f € (Schätzung)", total * EUR_PER_USD)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stem = OUT_DIR / f"modellvergleich_{date.today().isoformat()}"
    sample.to_csv(f"{stem}.csv", index=False)
    md = build_report(sample, costs, settings.scoring_effort)
    md += f"\nKosten dieses Vergleichs insgesamt: ca. {total * EUR_PER_USD:.2f} € (Listenpreise, Schätzung).\n"
    (stem.with_suffix(".md")).write_text(md, encoding="utf-8")
    print(stem.with_suffix(".md"))
    return 0


if __name__ == "__main__":
    setup_logging()
    if "--warnfaelle" in sys.argv:
        sys.exit(run_warnfaelle())
    sys.exit(run(int(sys.argv[1]) if len(sys.argv) > 1 else 100))
