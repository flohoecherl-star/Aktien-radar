import math

import numpy as np
import pandas as pd
import pytest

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


def test_loss_maker_gets_negative_yield_not_neutral():
    m = fundamental_metrics({"trailingPE": -5, "trailingEps": -2, "currentPrice": 40, "enterpriseValue": 100,
                             "ebitda": 10, "marketCap": 0})
    assert m["earnings_yield"] == -0.05 and math.isnan(m["fcf_yield"])
    assert m["ebitda_ev"] == 0.1
    assert math.isnan(fundamental_metrics({"trailingPE": -5})["earnings_yield"])  # ohne Kurs: echte Lücke


def test_negative_equity_counts_as_highest_debt():
    m = fundamental_metrics({"bookValue": -3.5, "currentPrice": 50})
    assert m["debt_to_equity"] >= 1e6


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
    from aktien_radar.factors import FIN_ONLY

    assert row["score"] == 50.0 and row["daten_luecken"] == len(METRICS) - len(FIN_ONLY)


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
    gnews = []
    monkeypatch.setattr(collect.googlenews, "fetch", lambda t, n, *a, **k: gnews.append(n) or [])
    _orig = db.connect
    monkeypatch.setattr(collect.db, "connect", lambda: _orig(tmp_path / "c.db"))
    collect.run([("MRK", "Merck KGaA", "DE"), ("MRK", "Merck & Co", "US"), ("SHEL.L", "Shell", "EU")])
    assert asked == ["MRK"]  # nur einmal, für den US-Wert
    assert gnews == ["Merck KGaA", "Shell"]  # deutsche und europäische Werte über Google News


def test_currency_mix_london_dollar_reporter():
    """Shell: Kurs in Pence, Börsenwert in Pfund, EBITDA/Cashflow/Schulden in Dollar,
    Gewinn und Buchwert je Aktie schon in Pfund (Yahoo-Werte vom 3.12.2026, gerundet)."""
    from aktien_radar.factors import fundamental_metrics

    info = {"currency": "GBp", "financialCurrency": "USD", "currentPrice": 3780.5, "marketCap": 212.7e9,
            "enterpriseValue": 259.2e9, "ebitda": 67.56e9, "freeCashflow": 29.05e9, "totalDebt": 70e9,
            "totalCash": 30e9, "trailingPE": 8.79, "trailingEps": 4.3, "bookValue": 25.86}
    m = fundamental_metrics(info, fx=0.75)  # 1 $ = 0,75 £
    assert m["book_yield"] == pytest.approx(25.86 / 37.805, rel=1e-3)  # nicht 100-fach zu klein
    assert m["earnings_yield"] == pytest.approx(1 / 8.79, rel=1e-3)
    assert m["fcf_yield"] == pytest.approx(29.05e9 * 0.75 / 212.7e9, rel=1e-3)
    ev = 212.7e9 + (70e9 - 30e9) * 0.75
    assert m["ebitda_ev"] == pytest.approx(67.56e9 * 0.75 / ev, rel=1e-3)
    # Wechselkurs fehlt: Dollar-Größen nicht mit Pfund mischen, lieber Lücke
    gap = fundamental_metrics(info, fx=None)
    assert math.isnan(gap["fcf_yield"]) and math.isnan(gap["ebitda_ev"])
    assert gap["book_yield"] == pytest.approx(m["book_yield"])
    # Verlust in London: Gewinnrendite im richtigen Maßstab
    loss = fundamental_metrics({**info, "trailingPE": None, "trailingEps": -0.5}, fx=0.75)
    assert loss["earnings_yield"] == pytest.approx(-0.5 / 37.805, rel=1e-3)


def test_news_auswahl_covers_all_markets():
    from aktien_radar.daily import news_auswahl

    rows = []
    for market in ("DE", "EU", "US"):
        for i in range(10):
            rows.append({"ticker": f"{market}{i}", "market": market, "rang": i + 1, "rang_ausgewogen": i + 1,
                         "rang_offensiv": 10 - i})
    picked = news_auswahl(pd.DataFrame(rows), n=45)
    assert {m for _, m in picked} == {"DE", "EU", "US"}
    assert len(picked) <= 45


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


def test_chance_score_profile():
    import numpy as np

    from aktien_radar.factors import CHANCE_MIN_DATA, chance_score

    n = 10
    df = pd.DataFrame({
        "ticker": [f"C{i}" for i in range(n)], "market": "US",
        "revenue_growth": np.linspace(-0.1, 0.8, n), "earnings_growth": np.linspace(-0.2, 1.0, n),
        "eps_forward_growth": np.linspace(0, 0.5, n), "mom_12_1": np.linspace(-0.3, 1.2, n),
        "near_52w_high": np.linspace(0.5, 1.0, n), "rd_intensity": np.linspace(0, 0.3, n),
        "debt_to_equity": [10] * 9 + [400], "volatility": np.linspace(0.15, 0.9, n),
    })
    df.loc[0, ["revenue_growth", "earnings_growth", "eps_forward_growth"]] = np.nan  # zu wenig Daten
    out = chance_score(df).set_index("ticker")
    assert out.loc["C9", "chance_rang"] == 1 and out.loc["C9", "chance"] > 90
    assert pd.isna(out.loc["C0", "chance"]) and out.loc["C0", "chance_daten"] < CHANCE_MIN_DATA
    assert "hohe Schulden" in out.loc["C9", "risiko_marken"] and "hohe Schwankung" in out.loc["C9", "risiko_marken"]
    assert out.loc["C3", "risiko_marken"] == ""


