"""Jahreszahlen und Bewertungsgeschichte der Aktienseite. Alle Werte erfunden."""
import json
from datetime import date, timedelta

import pandas as pd

from aktien_radar import db, zahlen


def _yh(jahre, u=100e6, g=10e6, a=50e6):
    return {f"{j}-12-31": {"OperatingRevenue": u * (1 + i / 10), "NetIncome": g, "FreeCashFlow": g / 2, "OrdinarySharesNumber": a}
            for i, j in enumerate(jahre)}


def test_sec_jahre_ergaenzen_nur_wenn_sie_passen():
    yh = zahlen.jahre_yahoo(_yh(range(2022, 2026)))
    se = {f"{j}-12-31": {"u": 100e6 if j == 2022 else 80e6, "g": 10e6 if j == 2022 else 8e6, "f": 1e6, "x": 1.0 if j == 2022 else 1.1}
          for j in range(2018, 2023)}
    j, q = zahlen.zusammen(yh, se)
    assert q == "SEC und Yahoo" and sorted(j)[0] == "2018-12-31" and len(j) == 8
    assert j["2018-12-31"]["u"] == 80e6 and round(j["2018-12-31"]["a"] / 1e6) == 55  # 10 % mehr Aktien als 2022
    se["2022-12-31"]["u"] = 130e6  # andere Abgrenzung beim Umsatz: dann lieber keine älteren Jahre
    assert zahlen.zusammen(yh, se) == (yh, "Yahoo")
    se["2022-12-31"].update(u=101e6, g=5e6)  # nur der Gewinn passt nicht
    assert zahlen.zusammen(yh, se)[0]["2019-12-31"]["g"] is None


def test_kgv_nimmt_nur_bekannte_gewinne():
    jahre = {"2023-12-31": {"g": 10e6, "a": 10e6}, "2024-12-31": {"g": 20e6, "a": 10e6}, "2025-12-31": {"g": -5e6, "a": 10e6}}
    ab = date(2024, 1, 5)
    kurse = [(ab + timedelta(days=7 * i), 20.0) for i in range(110)]  # bis Februar 2026: Verlust 2025 noch nicht bekannt
    k = zahlen.kgv_verlauf(jahre, kurse)
    assert k is None  # erst ab Mitte März 2024 bekannt: unter zwei Jahre mit KGV
    k = zahlen.kgv_verlauf({**jahre, "2022-12-31": {"g": 5e6, "a": 10e6}}, [(date(2023, 6, 2) + timedelta(days=7 * i), 20.0) for i in range(140)])
    assert k == {"j": 10.0, "u": 10.0, "m": 10.0, "o": 20.0, "v": "2023-06"} or (k["j"] == 10.0 and k["o"] >= 20)
    spaeter = [(date(2023, 6, 2) + timedelta(days=7 * i), 20.0) for i in range(160)]  # nach dem Verlustjahr kein KGV heute
    assert zahlen.kgv_verlauf({**jahre, "2022-12-31": {"g": 5e6, "a": 10e6}}, spaeter) is None


