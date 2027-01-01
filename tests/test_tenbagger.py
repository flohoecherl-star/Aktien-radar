"""Tenbagger-Bereich und SEC-Zahlen (tenbagger.py, secdaten.py). Alle Werte erfunden."""
import json
from datetime import date

import pandas as pd

from aktien_radar import secdaten as sec
from aktien_radar import tenbagger as t


def _z(beginn, ende, wert, eingereicht, form="10-K"):
    return [beginn, ende, wert, eingereicht, form, "0000000001-25-000001"]


def _firma(**extra):
    jahr = lambda n, w, f: _z(f"{n}-01-01", f"{n}-12-31", w, f)
    g = {"Revenues": {"USD": [jahr(2022, 100.0, "2023-02-01"), jahr(2023, 120.0, "2024-02-01"), jahr(2024, 150.0, "2025-02-01"),
                              jahr(2025, 200.0, "2026-02-01"), _z("2025-10-01", "2025-12-31", 60.0, "2026-02-01")]},
         "NetIncomeLoss": {"USD": [jahr(2025, 20.0, "2026-02-01")]},
         "CostOfRevenue": {"USD": [jahr(2025, 80.0, "2026-02-01")]},
         "ResearchAndDevelopmentExpense": {"USD": [jahr(2025, 30.0, "2026-02-01")]},
         "Assets": {"USD": [_z(None, "2025-12-31", 300.0, "2026-02-01")]}}
    return {**g, **extra}


def test_merkmale_nur_volle_jahre_und_nur_was_schon_bekannt_war():
    m = sec.merkmale(_firma())
    assert m["umsatz"] == 200.0 and m["brutto"] == 120.0  # Quartal zählt nicht; Bruttogewinn aus Umsatz minus Kosten
    assert round(m["wachstum3"], 3) == 0.26
    assert t.erfuellt(m)
    assert sec.merkmale(_firma(), bis="2025-06-30")["umsatz"] == 150.0


def test_regel_grenzen():
    gut = {"umsatz": 100.0, "gewinn": 1.0, "forschung": 8.0, "brutto": 30.0, "vermoegen": 100.0}
    assert t.erfuellt(gut)
    for schlecht in ({"gewinn": 0.0}, {"forschung": 7.9}, {"brutto": 29.9}, {"forschung": None}, {"vermoegen": 0}):
        assert not t.erfuellt({**gut, **schlecht})


def test_wette_nur_mit_kleinem_verlust():
    m = {"umsatz": 100.0, "vermoegen": 100.0, "forschung": 10.0, "brutto": 40.0}
    assert t.wette({**m, "gewinn": -10.0}) and not t.erfuellt({**m, "gewinn": -10.0})
    assert not t.wette({**m, "gewinn": -20.0}) and not t.wette({**m, "gewinn": 5.0})
    assert not t.wette({**m, "gewinn": -10.0, "forschung": 5.0}) and not t.wette({**m, "gewinn": None})


def test_geldpolster_und_geldmarge():
    m = {"ende": "2025-12-31", "umsatz": 200.0, "gewinn": -10.0, "forschung": 30.0, "brutto": 90.0, "vermoegen": 200.0, "fcf": -20.0, "reicht": 2.5}
    z = t.zeile("US:X", {"n": "X", "s": "Y"}, m, 1e9, 1.0, 1.0)
    assert z["fm"] == -10.0 and z["rj"] == 2.5


def test_aktienfaktor_ist_unabhaengig_von_splits():
    # 2024 ein Split 1:2: Der Bericht für 2024 nennt auch 2023 schon verdoppelt
    w = {"shares": [_z("2022-01-01", "2022-12-31", 100.0, "2024-02-01"), _z("2023-01-01", "2023-12-31", 110.0, "2024-02-01"),
                    _z("2023-01-01", "2023-12-31", 220.0, "2025-02-01"), _z("2024-01-01", "2024-12-31", 242.0, "2025-02-01")]}
    f = sec.aktienfaktor({"WeightedAverageNumberOfDilutedSharesOutstanding": w}, "2022-12-31", "2024-12-31")
    assert round(f, 3) == 1.21


