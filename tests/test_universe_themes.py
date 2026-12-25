from types import SimpleNamespace

import pytest

from aktien_radar import db, universe
from aktien_radar.themes import CompanyThemes, ThemeExposure, ThemeTagger
from aktien_radar.universe import IndexSource, extract_constituents, merge


def html_table(header, rows):
    head = "".join(f"<th>{h}</th>" for h in header)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    other = "<table><tr><th>Jahr</th><th>Wert</th></tr><tr><td>2020</td><td>1</td></tr></table>"
    return f"<html>{other}<table><tr>{head}</tr>{body}</table></html>"


def test_extract_us_symbols_normalised():
    rows = [("BRK.B", "Berkshire"), ("AAPL", "Apple"), ("MSFT", "Microsoft")]
    src = IndexSource("Test", "x", "US", (3, 3))
    out = extract_constituents(html_table(["Symbol", "Security", "GICS Sector"], [r + ("X",) for r in rows]), src)
    assert [r["ticker"] for r in out] == ["BRK-B", "AAPL", "MSFT"]


def test_extract_de_strips_exchange_suffix():
    rows = [("ADS.DE", "Adidas"), ("XETRA: SAP", "SAP")]
    src = IndexSource("DAX", "x", "DE", (2, 2))
    out = extract_constituents(html_table(["Company", "Ticker"], [(n, t) for t, n in rows]), src)
    assert [r["ticker"] for r in out] == ["ADS", "SAP"]


def test_extract_rejects_implausible_row_count():
    src = IndexSource("DAX", "x", "DE", (38, 42))
    with pytest.raises(ValueError):
        extract_constituents(html_table(["Company", "Ticker"], [("Adidas", "ADS")]), src)


def test_merge_deduplicates_across_indices():
    out = merge({
        "Nasdaq 100": [{"ticker": "AAPL", "name": "Apple", "market": "US"}],
        "S&P 500": [{"ticker": "AAPL", "name": "Apple", "market": "US"}, {"ticker": "KO", "name": "Coca-Cola", "market": "US"}],
    })
    assert len(out) == 2
    assert next(r for r in out if r["ticker"] == "AAPL")["indices"] == "Nasdaq 100;S&P 500"


class FailingSession:
    def get(self, *a, **k):
        raise ConnectionError("offline")


def test_update_keeps_old_list_when_offline(tmp_path, monkeypatch):
    monkeypatch.setattr(universe, "UNIVERSE_PATH", tmp_path / "u.csv")
    monkeypatch.setattr(universe, "STAND_PATH", tmp_path / "stand.txt")
    universe.save_universe([{"ticker": "SAP", "name": "SAP", "market": "DE", "indices": "DAX"}])
    rows = universe.update(session=FailingSession())
    assert [r["ticker"] for r in rows] == ["SAP"]


def test_liste_erneuert_sich_nach_datum(tmp_path, monkeypatch):
    from datetime import date
    monkeypatch.setattr(universe, "STAND_PATH", tmp_path / "stand.txt")
    assert universe.veraltet(date(2026, 1, 12))  # unbekannt
    (tmp_path / "stand.txt").write_text("2026-01-05\n")
    assert universe.veraltet(date(2026, 1, 12)) and not universe.veraltet(date(2026, 1, 9))


def test_ausgeschiedene_bleiben_solange_sie_gehandelt_werden():
    alt = [{"ticker": t, "name": t, "market": m, "indices": "X"} for t, m in
           (("BLEIBT", "US"), ("RAUS", "US"), ("TOT", "US"), ("WECHSEL.L", "NEB"))]
    neu = [{"ticker": "BLEIBT", "market": "US"}, {"ticker": "WECHSEL.L", "market": "EU"}]
    out = universe.ausgeschieden(alt, neu, lambda r: r["ticker"] != "TOT")
    assert [(r["ticker"], r["indices"]) for r in out] == [("RAUS", "")]


