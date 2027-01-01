"""Zusatz-Kennzahlen und Kursdateien. Alle Zahlen sind erfunden."""

import json
from datetime import date, timedelta

import pandas as pd
import pytest

from aktien_radar import db, fundamente as f


def jahr(**neu):
    j = {"OperatingRevenue": 1000.0, "NetIncome": 100.0, "EBIT": 200.0, "GrossProfit": 400.0, "CostOfRevenue": 600.0,
         "TotalAssets": 2000.0, "CurrentAssets": 500.0, "CurrentLiabilities": 250.0, "LongTermDebt": 300.0,
         "OperatingCashFlow": 150.0, "FreeCashFlow": 90.0, "OrdinarySharesNumber": 1000.0,
         "InvestedCapital": 900.0, "CashCashEquivalentsAndShortTermInvestments": 100.0}
    return {**j, **neu}


def drei(letztes=None, davor=None):
    return {"2023-12-31": davor or jahr(), "2024-12-31": davor or jahr(), "2025-12-31": letztes or jahr()}


def test_kennzahlen_grundfall():
    z = f.kennzahlen(drei(), mg=10.0)
    assert (z["ni3"], z["ccs"], z["fn"], z["cc"]) == (1, 1, 0, 90)
    assert z["ro"] == round(200 * f.STEUERFAKTOR / 800 * 100, 1)
    assert z["om"] == 20.0 and z["pk"] == 1.0


def test_verlustjahr_und_minus_cashflow():
    z = f.kennzahlen(drei(jahr(NetIncome=-10.0, FreeCashFlow=-500.0)), mg=-1.0)
    assert (z["ni3"], z["ccs"], z["fn"]) == (0, 0, 1)


def test_nenner_nicht_positiv_ist_kein_fehler():
    cash = jahr(InvestedCapital=50.0)
    z = f.kennzahlen({"2024-12-31": cash, "2025-12-31": cash}, mg=10.0)
    assert z["ro"] == f.UEBER


def test_gewinnspitze_braucht_zwei_vorjahre_und_positiven_schnitt():
    assert "pk" not in f.kennzahlen({"2024-12-31": jahr(), "2025-12-31": jahr()}, mg=10.0)
    assert f.kennzahlen(drei(jahr(), davor=jahr(EBIT=-5.0)), mg=10.0)["pk"] == f.UEBER


def test_doppelt_gezaehlter_umsatz():
    doppelt = jahr(OperatingRevenue=2000.0)
    assert f._umsaetze([doppelt], mg=10.0) == [1000.0]      # Bruttogewinn + Umsatzkosten
    assert f._umsaetze([doppelt], mg=60.0) == [None]        # passt auch nicht: kein Wert
    z = f.kennzahlen(drei(doppelt, davor=doppelt), mg=60.0)
    assert "om" not in z and "pk" not in z


def test_fscore_nur_vollstaendig():
    besser = jahr(NetIncome=130.0, OperatingCashFlow=200.0, LongTermDebt=200.0, CurrentAssets=600.0,
                  GrossProfit=480.0, OperatingRevenue=1100.0)
    assert f._fscore(jahr(), besser, 1000.0, 1100.0) == 9
    assert f._fscore(jahr(), jahr(CurrentAssets=None), 1000.0, 1000.0) is None


def test_finanzfirmen_und_leer():
    z = f.kennzahlen(drei(), mg=10.0, finanzfirma=True)
    assert set(z) == {"ni3"}
    assert f.kennzahlen({}) == {}


def test_reihe_freitage_und_linie():
    tage = pd.bdate_range("2025-01-01", periods=300)
    wochen = pd.date_range("2025-01-06", periods=60, freq="W-MON")
    r = f.reihe(pd.Series(range(1, 61), index=wochen, dtype=float), pd.Series(range(100, 400), index=tage, dtype=float),
                date(2027, 1, 1))
    assert len(r["d"]) == len(r["dc"]) == len(r["ds"]) and len(r["wc"]) == 60
    assert date.fromordinal(date(1970, 1, 1).toordinal() + r["w0"]).weekday() == 4
    assert r["ds"][-1] == round(sum(range(200, 400)) / 200, 1)
    assert f.reihe(pd.Series(dtype=float), pd.Series([1.0], index=tage[:1]), date(2027, 1, 1)) is None


