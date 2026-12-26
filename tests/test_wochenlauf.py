"""Spielt den Ablauf des Wochenlaufs einmal ganz durch: alle Schritte sind Attrappen, geprüft wird die Verdrahtung in daily.run().
Der Absturz vom 24.12.2026 (eine Variable verdeckte einen Programmteil) fiel erst in einer Generalprobe auf."""
import logging
from types import SimpleNamespace

import pytest

from aktien_radar import daily, db

SCHRITTE = [("rank", "run"), ("strategien_lauf", "insider_vorab"), ("collect", "run"), ("strategien_lauf", "run"), ("depot", "run"), ("messlabor", "run"),
            ("web", "run"), ("meine", "run"), ("fundamente", "run"), ("tenbagger", "run"), ("sonderlagen", "run"), ("zahlen", "run"), ("dividenden", "sicherheit_schreiben"), ("muster", "run"),
            ("isin", "aus_bafin"), ("isin", "auffrischen"), ("ki", "auftraege_schreiben"), ("datenpruefung", "pruefen"), ("briefing", "run")]


@pytest.fixture
def lauf(monkeypatch, tmp_path):
    getan, datei, verbinden = [], tmp_path / "t.db", db.connect
    monkeypatch.setattr(db, "connect", lambda *a, **k: verbinden(datei))
    with db.connect() as conn:
        conn.execute("SELECT 1")
    firma = [{"ticker": "NVX", "market": "DE", "name": "Novix SE", "indices": "TEST"}]
    monkeypatch.setattr(daily, "load_settings", lambda: SimpleNamespace(ki_modus="aufgabe", anthropic_api_key=""))
    monkeypatch.setattr(daily.universe, "UNIVERSE_PATH", datei)  # vorhanden: sonst lädt der Lauf die echte Aktienliste
    monkeypatch.setattr(daily.universe, "update", lambda *a, **k: pytest.fail("darf nichts laden"))
    monkeypatch.setattr(daily.universe, "load_universe", lambda *a: firma)
    monkeypatch.setattr(daily.universe, "veraltet", lambda *a: False)
    monkeypatch.setattr(daily.universe, "missing_indices", lambda *a: [])
    monkeypatch.setattr(daily.datenpruefung, "lesen", lambda *a: None)
    monkeypatch.setattr(daily, "zusatzpruefungen", lambda: getan.append("zusatzpruefungen"))
    monkeypatch.setattr(daily, "save_usage", lambda *a: None)
    monkeypatch.setattr(daily, "news_auswahl", lambda *a: [("NVX", "DE")])
    monkeypatch.setattr(daily.web, "export", lambda datum: getan.append("web.export"))
    for modul, name in SCHRITTE:
        monkeypatch.setattr(getattr(daily, modul), name, lambda *a, _n=f"{modul}.{name}", **k: getan.append(_n) or 0)
    return getan


def test_alle_schritte_laufen_ohne_fehlermeldung(lauf, caplog):
    with caplog.at_level(logging.WARNING, logger="aktien_radar"):
        assert daily.run() == 0
    assert [f"{m}.{n}" for m, n in SCHRITTE if f"{m}.{n}" not in lauf] == []
    assert not [r.getMessage() for r in caplog.records if "fehlgeschlagen" in r.getMessage() or "nicht prüfbar" in r.getMessage()]


def test_ein_kaputter_schritt_haelt_die_anderen_nicht_auf(lauf, monkeypatch):
    def kaputt(*a, **k):
        raise RuntimeError("Attrappe")
    for modul, name in SCHRITTE[1:]:
        if (modul, name) not in (("collect", "run"), ("briefing", "run")):
            monkeypatch.setattr(getattr(daily, modul), name, kaputt)
    assert daily.run() == 0 and lauf[-1] == "briefing.run"
