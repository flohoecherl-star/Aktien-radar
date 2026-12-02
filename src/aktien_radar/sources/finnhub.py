"""Firmennachrichten von Finnhub (Gratis-Stufe: vor allem US-Werte, 60 Abfragen/Minute)."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone

import requests

from ..models import NewsItem

log = logging.getLogger(__name__)
BASE_URL = "https://finnhub.io/api/v1/company-news"


def parse(ticker: str, payload: list[dict]) -> list[NewsItem]:
    items = []
    for a in payload:
        headline = (a.get("headline") or "").strip()
        ts = a.get("datetime")
        if not headline or not ts:
            continue
        items.append(
            NewsItem(
                uid=f"finnhub:{a.get('id') or a.get('url')}",
                ticker=ticker,
                market="US",
                source=f"Finnhub/{a.get('source') or 'unbekannt'}",
                headline=headline,
                summary=(a.get("summary") or "").strip(),
                url=a.get("url") or "",
                published_at=datetime.fromtimestamp(int(ts), tz=timezone.utc),
            )
        )
    return items


def fetch(ticker: str, api_key: str, lookback_days: int = 3, session: requests.Session | None = None) -> list[NewsItem]:
    today = date.today()
    params = {
        "symbol": ticker,
        "from": (today - timedelta(days=lookback_days)).isoformat(),
        "to": today.isoformat(),
        "token": api_key,
    }
    http = session or requests
    resp = http.get(BASE_URL, params=params, timeout=20)
    if resp.status_code == 429:
        log.warning("Finnhub-Limit erreicht bei %s, später erneut versuchen", ticker)
        return []
    resp.raise_for_status()
    return parse(ticker, resp.json())
