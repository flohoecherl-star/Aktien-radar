"""Beliebige RSS-Feeds (z. B. EQS-News / Ad-hoc-Meldungen). Zuordnung zur Aktie über Stichwörter der Watchlist."""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone
from time import mktime

import feedparser

from ..config import WatchItem
from ..models import NewsItem

log = logging.getLogger(__name__)


def _published(entry) -> datetime:
    st = entry.get("published_parsed") or entry.get("updated_parsed")
    if st:
        return datetime.fromtimestamp(mktime(st), tz=timezone.utc)
    return datetime.now(timezone.utc)


def parse(feed_text_or_url: str, watchlist: list[WatchItem], source_name: str | None = None) -> list[NewsItem]:
    feed = feedparser.parse(feed_text_or_url)
    if feed.bozo and not feed.entries:
        log.warning("RSS-Feed nicht lesbar: %s", feed.get("bozo_exception"))
        return []
    name = source_name or feed.feed.get("title") or "RSS"
    items = []
    for e in feed.entries:
        title = (e.get("title") or "").strip()
        summary = (e.get("summary") or "").strip()
        link = e.get("link") or ""
        text = f"{title} {summary}"
        for w in watchlist:
            if w.matches(text):
                key = e.get("id") or link or title
                uid = "rss:" + hashlib.sha1(f"{key}|{w.ticker}|{w.market}".encode()).hexdigest()
                items.append(NewsItem(uid=uid, ticker=w.ticker, market=w.market, source=name, headline=title,
                                      summary=summary, url=link, published_at=_published(e)))
    return items
