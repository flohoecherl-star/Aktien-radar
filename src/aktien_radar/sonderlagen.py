"""Besondere Lagen als Beobachtungsliste (reine Anzeige, ändert keinen Rang): data/web/sonder.json

- Aus dem S&P 500 geflogene Aktien und Abspaltungen, aus den Änderungstabellen der Wikipedia (Datum, Kürzel, Grund), mit der
  Entwicklung seitdem gegen den S&P 500. Was solche Lagen früher brachten, rechnet scripts/studie_sonderlagen.py aus.
- Gemeldete Geschäfte des US-Präsidenten je Aktie (praesident.py).
- Gemeldete Käufe und Verkäufe von Mitgliedern des US-Repräsentantenhauses, zusammengefasst je Aktie (Daten aus kongress.py).
Fällt eine Quelle aus, bleiben die früher gesammelten Ereignisse in der Datenbank und damit auf der Seite.
Aufruf: python -m aktien_radar.sonderlagen
"""

from __future__ import annotations

import io
import json
import logging
import re
import sys
from datetime import date, timedelta

import pandas as pd
import requests

from . import db, praesident
from .config import DATA_DIR
from .sources import yahoo
from .universe import USER_AGENT

log = logging.getLogger("aktien_radar")
WIKI = "https://en.wikipedia.org/wiki/"
SEITEN = {"S&P 500": "Historical_components_of_the_S%26P_500", "S&P 400": "List_of_S%26P_400_companies",
          "S&P 600": "List_of_S%26P_600_companies"}
RAUS_TAGE, ABSPALTUNG_TAGE, POLITIK_TAGE = 730, 1095, 120
START_NACH = 2  # Handelstage nach dem Stichtag: Davor bewegen die Fonds den Kurs
ZIEL = DATA_DIR / "web" / "sonder.json"
SCHEMA = """
CREATE TABLE IF NOT EXISTS sonder_ereignisse (  -- art: raus (aus dem S&P 500) oder ab (Abspaltung)
    art TEXT NOT NULL, ticker TEXT NOT NULL, datum TEXT NOT NULL, name TEXT, grund TEXT,
    PRIMARY KEY (art, ticker)
);
"""


def kuerzel(v) -> str | None:
    """„VSCO (now VSXY)[119]“ -> VSXY, „BRK.B“ -> BRK-B; None ohne Kürzel."""
    s = str(v)
    neu = re.search(r"\(now ([A-Z.\-]+)\)", s)
    s = neu.group(1) if neu else re.sub(r"[\[(].*", "", s)
    s = s.strip().replace(".", "-")
    return s if re.fullmatch(r"[A-Z][A-Z\-]{0,6}", s) else None


def tabelle(html: str) -> pd.DataFrame:
    """Die Änderungstabelle: Spalten datum, rein, rein_name, raus, raus_name, grund. Leer, wenn die Seite keine hat."""
    for t in pd.read_html(io.StringIO(html)):
        kopf = [" ".join(map(str, c)) if isinstance(c, tuple) else str(c) for c in t.columns]
        if t.shape[1] >= 6 and any("Removed" in k for k in kopf) and any("Reason" in k for k in kopf):
            t = t.iloc[:, :6].copy()
            t.columns = ["datum", "rein", "rein_name", "raus", "raus_name", "grund"]
            t["datum"] = pd.to_datetime(t["datum"].astype(str).str.replace(r"\[.*", "", regex=True), errors="coerce", format="mixed")
            t["grund"] = t["grund"].fillna("").astype(str).str.replace(r"\[\d+\]", "", regex=True).str.strip()
            return t.dropna(subset=["datum"])
    return pd.DataFrame(columns=["datum", "rein", "rein_name", "raus", "raus_name", "grund"])


def abgespalten(grund: str, kuerzel: str, name: str) -> bool:
    """Ist die neu aufgenommene Firma selbst die Abspaltung? „X ersetzt Y, nachdem Y etwas abgespalten hat“ zählt nicht."""
    wort = re.escape((name.split() or ["?"])[0].strip("(),"))
    return bool(re.search(rf"\b{re.escape(kuerzel)} was spun off|spun off (?:the |new )*{wort}|spin-off of|^spun off from", grund, re.I))