def test_hat_kurse_liest_auch_alte_datenbank(tmp_path, monkeypatch):
    from datetime import date

    from aktien_radar import daily
    pfad, echt = tmp_path / "x.db", db.connect
    monkeypatch.setattr(daily.db, "connect", lambda: echt(pfad))
    heute = date.today().isoformat()
    with db.connect() as conn:
        conn.execute("CREATE TABLE kurs_signale (ticker TEXT, market TEXT, datum TEXT, freitage TEXT, termin TEXT, termin_ca INTEGER, "
                     "PRIMARY KEY (ticker, market))")
        for t, d, f in (("A", heute, '{"2026-01-02":1.0}'), ("B", heute, "{}"), ("C", "2020-01-01", '{"2020-01-01":1.0}')):
            conn.execute("INSERT INTO kurs_signale VALUES (?,?,?,?,NULL,0)", (t, "US", d, f))
    lebt = daily.hat_kurse()
    assert [lebt({"ticker": t, "market": "US"}) for t in "ABCD"] == [True, False, False, False]


def test_sdax_namen_ohne_yahoo_suche():
    assert universe.make_resolver({})("Südzucker AG") == "SZU"


def test_indexfonds_ist_keine_aktie(tmp_path, monkeypatch):
    (tmp_path / "trend.csv").write_text("ticker,name,market\n", encoding="utf-8")
    monkeypatch.setattr(universe, "TREND_PATH", tmp_path / "trend.csv")
    monkeypatch.setattr(universe, "UNIVERSE_PATH", tmp_path / "u.csv")
    universe.save_universe([{"ticker": t, "name": t, "market": "INT", "indices": "X"} for t in ("VAS.AX", "BHP.AX")])
    assert [r["ticker"] for r in universe.load_universe()] == ["BHP.AX"]


def fake_client(result):
    return SimpleNamespace(messages=SimpleNamespace(parse=lambda **k: result))


def test_tagger_drops_unknown_themes():
    parsed = CompanyThemes(beschreibung="Chips.", themen=[
        ThemeExposure(thema="Halbleiter", staerke=10, begruendung="Kern"),
        ThemeExposure(thema="Zeitreisen", staerke=9, begruendung="erfunden"),
    ])
    tagger = ThemeTagger("m", client=fake_client(SimpleNamespace(stop_reason="end_turn", parsed_output=parsed)))
    out = tagger.tag("NVDA", "Nvidia", "US")
    assert [t.thema for t in out.themen] == ["Halbleiter"]


def test_save_themes_replaces(tmp_path):
    path = tmp_path / "t.db"
    first = CompanyThemes(beschreibung="a", themen=[ThemeExposure(thema="Raumfahrt", staerke=8, begruendung="x")])
    second = CompanyThemes(beschreibung="b", themen=[ThemeExposure(thema="Verteidigung", staerke=6, begruendung="y")])
    with db.connect(path) as conn:
        db.save_themes(conn, "RKLB", "US", "m", first)
        db.save_themes(conn, "RKLB", "US", "m", second)
        themes = [r["thema"] for r in conn.execute("SELECT thema FROM company_themes")]
        assert themes == ["Verteidigung"]
        assert db.tagged_tickers(conn) == {("US", "RKLB")}


def test_extract_by_name_lookup_for_sdax_style_table():
    rows = [("", "1&1 AG", "Telecom", "Montabaur"), ("", "Adesso SE", "IT", "Dortmund"), ("", "Unbekannt AG", "x", "y")]
    lookup = {"1&1 AG": "1U1", "Adesso SE": "ADN1"}
    src = IndexSource("SDAX", "x", "DE", (2, 3), lookup_names=True)
    out = extract_constituents(html_table(["Logo", "Name", "Industry", "Location"], rows), src, lookup.get)
    assert [r["ticker"] for r in out] == ["1U1", "ADN1"]