def test_lauf_schreibt_eigene_dateien(tmp_path, monkeypatch):
    ordner = tmp_path / "web" / "kurse"
    ordner.mkdir(parents=True)
    heute, null = date(2026, 6, 30), date(1970, 1, 1)
    start = (date(2023, 6, 2) - null).days
    kurs = lambda p: {"w0": start, "wc": [p] * 160, "d": [(heute - null).days], "dc": [p]}
    (ordner / "00.json").write_text(json.dumps({"US:AAA": kurs(4.0), "US:BBB": kurs(4.0), "EU:PEN.L": kurs(400.0), "US:OHNE": kurs(1.0)}))
    (tmp_path / "web" / "ranking.json").write_text(json.dumps({"rows": [
        {"t": "AAA", "m": "US", "kz": {"mc": 0.1}}, {"t": "BBB", "m": "US", "kz": {"mc": 1.0}}, {"t": "PEN.L", "m": "EU", "kz": {"mc": 0.25}}]}))
    pfad = tmp_path / "t.db"
    echt = db.connect
    monkeypatch.setattr(zahlen.db, "connect", lambda: echt(pfad))
    monkeypatch.setattr(zahlen, "DATA_DIR", tmp_path)
    monkeypatch.setattr(zahlen.yahoo, "fetch_fx_history",
                        lambda c, ab: pd.DataFrame({"USD": [2.0, 2.0], "GBP": [0.8, 0.8]}, index=pd.to_datetime(["2020-01-01", "2026-06-29"])))
    with echt(pfad) as conn:
        zahlen.fundamente.laden(conn)
        conn.executescript("CREATE TABLE IF NOT EXISTS quartal_umsatz (ticker TEXT, market TEXT, abgerufen TEXT, daten TEXT);"
                           "CREATE TABLE IF NOT EXISTS bilanz_cache (ticker TEXT, market TEXT, updated TEXT, fin_ccy TEXT, trade_ccy TEXT, daten TEXT);")
        conn.execute("INSERT INTO quartal_umsatz VALUES ('AAA','US','2026-06-01',?)", (json.dumps({f"{j}-{m}": 25e6 * (1.2 if j == 2026 else 1) for j, m in
                     ((2025, "03-31"), (2025, "06-30"), (2025, "09-30"), (2025, "12-31"), (2026, "03-31"))}),))
        for t, m, h in (("AAA", "US", "USD"), ("BBB", "US", "USD"), ("PEN.L", "EU", "GBp")):
            conn.execute("INSERT INTO jahreswerte_cache VALUES (?,?,?,?)", (t, m, "2026-06-01", json.dumps(_yh(range(2022, 2026)))))
            conn.execute("INSERT INTO bilanz_cache (ticker, market, updated, fin_ccy, trade_ccy, daten) VALUES (?,?,?,?,?,?)",
                         (t, m, "2026-06-01", "GBP" if h == "GBp" else h, h, "{}"))
    assert zahlen.run(heute) == 3
    d = json.loads((tmp_path / "web" / "zahlen" / "00.json").read_text())
    a = d["US:AAA"]
    assert a["e"] == ["2022-12", "2023-12", "2024-12", "2025-12"] and a["u"][0] == 100 and a["f"] == [5, 5, 5, 5]
    assert a["k"]["j"] == 20 and a["k"]["m"] == 20  # 4 $ × 50 Mio. Aktien / 10 Mio. $ Gewinn
    assert a["qu"][-1] == ["2026-03", 30, 20.0]
    assert "k" not in d["US:BBB"]  # Börsenwert passt nicht zur Aktienzahl
    assert d["EU:PEN.L"]["k"]["j"] == 20  # Kurs in Pence
    assert "US:OHNE" not in d


def test_umsatz_nimmt_den_ganzen_und_erkennt_unsinn():
    assert zahlen.umsatz({"OperatingRevenue": 47.0, "TotalRevenue": 120.0, "GrossProfit": 30.0, "CostOfRevenue": 90.0}) == 120.0
    assert zahlen.umsatz({"OperatingRevenue": 100.0, "TotalRevenue": 104.0}) == 104.0
    assert zahlen.umsatz({"OperatingRevenue": 700.0, "TotalRevenue": -60.0}) == 700.0
    assert zahlen.umsatz({"OperatingRevenue": 23000.0, "TotalRevenue": 23.0, "GrossProfit": 3000.0, "CostOfRevenue": 20000.0}) == 23000.0
    assert zahlen.umsatz({"OperatingRevenue": 23000.0, "TotalRevenue": 23.0, "NetIncome": 400.0}) == 23000.0
    assert zahlen.umsatz({"TotalRevenue": 5.0}) == 5.0 and zahlen.umsatz({"OperatingRevenue": 5.0}) == 5.0 and zahlen.umsatz({}) is None


def test_sec_umsatz_ist_der_groesste_posten():
    from aktien_radar import secdaten as sec
    zeile = lambda j, v: [f"{j}-01-01", f"{j}-12-31", v, f"{j + 1}-02-01", "10-K", "a"]
    g = {"RevenueFromContractWithCustomerExcludingAssessedTax": {"USD": [zeile(2020, 9), zeile(2021, 10)]},
         "Revenues": {"USD": [zeile(2020, 1500), zeile(2021, 1600)]}}
    assert {e: v[0] for e, v in sec.gesamtumsatz(g).items()} == {"2020-12-31": 1500, "2021-12-31": 1600}
    assert sec.jahreswerte(g, sec.UMSATZ)["2021-12-31"][0] == 10  # die Studie bleibt bei ihrer Reihenfolge


def test_sec_jahre_enden_an_einer_luecke():
    j = lambda u: {"u": u, "g": 1.0, "f": 1.0, "x": 1.0}
    se = {"2014-12-31": j(5.0), "2018-12-31": j(80.0), "2019-12-31": j(90.0), "2020-12-31": j(100.0)}
    yh = {"2020-12-31": {"u": 100.0, "g": 1.0, "f": 1.0, "a": 10.0}, "2021-12-31": {"u": 110.0, "g": 1.0, "f": 1.0, "a": 10.0}}
    assert list(zahlen.zusammen(yh, se)[0]) == ["2018-12-31", "2019-12-31", "2020-12-31", "2021-12-31"]


