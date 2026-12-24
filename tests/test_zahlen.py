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


def test_lauf_schreibt_in_die_kursdateien(tmp_path, monkeypatch):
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
    d = json.loads((ordner / "00.json").read_text())
    a = d["US:AAA"]["z"]
    assert a["e"] == ["2022-12", "2023-12", "2024-12", "2025-12"] and a["u"][0] == 100 and a["f"] == [5, 5, 5, 5]
    assert a["k"]["j"] == 20 and a["k"]["m"] == 20  # 4 $ × 50 Mio. Aktien / 10 Mio. $ Gewinn
    assert a["qu"][-1] == ["2026-03", 30, 20.0]
    assert "k" not in d["US:BBB"]["z"]  # Börsenwert passt nicht zur Aktienzahl
    assert d["EU:PEN.L"]["z"]["k"]["j"] == 20  # Kurs in Pence
    assert "z" not in d["US:OHNE"]
