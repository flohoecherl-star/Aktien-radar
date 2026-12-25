"""Messwerte für den Kriterien-Check (Feld kz in ranking.json)."""

import json

import pandas as pd
import pytest

from aktien_radar import db, eignung, rank, web


def _fin(**spalten):
    n = len(next(iter(spalten.values())))
    return pd.DataFrame(spalten, index=pd.to_datetime([f"{2026 - n + i}-12-31" for i in range(n)]))


def test_wachstum_marge_schulden():
    fin = _fin(revenue=[50.0, 100.0, 110.0, 121.0, 133.1], net=[1.0, 10.0, 11.0, 12.0, 20.0], fcf=[1.0, 8.0, 8.0, 8.0, 8.0],
               debt=[0, 0, 0, 0, 60.0], cash=[0, 0, 0, 0, 10.0], ebitda=[9, 9, 9, 9, 25.0])
    a = eignung.aus_abschluss(fin)
    assert a["ug"] == pytest.approx(0.10, abs=1e-3)  # nur die letzten drei Jahre, das fünfte (50) zählt nicht
    assert a["gg"] == pytest.approx(0.26, abs=1e-3) and a["fg"] == pytest.approx(0, abs=1e-3)
    assert a["mg"] == pytest.approx(20 / 133.1) and a["nd"] == pytest.approx(2.0) and a["gj"] == "2025-12-31"


def test_sinnloses_bleibt_leer():
    a = eignung.aus_abschluss(_fin(revenue=[100.0, 110.0, 120.0], net=[-5.0, 1.0, 9.0], debt=[1.0] * 3, cash=[1.0] * 3,
                                   ebitda=[5.0, 5.0, -2.0]))
    assert a["gg"] is None            # Wachstum ab einem Verlustjahr ist nicht berechenbar
    assert a["nd"] is None and a["ev"] == 1  # operativer Verlust: verfehlt, nicht „keine Schulden“
    assert eignung.aus_abschluss(_fin(revenue=[100.0, 200.0]))["ug"] is None  # ein Jahr ist kein Mehrjahres-Wachstum
    bank = eignung.aus_abschluss(_fin(revenue=[1.0] * 3, debt=[9.0] * 3, cash=[1.0] * 3, ebitda=[1.0] * 3), finanzfirma=True)
    assert bank["nd"] is None and bank["fin"] == 1
    leer = eignung.web(pd.DataFrame(), False)
    assert leer == {}


def test_zwei_umsatz_definitionen_und_fehlender_neuester_gewinn():
    nan = float("nan")
    a = eignung.aus_abschluss(_fin(revenue=[100.0, 110.0, 121.0], umsatz_gesamt=[100.0, 110.0, 121.0],
                                   umsatz_operativ=[100.0, 90.0, 81.0], net=[10.0, 22.0, nan]))
    assert a["ug"] == pytest.approx(0.10, abs=1e-3) and a["ug2"] == pytest.approx(-0.10, abs=1e-3)
    assert a["mg"] == pytest.approx(0.2)  # letztes Jahr, für das Umsatz UND Gewinn vorliegen


def test_fehlt_der_gesamtumsatz_zuletzt_zaehlt_der_operative():
    nan = float("nan")
    a = eignung.aus_abschluss(_fin(umsatz_gesamt=[100.0, 110.0, nan, nan], umsatz_operativ=[90.0, 100.0, 110.0, 121.0], net=[9.0, -50.0, 11.0, 12.1]))
    assert a["mg"] == pytest.approx(0.1) and a["gj"] == "2025-12-31"  # nicht die alte Marge des vorletzten gemeinsamen Jahres
    assert a["ug"] == pytest.approx((121 / 90) ** (1 / 3) - 1, abs=1e-3)


def test_unsinniger_gesamtumsatz():
    a = eignung.aus_abschluss(_fin(umsatz_gesamt=[16.0, 18.0, 23.0], umsatz_operativ=[16000.0, 18000.0, 23000.0], net=[300.0, 600.0, -400.0]))
    assert a["mg"] == pytest.approx(-400 / 23000)
    # kleiner Umsatz und großer Verlust in beiden Feldern: echt, bleibt stehen
    assert eignung.aus_abschluss(_fin(umsatz_gesamt=[5.0, 5.0, 5.0], umsatz_operativ=[5.0, 5.0, 5.0], net=[-50.0] * 3))["mg"] == pytest.approx(-10)


