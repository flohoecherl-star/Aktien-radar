import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd

from aktien_radar import db, dossier
from aktien_radar.briefing import dossier_section
from aktien_radar.dossier import Dossier, DossierWriter, Kennzahl, Punkt, Schwerpunkt, bereinigen, faellig, kennzahlen_text, news_mischen


def beispiel(**kw) -> Dossier:
    base = dict(
        kurzfassung="Macht Fotobücher. Günstig und profitabel.",
        kennzahlen=[Kennzahl(name="KGV (erwartet)", wert="14,7", einordnung="unter Sektor 18,5"),
                    Kennzahl(name="Umsatzwachstum", wert="-11,9 %", einordnung="schwächer als Sektor"),
                    Kennzahl(name="Bruttomarge", wert="99,9 %", einordnung="erfunden")],
        chance=Schwerpunkt(schlagwort="Kodak-Zukauf", text="Mehr Umsatz.", beleg="News", news_nr=[2]),
        risiko=Schwerpunkt(schlagwort="Weihnachtsquartal", text="Saisonal.", beleg="News", news_nr=[42]),
        besonderheit=[Punkt(text="Marktführer bei Fotobüchern in Europa.", beleg="KI-Wissen")],
        dafuer=[Punkt(text="KGV 12 gegen 18 im Sektor.", beleg="Kennzahl"),
                Punkt(text="Gute Quartalszahlen.", beleg="News", news_nr=[1, 7])],
        dagegen=[Punkt(text="Abhängig vom Weihnachtsgeschäft.", beleg="KI-Wissen"),
                 Punkt(text="Klage angekündigt.", beleg="News", news_nr=[9])],
        warum_guenstig="Nebenwert mit wenig Wachstum.",
        these_falsch_wenn=["Umsatz im Weihnachtsquartal fällt"],
        datenlage="Nur Überschriften.",
    )
    base.update(kw)
    return Dossier(**base)


def test_bereinigen_drops_invented_news_numbers():
    d = bereinigen(beispiel(), n_news=3)
    assert d.dafuer[1].news_nr == [1]
    # Nummer 9 gibt es nicht: der Punkt darf nicht als News-Beleg durchgehen
    assert d.dagegen[1].beleg == "KI-Wissen" and d.dagegen[1].news_nr == []


def test_bereinigen_flags_values_not_in_data():
    d = bereinigen(beispiel(), n_news=3, daten="- KGV: 14,7\n- Umsatzwachstum: -11,9 %")
    assert d.kennzahlen[0].wert == "14,7" and d.kennzahlen[1].wert == "-11,9 %"
    assert "ungeprüft" in d.kennzahlen[2].wert
    assert d.chance.news_nr == [2] and d.risiko.beleg == "KI-Wissen"


def test_kennzahlen_with_sector_median_and_fin_rules():
    peers = pd.DataFrame({"earnings_yield": [0.05] * 6, "gross_margin": [0.3] * 6, "ebitda_ev": [0.1] * 6})
    row = pd.Series({"earnings_yield": 0.10, "gross_margin": 0.5, "ebitda_ev": 0.2, "book_yield": None})
    text = "\n".join(kennzahlen_text(row, peers))
    assert "KGV (aktuell, letzte 12 Monate): 10,0 (Median Sektor: 20,0)" in text
    assert "Bruttomarge: 50,0 % (Median Sektor: 30,0 %)" in text
    # Bank: EBITDA und Bruttomarge sind nicht aussagekräftig und fehlen
    bank = pd.Series({"earnings_yield": 0.10, "gross_margin": 0.5, "ebitda_ev": 0.2, "book_yield": 0.8})
    text = "\n".join(kennzahlen_text(bank, peers))
    assert "Bruttomarge" not in text and "EBITDA" not in text and "Kurs-Buchwert" in text


def test_news_mischen_prefers_scored_and_dedupes():
    frisch = [{"h": "Cewe hebt Prognose", "u": "a", "q": "x", "d": "2026-12-01", "s": ""},
              {"h": "Anderes", "u": "b", "q": "x", "d": "2026-12-03", "s": ""}]
    bewertet = [{"h": "Cewe hebt Prognose", "u": "a", "q": "x", "d": "2026-12-01", "s": "", "k": "Relevanz 7, positiv"}]
    out = news_mischen(frisch, bewertet)
    assert [n["h"] for n in out] == ["Anderes", "Cewe hebt Prognose"] and out[1]["k"]


def test_faellig_after_week_or_new_negative_news(tmp_path):
    path = tmp_path / "t.db"
    heute = date(2026, 12, 10)
    with db.connect(path) as conn:
        assert faellig(conn, "CWC", "DE", heute)
        db.save_dossier(conn, "CWC", "DE", "2026-12-08T06:00:00+00:00", "m", "ausgewogen", "{}", "[]")
        assert faellig(conn, "CWC", "DE", heute)  # altes Format ohne Kennzahlen wird neu geschrieben
        db.save_dossier(conn, "CWC", "DE", "2026-12-08T06:00:00+00:00", "m", "ausgewogen", beispiel().model_dump_json(), "[]")
        assert not faellig(conn, "CWC", "DE", heute)
        assert faellig(conn, "CWC", "DE", date(2026, 12, 15))
        conn.execute("INSERT INTO news(uid,ticker,market,source,headline,published_at) VALUES ('u','CWC','DE','s','h','2026-12-09')")
        conn.execute("INSERT INTO news_scores(uid,model,relevanz,richtung,scored_at) VALUES ('u','m',7,'negativ','2026-12-09T05:00:00')")
        assert faellig(conn, "CWC", "DE", heute)


