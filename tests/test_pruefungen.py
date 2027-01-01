"""Zusatzprüfungen aus den Day-Trader-Skills: Quartals-Check, 8-K, Kongress-Trades (Insider kommt aus den Strategie-Screens)."""

import io
import zipfile
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import requests

from aktien_radar import daily, db, kongress, pruefungen, quartale, sec8k
from aktien_radar.briefing import build_markdown

HEUTE = date(2026, 12, 14)
FIXTURES = Path(__file__).parent / "fixtures"


# ------------------------------------------------------------------ Quartals-Check

def yahoo_tabelle(werte: dict[str, list], enden: list[str]) -> pd.DataFrame:
    """Nachbau von yfinance quarterly_income_stmt: Zeilen = Posten, Spalten = Quartalsende (Timestamp)."""
    return pd.DataFrame(werte, index=pd.to_datetime(enden)).T


ENDEN = ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30", "2025-06-30"]


def test_tabelle_nimmt_ersatzzeilen_und_laesst_leere_quartale_weg():
    df = yahoo_tabelle({"Operating Revenue": [110, 100, 90, 95, 100, np.nan],
                        "Cost Of Revenue": [60, 55, 50, 52, 50, np.nan],
                        "Total Operating Income As Reported": [20, 18, 15, 16, 18, np.nan],
                        "Net Income": [15, 13, 11, 12, 13, np.nan]}, ENDEN)
    q = quartale.quartale_aus_tabelle(df)
    assert [x["ende"] for x in q] == ENDEN[:5]  # die leere Spalte fällt weg
    assert q[0]["umsatz"] == 110 and q[0]["bruttogewinn"] == 50 and q[0]["operativ"] == 20
    assert quartale.quartale_aus_tabelle(pd.DataFrame()) == []


def quartal(ende, umsatz=100.0, operativ=20.0, netto=15.0, eps=None, sonder=None, brutto=None):
    return {"ende": ende, "umsatz": umsatz, "bruttogewinn": brutto, "kosten_umsatz": None, "operativ": operativ,
            "netto": netto, "eps": eps, "sonderposten": sonder}


def test_analyse_vergleicht_mit_vorjahresquartal_auch_bei_verschobenem_ende():
    # Apple endet am 27.06., Yahoo schreibt 30.06.: der Vorjahresvergleich muss trotzdem passen
    q = [quartal("2026-09-30", 120, 30, 24, eps=1.2), quartal("2026-06-27", 110, 25, 20),
         quartal("2025-09-27", 100, 22, 20, eps=1.0)]
    a = quartale.analyse(q, HEUTE)
    assert a["vorjahr_ende"] == "2025-09-27"
    assert a["umsatz_yoy"] == 20.0 and a["netto_yoy"] == 20.0 and a["eps_yoy"] == 20.0
    assert a["op_marge"] == 25.0 and a["op_marge_vj"] == 22.0
    assert a["hinweise"] == []
    text = quartale.kurztext(a)
    assert text.startswith("Quartal bis 30.09.2026: Umsatz +20,0 %, Nettogewinn +20,0 %")
    assert "operative Marge 25,0 % (Vorjahr 22,0 %)" in text


def test_einmaleffekt_regel_aus_trader_analyst():
    a = quartale.analyse([quartal("2026-09-30", 100, 10, 30), quartal("2025-09-30", 100, 10, 8)], HEUTE)
    assert "einmaleffekt" in a["hinweise"]
    assert any("KGV kann dadurch zu günstig wirken" in t for t in quartale.hinweis_texte(a))
    # Sondererträge laut Yahoo, Nettogewinn unter operativem Gewinn: eigener Hinweis
    b = quartale.analyse([quartal("2026-09-30", 100, 40, 30, sonder=10), quartal("2025-09-30")], HEUTE)
    assert b["hinweise"] == ["sonderertrag"]
    # Zinserträge heben den Nettogewinn knapp über den operativen Gewinn: kein Einmaleffekt
    c = quartale.analyse([quartal("2026-09-30", 100, 20, 21.6), quartal("2025-09-30", 100, 20, 15)], HEUTE)
    assert "einmaleffekt" not in c["hinweise"]
    # operativer Verlust, aber Nettogewinn: immer ein Einmaleffekt
    d = quartale.analyse([quartal("2026-09-30", 100, -4, 21), quartal("2025-09-30", 100, 20, 15)], HEUTE)
    assert "einmaleffekt" in d["hinweise"]