def ereignisse(index: str, t: pd.DataFrame) -> list[dict]:
    """raus: nur aus dem S&P 500 und nur wegen des Börsenwerts (keine Übernahmen). ab: Abspaltungen aus allen drei Listen."""
    out, sauber = [], lambda v: re.sub(r"\[\d+\]", "", str(v)).strip()
    for r in t.itertuples():
        tag = r.datum.date().isoformat()
        if index == "S&P 500" and re.search("capitali", r.grund, re.I) and (k := kuerzel(r.raus)):
            out.append({"art": "raus", "ticker": k, "datum": tag, "name": sauber(r.raus_name), "grund": ""})
        if (k := kuerzel(r.rein)) and abgespalten(r.grund, k, sauber(r.rein_name)):
            out.append({"art": "ab", "ticker": k, "datum": tag, "name": sauber(r.rein_name), "grund": r.grund[:200]})
    return out


def sammeln(conn, heute: date, holen=None) -> int:
    conn.executescript(SCHEMA)
    holen = holen or (lambda url: requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=40))
    n = 0
    for index, seite in SEITEN.items():
        try:
            antwort = holen(WIKI + seite)
            antwort.raise_for_status()
            liste = [e for e in ereignisse(index, tabelle(antwort.text)) if e["datum"] <= heute.isoformat()]
        except Exception as e:
            log.warning("Besondere Lagen: %s nicht lesbar (%s), frühere Einträge bleiben", index, e)
            continue
        for e in liste:  # der früheste Eintrag einer Abspaltung zählt, beim Rauswurf der neueste
            vergleich = "<" if e["art"] == "ab" else ">"
            conn.execute(f"INSERT INTO sonder_ereignisse VALUES (:art,:ticker,:datum,:name,:grund) ON CONFLICT(art, ticker) "
                         f"DO UPDATE SET datum=excluded.datum, name=excluded.name, grund=excluded.grund WHERE excluded.datum {vergleich} datum", e)
        n += len(liste)
    return n


def seitdem(kurs: pd.Series, index: pd.Series, tag: date) -> dict:
    """Kursänderung in % seit dem zweiten Handelstag nach dem Stichtag, dazu der S&P 500 im selben Zeitraum."""
    k = kurs.dropna()
    k = k[[t.date() >= tag for t in k.index]]
    if len(k) <= START_NACH or (k.index[0].date() - tag).days > 10:
        return {}
    a, b = k.index[START_NACH], k.index[-1]
    i = index.dropna()
    return {"r": round((k.iloc[-1] / k.iloc[START_NACH] - 1) * 100, 1), "x": round((i.asof(b) / i.asof(a) - 1) * 100, 1), "bis": b.date().isoformat()}


def politik(conn, heute: date, tage: int = POLITIK_TAGE) -> dict:
    """Gemeldete Geschäfte der letzten Tage je Aktie: Käufe, Verkäufe und wie viele verschiedene Abgeordnete."""
    ab = (heute - timedelta(days=tage)).isoformat()
    rows = [dict(r) for r in conn.execute("SELECT * FROM kongress_trades WHERE datum >= ? AND datum <= ? AND ticker IS NOT NULL", (ab, heute.isoformat()))]
    je: dict[str, dict] = {}
    for r in rows:
        r["abgeordneter"] = re.sub(r"\b(Mr|Mrs|Ms|Dr|Hon)\b\.? ", "", r["abgeordneter"] or "").strip()
    for r in {(r["ticker"], r["abgeordneter"], r["art"], r["datum"], r["betrag_von"], r["besitzer"]): r for r in rows}.values():
        z = je.setdefault(r["ticker"].replace(".", "-"), {"k": set(), "v": set(), "d": "", "g": "", "l": []})
        z["k" if r["art"] == "P" else "v"].add(r["abgeordneter"])
        z["d"], z["g"] = max(z["d"], r["datum"]), max(z["g"], r["gemeldet"] or "")
        z["l"].append([r["datum"], r["abgeordneter"], "K" if r["art"] == "P" else "V", r["betrag_von"], r["betrag_bis"], r["gemeldet"]])
    # je Aktie: [Zahl der Käufer, Zahl der Verkäufer, neuester Handel, die letzten vier Geschäfte]
    aktien = {t: [len(z["k"]), len(z["v"]), z["d"], sorted(z["l"], key=lambda x: x[0], reverse=True)[:4]] for t, z in je.items()}
    return {"ab": ab, "leute": len({r["abgeordneter"] for r in rows}), "n": len(rows), "aktien": aktien}