def test_kursdateien_und_sperre(tmp_path):
    uni = [{"ticker": "AAA", "market": "US", "yahoo": "AAA"}, {"ticker": "BBB", "market": "US", "yahoo": "BBB"}]
    tage = pd.bdate_range("2025-01-01", periods=60)

    def holen(symbole, **kw):
        return pd.DataFrame({s: range(1, 61) for s in symbole}, index=tage, dtype=float)

    def holen_tage(symbole):
        return {feld: holen(symbole) for feld in ("Close", "High", "Low", "Volume")}

    assert f.kurse_schreiben(uni, tmp_path, date(2026, 1, 1), holen=holen, holen_tage=holen_tage) == 2
    datei = tmp_path / f"{f.teil('US:AAA'):02d}.json"
    assert "US:AAA" in json.loads(datei.read_text())
    assert f.kurse_schreiben(uni, tmp_path, date(2026, 1, 1), holen=lambda s, **kw: pd.DataFrame(),
                             holen_tage=lambda s: {}) == 0
    assert "US:AAA" in json.loads(datei.read_text())  # alte Datei bleibt


def test_holen_cache(tmp_path, monkeypatch):
    verbinden = db.connect
    monkeypatch.setattr(db, "connect", lambda path=tmp_path / "t.db": verbinden(path))
    uni = [{"ticker": "AAA", "market": "US", "yahoo": "AAA"}]
    rufe = []
    abruf = lambda s: rufe.append(s) or drei()
    assert f.holen(uni, date(2026, 1, 1), abruf=abruf) == 1
    assert f.holen(uni, date(2026, 1, 8), abruf=abruf) == 0 and len(rufe) == 1
    with db.connect() as conn:
        assert f.laden(conn)[("AAA", "US")] == drei()


def reihen(n, schluss=10.0, menge=100.0):
    tage = pd.bdate_range("2025-01-01", periods=n)
    s = pd.Series(schluss, index=tage)
    return s, s + 2, s - 2, pd.Series(menge, index=tage)


def test_vwap_nachgerechnet():
    s, h, t, m = reihen(f.VWAP_TAGE + 1)
    # letzter Tag: typischer Kurs (30 + 18 + 24) / 3 = 24 bei dreifacher Menge
    s.iloc[-1], h.iloc[-1], t.iloc[-1], m.iloc[-1] = 24.0, 30.0, 18.0, 300.0
    v = f.vwap(s, h, t, m)
    assert v.iloc[-2] == 10.0
    assert v.iloc[-1] == pytest.approx((251 * 10 * 100 + 24 * 300) / (251 * 100 + 300))


def test_vwap_tage_ohne_menge():
    s, h, t, m = reihen(f.VWAP_TAGE)
    s.iloc[:25], h.iloc[:25], t.iloc[:25], m.iloc[:25] = 99.0, 99.0, 99.0, 0.0
    assert f.vwap(s, h, t, m).iloc[-1] == pytest.approx(10.0)  # 25 Lücken: erlaubt, zählen nicht mit
    m.iloc[25] = float("nan")
    assert pd.isna(f.vwap(s, h, t, m).iloc[-1])  # 26 Lücken: mehr als 10 %
    m[:] = 0.0
    assert pd.isna(f.vwap(s, h, t, m).iloc[-1])


def test_vwap_zu_kurze_reihe():
    s, h, t, m = reihen(f.VWAP_TAGE - 1)
    assert f.vwap(s, h, t, m).isna().all()
    r = f.reihe(pd.Series(dtype=float), s, date(2027, 1, 1), h, t, m)
    assert r["dv"] == [None] * len(r["d"])


def test_vwap_einheitensprung():
    s, h, t, m = reihen(f.VWAP_TAGE + 5, schluss=1000.0)
    for x in (s, h, t):
        x.iloc[:100] /= 100  # erst Pfund, dann Pence
    r = f.reihe(pd.Series(dtype=float), s, date(2027, 1, 1), h, t, m)
    assert r["dv"][-1] == 1000.0


def _ohlc(index, basis=100.0):
    c = pd.Series([basis + (i % 7) for i in range(len(index))], index=index)
    return pd.DataFrame({"Open": c - 1, "High": c + 2, "Low": c - 3, "Close": c})


def test_kerzen_wochen_und_monate():
    idx = pd.bdate_range("2024-01-02", "2026-12-23")  # über Sommer- und Winterzeit
    tage = _ohlc(idx)
    woche, monat = f.kerzen(tage, _ohlc(pd.date_range("2017-01-02", "2026-12-21", freq="W-MON")))
    tag = lambda n: date(1970, 1, 1) + timedelta(days=n)
    assert all(tag(z[0]).weekday() == 0 for z in woche)
    assert all(tag(z[0]).day == 1 for z in monat)
    assert [z[0] for z in monat] == sorted({z[0] for z in monat})  # kein Monat doppelt
    for z in woche + monat:
        assert z[2] >= max(z[1], z[4]) >= min(z[1], z[4]) >= z[3]
    assert woche[-1][4] == monat[-1][4] == tage.Close.iloc[-1]  # wie die Linie; angebrochen zählt
    assert len(woche) <= 54 and tag(monat[0][0]).year == 2017


