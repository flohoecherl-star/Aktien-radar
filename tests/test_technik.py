import numpy as np
import pandas as pd

from aktien_radar import db, technik, web
from aktien_radar.briefing import technik_section


def ohlc(close, spanne=0.01):
    close = pd.Series(close, dtype=float)
    idx = pd.bdate_range("2025-01-01", periods=len(close))
    return pd.DataFrame({"Open": close.values, "High": close.values * (1 + spanne),
                         "Low": close.values * (1 - spanne), "Close": close.values}, index=idx)


def wellen(start, ende, n=400, amp=0.04, seed=1):
    rng = np.random.default_rng(seed)
    basis = np.linspace(start, ende, n)
    return basis * (1 + amp * np.sin(np.arange(n) / 9)) * (1 + rng.normal(0, 0.003, n))


def test_aufwaertstrend_hat_kaufzone_und_chartreihe():
    a = technik.analyse(ohlc(wellen(100, 200)))
    assert a["trend"] == "Aufwärtstrend"
    z = a["zone"]
    assert z and z["stop"] < z["lo"] < a["sma50"] < z["hi"]
    assert len(a["reihe"]["c"]) == technik.CHART_TAGE == len(a["reihe"]["s200"])
    assert a["unterstuetzungen"] and all(u < a["kurs"] for u in a["unterstuetzungen"])
    assert "Kaufzone" in technik.kurztext(a)


def test_ruecksetzer_an_die_50_tage_linie_ist_in_der_zone():
    close = list(np.linspace(100, 200, 380))
    df = technik.indikatoren(ohlc(close))
    sma50 = df["sma50"].iloc[-1]
    close += [sma50 * 1.0] * 1  # ein Tag genau auf der 50-Tage-Linie
    a = technik.analyse(ohlc(close))
    assert a["trend"] == "Aufwärtstrend"
    assert a["status"] == "in der Kaufzone"


def test_abwaertstrend_ohne_kaufzone():
    a = technik.analyse(ohlc(wellen(200, 100)))
    assert a["trend"] == "Abwärtstrend"
    assert a["zone"] is None and "keine Kaufzone" in a["status"]


def test_zu_kurze_historie():
    assert technik.analyse(ohlc(np.linspace(100, 120, 150))) is None


def test_rsi_grenzen():
    df = technik.indikatoren(ohlc(np.linspace(100, 200, 300)))
    assert df["rsi"].iloc[-1] > 90  # nur steigende Tage


def test_backtest_gruppen():
    daten = {"A": ohlc(wellen(100, 200, seed=2)), "B": ohlc(wellen(200, 120, seed=3))}
    bt = technik.backtest(daten)
    gruppen = set(bt["gruppe"])
    assert {"alle Tage", "Aufwärtstrend", "kein Aufwärtstrend"} <= gruppen
    alle = bt[(bt["horizont"] == 20) & (bt["gruppe"] == "alle Tage")].iloc[0]
    teile = bt[(bt["horizont"] == 20) & bt["gruppe"].isin(["Aufwärtstrend", "kein Aufwärtstrend"])]["n"].sum()
    assert alle["n"] == teile


def test_chart_auswahl_ohne_luecken_und_ohne_doppelte():
    today = pd.DataFrame({
        "ticker": ["A", "B", "C", "D"], "market": ["DE", "DE", "US", "US"],
        "score": [80, 70, 60, 50], "rang": [1, 2, 1, 2], "rang_offensiv": [2, 1, 2, 1],
        "daten_luecken": [0, 5, 0, 1],
    })
    sel = web.chart_auswahl(today)
    assert ("B", "DE") not in sel
    assert len(sel) == len(set(sel)) == 3


def test_ranking_rows_und_technik_section(tmp_path):
    with db.connect(tmp_path / "t.db") as conn:
        conn.execute("""INSERT INTO rankings (datum, ticker, market, sector, bewertung, qualitaet, momentum, risiko,
                        score, rang, daten_luecken, trend_200, chance, chance_rang, risiko_marken)
                        VALUES ('2026-12-02','SAP','DE','Technology',40,70,60,55,56.2,1,0,0.12,71,3,'')""")
        conn.execute("INSERT INTO company_themes VALUES ('SAP','DE','Software & Cloud',9,'x')")
        conn.execute("INSERT INTO company_themes VALUES ('SAP','DE','KI',3,'nur am Rand')")
        conn.execute("INSERT INTO companies (ticker, market, beschreibung, model) VALUES ('SAP','DE','Unternehmenssoftware.','m')")
        rows = web.ranking_rows(conn, "2026-12-02", {("SAP", "DE"): "SAP SE"}, {("SAP", "DE"): "DAX"})
        a = technik.analyse(ohlc(wellen(100, 200)))
        db.save_technik(conn, "2026-12-02", "SAP", "DE", a, technik.kurztext(a))
        tk = pd.read_sql_query("SELECT * FROM technik", conn)
    r = rows[0]
    assert r["n"] == "SAP SE" and r["tr"] == 12.0 and r["th"] == [["Software & Cloud", 9, "x"], ["KI", 3, ""]] and r["d"] == "Unternehmenssoftware." and r["x"] == ["", "", ""] and r["v"] is None
    text = "\n".join(technik_section(tk, {("SAP", "DE"): "SAP SE"}))
    assert "SAP SE (SAP, DE)" in text and "keine Prognose" in text
