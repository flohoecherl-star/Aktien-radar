"""Erwarteter Gewinn und Buchwert in der falschen Währung (TBC Bank, Octave, InPost am 28.12.2026)."""

import pandas as pd
import pytest

from aktien_radar import datencheck, rank
from aktien_radar.sources import yahoo

KURSE = {("GBP", "GEL"): 3.76, ("SEK", "USD"): 0.095, ("EUR", "PLN"): 4.43, ("NOK", "USD"): 0.10, ("GBP", "CAD"): 1.83,
         ("GBP", "USD"): 1.27}


@pytest.fixture(autouse=True)
def kurse(monkeypatch):
    monkeypatch.setattr(yahoo, "fx_rate", lambda a, b: 1.0 if a == b else KURSE.get((a, b)) or (
        1 / KURSE[(b, a)] if (b, a) in KURSE else None))


def info(handel, bericht, kn, ka, **mehr):
    return {"currency": handel, "financialCurrency": bericht, "forwardPE": kn, "trailingPE": ka, **mehr}


def test_erwarteter_gewinn_in_lari_wird_umgerechnet():
    alt = info("GBp", "GEL", 2.274, 8.037, forwardEps=26.65, trailingEps=7.54, priceEpsCurrentYear=219.4,
               bookValue=101.0, returnOnEquity=0.232, currentPrice=6060.0)
    neu = rank.waehrung_bereinigt(alt)
    assert neu["forwardPE"] == pytest.approx(8.55, abs=0.01)
    assert neu["forwardEps"] == pytest.approx(7.09, abs=0.01)
    assert neu["bookValue"] is None  # 7,54 / 23,2 % = 32,5 Pfund, nicht 101
    assert "GEL statt GBP" in neu["waehrungsfehler"]
    assert rank._kgv(neu)["kgv_laufend"] == pytest.approx(8.25, abs=0.01)  # bisher vom falschen Wert mitgezogen
    werte = rank._fundamentals(neu)
    assert pd.isna(werte["book_yield"]) and werte["eps_forward_growth"] == pytest.approx(-0.06, abs=0.01)
    assert alt["forwardPE"] == 2.274  # Eingabe bleibt unverändert


def test_erwarteter_gewinn_in_dollar_bei_kronenkurs():
    neu = rank.waehrung_bereinigt(info("SEK", "USD", 162.79, 18.64, priceEpsCurrentYear=166.6))
    assert neu["forwardPE"] == pytest.approx(15.47, abs=0.01)
    assert rank._kgv(neu)["kgv_laufend"] == pytest.approx(15.8, abs=0.05)


def test_unklarer_fall_wird_zur_luecke():
    neu = rank.waehrung_bereinigt(info("EUR", "PLN", 4.10, 73.29, forwardEps=3.75))
    assert neu["forwardPE"] is None and neu["forwardEps"] is None and "vermutlich" in neu["waehrungsfehler"]
    assert rank._kgv(neu)["kgv_erwartet"] is None


@pytest.mark.parametrize("fall", [
    info("GBp", "GEL", 6.98, 8.81),        # Lion Finance: stimmt
    info("NOK", "USD", 11.9, 42.9),        # TGS: Gewinn erholt sich, Währung stimmt
    info("NOK", "USD", 10.0, 9.4),         # Aker BP
    info("GBp", "CAD", 7.7, 24.1),         # Amaroq: Währungen zu nah beieinander, nicht entscheidbar
    info("GBp", "USD", 11.0, 13.0),        # Shell
    info("USD", "USD", 2.0, 20.0),         # gleiche Währung: nie anfassen
    info("GBp", "XXX", 2.0, 20.0),         # kein Wechselkurs
    info("SEK", "USD", None, 18.0), {},
])
def test_stimmige_oder_unentscheidbare_faelle_bleiben(fall):
    assert rank.waehrung_bereinigt(fall) == fall


def test_hinweis_steht_bei_den_datenfehlern():
    out = datencheck.pruefen(pd.DataFrame([
        {"gross_margin": 0.0, "waehrungsfehler": "Buchwert je Aktie vermutlich in GEL statt GBP"},
        {"gross_margin": 0.4, "waehrungsfehler": ""}, {"gross_margin": 0.4, "waehrungsfehler": None}]))
    assert list(out["datenfehler"]) == ["Buchwert je Aktie vermutlich in GEL statt GBP; Bruttomarge 0 %", "", ""]
