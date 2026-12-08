import json
from datetime import date

import numpy as np
import pandas as pd
import pytest

from aktien_radar import db, depot
from aktien_radar.depot import (START, Ergebnis, benchmark_reihe, berechnen, bereinigen, in_euro, kennzahlen,
                                max_rueckgang, regime_vor, signale_aktualisieren, simulieren)
from aktien_radar.strategien import regime_verlauf

TAGE = pd.bdate_range("2026-12-08", periods=40)


def _kurse(**reihen):
    return pd.DataFrame({k: np.asarray(v, float) for k, v in reihen.items()}, index=TAGE[:len(next(iter(reihen.values())))])


def test_start_gleichgewichtet_mit_kosten():
    k = _kurse(A=[100, 110], B=[100, 100], C=[100, 90], D=[50, 50], E=[10, 10])
    res = simulieren([{"datum": "2026-12-08", "tickers": list("ABCDE"), "regime": 1}], k, spread_bps=10, gebuehr=1)
    # je 2.000 € Einsatz, Kosten 2 € Spread + 1 € Gebühr
    assert res.kosten == pytest.approx(15)
    assert res.orders == 5
    assert res.werte.iloc[0] == pytest.approx(10_000 - 15)
    je = 2000 - 3
    assert res.werte.iloc[1] == pytest.approx(je * (1.1 + 1 + 0.9 + 1 + 1))
    assert {x["kauf_datum"] for x in res.bestand.values()} == {"2026-12-08"}


def test_wechsel_verkauft_nur_aussteiger_und_verteilt_auf_neueinsteiger():
    k = _kurse(A=[100, 100, 200, 200], B=[100, 100, 100, 100], F=[100, 100, 100, 50], G=[100, 100, 100, 100])
    sig = [{"datum": "2026-12-08", "tickers": ["A", "B"], "regime": 1},
           {"datum": "2026-12-10", "tickers": ["A", "F", "G"], "regime": 1}]
    res = simulieren(sig, k, spread_bps=0, gebuehr=0)
    w = res.wechsel[-1]
    assert w["verkauf"] == ["B"] and w["kauf"] == ["F", "G"]
    # A bleibt unverändert (10.000 € Start), B (5.000 €) wird auf F und G verteilt
    assert res.bestand["A"]["wert"] == pytest.approx(10_000)
    assert res.bestand["F"]["kauf_wert"] == pytest.approx(2_500)
    assert res.werte.iloc[-1] == pytest.approx(10_000 + 1_250 + 2_500)
    assert res.umsatz_verkauf == pytest.approx(5_000)


def test_kauf_zum_schlusskurs_des_lauftags_ohne_blick_zurueck():
    # Signal am Samstag: ausgeführt am Montag, der Kurssprung vom Freitag zählt nicht
    k = pd.DataFrame({"A": [100.0, 200.0, 220.0]}, index=pd.to_datetime(["2026-12-11", "2026-12-14", "2026-12-15"]))
    res = simulieren([{"datum": "2026-12-12", "tickers": ["A"], "regime": 1}], k, spread_bps=0, gebuehr=0)
    assert res.werte.index[0] == pd.Timestamp("2026-12-14")
    assert res.werte.iloc[-1] == pytest.approx(10_000 * 1.1)


def test_signal_ohne_schlusskurs_bleibt_offen():
    k = _kurse(A=[100, 101, 102])
    sig = [{"datum": "2026-12-08", "tickers": ["A"], "regime": 1},
           {"datum": "2026-12-14", "tickers": ["B"], "regime": 1}]  # Lauftag heute: noch kein Schlusskurs
    res = simulieren(sig, k, spread_bps=0, gebuehr=0)
    assert res.offen["tickers"] == ["B"]
    assert list(res.bestand) == ["A"]