def run(heute: date | None = None, holen=None, kurse=None) -> int:
    heute = heute or date.today()
    kurse = kurse or (lambda s, start: yahoo.fetch_prices(s, start=start))
    with db.connect() as conn:
        sammeln(conn, heute, holen)
        alle = [dict(r) for r in conn.execute("SELECT * FROM sonder_ereignisse ORDER BY datum DESC")]
        try:
            pol = politik(conn, heute)
        except Exception as e:
            log.warning("Kongress-Trades nicht lesbar: %s", e)
            pol = None
        pr = None
        try:
            log.info("Präsident: %d neue Meldungen gelesen", praesident.lesen(conn, heute, holen))
        except Exception as e:
            log.warning("Präsident: Meldungen nicht abrufbar (%s), frühere bleiben", e)
        try:
            pr = praesident.zusammenfassen(conn, heute, praesident.firmen_aus(ZIEL.parent / "ranking.json"))
        except Exception as e:
            log.warning("Präsident: Auswertung gescheitert: %s", e)
    grenze = {"raus": heute - timedelta(days=RAUS_TAGE), "ab": heute - timedelta(days=ABSPALTUNG_TAGE)}
    liste = [e for e in alle if date.fromisoformat(e["datum"]) >= grenze[e["art"]]]
    if not liste and not (pol and pol["aktien"]):
        log.warning("Besondere Lagen: keine Daten, sonder.json bleibt unverändert")
        return 0
    start = min((e["datum"] for e in liste), default=heute.isoformat())
    p = kurse(sorted({e["ticker"] for e in liste}) + ["^GSPC"], start) if liste else pd.DataFrame()
    spx = p["^GSPC"] if "^GSPC" in p else pd.Series(dtype=float)
    out: dict = {"stand": heute.isoformat(), "raus": [], "ab": [], "pol": pol, "pr": pr}
    try:  # ohne Kurse heute (Yahoo gesperrt) bleiben die Werte vom letzten Mal, mit ihrem eigenen Stand in „bis“
        alt = json.loads(ZIEL.read_text(encoding="utf-8"))
        vorher = {(a, x["t"], x["d"]): {f: x[f] for f in ("r", "x", "bis") if f in x} for a in ("raus", "ab") for x in alt[a]}
    except (OSError, ValueError, KeyError):
        vorher = {}
    for e in liste:
        werte = seitdem(p[e["ticker"]], spx, date.fromisoformat(e["datum"])) if e["ticker"] in p and len(spx.dropna()) else {}
        out[e["art"]].append({"t": e["ticker"], "n": e["name"], "d": e["datum"], **({"g": e["grund"]} if e["grund"] else {}), **(werte or vorher.get((e["art"], e["ticker"], e["datum"]), {}))})
    ZIEL.parent.mkdir(parents=True, exist_ok=True)
    ZIEL.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    log.info("Besondere Lagen: %d aus dem S&P 500, %d Abspaltungen, %d Aktien mit Kongress-Trades", len(out["raus"]), len(out["ab"]),
             len(pol["aktien"]) if pol else 0)
    return len(liste)


if __name__ == "__main__":
    from .collect import setup_logging

    setup_logging()
    sys.exit(0 if run() else 1)
