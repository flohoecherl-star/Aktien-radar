"""Firmennachrichten über die Google-News-Suche als RSS (kostenlos, ohne Key).

Deutsche Werte: deutschsprachige Treffer. Europäische Werte (STOXX 600): englischsprachige Treffer
(Reuters, FT, Bloomberg-Zusammenfassungen), denn eine Suche in zwölf Landessprachen wäre zu teuer.

Brücke, bis eine bezahlte Quelle (EODHD) läuft. Gesucht wird der Firmenname in Anführungszeichen
plus „Aktie“, nur deutschsprachige Treffer der letzten Tage. Die KI-Bewertung sortiert
Routinemeldungen aus; Warnhinweise entstehen erst ab Relevanz 6.
"""

from __future__ import annotations

import hashlib
import logging
import re
import unicodedata
from datetime import datetime, timezone
from time import mktime
from urllib.parse import quote_plus

import feedparser
import requests

from ..models import NewsItem

log = logging.getLogger(__name__)
BASE_URL = "https://news.google.com/rss/search"
_SUFFIX = re.compile(r"\b(AG|SE|KGaA|GmbH|& Co\.?|N\.V\.|S\.A\.|Holding|Holdings|Group|Vz\.?|St\.?|plc|PLC|AB|ASA|A/S|S\.p\.A\.|SpA|Oyj|NV|SA)\b", re.IGNORECASE)
# Sprache und Suchwort je Markt
LOCALE = {"DE": ("Aktie", "hl=de&gl=DE&ceid=DE:de"), "EU": ("shares", "hl=en-GB&gl=GB&ceid=GB:en"),
          "INT": ("shares", "hl=en-GB&gl=GB&ceid=GB:en"), "NEB": ("shares", "hl=en-GB&gl=GB&ceid=GB:en")}
# US-Werte bekommen ihre täglichen News von Finnhub; Google News nur für die Dossiers der Spitzenwerte
DOSSIER_LOCALE = {**LOCALE, "US": ("stock", "hl=en-US&gl=US&ceid=US:en")}


# Kurs- und Sammelseiten, die Google als Nachricht ausgibt
_SEITE = re.compile(r"(stock|share) price(?! target)( today| and data)?\s*([,(|]|&|$| - )|stock price today|share price today|market cap\b.{0,20}:|major holders|quotes? & (news|history)|news, quote|kurs und verlauf|performance report|"
                    r"strategic market analysis|technical patterns|börsennachrichten & aktienanalysen|charts? & kurse", re.IGNORECASE)
# AktienCheck.de: alte Analystenartikel bekamen Anfang Dezember 2026 ein neues Datum (Jenoptik „Wachstum in 2014 erwartet“, datiert
# 7.12.2026). Ohne Jahr in der Überschrift ist das nicht erkennbar, deshalb zählt diese Rubrik gar nicht.
_NEU_DATIERT = re.compile(r"aktienanalyse\s*-\s*aktiencheck\.de\s*$", re.IGNORECASE)
_JAHR = re.compile(r"(?<!since )(?<!seit )(?<!from )(?<!von )(?<!ab )(?<!than )(?<!als )\b(20[0-3]\d)e?\b", re.IGNORECASE)
# Erste Namensteile, die für sich allein keine Firma bezeichnen
_ALLGEMEIN = set("""deutsche china bank royal canadian national general first american british united hong great asia india japan swiss
    allied applied advanced global international industrial industries german europe european australian australia england london scottish
    imperial pacific atlantic north south west east best next new national funding public capital energy power green blue the und and
    beauty clean digital smart life home food water gold silver oil gas steel metro city central commonwealth westpac banco banca banque
    credit crédit credito land real mercury summit premier prime spirit target hunting investor""".split())
# Einwortnamen, die auch ein Vorname, Nachname oder Alltagswort sind: dann muss in der Überschrift auch etwas von der Börse stehen
_BOERSE = re.compile(r"aktien?\b|shares?\b|stocks?\b|\bplc\b|group|gruppe|holding|gewinn|umsatz|dividend|results|earnings|profit|revenue|kursziel|"
                     r"analyst|ftse|\blse\b|\bnyse\b|dax|prognose|guidance|trading update|takeover|übernahme|acqui|quartal|investor|börse|\beqs|"
                     r"vorstand|\bceo\b|auftrag|contract", re.IGNORECASE)
MEHRDEUTIG = {"next", "saga", "keller", "hatch", "anima", "galapagos", "clarkson", "visa", "target", "gap", "ball", "saab", "sage", "spie",
              "gamma", "indus", "puma", "ferrari", "genus", "vend", "elis", "just", "hunting", "morgan", "oxford", "rational", "mbb"}
VOLLER_NAME = {"investor"}  # „Investor AB“: ohne die Rechtsform trifft das jede Meldung über Anleger
ANDERE_FIRMA = {"aker": r" aker (bp|solutions|biomarine|horizons|carbon) "}
# Gebräuchliche andere Namen
ALIAS = {"alphabet": ("google",), "alphabet class a": ("google", "alphabet"), "alphabet class c": ("google", "alphabet"), "munich re": ("münchener rück", "münchner rück", "munichre"), "volkswagen": ("vw",), "deutsche telekom": ("telekom",),
         "mercedes benz": ("mercedes", "daimler"), "hannover re": ("hannover rück",),
         "deutsche post": ("dhl",), "dhl": ("deutsche post",), "beone medicines": ("beigene",),
         "royal bank of canada": ("rbc",), "toronto dominion bank": ("td", "td bank"), "canadian imperial bank of commerce": ("cibc",),
         "bank of nova scotia": ("scotiabank",), "tbc bank": ("tbc",), "novo nordisk": ("novo",), "ab inbev": ("anheuser busch",)}


