"""Tests der Strategie-Screens aus Driftwerk und des ETF-Labors (ohne Netzwerk, mit erfundenen Kursen)."""

import json
from datetime import date

import numpy as np
import pandas as pd
import pytest

from aktien_radar import db, labor, statistik
from aktien_radar import strategien as S
from aktien_radar import strategien_lauf as L


def _walk(n, drift, vol=0.01, seed=0, start=100.0, index=None):
    rng = np.random.default_rng(seed)
    r = rng.normal(drift, vol, n)
    idx = index if index is not None else pd.bdate_range("2021-01-01", periods=n)
    return pd.Series(start * np.exp(np.cumsum(r)), index=idx)


def _ohlc(close: pd.Series, spread=0.005) -> pd.DataFrame:
    return pd.DataFrame({"Open": close.shift().fillna(close.iloc[0]), "High": close * (1 + spread),
                         "Low": close * (1 - spread), "Close": close, "Volume": 1e6})


# ------------------------------------------------------------------ Momentum-Rotation

def _market(n_stocks=40, n_days=400, regime_up=True):
    idx = pd.bdate_range("2024-01-01", periods=n_days)
    cols = {}
    for i in range(n_stocks):
        drift = (0.002 if i < 5 else 0.0003 if regime_up else -0.001) if regime_up else -0.0015
        cols[f"S{i:02d}"] = _walk(n_days, drift, 0.01, seed=i, index=idx)
    return pd.DataFrame(cols)


def test_momentum_picks_strongest_above_trend_and_respects_cap():
    c = _market()
    res = S.momentum_rotation(c)
    picks = [p["symbol"] for p in res["picks"]]
    assert res["regime"] is True and res["n_ziel"] == 10
    assert set(f"S{i:02d}" for i in range(5)) <= set(picks)
    w = [p["gewicht"] for p in res["picks"]]
    assert abs(sum(w) - 1) < 1e-6 and max(w) <= S.MAX_WEIGHT + 1e-9
    # Signal am letzten abgeschlossenen Monatsende, nicht heute
    assert pd.Timestamp(res["signal_datum"]).month != c.index[-1].month or c.index[-1].is_month_end


def test_momentum_regime_negative_when_market_falls():
    c = _market(regime_up=False)
    assert S.momentum_rotation(c)["regime"] is False


def test_momentum_keeps_held_names_inside_buffer():
    c = _market()
    base = S.momentum_rotation(c)
    outside = [s for s in c.columns if s not in {p["symbol"] for p in base["picks"]}]
    res = S.momentum_rotation(c, gehalten=set(outside))
    kept = [p for p in res["picks"] if p["gehalten"]]
    assert all(p["rang_markt"] <= res["n_ziel"] * S.HOLD_BUFFER for p in kept)


# ------------------------------------------------------------------ Wochen-Screens

def test_trend_stability_smooth_beats_choppy():
    idx = pd.date_range("2020-01-03", periods=260, freq="W-FRI")
    smooth = pd.Series(100 * 1.15 ** (np.arange(260) / 52), index=idx)
    choppy = _walk(260, 0.0, 0.08, seed=3, index=idx)
    a, b = S.trend_stabilitaet(smooth), S.trend_stabilitaet(choppy)
    assert a["score"] >= 75 and a["r2"] > 0.99
    assert b is None or b["score"] < a["score"]
    assert S.trend_stabilitaet(smooth.tail(100)) is None  # zu kurz


def test_darvas_breakout_on_last_week():
    idx = pd.date_range("2022-01-07", periods=70, freq="W-FRI")
    close = list(np.linspace(50, 100, 60)) + [99, 98, 97, 98, 99, 98, 97, 98, 99, 106]
    hi = [c * 1.01 for c in close]
    hi[59] = 101.0  # Box-Oberkante (52-Wochen-Hoch)
    lo = [c * 0.99 for c in close]
    w = pd.DataFrame({"Open": close, "High": hi, "Low": lo, "Close": close}, index=idx)
    res = S.darvas(w)
    assert res["status"] == "Ausbruch"
    assert res["event"]["top"] == pytest.approx(101.0)


