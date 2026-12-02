import math

import numpy as np
import pandas as pd

from aktien_radar import db
from aktien_radar.briefing import build_markdown
from aktien_radar.factors import METRICS, fundamental_metrics, price_metrics, score


def test_price_metrics_uptrend():
    close = pd.Series(np.linspace(100, 200, 300))
    m = price_metrics(close)
    assert m["mom_12_1"] > 0.5
    assert math.isclose(m["near_52w_high"], 1.0)
    assert m["trend_200"] > 0


def test_price_metrics_too_short_is_nan():
    assert all(math.isnan(v) for v in price_metrics(pd.Series([1.0] * 50)).values())


def test_loss_maker_gets_gap_not_top_value():
    m = fundamental_metrics({"trailingPE": -5, "enterpriseValue": 100, "ebitda": 10, "marketCap": 0})
    assert math.isnan(m["earnings_yield"]) and math.isnan(m["fcf_yield"])
    assert m["ebitda_ev"] == 0.1


def make_universe(n=20):
    rng = np.random.default_rng(0)
    rows = []
    for i in range(n):
        market = "DE" if i % 2 else "US"
        row = {"ticker": f"T{i}", "name": f"Firma {i}", "market": market, "sector": "Tech"}
        row.update({m: rng.normal() for m in METRICS})
        rows.append(row)
    return pd.DataFrame(rows)


def test_score_ranges_and_ranks_per_market():
    out = score(make_universe())
    assert out["score"].between(0, 100).all()
    for _, g in out.groupby("market"):
        assert sorted(g["rang"]) == list(range(1, len(g) + 1))


def test_better_stock_ranks_higher():
    df = make_universe()
    for m, (_, higher) in METRICS.items():
        df.loc[0, m] = 1e6 if higher else -1e6  # T0 überall am besten
    out = score(df)
    assert out.loc[out["ticker"] == "T0", "rang"].item() == 1


def test_missing_data_is_neutral():
    df = make_universe()
    df.loc[0, list(METRICS)] = np.nan
    out = score(df)
    row = out[out["ticker"] == "T0"].iloc[0]
    assert row["score"] == 50.0 and row["daten_luecken"] == len(METRICS)


def test_ranking_saved_and_briefing_built(tmp_path):
    ranked = score(make_universe())
    with db.connect(tmp_path / "t.db") as conn:
        db.save_ranking(conn, "2026-12-01", ranked)
        db.save_ranking(conn, "2026-12-02", ranked)
        assert db.latest_ranking_date(conn) == "2026-12-02"
        today = pd.read_sql_query("SELECT * FROM rankings WHERE datum='2026-12-02'", conn)
    themes = pd.DataFrame([{"ticker": "T1", "market": "DE", "thema": "Raumfahrt", "staerke": 8}])
    warnings = pd.DataFrame([{"ticker": "T1", "market": "DE", "headline": "Gewinnwarnung", "url": "u", "published_at": "x",
                              "relevanz": 8, "begruendung": "Prognose gesenkt."}])
    md = build_markdown("2026-12-02", today, today, themes, warnings, {("T1", "DE"): "Firma 1"})
    assert "## Top 10 Deutschland" in md and "## Top 10 USA" in md and "200-T-Linie" in md
    assert "Raumfahrt" in md and "Gewinnwarnung" in md
    assert "Neu in den Top" not in md  # gleiche Rangliste wie am Vortag


def test_diversified_top_caps_sectors():
    from aktien_radar.briefing import diversified_top

    df = pd.DataFrame({"ticker": [f"T{i}" for i in range(6)], "rang": range(1, 7),
                       "sector": ["Fin", "Fin", "Fin", "Tech", "Util", "Fin"]})
    out = diversified_top(df, n=4, per_sector=2)
    assert list(out["ticker"]) == ["T0", "T1", "T3", "T4"]