def _glatt(text: str) -> str:
    """Kleinbuchstaben ohne Akzente, Satzzeichen als Leerraum: „Klépierre“ -> „klepierre“."""
    ohne = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", ohne.lower()).split())


def _kern(name: str) -> str:
    kern = re.sub(r"\b(inc|corp|corporation|limited|ltd|company|co|stiftung|the|s a|n v|a s|p l c)\b", " ", _glatt(_SUFFIX.sub(" ", name)))
    return " ".join(kern.split())


def neu_datiert(titel: str) -> bool:
    """Gehört die Meldung zu der Rubrik, in der Google alte Artikel mit neuem Datum liefert?"""
    return bool(_NEU_DATIERT.search(titel or ""))


def passt(titel: str, name: str, ticker: str = "", veroeffentlicht: datetime | None = None) -> bool:
    """Handelt die Überschrift wirklich von dieser Firma, und ist sie neu? Google sucht im ganzen Text der Seite: Ende Dezember 2026
    kam bei gut einem Drittel der Treffer der Firmenname in der Überschrift gar nicht vor (Marktberichte, Kursseiten anderer Firmen)."""
    if _SEITE.search(titel) or neu_datiert(titel):
        return False
    jahre = [int(j) for j in _JAHR.findall(titel)]
    if veroeffentlicht and jahre and max(jahre) <= veroeffentlicht.year - 2:
        return False
    kopf = titel.rsplit(" - ", 1)[0]  # hinten steht die Quelle
    text, kern = f" {_glatt(kopf)} ", _kern(name)
    kuerzel = ticker.split(".")[0]
    if len(kuerzel) >= 2 and re.search(rf"[(:\s]{re.escape(kuerzel)}(\.[A-Z]{{1,2}})?\)|\b(LSE|ASX|AIM|TSE|TSX|HKG|SEHK|WSE|OB|STO|NYSE|NASDAQ):\s?{re.escape(kuerzel)}\b", kopf):
        return True
    if any(f" {_glatt(a)} " in text for a in ALIAS.get(kern, ALIAS.get(name.lower(), ()))):
        return True
    if not kern:
        return True  # nichts zu prüfen
    teile = kern.split()
    if kern in VOLLER_NAME:
        return f" {_glatt(name)} " in text
    if kern in ANDERE_FIRMA:
        text = re.sub(ANDERE_FIRMA[kern], "  ", text)
    if len(teile) == 1:
        # „Ferrari-Aktie“ wird durch _glatt zu zwei Wörtern; ein Genitiv-s („Jenoptiks“) darf anhängen
        if not re.search(rf" {re.escape(kern)}s? ", text):
            return False
        return bool(_BOERSE.search(kopf)) if kern in MEHRDEUTIG or len(kern) <= 3 else True
    if f" {kern} " in text:
        return True
    return len(teile[0]) >= 4 and teile[0] not in _ALLGEMEIN and f" {teile[0]} " in text


def search_term(name: str, market: str = "DE") -> str:
    core = re.sub(r"\s+", " ", _SUFFIX.sub("", name)).strip(" ,.-")
    return f'"{core}" {DOSSIER_LOCALE[market][0]}'


def build_url(name: str, lookback_days: int = 3, market: str = "DE") -> str:
    q = quote_plus(f"{search_term(name, market)} when:{lookback_days}d")
    return f"{BASE_URL}?q={q}&{DOSSIER_LOCALE[market][1]}"


def parse(ticker: str, feed_text: str, limit: int = 10, market: str = "DE", name: str | None = None) -> list[NewsItem]:
    """name: Nur Überschriften, die zu dieser Firma passen (passt). Ohne Angabe alle."""
    feed = feedparser.parse(feed_text)
    items = []
    for e in feed.entries:
        if len(items) >= limit:
            break
        title = (e.get("title") or "").strip()
        if not title:
            continue
        st = e.get("published_parsed")
        published = datetime.fromtimestamp(mktime(st), tz=timezone.utc) if st else datetime.now(timezone.utc)
        if name and not passt(title, name, ticker, published):
            continue
        source = (e.get("source") or {}).get("title") if isinstance(e.get("source"), dict) else None
        link = e.get("link") or ""
        uid = "gnews:" + hashlib.sha1(f"{e.get('id') or link or title}|{ticker}|{market}".encode()).hexdigest()
        items.append(NewsItem(uid=uid, ticker=ticker, market=market, source=f"Google News/{source or 'unbekannt'}",
                              headline=title, summary="", url=link, published_at=published))
    return items


def fetch(ticker: str, name: str, lookback_days: int = 3, session: requests.Session | None = None,
          market: str = "DE", limit: int = 10) -> list[NewsItem]:
    http = session or requests
    resp = http.get(build_url(name, lookback_days, market), timeout=20, headers={"User-Agent": "Mozilla/5.0 (aktien-radar)"})
    if resp.status_code == 429:
        log.warning("Google News: zu viele Abfragen bei %s, später erneut", ticker)
        return []
    resp.raise_for_status()
    return parse(ticker, resp.text, limit=limit, market=market, name=name)
