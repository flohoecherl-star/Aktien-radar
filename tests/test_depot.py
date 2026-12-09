import json
import sqlite3
from datetime import date

import numpy as np
import pandas as pd
import pytest

from aktien_radar import db, depot
from aktien_radar.depot import (Ergebnis, berechnen, bereinigen, etf_nach_steuer, gehalten, gleichgewichtet,
                                in_euro, kasse_flags, kennzahlen, max_rueckgang, regime_vor, signale_aktualisieren,
                                simulieren, statistik, wochen_erste)
from aktien_radar.strategien import regime_verlauf

TAGE = pd.bdate_range("2026-12-08", periods=400)


def _kurse(**reihen):
    n = len(next(iter(reihen.values())))
    return pd.DataFrame({k: np.asarray(v, float) for k, v in reihen.items()}, index=TAGE[:n])


def _sig(datum, top, liste=None, **kw):
    return {"datum": datum, "tickers": list(top), "liste": list(liste or top), **kw}


def test_start_gleichgewichtet_mit_kosten():
    k = _kurse(A=[100, 110], B=[100, 100], C=[100, 90], D=[50, 50], E=[10, 10])
    res = simulieren([_sig("2026-12-08", "ABCDE")], k, spread_bps=10, gebuehr=1)
    assert res.kosten == pytest.approx(15) and res.orders == 5  # je 2.000 €: 2 € Spread + 1 € Gebühr
    assert res.werte.iloc[0] == pytest.approx(10_000 - 15)
    assert res.werte.iloc[1] == pytest.approx((2000 - 3) * (1.1 + 1 + 0.9 + 1 + 1))


def test_haltepuffer_haelt_bis_rang_15_ohne_puffer_wird_getauscht():
    k = _kurse(**{x: [100, 100, 100] for x in "ABCDEFG"})
    sig = [_sig("2026-12-08", "ABCDE"),
           _sig("2026-12-09", "ABCDF", liste="ABCDF" + "GHIJKLMNO" + "E")]  # E rutscht auf Rang 15
    mit = simulieren(sig, k, puffer=15, spread_bps=0, gebuehr=0)
    ohne = simulieren(sig, k, puffer=None, spread_bps=0, gebuehr=0)
    assert set(mit.bestand) == set("ABCDE") and mit.wechsel[-1]["verkauf"] == []
    assert set(ohne.bestand) == set("ABCDF") and ohne.wechsel[-1]["verkauf"] == ["E"]
    # fällt E über Rang 15 hinaus, wird es auch mit Puffer verkauft und der beste freie Top-5-Wert gekauft
    sig.append(_sig("2026-12-10", "ABCDF", liste="ABCDF" + "GHIJKLMNOP"))
    mit = simulieren(sig, k, puffer=15, spread_bps=0, gebuehr=0)
    assert mit.wechsel[-1]["verkauf"] == ["E"] and mit.wechsel[-1]["kauf"] == ["F"]


def test_freie_plaetze_gehen_an_die_besten_top5():
    k = _kurse(**{x: [100, 100, 200, 200] for x in "ABCDEFG"})
    sig = [_sig("2026-12-08", "AB"), _sig("2026-12-10", "AFG", liste="AFG")]
    res = simulieren(sig, k, puffer=15, spread_bps=0, gebuehr=0)
    w = res.wechsel[-1]
    assert w["verkauf"] == ["B"] and w["kauf"] == ["F", "G"]
    assert res.bestand["A"]["wert"] == pytest.approx(10_000)        # A bleibt, wird nicht neu gewichtet
    assert res.bestand["F"]["kauf_wert"] == pytest.approx(5_000)     # B (10.000 € nach +100 %) geteilt


def test_kauf_zum_schlusskurs_des_lauftags_und_offene_liste():
    k = pd.DataFrame({"A": [100.0, 200.0, 220.0]}, index=pd.to_datetime(["2026-12-11", "2026-12-14", "2026-12-15"]))
    res = simulieren([_sig("2026-12-12", "A"), _sig("2026-12-16", "B")], k, spread_bps=0, gebuehr=0)
    assert res.werte.index[0] == pd.Timestamp("2026-12-14")          # Sprung vom Freitag zählt nicht
    assert res.werte.iloc[-1] == pytest.approx(11_000)
    assert res.offen["tickers"] == ["B"]                             # Kauftag ohne Schlusskurs


