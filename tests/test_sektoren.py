from datetime import date

import numpy as np
import pandas as pd
import pytest

from aktien_radar import sektoren
from aktien_radar.sektoren import GESAMT, berechnen, waehrung, zusammenfassung

BIS = date(2026, 12, 5)
TAGE = pd.bdate_range(end="2026-12-04", periods=300)


def _meta(rows):
    return pd.DataFrame(rows, columns=["symbol", "market", "sector", "currency", "market_cap", "name"])


def _linear(start, ende, n=len(TAGE)):
    return np.linspace(start, ende, n)


def test_waehrung_aus_yahoo_und_kuerzel():
    assert waehrung("SHEL.L", "EU", "GBp") == "GBP"
    assert waehrung("SHEL.L", "EU", None) == "GBP"
    assert waehrung("NESN.SW", "EU") == "CHF"
    assert waehrung("AIR.PA", "EU") == "EUR"
    assert waehrung("SAP", "DE") == "EUR"
    assert waehrung("AAPL", "US") == "USD"
    assert waehrung("0005.HK", "INT") == "HKD"


def test_gleichgewichtet_ist_durchschnitt_der_aktien_und_basis_100():
    # 5 Technologiewerte mit +0 %, +10 %, +20 %, +30 %, +40 % über das ganze Jahr
    prices = pd.DataFrame({f"T{i}": _linear(100, 100 + 10 * i) for i in range(5)}, index=TAGE)
    meta = _meta([[f"T{i}", "DE", "Technology", "EUR", 1e9 * (i + 1), f"Tech {i}"] for i in range(5)])
    d = berechnen(prices, meta, pd.DataFrame(), BIS)["maerkte"]["DE"]
    reihe = d["fenster"]["1J"]["s"]["Technology"]["eq"]["eur"]
    assert reihe[0] == 100
    rel = prices.loc[pd.Timestamp(d["fenster"]["1J"]["d"][0]):]
    erwartet = (rel.iloc[-1] / rel.iloc[0]).mean() * 100
    assert reihe[-1] == pytest.approx(erwartet, abs=0.01)
    # Nach Börsenwert: der größte Wert (+40 %) zählt mehr, also liegt der Index über dem Durchschnitt
    assert d["fenster"]["1J"]["s"]["Technology"]["cap"]["eur"][-1] > reihe[-1]
    assert d["datum"] == "2026-12-04"
    assert d["sektoren"]["Technology"]["n"] == 5
    assert d["sektoren"]["Technology"]["top"][0] == "Tech 4"
    assert "lok" not in d["fenster"]["3M"]["s"]["Technology"]["eq"]  # nur Euro-Aktien: keine doppelte Reihe
    assert d["fremdwaehrung"] is False


def test_boersenwert_gewicht_am_start_ohne_blick_in_die_zukunft():
    # Zwei gleich große Firmen heute; A hat sich verdoppelt, war am Start also halb so groß wie B.
    prices = pd.DataFrame({"A": _linear(50, 100), "B": _linear(100, 100), "C": _linear(100, 100),
                           "D": _linear(100, 100), "E": _linear(100, 100)}, index=TAGE)
    meta = _meta([[s, "US", "Energy", "USD", 1e9, s] for s in "ABCDE"])
    fx = pd.DataFrame({"USD": 1.0}, index=TAGE)
    d = berechnen(prices, meta, fx, BIS)["maerkte"]["US"]
    fenster = d["fenster"]["1J"]
    rel_a = prices["A"].loc[pd.Timestamp(fenster["d"][0])]
    w = np.array([1e9 / (100 / rel_a), 1e9, 1e9, 1e9, 1e9])  # Startgewichte
    erwartet = (w * np.array([100 / rel_a, 1, 1, 1, 1])).sum() / w.sum() * 100
    assert fenster["s"]["Energy"]["cap"]["eur"][-1] == pytest.approx(erwartet, abs=0.01)


def test_waehrungseffekt_getrennt_ausgewiesen():
    # US-Aktien mit konstantem Kurs, der Dollar verliert 10 % gegenüber dem Euro
    prices = pd.DataFrame({f"U{i}": 100.0 for i in range(5)}, index=TAGE)
    meta = _meta([[f"U{i}", "US", "Healthcare", "USD", 1e9, f"U{i}"] for i in range(5)])
    fx = pd.DataFrame({"USD": _linear(1.0, 1.1)}, index=TAGE)  # USD pro Euro steigt -> Dollar schwächer
    d = berechnen(prices, meta, fx, BIS)["maerkte"]["US"]
    s = d["fenster"]["1J"]["s"]["Healthcare"]["eq"]
    assert s["lok"][-1] == pytest.approx(100)
    start_fx = fx["USD"].loc[pd.Timestamp(d["fenster"]["1J"]["d"][0])]
    assert s["eur"][-1] == pytest.approx(start_fx / 1.1 * 100, abs=0.01)
    assert d["fremdwaehrung"] is True


