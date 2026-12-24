"""Dividenden aus den Wochenkursen (dividenden.py). Alle Werte erfunden."""
from datetime import date

import pandas as pd

from aktien_radar.dividenden import auswerten, splits


def _reihe(paare):
    tage = pd.date_range("2016-12-26", "2026-06-15", freq="W-MON")
    s = pd.Series(0.0, index=tage)
    for d, v in paare:
        s.iloc[tage.searchsorted(pd.Timestamp(d))] += v
    return s


HEUTE, AB = date(2026, 6, 17), date(2016, 12, 26)


def test_jahreszahlung_zaehlt_nur_einmal():
    d = auswerten(_reihe([(f"{j}-05-10", 1.0 + (j - 2017) / 10) for j in range(2017, 2027)]), 50.0, HEUTE, AB)
    assert d["s"] == 1.9 and d["y"] == 3.8 and d["k"] == 0
    assert d["j"][0] == [2017, 1.0] and d["j"][-1] == [2026, 1.9]


def test_quartalszahlung_kuerzung_und_ausfall():
    p = [(f"{j}-{m:02d}-15", 0.5) for j in range(2017, 2026) for m in (2, 5, 8, 11) if j != 2020] + [("2026-02-15", 0.2), ("2026-05-15", 0.2)]
    d = auswerten(_reihe(p), 20.0, HEUTE, AB)
    assert d["s"] == 1.4 and d["y"] == 7.0  # 2 x 0,5 + 2 x 0,2
    assert [2020, 0.0] in d["j"] and d["k"] == 1  # das laufende Jahr zählt noch nicht als Kürzung


def test_frueherer_termin_zaehlt_nicht_doppelt_und_sonderzahlung_faellt_auf():
    p = [(f"{j}-05-12", 1.0) for j in range(2018, 2026)]
    assert auswerten(_reihe(p + [("2026-04-13", 1.1)]), 50.0, HEUTE, AB)["s"] == 1.1
    x = auswerten(_reihe(p + [("2026-04-13", 5.0)]), 50.0, HEUTE, AB)
    assert x["e"] == 1 and x["y"] == 10.0


def test_monatszahler():
    p = [(d.date().isoformat(), 0.1) for d in pd.date_range("2024-01-15", "2026-06-10", freq="MS")]
    assert auswerten(_reihe(p), 24.0, HEUTE, AB)["s"] == 1.2


def test_eingestellt_unplausibel_und_nie():
    assert auswerten(_reihe([("2019-05-10", 1.0)]), 50.0, HEUTE, AB)["y"] == 0.0
    x = auswerten(_reihe([("2026-05-10", 40.0)]), 50.0, HEUTE, AB)
    assert x["y"] is None and x["s"] is None
    assert auswerten(_reihe([]), 50.0, HEUTE, AB) is None and auswerten(None, 50.0, HEUTE) is None


def test_splits_ohne_abspaltungen():
    s = pd.Series([0.0, 10.0, 0.0, 1.281, 0.75, 1.0], index=pd.date_range("2026-01-05", periods=6, freq="B"))
    assert splits(s) == [["2026-01-06", 10.0], ["2026-01-09", 0.75]] and splits(None) == []
