"""Deutsche Firmennachrichten über die Google-News-Suche als RSS (kostenlos, ohne Key).

Brücke, bis eine bezahlte Quelle (EODHD) läuft. Gesucht wird der Firmenname in Anführungszeichen
plus „Aktie“, nur deutschsprachige Treffer der letzten Tage. Die KI-Bewertung sortiert
Routinemeldungen aus; Warnhinweise entstehen erst ab Relevanz 6.
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timezone
from time import mktime
from urllib.parse import quote_plus

import feedparser
import requests

from ..models import NewsItem

log = logging.getLogger(__name__)
BASE_URL = "https://news.google.com/rss/search"
_SUFFIX = re.compile(r"\b(AG|SE|KGaA|GmbH|& Co\.?|N\.V\.|S\.A\.|Holding|Group|Vz\.?|St\.?)\b", re.IGNORECASE)


def search_term(name: str) -> str:
    core = _SUFFIX.sub("", name).replace("  ", " ").strip(" ,.-")
    return f'"{core}" Aktie'


def build_url(name: str, lookback_days: int = 3) -> str:
    q = quote_plus(f"{search_term(name)} when:{lookback_days}d")
    return f"{BASE_URL}?q={q}&hl=de&gl=DE&ceid=DE:de"


def parse(ticker: str, feed_text: str, limit: int = 10) -> list[NewsItem]:
    feed = feedparser.parse(feed_text)
    items = []
    for e in feed.entries[:limit]:
        title = (e.get("title") or "").strip()
        if not title:
            continue
        st = e.get("published_parsed")
        published = datetime.fromtimestamp(mktime(st), tz=timezone.utc) if st else datetime.now(timezone.utc)
        source = (e.get("source") or {}).get("title") if isinstance(e.get("source"), dict) else None
        link = e.get("link") or ""
        uid = "gnews:" + hashlib.sha1(f"{e.get('id') or link or title}|{ticker}|DE".encode()).hexdigest()
        items.append(NewsItem(uid=uid, ticker=ticker, market="DE", source=f"Google News/{source or 'unbekannt'}",
                              headline=title, summary="", url=link, published_at=published))
    return items


def fetch(ticker: str, name: str, lookback_days: int = 3, session: requests.Session | None = None) -> list[NewsItem]:
    http = session or requests
    resp = http.get(build_url(name, lookback_days), timeout=20, headers={"User-Agent": "Mozilla/5.0 (aktien-radar)"})
    if resp.status_code == 429:
        log.warning("Google News: zu viele Abfragen bei %s, später erneut", ticker)
        return []
    resp.raise_for_status()
    return parse(ticker, resp.text)