def test_writer_records_and_returns_parsed():
    parsed = beispiel()
    client = SimpleNamespace(messages=SimpleNamespace(parse=lambda **k: SimpleNamespace(
        stop_reason="end_turn", parsed_output=parsed, usage=None)))
    assert DossierWriter("m", client=client).write("x") is parsed


def test_briefing_section_lists_pro_contra_with_sources():
    reliable = pd.DataFrame({"ticker": ["CWC", "INH"], "market": ["DE", "DE"], "sector": ["A", "B"],
                             "rang_ausgewogen": [1, 2], "daten_luecken": [0, 0]})
    news = [{"h": "Cewe hebt Prognose", "u": "https://x", "q": "Q", "d": "2026-12-01"}]
    d = bereinigen(beispiel(), n_news=1).model_dump()
    text = "\n".join(dossier_section(reliable, "ausgewogen", {("CWC", "DE"): "Cewe"},
                                     {("CWC", "DE"): {"erstellt": "2026-12-04", "dossier": d, "news": news}}))
    assert "### Cewe (CWC, Deutschland)" in text
    assert "**Dagegen:**" in text and "(KI-Wissen, ungeprüft)" in text
    assert "1: [Cewe hebt Prognose](https://x)" in text
    assert "| KGV (erwartet) | 14,7 | unter Sektor 18,5 |" in text and "**Chance: Kodak-Zukauf**" in text
    assert "INH" not in text  # ohne Dossier kein Abschnitt


def test_laden_roundtrip(tmp_path):
    path = tmp_path / "t.db"
    jetzt = datetime.now(timezone.utc)
    with db.connect(path) as conn:
        db.save_dossier(conn, "CWC", "DE", jetzt.isoformat(), "m", "ausgewogen", beispiel().model_dump_json(), json.dumps([]))
        db.save_dossier(conn, "OLD", "DE", (jetzt - timedelta(days=30)).isoformat(), "m", "ausgewogen", "{}", "[]")
        out = dossier.laden(conn)
    assert list(out) == [("CWC", "DE")] and out[("CWC", "DE")]["dossier"]["dafuer"][0]["beleg"] == "Kennzahl"


def test_neu_datierte_alte_artikel_belegen_nichts(tmp_path):
    """SFC Energy am 14.12.2026: „Gekappte Ziele“ stand auf einem Artikel, den Google Jahre später neu datiert hat."""
    news = [{"h": "SFC Energy: Neuer Kunde aus Kanada - 4investors.de", "u": "a", "q": "4investors.de", "d": "2026-11-23"},
            {"h": "SFC Energy: Aktie nach Bekanntgabe der gekappten Ziele kräftig gefallen - Aktienanalyse - AktienCheck.de", "u": "b",
             "q": "AktienCheck.de", "d": "2026-12-06"}]
    punkt = lambda t, *nr: {"text": t, "beleg": "News" if nr else "Kennzahl", "news_nr": list(nr)}
    d = {**beispiel().model_dump(), "dafuer": [punkt("Neukunde", 1), punkt("Marge")], "dagegen": [punkt("Ziele gekappt", 2), punkt("Beides", 1, 2)],
         "besonderheit": [], "chance": {"schlagwort": "x", **punkt("Neukunde", 1)}, "risiko": {"schlagwort": "y", **punkt("Ziele", 2)}}
    neu, meldungen, alt = dossier.ohne_alte_meldungen(d, news)
    assert alt == 1 and [bool(m.get("alt")) for m in meldungen] == [False, True]
    assert [x["text"] for x in neu["dafuer"]] == ["Neukunde", "Marge"] and [x["text"] for x in neu["dagegen"]] == ["Beides"]
    assert neu["risiko"] is None and neu["chance"]["text"] == "Neukunde" and len(d["dagegen"]) == 2  # Vorlage unverändert
    jetzt = datetime.now(timezone.utc)
    with db.connect(tmp_path / "t.db") as conn:
        db.save_dossier(conn, "F3C", "DE", jetzt.isoformat(), "m", "ausgewogen", json.dumps(d), json.dumps(news))
        assert faellig(conn, "F3C", "DE", jetzt.date())  # wird neu geschrieben, obwohl von heute
        assert dossier.laden(conn)[("F3C", "DE")]["dossier"]["alt"] == 1
        db.save_dossier(conn, "F3C", "DE", jetzt.isoformat(), "m", "ausgewogen", json.dumps(d), json.dumps(news[:1]))
        assert not faellig(conn, "F3C", "DE", jetzt.date())