# ------------------------------------------------------------------ Nach Zahlen

def _gap_series(gap=0.06, fill=False):
    close = _walk(80, 0.0005, 0.004, seed=5)
    d = _ohlc(close, 0.003)
    g = len(d) - 4
    prev = d["Close"].iloc[g - 1]
    for j in range(g, len(d)):
        lvl = prev * (1 + gap) * (1 + 0.003 * (j - g))
        d.iloc[j, d.columns.get_loc("Open")] = prev * (1 + gap) if j == g else lvl
        d.iloc[j, d.columns.get_loc("Close")] = lvl if not (fill and j == len(d) - 1) else prev * 0.98
        d.iloc[j, d.columns.get_loc("High")] = lvl * 1.01
        d.iloc[j, d.columns.get_loc("Low")] = min(lvl, prev * (1 + gap)) * 0.995
    return d, d.index[g]


def test_gap_candidate_and_earnings_match():
    d, gday = _gap_series()
    k = S.gap_kandidat(d)
    assert k and k["tag"] == 3 and k["gap"] == pytest.approx(0.06, abs=1e-3)
    assert k["stop"] < k["vortag"] < k["mitte"] < k["ziel"]
    ed = pd.DataFrame({"EPS Estimate": [1.00, 0.9], "Reported EPS": [1.25, 0.95]},
                      index=pd.DatetimeIndex([gday - pd.Timedelta(days=1), gday - pd.Timedelta(days=95)], tz="America/New_York"))
    z = S.zahlen_pruefen(k, ed)
    assert z and z["ueberraschung"] == pytest.approx(0.25)
    small = ed.assign(**{"Reported EPS": [1.05, 0.95]})
    assert S.zahlen_pruefen(k, small) is None  # nur 5 % Überraschung
    far = ed.set_axis(ed.index - pd.Timedelta(days=30))
    assert S.zahlen_pruefen(k, far) is None  # Kurslücke ohne Quartalszahlen


def test_filled_gap_is_no_candidate():
    d, _ = _gap_series(fill=True)
    assert S.gap_kandidat(d) is None


# ------------------------------------------------------------------ Qualität, F-Score, Altman-Z

def _fin(good=True):
    idx = pd.to_datetime(["2021-12-31", "2022-12-31", "2023-12-31", "2024-12-31", "2025-12-31"])
    g = np.array([1.0, 1.1, 1.21, 1.33, 1.46]) if good else np.array([1.0, 0.95, 0.9, 0.85, 0.8])
    rev = 1000 * g
    return pd.DataFrame({
        "revenue": rev, "gross": rev * (0.55 if good else 0.2), "ebit": rev * (0.25 if good else 0.01),
        "net": rev * (0.18 if good else -0.02), "ebitda": rev * (0.3 if good else 0.03),
        "fcf": rev * (0.17 if good else -0.03), "cfo": rev * (0.22 if good else -0.01),
        "assets": 2000 * g, "cur_assets": 800 * g, "cur_liab": 300 * g if good else 700 * g,
        "lt_debt": [200, 190, 180, 170, 160] if good else [500, 600, 700, 800, 900], "liab": 700 * g if good else 1900 * g,
        "equity": 1300 * g if good else 100 * g, "retained": 900 * g if good else -300 * g,
        "shares": [100, 99, 98, 97, 96] if good else [100, 110, 120, 130, 140], "interest": [-10] * 5,
        "cash": 300 * g, "debt": [200, 190, 180, 170, 160] if good else [500, 600, 700, 800, 900],
    }, index=idx)


