"""Musterdepots (muster.py). Kurse erfunden; geprüft wird auch die eingefrorene Liste selbst."""
import json
from collections import Counter
from datetime import date

import numpy as np
import pandas as pd

from aktien_radar import muster

L = {"start": "2026-06-01", "depots": [{"id": "x", "a": [["US:A", "A", 50, ""], ["US:B", "B", 50, ""]]}]}


def _tage(von="2016-01-04", bis="2026-06-30"):
    t = pd.bdate_range(von, bis)
    z = np.random.default_rng(1)
    k = pd.DataFrame({s: 100 * np.cumprod(1 + z.normal(0.0003, 0.01, len(t))) for s in ("US:A", "US:B", muster.WELT_LANG, muster.WELT)}, index=t)
    return k


def test_live_einmal_gekauft_und_nie_veraendert():
    t = pd.bdate_range("2026-06-01", "2026-06-30")
    k = pd.DataFrame({"US:A": np.linspace(100, 200, len(t)), "US:B": 50.0}, index=t)
    x = muster.live(k, muster.gewichte(L["depots"][0]), pd.Timestamp("2026-06-01"))
    assert x["d"][0] == "2026-06-01" and x["d"][-1] == "2026-06-30" and x["w"][0] == 100 and x["w"][-1] == 150
    assert x["a"] == {"US:A": 100.0, "US:B": 0.0}
    assert muster.live(k.iloc[:1], muster.gewichte(L["depots"][0]), pd.Timestamp("2026-06-01")) is None  # am Starttag gibt es noch nichts zu messen


def test_verschwundene_aktie_zaehlt_mit_letztem_kurs():
    t = pd.bdate_range("2026-06-01", "2026-06-30")
    b = pd.Series(50.0, index=t)
    b.iloc[5:] = np.nan
    b.iloc[4] = 25.0
    x = muster.live(pd.DataFrame({"US:A": 100.0, "US:B": b}, index=t), muster.gewichte(L["depots"][0]), pd.Timestamp("2026-06-01"))
    assert x["w"][-1] == 75 and x["a"]["US:B"] == -50.0


def test_krise_und_rueckgang():
    k = _tage()
    a, b = pd.Timestamp("2020-02-14"), pd.Timestamp("2020-03-20")
    for s in ("US:A", "US:B"):
        v = k[s].copy()
        v[(v.index >= a) & (v.index <= b)] = np.linspace(v[a], v[a] * 0.6, ((v.index >= a) & (v.index <= b)).sum())
        v[v.index > b] = v[v.index > b] / v[v.index > b].iloc[0] * v[a] * 0.6
        k[s] = v
    d = muster.berechnen(L, k, date(2026, 7, 1))
    x = d["depots"]["x"]
    assert x["kr"][1] == -40.0 and x["tief"][0] <= -40 and len(d["krisen"]) == 4
    assert x["live"]["d"][0] == "2026-06-01" and d["welt"]["live"]["w"][0] == 100
    assert 5 < x["v"] < 25 and abs(x["gl"]) < 0.3


def test_ohne_genug_kurse_keine_zahl():
    k = _tage("2021-01-04")
    assert muster.berechnen(L, k, date(2026, 7, 1))["depots"]["x"]["kr"][:2] == [None, None]


def test_eingefrorene_listen_halten_ihre_grenzen():
    d = json.loads(muster.LISTE.read_text(encoding="utf-8"))
    assert [x["id"] for x in d["depots"]] == ["ruhig", "dividende", "wachstum", "zukunft", "ausgewogen"]
    for x in d["depots"]:
        k = [a[0] for a in x["a"]]
        assert len(k) == len(set(k)) and all(a[3] for a in x["a"])
        assert abs(sum(a[2] for a in x["a"] + x.get("etf", [])) - 100) < 0.2
        assert max(Counter(a[2] for a in x["a"])) <= 15
        assert min(len(x[f]) for f in ("regel", "plus", "minus")) >= 3 and x["idee"] and x["passt"] and x["nicht"]
        assert "perfekt" not in json.dumps(x, ensure_ascii=False).lower()
    assert len(muster.symbole(d)) >= 45
