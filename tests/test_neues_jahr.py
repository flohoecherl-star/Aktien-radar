"""Neue Jahresabschlüsse sollen nach Tagen ankommen, nicht erst nach 90. Firmen und Werte erfunden."""
import json
from datetime import date

import pytest

from aktien_radar import db, fundamente as f, strategien_lauf as sl

HEUTE = date(2026, 12, 28)


@pytest.mark.parametrize("voll, neuestes, abgerufen, gemeldet, soll", [
    ("2025-10-31", "2026-10-31", "2026-12-20", None, True),   # neues Jahr nur mit Umsatz: nachfragen
    ("2025-10-31", "2026-10-31", "2026-12-25", None, False),  # erst vor drei Tagen geholt
    ("2024-12-31", "2025-12-31", "2026-12-20", None, False),  # seit einem Jahr halb: kommt nicht mehr
    ("2025-09-30", "2025-09-30", "2026-12-20", "2026-12-10", True),   # Zahlen nach dem Jahresende gemeldet
    ("2025-09-30", "2025-09-30", "2026-12-20", "2026-08-01", False),  # letzter Termin war noch das dritte Quartal
    ("2025-09-30", "2025-09-30", "2026-12-20", None, True),   # Termin unbekannt, 89 Tage nach Jahresende
    ("2025-11-30", "2025-11-30", "2026-12-20", None, False),  # Termin unbekannt, erst 28 Tage
    ("2025-12-31", "2025-12-31", "2026-12-20", None, False),  # Jahr läuft noch
    (None, None, "2026-12-20", None, False),
])
def test_wann_nachgefragt_wird(voll, neuestes, abgerufen, gemeldet, soll):
    assert f.neues_jahr_offen(voll, neuestes, abgerufen, HEUTE, gemeldet) is soll


def test_jahreswerte_werden_gezielt_erneuert(tmp_path, monkeypatch):
    verbinden = db.connect
    monkeypatch.setattr(f.db, "connect", lambda *a: verbinden(tmp_path / "j.db"))
    halb = {"2025-10-31": {"TotalRevenue": 10.0, "NetIncome": 1.0}, "2026-10-31": {"TotalRevenue": 12.0, "NetIncome": None}}
    voll = {"2025-12-31": {"TotalRevenue": 10.0, "NetIncome": 1.0}}
    with f.db.connect() as conn:
        conn.executescript(f.SCHEMA)
        conn.executemany("INSERT INTO jahreswerte_cache VALUES (?,?,?,?)", [("HLB", "US", "2026-12-20", json.dumps(halb)), ("VLL", "US", "2026-12-20", json.dumps(voll))])
    gefragt = []
    f.holen([{"ticker": t, "market": "US"} for t in ("HLB", "VLL")], HEUTE, abruf=lambda s: gefragt.append(s) or {**halb, "2026-10-31": {"TotalRevenue": 12.0, "NetIncome": 3.0}})
    assert gefragt == ["HLB"]
    f.holen([{"ticker": t, "market": "US"} for t in ("HLB", "VLL")], date(2027, 1, 4), abruf=lambda s: gefragt.append(s) or {})
    assert gefragt == ["HLB"]  # jetzt vollständig, wieder normaler Abstand


def test_enden_aus_dem_bilanzspeicher():
    t = lambda **k: {"daten": json.dumps(k)}
    assert sl._enden(t(net={"2025-10-31T00:00:00.000": 1, "2026-10-31T00:00:00.000": None}, umsatz_gesamt={"2026-10-31T00:00:00.000": 5})) == ("2025-10-31", "2026-10-31")
    assert sl._enden({"daten": ""}) == (None, None)


def test_gewinn_aus_dem_amtlichen_bericht_nur_wenn_der_umsatz_passt():
    import pandas as pd
    from aktien_radar import eignung as e
    fin = pd.DataFrame({"umsatz_gesamt": [100.0, 120.0], "net": [10.0, None], "fcf": [8.0, None]}, index=pd.to_datetime(["2025-10-31", "2026-10-31"]))
    vor = {"2025-11-01": {"u": 100.0, "g": 10.2, "f": 8.1}}
    voll = e.aus_sec_ergaenzen(fin, {**vor, "2026-11-01": {"u": 120.5, "g": 30.0, "f": 25.0}})
    assert voll.net.iloc[-1] == 30 and voll.fcf.iloc[-1] == 25 and pd.isna(fin.net.iloc[-1])  # Vorlage bleibt unverändert
    assert e.aus_abschluss(voll)["mg"] == pytest.approx(0.25) and e.aus_abschluss(fin)["mg"] == pytest.approx(0.1)
    assert e.web(fin, False)["mgj"] == "2025-10-31" and "mgj" not in e.web(voll, False)  # die Seite sagt, aus welchem Jahr die Marge stammt
    assert pd.isna(e.aus_sec_ergaenzen(fin, {**vor, "2026-11-01": {"u": 150.0, "g": 30.0}}).net.iloc[-1])  # andere Umsatz-Abgrenzung
    assert pd.isna(e.aus_sec_ergaenzen(fin, {"2025-11-01": {"u": 120.0, "g": 30.0}}).net.iloc[-1])  # falsches Jahr
    anders = e.aus_sec_ergaenzen(fin, {"2025-11-01": {"u": 100.0, "g": 10.0, "f": -40.0}, "2026-11-01": {"u": 120.0, "g": 30.0, "f": 25.0}})
    assert anders.net.iloc[-1] == 30 and pd.isna(anders.fcf.iloc[-1])  # freies Geld im Vorjahr anders abgegrenzt: nicht mischen
    ganz = fin.assign(net=[10.0, 11.0])
    assert e.aus_sec_ergaenzen(ganz, {"2026-11-01": {"u": 120.0, "g": 30.0}}).net.iloc[-1] == 11  # Vorhandenes gilt
