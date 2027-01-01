"""Gewinn der Aktionäre, Umsatz der Versorger und Firmen mit neuer SEC-Nummer. Alle Werte erfunden."""
from datetime import date

from aktien_radar import db, gegenprobe, sec8k, zahlen
from aktien_radar import secdaten as sec


def _g(**felder):
    """{Feld: {Jahr: Wert}} im Format von secdaten.kuerzen."""
    return {k: {"USD": [[f"{j}-01-01", f"{j}-12-31", w, f"{j + 1}-02-10", "10-K", "a"] for j, w in v.items()]} for k, v in felder.items()}


def test_anteil_der_mitbesitzer_zaehlt_nicht_zum_gewinn():
    g = _g(ProfitLoss={2024: 400, 2025: 500}, NetIncomeLossAttributableToNoncontrollingInterest={2024: -150, 2025: 200},
           NetIncomeLossAvailableToCommonStockholdersBasic={2024: 250, 2025: 290})
    assert sec.gewinn_eigner(g) == {"2024-12-31": 250, "2025-12-31": 300}  # 2024 meldet die Firma den Anteil mit Minus; 2025 gehen 10 an Vorzugsaktien


def test_gewinn_je_nach_dem_was_gemeldet_ist():
    assert sec.gewinn_eigner(_g(NetIncomeLoss={2025: 7}, ProfitLoss={2025: 9})) == {"2025-12-31": 7}
    assert sec.gewinn_eigner(_g(ProfitLoss={2025: 9})) == {"2025-12-31": 9}
    assert sec.gewinn_eigner(_g(ProfitLoss={2025: 9}, NetIncomeLossAvailableToCommonStockholdersBasic={2025: 6})) == {"2025-12-31": 6}
    assert sec.gewinn_eigner(_g(ProfitLoss={2025: 9}, MinorityInterestInNetIncomeLossOfConsolidatedEntities={2025: 2})) == {"2025-12-31": 7}
    assert sec.gewinn_eigner(_g(NetIncomeLossAvailableToCommonStockholdersBasic={2025: 6})) == {"2025-12-31": 6}


def test_umsatz_der_versorger_und_bauausgaben():
    g = _g(RegulatedAndUnregulatedOperatingRevenue={2025: 1000}, RevenueFromContractWithCustomerExcludingAssessedTax={2025: 900}, NetIncomeLoss={2025: 100},
           NetCashProvidedByUsedInOperatingActivities={2025: 300}, PaymentsToAcquireProductiveAssets={2025: 50}, PaymentsForConstructionInProcess={2025: 400})
    assert zahlen.sec_jahre(g)["2025-12-31"] == {"u": 1000, "v": 900, "g": 100, "f": -150, "x": 1.0}
    g["PaymentsForConstructionInProcess"]["USD"][0][2] = 40  # kleiner als der Hauptposten: kann ein Teil davon sein
    assert zahlen.sec_jahre(g)["2025-12-31"]["f"] == 250


def test_umsatz_nach_abzug_durchgereichter_geschaefte():
    g = _g(RevenueFromContractWithCustomerExcludingAssessedTax={2025: 149}, Revenues={2025: 120}, NetIncomeLoss={2025: 24})
    assert zahlen.sec_jahre(g)["2025-12-31"]["v"] == 120


def test_zweiter_umsatzposten_nur_in_einem_jahr():
    s = {f"{j}-12-31": {"u": 100.0, "g": 1.0, "f": 1.0} for j in (2022, 2023, 2024)} | {"2025-12-31": {"u": 120.0, "v": 100.0, "g": 1.0, "f": 1.0}}
    x = gegenprobe.pruefen({"gj": "2025-12-31", "ug": 0.0}, s, {e: 100.0 for e in s})
    assert x["ug"] == 0.0 and "ab" not in x


def test_kleiner_nebenposten_ist_kein_umsatz():
    s = {f"{j}-12-31": {"u": 2.0 + j - 2022, "g": 1.0, "f": 1.0} for j in range(2022, 2026)}
    x = gegenprobe.pruefen({"gj": "2025-12-31", "ug": 3.0, "mg": 10.0, "ni3": 1}, s, {e: 1500.0 for e in s})
    assert x == {"e": "2025-12-31", "ni3": 1}


def test_zwei_nummern_einer_firma():
    a, n = {"g": _g(Revenues={2023: 1, 2024: 2}), "dei": {}, "q": {}}, {"g": _g(Revenues={2025: 3}), "dei": {}, "q": {"x": 1}}
    d = sec.verbinden(n, a)
    assert [z[2] for z in d["g"]["Revenues"]["USD"]] == [1, 2, 3] and d["q"] == {"x": 1}
    assert sec.verbinden(None, a) is a and sec.verbinden(n, None) is n and sec.verbinden(None, None) is None