def test_kasse_regel_verkauft_bei_negativem_regime_und_steigt_wieder_ein():
    k = _kurse(A=[100, 100, 50, 50, 60, 66])
    sig = [{"datum": "2026-12-08", "tickers": ["A"], "regime": 1},
           {"datum": "2026-12-09", "tickers": ["A"], "regime": 0},
           {"datum": "2026-12-14", "tickers": ["A"], "regime": 1}]
    voll = simulieren(sig, k, "voll", spread_bps=0, gebuehr=0)
    regel = simulieren(sig, k, "regel", spread_bps=0, gebuehr=0)
    assert voll.werte.iloc[-1] == pytest.approx(6_600)
    # Regel: Verkauf am 9.12. zu 100, Kasse bis 14.12., dann Kauf zu 60 und +10 %
    assert regel.werte.iloc[2] == pytest.approx(10_000)
    assert regel.werte.iloc[-1] == pytest.approx(11_000)
    assert [w["kasse"] for w in regel.wechsel] == [False, True, False]
    # unbekanntes Regime ändert nichts
    unbekannt = simulieren([{**s, "regime": None} for s in sig], k, "regel", spread_bps=0, gebuehr=0)
    assert unbekannt.werte.iloc[-1] == pytest.approx(6_600)


def test_wert_ohne_kurs_wird_nicht_gekauft_geld_bleibt_kasse():
    k = _kurse(A=[100, 100], B=[np.nan, np.nan])
    res = simulieren([{"datum": "2026-12-08", "tickers": ["A", "B"], "regime": 1}], k, spread_bps=0, gebuehr=0)
    assert list(res.bestand) == ["A"] and res.wechsel[0]["ohne_kurs"] == ["B"]


def test_kennzahlen_und_rueckgang():
    w = pd.Series([10_000, 11_000, 8_800, 9_900], index=TAGE[:4])
    b = pd.Series([10_000, 10_100, 10_200, 10_300], index=TAGE[:4])
    k = kennzahlen(w, b, Ergebnis(werte=w, kosten=15, orders=5))
    assert max_rueckgang(w) == pytest.approx(-0.2)
    assert k["rendite"] == pytest.approx(-0.01) and k["bench_rendite"] == pytest.approx(0.03)
    assert k["vorsprung"] == pytest.approx(-0.04)
    assert "t_wert" not in k and k["tage"] == 3  # zu kurz für Statistik
    rng = np.random.default_rng(1)
    lang = pd.Series(10_000 * np.cumprod(1 + rng.normal(0, 0.015, 60)), index=pd.bdate_range("2026-12-08", periods=60))
    bl = pd.Series(10_000 * np.cumprod(1 + rng.normal(0, 0.01, 60)), index=lang.index)
    k2 = kennzahlen(lang, bl, Ergebnis(werte=lang))
    assert k2["te_pa"] > 0.1 and k2["jahre_noetig"] > 30  # 5-Aktien-Depot: Jahrzehnte für 3 % Vorsprung


def test_benchmark_gleiche_teile_ab_kauftag():
    k = _kurse(X=[100, 110, 121], Y=[10, 10, 10])
    b = benchmark_reihe(k, TAGE[1], TAGE[:3])
    assert b.iloc[0] == pytest.approx(10_000) and b.iloc[-1] == pytest.approx(10_000 * (1.1 + 1) / 2)


def test_euro_umrechnung_und_nur_abgeschlossene_tage():
    roh = pd.DataFrame({"SPY": [100.0, 100.0, 105.0]}, index=pd.to_datetime(["2026-12-08", "2026-12-09", "2026-12-10"]))
    p = bereinigen(roh, date(2026, 12, 10))  # 10.12. ist der Lauftag: Zwischenkurs, fällt weg
    assert list(p.index.strftime("%d")) == ["08", "09"]
    fx = pd.DataFrame({"USD": [1.0, 1.25]}, index=pd.to_datetime(["2026-12-08", "2026-12-09"]))  # Dollar je Euro
    eur, fehlt = in_euro(p, {"SPY": "USD"}, fx)
    assert eur["SPY"].tolist() == pytest.approx([100, 80])  # Dollar steigt nicht, Euro steigt: in Euro -20 %
    _, fehlt = in_euro(p, {"SPY": "USD"}, pd.DataFrame())
    assert fehlt == ["USD"]