def test_fehlender_wechselkurs_wird_ausgewiesen_statt_markt_zu_verlieren():
    prices = pd.DataFrame({f"S{i}": _linear(100, 120) for i in range(6)}, index=TAGE)
    meta = _meta([[f"S{i}", "EU", "Industrials", "EUR", 1e9, ""] for i in range(5)]
                 + [["S5", "EU", "Industrials", "SEK", 1e9, ""]])
    daten = berechnen(prices, meta, pd.DataFrame(), BIS)
    d = daten["maerkte"]["EU"]
    assert d["sektoren"]["Industrials"]["n"] == 6
    assert d["ohne_fx"] == ["SEK"] and daten["maerkte"]["ALL"]["ohne_fx"] == ["SEK"]
    assert berechnen(prices.iloc[:, :5], meta.iloc[:5], pd.DataFrame(), BIS)["maerkte"]["EU"]["ohne_fx"] == []


def test_nur_abgeschlossene_tage_und_kleine_sektoren_ausgeblendet():
    tage = pd.bdate_range(end="2026-12-05", periods=300)  # letzter Tag = Lauftag (Sitzung läuft noch)
    prices = pd.DataFrame({f"X{i}": _linear(100, 110, len(tage)) for i in range(7)}, index=tage)
    meta = _meta([[f"X{i}", "DE", "Industrials", "EUR", 1e9, ""] for i in range(5)]
                 + [["X5", "DE", "Utilities", "EUR", 1e9, ""], ["X6", "DE", None, "EUR", 1e9, ""]])
    d = berechnen(prices, meta, pd.DataFrame(), BIS)["maerkte"]["DE"]
    assert d["datum"] == "2026-12-04"
    assert "Utilities" not in d["sektoren"] and d["klein"] == {"Utilities": 1}
    assert set(d["sektoren"]) == {"Industrials", GESAMT}


def test_pence_sprung_und_veraltete_reihe():
    base = _linear(100, 110)
    glitch = base.copy()
    glitch[200:203] = glitch[200:203] / 100  # Yahoo liefert drei Tage in Pfund statt Pence
    prices = pd.DataFrame({"P0": glitch, **{f"P{i}": base for i in range(1, 5)}}, index=TAGE)
    prices["ALT"] = base
    prices.iloc[-20:, prices.columns.get_loc("ALT")] = np.nan  # Kursreihe endet vor 4 Wochen
    meta = _meta([[c, "EU", "Energy", "GBP", 1e9, ""] for c in prices.columns])
    fx = pd.DataFrame({"GBP": 0.85}, index=TAGE)
    d = berechnen(prices, meta, fx, BIS)["maerkte"]["EU"]
    reihe = d["fenster"]["1J"]["s"]["Energy"]["eq"]["eur"]
    assert max(reihe) < 115 and min(reihe) > 95
    assert d["sektoren"]["Energy"]["n"] == 5


def test_alle_maerkte_und_zusammenfassung():
    prices = pd.DataFrame({**{f"D{i}": _linear(100, 110) for i in range(5)},
                           **{f"U{i}": _linear(100, 130) for i in range(5)}}, index=TAGE)
    meta = _meta([[f"D{i}", "DE", "Technology", "EUR", 1e9, ""] for i in range(5)]
                 + [[f"U{i}", "US", "Technology", "USD", 1e9, ""] for i in range(5)])
    fx = pd.DataFrame({"USD": 1.0}, index=TAGE)
    daten = berechnen(prices, meta, fx, BIS)
    assert set(daten["maerkte"]) == {"DE", "US", "ALL"}
    assert daten["maerkte"]["ALL"]["sektoren"]["Technology"]["n"] == 10
    rows = zusammenfassung(daten)
    de = [r for r in rows if r["market"] == "DE" and r["sektor"] == "Technology" and r["gewichtung"] == "eq"
          and r["waehrung"] == "eur"][0]
    assert de["chg_1j"] == pytest.approx(daten["maerkte"]["DE"]["fenster"]["1J"]["s"]["Technology"]["eq"]["eur"][-1] - 100)
    assert de["chg_1t"] == pytest.approx((prices["D0"].iloc[-1] / prices["D0"].iloc[-2] - 1) * 100, abs=0.01)
    assert all(r["chg_3m"] is not None for r in rows)