def test_briefing_uses_chosen_profile_and_lists_the_others():
    today = pd.DataFrame({"ticker": ["SAFE", "MOON"], "market": ["US", "US"], "sector": ["Util", "Tech"],
                          "rang": [1, 2], "score": [85, 40], "rang_ausgewogen": [1, 2], "score_ausgewogen": [70, 60],
                          "rang_offensiv": [2, 1], "score_offensiv": [30, 90], "bewertung": 1, "qualitaet": 1,
                          "momentum": 1, "risiko": 1, "o_wachstum": [10, 95], "daten_luecken": 0,
                          "trend_200": [0.05, -0.1]})
    names = {("MOON", "US"): "Moon Corp", ("SAFE", "US"): "Safe Inc"}
    md = build_markdown("2026-12-02", today, None, pd.DataFrame(), None, names, profil="offensiv")
    main = md.split("## Top 10 USA · Offensiv")[1].split("##")[0]
    assert main.index("Moon Corp") < main.index("Safe Inc") and "Wachst." in main
    assert "## Die anderen Profile" in md and "**Defensiv:**" in md and "**Ausgewogen:**" in md
    md_def = build_markdown("2026-12-02", today, None, pd.DataFrame(), None, names, profil="defensiv")
    main = md_def.split("## Top 10 USA · Defensiv")[1].split("##")[0]
    assert main.index("Safe Inc") < main.index("Moon Corp")


def test_old_ranking_without_profiles_falls_back_to_defensiv():
    today = pd.DataFrame({"ticker": ["A"], "market": ["DE"], "sector": ["X"], "rang": [1], "score": [80],
                          "bewertung": 1, "qualitaet": 1, "momentum": 1, "risiko": 1, "daten_luecken": 0,
                          "trend_200": [0.1]})
    md = build_markdown("2026-12-02", today, None, pd.DataFrame(), None, {}, profil="ausgewogen")
    assert "## Top 10 Deutschland · Defensiv" in md


def _universe(n=40, seed=1):
    rng = np.random.default_rng(seed)
    df = pd.DataFrame({"ticker": [f"S{i}" for i in range(n)], "name": "x", "market": "US",
                       "sector": ["A", "B"] * (n // 2)})
    for m in METRICS:
        df[m] = rng.normal(size=n)
    for m in ("revenue_growth", "earnings_growth", "eps_forward_growth"):
        df[m] = rng.normal(size=n)
    df["volatility"] = rng.uniform(0.15, 0.8, n)
    return df


def test_pillars_have_equal_spread():
    """Risiko (eine Kennzahl) darf den Score nicht stärker bestimmen als Säulen mit drei Kennzahlen."""
    out = score(_universe(200))
    sd = out[["bewertung", "qualitaet", "momentum", "risiko"]].std()
    assert sd.max() / sd.min() < 1.1


def test_momentum_is_ranked_across_the_market_not_in_small_sectors():
    df = _universe(40)
    df["sector"] = ["Klein"] * 20 + ["Gross"] * 20
    df.loc[:19, "mom_12_1"] = np.linspace(-0.5, -0.1, 20)  # ganzer Sektor fällt
    df.loc[20:, "mom_12_1"] = np.linspace(0.1, 0.6, 20)
    out = score(df).set_index("ticker")
    assert out.loc["S19", "momentum"] < 55  # bester eines fallenden Sektors ist nicht automatisch Spitze
    assert out.loc["S19", "ax_defensiv"] == "" or "schwacher Trend" in out.loc["S0", "ax_defensiv"]


def test_financials_use_own_metrics():
    df = _universe(40)
    df["industry"] = ["Banks - Regional"] * 20 + ["Software"] * 20
    out = score(df).set_index("ticker")
    assert pd.isna(out.loc["S0", "gross_margin"]) and pd.isna(out.loc["S0", "ebitda_ev"])
    assert not pd.isna(out.loc["S0", "book_yield"]) and pd.isna(out.loc["S25", "book_yield"])
    assert out.loc["S0", "daten_luecken"] == 0


def test_profiles_differ_and_offensiv_excludes_most_volatile():
    df = _universe(100)
    df["mom_12_1"] = 0.2
    wild = df.index[0]
    df.loc[wild, ["volatility", "revenue_growth", "earnings_growth", "eps_forward_growth"]] = [2.0, 9, 9, 9]
    calm = df.index[1]
    df.loc[calm, ["volatility", "revenue_growth", "earnings_growth", "eps_forward_growth"]] = [0.05, -9, -9, -9]
    out = score(df).set_index("ticker")
    assert "sehr hohe Schwankung" in out.loc["S0", "ax_offensiv"]
    excluded = (out["ax_offensiv"] != "").sum()
    assert out.loc["S0", "rang_offensiv"] > 100 - excluded  # trotz Spitzenwachstum hinter allen anderen
    assert out.loc["S1", "rang"] < out.loc["S1", "rang_offensiv"]  # ruhig, ohne Wachstum: defensiv besser
    for col in ("rang", "rang_ausgewogen", "rang_offensiv"):
        assert sorted(out[col]) == list(range(1, 101))


def test_price_unit_jumps_pence_pound():
    from aktien_radar.factors import fix_unit_jumps

    base = pd.Series(np.linspace(100, 120, 300))
    glitch = base.copy()
    glitch.iloc[100:110] = glitch.iloc[100:110] / 100  # zehn Tage in Pfund statt Pence
    fixed = fix_unit_jumps(glitch)
    assert np.allclose(fixed, base)
    assert price_metrics(glitch)["volatility"] == pytest.approx(price_metrics(base)["volatility"], rel=1e-6)
    assert fix_unit_jumps(base).equals(base)
