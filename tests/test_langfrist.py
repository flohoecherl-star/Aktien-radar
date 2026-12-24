import numpy as np
import pandas as pd

from aktien_radar import langfrist


def _monate(werte, start="2010-01-01"):
    return pd.Series(werte, index=pd.date_range(start, periods=len(werte), freq="MS"), dtype=float)


def test_zehn_jahre_und_allzeithoch():
    # 131 Monate: Start 100, Hoch 300 im Monat 60, zuletzt 240
    werte = list(np.linspace(100, 300, 61)) + list(np.linspace(300, 240, 70))
    k = langfrist.kennzahlen(_monate(werte))
    # 10 Jahre = Wert 120 Monate vor dem letzten (Index 10)
    assert k["rendite_10j"] == 240 / werte[10] - 1
    assert round(k["abstand_ath"], 4) == round(240 / 300 - 1, 4)
    assert k["ath_jahr"] == 2015
    assert round(k["rendite_1j"], 6) == round(240 / werte[-13] - 1, 6)


def test_zu_kurze_historie_ohne_zehn_jahre():
    k = langfrist.kennzahlen(_monate([10, 12, 11, 15]))
    assert np.isnan(k["rendite_10j"])
    assert k["abstand_ath"] == 0.0
    assert np.isnan(k["rendite_1j"])


def test_leere_reihe():
    k = langfrist.kennzahlen(pd.Series(dtype=float))
    assert all(np.isnan(v) for v in k.values())


def test_eins_jahr_aus_tageskursen():
    tage = pd.Series(np.linspace(50, 100, 300), index=pd.bdate_range("2025-10-01", periods=300))
    k = langfrist.kennzahlen(_monate([1] * 20), tage)
    vorher = tage[tage.index <= tage.index[-1] - pd.DateOffset(years=1)].iloc[-1]
    assert k["rendite_1j"] == 100 / vorher - 1


def test_tabelle_perzentil_je_markt():
    uni = [{"ticker": "A", "market": "US"}, {"ticker": "B", "market": "US"},
           {"ticker": "C", "market": "DE"}, {"ticker": "D", "market": "DE"}]
    lang = 125
    monate = pd.DataFrame({
        "A": _monate(np.linspace(100, 200, lang)), "B": _monate(np.linspace(100, 400, lang)),
        "C.DE": _monate(np.linspace(100, 150, lang)), "D.DE": _monate(np.linspace(100, 110, lang)),
    })
    df = langfrist.tabelle(uni, monate).set_index("ticker")
    assert list(df.columns) == ["market", *langfrist.SPALTEN]
    assert df.loc["B", "rendite_10j_perz"] == 100 and df.loc["A", "rendite_10j_perz"] == 50
    assert df.loc["C", "rendite_10j_perz"] == 100 and df.loc["D", "rendite_10j_perz"] == 50


def test_fehlendes_symbol_bleibt_leer():
    df = langfrist.tabelle([{"ticker": "X", "market": "US"}], pd.DataFrame())
    assert df["rendite_10j"].isna().all() and df["abstand_ath"].isna().all()


def test_unmoeglicher_sprung_ist_kein_allzeithoch():
    s = pd.Series([90000.0, 120000.0, 60.0, 80.0, 72.0], index=pd.date_range("2001-02-01", periods=5, freq="MS"))
    k = langfrist.kennzahlen(s)
    assert round(k["abstand_ath"], 3) == -0.1 and k["ath_jahr"] == 2001
    echt = pd.Series([100.0, 2.0, 3.0], index=pd.date_range("2015-10-01", periods=3, freq="MS"))  # Absturz um 98 % in einem Monat
    assert round(langfrist.kennzahlen(echt)["abstand_ath"], 2) == -0.97
