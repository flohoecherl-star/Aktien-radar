import pytest

from aktien_radar import isin

# Gültige ISINs, auf der ING-Seite geprüft (Yahoo-Symbol, Firma, ISIN)
REFERENZ = [
    ("AENA.MC", "Aena", "ES0105046017"), ("GRMN", "Garmin", "CH0114405324"),
    ("MYCR.ST", "Mycronic", "SE0025158629"), ("LPP.WA", "LPP", "PLLPP0000011"),
    ("DXCM", "Dexcom", "US2521311074"), ("RMD", "ResMed", "US7611521078"),
    ("ABNB", "Airbnb", "US0090661010"), ("VEEV", "Veeva Systems", "US9224751084"),
    ("NXT.L", "Next plc", "GB0032089863"), ("V", "Visa Inc.", "US92826C8394"),
]


def test_referenzwerte_in_der_grundliste(monkeypatch):
    """Grundliste samt Handeinträgen (isin.HAND), so wie die Seite sie über sichere() bekommt."""
    monkeypatch.setattr(isin, "STAND", isin.BASIS)  # nur Eingechecktes, keine lokalen Daten
    je_symbol = {isin.yahoo_symbol(t, m): i for (t, m), i in isin.sichere().items()}
    for symbol, _, erwartet in REFERENZ:
        assert je_symbol.get(symbol) == erwartet, symbol


def test_grundliste_nur_gueltige():
    for z in isin.lade(isin.BASIS, isin.BASIS).values():
        if z["status"] == "sicher":
            assert isin.luhn_ok(z["isin"]), z


@pytest.mark.parametrize("wert", [r[2] for r in REFERENZ])
def test_pruefziffer(wert):
    assert isin.luhn_ok(wert)
    assert not isin.luhn_ok(wert[:-1] + str((int(wert[-1]) + 1) % 10))


def test_veraltete_isin_nicht_im_register_und_yahoo_allein_reicht_nicht():
    yahoo = lambda i: {"AENA.MC"}  # Yahoo löst alt und neu gleich auf
    # Das Register liefert nur aktuell gelistete: die alte ES0105046009 fehlt darin
    assert isin.pruefe("AENA.MC", "Aena", {"ES0105046017": {"Aena SME S.A. Acciones Port. EO 1"}}, yahoo) == "ES0105046017"
    assert isin.pruefe("AENA.MC", "Aena", {}, yahoo) is None


def test_gleiches_kuerzel_andere_firma():
    kand = {"AU000000NXT8": {"NextDC Ltd."}, "GB0032089863": {"NEXT PLC Registered Shares LS 0,10"}}
    yahoo = {"AU000000NXT8": {"NXT.AX"}, "GB0032089863": {"NXT.L"}}.get
    assert isin.pruefe("NXT.L", "Next plc", kand, yahoo) == "GB0032089863"


def test_zwei_gattungen_nur_die_zum_kuerzel():
    kand = {"US02079K3059": {"Alphabet Inc. Cl. A"}, "US02079K1079": {"Alphabet Inc. Cl. C"}}
    je = {"US02079K3059": {"GOOGL"}, "US02079K1079": {"GOOG"}}
    assert isin.pruefe("GOOG", "Alphabet (Class C)", kand, je.get) == "US02079K1079"
    assert isin.pruefe("GOOG", "Alphabet", kand, lambda i: {"GOOG"}) is None  # nicht eindeutig: nie raten


def test_yahoo_symbol():
    assert isin.yahoo_symbol("SAP", "DE") == "SAP.DE"
    assert isin.yahoo_symbol("BRK.B", "US") == "BRK-B"
    assert isin.yahoo_symbol("NXT.L", "EU") == "NXT.L"


def zeile(t, i, datum, status="sicher"):
    return {"ticker": t, "market": "US", "isin": i, "quelle": "x", "geprueft_am": datum, "status": status}


def test_juengerer_eintrag_gewinnt(tmp_path):
    basis, stand = tmp_path / "isin.csv", tmp_path / "stand.csv"
    isin.speichern({("A", "US"): zeile("A", "alt", "2026-01-01"), ("B", "US"): zeile("B", "neu", "2026-03-01")}, basis)
    isin.speichern({("A", "US"): zeile("A", "neu", "2026-02-01"), ("B", "US"): zeile("B", "alt", "2026-02-01")}, stand)
    assert {k[0]: z["isin"] for k, z in isin.lade(basis, stand).items()} == {"A": "neu", "B": "neu"}


