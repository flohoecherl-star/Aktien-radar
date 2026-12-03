import math

import numpy as np
import pandas as pd

from aktien_radar import catcapital as cc
from aktien_radar.briefing import cc_section


def test_statement_metrics_wachstum_und_qualitaet():
    st = {"umsatz": [100, 110, 121, 133.1], "ebit": [10, 12, 11, 14], "gewinn": [5, 6, 7, 8],
          "eps": [1.0, 1.2, 1.4, 1.6], "aktiva": [500], "passiva": [250]}
    m = cc.statement_metrics(st)
    assert math.isclose(m["umsatz_cagr"], 0.10, rel_tol=1e-6)
    assert m["gewinn_positiv"] == 1.0 and m["aktiva_passiva"] == 2.0
    assert 0.8 < m["wachstum_konsistenz"] < 1.0  # EBIT fiel einmal


def test_statement_metrics_verlust_und_luecken():
    m = cc.statement_metrics({"gewinn": [5, -2], "umsatz": [100, 90]})
    assert m["gewinn_cagr"] == -1.0 and m["gewinn_positiv"] == 0.5
    assert math.isnan(cc.statement_metrics(None)["umsatz_cagr"])


def test_price_metrics_cc():
    close = pd.Series(np.r_[np.linspace(100, 50, 300), np.linspace(50, 120, 400)])
    m = cc.price_metrics_cc(close)
    assert m["max_drawdown_3j"] < -0.45 and m["ret_6m"] > 0 and "rsi14" not in m
    assert not any("rsi" in k for k in cc.CC_METRICS)


def test_multiples_verlustfirma_ist_luecke():
    m = cc.info_multiples({"enterpriseValue": 100, "ebitda": -5, "trailingPE": -3, "marketCap": 80, "freeCashflow": 8,
                           "priceToSalesTrailing12Months": 2})
    assert math.isnan(m["ev_ebitda"]) and math.isnan(m["kgv"]) and m["kurs_fcf"] == 10 and m["kuv"] == 2


def make(n=40, seed=0):
    rng = np.random.default_rng(seed)
    df = pd.DataFrame({"ticker": [f"T{i}" for i in range(n)], "market": ["DE"] * (n // 2) + ["US"] * (n // 2)})
    for metric in cc.CC_METRICS:
        df[metric] = rng.normal(size=n)
    return df


def test_cc_score_skala_und_richtung():
    df = make()
    out = cc.cc_score(df)
    for f in cc.CC_FACTORS:
        assert out[f].between(0, 10).all()
    assert out["cc_score"].between(0, 10).all()
    assert out.groupby("market")["cc_rang"].min().eq(1).all()
    # niedrigere Verschuldung -> höhere Qualität
    best = df["debt_to_equity"].idxmin()
    worst = df["debt_to_equity"].idxmax()
    df2 = df.copy()
    for m in ("aktiva_passiva", "gewinn_positiv", "marge_stabil"):
        df2[m] = 0.0
    q = cc.cc_score(df2)["cc_qualitaet"]
    assert q[best] > q[worst]


def test_cc_score_zu_wenig_daten_kein_gesamtwert():
    df = make()
    for metric in list(cc.CC_METRICS)[:9]:
        df.loc[0, metric] = np.nan
    assert math.isnan(cc.cc_score(df).loc[0, "cc_score"])


def test_bewertung_nach_wachstum_eingeordnet():
    n = 60
    w = np.linspace(-1, 1, n)
    df = pd.DataFrame({"ticker": [f"T{i}" for i in range(n)], "market": "US"})
    for metric, (fac, _) in cc.CC_METRICS.items():
        df[metric] = w if fac in ("cc_wachstum", "cc_bewertung") else 0.0
    df.loc[5, ["ev_ebitda", "kgv", "kuv", "kurs_fcf"]] = 5.0  # schwaches Wachstum, aber sehr teuer
    out = cc.cc_score(df)
    assert out.loc[5, "cc_bewertung"] > 9  # teurer als sein Wachstum erwarten lässt


def test_cc_section():
    today = pd.DataFrame({"ticker": ["A", "B"], "market": ["DE", "DE"], "sector": ["X", "Y"], "rang": [1, 2],
                          "daten_luecken": [0, 0], "cc_score": [7.1, 6.0], "cc_rang": [1, 2], "cc_qualitaet": [8, 6],
                          "cc_wachstum": [7, 5], "cc_momentum": [6, 4], "cc_risiko": [3, 4], "cc_bewertung": [4, 5]})
    text = "\n".join(cc_section(today, {("A", "DE"): "Alpha"}, set()))
    assert "Gewichte angenommen" in text and "Alpha (A)" in text and "Auch in den Top 10 des Profils Defensiv: 2 von 2" in text
