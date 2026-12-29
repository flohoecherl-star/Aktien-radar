"""Tagesstand für Favoriten und Depot (tagesstand.py). Alle Werte erfunden."""
import json
from datetime import date

import pandas as pd

from aktien_radar import tagesstand as k

GESTERN, HEUTE = date(2026, 6, 29), date(2026, 6, 30)


def test_kurse_luecken_und_alte_meldungen():
    liste = {s: {"name": s[3:]} for s in ("US:A", "US:B", "US:C", "US:D")}
    kurse = {"US:A": [(GESTERN, 10.0), (HEUTE, 11.0)], "US:B": [(HEUTE, 5.0)], "US:C": [(date(2026, 6, 1), 7.0)]}
    alt = {"m": [{"k": "US:A", "d": "2026-06-28"}, {"k": "US:A", "d": "2026-06-01"}, {"k": "US:WEG", "d": "2026-06-29"}]}
    out = k.tagesstand(liste, kurse, {"US:A": 10.5, "US:B": 50.0}, alt, HEUTE)
    assert out["k"] == {"US:A": {"p": 11.0, "t": "2026-06-30", "v": 10.0}}
    assert out["ohne"] == ["B", "C", "D"]  # Sprung wie bei einem Split, zu alt, gar kein Kurs
    assert out["m"] == [{"k": "US:A", "d": "2026-06-28"}]


def test_main_ohne_private_dokumente_als_kauf(tmp_path, monkeypatch):
    (tmp_path / "s.json").write_text(json.dumps({"_favoriten": {"f": {"US:A": {"n": "Alpha"}}}, "_plan": {"summe": 1},
                                                 "_papier": {"l": [{"k": "US:C", "n": "Gamma"}, {"k": "US:D", "n": "Delta", "x": {"p": 1}}]},
                                                 "x1": {"k": "DE:B", "name": "Beta"}}))
    (tmp_path / "r.json").write_text(json.dumps({"rows": [{"m": "US", "t": "A", "cur": "USD", "k": 9.0}]}))
    monkeypatch.setattr(k, "kurse_in_euro", lambda liste, cur, heute: {s: [(HEUTE, 9.5)] for s in liste})
    monkeypatch.setattr(k, "sammeln", lambda *a: {"aktien": []})
    assert k.main(str(tmp_path / "s.json"), str(tmp_path / "r.json"), HEUTE) == 0
    assert set(json.loads((tmp_path / "tag.json").read_text())["k"]) == {"US:A", "DE:B", "US:C"}  # offener Papierkauf ja, verkaufter nein


def test_umrechnung_pence_und_waehrung():
    idx = pd.to_datetime(["2026-06-29", "2026-06-30"])
    preise = pd.DataFrame({"ABC.L": [1000.0, 2000.0], "XYZ": [11.0, 22.0]}, index=idx)
    fx = pd.DataFrame({"GBP": [0.5, 0.8], "USD": [1.1, 1.1]}, index=idx)
    out = k.kurse_in_euro(["EU:ABC.L", "US:XYZ"], {"EU:ABC.L": "GBp", "US:XYZ": "USD"}, HEUTE,
                          holen=lambda s: preise, holen_fx=lambda c, ab: fx)
    assert [round(v, 2) for _, v in out["EU:ABC.L"]] == [20.0, 25.0]
    assert [round(v, 2) for _, v in out["US:XYZ"]] == [10.0, 20.0]


def test_neues_kuerzel_nur_bei_eindeutigem_namen():
    rows = {"NEB:NEU.PA": {"n": "Beispiel AG"}, "US:X": {"n": "Doppelt"}, "DE:X": {"n": "Doppelt"}, "US:DA": {"n": "Bleibt"}, "US:C": {"n": "Schon da"}}
    a = lambda n: {"name": n}
    liste = {"NEB:ALT.AS": a("Beispiel AG"), "EU:X": a("Doppelt"), "US:DA": a("Bleibt"), "US:WEG": a("Unbekannt"), "US:C": a("Schon da"), "US:C1": a("Schon da")}
    assert list(k.neue_kuerzel(liste, rows)) == ["NEB:NEU.PA", "EU:X", "US:DA", "US:WEG", "US:C", "US:C1"]