def test_unstimmiger_nettogewinn_wird_nicht_als_einmaleffekt_gemeldet():
    # Cewe Q3 2026 laut Yahoo: Vorsteuer -4,153 Mio., Steuer -1,157 Mio., Nettogewinn +21,549 Mio. (Datenfehler)
    cewe = {**quartal("2026-09-30", 161.864, -4.317, 21.549), "vorsteuer": -4.153, "steuer": -1.157}
    vj = {**quartal("2025-09-30", 158.885, 0.265, -0.111), "vorsteuer": 0.167, "steuer": -0.266}
    a = quartale.analyse([cewe, vj], HEUTE)
    assert a["hinweise"] == ["daten_pruefen"] and a["netto"] is None and a["netto_yoy"] is None
    assert a["umsatz_yoy"] == 1.9 and "Nettoverlust" not in quartale.kurztext(a)
    # stimmig mit Minderheiten und aufgegebenem Bereich: kein Datenhinweis
    ok = {**quartal("2026-09-30", 100, 20, 30), "vorsteuer": 20, "steuer": 5, "minderheiten": -1, "aufgegeben": 16}
    assert not quartale.unstimmig(ok)
    a2 = quartale.analyse([ok, quartal("2025-09-30")], HEUTE)
    assert "einmaleffekt" in a2["hinweise"]
    assert "aufgegebener Geschäftsbereiche (53 % des Nettogewinns" in " ".join(quartale.hinweis_texte(a2))


def test_rueckgang_einbruch_marge_und_verlust():
    a = quartale.analyse([quartal("2026-09-30", 90, 9, 6), quartal("2025-09-30", 100, 20, 15)], HEUTE)
    assert set(a["hinweise"]) == {"umsatz_rueckgang", "gewinn_einbruch", "marge_sinkt"}
    assert "Operative Marge -10,0 Prozentpunkte" in " ".join(quartale.hinweis_texte(a))
    assert "Umsatz -10,0 %" in quartale.kurztext(a) and "Umsatz schrumpft" in " ".join(quartale.hinweis_texte(a))
    v = quartale.analyse([quartal("2026-09-30", 100, -5, -3), quartal("2025-09-30", 100, -5, -2)], HEUTE)
    assert "verlust" in v["hinweise"] and v["netto_yoy"] is None  # Basis negativ: keine Prozentzahl
    assert quartale.kurztext(v).startswith("Quartal bis 30.09.2026: Umsatz +0,0 % zum Vorjahresquartal; Nettoverlust im Quartal")
    # vom Gewinn in den Verlust: keine Prozentzahl (K+S hätte sonst -5.913 % gezeigt)
    w = quartale.analyse([quartal("2026-09-30", 100, -20, -59), quartal("2025-09-30", 100, 1, 1)], HEUTE)
    assert w["netto_yoy"] is None and "verlust" in w["hinweise"] and "%" not in quartale.kurztext(w).split(";")[1]


def test_gewinnsprung_nur_bei_zyklikern_und_bank_ohne_marge():
    q = [quartal("2026-09-30", 100, 30, 25), quartal("2025-09-30", 100, 12, 10)]
    assert "gewinnsprung" in quartale.analyse(q, HEUTE, "Energy")["hinweise"]
    assert "gewinnsprung" not in quartale.analyse(q, HEUTE, "Technology")["hinweise"]
    bank = quartale.analyse([quartal("2026-09-30", 50, None, 15), quartal("2025-09-30", 46, None, 14)], HEUTE)
    assert bank["op_marge"] is None and bank["hinweise"] == []