def test_old_database_gets_trend_column(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE rankings (datum TEXT, ticker TEXT, market TEXT, sector TEXT, bewertung REAL, "
                "qualitaet REAL, momentum REAL, risiko REAL, score REAL, rang INTEGER, daten_luecken INTEGER, "
                "PRIMARY KEY (datum, ticker, market))")
    con.commit(); con.close()
    with db.connect(path) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(rankings)")}
    assert "trend_200" in cols


def test_news_market_separates_same_ticker(tmp_path):
    """MRK in den USA (Merck & Co) darf keinen Warnhinweis bei MRK in Deutschland (Merck KGaA) auslösen."""
    from datetime import datetime, timezone

    from aktien_radar.models import NewsItem

    today = pd.DataFrame({"ticker": ["MRK", "MRK"], "market": ["DE", "US"], "sector": ["Health", "Health"],
                          "rang": [1, 1], "score": [90, 90], "bewertung": 1, "qualitaet": 1, "momentum": 1,
                          "risiko": 1, "daten_luecken": 0, "trend_200": 0.1})
    warnings = pd.DataFrame([{"ticker": "MRK", "market": "US", "headline": "FDA lehnt ab", "url": "u",
                              "published_at": "x", "relevanz": 8, "begruendung": "b"}])
    md = build_markdown("2026-12-02", today, None, pd.DataFrame(), warnings,
                        {("MRK", "DE"): "Merck KGaA", ("MRK", "US"): "Merck & Co"})
    de_part = md.split("## Top 10 USA")[0]
    us_part = md.split("## Top 10 USA")[1].split("##")[0]
    assert "negative News" not in de_part and "negative News" in us_part
    assert "Merck & Co (MRK, US)" in md

    with db.connect(tmp_path / "n.db") as conn:  # Altbestand ohne Markt wird Finnhub = US zugeordnet
        conn.execute("INSERT INTO news(uid,ticker,source,headline,published_at) VALUES ('finnhub:1','MRK','F','h','2026')")
    with db.connect(tmp_path / "n.db") as conn:
        assert conn.execute("SELECT market FROM news WHERE uid='finnhub:1'").fetchone()[0] == "US"
        db.insert_news(conn, [NewsItem(uid="rss:1", ticker="MRK", market="DE", source="EQS", headline="h",
                                       published_at=datetime.now(timezone.utc))])
        assert conn.execute("SELECT market FROM news WHERE uid='rss:1'").fetchone()[0] == "DE"


def test_gappy_values_hidden_from_top_lists():
    from aktien_radar.briefing import MAX_LUECKEN

    today = pd.DataFrame({"ticker": ["FI", "GOOD"], "market": ["US", "US"], "sector": ["Fin", "Tech"],
                          "rang": [1, 2], "score": [95, 80], "bewertung": 1, "qualitaet": 1, "momentum": 1,
                          "risiko": 1, "daten_luecken": [MAX_LUECKEN, 0], "trend_200": 0.1})
    md = build_markdown("2026-12-02", today, None, pd.DataFrame(), None, {})
    assert "(GOOD)" in md and "(FI)" not in md
    assert "Ausgeblendet wegen Datenlücken" in md and "besserem Rang: FI" in md


def test_collect_skips_finnhub_for_german_tickers(monkeypatch, tmp_path):
    from aktien_radar import collect
    from aktien_radar.config import Settings

    asked = []
    monkeypatch.setattr(collect, "load_settings", lambda: Settings(anthropic_api_key=None, finnhub_api_key="k"))
    monkeypatch.setattr(collect, "load_watchlist", lambda: [])
    monkeypatch.setattr(collect.finnhub, "fetch", lambda t, *a, **k: asked.append(t) or [])
    monkeypatch.setattr(collect.time, "sleep", lambda s: None)
    _orig = db.connect
    monkeypatch.setattr(collect.db, "connect", lambda: _orig(tmp_path / "c.db"))
    collect.run([("MRK", "Merck KGaA", "DE"), ("MRK", "Merck & Co", "US")])
    assert asked == ["MRK"]  # nur einmal, für den US-Wert


def test_retry_missing_info(monkeypatch):
    from aktien_radar import rank
    from aktien_radar.factors import fundamental_metrics

    rows = [{"ticker": "A", "market": "US", "sector": None, **fundamental_metrics({})},
            {"ticker": "B", "market": "US", "sector": "Tech", **fundamental_metrics({})}]
    monkeypatch.setattr(rank.time, "sleep", lambda s: None)
    calls = []
    monkeypatch.setattr(rank.yahoo, "fetch_info", lambda s: calls.append(s) or {"sector": "Health", "grossMargins": 0.5})
    rank.retry_missing_info(rows, {"A": {"ticker": "A", "market": "US"}, "B": {"ticker": "B", "market": "US"}})
    assert calls == ["A"] and rows[0]["sector"] == "Health"
