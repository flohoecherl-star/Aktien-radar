"""Vergleich zweier Ranglisten (datenpruefung.py). Alle Werte erfunden."""
import json

from aktien_radar import datenpruefung as d


def _stand(datum, **anders):
    rows = {f"US:A{i}": {"m": "US", "t": f"A{i}", "n": f"Firma {i}", "k": 100.0, "s": "Technology", "kz": {"mc": 10.0}} for i in range(100)}
    for k, v in anders.items():
        rows[f"US:{k}"] = {**rows[f"US:{k}"], **v}
    return {"datum": datum, "rows": rows}


def test_ruhiger_lauf_meldet_nichts():
    assert d.punkte(_stand("2026-06-01"), _stand("2026-06-08", A1={"k": 120.0, "kz": {"mc": 12.0}})) == []
    assert d.punkte({}, _stand("2026-06-08")) == []


def test_split_waehrung_und_luecken_fallen_auf():
    neu = _stand("2026-06-08", A1={"k": 10.0, "kz": {"mc": 10.0}}, A2={"kz": {"mc": 1000.0}}, A3={"lk": "2026-05-20"}, A4={"fp": [0.1, "2026-06-01", 30]},
                 **{f"A{i}": {"k": None} for i in range(50, 60)})
    p = d.punkte(_stand("2026-06-01"), neu)
    assert any(t.startswith("Firma 1: Kurs von 100,00 auf 10,00 €") for t in p)
    assert any("Börsenwert passt nicht" in t and "Firma 1, Firma 2" in t for t in p)
    assert any(t == "10 Aktien sind ohne Kurs, vorher waren es 0." for t in p)
    assert any("Neu ohne aktuellen Kurs: Firma 3" in t for t in p) and any("Übernahme: Firma 4" in t for t in p)


def test_nach_langer_pause_zaehlen_kursspruenge_nicht():
    assert d.punkte(_stand("2026-01-01"), _stand("2026-06-08", A1={"k": 10.0, "kz": {"mc": 1.0}})) == []


def test_schreibt_status(tmp_path):
    neu = _stand("2026-06-08")
    (tmp_path / "ranking.json").write_text(json.dumps({"datum": neu["datum"], "rows": list(neu["rows"].values())}))
    d.pruefen(_stand("2026-06-01"), tmp_path)
    s = json.loads((tmp_path / "status.json").read_text())
    assert s["stand"] == "2026-06-08" and s["punkte"] == ["Kursverläufe: nur 0 von 48 Dateien geschrieben.", "Jahreszahlen: nur 0 von 48 Dateien geschrieben."]


def test_alte_kennzahlen_werden_gemeldet():
    neu = _stand("2026-06-08", **{f"A{i}": {"kzv": "2026-06-01"} for i in range(30)})
    assert any(t.startswith("30 Aktien haben Kennzahlen aus einem früheren Lauf (ab 01.06.2026)") for t in d.punkte(_stand("2026-06-01"), neu))
