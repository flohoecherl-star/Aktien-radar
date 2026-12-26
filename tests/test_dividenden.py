"""Dividenden aus den Wochenkursen (dividenden.py). Alle Werte erfunden."""
from datetime import date

import pandas as pd

from aktien_radar.dividenden import auswerten, kgv_basis, sicherheit, splits, uebliche_rendite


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


def test_jahr_nach_sonderzahlung_ist_keine_kuerzung():
    p = [(f"{j}-{m:02d}-15", 0.5) for j in range(2017, 2026) for m in (2, 5, 8, 11)]
    d = auswerten(_reihe(p + [("2020-12-14", 10.0), ("2026-02-15", 0.5)]), 100.0, HEUTE, AB)
    assert d["k"] == 0 and [2020, 12.0] in d["j"]  # die Balken zeigen weiter, was wirklich gezahlt wurde
    einmal = [(f"{j}-05-12", 5.0 if j == 2021 else 1.0) for j in range(2017, 2026)]  # nur eine Zahlung im Jahr
    assert auswerten(_reihe(einmal), 50.0, HEUTE, AB)["k"] == 0
    assert auswerten(_reihe(p[:20] + [(t, 0.3) for t, _ in p[20:]]), 50.0, HEUTE, AB)["k"] == 1  # echte Kürzung bleibt eine


def test_dauerhafte_erhoehung_ist_keine_sonderzahlung():
    p = [(f"{j}-{m:02d}-15", 0.01 if (j, m) < (2025, 8) else 0.25) for j in range(2017, 2027) for m in (2, 5, 8, 11) if (j, m) <= (2026, 5)]
    d = auswerten(_reihe(p), 100.0, HEUTE, AB)
    assert "e" not in d and d["s"] == 1.0 and d["k"] == 0


def test_jahre_ohne_kuerzung_wachstum_und_monate():
    p = [(f"{j}-{m:02d}-15", 0.5 * 1.1 ** (j - 2017)) for j in range(2017, 2027) for m in (2, 5, 8, 11) if (j, m) < (2026, 6)]
    d = auswerten(_reihe(p), 50.0, HEUTE, AB)
    assert d["o"] == 8 and d["g"] == 10.0 and d["m"] == [2, 5, 8, 11] and "z" not in d
    p = [(f"{j}-05-10", 1.0 if j < 2021 else 0.5) for j in range(2017, 2026)] + [("2026-05-11", 0.3)]
    d = auswerten(_reihe(p), 50.0, HEUTE, AB)
    assert d["o"] == 4 and d["z"] == 1 and d["g"] < 0  # 2021 gekürzt, 2026 noch einmal


def _aktie(**kz):
    return {"s": "Industrials", "l1": 5.0, "kz": {"ka": 15.0, "kl": 14.0, "cc": 90, "ccs": 1, "nd": 0.5, "ni3": 1, "mg": 9.0, "u1": 3.0, **kz}}


GUT = {"y": 3.0, "s": 1.5, "j": [[j, 1.0] for j in range(2017, 2026)], "o": 8, "g": 6.0}


def test_sicherheit_gute_firma_und_falle():
    x = sicherheit(GUT, _aktie(), 2026)
    assert x == {"si": 100, "pa": 45, "pf": 50, "w": []}
    x = sicherheit({**GUT, "y": 9.0, "o": 0, "z": 1, "g": -5.0}, {**_aktie(ka=13.0, kl=13.0, cc=50, nd=6.0, u1=-4.0), "l1": -40.0}, 2026)
    assert x["pa"] == 117 and x["pf"] == 234 and x["fa"] == 1 and x["si"] == 10
    assert x["w"] == ["gewinn", "geld", "gesenkt", "kurs", "umsatz", "schulden"]


def test_sicherheit_bank_immobilien_verlust_und_luecken():
    bank = sicherheit(GUT, _aktie(fin=1, nd=None, cc=None, ccs=None), 2026)
    assert bank["si"] == 82 and bank["pf"] is None  # 65 von 65 prüfbaren Punkten, die übrigen 35 zählen halb
    assert sicherheit(GUT, {**_aktie(), "s": "Real Estate"}, 2026) == {"si": None, "pa": None, "pf": None, "w": []}
    v = sicherheit(GUT, _aktie(ka=None, kl=None, mg=-3.0, ni3=0, cc=None, ccs=0), 2026)
    assert "gewinn" in v["w"] and v["fa"] == 1 and v["si"] == 45
    assert sicherheit(GUT, {"s": "Industrials", "kz": {}}, 2026)["si"] is None and sicherheit({"y": 0.0, "j": []}, _aktie(), 2026) == {}


def test_uebliche_rendite_nach_sonderzahlung():
    w = {"y": 12.0, "s": 6.0, "e": 1, "j": [[2023, 1.0], [2024, 1.0], [2025, 1.5]]}
    assert uebliche_rendite(w, 2026) == 2.0 and uebliche_rendite({**w, "e": 0}, 2026) == 12.0
    assert kgv_basis({"ka": 10.0, "kl": 30.0}) == 30.0 and kgv_basis({"ka": 20.0, "kl": 15.0}) == 20.0 and kgv_basis({"ka": -5.0}) is None
