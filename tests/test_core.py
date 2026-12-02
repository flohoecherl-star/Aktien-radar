from datetime import datetime, timezone
from types import SimpleNamespace

from aktien_radar import db
from aktien_radar.config import WatchItem, load_watchlist
from aktien_radar.models import NewsItem, NewsScore
from aktien_radar.scoring import NewsScorer
from aktien_radar.sources import finnhub, rss

WATCH = [WatchItem("SAP", "SAP", ("SAP SE",)), WatchItem("AAPL", "Apple", ("Apple",))]

RSS_SAMPLE = """<?xml version="1.0"?><rss version="2.0"><channel><title>Test-Feed</title>
<item><title>SAP SE hebt Prognose an</title><link>https://example.com/1</link><guid>1</guid>
<pubDate>Tue, 02 Dec 2026 08:00:00 GMT</pubDate><description>Ad-hoc</description></item>
<item><title>Wetter morgen</title><link>https://example.com/2</link><guid>2</guid></item>
</channel></rss>"""


def make_news(uid="u1"):
    return NewsItem(uid=uid, ticker="SAP", source="Test", headline="SAP hebt Prognose an",
                    published_at=datetime(2026, 12, 2, tzinfo=timezone.utc))


def make_score(**kw):
    base = dict(relevanz=8, richtung="positiv", ueberraschung=7, quellenqualitaet=10,
                kategorie="Prognose", begruendung="Test.")
    base.update(kw)
    return NewsScore(**base)


def test_watchlist_file_loads():
    items = load_watchlist()
    assert items and all(i.ticker.isupper() for i in items)


def test_rss_matches_only_watchlist():
    items = rss.parse(RSS_SAMPLE, WATCH)
    assert [i.ticker for i in items] == ["SAP"]
    assert items[0].source == "Test-Feed"


def test_finnhub_parse_skips_incomplete():
    payload = [{"id": 1, "headline": "Apple beats", "datetime": 1764662400, "source": "Reuters", "url": "u"},
               {"id": 2, "headline": "", "datetime": 1764662400}]
    items = finnhub.parse("AAPL", payload)
    assert len(items) == 1 and items[0].source == "Finnhub/Reuters"


def test_signal_sign_and_range():
    assert make_score().signal > 0
    assert make_score(richtung="negativ").signal < 0
    assert make_score(richtung="neutral").signal == 0
    assert abs(make_score(relevanz=10, ueberraschung=10, quellenqualitaet=10).signal) == 10


def test_db_roundtrip_and_dedup(tmp_path):
    path = tmp_path / "t.db"
    with db.connect(path) as conn:
        assert db.insert_news(conn, [make_news(), make_news()]) == 1
        assert len(db.unscored_news(conn)) == 1
        db.save_score(conn, "u1", "test-model", make_score())
        assert db.unscored_news(conn) == []


class FakeMessages:
    def __init__(self, result):
        self.result = result
        self.kwargs = None

    def parse(self, **kwargs):
        self.kwargs = kwargs
        return self.result


def test_scorer_returns_parsed_output():
    fake = FakeMessages(SimpleNamespace(stop_reason="end_turn", parsed_output=make_score()))
    scorer = NewsScorer("claude-opus-5-5", client=SimpleNamespace(messages=fake))
    out = scorer.score("SAP", "SAP", "SAP hebt Prognose an", "", "Test")
    assert out.relevanz == 8
    assert fake.kwargs["output_format"] is NewsScore
    assert fake.kwargs["output_config"] == {"effort": "low"}


def test_scorer_handles_refusal():
    fake = FakeMessages(SimpleNamespace(stop_reason="refusal", parsed_output=None))
    scorer = NewsScorer("claude-opus-5-5", client=SimpleNamespace(messages=fake))
    assert scorer.score("SAP", "SAP", "x", "", "Test") is None


def test_score_two_stage_escalates_only_notable():
    from types import SimpleNamespace

    from aktien_radar.collect import score_two_stage
    from aktien_radar.models import NewsScore

    def mk(rel, richt):
        return NewsScore(relevanz=rel, richtung=richt, ueberraschung=1, quellenqualitaet=5, kategorie="x", begruendung="b")

    calls = []
    main = SimpleNamespace(model="opus", score=lambda *a: calls.append("opus") or mk(7, "negativ"))
    for pre_result, expect_model in [(mk(1, "neutral"), "haiku"), (mk(4, "positiv"), "opus"),
                                     (mk(2, "negativ"), "opus"), (None, "opus")]:
        pre = SimpleNamespace(model="haiku", score=lambda *a, r=pre_result: r)
        _, model = score_two_stage(("T",), main, pre, 4)
        assert model == expect_model
    assert len(calls) == 3
    _, model = score_two_stage(("T",), main, None, 4)
    assert model == "opus"


def test_google_news_de():
    from aktien_radar.sources import googlenews

    assert googlenews.search_term("Merck KGaA") == '"Merck" Aktie'
    url = googlenews.build_url("Hannover Rück SE", 3)
    assert "hl=de" in url and "when%3A3d" in url and "Hannover+R%C3%BCck" in url
    feed = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
    <item><title>Merck KGaA senkt Prognose - Handelsblatt</title><link>https://x/1</link>
    <pubDate>Wed, 02 Dec 2026 08:00:00 GMT</pubDate><source url="https://h">Handelsblatt</source></item>
    </channel></rss>"""
    items = googlenews.parse("MRK", feed)
    assert len(items) == 1 and items[0].market == "DE" and items[0].source == "Google News/Handelsblatt"