def test_quality_score_good_vs_bad_and_publication_lag():
    asof = pd.Timestamp("2026-06-01")
    good = S.qualitaet_hh(_fin(True), asof, price_fin=20.0)
    bad = S.qualitaet_hh(_fin(False), asof, price_fin=20.0)
    assert good["score"] >= 70 and good["unter_fair_25"]
    assert bad is None or bad["score"] < 40
    # Am 1.2.2026 ist der Abschluss 2025 noch nicht veröffentlicht (Jahresende + 100 Tage)
    early = S.qualitaet_hh(_fin(True), pd.Timestamp("2026-02-01"), price_fin=20.0)
    assert early["jahre"] == 4


def test_piotroski_and_altman_warnings():
    asof = pd.Timestamp("2026-06-01")
    p_good = S.pruefschicht(_fin(True), asof, 20.0, "Technology")
    p_bad = S.pruefschicht(_fin(False), asof, 2.0, "Industrials")
    assert p_good["f_score"] >= 6 and not p_good["warnungen"]  # konstante Margen: 3 Punkte fehlen
    assert p_bad["f_score"] <= 2 and any("Altman" in w for w in p_bad["warnungen"])
    assert S.pruefschicht(_fin(False), asof, 2.0, "Financial Services", "Banks")["altman_z"] is None


# ------------------------------------------------------------------ Insider

def _tx(name, d, n, px=50.0, code="P"):
    return {"name": name, "transactionDate": d, "change": n, "transactionPrice": px, "transactionCode": code}


def test_insider_cluster_and_routine_filter():
    heute = date(2026, 12, 6)
    tx = [_tx("A", "2026-11-02", 1500), _tx("B", "2026-11-20", 800), _tx("C", "2026-11-25", 100, code="S")]
    c = S.insider_cluster(tx, heute)
    assert c and c["personen"] == 2 and c["usd"] == 115000
    assert S.insider_cluster([_tx("A", "2026-11-02", 1500)], heute) is None  # nur eine Person
    routine = [_tx("B", f"{y}-11-10", 100) for y in (2023, 2024, 2025)]
    assert S.insider_cluster(tx + routine, heute) is None  # B kauft jedes Jahr im November: Routine


# ------------------------------------------------------------------ Statistik und Labor

def test_multitest_hurdle():
    assert statistik.hurdle_t(5) > 2.5
    m = statistik.multitest(2.4, 5)
    assert m["passes_raw"] and not m["passes_corrected"] and m["hurdle"] == 3.0


def _labor_closes():
    idx = pd.bdate_range("2003-01-01", "2026-11-30")
    out = {}
    for i, t in enumerate(labor.tickers()):
        drift = 0.0001 if t in ("SHY", "AGG", "IEF", "TLT") else 0.0003
        out[t] = _walk(len(idx), drift, 0.004 if drift < 0.0003 else 0.011, seed=i, index=idx)
    return pd.DataFrame(out)


def test_labor_evaluate_and_briefing():
    res = labor.evaluate(_labor_closes(), today=date(2026, 12, 1))
    keys = {r["key"] for r in res["rows"]}
    assert {"gtaa", "gem", "sector", "riskparity", "tom", "spy", "6040"} <= keys
    gtaa = res["aktuell"]["gtaa"]["gueltig"]
    assert abs(sum(gtaa.values()) - 1) < 1e-6
    assert res["hurde"] >= 3.0
    text = "\n".join(labor.briefing_lines(res))
    assert "Dual Momentum" in text and "UCITS" in text


def test_labor_no_lookahead_signal_uses_month_end_only():
    c = _labor_closes()
    a = labor.evaluate(c, today=date(2026, 12, 1))["aktuell"]["gem"]["gueltig"]
    c2 = c.copy()
    c2.iloc[-5:] = c2.iloc[-5:] * 3  # Kurssprung im laufenden Monat ändert das gültige Signal nicht
    assert labor.evaluate(c2, today=date(2026, 12, 1))["aktuell"]["gem"]["gueltig"] == a