def test_umsatzsprung_einer_versicherung_ist_kein_wachstum():
    fin = _fin(umsatz_gesamt=[3.0, 36.0, 34.0, 38.0], net=[1.0] * 4)
    assert eignung.aus_abschluss(fin, finanzfirma=True)["ug"] is None and eignung.aus_abschluss(fin)["ug"] > 1


def test_schuldenfrei_ohne_schuldenangabe():
    nan = float("nan")
    basis = dict(revenue=[100.0] * 3, net=[10.0] * 3)
    a = eignung.aus_abschluss(_fin(**basis, debt=[5.0, nan, nan], cash=[10.0, 50.0, 80.0], ebitda=[20.0] * 3, liab=[30.0, 30.0, 40.0]))
    assert a["nd"] == pytest.approx(-2.0)  # (40 - 80) / 20: selbst alle Verbindlichkeiten zusammen sind gedeckt
    b = eignung.aus_abschluss(_fin(**basis, debt=[nan] * 3, cash=[10.0] * 3, ebitda=[20.0] * 3, liab=[90.0] * 3))
    assert b["nd"] is None  # unbekannt bleibt unbekannt
    c = eignung.aus_abschluss(_fin(**basis, debt=[30.0] * 3, cash=[10.0] * 3, ebitda=[nan] * 3, ebit=[10.0] * 3))
    assert c["nd"] == pytest.approx(2.0) and "ev" not in c


def test_gewinn_und_cashflow_drei_jahre_positiv():
    gut = _fin(revenue=[1.0] * 4, net=[-1.0, 2.0, 3.0, 4.0], fcf=[1.0, 1.0, 1.0, 1.0])
    assert eignung.aus_abschluss(gut)["gp"] == 1  # der Verlust liegt vor den letzten drei Jahren
    schlecht = eignung.aus_abschluss(_fin(revenue=[1.0] * 3, net=[1.0, 2.0, 3.0], fcf=[1.0, -4.0, 1.0]))
    assert schlecht["gp"] == 0 and schlecht["gpj"] == "2024"
    assert "gp" not in eignung.aus_abschluss(_fin(revenue=[1.0] * 2, net=[1.0, 2.0], fcf=[1.0, 1.0]))
    assert "gp" not in eignung.aus_abschluss(gut, finanzfirma=True)


def test_einmalgewinn():
    assert eignung.einmalgewinn(2.6, 38.6)      # letzter Gewinn 15-mal so hoch wie der erwartete
    assert not eignung.einmalgewinn(23.8, 18.1)  # erwarteter Gewinn liegt höher
    assert not eignung.einmalgewinn(None, 20) and not eignung.einmalgewinn(5, float("nan")) and not eignung.einmalgewinn(5, -3)


def test_boersenwert_in_euro_auch_fuer_pence():
    assert eignung.boersenwert_eur(120e9, 1472.0, 16.8, "GBp") == pytest.approx(120 * 16.8 / 14.72)
    assert eignung.boersenwert_eur(75e9, 1014.0, 95.0, "NOK") == pytest.approx(75 * 95 / 1014)
    assert eignung.boersenwert_eur(None, 1.0, 1.0, "EUR") is None


def test_kgv_aus_yahoo_info_london():
    assert rank._kgv({"currency": "GBp", "forwardPE": 28.9, "priceEpsCurrentYear": 3316.4, "trailingPE": 40.8}) == {
        "kgv_erwartet": 28.9, "kgv_laufend": pytest.approx(33.164), "kgv_letzte12": 40.8}
    assert rank._kgv({}) == {"kgv_erwartet": None, "kgv_laufend": None, "kgv_letzte12": None}


