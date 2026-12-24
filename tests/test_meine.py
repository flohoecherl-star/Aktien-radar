"""Werte für „Meine Aktien“ (meine.py) und die Datenkorrekturen der Seite."""
import json

from datetime import date, datetime, timezone

import pandas as pd
import pytest

from aktien_radar import db, eignung, meine, web


def _sek(tag):
    return datetime.fromisoformat(tag).replace(tzinfo=timezone.utc).timestamp()


def test_freitage_nur_abgeschlossene_wochen():
    tage = pd.bdate_range("2026-01-05", "2026-12-23")
    kurs = pd.Series([100.0] * (len(tage) - 10) + [80.0] * 10, index=tage)
    w = meine.freitage(kurs, date(2026, 12, 23))
    assert max(w) == "2026-12-18" and w["2026-12-18"] < 0 and w["2026-12-04"] == 0
    assert meine.freitage(kurs.iloc[:150], date(2026, 12, 23)) == {}  # zu kurz für die 200-Tage-Linie


def test_naechster_termin_ohne_vergangene():
    heute = date(2026, 12, 22)
    info = {"earningsTimestamp": _sek("2026-11-03"), "earningsTimestampStart": _sek("2027-02-08"),
            "earningsTimestampEnd": _sek("2027-02-08"), "isEarningsDateEstimate": True}
    assert meine.naechster_termin(info, heute) == ("2027-02-08", 1)
    assert meine.naechster_termin({"earningsTimestamp": _sek("2026-11-03")}, heute) == (None, 0)


def _q(*paare):
    return [{"ende": e, "umsatz": v} for e, v in paare]


def test_quartale_sammeln_und_vergleichen():
    alt = meine.zusammenfuehren({}, _q(("2026-06-30", 90.0), ("2026-03-31", 80.0), ("2025-06-28", 100.0)))
    neu = meine.zusammenfuehren(alt, _q(("2026-09-30", 95.0), ("2026-06-30", 91.0), ("2025-09-30", 100.0),
                                        ("2025-06-30", 101.0)))
    assert "2025-06-28" not in neu and neu["2026-06-30"] == 91.0  # gleiches Quartal nur einmal
    v = meine.vorjahresvergleiche(neu, date(2026, 12, 22))
    assert v == [["2026-09-30", -5.0], ["2026-06-30", pytest.approx(-9.9)]]
    assert meine.vorjahresvergleiche(neu, date(2027, 6, 1)) == []  # neuestes Quartal zu alt
    halbjahr = {"2026-06-30": 5.0, "2025-12-31": 5.0, "2025-06-30": 6.0, "2024-12-31": 6.0}
    assert len(meine.vorjahresvergleiche(halbjahr, date(2026, 9, 1))) == 1  # nie zwei Quartale „in Folge“


def test_quartale_holen_speichert_und_wartet(tmp_path, monkeypatch):
    pfad = tmp_path / "t.db"
    original = db.connect
    monkeypatch.setattr(meine.db, "connect", lambda: original(pfad))
    uni = [{"ticker": "AAA", "market": "US"}, {"ticker": "BBB", "market": "US"}]
    abrufe = []

    def holen(symbol):
        abrufe.append(symbol)
        return _q(("2026-09-30", 2.0), ("2025-09-30", 1.0)) if symbol == "AAA" else None

    assert meine.quartale_holen(uni, date(2026, 12, 22), holen) == 1
    meine.quartale_holen(uni, date(2026, 12, 29), holen)
    assert sorted(abrufe) == ["AAA", "BBB", "BBB"]  # gescheiterte erneut, frische erst nach vier Wochen


def test_datenkorrekturen_margen_und_verwalter():
    fin = pd.DataFrame({"revenue": [10.0] * 3, "net": [1.0, 1.0, 12.0], "debt": [5.0] * 3, "cash": [1.0] * 3,
                        "ebitda": [2.0] * 3}, index=pd.to_datetime(["2023-12-31", "2024-12-31", "2025-12-31"]))
    kz = eignung.web(fin, False)
    assert "mg" not in kz and kz["mgx"] == 1 and kz["nd"] == 2.0
    am = eignung.web(fin, False, verwalter=True)
    assert "nd" not in am and am["am"] == 1


def test_doppelnotierungen():
    kz = {"gj": "2025-12-31", "ug": 10.0, "mg": 30.0}
    rows = [{"t": "AAA", "m": "US", "n": "Alpha Inc. (Class C)", "kz": kz},
            {"t": "AAAL", "m": "US", "n": "Alpha Inc. (Class A)", "kz": kz},
            {"t": "BB", "m": "US", "n": "Beta Holding", "kz": kz},
            {"t": "BB.AS", "m": "EU", "n": "Beta", "kz": dict(kz)},
            {"t": "H.AS", "m": "EU", "n": "Gamma N.V.", "kz": kz},
            {"t": "HH.AS", "m": "EU", "n": "Gamma Holding", "kz": {**kz, "mg": 15.0}}]
    meine.doppelnotierungen(rows)
    assert rows[0]["dl"] == rows[1]["dl"] == "US:AAA" and rows[2]["dl"] == rows[3]["dl"]
    assert "dl" not in rows[4] and "dl" not in rows[5]  # eigene Abschlüsse: zwei Firmen