# ------------------------------------------------------------------ Lauf, Speicher, Briefing

def test_run_end_to_end(tmp_path, monkeypatch):
    idx = pd.bdate_range("2021-12-01", "2026-12-04")
    universe = [{"ticker": f"U{i}", "name": f"Firma {i}", "market": "US", "indices": "S&P 500"} for i in range(30)]
    universe += [{"ticker": f"D{i}", "name": f"Deutsche {i}", "market": "DE", "indices": "DAX"} for i in range(30)]
    kerzen = {(u["ticker"], u["market"]): _ohlc(_walk(len(idx), 0.0012 if i % 3 == 0 else 0.0002, 0.01, seed=i, index=idx))
              for i, u in enumerate(universe)}
    _orig = db.connect
    monkeypatch.setattr(L.db, "connect", lambda: _orig(tmp_path / "s.db"))
    monkeypatch.setattr(L, "OUT_DIR", tmp_path / "strategien")
    monkeypatch.setattr(L, "WEB_DIR", tmp_path / "web")
    monkeypatch.setattr("aktien_radar.universe.load_universe", lambda: universe)
    monkeypatch.setattr(L, "kerzen_laden", lambda u: kerzen)
    cache = {(u["ticker"], u["market"]): {"daten": _fin(True).to_json(date_format="iso"), "fin_ccy": "USD",
                                          "trade_ccy": "USD", "sector": "Technology", "industry": "Software"}
             for u in universe}
    monkeypatch.setattr(L, "bilanzen", lambda conn, uni: cache)
    monkeypatch.setattr(L, "treffer_nach_zahlen", lambda k: [])
    monkeypatch.setattr(L, "load_settings", lambda: type("S", (), {"finnhub_api_key": None})())
    monkeypatch.setattr("aktien_radar.labor.run", lambda: labor.evaluate(_labor_closes(), today=date(2026, 12, 1)))

    assert L.run(date(2026, 12, 6)) == 0
    with _orig(tmp_path / "s.db") as conn:
        hits = pd.read_sql_query("SELECT * FROM strategie_treffer", conn)
        tags = __import__("aktien_radar.web", fromlist=["x"]).strategie_tags(conn, "2026-12-06")
    assert {"momentum", "qualitaet_hh"} <= set(hits["strategie"])
    assert all(hits["datum"] == "2026-12-06")
    assert tags and all(isinstance(v, list) for v in tags.values())
    md = (tmp_path / "strategien" / "briefing_2026-12-06.md").read_text(encoding="utf-8")
    assert "## Strategie-Screens" in md and "Momentum-Rotation (gut belegt)" in md and "ETF-Labor" in md
    data = json.loads((tmp_path / "web" / "strategien.json").read_text(encoding="utf-8"))
    assert data["treffer"] and "momentum" in data["strategien"]

    monkeypatch.setattr(L, "OUT_DIR", tmp_path / "strategien")
    assert L.briefing_lines("2026-12-06")[0].startswith("## Strategie-Screens")
    assert L.briefing_lines("2020-01-01") == []


def test_previous_momentum_portfolio_is_found(tmp_path):
    with db.connect(tmp_path / "m.db") as conn:
        L._schema(conn)
        rows = [{"strategie": "momentum", "ticker": t, "market": "US", "rang": 1, "wert": 0.5, "status": "im Depot",
                 "text": "", "details": {"signal_datum": s}} for t, s in (("OLD", "2026-09-30"), ("A", "2026-10-31"),
                                                                           ("B", "2026-10-31"), ("NEW", "2026-11-28"))]
        L.speichern(conn, "2026-12-01", rows)
        assert L.gehaltene_momentum(conn, "US", "2026-11-28") == {"A", "B"}
        assert L.gehaltene_momentum(conn, "DE", "2026-11-28") == set()