def test_erfolglose_suche_verdeckt_keine_sichere_isin(tmp_path):
    basis, stand = tmp_path / "isin.csv", tmp_path / "stand.csv"
    isin.speichern({("A", "US"): zeile("A", "US0090661010", "2026-01-01"),
                    ("B", "US"): zeile("B", "US2521311074", "2026-01-01")}, basis)
    isin.speichern({("A", "US"): zeile("A", "", "2026-02-01", "unsicher"),
                    ("B", "US"): zeile("B", "US2521311074", "2026-02-01", "unsicher")}, stand)
    z = isin.lade(basis, stand)
    assert z[("A", "US")]["status"] == "sicher"
    assert z[("B", "US")]["status"] == "unsicher"  # ausgelistet: Rücknahme gilt
    isin.speichern({("A", "US"): zeile("A", "", "2026-03-01", "unsicher")}, stand)
    isin.speichern({("A", "US"): zeile("A", "US0090661010", "2026-02-01")}, basis)
    assert isin.lade(basis, stand)[("A", "US")]["status"] == "sicher"


def test_ausfall_behaelt_alte_liste(tmp_path, monkeypatch):
    monkeypatch.setattr(isin, "BASIS", tmp_path / "isin.csv")
    monkeypatch.setattr(isin, "STAND", tmp_path / "stand.csv")
    isin.speichern({("A", "US"): zeile("A", "US0090661010", "2020-01-01")}, isin.BASIS)

    def kaputt(*a, **k):
        raise RuntimeError("Dienst aus")
    monkeypatch.setattr(isin, "register_nach_isin", kaputt)
    assert isin.auffrischen([("A", "US", "A")]) == 0
    assert isin.sichere()[("A", "US")] == "US0090661010"


def test_nicht_mehr_gelistet_wird_unsicher(tmp_path, monkeypatch):
    monkeypatch.setattr(isin, "BASIS", tmp_path / "isin.csv")
    monkeypatch.setattr(isin, "STAND", tmp_path / "stand.csv")
    isin.speichern({("A", "US"): zeile("A", "US0090661010", "2020-01-01")}, isin.BASIS)
    monkeypatch.setattr(isin, "register_nach_isin", lambda l: {})
    assert isin.auffrischen([("A", "US", "A")]) == 1
    assert ("A", "US") not in isin.sichere()


@pytest.mark.parametrize("firma,register,passt", [
    ("Next plc", "NextDC Ltd.", False), ("Deutsche Bank", "Deutsche Telekom AG", False),
    ("Aena", "Aena SME S.A.", True), ("Veeva Systems", "Veeva System Inc.", True),
    ("Visa Inc.", "VISA INC. Reg. Shares Class A", True)])
def test_name_passt(firma, register, passt):
    assert isin.name_passt(firma, register) is passt


def ohne_yahoo(monkeypatch, gelistet):
    monkeypatch.setattr(isin, "register_nach_isin", lambda l: {i: gelistet[i] for i in l if i in gelistet})
    monkeypatch.setattr(isin, "yahoo_kuerzel", lambda i: set())


def test_wikidata_mit_passender_boerse_reicht(monkeypatch):
    liste = {"US0090661010": {"Airbnb Inc."}, "CA0090661011": {"Airbnb Inc. (Canad.Depos.Receipts)"}}
    ohne_yahoo(monkeypatch, liste)
    # die zweite, veraltete ISIN ist nicht mehr gelistet; der Hinterlegungsschein zählt nicht
    got = isin.suche("ABNB", "Airbnb", ["US0090661010", "ES0105046009"], {"US0090661010"}, lambda f: liste)
    assert got == ("US0090661010", "wikidata+firds")
    assert isin.suche("ABNB", "Airbnb", ["US0090661010"], set(), lambda f: liste)[0] is None


def test_stamm_und_vorzugsaktie_brauchen_yahoo(monkeypatch):
    liste = {"DE0007664005": {"Volkswagen AG Inhaber-Stammaktien"}, "DE0007664039": {"Volkswagen AG Vorzugsaktien"}}
    ohne_yahoo(monkeypatch, liste)
    # Wikidata kennt nur die Stammaktie: ohne Yahoo darf VOW3 sie nicht bekommen
    assert isin.suche("VOW3.DE", "Volkswagen", ["DE0007664005"], {"DE0007664005"}, lambda f: liste)[0] is None


def test_boerse_passt():
    assert isin.boerse_passt("EQT", "US", "New York Stock Exchange")
    assert not isin.boerse_passt("EQT.ST", "EU", "New York Stock Exchange")
    assert isin.boerse_passt("EQT.ST", "EU", "Nasdaq Stockholm")
    assert not isin.boerse_passt("EQT", "US", "Nasdaq Stockholm")
    assert not isin.boerse_passt("RIO.AX", "INT", "London Stock Exchange")


@pytest.mark.parametrize("wert,reihen,bleibt", [
    ("DE0006599905", [("MRK", "US"), ("MRK", "DE")], {("MRK", "DE")}),
    ("US26884L1098", [("EQT.ST", "EU"), ("EQT", "US")], {("EQT", "US")}),
    ("GB0007188757", [("RIO.AX", "INT"), ("RIO.L", "EU")], {("RIO.L", "EU")}),
    ("NL0000235190", [("AIR", "DE"), ("AIR.PA", "EU")], {("AIR", "DE"), ("AIR.PA", "EU")}),
])
def test_doppelte_isin(wert, reihen, bleibt):
    zeilen = {k: {"isin": wert, "status": "sicher"} for k in reihen}
    assert set(zeilen) - isin.doppelte(zeilen) == bleibt