def test_kerzen_unmoegliche_werte():
    idx = pd.bdate_range("2026-01-05", periods=5)
    t = _ohlc(idx)
    t.loc[idx[2], "High"] = t.Close.iloc[2] * 100  # Pence zwischen Pfund
    t.loc[idx[3], "Low"] = float("nan")
    woche, _ = f.kerzen(t, pd.DataFrame())
    assert woche[0][2] < 200 and woche[0][3] > 50


def test_reihe_kerzen_in_der_einheit_der_linie():
    idx = pd.bdate_range("2025-01-02", "2026-12-23")
    t = _ohlc(idx, 10000.0)  # Pence
    x = f.reihe(pd.Series(dtype=float), t.Close, date(2026, 12, 24), t.High, t.Low, None, t.Open)
    assert x["kw"][-1][4] == x["dc"][-1] and x["km"][-1][4] == x["dc"][-1]
    assert "kw" not in f.reihe(pd.Series(dtype=float), t.Close, date(2026, 12, 24))


def test_fehlender_gewinn_kommt_aus_dem_anderen_zwischenspeicher(tmp_path):
    with db.connect(tmp_path / "x.db") as conn:
        conn.executescript(f.SCHEMA)
        conn.execute("CREATE TABLE IF NOT EXISTS bilanz_cache (ticker TEXT, market TEXT, updated TEXT, daten TEXT, industry TEXT)")
        for t, j in (("A", {"2025-12-31": {"TotalRevenue": 10.0}}), ("B", {"2025-12-31": {"TotalRevenue": 10.0, "NetIncome": 3.0}}), ("C", {"2025-12-31": {}})):
            conn.execute("INSERT INTO jahreswerte_cache (ticker, market, abgerufen, daten) VALUES (?,?,?,?)", (t, "US", "2026-01-01", json.dumps(j)))
        for t in "AB":
            conn.execute("INSERT INTO bilanz_cache (ticker, market, updated, daten) VALUES (?,?,?,?)",
                         (t, "US", "2026-01-01", json.dumps({"net": {"2024-12-31T00:00:00.000": 1.0, "2025-12-31T00:00:00.000": 2.0}})))
        d = f.laden(conn)
    assert d[("A", "US")]["2025-12-31"]["NetIncome"] == 2.0 and d[("B", "US")]["2025-12-31"]["NetIncome"] == 3.0
    assert "NetIncome" not in d[("C", "US")]["2025-12-31"]


def test_minilinie():
    x = {"wc": [None] * 300 + [10.0 + i for i in range(220)], "dc": [100.0 + i for i in range(250)] + [None]}
    m = f.minilinie(x)
    assert len(m[0]) == 80 and m[0][0] == "A" and m[0][-1] == "_" and len(m[2]) == 40
    assert m[1] == 3390.0 and m[3] == 249.0 and m[4] == round((349 / 328 - 1) * 100, 1)
    assert f.minilinie({"dc": [1.0] * 5}) is None and f._linie([3.0, 3.0], 80) == "gg"


def test_sperre_ueberschreibt_keine_vorhandenen_jahreswerte(tmp_path, monkeypatch):
    orig = f.db.connect
    monkeypatch.setattr(f.db, "connect", lambda: orig(tmp_path / "j.db"))
    uni = [{"ticker": "A", "market": "US"}, {"ticker": "B", "market": "US"}]
    f.holen(uni, date(2026, 1, 1), abruf=lambda s: {"2025-12-31": {"TotalRevenue": 5.0}} if s == "A" else {})
    f.holen(uni, date(2026, 12, 1), abruf=lambda s: {})  # leer ohne Fehlermeldung
    with f.db.connect() as conn:
        assert f.laden(conn)[("A", "US")] == {"2025-12-31": {"TotalRevenue": 5.0}}


def test_halbe_kursantwort_ersetzt_keine_gute_datei(tmp_path):
    uni = [{"ticker": "AAA", "market": "US"}]
    tage = pd.bdate_range("2025-01-01", periods=60)
    voll = lambda symbole, **kw: pd.DataFrame({s: range(1, 61) for s in symbole}, index=tage, dtype=float)
    taeglich = lambda symbole: {feld: voll(symbole) for feld in ("Close", "High", "Low", "Volume")}
    f.kurse_schreiben(uni, tmp_path, date(2026, 1, 1), holen=voll, holen_tage=taeglich)
    datei = tmp_path / f"{f.teil('US:AAA'):02d}.json"
    vorher = datei.read_text()
    f.kurse_schreiben(uni, tmp_path, date(2026, 1, 8), holen=lambda s, **kw: pd.DataFrame(), holen_tage=taeglich)  # zehn Jahre fehlen
    assert datei.read_text() == vorher


