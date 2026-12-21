import json
from datetime import datetime, timezone

from aktien_radar import briefing, db, ki, web
from aktien_radar.config import load_settings
from aktien_radar.text import sauber


def test_ohne_ki_modus_api_wird_der_schluessel_nie_benutzt(monkeypatch):
    monkeypatch.setenv("AKTIENRADAR_CLAUDE_KEY", "sk-test")
    monkeypatch.delenv("KI_MODUS", raising=False)
    s = load_settings()
    assert s.ki_modus == "aufgabe" and s.anthropic_api_key is None
    monkeypatch.setenv("KI_MODUS", "api")
    assert load_settings().anthropic_api_key == "sk-test"


def test_sauber_entfernt_links_und_unsichtbare_zeichen():
    assert sauber("Kurs\u200b steigt\n\nsiehe https://boese.example/x?a=1 und www.x.de", 100) == "Kurs steigt siehe und"
    assert len(sauber("a" * 500, 50)) == 50


def _vorbereiten(tmp_path, monkeypatch, dossier_text="- KGV (erwartet, Analysten): 14,7"):
    """Kleine Datenbank mit zwei Meldungen und ein fertiger Auftrag dazu."""
    pfad = tmp_path / "t.db"
    verbinden = db.connect
    monkeypatch.setattr(db, "connect", lambda *a: verbinden(pfad))
    monkeypatch.setattr(ki, "KI_DIR", tmp_path / "ki")
    monkeypatch.setattr(web, "export", lambda datum: None)
    monkeypatch.setattr(briefing, "run", lambda: 0)
    jetzt = datetime.now(timezone.utc).isoformat()
    with db.connect() as conn:
        for uid, kopf in (("u1", "Cewe senkt Prognose https://x.example"), ("u2", "Cewe lädt zum Sommerfest")):
            conn.execute("INSERT INTO news(uid,ticker,market,source,headline,published_at) VALUES (?,?,?,?,?,?)",
                         (uid, "CWC", "DE", "gnews", kopf, jetzt))
        (tmp_path / "ki" / "antworten").mkdir(parents=True)
        meldungen = ki._meldungen(conn, [("CWC", "DE")], {("CWC", "DE"): "Cewe"})
    manifest = {"datum": "2026-12-21", "themen": [{"nr": 1, "ticker": "CWC", "market": "DE"}], "meldungen": meldungen,
                "dossiers": [{"datei": "dossier_01_DE_CWC", "ticker": "CWC", "market": "DE", "profil": "ausgewogen",
                              "text": dossier_text, "news": [{"h": "Cewe senkt Prognose", "u": "u", "q": "q",
                                                              "d": "2026-12-20", "s": ""}]}]}
    (tmp_path / "ki" / "auftrag.json").write_text(json.dumps(manifest), encoding="utf-8")
    return tmp_path / "ki"


def _antworten(ordner, name, inhalt):
    (ordner / "antworten" / name).write_text(json.dumps(inhalt, ensure_ascii=False), encoding="utf-8")


def _dossier():
    punkt = {"text": "t", "beleg": "Kennzahl"}
    schwer = {"schlagwort": "s", "text": "t", "beleg": "News", "news_nr": [1, 9]}
    kz = {"name": "KGV (erwartet)", "wert": "14,7", "einordnung": "e"}
    return {"kurzfassung": "k", "kennzahlen": [kz, {**kz, "wert": "99,9"}], "chance": schwer, "risiko": schwer,
            "besonderheit": [punkt], "dafuer": [punkt] * 3, "dagegen": [punkt] * 3, "warum_guenstig": "w",
            "these_falsch_wenn": ["a", "b"], "datenlage": "d"}


def test_meldungsauftrag_ohne_links(tmp_path, monkeypatch):
    ordner = _vorbereiten(tmp_path, monkeypatch)
    text = (ordner / "meldungen.txt").read_text(encoding="utf-8")
    assert "Cewe senkt Prognose" in text and "http" not in text and "### Cewe (CWC, DE)" in text


def test_uebernehmen_speichert_und_prueft(tmp_path, monkeypatch):
    ordner = _vorbereiten(tmp_path, monkeypatch)
    nr = 1 if "1. " in (ordner / "meldungen.txt").read_text(encoding="utf-8").split("Prognose")[0] else 2
    _antworten(ordner, "meldungen.json", {"gesichtet": 2, "meldungen": [
        {"nr": nr, "relevanz": 8, "richtung": "negativ", "ueberraschung": 6, "quellenqualitaet": 7,
         "kategorie": "Prognose", "begruendung": "b"}]})
    _antworten(ordner, "themen.json", {"firmen": [{"nr": 1, "beschreibung": "Fotobücher", "themen": [
        {"thema": "Konsum & Marken", "staerke": 8, "begruendung": "b"},
        {"thema": "Erfunden", "staerke": 8, "begruendung": "b"}]}]})
    _antworten(ordner, "dossier_01_DE_CWC.json", _dossier())
    assert ki.uebernehmen() == 0
    with db.connect() as conn:
        scores = {r["uid"]: (r["relevanz"], r["model"]) for r in conn.execute("SELECT * FROM news_scores")}
        assert scores == {"u1": (8, ki.MODELL), "u2": (0, ki.MODELL)}
        assert [r["thema"] for r in conn.execute("SELECT thema FROM company_themes")] == ["Konsum & Marken"]
        d = json.loads(conn.execute("SELECT inhalt FROM dossiers").fetchone()["inhalt"])
    assert d["chance"]["news_nr"] == [1]  # erfundene Meldungsnummer entfernt
    assert "ungeprüft" in d["kennzahlen"][1]["wert"] and d["kennzahlen"][0]["wert"] == "14,7"
    assert "1 von 1 fälligen Dossiers" in "\n".join(ki.briefing_zeilen())


def test_uebernehmen_meldet_fehler_und_behaelt_gute_teile(tmp_path, monkeypatch):
    ordner = _vorbereiten(tmp_path, monkeypatch)
    _antworten(ordner, "meldungen.json", {"gesichtet": 1, "meldungen": []})  # nicht alles gelesen
    _antworten(ordner, "dossier_01_DE_CWC.json", {**_dossier(), "dagegen": []})
    _antworten(ordner, "themen.json", {"firmen": [{"nr": 1, "beschreibung": "x", "themen": []}]})
    assert ki.uebernehmen() == 1
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM news_scores").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM dossiers").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0] == 1
    assert "NICHT gesichtet" in "\n".join(ki.briefing_zeilen())
