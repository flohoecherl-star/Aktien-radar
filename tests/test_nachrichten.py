"""Meldungen zu Favoriten und Depot (nachrichten.py). Alle Werte erfunden."""
from datetime import datetime, timedelta, timezone

from aktien_radar import nachrichten as n
from aktien_radar.models import NewsItem

JETZT = datetime(2026, 6, 30, 20, tzinfo=timezone.utc)


def _m(titel, alter):
    return NewsItem(uid=titel + str(alter), ticker="X", source="Test", headline=titel,
                    published_at=JETZT - timedelta(hours=alter))


def test_depot_und_favoriten_zusammen():
    liste = n.aktien({"US:A": {"n": "Alpha"}, "DE:B": {"n": "Beta"}}, [{"k": "US:A", "name": "Alpha"}, {"name": "ohne"}])
    assert liste == {"US:A": {"name": "Alpha", "rolle": "Depot und Favorit"}, "DE:B": {"name": "Beta", "rolle": "Favorit"}}


def test_ganz_verkaufte_aktien_zaehlen_nicht_mehr():
    kaeufe = [{"k": "US:A", "name": "Alpha", "stk": 5, "vk": [{"stk": 2}, {"stk": 3}]}, {"k": "DE:B", "name": "Beta", "stk": 5, "vk": [{"stk": 2}]}]
    assert set(n.aktien({}, kaeufe)) == {"DE:B"}


def test_nur_frisches_ohne_doppelte_und_ausfall_wird_genannt():
    def abrufen(k, name, tage, key):
        if k == "DE:B":
            raise RuntimeError("gebremst")
        return [_m("Neu", 2), _m("neu", 3), _m("Alt", 30)]

    out = n.sammeln({"US:A": {"name": "Alpha", "rolle": "Depot"}, "DE:B": {"name": "Beta", "rolle": "Favorit"}},
                    26, JETZT, None, abrufen=abrufen, pause=0)
    assert [m["titel"] for m in out["aktien"][0]["meldungen"]] == ["Neu"]
    assert out["nicht_geprueft"] == ["Beta"]
