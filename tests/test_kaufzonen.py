"""Kaufzonen-Prüfung (kaufzonen.py). Alle Werte erfunden."""
from datetime import date

import pandas as pd

from aktien_radar import kaufzonen as k

GESTERN, HEUTE = date(2026, 6, 29), date(2026, 6, 30)
ZONE = {"n": "Muster", "z": {"u": 10, "o": 20, "d": "2026-06-01"}}


def _neu(gestern, heute_kurs, f=ZONE, tag=HEUTE):
    return k.pruefe({"US:X": f}, {"US:X": [(GESTERN, gestern), (tag, heute_kurs)]}, HEUTE)


def test_nachricht_nur_beim_eintritt():
    assert len(_neu(25, 19)["neu"]) == 1          # neu in der Zone
    assert not _neu(18, 19)["neu"] and len(_neu(18, 19)["darin"]) == 1
    assert not _neu(25, 9)["darin"]                # unter der Zone durchgefallen
    assert not _neu(25, 19, tag=date(2026, 6, 29))["neu"]  # kein Kurs von heute (Feiertag)


def test_heute_festgelegt_und_schon_darin():
    f = {"n": "Muster", "z": {"u": None, "o": 20, "d": "2026-06-30"}}
    assert len(_neu(18, 19, f)["neu"]) == 1


def test_ohne_kurs_wird_gemeldet():
    out = k.pruefe({"US:X": ZONE, "US:Y": {"n": "Ohne Zone"}}, {}, HEUTE)
    assert out["ohne_kurs"] == ["Muster"] and not out["darin"]


def test_umrechnung_pence_und_waehrung():
    idx = pd.to_datetime(["2026-06-29", "2026-06-30"])
    preise = pd.DataFrame({"ABC.L": [1000.0, 2000.0], "XYZ": [11.0, 22.0]}, index=idx)
    fx = pd.DataFrame({"GBP": [0.5, 0.8], "USD": [1.1, 1.1]}, index=idx)
    out = k.kurse_in_euro(["EU:ABC.L", "US:XYZ"], {"EU:ABC.L": "GBp", "US:XYZ": "USD"}, HEUTE,
                          holen=lambda s: preise, holen_fx=lambda c, ab: fx)
    assert [round(v, 2) for _, v in out["EU:ABC.L"]] == [20.0, 25.0]
    assert [round(v, 2) for _, v in out["US:XYZ"]] == [10.0, 20.0]