def test_alte_zahlen_und_fehlendes_vorjahr():
    a = quartale.analyse([quartal("2026-06-30"), quartal("2026-03-31")], HEUTE)
    assert a["hinweise"] == ["veraltet"] and a["umsatz_yoy"] is None
    assert "kein Vergleich zum Vorjahresquartal möglich" in quartale.kurztext(a)
    assert quartale.analyse([], HEUTE) == {"status": "keine Daten", "hinweise": []}


def ranking(rows):
    base = {"sector": "Technology", "daten_luecken": 0, "score": 50.0, "rang": 1, "score_ausgewogen": 50.0,
            "rang_ausgewogen": 1, "score_offensiv": 50.0, "rang_offensiv": 1, "bewertung": 50.0, "qualitaet": 50.0,
            "momentum": 60.0, "risiko": 50.0, "o_wachstum": 50.0, "trend_200": 0.05}
    return pd.DataFrame([{**base, **r} for r in rows])


def db_mit_ranking(tmp_path, monkeypatch, rows):
    pfad = tmp_path / "t.db"
    orig = db.connect
    monkeypatch.setattr(db, "connect", lambda p=pfad: orig(p))
    with db.connect() as conn:
        db.save_ranking(conn, "2026-12-14", ranking(rows))
    return pfad


def test_quartale_run_speichert_nutzt_speicher_und_merkt_fehler_nicht(tmp_path, monkeypatch):
    db_mit_ranking(tmp_path, monkeypatch, [
        {"ticker": "AAA", "market": "US", "rang": 1, "rang_ausgewogen": 1, "rang_offensiv": 1},
        {"ticker": "BBB", "market": "DE", "rang": 1, "rang_ausgewogen": 1, "rang_offensiv": 1}])
    monkeypatch.setattr("aktien_radar.quartale.load_settings", lambda: type("S", (), {"profil": "ausgewogen"})())
    gefragt = []

    def holen(sym):
        gefragt.append(sym)
        return None if sym == "BBB.DE" else [quartal("2026-09-30", 100, 10, 30), quartal("2025-09-30", 100, 10, 8)]

    assert quartale.run(heute=HEUTE, holen=holen, pause=0) == 0
    assert sorted(gefragt) == ["AAA", "BBB.DE"]
    with db.connect() as conn:
        gespeichert = quartale.laden(conn, heute=HEUTE)
    assert list(gespeichert) == [("AAA", "US")]  # gescheiterter Abruf: nichts Falsches gespeichert
    assert gespeichert[("AAA", "US")]["hinweise"] == ["einmaleffekt"]
    gefragt.clear()
    quartale.run(heute=HEUTE, holen=holen, pause=0)
    assert gefragt == ["BBB.DE"]  # AAA kommt aus dem Speicher


# ------------------------------------------------------------------ 8-K

def submissions():
    return {"filings": {"recent": {
        "form": ["8-K", "4", "8-K", "8-K", "10-Q"],
        "filingDate": ["2026-12-10", "2026-12-09", "2026-12-01", "2026-10-01", "2026-11-01"],
        "items": ["4.02,9.01", "", "5.02", "2.02,9.01", ""],
        "accessionNumber": ["0000320193-26-000030", "x", "0000320193-26-000029", "y", "z"],
        "primaryDocument": ["a.htm", "f4.xml", "b.htm", "c.htm", "q.htm"]}}}


