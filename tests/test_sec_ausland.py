"""Zweite Quelle für Firmen außerhalb der USA. Alle Beträge erfunden."""
import json
from datetime import date

import pytest

from aktien_radar import db, sec_ausland, zahlen


def _z(jahr, wert, akte="a1", form="20-F", beginn=True):
    return {"start": f"{jahr}-01-01" if beginn else None, "end": f"{jahr}-12-31", "val": wert, "filed": f"{jahr + 1}-02-20", "form": form, "accn": akte}


def _roh(**felder):
    return {"facts": {"ifrs-full": {k: {"units": u} for k, u in felder.items()}}}


JAHRE = range(2021, 2026)


def test_ifrs_wird_uebersetzt():
    roh = _roh(Revenue={"EUR": [_z(j, 100 + j - 2021, f"a{j}") for j in JAHRE], "USD": [_z(2025, 999)]},
               ProfitLossAttributableToOwnersOfParent={"EUR": [_z(j, 10, f"a{j}") for j in JAHRE]},
               ProfitLoss={"EUR": [_z(j, 12, f"a{j}") for j in JAHRE]},
               CashFlowsFromUsedInOperatingActivities={"EUR": [_z(j, 20, f"a{j}") for j in JAHRE]},
               PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities={"EUR": [_z(j, 5, f"a{j}") for j in JAHRE]},
               PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities={"EUR": [_z(j, 3, f"a{j}") for j in JAHRE]})
    j = zahlen.sec_jahre(sec_ausland.uebersetzen(roh, "Revenue", "EUR"), "EUR")
    assert list(j) == [f"{x}-12-31" for x in JAHRE]
    assert j["2025-12-31"]["u"] == 104  # nicht der in Dollar umgerechnete Betrag
    assert j["2025-12-31"]["g"] == 10   # Anteil der Aktionäre, nicht der ganzen Gruppe
    assert j["2025-12-31"]["f"] == 12   # 20 − 5 Anlagen − 3 Software


def test_ohne_anlagen_kein_freies_geld():
    roh = _roh(Revenue={"EUR": [_z(2025, 100)]}, CashFlowsFromUsedInOperatingActivities={"EUR": [_z(2025, 20)]},
               PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities={"EUR": [_z(2025, 3)]})
    assert zahlen.sec_jahre(sec_ausland.uebersetzen(roh, "Revenue", "EUR"), "EUR")["2025-12-31"]["f"] is None


def test_gemeldete_summe_wird_nicht_doppelt_abgezogen():
    roh = _roh(**{"Revenue": {"EUR": [_z(2025, 100)]}, "CashFlowsFromUsedInOperatingActivities": {"EUR": [_z(2025, 20)]},
                  sec_ausland.INVEST_ALLES: {"EUR": [_z(2025, 8)]}, sec_ausland.INVEST_TEILE[0]: {"EUR": [_z(2025, 5)]}})
    assert zahlen.sec_jahre(sec_ausland.uebersetzen(roh, "Revenue", "EUR"), "EUR")["2025-12-31"]["f"] == 12


def test_quartale_und_fremde_formulare_zaehlen_nicht():
    roh = _roh(Revenue={"EUR": [_z(2025, 100), _z(2024, 90, form="6-K")]})
    assert list(zahlen.sec_jahre(sec_ausland.uebersetzen(roh, "Revenue", "EUR"), "EUR")) == ["2025-12-31"]


def test_liste_ist_sauber():
    z = sec_ausland.liste()
    assert len(z) >= 100 and len({(x["markt"], x["ticker"]) for x in z}) == len(z)
    assert all(x["markt"] in ("DE", "EU", "NEB", "INT") and x["cik"] > 0 and len(x["waehrung"]) == 3 and x["feld"] and x["bericht"] in ("20-F", "40-F", "10-K") for x in z)


@pytest.fixture
def leere_db(tmp_path, monkeypatch):
    echt = db.connect
    monkeypatch.setattr(sec_ausland.db, "connect", lambda: echt(tmp_path / "t.db"))
    monkeypatch.setattr(sec_ausland, "liste", lambda: [{"markt": "EU", "ticker": "X.AS", "cik": 7, "feld": "Revenue", "waehrung": "EUR", "bericht": "20-F", "name": "X"}])


def test_lauf_behaelt_alten_stand_wenn_die_sec_nicht_antwortet(leere_db, monkeypatch):
    antwort = _roh(Revenue={"EUR": [_z(2024, 90), _z(2025, 100)]})
    monkeypatch.setattr(sec_ausland.sec, "laden", lambda ciks, lesen: {c: lesen(antwort, c) for c in ciks})
    assert sec_ausland.run(date(2026, 3, 1)) == 1
    assert sec_ausland.run(date(2026, 3, 3)) == 0  # noch frisch: keine Abfrage
    monkeypatch.setattr(sec_ausland.sec, "laden", lambda ciks, lesen: {})
    assert sec_ausland.run(date(2026, 4, 1)) == 0
    with db.connect() as conn:
        assert sec_ausland.laden(conn)[("X.AS", "EU")]["2025-12-31"]["u"] == 100


def test_ohne_tabelle_leer(leere_db):
    with db.connect() as conn:
        assert sec_ausland.laden(conn) == {}


def test_freies_geld_nur_bei_gleicher_abgrenzung():
    yh = {f"{j}-12-31": {"u": 100.0, "g": 10.0, "f": 5.0, "a": None} for j in range(2022, 2026)}
    se = {f"{j}-12-31": {"u": 100.0, "g": 10.0, "f": 5.2, "x": None} for j in range(2018, 2023)}
    assert zahlen.zusammen(yh, se)[0]["2018-12-31"]["f"] == 5.2
    se["2022-12-31"]["f"] = 9.0  # sonst entstünde an der Nahtstelle ein Sprung
    assert zahlen.zusammen(yh, se)[0]["2018-12-31"]["f"] is None
    assert json.dumps(zahlen.zusammen(yh, se)[0])
