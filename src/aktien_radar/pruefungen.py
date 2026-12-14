"""Zusatzprüfungen der Spitzenwerte zusammengeführt: Quartals-Check, 8-K-Meldungen, Kongress-Trades, Insider-Kauf-Cluster.

Herkunft: Skills aus day-trader-skill (trader-analyst, trader-news, trader-pelosi), angepasst an das Wochen-Radar.
Alle vier ändern keinen Rang. Sie liefern Prüfhinweise für Briefing, Dossier und Ranglisten-Seite.
Dieses Modul lädt die gespeicherten Ergebnisse und formt die Texte; es ruft selbst nichts ab.
Insiderkäufe: Die gibt es schon seit PR 22 als Strategie-Screen „Insider-Kauf-Cluster (USA)“ (strategien.py, Finnhub,
Routine-Käufer ausgenommen). Sie werden hier nur aus strategie_treffer übernommen, nicht ein zweites Mal abgerufen.
"""

from __future__ import annotations

import logging
from datetime import date

from . import kongress, quartale, sec8k

log = logging.getLogger("aktien_radar")

# Hinweise, die gegen die positive Lesart sprechen (Warnfarbe); alle anderen sind neutrale Information
ERNST = {"einmaleffekt", "sonderertrag", "gewinnsprung", "verlust", "gewinn_einbruch", "umsatz_rueckgang",
         "marge_sinkt", "8k_warnung"}
KURZ = {**quartale.HINWEIS_KURZ, **sec8k.HINWEIS_KURZ, **kongress.HINWEIS_KURZ, "insider_cluster": "Insider-Kauf-Cluster"}


def laden(conn, heute: date | None = None) -> dict[tuple[str, str], dict]:
    """{(ticker, markt): {"quartale": …, "insider": …, "sec8k": …, "kongress": …}} (nur vorhandene Teile)."""
    heute = heute or date.today()
    out: dict[tuple[str, str], dict] = {}
    for art, modul in (("quartale", quartale), ("sec8k", sec8k)):
        try:
            for k, a in modul.laden(conn, heute=heute).items():
                out.setdefault(k, {})[art] = a
        except Exception as e:  # z. B. alte Datenbank ohne Tabelle: dann eben ohne
            log.warning("Zusatzprüfung %s nicht lesbar: %s", art, e)
    try:  # Insider-Kauf-Cluster aus dem letzten Lauf der Strategie-Screens
        for r in conn.execute("""SELECT ticker, market, text FROM strategie_treffer WHERE strategie='insider'
                                 AND datum=(SELECT MAX(datum) FROM strategie_treffer)"""):
            out.setdefault((r["ticker"], r["market"]), {})["insider"] = {"hinweise": ["insider_cluster"], "text": r["text"]}
    except Exception as e:
        log.warning("Insider-Kauf-Cluster nicht lesbar: %s", e)
    try:
        us = [k[0] for k in out if k[1] == "US"]
        for t, a in kongress.je_aktie(conn, us, heute).items():
            out[(t, "US")]["kongress"] = a
    except Exception as e:
        log.warning("Kongress-Trades nicht lesbar: %s", e)
    return out


def hinweise(p: dict) -> list[tuple[str, str, bool]]:
    """[(Schlüssel, Kurztext, ernst)] in fester Reihenfolge."""
    keys = []
    for art in ("quartale", "sec8k", "insider", "kongress"):
        keys += (p.get(art) or {}).get("hinweise", [])
    return [(k, KURZ.get(k, k), k in ERNST) for k in keys]


def texte(p: dict) -> list[tuple[str, str]]:
    """[(Überschrift, Satz)] für Dossier und Seite."""
    out = []
    q = p.get("quartale")
    if q:
        out.append(("Quartalszahlen", " ".join([quartale.kurztext(q), *quartale.hinweis_texte(q)])))
    s = p.get("sec8k")
    if s:
        out.append(("8-K-Meldungen (SEC)", sec8k.kurztext(s)))
    i = p.get("insider")
    if i:
        out.append(("Insider-Kauf-Cluster", i["text"] + " (Strategie-Screen, Finnhub/Form 4)."))
    k = p.get("kongress")
    if k:
        out.append(("Kongress-Trades", kongress.kurztext(k)))
    return out


def dossier_text(p: dict | None) -> list[str]:
    """Zeilen für den Nutzertext des Dossiers (Beleg „Kennzahl“, weil es gelieferte Daten sind)."""
    if not p:
        return []
    return ["", "Zusatzprüfungen (Daten, kein Urteil):", *[f"- {t}: {s}" for t, s in texte(p)]]


def web(p: dict) -> dict:
    """Kompakte Form für ranking.json."""
    return {"h": [[k, kurz, ernst] for k, kurz, ernst in hinweise(p)], "t": [[t, s] for t, s in texte(p)]}


def briefing_lines(us_keys: list[tuple[str, str]], alle: dict, names: dict, stand: dict | None) -> list[str]:
    """Abschnitt „US-Zusatzsignale“: 8-K, Insider, Kongress je US-Spitzenwert, nur wo es etwas gibt."""
    zeilen = []
    for k in us_keys:
        p = alle.get(k) or {}
        teile = []
        s = p.get("sec8k")
        if s and s.get("hinweise"):
            teile += sec8k.warn_texte(s) or [sec8k.kurztext(s)]
        i = p.get("insider")
        if i:
            teile.append(f"Insider-Kauf-Cluster: {i['text']}.")
        kg = p.get("kongress")
        if kg:
            teile.append(kongress.kurztext(kg))
        if teile:
            zeilen.append(f"- **{names.get(k, k[0])} ({k[0]})**: " + " ".join(teile))
    gecheckt = sum(1 for k in us_keys if (alle.get(k) or {}).get("sec8k"))
    if not gecheckt and not stand:
        return []
    lines = ["## US-Zusatzsignale: 8-K, Insider, Kongress", "",
             f"Geprüft: {gecheckt} US-Spitzenwerte. 8-K = Pflichtmeldung an die SEC (letzte 30 Tage), Insider-Kauf-Cluster "
             "= mindestens 2 Insider kaufen binnen 30 Tagen für mindestens 100.000 $ (Strategie-Screen), Kongress = "
             "gemeldete Trades von Abgeordneten des Repräsentantenhauses (90 Tage). Info, kein Kaufsignal; "
             "der Rang bleibt unverändert."]
    if stand:
        lines.append(f"Kongress-Meldungen der letzten {stand['tage']} Tage: {stand['ok']} gelesen, "
                     f"{stand['kein_text']} eingescannt ohne lesbaren Text.")
    lines.append("")
    lines += zeilen or ["Keine Auffälligkeiten bei den US-Spitzenwerten."]
    lines.append("")
    return lines
