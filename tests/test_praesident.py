"""Meldungen des Präsidenten (praesident.py). Alle Firmen, Beträge und Adressen erfunden."""
from datetime import date
from types import SimpleNamespace

from aktien_radar import db, praesident as p

TEXT = """OGE Form 278-T
1     MUSTERSTADT CNTY WTR REV BIE 5.00 % Duo Jun 1 2027        lourchaso     8/10/2026     Yos $1 000 001 • $5 000 000
2     NOVIXINC                                                  lourchaso     8nno26        Yos $15 001 - $50 000
3     ALPHA TESTWERK CORP                                       salo          8/31/?026     No $1,001 - $15,000
4     NOVIX INC                                                 ourchase      8/3/2026      No S1.001-S15.000
5     MUSTER INDEX FUND ET                                      sale          8/3/2026      No $1,001 - $15,000
6     GANZ UNLESERLICH AG                                       %%~x          8/3/2026      No
7     UNBEKANNT & SOEHNE CO                                     sale          8/3/2026      No $250.001 • $500,000
""" + "wort " * 250
SEITE = """<a href='/201/Presiden.nsf/PAS+Index/AB/$FILE/Donald-J-Trump-06.25.2026-278T (2).pdf'>278 Transaction</a>
<a href='/201/Presiden.nsf/PAS+Index/CD/$FILE/Trump, Donald J. 2025 Annual 278.pdf'>Annual</a>
<a href='/201/Presiden.nsf/PAS+Index/EF/$FILE/Donald J. Trump 9.3.25 278-T.pdf'>278 Transaction</a>"""


def test_zeilen_nur_klare_aktiengeschaefte():
    z, unklar = p.zeilen(TEXT)
    assert [(x["name"], x["art"], x["von"], x["bis"]) for x in z] == [
        ("NOVIXINC", "K", 15001, 50000), ("ALPHA TESTWERK CORP", "V", 1001, 15000), ("NOVIX INC", "K", 1001, 15000),
        ("UNBEKANNT & SOEHNE CO", "V", 250001, 500000)]
    assert unklar == 1  # keine Anleihe, aber Art nicht lesbar: gezählt, nicht geraten


def test_aehnliche_firmen_werden_nicht_verwechselt():
    f = p.firmenliste([("QRX", "QRX Inc."), ("STM", "Steinmark Inc."), ("GRS", "Grand Street Corporation"), ("SYS", "Netzo")])
    assert [p.zuordnen(n, f) for n in ("QRX THERAPEUTICS INC", "STEINMARK MTG TR INC REIT", "NETZO SYS INC", "QRXINC", "GRAND STR CORP")] == [None, None, "SYS", "QRX", "GRS"]
    assert p.zeilen("12    GRAND STREET SPDR S&P GLOBAL    purchase    3/3/2026   No $1,001 - $15,000") == ([], 0)


def test_verlesene_woerter():
    a = p.geschaeftsart
    assert {a(x + "  3/17/2026  Yos $1 001") for x in ("oun:haso", "I ourcllaso", "N•rchaso", "lurchase", "ourd\\aso")} == {"K"}
    assert {a(x + "  3/17/2026  Yos $1 001") for x in ("sale", "aelo", "sato", "so10", "aa1o")} == {"V"}
    assert {a(x) for x in ("exchange  3/17/2026", "3/17/2026  Yes $1 001", "~-  3/2/2026", "1810  3/2/2026", "Amount", "Type  Date")} == {None}


def test_liste_der_meldungen():
    m = p.meldungen(SEITE)
    assert [d for _, d in m] == ["2026-06-25", "2025-09-03"] and m[0][0].endswith("278T%20(2).pdf")


def test_zuordnung_ist_eindeutig_oder_leer():
    f = p.firmenliste([("NVX", "Novix"), ("WTD", "The Walt Testney Company"), ("UBR", "Ubra"), ("AAA", "Delta Air Products"), ("BBB", "Delta Air Systems"), ("LNG", "Langfristige Beispielwerke")])
    assert [p.zuordnen(n, f) for n in ("NOVIXINC", "TESTNEY WALT CO", "UBRA TECHNOLOGIES INC", "LANGFRISTIGE BEISPIELWERK", "DELTA AIR", "GANZ ANDERS INC")] == ["NVX", "WTD", "UBR", "LNG", None, None]


def test_lauf_liest_jede_meldung_nur_einmal(tmp_path):
    rufe = []

    def holen(url):
        rufe.append(url)
        return SimpleNamespace(text=SEITE, content=b"x", raise_for_status=lambda: None)
    with db.connect(tmp_path / "p.db") as conn:
        for _ in range(2):
            p.lesen(conn, date(2026, 7, 1), holen, lambda d: TEXT)
        a = p.zusammenfassen(conn, date(2026, 7, 1), p.firmenliste([("NVX", "Novix"), ("ATW", "Alpha Testwerk")]))
    assert len(rufe) == 4  # zweimal die Liste, zwei Meldungen
    assert a["aktien"]["NVX"] == [4, 0, 2 * (15001 + 1001), 0, "2026-06-25"] and a["aktien"]["ATW"][:2] == [0, 2]
    assert a["n"] == 8 and a["offen"] == 2 and len(a["docs"]) == 2