def test_8k_items_und_hinweise():
    m = sec8k.meldungen(submissions(), 320193, HEUTE)
    assert [x["datum"] for x in m] == ["2026-12-10", "2026-12-01"]  # Form 4, 10-Q und alte 8-K fallen weg
    assert m[0]["url"] == "https://www.sec.gov/Archives/edgar/data/320193/000032019326000030/a.htm"
    a = sec8k.zusammenfassen(m)
    assert a["hinweise"] == ["8k_warnung", "fuehrungswechsel"]
    assert sec8k.warn_texte(a) == ["8-K vom 10.12.2026: 4.02 frühere Abschlüsse nicht mehr verlässlich."]
    assert "01.12.2026: 5.02 Wechsel in Vorstand oder Aufsichtsrat" in sec8k.kurztext(a)


def test_8k_kuerzel_und_user_agent(monkeypatch):
    tab = sec8k.cik_tabelle({"0": {"cik_str": 1067983, "ticker": "BRK-B", "title": "Berkshire"}})
    assert tab[sec8k._norm("BRK.B")] == 1067983
    monkeypatch.setattr(sec8k, "load_settings", lambda: None)
    monkeypatch.setenv("SEC_USER_AGENT", "Max Muster max@example.com")
    assert sec8k.user_agent() is None  # Platzhalter zählt nicht
    monkeypatch.delenv("SEC_USER_AGENT")
    assert sec8k.user_agent() is None


def test_8k_run_ohne_user_agent_ruft_nichts_ab(monkeypatch):
    monkeypatch.setattr(sec8k, "user_agent", lambda: None)
    monkeypatch.setattr(sec8k.db, "connect", lambda: (_ for _ in ()).throw(AssertionError("kein Zugriff erwartet")))
    assert sec8k.run(heute=HEUTE) == 0


# ------------------------------------------------------------------ Kongress

INDEX_XML = b"""<?xml version="1.0" encoding="utf-8"?><FinancialDisclosure>
<Member><Prefix>Hon.</Prefix><Last>Taylor</Last><First>David J.</First><Suffix></Suffix><FilingType>P</FilingType>
<StateDst>OH02</StateDst><Year>2026</Year><FilingDate>12/10/2026</FilingDate><DocID>20038015</DocID></Member>
<Member><Prefix></Prefix><Last>Khanna</Last><First>Rohit</First><Suffix></Suffix><FilingType>P</FilingType>
<StateDst>CA17</StateDst><Year>2026</Year><FilingDate>12/10/2026</FilingDate><DocID>9116437</DocID></Member>
<Member><Prefix></Prefix><Last>Alt</Last><First>Anna</First><Suffix></Suffix><FilingType>P</FilingType>
<StateDst>TX01</StateDst><Year>2026</Year><FilingDate>8/01/2026</FilingDate><DocID>20030000</DocID></Member>
<Member><Prefix></Prefix><Last>Jahr</Last><First>Bericht</First><Suffix></Suffix><FilingType>O</FilingType>
<StateDst>TX02</StateDst><Year>2026</Year><FilingDate>12/11/2026</FilingDate><DocID>10070000</DocID></Member>
</FinancialDisclosure>"""


def test_ptr_text_aus_echter_meldung():
    rows = kongress.parse_ptr_text((FIXTURES / "ptr_beispiel.txt").read_text(encoding="utf-8"), "2026-12-10")["rows"]
    assert [(r["ticker"], r["type"]) for r in rows] == [("T", "S"), ("T", "S"), ("JPM", "P"), ("JPM", "P")]
    assert rows[2]["date"] == "2026-12-09" and (rows[2]["amount_low"], rows[2]["amount_high"]) == (1001, 15000)
    assert rows[2]["asset"].startswith("JP Morgan Chase & Co. Common") and rows[2]["days_to_disclose"] == 1


class FakeResp:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        pass


class FakeSession:
    def __init__(self, files):
        self.files, self.urls = files, []

    def get(self, url, headers=None, timeout=None):
        self.urls.append(url)
        return FakeResp(self.files[url])


def zip_index():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("2026FD.txt", "egal")
        z.writestr("2026FD.xml", INDEX_XML)
    return buf.getvalue()