def test_grundliste_ohne_unerlaubte_doppelte():
    assert isin.doppelte(isin.lade(isin.BASIS, isin.BASIS)) == set()


def test_yahoo_sperre_stoppt_nur_was_yahoo_braucht(tmp_path, monkeypatch):
    fragen = []
    monkeypatch.setattr(isin, "BASIS", tmp_path / "b.csv")
    monkeypatch.setattr(isin, "STAND", tmp_path / "s.csv")
    monkeypatch.setattr(isin, "lade", lambda *a: {})
    monkeypatch.setattr(isin, "wikidata", lambda: [])
    monkeypatch.setattr(isin, "register_liste", lambda: {})
    monkeypatch.setattr(isin, "nach_name", lambda r: lambda f: {"US92826C8394": {"Visa Inc."}} if f == "Visa" else {"US0090661010": {"Airbnb Inc."}})
    monkeypatch.setattr(isin, "vorschlaege_je_kuerzel", lambda w: {})
    monkeypatch.setattr(isin, "vorschlaege", lambda t, m, f, je: (["US92826C8394"], {"US92826C8394"}) if t == "V" else (["US0090661010"], set()))
    monkeypatch.setattr(isin, "register_nach_isin", lambda l: {l[0]: {"Visa Inc." if l[0].startswith("US92") else "Airbnb Inc."}})

    def gesperrt(i):
        fragen.append(i)
        raise RuntimeError("HTTP 429")
    monkeypatch.setattr(isin, "yahoo_kuerzel", gesperrt)
    gespeichert = {}
    monkeypatch.setattr(isin, "speichern", lambda z, p: gespeichert.update(z))
    assert isin.auffrischen([("ABNB", "US", "Airbnb"), ("V", "US", "Visa"), ("ABNB2", "US", "Airbnb")]) == 1
    assert list(gespeichert) == [("V", "US")] and gespeichert[("V", "US")]["status"] == "sicher"
    assert len(fragen) == 1  # nach der ersten Sperre fragt niemand mehr


def test_von_hand_gepruefte_fuellen_nur_luecken(monkeypatch):
    monkeypatch.setattr(isin, "HAND", {("A", "US"): "US0090661010", ("B", "US"): "US92826C8394"})
    monkeypatch.setattr(isin, "lade", lambda *a: {("A", "US"): zeile("A", "US7611521078", "2026-01-01")})
    assert isin.sichere() == {("A", "US"): "US7611521078", ("B", "US"): "US92826C8394"}
    assert all(isin.luhn_ok(i) for i in isin.HAND.values())


# --- ISINs aus den Meldungen der BaFin: Firmen und Bezeichnungen erfunden

@pytest.mark.parametrize("kuerzel, namen, ok", [
    ("NVX", {"Novix SE", "Novix SE Inhaber-Aktien o.N."}, True),
    ("NVX2", {"Novix SE", "Novix SE Inhaber-Vorzugsakt. o.St.o.N."}, False),  # Stammaktie im Radar, Vorzugsaktie gemeldet
    ("NVX3", {"Novix SE", "NOVIX SE VZO O.N. Vorz."}, True),
    ("NVX3", {"Novix SE Inhaber-Stammaktien o.N."}, False),
    ("NVX", {"Novix SE", "Novix SE z.Verkauf eing.Namens-Aktien"}, False),
    ("BOE", {"Boeing Verkehrs AG"}, True),  # „eing“ mitten im Wort zählt nicht
    ("NVX", set(), False),  # nicht (mehr) im Register
])
def test_gattung(kuerzel, namen, ok):
    assert isin.gattung_passt(kuerzel, namen) is ok


def test_bafin_isin_nur_nach_pruefung_im_register(monkeypatch, tmp_path):
    a, b, c = "DE0007236101", "DE0007231334", "DE0005810055"  # nur wegen gültiger Prüfziffern
    monkeypatch.setattr(isin, "STAND", tmp_path / "stand.csv")
    monkeypatch.setattr(isin, "sichere", lambda: {("DA", "DE"): c})
    monkeypatch.setattr(isin, "register_nach_isin", lambda l: {a: {"Novix AG Namens-Aktien o.N."}, b: {"Beta SE Inhaber-Vorzugsakt."}})
    n = isin.aus_bafin({("NVX", "DE"): a, ("BET", "DE"): b, ("DA", "DE"): a, ("NEU", "DE"): c})
    stand = isin.lade(tmp_path / "stand.csv", tmp_path / "stand.csv")
    assert n == 1 and list(stand) == [("NVX", "DE")] and stand[("NVX", "DE")]["status"] == "sicher"
