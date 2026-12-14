"""8-K-Meldungen der US-Spitzenwerte bei der SEC (aus dem Skill „trader-news“). Aufruf: python -m aktien_radar.sec8k

Ein 8-K ist die Pflichtmeldung einer US-Firma zu wichtigen Ereignissen. Jede Meldung trägt Nummern („Items“), die
sagen, worum es geht, z. B. 4.02 = frühere Abschlüsse nicht mehr verlässlich. Das ist genauer als eine Überschrift
und kommt direkt von der Firma. Übernommen sind die Item-Liste und die Auswahl der wichtigen Items aus trader-news;
nicht übernommen sind die Yahoo-Schlagzeilen (das Radar hat eigene News) und die Kursbewegung des Tages.

Quelle: https://data.sec.gov/submissions/CIK##########.json (Liste aller Meldungen mit Items) und
https://www.sec.gov/files/company_tickers.json (Kürzel -> CIK). Die SEC verlangt einen User-Agent mit Name und
E-Mail-Adresse (Umgebungsvariable SEC_USER_AGENT, z. B. „Vorname Name adresse@example.com“). Ohne ihn wird
nichts abgerufen. Höchstens 10 Abfragen je Sekunde; hier eine alle 0,25 Sekunden.

Grundsätze: kein Einfluss auf den Rang, keine KI, nur die US-Spitzenwerte, Hinweis statt Urteil.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from datetime import date, timedelta

import pandas as pd
import requests

from . import db
from .collect import setup_logging
from .config import DATA_DIR, load_settings

log = logging.getLogger("aktien_radar")
ART = "sec8k"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
ARCHIV_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}"
TICKERS_PATH = DATA_DIR / "sec_company_tickers.json"
TAGE = 30
GUELTIG_TAGE = 6
PAUSE = 0.25

ITEMS = {
    "1.01": "wesentlicher Vertrag", "1.02": "Vertrag beendet", "1.03": "Insolvenz",
    "1.05": "Cyberangriff", "2.01": "Kauf oder Verkauf von Unternehmensteilen",
    "2.02": "Quartalszahlen", "2.03": "neue Schulden", "2.04": "Schulden vorzeitig fällig",
    "2.05": "Restrukturierungskosten", "2.06": "Wertberichtigung", "3.01": "Delisting-Hinweis",
    "3.02": "Ausgabe nicht registrierter Aktien", "3.03": "Änderung der Aktionärsrechte",
    "4.01": "Wechsel des Wirtschaftsprüfers", "4.02": "frühere Abschlüsse nicht mehr verlässlich",
    "5.01": "Kontrollwechsel", "5.02": "Wechsel in Vorstand oder Aufsichtsrat",
    "5.03": "Satzung oder Geschäftsjahr geändert", "5.07": "Ergebnis der Hauptversammlung",
    "7.01": "Information nach Regulation FD", "8.01": "sonstige Ereignisse", "9.01": "Anlagen",
}
# Ernste Ereignisse: immer ein Warnhinweis
WARN_ITEMS = {"1.03", "1.05", "2.04", "2.06", "3.01", "4.01", "4.02", "5.01"}
# Wichtig, aber oft harmlos: eigener Hinweis ohne Warnfarbe
INFO_ITEMS = {"5.02": "fuehrungswechsel", "2.01": "zukauf_verkauf", "2.05": "restrukturierung"}
HINWEIS_KURZ = {"8k_warnung": "8-K-Warnung", "fuehrungswechsel": "Führungswechsel (8-K)",
                "zukauf_verkauf": "Zukauf/Verkauf (8-K)", "restrukturierung": "Restrukturierung (8-K)"}


def user_agent() -> str | None:
    load_settings()  # lädt .env, falls vorhanden
    ua = (os.getenv("SEC_USER_AGENT") or "").strip()
    return ua if "@" in ua and "example.com" not in ua else None


def _norm(ticker: str) -> str:
    return ticker.upper().replace(".", "-")


def cik_tabelle(daten: dict) -> dict[str, int]:
    """company_tickers.json -> {KÜRZEL: CIK}; Klassen mit Bindestrich (BRK-B)."""
    return {_norm(v["ticker"]): int(v["cik_str"]) for v in daten.values() if v.get("ticker") and v.get("cik_str")}


def meldungen(submissions: dict, cik: int, heute: date, tage: int = TAGE) -> list[dict]:
    """8-K (auch 8-K/A) der letzten tage Tage aus der Submissions-Datei, neueste zuerst."""
    r = (submissions.get("filings") or {}).get("recent") or {}
    grenze = (heute - timedelta(days=tage)).isoformat()
    out = []
    for i, form in enumerate(r.get("form", [])):
        if form not in ("8-K", "8-K/A") or r["filingDate"][i] < grenze:
            continue
        items = [x.strip() for x in (r.get("items", [""] * (i + 1))[i] or "").split(",") if x.strip()]
        acc = r["accessionNumber"][i]
        out.append({"datum": r["filingDate"][i], "form": form, "items": items,
                    "url": ARCHIV_URL.format(cik=cik, acc=acc.replace("-", ""), doc=r["primaryDocument"][i])})
    return sorted(out, key=lambda m: m["datum"], reverse=True)


def zusammenfassen(liste: list[dict], tage: int = TAGE) -> dict:
    h = []
    if any(set(m["items"]) & WARN_ITEMS for m in liste):
        h.append("8k_warnung")
    for item, key in INFO_ITEMS.items():
        if any(item in m["items"] for m in liste):
            h.append(key)
    return {"status": "ok", "tage": tage, "meldungen": liste, "hinweise": h}


def item_text(items: list[str]) -> str:
    return ", ".join(f"{i} {ITEMS.get(i, 'unbekannt')}" for i in items if i != "9.01") or "ohne Item-Angabe"


def kurztext(a: dict) -> str:
    if a.get("status") != "ok":
        return "Keine SEC-Daten."
    if not a["meldungen"]:
        return f"Keine 8-K-Meldung in {a['tage']} Tagen."
    teile = [f"{'.'.join(reversed(m['datum'].split('-')))}: {item_text(m['items'])}" for m in a["meldungen"][:4]]
    return f"8-K in {a['tage']} Tagen: " + "; ".join(teile) + "."


def warn_texte(a: dict) -> list[str]:
    """Nur die ernsten Items, als Satz mit Datum."""
    out = []
    for m in a.get("meldungen", []):
        ernst = [i for i in m["items"] if i in WARN_ITEMS]
        if ernst:
            out.append(f"8-K vom {'.'.join(reversed(m['datum'].split('-')))}: {item_text(ernst)}.")
    return out


class SecClient:
    def __init__(self, ua: str, session=None, pause: float = PAUSE):
        self.http = session or requests.Session()
        self.headers = {"User-Agent": ua, "Accept-Encoding": "gzip, deflate"}
        self.pause = pause

    def get_json(self, url: str) -> dict:
        resp = self.http.get(url, headers=self.headers, timeout=30)
        time.sleep(self.pause)
        resp.raise_for_status()
        return resp.json()

    def ciks(self) -> dict[str, int]:
        """Kürzel -> CIK, wöchentlich neu geladen (Datei unter data/)."""
        if TICKERS_PATH.exists() and time.time() - TICKERS_PATH.stat().st_mtime < 7 * 86400:
            return cik_tabelle(json.loads(TICKERS_PATH.read_text(encoding="utf-8")))
        daten = self.get_json(TICKERS_URL)
        TICKERS_PATH.parent.mkdir(parents=True, exist_ok=True)
        TICKERS_PATH.write_text(json.dumps(daten), encoding="utf-8")
        return cik_tabelle(daten)


def laden(conn, max_alter_tage: int = 30, heute: date | None = None) -> dict[tuple[str, str], dict]:
    return db.load_pruefungen(conn, ART, ((heute or date.today()) - timedelta(days=max_alter_tage)).isoformat())


def run(profil: str | None = None, heute: date | None = None, client: SecClient | None = None) -> int:
    from .quartale import auswahl

    heute = heute or date.today()
    if client is None:
        ua = user_agent()
        if not ua:
            log.warning("8-K: SEC_USER_AGENT fehlt (Name und E-Mail-Adresse), SEC-Abruf übersprungen")
            return 0
        client = SecClient(ua)
    settings = load_settings()
    with db.connect() as conn:
        datum = db.latest_ranking_date(conn)
        if not datum:
            return 1
        today = pd.read_sql_query("SELECT * FROM rankings WHERE datum=?", conn, params=(datum,))
        us = [k for k in auswahl(today, profil or settings.profil) if k[1] == "US"]
        frisch = set(laden(conn, GUELTIG_TAGE, heute))
        offen = [k for k in us if k not in frisch]
        if not offen:
            log.info("8-K: alle %d US-Spitzenwerte aktuell", len(us))
            return 0
        try:
            ciks = client.ciks()
        except Exception as e:
            log.error("8-K: Kürzel-Liste der SEC nicht abrufbar: %s", e)
            return 0
        neu = fehler = ohne_cik = 0
        for ticker, market in offen:
            cik = ciks.get(_norm(ticker))
            if cik is None:
                ohne_cik += 1
                continue
            try:
                sub = client.get_json(SUBMISSIONS_URL.format(cik=cik))
            except Exception as e:
                log.warning("8-K %s nicht abrufbar: %s", ticker, e)
                fehler += 1
                continue
            db.save_pruefung(conn, ART, ticker, market, heute.isoformat(), zusammenfassen(meldungen(sub, cik, heute)))
            conn.commit()
            neu += 1
    log.info("8-K: %d US-Spitzenwerte, %d neu geprüft, %d ohne CIK, %d Abrufe gescheitert", len(us), neu, ohne_cik, fehler)
    return 0


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