def test_kongress_run_liest_neue_meldungen_einmal(tmp_path, monkeypatch):
    pfad = tmp_path / "k.db"
    orig = db.connect
    monkeypatch.setattr(db, "connect", lambda p=pfad: orig(p))
    files = {kongress.INDEX_URL % 2026: zip_index(),
             kongress.PTR_URL % (2026, "20038015"): b"pdf-taylor", kongress.PTR_URL % (2026, "9116437"): b"pdf-scan"}
    texte = {b"pdf-taylor": (FIXTURES / "ptr_beispiel.txt").read_text(encoding="utf-8"), b"pdf-scan": ""}
    session = FakeSession(files)

    def to_text(p):
        return texte[Path(p).read_bytes()]

    assert kongress.run(heute=HEUTE, session=session, to_text=to_text, pause=0) == 0
    with db.connect() as conn:
        st = kongress.stand(conn, HEUTE)
        assert (st["ok"], st["kein_text"]) == (1, 1)  # die alte Meldung (August) und der Jahresbericht fehlen
        treffer = kongress.je_aktie(conn, ["JPM", "AAPL"], HEUTE)
    assert list(treffer) == ["JPM"] and treffer["JPM"]["kaeufe"] == 2
    assert treffer["JPM"]["trades"][0]["n"] == 2  # derselbe Kauf in zwei Konten
    assert treffer["JPM"]["hinweise"] == ["kongress_kauf"]
    assert "2 Käufe, 0 Verkäufe. David J. Taylor Kauf 2× 09.12.2026 (1 Tsd.–15 Tsd. $)" in kongress.kurztext(treffer["JPM"])
    session.urls.clear()
    kongress.run(heute=HEUTE, session=session, to_text=to_text, pause=0)
    assert session.urls == [kongress.INDEX_URL % 2026]  # nichts doppelt gelesen


def test_kongress_index_des_neuen_jahres_fehlt_noch(tmp_path, monkeypatch):
    pfad = tmp_path / "k.db"
    orig = db.connect
    monkeypatch.setattr(db, "connect", lambda p=pfad: orig(p))

    class Fehlt(FakeResp):
        status_code = 404

        def raise_for_status(self):
            raise requests.HTTPError("404", response=self)

    class Session(FakeSession):
        def get(self, url, headers=None, timeout=None):
            return Fehlt(b"") if url not in self.files else super().get(url)

    with db.connect() as conn:
        neu = kongress.neue_meldungen(conn, date(2027, 1, 1), Session({kongress.INDEX_URL % 2026: zip_index()}))
        assert [m["doc_id"] for m in neu] == ["9116437", "20038015"]
        # Fehlt auch das Vorjahr oder ist nur noch ein Jahr im Fenster, bleibt es ein Fehler
        for heute in (date(2027, 1, 1), date(2027, 6, 1)):
            with pytest.raises(requests.HTTPError):
                kongress.neue_meldungen(conn, heute, Session({}))


def test_kongress_ohne_pdftotext_bricht_nicht_ab(monkeypatch):
    monkeypatch.setattr(kongress.shutil, "which", lambda _: None)
    assert kongress.run(heute=HEUTE) == 0


# ------------------------------------------------------------------ Zusammenführung