def test_speichern_in_datenbank(tmp_path):
    from aktien_radar import db

    rows = [{"market": "DE", "sektor": "Technology", "gewichtung": "eq", "waehrung": "eur", "n": 5,
             "stand": "2026-12-04", "chg_1t": 0.5, "chg_1m": 1.0, "chg_3m": 2.0, "chg_1j": 3.0}]
    with db.connect(tmp_path / "t.db") as conn:
        db.save_sektoren(conn, "2026-12-05", rows)
        db.save_sektoren(conn, "2026-12-05", rows)  # gleicher Tag ersetzt
        n = conn.execute("SELECT COUNT(*) FROM sektor_performance").fetchone()[0]
    assert n == 1


def test_sektor_namen_deutsch():
    assert sektoren.SEKTOR_DE["Consumer Defensive"] == "Defensiver Konsum"
    assert len(sektoren.SEKTOR_DE) == 11


def test_boersenwert_nur_bei_ausreichender_abdeckung():
    prices = pd.DataFrame({f"H{i}": _linear(100, 100 + 5 * i) for i in range(10)}, index=TAGE)
    caps = [1e9] * 7 + [None] * 3  # 70 % Abdeckung: zu wenig
    meta = _meta([[f"H{i}", "DE", "Healthcare", "EUR", caps[i], ""] for i in range(10)])
    d = berechnen(prices, meta, pd.DataFrame(), BIS)["maerkte"]["DE"]
    assert "cap" not in d["fenster"]["3M"]["s"]["Healthcare"] and "cap" not in d["sektoren"]["Healthcare"]["t1"]
    assert d["sektoren"]["Healthcare"]["top"] is None
    assert "eq" in d["fenster"]["3M"]["s"]["Healthcare"]


def test_briefing_abschnitt_sektoren():
    from aktien_radar.briefing import sektor_section

    rows = [{"market": "DE", "sektor": s, "gewichtung": "eq", "waehrung": "eur", "n": 10, "stand": "2026-12-04",
             "chg_1t": 0.1, "chg_1m": 1.0, "chg_3m": v, "chg_1j": 2.0}
            for s, v in [("Technology", -10.0), ("Healthcare", 8.1), ("Industrials", 1.0), ("Energy", 0.5),
                         ("Real Estate", -0.6), ("Utilities", 3.0), (GESAMT, -4.5)]]
    rows.append({**rows[0], "gewichtung": "cap", "chg_3m": 99.0})
    text = "\n".join(sektor_section(pd.DataFrame(rows)))
    assert "stärkste Gesundheit +8,1 %, Versorger +3,0 %, Industrie +1,0 %" in text
    assert "schwächste Technologie -10,0 %" in text and "alle Aktien -4,5 %" in text
    assert "99" not in text and "nicht im Score" in text
    assert sektor_section(None) == [] and sektor_section(pd.DataFrame()) == []


def test_aktiengattungen_zaehlen_als_eine_firma():
    # Alphabet A und C (gleicher Kurs +50 %) plus vier Werte ohne Veränderung; Yahoo meldet bei beiden Gattungen
    # den Börsenwert der ganzen Firma
    prices = pd.DataFrame({"GOOGL": _linear(100, 150), "GOOG": _linear(100, 150),
                           **{f"C{i}": _linear(100, 100) for i in range(4)}}, index=TAGE)
    meta = _meta([["GOOGL", "US", "Communication Services", "USD", 4e12, "Alphabet Inc. (Class A)"],
                  ["GOOG", "US", "Communication Services", "USD", 4e12, "Alphabet Inc. (Class C)"]]
                 + [[f"C{i}", "US", "Communication Services", "USD", 4e12, f"Firma {i}"] for i in range(4)])
    fx = pd.DataFrame({"USD": 1.0}, index=TAGE)
    d = berechnen(prices, meta, fx, BIS)["maerkte"]["US"]
    f = d["fenster"]["1J"]
    rel = prices["GOOGL"].iloc[-1] / prices["GOOGL"].loc[pd.Timestamp(f["d"][0])]
    assert f["s"]["Communication Services"]["eq"]["eur"][-1] == pytest.approx((rel + 4) / 5 * 100, abs=0.01)
    assert d["sektoren"]["Communication Services"]["n"] == 5
