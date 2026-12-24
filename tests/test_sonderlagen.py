"""Besondere Lagen (sonderlagen.py). Alle Firmen und Werte erfunden, ohne Netz."""
import json
from datetime import date
from types import SimpleNamespace

import pandas as pd

from aktien_radar import db, sonderlagen as s

HTML = """<table><tr><th>x</th></tr><tr><td>1</td></tr></table>
<table><thead><tr><th rowspan=2>Effective Date</th><th colspan=2>Added</th><th colspan=2>Removed</th><th rowspan=2>Reason</th></tr>
<tr><th>Ticker</th><th>Security</th><th>Ticker</th><th>Security</th></tr></thead><tbody>
<tr><td>May 4, 2026[1]</td><td>NEU</td><td>Neu Inc.</td><td>ALT</td><td>Alt Corp.[2]</td><td>Market capitalization changes.[3]</td></tr>
<tr><td>April 6, 2026</td><td>KIN</td><td>Kind Co.</td><td></td><td></td><td>S&amp;P 500 constituent Mutter Corp. spun off Kind.[4]</td></tr>
<tr><td>March 2, 2026</td><td>ZZZ</td><td>Zett</td><td>GEK</td><td>Gekauft AG</td><td>Riese Corp. acquired Gekauft.</td></tr>
<tr><td>February 2, 2026</td><td>VOR (now VAX)[5]</td><td>Vorne</td><td>BR.B</td><td>Bee</td><td>Spun off from Alpha.</td></tr></tbody></table>"""


def test_ereignisse_nur_rauswurf_und_abspaltung():
    t = s.tabelle(HTML)
    e = s.ereignisse("S&P 500", t)
    assert [(x["art"], x["ticker"], x["datum"], x["name"]) for x in e] == [
        ("raus", "ALT", "2026-05-04", "Alt Corp."), ("ab", "KIN", "2026-04-06", "Kind Co."), ("ab", "VAX", "2026-02-02", "Vorne")]
    assert [x["art"] for x in s.ereignisse("S&P 400", t)] == ["ab", "ab"]  # ein Abstieg aus dem kleineren Index zählt nicht
    assert s.tabelle("<table><tr><th>a</th></tr><tr><td>1</td></tr></table>").empty


def test_kuerzel():
    assert [s.kuerzel(x) for x in ("BRK.B", "VSCO (now VSXY)[119]", float("nan"), "—", "ABC[3]")] == ["BRK-B", "VSXY", None, None, "ABC"]


def test_lauf_schreibt_und_uebersteht_einen_ausfall(tmp_path, monkeypatch):
    original = db.connect
    monkeypatch.setattr(s.db, "connect", lambda: original(tmp_path / "s.db"))
    monkeypatch.setattr(s, "ZIEL", tmp_path / "web" / "sonder.json")
    with s.db.connect() as conn:
        zeile = ("d1", "Erika Muster", "XX01", "selbst", "NVX", "Novix", "P", "2026-05-20", "2026-06-01", 1001, 15000, 12)
        conn.executemany("INSERT INTO kongress_trades VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", [
            (zeile[0], 1, *zeile[1:]), (zeile[0], 2, *zeile[1:]),  # derselbe Kauf in zwei Konten
            ("d2", 1, "Max Beispiel", "XX02", "selbst", "NVX", "Novix", "S (partial)", "2026-05-22", "2026-06-02", 1001, 15000, 11),
            ("d3", 1, "Max Beispiel", "XX02", "selbst", "NVX", "Novix", "P", "2020-05-22", "2026-06-02", 1001, 15000, 2200)])
    tage = pd.bdate_range("2026-01-01", "2026-06-10")
    kurse = lambda sym, start: pd.DataFrame({x: [200.0 if x == "ALT" and t >= pd.Timestamp("2026-06-01") else 100.0 for t in tage] for x in sym if x != "KIN"}, index=tage)
    heute = date(2026, 6, 10)
    s.run(heute, lambda url: SimpleNamespace(text=HTML, raise_for_status=lambda: None), kurse)
    a = json.loads((tmp_path / "web" / "sonder.json").read_text())
    assert a["raus"] == [{"t": "ALT", "n": "Alt Corp.", "d": "2026-05-04", "r": 100.0, "x": 0.0, "bis": "2026-06-10"}]
    assert [x["t"] for x in a["ab"]] == ["KIN", "VAX"] and "r" not in a["ab"][0]  # ohne Kurs keine erfundene Zahl
    assert a["pol"]["aktien"]["NVX"][:3] == [1, 1, "2026-05-22"] and len(a["pol"]["aktien"]["NVX"][3]) == 2

    def kaputt(url):
        raise OSError("gesperrt")
    s.run(heute, kaputt, lambda sym, start: pd.DataFrame())  # alles gesperrt: Liste und letzte Werte bleiben
    assert json.loads((tmp_path / "web" / "sonder.json").read_text())["raus"] == a["raus"]


def test_abspaltung_meint_die_neue_firma():
    assert s.abgespalten("KIN was spun off from Mutter.", "KIN", "Kind Co.") and s.abgespalten("Mutter spun off new Kind.", "KIN", "Kind (new)")
    assert not s.abgespalten("PTX replaced NVR after it spun off assets into a new company.", "PTX", "Petrix")