def test_fehlende_us_firmen_werden_nachgeholt(tmp_path, monkeypatch):
    heute, gefragt = date(2026, 12, 28), []
    def laden(ciks):
        gefragt.extend(ciks)
        return {c: {"g": _g(Revenues={2024: c, 2025: c}), "dei": {}} for c in ciks if c != 9}
    monkeypatch.setattr(zahlen.sec, "laden", laden)
    monkeypatch.setattr(sec8k, "user_agent", lambda: "Test test@beispiel.de")
    monkeypatch.setattr(sec8k.SecClient, "ciks", lambda self: {"NEU": 5, "DA": 6, "ALTE-B": 7, "LEER": 9, "XOM": 8})
    monkeypatch.setattr(zahlen, "DATA_DIR", tmp_path)
    with db.connect(tmp_path / "t.db") as conn:
        zahlen.sec_ablegen(conn, {"DA": {"g": _g(Revenues={2025: 1})}}, heute)
        assert zahlen.sec_nachholen(conn, ["NEU", "DA", "ALTE.B", "LEER", "UNBEKANNT", "XOM"], heute) == 3
        assert gefragt == [5, 7, 9, 8, 34088]
        assert {r["ticker"] for r in conn.execute("SELECT ticker FROM sec_jahre")} == {"NEU", "DA", "ALTE.B", "XOM"}
        monkeypatch.setattr(sec8k, "user_agent", lambda: None)
        assert zahlen.sec_nachholen(conn, ["NEU2"], heute) == 0


def _q(*berichte):
    """berichte: (eingereicht, {Ende: Umsatz})"""
    return [[None, e, w, ein] for ein, b in berichte for e, w in b.items()]


def test_neuestes_quartal_aus_demselben_bericht():
    # Der Vergleichswert 90 aus dem neuen Bericht zählt, nicht die 100 von damals (Firmenteil verkauft)
    d = {"g": {}, "q": {"Revenues": _q(("2025-11-01", {"2025-09-30": 100.0, "2024-09-30": 80.0}), ("2026-11-01", {"2026-09-30": 99.0, "2025-09-30": 90.0}))}}
    assert zahlen.sec_quartal(d) == {"e": "2026-09-30", "w": [[10.0, 99.0]]}
    assert zahlen.sec_quartal({"g": {}, "q": {}}) is None


def test_viertes_quartal_aus_dem_jahr():
    q = [(f"{j}-{m + 1:02d}-20", {f"{j}-{m:02d}-28": w}) for j, w in ((2024, 10.0), (2025, 20.0)) for m in (3, 6, 9)]
    d = {"g": _g(Revenues={2024: 50, 2025: 90}), "q": {"Revenues": _q(*q)}}
    assert zahlen.sec_quartal(d) == {"e": "2025-12-31", "w": [[50.0, 30.0]], "4": 1}


def test_gegenprobe_des_quartals():
    s = {"e": "2026-09-30", "w": [[12.0, 30.0], [10.4, 28.0]]}
    assert gegenprobe.quartal(10.0, s, "2026-12-28", 100.0) == {"uq": 10.4, "uqe": "2026-09-30"}
    assert gegenprobe.quartal(20.0, s, "2026-12-28", 100.0) == {"uq": 12.0, "uqe": "2026-09-30", "uqab": 1}
    assert gegenprobe.quartal(20.0, s, "2027-01-25", 100.0) == {}  # Yahoo kann schon das nächste Quartal nennen
    assert gegenprobe.quartal(20.0, {**s, "4": 1}, "2026-12-28", 100.0) == {}
    assert gegenprobe.quartal(20.0, s, "2026-12-28", 1000.0) == {}  # nur ein Nebenposten
    assert gegenprobe.quartal(None, s, "2026-12-28", 100.0) == {} == gegenprobe.quartal(1.0, None, "2026-12-28", 100.0)


def test_falsches_quartal_in_yahoos_tabelle_wird_berichtigt():
    s, uy = {"e": "2026-08-31", "w": [[10.9, 3.0]]}, [["2026-08-31", -15.6], ["2026-05-31", 8.9]]
    assert gegenprobe.quartalsreihe(uy, s, 12.0) == [["2026-08-31", 10.9], ["2026-05-31", 8.9]]
    assert gegenprobe.quartalsreihe([["2026-08-31", 8.0]], s, 12.0) is None  # nah genug
    assert gegenprobe.quartalsreihe(uy, {**s, "e": "2026-05-31"}, 12.0) is None  # anderes Quartal
    assert gegenprobe.quartalsreihe(uy, {**s, "4": 1}, 12.0) is None
    assert gegenprobe.quartalsreihe(uy, s, 100.0) is None  # nur ein Nebenposten
    assert gegenprobe.quartalsreihe(None, s, 12.0) is None


def test_quartalsumsatz_aus_dem_bericht_nur_wenn_er_besser_passt():
    q = {"2025-08-31": 27.0, "2025-11-30": 28.0, "2026-02-28": 28.4, "2026-05-31": 29.0, "2026-08-31": 23.0}
    s = {"e": "2026-08-31", "w": [[10.9, 30.1]]}
    assert zahlen.quartal_berichtigen(q, s)["2026-08-31"] == 30.1
    assert zahlen.quartal_berichtigen(q, {**s, "w": [[1.0, 9.0]]}) == q  # Nebenposten
    assert zahlen.quartal_berichtigen({**q, "2026-08-31": 30.0}, s)["2026-08-31"] == 30.0
    assert zahlen.quartal_berichtigen(q, None) is q


def test_unmoeglicher_minusumsatz_faellt_weg():
    from aktien_radar.meine import ohne_jahreswerte
    q = {"2025-09-30": 30.0, "2025-12-31": -18.0, "2026-03-31": 17.0, "2026-06-30": 18.0}
    assert "2025-12-31" not in ohne_jahreswerte(q, {})
    assert ohne_jahreswerte({**q, "2025-12-31": -5.0}, {})["2025-12-31"] == -5.0  # Beteiligungsfirma