def test_briefing_zeigt_warnhinweise_und_abschnitte():
    today = ranking([{"ticker": "AAA", "market": "US", "rang": 1, "rang_ausgewogen": 1, "rang_offensiv": 1}])
    q = quartale.analyse([quartal("2026-09-30", 100, 10, 30), quartal("2025-09-30", 100, 10, 8)], HEUTE)
    s = sec8k.zusammenfassen(sec8k.meldungen(submissions(), 1, HEUTE))
    i = {"hinweise": ["insider_cluster"], "text": "2 Insider kauften 2026-11-20 bis 2026-11-25 für zusammen 552.796 $"}
    pruef = {("AAA", "US"): {"quartale": q, "sec8k": s, "insider": i}}
    md = build_markdown("2026-12-14", today, None, pd.DataFrame(), None, {("AAA", "US"): "Firma A"},
                        pruef=pruef, kongress_stand={"ok": 40, "kein_text": 3, "fehler": 0, "tage": 60})
    zeile = next(z for z in md.splitlines() if z.startswith("| 1 | Firma A"))
    assert "Einmaleffekt im Gewinn" in zeile and "8-K-Warnung" in zeile and "Insider" not in zeile
    assert "## Quartals-Check der Spitzenwerte" in md and "davon 1 mit Hinweis" in md
    assert "## US-Zusatzsignale" in md and "4.02 frühere Abschlüsse" in md
    assert "Insider-Kauf-Cluster: 2 Insider kauften 2026-11-20 bis 2026-11-25" in md
    assert "40 gelesen, 3 eingescannt" in md
    # ohne Prüfungen bleibt das Briefing wie bisher
    md0 = build_markdown("2026-12-14", today, None, pd.DataFrame(), None, {})
    assert "Quartals-Check" not in md0 and "Zusatzsignale" not in md0


def test_web_und_dossier_text():
    q = quartale.analyse([quartal("2026-09-30", 90, 9, 6), quartal("2025-09-30", 100, 20, 15)], HEUTE)
    p = {"quartale": q, "kongress": kongress.zusammenfassen([
        {"art": "P", "abgeordneter": "X", "datum": "2026-12-01", "gemeldet": "2026-12-05", "betrag_von": 1001,
         "betrag_bis": 15000, "besitzer": "Ehepartner"}])}
    w = pruefungen.web(p)
    assert ["umsatz_rueckgang", "Umsatz rückläufig", True] in w["h"] and ["kongress_kauf", "Kongress-Kauf", False] in w["h"]
    assert [t for t, _ in w["t"]] == ["Quartalszahlen", "Kongress-Trades"]
    text = "\n".join(pruefungen.dossier_text(p))
    assert "Zusatzprüfungen" in text and "Umsatz -10,0 %" in text and "1 Kauf, 0 Verkäufe. X Kauf 01.12.2026" in text
    assert pruefungen.dossier_text(None) == []


def test_laden_uebernimmt_insider_cluster_aus_strategie_screens(tmp_path):
    with db.connect(tmp_path / "s.db") as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS strategie_treffer (datum TEXT, strategie TEXT, ticker TEXT, market TEXT,
                        rang INTEGER, wert REAL, status TEXT, text TEXT, details TEXT)""")
        conn.executemany("INSERT INTO strategie_treffer(datum, strategie, ticker, market, text) VALUES (?,?,?,?,?)",
                         [("2026-12-07", "insider", "OLD", "US", "alt"), ("2026-12-14", "insider", "BA", "US", "2 Insider kauften"),
                          ("2026-12-14", "momentum", "XYZ", "US", "egal")])
        p = pruefungen.laden(conn, HEUTE)
    assert list(p) == [("BA", "US")]  # nur der letzte Lauf, nur Insider
    assert pruefungen.hinweise(p[("BA", "US")]) == [("insider_cluster", "Insider-Kauf-Cluster", False)]
    assert pruefungen.texte(p[("BA", "US")])[0][0] == "Insider-Kauf-Cluster"


def test_tageslauf_eine_kaputte_pruefung_stoppt_die_anderen_nicht(monkeypatch):
    gelaufen = []
    for name in ("quartale", "sec8k", "kongress"):
        mod = getattr(daily, name)
        if name == "sec8k":
            monkeypatch.setattr(mod, "run", lambda: (_ for _ in ()).throw(RuntimeError("Finnhub weg")))
        else:
            monkeypatch.setattr(mod, "run", lambda n=name: gelaufen.append(n))
    daily.zusatzpruefungen()
    assert gelaufen == ["quartale", "kongress"]