def test_kasse_regel_mit_band_und_verzinster_kasse():
    flags = kasse_flags([{"regime_abstand": 0.01}, {"regime_abstand": -0.02}, {"regime_abstand": -0.04},
                         {"regime_abstand": 0.02}, {"regime_abstand": None}, {"regime_abstand": 0.05}])
    assert flags == [False, False, True, True, True, False]  # erst unter -3 % raus, erst über +3 % wieder rein
    k = _kurse(A=[100, 100, 50, 50, 60, 66])
    kasse = pd.Series([100, 100, 100, 101, 101, 101], index=TAGE[:6], dtype=float)
    sig = [_sig("2026-12-08", "A", kasse=False), _sig("2026-12-09", "A", kasse=True), _sig("2026-12-14", "A", kasse=False)]
    res = simulieren(sig, k, kasse_regel=True, spread_bps=0, gebuehr=0, kasse_kurs=kasse)
    assert res.werte.iloc[3] == pytest.approx(10_100)  # Kasse wächst mit dem Geldmarkt-ETF
    assert res.werte.iloc[-1] == pytest.approx(10_100 * 1.1)
    assert [w["kasse"] for w in res.wechsel] == [False, True, False]


def test_steuer_schattenkonto_mit_verlusttopf():
    k = _kurse(A=[100, 50, 50], B=[100, 100, 300], C=[100, 100, 100])
    sig = [_sig("2026-12-08", "AB"), _sig("2026-12-09", "BC", liste="BC"), _sig("2026-12-10", "C", liste="C")]
    res = simulieren(sig, k, puffer=15, steuer=True, spread_bps=0, gebuehr=0)
    # A: -2.500 € Verlust in den Topf; B: +10.000 € Gewinn, davon 7.500 € steuerpflichtig
    assert res.steuer == pytest.approx(0.26375 * 7_500)
    assert res.verlusttopf == pytest.approx(0)
    assert res.werte.iloc[-1] == pytest.approx(2_500 + 15_000 - 0.26375 * 7_500)
    assert etf_nach_steuer(12_000) == pytest.approx(12_000 - 0.26375 * 0.7 * 2_000)


def test_wert_nach_steuer_bei_verkauf_heute():
    k = _kurse(A=[100, 120])
    res = simulieren([_sig("2026-12-08", "A")], k, steuer=True, spread_bps=0, gebuehr=0)
    assert res.wert_nach_steuer() == pytest.approx(12_000 - 0.26375 * 2_000)


def test_gleichgewichteter_markt_woechentlich_neu_gewichtet():
    idx = pd.bdate_range("2026-12-07", periods=10)  # Mo 7.12. bis Fr 18.12.
    k = pd.DataFrame({"A": [100, 125, 150, 175, 200, 200, 200, 200, 200, 400], "B": [100] * 10}, index=idx, dtype=float)
    m = gleichgewichtet(k, idx, idx[0])
    assert m.iloc[4] == pytest.approx(15_000)                        # Freitag Woche 1: (2 + 1) / 2
    assert m.iloc[5] == pytest.approx(15_000)                        # Montag: neu gleich gewichtet
    assert m.iloc[-1] == pytest.approx(15_000 * (2 + 1) / 2)         # A verdoppelt sich in Woche 2 nochmals


def test_vergleich_gehalten_und_kennzahlen():
    k = _kurse(X=[100, 110, 121], Y=[10, 10, 10])
    b = gehalten(k, TAGE[1], TAGE[:3])
    assert b.iloc[0] == pytest.approx(10_000) and b.iloc[-1] == pytest.approx(10_000 * (1.1 + 1) / 2)
    w = pd.Series([10_000, 11_000, 8_800, 9_900], index=TAGE[:4])
    m = pd.Series([10_000, 10_100, 10_200, 10_300], index=TAGE[:4])
    kz = kennzahlen(Ergebnis(werte=w, kosten=15, orders=5), m, m, m, gebuehr=1.0)
    assert max_rueckgang(w) == pytest.approx(-0.2)
    assert kz["vorsprung"] == pytest.approx(-0.04) and kz["kosten_test"] == pytest.approx(20)
    assert kz["te_annahme"] is True and "t_wert" not in kz          # zu kurz: Annahme, kein t-Wert


def test_t_wert_erst_nach_52_wochen_mit_huerde():
    rng = np.random.default_rng(1)
    idx = pd.bdate_range("2026-12-08", periods=300)
    m = pd.Series(10_000 * np.cumprod(1 + rng.normal(0, 0.01, 300)), index=idx)
    w = pd.Series(10_000 * np.cumprod(1 + rng.normal(0.0002, 0.015, 300)), index=idx)
    kurz = statistik(w.iloc[:200], m)
    assert "t_wert" not in kurz and kurz["te_annahme"] is False and kurz["wochen"] < 52
    lang = statistik(w, m)
    assert lang["wochen"] >= 52 and lang["huerde"] >= 3.0 and "t_text" in lang
    assert lang["jahre_noetig"] > 20