def test_kapitalrendite_ohne_einmalgewinne():
    j = lambda ebit, op: {"NetIncome": 5.0, "TotalAssets": 200.0, "TotalRevenue": 100.0, "EBIT": ebit, "OperatingIncome": op, "InvestedCapital": 110.0, "CashAndCashEquivalents": 10.0}
    a = {"2024-12-31": j(12.0, 12.0), "2025-12-31": j(40.0, 12.0)}  # 28 aus einem Firmenverkauf
    k = f.kennzahlen(a)
    assert k["ro"] == 9.0 and k["rog"] == 30.0 and k["om"] == 12.0
    a["2024-12-31"]["OperatingIncome"] = None  # nicht in allen Jahren: überall EBIT, nicht mischen
    k = f.kennzahlen(a)
    assert k["ro"] == 30.0 and "rog" not in k


def test_altes_format_wird_einmal_erneuert(tmp_path, monkeypatch):
    from aktien_radar import config, universe
    echt = db.connect
    monkeypatch.setattr(f.db, "connect", lambda *a: echt(tmp_path / "t.db"))
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(universe, "load_universe", lambda *a, **k: [{"ticker": "AAA", "market": "US"}, {"ticker": "BBB", "market": "US"}])
    monkeypatch.setattr(f, "kurse_schreiben", lambda *a, **k: None)
    with f.db.connect() as c:
        c.executescript(f.SCHEMA)
        for t, tag in (("AAA", "2026-12-28"), ("BBB", f.FORMAT_AB), ("WEG", "2026-12-28")):
            c.execute("INSERT INTO jahreswerte_cache (ticker, market, abgerufen, daten) VALUES (?,'US',?,?)", (t, tag, json.dumps({"2025-12-31": {"EBIT": 1.0}})))
    rufe = []
    monkeypatch.setattr(f, "holen", lambda uni, heute=None, nur=None, **k: rufe.append(nur) or 0)
    assert f.run(date(2026, 12, 28)) == 0
    assert rufe == [None, {("AAA", "US")}]  # erst Fälliges, dann das alte Format; WEG steht nicht mehr in der Liste


def test_aeltere_jahre_bleiben_beim_neuen_abruf(tmp_path, monkeypatch):
    alt = {"2021-12-31": {"TotalRevenue": 80.0}, "2022-12-31": {"TotalRevenue": 90.0, "NetIncome": 9.0}}
    neu = {"2022-12-31": {"TotalRevenue": 90.0, "NetIncome": 9.0}, "2023-12-31": {"TotalRevenue": 100.0}}
    assert sorted(f.mit_frueheren_jahren(neu, alt)) == ["2021-12-31", "2022-12-31", "2023-12-31"]
    anders = {**neu, "2022-12-31": {"TotalRevenue": 70.0, "NetIncome": 9.0}}  # Firmenteil verkauft, Vorjahr umgerechnet
    assert f.mit_frueheren_jahren(anders, alt) == anders
    assert f.mit_frueheren_jahren({}, alt) == {} and f.mit_frueheren_jahren(neu, {}) == neu
    viele = {f"{j}-12-31": {"TotalRevenue": 1.0} for j in range(2005, 2023)}
    assert min(f.mit_frueheren_jahren({"2022-12-31": {"TotalRevenue": 1.0}}, viele)) == "2013-12-31"


def test_zweiter_abruf_verliert_kein_jahr(tmp_path, monkeypatch):
    verbinden = db.connect
    monkeypatch.setattr(db, "connect", lambda path=tmp_path / "t.db": verbinden(path))
    uni, j = [{"ticker": "AAA", "market": "EU"}], lambda *jahre: {f"{x}-12-31": {"TotalRevenue": float(x)} for x in jahre}
    f.holen(uni, date(2025, 12, 1), abruf=lambda s: j(2021, 2022, 2023, 2024))
    f.holen(uni, date(2026, 12, 1), abruf=lambda s: j(2022, 2023, 2024, 2025))
    with db.connect() as conn:
        assert sorted(f.laden(conn)[("AAA", "EU")]) == [f"{x}-12-31" for x in range(2021, 2026)]
