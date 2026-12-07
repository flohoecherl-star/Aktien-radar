from datetime import date

import pandas as pd

from aktien_radar import strategien as S
from aktien_radar.collect import score_two_stage
from aktien_radar.dossier import reihenfolge
from aktien_radar.sources import earnings
from aktien_radar.usage import TRACKER


class FakeResp:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        return self.payload

    def raise_for_status(self):
        pass


class FakeSession:
    """Liefert je Zeitfenster Zeilen; mehr als 1 Tag mit 1500 Zeilen erzwingt das Teilen."""

    def __init__(self):
        self.calls = []

    def get(self, url, params, timeout):
        self.calls.append((params["from"], params["to"]))
        if params["from"] != params["to"]:
            return FakeResp({"earningsCalendar": [{"symbol": f"X{i}", "date": params["from"]} for i in range(1500)]})
        return FakeResp({"earningsCalendar": [
            {"symbol": "CRM", "date": params["from"], "epsEstimate": 3.47, "epsActual": 4.14}]})


def test_finnhub_kalender_teilt_volle_fenster():
    s = FakeSession()
    out = earnings.finnhub_kalender("k", date(2026, 12, 1), date(2026, 12, 4), session=s)
    assert len(out["CRM"]) == 4  # vier Einzeltage, nichts abgeschnitten
    assert ("2026-12-01", "2026-12-04") in s.calls


def test_kombinieren_ordnet_quartal_dem_meldetag_zu():
    hist = pd.DataFrame({"epsEstimate": [1.5, 1.7], "epsActual": [1.6, 1.89]},
                        index=pd.to_datetime(["2026-06-30", "2026-09-30"]))
    df = earnings.kombinieren([date(2026, 10, 22)], hist)
    assert list(df.columns) == earnings.SPALTEN
    assert df.loc[pd.Timestamp("2026-10-22"), "Reported EPS"] == 1.89
    # Termin zu weit nach dem letzten Quartal: Yahoo hat das neue Quartal noch nicht, also kein Treffer
    assert earnings.kombinieren([date(2027, 2, 20)], hist).empty
    assert earnings.kombinieren([date(2026, 10, 22)], None).empty


def test_termine_aus_info():
    ts = pd.Timestamp("2026-10-22 06:00", tz="UTC").timestamp()
    assert earnings.termine_aus_info({"earningsTimestamp": ts, "earningsTimestampStart": None}) == [date(2026, 10, 22)]


def test_quartalszahlen_us_aus_finnhub_passen_zur_kursluecke():
    q = earnings.Quartalszahlen(None, date(2026, 12, 7))
    q.us = {"CRM": [("2026-12-02", 3.4723, 4.14)]}
    ed, quelle = q.holen("CRM", "US", "CRM")
    assert quelle == "Finnhub"
    k = {"gap_datum": "2026-12-03", "gap": 0.05}
    z = S.zahlen_pruefen(k, ed)
    assert z and z["zahlen_datum"] == "2026-12-02" and z["ueberraschung"] > 0.18
    # US-Firma ohne Meldung im Kalender: keine Zahlen, keine Yahoo-Abfrage
    assert q.holen("AAPL", "US", "AAPL") == (None, None)


def test_dossier_reihenfolge_fehlende_zuerst_dann_platz():
    picked = [("A", "DE"), ("B", "DE"), ("C", "US"), ("D", "US")]
    gruende = {("B", "DE"): 0, ("A", "DE"): 2, ("C", "US"): 2, ("D", "US"): 1}
    assert reihenfolge(picked, gruende) == [("B", "DE"), ("D", "US"), ("A", "DE"), ("C", "US")]


class _Score:
    def __init__(self, relevanz, richtung="neutral"):
        self.relevanz = relevanz
        self.richtung = type("R", (), {"value": richtung})()


class _Scorer:
    def __init__(self, model, result):
        self.model, self.result, self.calls = model, result, 0

    def score(self, *a):
        self.calls += 1
        return self.result


def test_nachbewertung_ohne_budget_bleibt_unbewertet():
    pre, main = _Scorer("claude-haiku-5-5", _Score(7)), _Scorer("claude-opus-5-5", _Score(8))
    TRACKER.reset()
    TRACKER.budget_setzen(0.0, {})
    try:
        assert score_two_stage(("T",), main, pre, 4) == (None, "claude-opus-5-5")
        assert main.calls == 0
    finally:
        TRACKER.reset()
