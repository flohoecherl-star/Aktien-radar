"""Fällt eine Quelle mitten im Lauf aus, bleibt der letzte gute Stand. Alle Werte erfunden."""
import json
from datetime import date

import pandas as pd

from aktien_radar import db, depot, strategien_lauf as sl, web


def test_leere_kurse_ersetzen_das_testdepot_nicht():
    tage = pd.date_range("2026-01-01", periods=8)
    voll = pd.DataFrame({f"US:A{i}": range(1, 9) for i in range(10)}, index=tage, dtype=float)
    assert depot.genug_kurse(voll, 10) and not depot.genug_kurse(pd.DataFrame(), 10) and not depot.genug_kurse(voll.iloc[:, :5], 10)
    alt = voll.copy()
    alt.iloc[2:] = None  # Spalten da, aber seit Tagen keine Kurse
    assert not depot.genug_kurse(alt, 10)


def test_fehlende_charts_bleiben_kurz_stehen(tmp_path):
    p = tmp_path / "charts.json"
    p.write_text(json.dumps({"datum": "2026-06-01", "charts": {"US:A": {"datum": "2026-06-01", "kurs": 1}, "US:B": {"datum": "2026-05-01", "kurs": 2}, "US:X": {"datum": "2026-06-01", "kurs": 3}}}))
    neu = web.charts_ergaenzen({"US:C": {"datum": "2026-06-08", "kurs": 9}}, [("A", "US"), ("B", "US"), ("C", "US")], p, "2026-06-08")
    assert set(neu) == {"US:A", "US:C"} and neu["US:A"]["kurs"] == 1  # B ist zu alt, X nicht mehr ausgewählt
    assert web.charts_ergaenzen({}, [("A", "US")], tmp_path / "fehlt.json", "2026-06-08") == {}


def test_insider_treffer_bleiben_bei_ausfall(tmp_path, monkeypatch):
    monkeypatch.setattr(sl, "insider_holen", lambda *a: (_ for _ in ()).throw(OSError("gesperrt")))
    status = {}
    assert sl.treffer_insider(["AAA", "BBB"], "x", date(2026, 6, 8), pause=0, status=status) == [] and status["insider_offen"] == {"AAA", "BBB"}
    z = lambda t, bis: {"strategie": "insider", "ticker": t, "market": "US", "wert": 1.0, "rang": 1, "status": "Kauf-Cluster", "text": "t", "details": {"bis": bis}}
    with db.connect(tmp_path / "s.db") as conn:
        sl._schema(conn)
        sl.speichern(conn, "2026-06-01", [z("AAA", "2026-05-20"), z("BBB", "2026-01-05"), z("CCC", "2026-05-20")])
        r = sl.insider_von_zuletzt(conn, status["insider_offen"], date(2026, 6, 8))
        assert [x["ticker"] for x in r] == ["AAA"] and r[0]["details"]["bis"] == "2026-05-20"
        assert sl.insider_von_zuletzt(conn, set(), date(2026, 6, 8)) == []