def test_yahoo_werte():
    j = {"2022-12-31": {"NetIncome": 1.0, "TotalRevenue": 100.0, "OrdinarySharesNumber": 10.0},
         "2025-12-31": {"NetIncome": 5.0, "TotalRevenue": 133.1, "GrossProfit": 60.0, "TotalAssets": 150.0,
                        "OrdinarySharesNumber": 11.0}}
    m = t.aus_yahoo(j, 0.1)
    assert round(m["wachstum3"], 3) == 0.1 and round(m["aktien3"], 3) == 0.1 and t.erfuellt(m)
    assert t.aus_yahoo(j, None) is None  # ohne F&E-Angabe nicht prüfbar


def test_buch_behaelt_herausgefallene_firmen():
    idx = pd.to_datetime(["2026-01-01", "2026-02-01", "2026-03-01"])
    kurse = pd.DataFrame({"AAA": [10.0, 12.0, 15.0], "BBB": [10.0, 9.0, 5.0]}, index=idx)
    alt = {"US:AAA": {"n": "A", "d": "2026-02-10"}, "US:BBB": {"n": "B", "d": "2026-01-10"}, "US:WEG": {"n": "W", "d": "2026-01-10", "f": 0.2}}
    b = t.buch_fuehren(alt, [{"k": "US:AAA", "n": "A"}, {"k": "US:NEU", "n": "N"}], kurse, date(2026, 3, 5))
    assert b["US:AAA"]["f"] == 1.25 and "raus" not in b["US:AAA"]
    assert b["US:BBB"]["f"] == 0.5 and b["US:BBB"]["raus"] == "2026-03-05"
    assert b["US:WEG"]["f"] == 0.2 and b["US:NEU"]["d"] == "2026-03-05"


def test_studie_und_texte_passen_zur_seite():
    s = json.loads(t.STUDIE.read_text(encoding="utf-8"))
    assert s["regel"]["quote"] > s["rest"]["quote"] and s["probe_regel"]["quote"] > s["probe_rest"]["quote"]
    assert {"gewinn", "forschung", "brutto", "klein", "wachstum", "kuv"} <= set(s["merkmale"]) and s["beispiele"]
    for k, x in json.loads(t.TEXTE.read_text(encoding="utf-8")).items():
        assert ":" in k and x["d"] and x["q"].startswith("https://")


def test_rueckschau_hat_alle_spalten_und_jahre():
    r = json.loads((t.STUDIE.parent / "rueckschau.json").read_text(encoding="utf-8"))
    assert r["spalten"] == ["j", "w", "ug", "mg", "ro", "nd", "kg", "ak", "g3", "fc", "tb", "f", "c", "u1"]
    jahre = {z[0] for z in r["zeilen"]}
    assert jahre == {int(j) for j in r["index"]} and all(len(z) == 14 for z in r["zeilen"])
    assert len({(z[12], z[0]) for z in r["zeilen"]}) == len(r["zeilen"])  # jede Firma je Jahr höchstens einmal
    assert {"verkauf", "note", "linie", "halten", "warnung"} <= set(r)  # Ergebnisse der anderen Studien sind noch da
    assert all(z[1] >= 1 and z[11] >= -100 for z in r["zeilen"])
    assert abs(sum(r["zahl"][k] for k in ("echt", "berechnet", "weg")) - len(r["zeilen"])) == 0


def test_quartal_und_verlauf():
    q = {"Revenues": [["2025-01-01", "2025-03-31", 50.0, "2025-05-01"], ["2026-01-01", "2026-03-31", 60.0, "2026-05-01"],
                      ["2025-10-01", "2025-12-31", 55.0, "2026-02-01"]]}
    ende, w = sec.quartalswachstum(q)
    assert ende == "2026-03-31" and round(w, 2) == 0.2
    assert sec.quartalswachstum({"Revenues": q["Revenues"][:1]}) is None
    v = sec.verlauf(_firma())
    assert len(v) == 4 and v[-1][0] == "2025-12-31" and v[0][2] is None
    doppelt = _firma()
    doppelt["Revenues"]["USD"].append(_z("2025-01-04", "2026-01-03", 200.0, "2026-02-01"))
    assert [z[0] for z in sec.verlauf(doppelt)][-2:] == ["2024-12-31", "2026-01-03"]


def test_dossiers_haben_quelle_und_datum():
    for k, d in json.loads(t.DOSSIERS.read_text(encoding="utf-8")).items():
        assert ":" in k and date.fromisoformat(d["stand"])
        for art in ("wachstum", "ausblick", "abhaengigkeit", "konkurrenz", "risiken"):
            for f in d.get(art, []):
                assert f["t"].endswith(".") and len(f["t"]) <= 260 and f["q"] and f["url"].startswith("https://")
                assert "2015" <= f["d"][:4] <= d["stand"][:4] and f["d"] <= d["stand"]