def test_engerer_umsatzposten_wenn_yahoo_ihn_meint():
    j = lambda u, v: {"u": u, "v": v, "g": 1.0, "f": 1.0, "x": 1.0}
    yh = {"2020-12-31": {"u": 100.0, "g": 1.0, "f": 1.0, "a": 10.0}, "2021-12-31": {"u": 110.0, "g": 1.0, "f": 1.0, "a": 10.0}}
    out, _ = zahlen.zusammen(yh, {"2019-12-31": j(120.0, 90.0), "2020-12-31": j(130.0, 100.0)})
    assert out["2019-12-31"]["u"] == 90.0


def test_deckblatt_rechnet_splits_heraus():
    z = lambda ende, n, form="10-Q": [None, ende, n, ende, form, "a"]
    dei = {"EntityCommonStockSharesOutstanding": {"shares": [z("2025-10-20", 100.0), z("2026-01-20", 101.0), z("2026-10-22", 220.0)]}}
    assert zahlen.deckblatt(dei, [["2026-05-04", 2.0]], date(2026, 12, 1)) == ("2026-10-22", 220.0, 10.0)
    assert zahlen.deckblatt(dei, [["2025-05-04", 2.0]], date(2026, 12, 1))[2] == 120.0  # Split lag vor dem Vergleich
    assert zahlen.deckblatt(dei, [], date(2027, 12, 1)) is None and zahlen.deckblatt({}, [], date(2026, 12, 1)) is None


def test_aktienzahl_nur_wenn_sie_zum_boersenwert_passt():
    from aktien_radar import web
    neu = {"tag": "2026-10-22", "anzahl": 1.0e9, "wachstum": 80.0}
    r = {"k": 40.0, "ak": -4.5, "kz": {"mc": 40.0}}
    web.aktienzahl_auffrischen(r, neu, "2026-12-01")
    assert r["ak"] == 80.0 and r["akq"] == "2026-10-22"
    for falsch in ({"k": 40.0, "ak": 1.0, "kz": {"mc": 90.0}}, {"k": 40.0, "ak": 79.0, "kz": {"mc": 40.0}}, {"k": None, "ak": 1.0, "kz": {}}):
        vor = dict(falsch)
        web.aktienzahl_auffrischen(falsch, neu, "2026-12-01")
        assert falsch == vor


def test_quartalsgewinn_mit_vorjahr():
    jahre = {"2024-12-31": {"u": 1e9, "g": 1e8, "f": None, "a": None}, "2025-12-31": {"u": 1e9, "g": 1e8, "f": None, "a": None}}
    q = {"2025-06-28": 100e6, "2025-09-30": 100e6, "2026-06-30": 120e6}
    z = zahlen.eintrag(jahre, "x", "USD", q, date(2026, 8, 1), None, {"2025-06-28": 10e6, "2026-06-30": -5e6, "2024-01-01": 1e6})
    assert z["qu"][-1] == ["2026-06", 120.0, 20.0, -5.0, 10.0]
    assert z["qu"][1] == ["2025-09", 100.0, None]  # kein Gewinn bekannt: Zeile bleibt kurz


def test_neuester_quartalsbericht_gilt_auch_bei_rueckkaeufen():
    from aktien_radar import web
    neu = lambda w: {"tag": "2026-11-20", "anzahl": 1e9, "wachstum": w}
    zeile = lambda ak: {"k": 10.0, "ak": ak, "kz": {"mc": 10.0}}
    for vorher, gemeldet, soll in ((-3.4, -15.0, -15.0), (60.0, -5.0, -5.0), (1.0, 2.5, 1.0), (0.0, -50.0, 0.0), (2.0, 80.0, 80.0)):
        z = zeile(vorher)
        web.aktienzahl_auffrischen(z, neu(gemeldet), "2026-12-24")
        assert z["ak"] == soll  # kleine Unterschiede und Halbierungen (Zusammenlegung) zählen nicht


def test_verschwundene_firmen_ohne_kurs(tmp_path):
    import sqlite3

    from aktien_radar import web
    c = sqlite3.connect(tmp_path / "k.db")
    c.execute("CREATE TABLE rankings (datum, ticker, market, kurs)")
    laeufe = {"2026-12-01": (None, None, None), "2026-12-21": (5.0, None, 7.0), "2026-12-22": (None, None, None), "2026-12-23": (None, None, 8.0)}
    for tag, (a, b, x) in laeufe.items():
        c.executemany("INSERT INTO rankings VALUES (?,?,'NEB',?)", [(tag, "AAA", a), (tag, "WEG", b), (tag, "CCC", x)])
    assert web.ohne_kurs(c, "2026-12-23") == set()  # erst zwei Läufe mit Kursen: zu früh
    c.executemany("INSERT INTO rankings VALUES ('2026-12-28',?,'NEB',?)", [("AAA", None), ("WEG", None), ("CCC", 9.0), ("NEU", None)])
    assert web.ohne_kurs(c, "2026-12-28") == {("WEG", "NEB")}
