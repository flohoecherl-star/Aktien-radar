"""Google News: Überschriften, die nicht von der Firma handeln oder alt sind (echte Fälle aus dem Dezember 2026)."""

from datetime import datetime, timezone

import pytest

from aktien_radar.sources import googlenews as g

TAG = datetime(2026, 12, 7, tzinfo=timezone.utc)


@pytest.mark.parametrize("name, ticker, titel", [
    ("Springer Nature", "SPG", "Börsennachrichten & Aktienanalysen - Börse Online"),
    ("Hornbach Holding AG", "HBH", "Börsentermine nächste Woche: Alles hängt am Mittwoch - AktienCheck.de"),
    ("Keller Group", "KLR.L", "Preview - Keller Central vs VR Eaton Boys Basketball - Dec 22, 2026 - Sports Illustrated"),
    ("Saga", "SAGA.L", "Smith stays silent on sandpaper saga after Test loss - Adelaide Now"),
    ("Investor AB", "INVE-B.ST", "Seoul shares end nearly 3% higher on eased AI woes - The Korea Times"),
    ("Investor AB", "INVE-B.ST", "Halmont Properties Shares Jump as Rising Earnings Catch Investor Eyes - kalkine.ca"),
    ("XTB S.A.", "XTB.WA", "Daily Summary: Nasdaq Falls as Nvidia Drops 2.5% - XTB.com"),
    ("Aker ASA", "AKER.OL", "SEB downgrades Aker BP to sell (hold), target price 316 Norwegian kroner - marketscreener.com"),
    ("Suncor Energy Inc.", "SU.TO", "Suncor Energy Inc. (SU) Stock Price, News, Quote & History - Yahoo! Finance Canada"),
    ("Philogen", "PHIL.MI", "Philogen SpA Market Cap – MIL:PHIL - TradingView"),
    ("SFC Energy AG", "F3C", "SFC Energy: Aktie nach Bekanntgabe der gekappten Ziele kräftig gefallen - Aktienanalyse - AktienCheck.de"),
    ("Indus Holding AG", "INH", "INDUS Holding: Finanzziele für 2021e erhöht - Irgendwo"),
])
def test_fremde_und_alte_treffer_fallen_weg(name, ticker, titel):
    assert not g.passt(titel, name, ticker, TAG)


@pytest.mark.parametrize("name, ticker, titel", [
    ("Klépierre", "LI.PA", "Klepierre raises full-year guidance - Reuters"),
    ("Munich Re", "MUV2", "Münchener Rück Aktie Prognose 2027: Fünf Ziele überholt - AktienCheck.de"),
    ("Cewe Stiftung & Co. KGaA", "CWC", "EQS-CMS: CEWE Stiftung & Co. KGaA: Veröffentlichung einer Kapitalmarktinformation - Finanzen.net"),
    ("The Beauty Tech Group", "TBTG.L", "Beauty Tech Group (LSE:TBTG) Joins FTSE 250 on Rapid Growth - Kalkine Media"),
    ("WuXi AppTec", "2359.HK", "WuXi’s $500M Delaware Plant Opens With 500 Jobs Planned - AIM Media House"),
    ("ASML", "ASML.AS", "ASML stock price target cut to €2,039 by BofA on lower WFE outlook - Investing.com"),
    ("Toronto-Dominion Bank", "TD.TO", "TD shares fall as higher loan provisions weigh on fourth-quarter earnings - Proactive"),
    ("Nordex", "NDX1", "Rekord-Coup in den USA: Startet Nordex jetzt den Kursturbo Richtung 50 Euro? - FinanzNachrichten.de"),
    ("Keller Group", "KLR.L", "Keller shares hit record after trading update - Reuters"),
    ("Investor AB", "INVE-B.ST", "Investor AB raises stake in Atlas Copco - Reuters"),
    ("Jenoptik", "JEN", "Jenoptik so teuer wie seit 2000 nicht mehr - Börse Online"),
])
def test_echte_meldungen_bleiben(name, ticker, titel):
    assert g.passt(titel, name, ticker, TAG)


def test_die_grenze_zaehlt_erst_nach_dem_aussortieren():
    """Vorher füllten zehn Marktberichte die Liste, und die eine echte Meldung dahinter fiel weg."""
    eintrag = lambda t: f"<item><title>{t}</title><link>http://x/{abs(hash(t))}</link><pubDate>Mon, 07 Dec 2026 08:00:00 GMT</pubDate></item>"
    feed = "<rss version='2.0'><channel>" + "".join(eintrag(f"Marktbericht {i} - X") for i in range(12)) + eintrag("Jenoptik hebt Prognose an - Reuters") + "</channel></rss>"
    assert [i.headline for i in g.parse("JEN", feed, limit=10, name="Jenoptik")] == ["Jenoptik hebt Prognose an - Reuters"]
    assert len(g.parse("JEN", feed, limit=10)) == 10