def test_regime_verlauf_folgt_markt():
    idx = pd.bdate_range("2025-01-01", periods=300)
    steigt = pd.DataFrame({f"A{i}": np.linspace(100, 200, 300) for i in range(3)}, index=idx)
    assert regime_verlauf(steigt, 5)["ueber"].all()
    faellt = pd.DataFrame({f"A{i}": np.r_[np.linspace(100, 200, 250), np.linspace(200, 120, 50)] for i in range(3)}, index=idx)
    r = regime_verlauf(faellt, 5)
    assert not r["ueber"].any() and (r["abstand"] < 0).all()


def _ranking(conn, datum, tickers_je_markt):
    rows = []
    for m, ts in tickers_je_markt.items():
        for i, t in enumerate(ts, 1):
            rows.append({"ticker": t, "market": m, "sector": f"S{i}", "daten_luecken": 0, "rang": i,
                         "rang_ausgewogen": i, "rang_offensiv": i, "score": 100 - i,
                         "score_ausgewogen": 100 - i, "score_offensiv": 100 - i})
    db.save_ranking(conn, datum, pd.DataFrame(rows))


def test_kaufliste_wird_festgeschrieben_und_nachgetragen(tmp_path):
    with db.connect(tmp_path / "d.db") as conn:
        _ranking(conn, "2026-12-04", {"DE": list("ABCDEF")})  # vor dem Start: zählt nicht
        _ranking(conn, "2026-12-08", {"DE": list("ABCDEF")})
        conn.execute("INSERT INTO markt_regime VALUES ('2026-12-07','DE',1,0.01)")
        # erster Lauf mit Depot-Code erst am 14.12.: der 8.12. wird aus der gespeicherten Rangliste nachgetragen
        _ranking(conn, "2026-12-14", {"DE": list("GABCDE")})
        conn.execute("INSERT INTO markt_regime VALUES ('2026-12-11','DE',0,-0.01)")
        conn.execute("INSERT INTO markt_regime VALUES ('2026-12-14','DE',1,0.01)")  # Zwischenstand des Lauftags
        assert signale_aktualisieren(conn, date(2026, 12, 14)) == 6
        sig = depot.signale_laden(conn)
        aus = sig[sig["profil"] == "ausgewogen"].set_index("datum")
        assert aus.loc["2026-12-08", "tickers"] == "A,B,C,D,E"
        assert aus.loc["2026-12-08", "regime"] == 1
        assert aus.loc["2026-12-14", "regime"] == 0  # nur Tage vor dem Lauftag
        assert START.isoformat() == "2026-12-08" and "2026-12-04" not in set(sig["datum"])
        # Rangliste des 8.12. ändert sich nachträglich: Kaufliste bleibt eingefroren
        _ranking(conn, "2026-12-08", {"DE": list("ZYXWV")})
        signale_aktualisieren(conn, date(2026, 12, 15))
        aus = depot.signale_laden(conn).query("profil == 'ausgewogen'").set_index("datum")
        assert aus.loc["2026-12-08", "tickers"] == "A,B,C,D,E"
        # am Lauftag selbst darf ein zweiter Lauf die Liste ersetzen
        _ranking(conn, "2026-12-15", {"DE": list("ABCDE")})
        signale_aktualisieren(conn, date(2026, 12, 15))
        _ranking(conn, "2026-12-15", {"DE": list("QBCDE")})
        signale_aktualisieren(conn, date(2026, 12, 15))
        aus = depot.signale_laden(conn).query("profil == 'ausgewogen'").set_index("datum")
        assert aus.loc["2026-12-15", "tickers"].startswith("Q")


def test_regime_zu_alt_gilt_als_unbekannt(tmp_path):
    with db.connect(tmp_path / "r.db") as conn:
        conn.execute("INSERT INTO markt_regime VALUES ('2026-11-20','US',1,0.02)")
        assert regime_vor(conn, "US", "2026-12-14") == (None, "2026-11-20")
        assert regime_vor(conn, "EU", "2026-12-14") == (None, None)