def test_ranking_json_mit_signalen_und_sektor_ersatz(tmp_path):
    ranked = pd.DataFrame([{"ticker": "AAA", "market": "US", "sector": "Technology", "rang": 1, "score": 1.0,
                            "daten_luecken": 0}])
    tage = pd.bdate_range("2026-01-05", "2026-12-21")
    prices = pd.DataFrame({"AAA": range(100, 100 + len(tage))}, index=tage, dtype=float)
    with db.connect(tmp_path / "t.db") as conn:
        db.save_ranking(conn, "2026-12-15", ranked)
        db.save_ranking(conn, "2026-12-22", ranked.assign(sector="Unbekannt"))
        meine.speichern(conn, pd.DataFrame([{"ticker": "AAA", "market": "US", "termin": "2027-01-29", "termin_ca": 1}]),
                        prices, date(2026, 12, 22))
        zeile = web.ranking_rows(conn, "2026-12-22", {}, {})[0]
        meine.speichern(conn, pd.DataFrame([{"ticker": "AAA", "market": "US"}]), prices, date(2026, 12, 29))
        freitage, signale = meine.laden(conn, "2026-12-29")
    assert zeile["s"] == "Technology" and zeile["et"] == "2027-01-29" and zeile["ee"] == 1 and zeile["fr"][0] > 0
    assert freitage[0] == "2026-12-25" and signale[("AAA", "US")]["et"] == "2027-01-29"  # Termin bleibt stehen


def test_letzter_kurstag_meldet_verschwundene_aktien(tmp_path):
    tage = pd.bdate_range("2026-01-05", "2026-12-22")
    prices = pd.DataFrame({f"X{i}": range(100, 100 + len(tage)) for i in range(40)}, index=tage, dtype=float)
    prices.loc["2026-11-25":, "X0"] = float("nan")  # am 24.11. zuletzt gehandelt
    metrics = pd.DataFrame([{"ticker": f"X{i}", "market": "US"} for i in range(40)] + [{"ticker": "NIE", "market": "US"}])
    with db.connect(tmp_path / "t.db") as conn:
        conn.executescript("CREATE TABLE kurs_signale (ticker TEXT NOT NULL, market TEXT NOT NULL, datum TEXT NOT NULL,"
                           "freitage TEXT, termin TEXT, termin_ca INTEGER, PRIMARY KEY (ticker, market));")  # alte Tabelle
        meine.speichern(conn, metrics, prices, date(2026, 12, 23))
        _, signale = meine.laden(conn, "2026-12-23")
        assert {k[0]: s["lk"] for k, s in signale.items() if "lk" in s} == {"X0": "2026-11-24", "NIE": ""}
        meine.speichern(conn, metrics, pd.DataFrame(), date(2026, 12, 24))  # Yahoo-Ausfall: letzter Kurstag bleibt
        _, signale = meine.laden(conn, "2026-12-24")
        assert sum("lk" in s for s in signale.values()) == 2
        conn.executemany("INSERT INTO kurs_signale (ticker, market, datum) VALUES (?, 'US', '2025-01-06')",
                         [(f"ALT{i}",) for i in range(30)])  # früher aus dem Index gefallen: zählt nicht mit
        _, signale = meine.laden(conn, "2026-12-24")
        assert {k[0] for k, s in signale.items() if "lk" in s} == {"X0", "NIE"}


def test_eingefrorener_kurs_und_fester_uebernahmepreis():
    import math
    tage = pd.bdate_range("2025-12-01", periods=260)
    wackelt = [100 * (1 + 0.02 * math.sin(i * 1.7)) for i in range(260)]
    normal = pd.Series(wackelt, index=tage)
    assert meine.fester_preis(normal) is None and meine.letzter_kurstag(normal) == str(tage[-1].date())
    angebot = pd.Series(wackelt[:160] + [130.0 + 0.1 * (i % 2) for i in range(100)], index=tage)  # Sprung, danach Ruhe
    s, tag, sprung = meine.fester_preis(angebot)
    assert s < 0.1 and tag == str(tage[160].date()) and sprung >= 25
    ruhig = pd.Series([100 + 0.4 * math.sin(i * 1.7) for i in range(260)], index=tage)  # immer schon ruhig: kein Signal
    assert meine.fester_preis(ruhig) is None
    tot = pd.Series([50.0 + i for i in range(100)] + [6.42] * 160, index=tage)
    assert meine.letzter_kurstag(tot) == str(tage[100].date()) and meine.fester_preis(tot) is None