def test_ranking_json_enthaelt_messwerte(tmp_path):
    ranked = pd.DataFrame([{"ticker": "AAA", "market": "DE", "sector": "Technology", "rang": 1, "score": 80.0,
                            "daten_luecken": 0, "revenue_growth": 0.073, "kgv_erwartet": 30.0, "kgv_letzte12": 10.0,
                            "market_cap": 5e9, "kurs": 50.0, "kurs_eur": 50.0, "waehrung": "EUR"}])
    fin = _fin(revenue=[100.0, 110.0, 121.0], net=[10.0, 11.0, 12.1])
    with db.connect(tmp_path / "t.db") as conn:
        db.save_ranking(conn, "2026-12-22", ranked)
        zeile = web.ranking_rows(conn, "2026-12-22", {}, {})[0]
        assert zeile["kz"] == {"uq": 7.3, "kn": 30.0, "ka": 10.0, "mc": 5.0, "eg": 1}  # ohne Abschlüsse: Lücken fehlen
        conn.execute("CREATE TABLE bilanz_cache (ticker TEXT, market TEXT, industry TEXT, daten TEXT)")
        conn.execute("INSERT INTO bilanz_cache VALUES ('AAA','DE','Software',?)", (fin.to_json(date_format="iso"),))
        kz = web.ranking_rows(conn, "2026-12-22", {}, {})[0]["kz"]
    assert kz["ug"] == pytest.approx(10, abs=0.1) and kz["mg"] == 10.0 and kz["gj"] == "2025-12-31"
    json.dumps(kz, allow_nan=False)


def test_kgv_mit_zwei_waehrungen():
    assert rank.kgv_in_einer_waehrung(338.0, 0.089, 20.4) == pytest.approx(30.1, abs=0.1)
    assert rank.kgv_in_einer_waehrung(29.5, 0.134, 26.5) == 29.5  # hier rechnet Yahoo schon richtig
    assert rank.kgv_in_einer_waehrung(20.0, 1.28, None) == pytest.approx(25.6)
    assert rank.kgv_in_einer_waehrung(20.0, None, 15.0) is None


def test_gewinnschaetzung_nach_split():
    f = eignung.schaetzung_unplausibel
    assert f(24.1, 22.6, 2.1) and f(32.2, None, 3.8)
    assert not f(24.9, 60.1, 5.2)   # schwankendes Projektgeschäft: laufendes und letztes Jahr widersprechen sich selbst
    assert not f(690.0, 518.0, 47.7) and not f(None, 881.0, 17.0) and not f(20.0, 18.0, 6.0)
    k = eignung.web(pd.DataFrame(), False, kgv_neu=2.1, kgv_lfd=22.6, kgv_alt=24.1)
    assert "kn" not in k and k["knx"] == 1 and k["ka"] == 24.1


def test_umsatz_im_letzten_geschaeftsjahr():
    assert eignung.web(_fin(revenue=[80.0, 100.0, 95.0], net=[5.0] * 3), False)["u1"] == -5.0
    assert "u1" not in eignung.web(_fin(revenue=[80.0, 100.0, 95.0], net=[5.0] * 3), True)  # Bank oder Versicherer
    assert "u1" not in eignung.web(_fin(revenue=[80.0, 100.0, -20.0], net=[5.0] * 3), False)  # Beteiligungsfirma mit negativem „Umsatz“


def test_erwarteter_gewinn_nach_aktiensplit():
    from datetime import date, datetime, timezone
    from aktien_radar.rank import split_bereinigt
    heute = date(2026, 12, 25)
    tag = datetime(2026, 11, 19, tzinfo=timezone.utc).timestamp()
    alt = {"lastSplitFactor": "5:1", "lastSplitDate": tag, "forwardEps": 100.0, "forwardPE": 8.0, "trailingEps": 24.0}
    neu = split_bereinigt(alt, heute)
    assert (neu["forwardEps"], neu["forwardPE"]) == (20.0, 40.0)
    # schon richtig, kein Split, langer her, Gewinn unbekannt oder null: nichts ändern
    for aenderung in ({"forwardEps": 26.0}, {"epsCurrentYear": 90.0}, {"lastSplitFactor": None}, {"lastSplitFactor": "1272:1000"},
                      {"lastSplitDate": tag - 500 * 86400}, {"trailingEps": None}, {"trailingEps": 0}, {"trailingEps": -3.0}):
        fall = {**alt, **aenderung}
        assert split_bereinigt(fall, heute) == fall, aenderung