def test_berechnen_json_und_briefing(tmp_path, monkeypatch):
    sig = pd.DataFrame([
        {"datum": "2026-12-08", "profil": p, "market": m, "tickers": "MRK,B", "regime": 1, "regime_stand": "2026-12-07"}
        for m in ("DE", "US") for p in ("defensiv", "ausgewogen", "offensiv")])
    n = 25
    kurse = pd.DataFrame({"DE:MRK": np.linspace(100, 120, n), "DE:B": np.linspace(100, 90, n),
                          "US:MRK": np.linspace(100, 100, n), "US:B": np.linspace(100, 110, n)}, index=TAGE[:n])
    bench = {"DE": pd.DataFrame({"^GDAXI": np.linspace(100, 105, n)}, index=TAGE[:n]),
             "US": pd.DataFrame({"SPY": np.linspace(100, 100, n)}, index=TAGE[:n])}
    d = berechnen(sig, kurse, bench, {("MRK", "DE"): "Merck KGaA", ("MRK", "US"): "Merck & Co"}, date(2027, 1, 20))
    de = d["maerkte"]["DE"]["profile"]["ausgewogen"]
    us = d["maerkte"]["US"]["profile"]["ausgewogen"]
    name = lambda p, t: next(b["n"] for b in p["bestand"] if b["t"] == t)  # noqa: E731
    assert name(de, "MRK") == "Merck KGaA" and name(us, "MRK") == "Merck & Co"  # gleiches Kürzel, anderer Markt
    assert next(b for b in de["bestand"] if b["t"] == "MRK")["rendite"] > 0.15
    v = de["varianten"]["voll"]
    assert v["w"][0] < 100 and v["tage"] == n - 1 and "t_wert" in v
    assert d["maerkte"]["DE"]["bench"][-1] == pytest.approx(105)
    json.dumps(d, allow_nan=False)  # gültiges JSON für die Seite

    path = tmp_path / "depot.json"
    path.write_text(json.dumps(d), encoding="utf-8")
    monkeypatch.setattr(depot, "WEB_PATH", path)
    lines = depot.briefing_lines("ausgewogen")
    assert lines[0].startswith("## Top-5-Depot") and any("Ausgewogen (Briefing)" in x for x in lines)
    assert any("Merck KGaA (MRK)" in x for x in lines)
    monkeypatch.setattr(depot, "WEB_PATH", tmp_path / "fehlt.json")
    assert depot.briefing_lines("ausgewogen") == []


def test_run_ohne_netz(tmp_path, monkeypatch):
    _orig = db.connect
    monkeypatch.setattr(depot.db, "connect", lambda: _orig(tmp_path / "x.db"))
    monkeypatch.setattr(depot, "WEB_PATH", tmp_path / "web" / "depot.json")
    monkeypatch.setattr("aktien_radar.universe.load_universe", lambda: [])
    with _orig(tmp_path / "x.db") as conn:
        _ranking(conn, "2026-12-08", {"DE": list("ABCDE")})
    n = 5
    kurse = pd.DataFrame({f"DE:{t}": np.linspace(100, 105, n) for t in "ABCDE"}, index=TAGE[:n])
    monkeypatch.setattr(depot, "kurse_laden", lambda s, h: (kurse, {"DE": pd.DataFrame({"^GDAXI": [1, 1, 1, 1, 1.0]}, index=TAGE[:n])}, []))
    assert depot.run(date(2026, 12, 15)) == 0
    d = json.loads((tmp_path / "web" / "depot.json").read_text(encoding="utf-8"))
    assert d["start"] == "2026-12-08" and d["maerkte"]["DE"]["profile"]["ausgewogen"]["varianten"]["voll"]["rendite"] > 0.04
    with _orig(tmp_path / "x.db") as conn:
        assert conn.execute("SELECT COUNT(*) FROM depot_stand").fetchone()[0] == 6
