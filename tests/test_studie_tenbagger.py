"""Rückschau: Rückschläge der Verzehnfacher und halbierte Aktien, mit erfundenen Kursen."""

import importlib.util
from pathlib import Path

import pandas as pd

PFAD = Path(__file__).resolve().parents[1] / "scripts/studie_tenbagger.py"
spec = importlib.util.spec_from_file_location("studie_tenbagger", PFAD)
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)


def _firma(werte: dict[str, float]) -> dict:
    return {"g": {}, "dei": {"EntityPublicFloat": {"USD": [["", e, w, f"{int(e[:4]) + 1}-02-01", "10-K", ""] for e, w in werte.items()]}}}


def test_chance_auf_mindestens_einen_verzehnfacher():
    ja = [{"jahr": 2012, "faktor": 12.0 if i < 6 else 1.0} for i in range(100)] + [{"jahr": 2013, "faktor": 1.0} for _ in range(100)]
    a = {x["n"]: x for x in s.anzahl(ja)}
    assert a[1]["chance"] == 3 and a[1]["von"] == 0 and a[1]["bis"] == 6
    assert a[10]["bis"] == 48 and a[10]["chance"] == 24  # 1 - C(94,10)/C(100,10)


def test_rueckschlaege_der_verzehnfacher():
    tage = pd.date_range("2012-06-01", "2022-06-01", freq="MS")
    kurs = pd.Series([10.0, 20.0, 9.0] + [12.0] * (len(tage) - 4) + [120.0], index=tage)  # -55 % unterwegs, am Ende mal 12
    w = s.weg_der_treffer({1: _firma({"2012-06-30": 1e9, "2022-06-30": 12e9})}, {1: kurs})
    assert w["n"] == 1 and w["tief"] == {"20": 100, "30": 100, "50": 100, "70": 0} and w["median"] == 55
    assert w["monate"] == len(tage) - 3  # vom Hoch im zweiten Monat bis zum letzten Monat
    assert w["stopp"][0] == {"ab": 20, "raus": 100, "faktor": 0.9}


def test_meldeluecke_ist_kein_verschwinden():
    tage = pd.date_range("2012-06-01", "2023-06-01", freq="MS")
    kurs = pd.Series([10.0] * 60 + [150.0] * (len(tage) - 60), index=tage)
    start = {"2012-06-30": 1e9, "2013-06-30": 1e9}
    # Börsenwert fehlt beim Ziel, die Aktie hat aber einen Kurs: zählt mit dem echten Kurs
    z = s.beobachtungen(1, _firma(start), [2012], kurs=kurs)[0]
    assert z["faktor"] == 15 and z["echt"] and not z["weg"]
    # ohne Kurs, Börsenwert ein halbes Jahr neben dem Ziel gemeldet: nicht verschwunden (Aktienzahl fehlt, also kein Faktor)
    assert not s.beobachtungen(2, _firma({**start, "2022-12-31": 2e9}), [2012])[0]["weg"]
    # weder Kurs noch Börsenwert, oder Kursreihe vorher zu Ende: verschwunden
    assert s.beobachtungen(3, _firma(start), [2012])[0]["weg"]
    assert s.beobachtungen(4, _firma(start), [2012], kurs=kurs[:"2016-01-01"])[0]["weg"]
    # bei einem Jahr Haltedauer wäre ein halbes Jahr Versatz zu grob
    assert s.beobachtungen(5, _firma({"2012-06-30": 1e9, "2013-12-31": 2e9}), [2012], 1)[0]["weg"]


def test_halbierte_aktien_mit_verschwundenen():
    j = [f"{x}-06-30" for x in range(2012, 2025)]  # bis fünf Jahre nach dem letzten Startjahr 2019
    tage = pd.date_range("2012-06-01", "2024-06-01", freq="MS")
    def reihe(vor, nach, ende):
        return pd.Series([vor if t < pd.Timestamp("2013-06-01") else ende if t >= pd.Timestamp("2018-06-01") else nach for t in tage], index=tage)
    daten = {1: _firma({t: 1e9 for t in j}), 2: _firma({t: 1e9 for t in j}), 3: _firma({t: 1e9 for t in j[:3]}), 4: _firma({t: 1e9 for t in j})}
    kurse = {1: reihe(100.0, 40.0, 110.0), 2: reihe(100.0, 40.0, 50.0), 3: reihe(100.0, 40.0, 40.0)[:"2015-01-01"], 4: reihe(100.0, 90.0, 95.0)}
    h = s.nach_halbierung(daten, {**kurse})
    assert h["halb"]["n"] == 3 and h["halb"]["zurueck"] == 33.3 and h["halb"]["weg"] == 33  # 3 ist verschwunden, zählt mit
    assert h["rest"]["weg"] == 0 and h["rest"]["n"] >= 1