def test_euro_umrechnung_und_nur_abgeschlossene_tage():
    roh = pd.DataFrame({"SPY": [100.0, 100.0, 105.0]}, index=pd.to_datetime(["2026-12-08", "2026-12-09", "2026-12-10"]))
    p = bereinigen(roh, date(2026, 12, 10))
    assert list(p.index.strftime("%d")) == ["08", "09"]
    fx = pd.DataFrame({"USD": [1.0, 1.25]}, index=pd.to_datetime(["2026-12-08", "2026-12-09"]))
    eur, fehlt = in_euro(p, {"SPY": "USD"}, fx)
    assert eur["SPY"].tolist() == pytest.approx([100, 80]) and fehlt == []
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


def test_nur_der_erste_lauf_der_woche_zaehlt():
    assert wochen_erste(["2026-12-14", "2026-12-08", "2026-12-16", "2026-12-21"]) == ["2026-12-08", "2026-12-14", "2026-12-21"]


def test_listen_werden_festgeschrieben_und_nachgetragen(tmp_path):
    abc = [chr(65 + i) for i in range(20)]
    with db.connect(tmp_path / "d.db") as conn:
        _ranking(conn, "2026-12-04", {"DE": abc})   # vor dem Start: zählt nicht
        _ranking(conn, "2026-12-08", {"DE": abc})
        conn.execute("INSERT INTO markt_regime VALUES ('2026-12-07','DE',1,0.01)")
        _ranking(conn, "2026-12-14", {"DE": ["Z"] + abc})
        _ranking(conn, "2026-12-16", {"DE": ["Y"] + abc})  # Zusatzlauf in derselben Woche: zählt nicht
        conn.execute("INSERT INTO markt_regime VALUES ('2026-12-11','DE',0,-0.04)")
        conn.execute("INSERT INTO markt_regime VALUES ('2026-12-14','DE',1,0.01)")  # Zwischenstand des Lauftags
        assert signale_aktualisieren(conn, date(2026, 12, 16)) == 6
        aus = depot.signale_laden(conn).query("profil == 'ausgewogen'").set_index("datum")
        assert list(aus.index) == ["2026-12-08", "2026-12-14"]
        assert aus.loc["2026-12-08", "tickers"] == "A,B,C,D,E"
        assert len(aus.loc["2026-12-08", "liste"].split(",")) == 15
        assert aus.loc["2026-12-14", "regime"] == 0 and aus.loc["2026-12-14", "regime_abstand"] == pytest.approx(-0.04)
        # Rangliste des 8.12. ändert sich nachträglich: Liste bleibt eingefroren
        _ranking(conn, "2026-12-08", {"DE": list("ZYXWV")})
        signale_aktualisieren(conn, date(2026, 12, 21))
        aus = depot.signale_laden(conn).query("profil == 'ausgewogen'").set_index("datum")
        assert aus.loc["2026-12-08", "tickers"] == "A,B,C,D,E"
        # am Lauftag selbst darf ein zweiter Lauf die Liste ersetzen
        _ranking(conn, "2026-12-21", {"DE": abc})
        signale_aktualisieren(conn, date(2026, 12, 21))
        _ranking(conn, "2026-12-21", {"DE": ["Q1"] + abc})
        signale_aktualisieren(conn, date(2026, 12, 21))
        aus = depot.signale_laden(conn).query("profil == 'ausgewogen'").set_index("datum")
        assert aus.loc["2026-12-21", "tickers"].startswith("Q1")


def test_eintrag_aus_version_1_wird_um_liste_ergaenzt(tmp_path):
    abc = [chr(65 + i) for i in range(20)]
    with db.connect(tmp_path / "d.db") as conn:
        _ranking(conn, "2026-12-08", {"DE": abc})
        conn.execute("INSERT INTO depot_signale(datum, profil, market, tickers, erstellt) "
                     "VALUES ('2026-12-08','ausgewogen','DE','A,B,C,D,E','x')")
        signale_aktualisieren(conn, date(2026, 12, 14))
        r = conn.execute("SELECT liste FROM depot_signale WHERE datum='2026-12-08' AND profil='ausgewogen'").fetchone()
        assert len(r["liste"].split(",")) == 15


def test_alte_datenbank_bekommt_neue_spalten(tmp_path):
    p = tmp_path / "alt.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE depot_signale (datum TEXT NOT NULL, profil TEXT NOT NULL, market TEXT NOT NULL, "
              "tickers TEXT NOT NULL, regime INTEGER, regime_stand TEXT, erstellt TEXT NOT NULL, "
              "PRIMARY KEY (datum, profil, market))")
    c.commit()
    c.close()
    with db.connect(p) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(depot_signale)")}
    assert {"liste", "regime_abstand"} <= cols


