"""ISIN aus den Listen der SEC. Nummern echt und öffentlich (Apple, Alphabet, Exxon), Rest erfunden."""
import csv
from datetime import date

import pytest

from aktien_radar import isin, isin_us

LISTE = """\
037833100*APPLE INC                     COM                                    E
037833900 APPLE INC                     CALL                                   E
02079K107*ALPHABET INC                  CAP STK CL C                           E
02079K305*ALPHABET INC                  CAP STK CL A                           E
30231G102*EXXON MOBIL CORP              COM                        *D*         E
30233Q108*EXXONMOBIL HOLDINGS CORP      COM SHS                    *A*         E
23331A109*D R HORTON INC                COM                                    E
G0403H108*AON PLC                       SHS CL A                               E
000360206*AAON INC                      COM PAR $0.004                         E
111111103*DOPPEL CORP                   CL A                                   E
111111202*DOPPEL CORP                   CL B                                   E
191216100*COCA COLA CO                  COM                                    E
85916J409*STEREOTAXIS INC               COM NEW                                E
459200101*INTERNATIONAL BUSINESS MACHS  COM                                    E
222222104*MUSTER MGMT INC               COM                                    E
222222302 MUSTER MGMT INC               SER A MAND CNV                         E
"""


@pytest.fixture
def liste():
    return isin_us.zerlegen(LISTE)


@pytest.mark.parametrize("ticker, firma, soll", [
    ("AAPL", "Apple Inc.", "US0378331005"),
    ("GOOG", "Alphabet Inc.", "US02079K1079"),
    ("GOOGL", "Alphabet Inc.", "US02079K3059"),
    ("DHI", "HORTON D R INC /DE/", "US23331A1097"),   # andere Reihenfolge
    ("MUST", "Muster Management Inc", isin_us.isin_aus("222222104")),  # Abkürzung, Wandelaktie zählt nicht
    ("AON", "Aon plc", None),       # Sitz im Ausland, und AAON ist eine andere Firma
    ("DOP", "Doppel Corp", None),   # zwei Gattungen ohne Regel
    ("CCEP", "COCA-COLA EUROPACIFIC PARTNERS plc", None),  # fehlende Wörter: andere Firma
    ("KO", "COCA COLA CO", "US1912161007"),
    ("STE", "STERIS plc", None),
    ("IBM", "INTERNATIONAL BUSINESS MACHINES CORP", "US4592001014"),
    ("X", "", None),
])
def test_vorschlag(liste, ticker, firma, soll):
    assert isin_us.vorschlag(ticker, firma, liste) == soll


def test_gestrichene_nummer_zaehlt_nicht(liste):
    assert not any(z[0] == "30231G102" for z in liste) and any(z[0] == "30233Q108" for z in liste)


def test_nur_mit_bestaetigung_im_register(monkeypatch):
    register = {"US0378331005": {"Apple Inc. Registered Shares o.N."}, "US2222221040": {"Ganz andere Firma"}}
    monkeypatch.setattr(isin, "register_nach_isin", lambda isins: {i: register[i] for i in isins if i in register})
    monkeypatch.setattr(isin, "sichere", lambda: {("ALT", "US"): "US23331A1097"})
    offen = [("AAPL", "US", "Apple Inc."), ("MUST", "US", "Muster Management"), ("DHI", "US", "D. R. Horton"), ("SAP", "DE", "SAP")]
    vor = {"AAPL": "US0378331005", "MUST": "US2222221040", "DHI": "US23331A1097", "SAP": "DE0007164600"}
    assert isin.us_pruefen(offen, vor) == {("AAPL", "US"): "US0378331005"}


def test_lauf_schreibt_nur_bestaetigte(tmp_path, monkeypatch):
    monkeypatch.setattr(isin, "BASIS", tmp_path / "basis.csv")
    monkeypatch.setattr(isin, "STAND", tmp_path / "stand.csv")
    monkeypatch.setattr(isin_us, "vorschlaege", lambda t: {"AAPL": "US0378331005"})
    monkeypatch.setattr(isin, "register_nach_isin", lambda isins: {i: {"Apple Inc."} for i in isins})
    aktien = [("AAPL", "US", "Apple Inc."), ("ZZZ", "US", "Zett Inc."), ("SAP", "DE", "SAP")]
    assert isin.us_ergaenzen(aktien) == 1
    z = list(csv.DictReader(open(tmp_path / "stand.csv", encoding="utf-8")))
    assert [(x["ticker"], x["isin"], x["quelle"], x["status"]) for x in z] == [("AAPL", "US0378331005", "sec13f+firds", "sicher")]
    assert z[0]["geprueft_am"] == date.today().isoformat()

    def kaputt(_):
        raise RuntimeError("sec.gov: HTTP 503")
    monkeypatch.setattr(isin_us, "vorschlaege", kaputt)
    assert isin.us_ergaenzen(aktien) == 0  # Ausfall: nichts geht verloren
    assert len(list(csv.DictReader(open(tmp_path / "stand.csv", encoding="utf-8")))) == 1