def test_non_german_suffix_stripped_and_footnote_headers():
    rows = [("AIR.PA", "Airbus"), ("ADS.DE", "Adidas")]
    src = IndexSource("DAX", "x", "DE", (2, 2))
    out = extract_constituents(html_table(["Ticker[1]", "Company"], rows), src)
    assert [r["ticker"] for r in out] == ["AIR", "ADS"]


def test_missing_indices():
    rows = [{"ticker": "A", "indices": "DAX;MDAX"}]
    missing = universe.missing_indices(rows)
    assert "SDAX" in missing and "DAX" not in missing and "TecDAX" not in missing


def test_nasdaq_changes_table_skipped():
    from aktien_radar.universe import SOURCES, extract_constituents

    src = next(s for s in SOURCES if s.index == "Nasdaq 100")
    changes = "".join(f"<tr><td>d{i}</td><td>T{i}</td><td>Co {i}</td><td>R{i}</td><td>Old {i}</td><td>x</td></tr>"
                      for i in range(100))  # gleiche Größenordnung wie die echte Liste
    cons = "".join(f"<tr><td>S{i}</td><td>Comp {i}</td><td>Tech</td><td>Soft</td></tr>" for i in range(101))
    html = (f"<table><tr><th rowspan=2>Date</th><th colspan=2>Added</th><th colspan=2>Removed</th>"
            f"<th rowspan=2>Reason</th></tr><tr><th>Ticker</th><th>Security</th><th>Ticker</th><th>Security</th></tr>"
            f"{changes}</table><table><tr><th>Ticker</th><th>Company</th><th>ICB Industry</th>"
            f"<th>ICB Subsector</th></tr>{cons}</table>")
    rows = extract_constituents(html, src)
    assert len(rows) == 101 and rows[0]["ticker"] == "S0"


def test_nasdaq_liste_mit_isin_und_fussnoten():
    from aktien_radar.universe import SOURCES, extract_constituents

    src = next(s for s in SOURCES if s.index == "Nasdaq 100")
    assert "List_of_NASDAQ-100_companies" in src.url
    rows = "".join(f"<tr><td>T{i}</td><td>Firma {i}</td><td>US{i:010d}</td><td>Technology</td><td>Software</td></tr>"
                   for i in range(101))
    html = ("<table><tr><th>Ticker</th><th>Company</th><th>ISIN</th><th>ICB Industry[2]</th>"
            f"<th>ICB Subsector[2]</th></tr>{rows}</table>")
    out = extract_constituents(html, src)
    assert len(out) == 101 and out[0] == {"ticker": "T0", "name": "Firma 0", "market": "US"}


def test_extract_stoxx_adds_yahoo_suffix_and_skips_germany():
    rows = [("Volvo", "VOLV B", "Sweden"), ("BP", "BP.", "United Kingdom"), ("BT Group", "BT.A", "United Kingdom"),
            ("Nestlé", "NESN", "Switzerland"), ("ArcelorMittal", "MT", "France"), ("Nordea", "NDA FI", "Finland"),
            ("SAP", "SAP", "Germany"), ("Unbekannt AG", "XYZ", "Atlantis")]
    src = IndexSource("STOXX Europe 600", "x", "EU", (6, 6), stoxx=True)
    html = html_table(["Company", "Ticker", "ISIN", "Main listing", "Country", "Supersector"],
                      [(n, t, "", "", c, "") for n, t, c in rows])
    out = extract_constituents(html, src)
    assert [r["ticker"] for r in out] == ["VOLV-B.ST", "BP.L", "BT-A.L", "NESN.SW", "MT.AS", "NDA-FI.HE"]
    assert {r["market"] for r in out} == {"EU"}


def test_eu_symbol_is_used_as_is():
    from aktien_radar.sources.yahoo import yahoo_symbol

    assert yahoo_symbol("BT-A.L", "EU") == "BT-A.L"
    assert yahoo_symbol("SAP", "DE") == "SAP.DE"
    assert yahoo_symbol("BRK.B", "US") == "BRK-B"