def test_uebernahmen_mit_quelle_und_abstand():
    alle = web.uebernahmen(date(2026, 12, 24))
    assert alle and all(u["a"] in ("fest", "aktien", "beendet") and u["url"].startswith("https://") and u["t"].endswith(".") for u in alle.values())
    assert all(("p" in u) == ("w" in u) for u in alle.values()) and all("p" in u for u in alle.values() if u["a"] == "fest")
    assert web.uebernahmen(date(2028, 1, 1)) == {}  # veraltet: dann zählt nur noch das Kurssignal
    assert web.mit_abstand({"p": 11.0, "w": "GBP"}, 1000.0, "GBp")["ab"] == 10.0
    assert "ab" not in web.mit_abstand({"p": 11.0, "w": "USD"}, 1000.0, "GBp") and "ab" not in web.mit_abstand({"p": 11.0, "w": "USD"}, None, "USD")


def test_jahresumsatz_im_letzten_quartal():
    q = {"2025-03-31": 100.0, "2025-06-30": 110.0, "2025-09-30": 120.0, "2025-12-31": 500.0, "2026-03-31": 105.0}
    j = {"2025-12-31": {"TotalRevenue": 500.0}}
    assert meine.ohne_jahreswerte(q, j)["2025-12-31"] == 170.0
    ohne = meine.ohne_jahreswerte({k: v for k, v in q.items() if k != "2025-03-31"}, j)
    assert "2025-12-31" not in ohne and len(ohne) == 3
    echt = {**q, "2025-12-31": 300.0}  # starkes Weihnachtsquartal, aber nicht das ganze Jahr
    assert meine.ohne_jahreswerte(echt, {"2025-12-31": {"TotalRevenue": 630.0}}) == echt and meine.ohne_jahreswerte(q, {}) == q


def test_schaetzung_der_besser_verfolgten_notierung():
    a, b = {"k": 200.0, "kz": {"kn": 44.0}}, {"k": 200.0, "kz": {"kn": 25.0, "kl": 29.0}}
    meine.schaetzung_abgleichen([a, b])
    assert a["kz"]["kn"] == 25.0 and b["kz"]["kn"] == 25.0
    klasse = {"k": 90.0, "kz": {"kn": 14.0}}  # andere Aktiengattung mit anderem Kurs: bleibt
    meine.schaetzung_abgleichen([klasse, b])
    assert klasse["kz"]["kn"] == 14.0


def test_nach_zahlentermin_wird_neu_geholt_und_der_gewinn_gespeichert(tmp_path, monkeypatch):
    original = db.connect
    monkeypatch.setattr(meine.db, "connect", lambda: original(tmp_path / "t.db"))
    uni, abrufe = [{"ticker": "AAA", "market": "US"}], []
    q = [{"ende": "2026-09-30", "umsatz": 2.0, "netto": -1.0}, {"ende": "2025-09-30", "umsatz": 1.0, "netto": 0.5}]
    holen = lambda symbol: abrufe.append(symbol) or q
    meine.quartale_holen(uni, date(2026, 11, 2), holen)
    with original(tmp_path / "t.db") as conn:
        assert json.loads(conn.execute("SELECT daten FROM quartal_gewinn").fetchone()[0]) == {"2026-09-30": -1.0, "2025-09-30": 0.5}
        conn.execute("INSERT INTO kurs_signale (ticker, market, datum, freitage, termin, gemeldet) VALUES ('AAA','US','2026-11-09','{}','2027-02-01','2026-11-05')")
    meine.quartale_holen(uni, date(2026, 11, 9), holen)   # Termin 5.11. seit dem Abruf verstrichen
    meine.quartale_holen(uni, date(2026, 11, 16), holen)  # letzter Abruf nur vier Tage nach dem Termin: noch einmal
    meine.quartale_holen(uni, date(2026, 11, 23), holen)  # elf Tage danach geholt: jetzt gilt es
    assert len(abrufe) == 3


def test_verstrichener_zahlentermin_wird_gemerkt(tmp_path):
    with db.connect(tmp_path / "k.db") as conn:
        for tag, termin in ((date(2026, 11, 2), "2026-11-05"), (date(2026, 11, 9), "2027-02-01"), (date(2026, 11, 16), "2027-02-01")):
            meine.speichern(conn, pd.DataFrame([{"ticker": "AAA", "market": "US", "termin": termin, "termin_ca": 0}]), pd.DataFrame(), tag)
        z = conn.execute("SELECT termin, gemeldet FROM kurs_signale").fetchone()
    assert (z["termin"], z["gemeldet"]) == ("2027-02-01", "2026-11-05")