def test_weights_never_break_cap_rest_is_cash():
    w = S._inv_vol_weights([0.01, 0.02, 0.03, 0.01, 0.05, 0.02])
    assert max(w) <= S.MAX_WEIGHT + 1e-9 and sum(w) == pytest.approx(0.6)
    w = S._inv_vol_weights([0.005] + [0.03] * 14)
    assert max(w) <= S.MAX_WEIGHT + 1e-9 and sum(w) == pytest.approx(1.0)


def test_sperre_ueberschreibt_keine_vorhandenen_abschluesse(tmp_path, monkeypatch):
    import yfinance

    abfragen = []

    class Leer:
        def __init__(self, symbol):
            abfragen.append(symbol)
        income_stmt = balance_sheet = cashflow = pd.DataFrame()

    monkeypatch.setattr(yfinance, "Ticker", Leer)
    monkeypatch.setattr(L.yahoo, "fetch_info", lambda s, retries=2: {})
    monkeypatch.setattr(L.time, "sleep", lambda s: None)
    uni = [{"ticker": f"X{i}", "market": "US"} for i in range(60)]
    with db.connect(tmp_path / "b.db") as conn:
        L._schema(conn)
        conn.executemany("INSERT INTO bilanz_cache VALUES (?,?,?,?,?,?,?,?)",
                         [(u["ticker"], "US", "2020-01-01", "USD", "USD", "Technology", "Software", _fin(True).to_json(date_format="iso")) for u in uni])
        L.bilanzen(conn, uni)
        zeilen = conn.execute("SELECT daten, sector, updated FROM bilanz_cache").fetchall()
    assert all(z["daten"] and z["sector"] == "Technology" and z["updated"] == "2020-01-01" for z in zeilen)
    assert len(abfragen) == L.BILANZ_LEER_IN_FOLGE  # bricht früh ab, beim nächsten Lauf geht es weiter


def test_halbe_antwort_wird_nach_einer_woche_erneut_geholt(tmp_path, monkeypatch):
    """Am 22.12.2026 blieben nach einem Fehler 401 acht Zeilen ohne Währung oder Branche 90 Tage lang stehen."""
    import yfinance
    from datetime import datetime, timedelta, timezone

    abfragen = []

    class Leer:
        def __init__(self, symbol):
            abfragen.append(symbol)
        income_stmt = balance_sheet = cashflow = pd.DataFrame()

    monkeypatch.setattr(yfinance, "Ticker", Leer)
    monkeypatch.setattr(L.yahoo, "fetch_info", lambda s, retries=2: {})
    monkeypatch.setattr(L.time, "sleep", lambda s: None)
    monkeypatch.setattr(L, "BILANZ_FORMAT_AB", "2020-01-01")
    vor = lambda tage: (datetime.now(timezone.utc) - timedelta(days=tage)).isoformat(timespec="seconds")
    daten = _fin(True).to_json(date_format="iso")
    zeilen = {"GANZ": (vor(8), "USD", "USD", "Technology", daten), "OHNE_BRANCHE": (vor(8), "USD", "USD", None, daten),
              "OHNE_WAEHRUNG": (vor(8), None, None, "Technology", daten), "LEER": (vor(8), "USD", "USD", "Technology", ""),
              "HEUTE": (vor(1), None, None, None, "")}
    with db.connect(tmp_path / "b.db") as conn:
        L._schema(conn)
        conn.executemany("INSERT INTO bilanz_cache VALUES (?,?,?,?,?,?,?,?)",
                         [(t, "US", u, f, h, s, "x", d) for t, (u, f, h, s, d) in zeilen.items()])
        monkeypatch.setattr(L.fundamente, "neues_jahr_offen", lambda *a: False)
        L.bilanzen(conn, [{"ticker": t, "market": "US"} for t in zeilen])
    assert set(abfragen) == {"OHNE_BRANCHE", "OHNE_WAEHRUNG", "LEER"} or set(abfragen) == {"OHNE-BRANCHE", "OHNE-WAEHRUNG", "LEER"}