def test_google_news_eu_in_english():
    from aktien_radar.sources import googlenews

    assert googlenews.search_term("Novo Nordisk A/S", "EU") == '"Novo Nordisk" shares'
    assert "hl=en-GB" in googlenews.build_url("Shell plc", 3, "EU")
    feed = ("<rss><channel><item><title>Shell cuts buyback</title><link>https://x/1</link>"
            "<pubDate>Wed, 02 Dec 2026 08:00:00 GMT</pubDate></item></channel></rss>")
    items = googlenews.parse("SHEL.L", feed, market="EU")
    assert items[0].market == "EU"
    assert items[0].uid != googlenews.parse("SHEL.L", feed, market="DE")[0].uid


def test_extract_world_suffix_and_padding():
    hk = IndexSource("Hang Seng", "x", "INT", (2, 2), suffix="HK", pad=4)
    out = extract_constituents(html_table(["Ticker", "Name", "Sub-index"],
                                          [("SEHK: 5", "HSBC", "Finance"), ("SEHK: 1299", "AIA", "Finance")]), hk)
    assert [r["ticker"] for r in out] == ["0005.HK", "1299.HK"]
    tsx = IndexSource("S&P/TSX 60", "x", "INT", (2, 2), suffix="TO")
    out = extract_constituents(html_table(["Symbol", "Company", "Sector"],
                                          [("RY", "Royal Bank", "Fin"), ("BIP.UN", "Brookfield Infra", "Util")]), tsx)
    assert [r["ticker"] for r in out] == ["RY.TO", "BIP-UN.TO"]
    from aktien_radar.sources.yahoo import yahoo_symbol
    assert yahoo_symbol("0005.HK", "INT") == "0005.HK"


def test_neue_kuerzel_gelten_sofort_und_ohne_doppelte(tmp_path, monkeypatch):
    (tmp_path / "trend.csv").write_text("ticker,name,market\n", encoding="utf-8")
    monkeypatch.setattr(universe, "TREND_PATH", tmp_path / "trend.csv")
    out = universe.merge({"STOXX": [{"ticker": "WDP.BR", "name": "WDP", "market": "EU"}],
                          "AMX": [{"ticker": "WDP.AS", "name": "WDP", "market": "NEB"}, {"ticker": "AF.AS", "name": "AF", "market": "NEB"}]})
    assert [(r["market"], r["ticker"], r["indices"]) for r in out] == [("EU", "WDP.BR", "STOXX;AMX"), ("NEB", "AF.PA", "AMX")]
    monkeypatch.setattr(universe, "UNIVERSE_PATH", tmp_path / "u.csv")
    monkeypatch.setattr(universe, "STAND_PATH", tmp_path / "stand.txt")
    universe.save_universe([{"ticker": t, "name": t, "market": m, "indices": "X"} for m, t in
                            (("EU", "WDP.BR"), ("NEB", "WDP.AS"), ("NEB", "AF.AS"), ("US", "AAA"))])
    assert [r["ticker"] for r in universe.load_universe()] == ["WDP.BR", "AF.PA", "AAA"]


def test_trendfirmen_kommen_dazu_aber_nie_doppelt():
    import csv
    with open(universe.TREND_PATH, newline="", encoding="utf-8") as f:
        liste = list(csv.DictReader(f))
    assert len({r["ticker"] for r in liste}) == len(liste) and {r["market"] for r in liste} <= {"DE", "EU", "NEB", "US", "INT"}
    erste = liste[0]
    rows = [{"ticker": erste["ticker"], "name": "aus dem Index", "market": erste["market"], "indices": "S&P 500"}]
    out = universe.mit_trendfirmen(rows)
    assert len(out) == len(liste) and out[0]["indices"] == "S&P 500" and out[1]["indices"] == "Megatrend"
    assert universe.mit_trendfirmen([]) == []  # leere Liste bleibt leer, sonst fiele ein Ausfall nicht auf