def test_steuergutschrift_wird_ausgewiesen():
    g = _firma(IncomeTaxExpenseBenefit={"USD": [_z("2025-01-01", "2025-12-31", -8_000_000.0, "2026-02-01")]},
               NetIncomeLoss={"USD": [_z("2025-01-01", "2025-12-31", 20_000_000.0, "2026-02-01")]},
               Revenues={"USD": [_z("2025-01-01", "2025-12-31", 200_000_000.0, "2026-02-01")]})
    m = {**sec.merkmale(g), "forschung": 30e6, "brutto": 120e6, "vermoegen": 300e6}
    z = t.zeile("US:X", {"n": "X", "s": "Y"}, m, 1e9, 1.0, 1.0)
    assert z["st"] == 8.0 and z["gw"] == 20.0
    m["steuer"] = 5e6  # normale Steuerzahlung
    assert "st" not in t.zeile("US:X", {"n": "X", "s": "Y"}, m, 1e9, 1.0, 1.0)


def test_nicht_mehr_gehandelte_aktien_fallen_heraus():
    idx = pd.to_datetime(["2026-06-01", "2026-06-28"])
    tage = pd.DataFrame({"A": [1.0, 2.0], "B": [1.0, None], **{f"X{i}": [1.0, 1.0] for i in range(40)}}, index=idx)
    alle = {k: k for k in tage} | {"C": "C"}
    assert t.nicht_gehandelt(tage, alle, date(2026, 6, 30)) == {"B", "C"}
    assert t.nicht_gehandelt(tage[["A"]], alle, date(2026, 6, 30)) == set()  # fast alle fehlen: Ausfall der Quelle


class _Antwort:
    def __init__(self, daten=None, code=200):
        self.daten, self.status_code, self.ok = daten, code, code == 200

    def json(self):
        return self.daten


def test_weitere_us_firmen_nur_passende_und_gelistete():
    werte = {"ResearchAndDevelopmentExpense": {1: 20, 2: 20, 3: 1, 4: 20, 5: 20}, "Revenues": {c: 100 for c in range(1, 6)},
             "GrossProfit": {c: 50 for c in range(1, 6)}, "Assets": {c: 100 for c in range(1, 6)},
             "NetIncomeLoss": {1: -10, 2: 5, 3: 5, 4: -90, 5: 5}}
    firmen = {1: {"name": "NEUE FIRMA INC", "tickers": ["NEU"], "exchanges": ["Nasdaq"], "sic": "7372", "sicDescription": "Software"},
              2: {"name": "Freihandel", "tickers": ["FREI"], "exchanges": ["OTC"], "sic": "2834"}}

    def holen(url):
        if "/frames/" in url:
            feld, zeit = url.split("/")[-3], url.split("/")[-1]
            return _Antwort({"data": [{"cik": c, "val": v} for c, v in werte.get(feld, {}).items()] if zeit.startswith("CY2025") else []})
        return _Antwort(firmen[int(url[-15:-5])])
    assert t.vorauswahl(holen, 2026) == {1, 2, 5}  # 3 forscht zu wenig, 4 verliert zu viel
    neu = t.weitere_us({5}, date(2026, 12, 26), holen)
    assert [(u["t"], u["n"], u["s"], u["cik"]) for u in neu] == [("NEU", "Neue Firma Inc", "Information Technology", 1)]
    assert t.weitere_us({5}, date(2026, 12, 26), lambda u: holen(u) if "/frames/" in u else _Antwort(code=403)) == []


def test_berichtsjahr_bleibt_ueber_neujahr_beim_vorjahr():
    assert t.berichtsjahr(date(2026, 12, 28)) == t.berichtsjahr(date(2027, 1, 4)) == t.berichtsjahr(date(2027, 4, 5)) == 2026
    assert t.berichtsjahr(date(2027, 4, 12)) == 2027


def test_vorauswahl_nach_neujahr_fragt_die_fertigen_jahre_ab():
    gefragt = []

    class Leer:
        ok = False

    t.weitere_us(set(), date(2027, 1, 4), holen=lambda url: gefragt.append(url) or Leer())
    zeiten = {url.rsplit("/", 1)[1][:6] for url in gefragt}
    assert zeiten == {"CY2025", "CY2026"}
