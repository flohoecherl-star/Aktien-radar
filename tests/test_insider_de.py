"""Eigengeschäfte aus der BaFin-Datenbank (insider_de.py). Firmen, Personen und Beträge erfunden."""
from datetime import date
from types import SimpleNamespace

from aktien_radar import db, insider_de as i

KOPF = "Emittent;Bafin-ID;ISIN;Meldepflichtiger;Position / Status;Art des Instruments;Art des Geschäfts;Durchschnittspreis;Aggregiertes Volumen;Mitteilungsdatum;Datum des Geschäfts;Ort des Geschäfts;Datum der Aktivierung"
ZEILE = "{f};1;{isin};{p};{r};{inst};{art};10,00 EUR;{v};20.12.2026;{d};XETRA;21.12.2026 10:00:00"


def _csv(*z):
    return "\ufeff" + "\n".join([KOPF, *(ZEILE.format(**{"f": "Novix Aktiengesellschaft", "isin": "DE000NVX0001", "r": "Vorstand", "inst": "Aktie", "art": "Kauf", "v": "40.000,00 EUR", "d": "15.12.2026", **x}) for x in z)])


def _lauf(conn, csv, heute=date(2026, 12, 24)):
    rufe = []
    i.sammeln(conn, heute, lambda **p: rufe.append(p) or SimpleNamespace(content=csv.encode("utf-8"), raise_for_status=lambda: None))
    return rufe[0]


def test_nur_echte_aktienkaeufe():
    z = i.lesen(_csv({"p": "Muster, Erika"}, {"p": "B", "art": "Sonstiges"}, {"p": "C", "inst": "Derivat"}, {"p": "D", "isin": "kaputt"}, {"p": "E", "art": "Verkauf", "v": "1.000,50 USD"}))
    assert [(x["person"], x["art"], x["eur"]) for x in z] == [(i.kennung("MUSTER,  Erika"), "K", 40000.0), (i.kennung("E"), "V", 0.0)]  # fremde Währung wird nicht geraten
    assert "Muster" not in str(z)  # keine Namen in der öffentlichen Datenbank


def test_cluster_und_umschichtung(tmp_path):
    uni = [{"ticker": "NVX", "market": "DE", "name": "Novix SE"}, {"ticker": "NVX", "market": "US", "name": "Novix SE"}]
    with db.connect(tmp_path / "b.db") as conn:
        p = _lauf(conn, _csv({"p": "A"}, {"p": "B", "d": "18.12.2026", "r": "Aufsichtsrat"}))
        assert p["zeitraum"] == "0"  # erster Abruf: alles
        t = i.treffer(conn, uni, {}, date(2026, 12, 24))
        assert len(t) == 1 and t[0]["market"] == "DE" and t[0]["wert"] == 80000 and "2 Führungskräfte" in t[0]["text"] and "davon 1 aus dem Vorstand" in t[0]["text"]
        assert i.isins(conn, uni) == {("NVX", "DE"): "DE000NVX0001"}
        p = _lauf(conn, _csv({"p": "C", "art": "Verkauf", "v": "80.000,00 EUR"}))
        assert p["zeitraum"] == "3" and p["zeitraumBis"] == "24.12.2026"
        assert i.treffer(conn, uni, {}, date(2026, 12, 24)) == []  # gekauft und zugleich verkauft: Umschichtung
        assert i.treffer(conn, uni, {}, date(2027, 6, 1)) == []  # zu lange her


def test_kaeufe_muessen_nah_beieinander_liegen():
    z = lambda p, d, eur=60000.0, art="K": {"person": p, "datum": d, "art": art, "eur": eur, "rolle": "Vorstand"}
    heute = date(2026, 12, 24)
    assert i.cluster([z("A", "2026-10-01"), z("B", "2026-12-20")], heute) is None  # 80 Tage auseinander
    c = i.cluster([z("A", "2026-10-01"), z("B", "2026-10-20"), z("C", "2026-12-20")], heute)
    assert c["personen"] == 2 and c["von"] == "2026-10-01" and c["bis"] == "2026-10-20" and c["eur"] == 120000


def test_eine_person_reicht_nicht(tmp_path):
    with db.connect(tmp_path / "b.db") as conn:
        _lauf(conn, _csv({"p": "A"}, {"p": "A", "d": "16.12.2026", "v": "90.000,00 EUR"}))
        assert i.treffer(conn, [{"ticker": "NVX", "market": "DE", "name": "Novix"}], {"NVX": "DE000NVX0001"}, date(2026, 12, 24)) == []