def test_regime_zu_alt_gilt_als_unbekannt(tmp_path):
    with db.connect(tmp_path / "r.db") as conn:
        conn.execute("INSERT INTO markt_regime VALUES ('2026-11-20','US',1,0.02)")
        assert regime_vor(conn, "US", "2026-12-14") == (None, "2026-11-20", None)
        assert regime_vor(conn, "EU", "2026-12-14") == (None, None, None)


def _berechnet(n=30):
    sig = pd.DataFrame([{"datum": "2026-12-08", "profil": p, "market": m, "tickers": "MRK,B", "liste": "MRK,B,C",
                         "regime": 1, "regime_stand": "2026-12-07", "regime_abstand": 0.01}
                        for m in ("DE", "US") for p in ("defensiv", "ausgewogen", "offensiv")])
    kurse = pd.DataFrame({"DE:MRK": np.linspace(100, 120, n), "DE:B": np.linspace(100, 90, n), "DE:C": [100.0] * n,
                          "US:MRK": [100.0] * n, "US:B": np.linspace(100, 110, n), "US:C": [100.0] * n}, index=TAGE[:n])
    extra = {"index": {"DE": pd.DataFrame({"^GDAXI": np.linspace(100, 105, n)}, index=TAGE[:n])},
             "welt": pd.Series(np.linspace(100, 102, n), index=TAGE[:n]), "kasse": pd.Series(dtype=float)}
    return berechnen(sig, kurse, extra, {("MRK", "DE"): "Merck KGaA", ("MRK", "US"): "Merck & Co"}, date(2027, 1, 20))


def test_berechnen_json_und_briefing(tmp_path, monkeypatch):
    d = _berechnet()
    de, us = d["maerkte"]["DE"]["profile"]["ausgewogen"], d["maerkte"]["US"]["profile"]["ausgewogen"]
    name = lambda p, t: next(b["n"] for b in p["bestand"] if b["t"] == t)  # noqa: E731
    assert name(de, "MRK") == "Merck KGaA" and name(us, "MRK") == "Merck & Co"
    v = de["varianten"]["voll"]
    assert v["markt_rendite"] == pytest.approx((1.2 + 0.9 + 1) / 3 - 1, abs=0.01)  # gleichgewichteter Markt
    assert v["index_rendite"] == pytest.approx(0.05) and v["welt_rendite"] == pytest.approx(0.02)
    assert set(de["varianten"]) == {"voll", "ohne_puffer", "regel", "steuer"}
    assert de["varianten"]["steuer"]["wert_nach_steuer"] < de["varianten"]["voll"]["wert"]
    assert d["haupt"]["n_depots"] == 6 and d["regel_version"] == 2 and d["auswertung"][0] == "2027-12-08"
    assert d["maerkte"]["DE"]["welt_nach_steuer"] < 10_200
    json.dumps(d, allow_nan=False)

    path = tmp_path / "depot.json"
    path.write_text(json.dumps(d), encoding="utf-8")
    monkeypatch.setattr(depot, "WEB_PATH", path)
    lines = depot.briefing_lines("ausgewogen")
    assert lines[0].startswith("## Top-5-Depot") and any("Hauptkennzahl" in x for x in lines)
    assert any("Merck KGaA (MRK)" in x for x in lines)
    monkeypatch.setattr(depot, "WEB_PATH", tmp_path / "fehlt.json")
    assert depot.briefing_lines("ausgewogen") == []


def test_run_ohne_netz(tmp_path, monkeypatch):
    _orig = db.connect
    monkeypatch.setattr(depot.db, "connect", lambda: _orig(tmp_path / "x.db"))
    monkeypatch.setattr(depot, "WEB_PATH", tmp_path / "web" / "depot.json")
    monkeypatch.setattr("aktien_radar.universe.load_universe", lambda: [])
    with _orig(tmp_path / "x.db") as conn:
        _ranking(conn, "2026-12-08", {"DE": list("ABCDEFG")})
    n = 5
    kurse = pd.DataFrame({f"DE:{t}": np.linspace(100, 105 if t in "ABCDE" else 100, n) for t in "ABCDEFG"}, index=TAGE[:n])
    monkeypatch.setattr(depot, "kurse_laden", lambda s, h: (kurse, {"index": {}, "welt": pd.Series(dtype=float),
                                                                     "kasse": pd.Series(dtype=float)}, []))
    assert depot.run(date(2026, 12, 15)) == 0
    d = json.loads((tmp_path / "web" / "depot.json").read_text(encoding="utf-8"))
    v = d["maerkte"]["DE"]["profile"]["ausgewogen"]["varianten"]["voll"]
    assert d["start"] == "2026-12-08" and v["rendite"] > 0.04 and v["vorsprung"] > 0.01
    with _orig(tmp_path / "x.db") as conn:
        assert conn.execute("SELECT COUNT(*) FROM depot_stand").fetchone()[0] == 12
