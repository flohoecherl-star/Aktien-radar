"""Daten für die Ranglisten-Seite: data/web/ranking.json (alle Aktien) und data/web/charts.json
(Charttechnik der besten Werte). Aufruf: python -m aktien_radar.web
"""

from __future__ import annotations

import json
import logging
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from . import db, dossier, eignung, fundamente, gegenprobe, gewinnqualitaet, isin, meine, pruefungen, sec_ausland, technik
from .briefing import MAX_LUECKEN
from .collect import setup_logging
from .factors import MINOR_UNITS, PROFILES
from .config import DATA_DIR, MARKETS
from .sources import yahoo
from .zahlen import umsatz as jahresumsatz

log = logging.getLogger("aktien_radar")
WEB_DIR = DATA_DIR / "web"
FAKTEN = Path(__file__).with_name("perlen_dossiers.json")  # recherchierte Fakten zu Perlen, Format wie tenbagger_dossiers.json; das schwerste Risiko zuerst
ZWEITE_AKTIE = {"US:GOOGL": "US:GOOG"}  # dieselbe Firma mit zwei Aktien: dieselben Fakten
CHART_TOP_PROFIL = 10  # je Markt die besten jedes Anlageprofils (Defensiv, Ausgewogen, Offensiv)


def _num(v, n=1):
    return None if v is None or pd.isna(v) else round(float(v), n)


def _txt(v) -> str:
    """Leertext statt None/NaN (pandas liest leere TEXT-Spalten je nach Version als NaN, das wäre ungültiges JSON)."""
    return "" if v is None or (isinstance(v, float) and v != v) else str(v)


def _int(v):
    return None if v is None or pd.isna(v) else int(v)


def _pct(v):
    """Anteil (0,25) als Prozentzahl ohne Nachkommastelle (25)."""
    return None if v is None or pd.isna(v) else round(float(v) * 100)


def _mal100(v):
    return None if v is None or pd.isna(v) else float(v) * 100


def welt_export() -> None:
    """Tageskurse des Welt-ETF für den Vergleich in „Meine Aktien“ (data/web/welt.json)."""
    from .depot import WELT

    p = yahoo.fetch_prices([WELT["symbol"]], period="5y")
    s = p[WELT["symbol"]].dropna() if WELT["symbol"] in p else pd.Series(dtype=float)
    if len(s) < 20:
        log.warning("Welt-ETF-Kurse nicht verfügbar, welt.json bleibt unverändert")
        return
    WEB_DIR.mkdir(parents=True, exist_ok=True)
    (WEB_DIR / "welt.json").write_text(json.dumps(
        {"label": WELT["label"], "d": [str(t.date()) for t in s.index], "k": [round(float(v), 2) for v in s]},
        separators=(",", ":")), encoding="utf-8")


def fx_export() -> None:
    """Wechselkurse (Einheiten je Euro) der letzten zwei Jahre für den Wertverlauf des eigenen Depots (data/web/fx.json)."""
    rows = json.loads((WEB_DIR / "ranking.json").read_text(encoding="utf-8"))["rows"]
    codes = sorted({MINOR_UNITS.get(r["cur"], r["cur"]) for r in rows if r.get("cur")} - {"EUR"})
    fx = yahoo.fetch_fx_history(codes, date.today() - timedelta(days=740)).sort_index().ffill()
    if len(fx) < 100:
        log.warning("Wechselkurse nicht verfügbar, fx.json bleibt unverändert")
        return
    (WEB_DIR / "fx.json").write_text(json.dumps(
        {"d": [str(t.date()) for t in fx.index], **{c: [None if pd.isna(v) else float(f"{v:.5g}") for v in fx[c]] for c in fx}},
        separators=(",", ":")), encoding="utf-8")


def chart_auswahl(today: pd.DataFrame) -> list[tuple[str, str]]:
    ok = today[today["daten_luecken"] < MAX_LUECKEN]
    picked: list[tuple[str, str]] = []
    for market in MARKETS:
        m = ok[ok["market"] == market]
        teile = [m.dropna(subset=[p["rang"]]).sort_values(p["rang"]).head(CHART_TOP_PROFIL)
                 for p in PROFILES.values() if p["rang"] in m]
        if not teile:
            continue
        for r in pd.concat(teile).itertuples():
            if (r.ticker, r.market) not in picked:
                picked.append((r.ticker, r.market))
    return picked


def charts(datum: str, auswahl: list[tuple[str, str]]) -> dict[str, dict]:
    """Holt Kerzen, rechnet die Charttechnik und speichert die Kurzfassung in der Datenbank."""
    symbole = {yahoo.yahoo_symbol(t, m): (t, m) for t, m in auswahl}
    kerzen = yahoo.fetch_ohlc(list(symbole))
    out: dict[str, dict] = {}
    with db.connect() as conn:
        for sym, (t, m) in symbole.items():
            if sym not in kerzen:
                continue
            try:
                a = technik.analyse(kerzen[sym])
            except Exception as e:  # eine kaputte Kursreihe darf den Lauf nicht stoppen
                log.error("Charttechnik %s fehlgeschlagen: %s", sym, e)
                continue
            if a is None:
                log.info("Zu wenig Kurshistorie für %s", sym)
                continue
            text = technik.kurztext(a)
            db.save_technik(conn, datum, t, m, a, text)
            out[f"{m}:{t}"] = a
    log.info("Charttechnik: %d von %d Werten", len(out), len(auswahl))
    return out


def charts_ergaenzen(neu: dict[str, dict], auswahl, pfad: Path, datum: str) -> dict[str, dict]:
    """Fehlt heute eine Kerzenreihe (Yahoo gesperrt), bleibt der letzte Chart dieser Aktie, höchstens CHART_ALT Tage lang.
    Jeder Chart trägt sein eigenes Datum."""
    fehlt = {f"{m}:{t}" for t, m in auswahl or []} - set(neu)
    if not fehlt or not pfad.exists():
        return neu
    try:
        alt = json.loads(pfad.read_text(encoding="utf-8"))["charts"]
    except (ValueError, KeyError, OSError):
        return neu
    ab = (date.fromisoformat(datum) - timedelta(days=CHART_ALT)).isoformat()
    bleibt = {k: alt[k] for k in fehlt if k in alt and str(alt[k].get("datum") or "") >= ab}
    if bleibt:
        log.warning("Charts: %d von %d fehlen heute, %d bleiben vom letzten Mal", len(fehlt), len(auswahl), len(bleibt))
    return {**neu, **bleibt}


def strategie_tags(conn, datum: str) -> dict[tuple[str, str], list[str]]:
    """Welche Strategie-Screens eine Aktie an diesem Tag getroffen hat. Leer, wenn es die Tabelle noch nicht gibt."""
    try:
        hits = conn.execute("SELECT ticker, market, strategie FROM strategie_treffer WHERE datum=?", (datum,)).fetchall()
    except Exception:
        return {}
    out: dict[tuple[str, str], list[str]] = {}
    for r in hits:
        out.setdefault((r["ticker"], r["market"]), []).append(r["strategie"])
    return out


OHNE_KURS_LAEUFE = 3
AKTIEN_MINUS = -20  # Prozent in einem Jahr
CHART_ALT = 14  # Tage, die ein alter Chart einspringen darf
UE_TAGE = 270  # älter ist ein von Hand belegter Stand zur Übernahme überholt; dann zählt wieder nur das Kurssignal


def uebernahmen(heute: date | None = None) -> dict[str, dict]:
    """{Aktie: {a: „fest“ (Barpreis), „aktien“ (Tausch) oder „beendet“, t: Satz, q, url, d, p: Barpreis, w: Währung}}
    aus uebernahmen.json: nur Firmen, die gekauft werden, jede Angabe mit Quelle recherchiert."""
    p, ab = Path(__file__).with_name("uebernahmen.json"), ((heute or date.today()) - timedelta(days=UE_TAGE)).isoformat()
    return {k: u for k, u in json.loads(p.read_text(encoding="utf-8")).items() if u["d"] >= ab}


def mit_abstand(ue: dict, kurs, waehrung: str | None) -> dict:
    """Ergänzt ab: so viel % liegt der Barpreis über dem Kurs. Nur in derselben Währung."""
    teiler = 100 if waehrung in MINOR_UNITS else 1
    if ue.get("p") and kurs and pd.notna(kurs) and MINOR_UNITS.get(waehrung, waehrung) == ue["w"]:
        return {**ue, "ab": round((ue["p"] / (float(kurs) / teiler) - 1) * 100, 1)}
    return ue


def aktienzahl_auffrischen(zeile: dict, neu, datum: str) -> None:
    """Nimmt das Wachstum der Aktienzahl aus dem neuesten Quartalsbericht, wenn es deutlich von dem der Jahresabschlüsse abweicht
    (Devon nach einer Übernahme: +82 % statt -4,5 %; Salesforce nach Rückkäufen: -15 % statt -3,4 %). Ein Rückgang um mehr als
    AKTIEN_MINUS ist eher eine Zusammenlegung oder Aufspaltung als ein Rückkauf und zählt nicht. Nur wenn die Zahl zum Börsenwert passt; bei mehreren Aktiengattungen
    nennt das Deckblatt oft nur eine."""
    mc, k = (zeile.get("kz") or {}).get("mc"), zeile.get("k")
    if not mc or not k or (date.fromisoformat(datum) - date.fromisoformat(neu["tag"])).days > 200:
        return
    if abs(neu["anzahl"] * k / 1e9 / mc - 1) > 0.05 or neu["wachstum"] > 400:
        return
    if neu["wachstum"] < AKTIEN_MINUS:
        return
    if zeile.get("ak") is None or abs(neu["wachstum"] - zeile["ak"]) > 3:
        zeile["ak"], zeile["akq"] = neu["wachstum"], neu["tag"]


def ohne_kurs(conn, datum: str) -> set[tuple[str, str]]:
    """Aktien, die in mindestens OHNE_KURS_LAEUFE Läufen nie einen Kurs hatten: von der Börse verschwunden (GrandVision, Encavis),
    stehen aber noch in den Indexlisten. Ein einzelner Abruffehler reicht dafür nicht."""
    try:
        zeilen = conn.execute(
            """SELECT ticker, market FROM rankings WHERE datum <= ? AND datum IN (SELECT datum FROM rankings WHERE kurs IS NOT NULL)
               GROUP BY ticker, market HAVING COUNT(kurs) = 0 AND COUNT(DISTINCT datum) >= ?""", (datum, OHNE_KURS_LAEUFE)).fetchall()
    except sqlite3.Error:  # sehr alte Datenbank ohne Kursspalte
        return set()
    return {(r[0], r[1]) for r in zeilen}


def frueherer_stand(conn, datum: str) -> tuple[str | None, dict[tuple[str, str], list[float]]]:
    """(Tag, {Aktie: [Preis, Qualität]}) des letzten Laufs vor mindestens fünf Tagen, für die Bewegung auf der Karte."""
    try:
        zeile = conn.execute("""SELECT datum FROM rankings WHERE datum <= date(?, '-5 days') GROUP BY datum
                                HAVING COUNT(*) >= 1000 ORDER BY datum DESC LIMIT 1""", (datum,)).fetchone()
        if not zeile:
            return None, {}
        werte = conn.execute("SELECT ticker, market, bewertung, qualitaet FROM rankings WHERE datum=?", (zeile[0],)).fetchall()
    except sqlite3.Error:
        return None, {}
    return zeile[0], {(w[0], w[1]): [round(w[2], 1), round(w[3], 1)] for w in werte if w[2] is not None and w[3] is not None}


def ranking_rows(conn, datum: str, names: dict, indices: dict) -> list[dict]:
    today = pd.read_sql_query("SELECT * FROM rankings WHERE datum=?", conn, params=(datum,))
    themes = pd.read_sql_query(
        "SELECT ticker, market, thema, staerke, begruendung FROM company_themes ORDER BY staerke DESC", conn)
    ue = uebernahmen()
    # Begründung nur für wichtige Themen (ab Stärke 5), damit die Datei klein bleibt
    th = {k: [[t, int(s), _txt(b) if s >= 5 else ""] for t, s, b in g[["thema", "staerke", "begruendung"]].values]
          for k, g in themes.groupby(["ticker", "market"], sort=False)}
    desc = {(r.ticker, r.market): _txt(r.beschreibung) for r in
            pd.read_sql_query("SELECT ticker, market, beschreibung FROM companies", conn).itertuples()}
    warn = pd.read_sql_query(
        """SELECT n.ticker, n.market, n.headline, n.url FROM news n JOIN news_scores s USING (uid)
           WHERE s.richtung='negativ' AND s.relevanz >= 6 AND COALESCE(n.market,'') != ''
             AND n.published_at >= datetime('now','-3 days') ORDER BY s.relevanz DESC""", conn)
    w = {k: [{"h": r.headline, "u": r.url} for r in g.head(3).itertuples()]
         for k, g in warn.groupby(["ticker", "market"], sort=False)}
    dos = dossier.laden(conn)
    try:
        pz = pruefungen.laden(conn)
    except Exception as e:  # Zusatzprüfungen sind Beiwerk: Seite ohne sie statt gar keine Seite
        log.warning("Zusatzprüfungen nicht lesbar: %s", e)
        pz = {}
    sg = strategie_tags(conn, datum)
    abschluss = eignung.abschluesse(conn)
    bekannt = meine.branchen(conn)
    _, signale = meine.laden(conn, datum)
    jahreswerte = fundamente.laden(conn)
    try:
        neueste = {r["ticker"]: r for r in conn.execute("SELECT * FROM sec_deckblatt")}
    except sqlite3.Error:  # vor dem ersten Lauf mit dieser Tabelle
        neueste = {}
    try:  # Jahresberichte der SEC für die Gegenprobe der Kriterien (gegenprobe.py)
        amtlich = {(r["ticker"], "US"): json.loads(r["daten"]) for r in conn.execute("SELECT ticker, daten FROM sec_jahre")}
    except (sqlite3.Error, ValueError):
        amtlich = {}
    try:
        quartale = {r["ticker"]: json.loads(r["daten"]) for r in conn.execute("SELECT * FROM sec_quartal")}
    except (sqlite3.Error, ValueError):  # vor dem ersten Lauf mit dieser Tabelle
        quartale = {}
    amtlich |= sec_ausland.laden(conn)  # Firmen außerhalb der USA, die auch in New York gehandelt werden
    sec_nummer = {(z["ticker"], z["markt"]): [z["cik"], z["bericht"]] for z in sec_ausland.liste()}
    recherche = json.loads(FAKTEN.read_text(encoding="utf-8"))
    recherche |= {zweite: recherche[k] for zweite, k in ZWEITE_AKTIE.items() if k in recherche}
    isins = isin.sichere()
    try:  # Forschung in % vom Umsatz, für die Perlen-Zeichen der Seite
        forschung = {(r["ticker"], r["market"]): r["rd_intensity"] for r in conn.execute("SELECT ticker, market, rd_intensity FROM rd_cache")}
    except sqlite3.Error:
        forschung = {}
    rows, weg = [], ohne_kurs(conn, datum)
    if weg:
        log.info("Ohne Kurs seit %d Läufen, nicht auf der Seite: %s", OHNE_KURS_LAEUFE, ", ".join(sorted(names.get(k, k[0]) for k in weg)))
    for r in today.itertuples():
        k = (r.ticker, r.market)
        if k in weg:
            continue
        rows.append({
            "t": r.ticker, "n": names.get(k, r.ticker), "m": r.market, "i": indices.get(k, ""),
            # Liefert Yahoo heute keinen Sektor, zählt der zuletzt bekannte (nur Anzeige, der Score bleibt)
            "s": r.sector if _txt(r.sector) not in ("", "Unbekannt") else bekannt.get(k, (None, None))[0] or "Unbekannt", "sc": _num(r.score), "r": int(r.rang),
            "sa": _num(getattr(r, "score_ausgewogen", None)), "ra": _int(getattr(r, "rang_ausgewogen", None)),
            "so": _num(getattr(r, "score_offensiv", None)), "ro": _int(getattr(r, "rang_offensiv", None)),
            "wo": _num(getattr(r, "o_wachstum", None)),
            "x": [_txt(getattr(r, f"ax_{n}", None)) for n in PROFILES],
            "b": _num(r.bewertung), "q": _num(r.qualitaet), "mo": _num(r.momentum), "ri": _num(r.risiko),
            "l": int(r.daten_luecken), "tr": _num(r.trend_200 * 100 if r.trend_200 is not None else None),
            "v": _num(getattr(r, "volatility", None), 3),
            # Langfrist-Anzeige in Prozent (langfrist.py), ändert den Rang nicht
            "l10": _pct(getattr(r, "rendite_10j", None)), "l10p": _num(getattr(r, "rendite_10j_perz", None)),
            "l1": _pct(getattr(r, "rendite_1j", None)), "ah": _pct(getattr(r, "abstand_ath", None)),
            "ahj": _int(getattr(r, "ath_jahr", None)),
            "th": th.get(k, []), "w": w.get(k, []), "d": desc.get(k, ""),
            "isin": isins.get(k),  # nur sichere ISINs (isin.py), sonst null
        })
        # Vergleichs-Score, Datenprüfung und Kurs (ab 21.12.2026; ältere Läufe haben die Spalten leer)
        rows[-1].update({
            "ns": [_num(getattr(r, f"neu_score_{n}", None)) for n in PROFILES],
            "nr": [_int(getattr(r, f"neu_rang_{n}", None)) for n in PROFILES],
            "qn": _num(getattr(r, "qualitaet_neu", None)), "mn": _num(getattr(r, "momentum_neu", None)),
            "fo": _num(_mal100(forschung.get(k))), "gp": _pct(getattr(r, "gp_assets", None)), "ak": _num(_mal100(getattr(r, "aktien_aenderung", None))),
            "rv": _num(_mal100(getattr(r, "rev_90t", None))), "rb": _num(getattr(r, "rev_breite", None), 2),
            "k": _num(getattr(r, "kurs_eur", None), 4), "fe": _txt(getattr(r, "datenfehler", None))})
        # Messwerte für den Kriterien-Check; die persönlichen Schwellen liegen im privaten Speicher der Seite
        fin, finanzfirma = abschluss.get(k, (pd.DataFrame(), False))
        rows[-1]["kz"] = eignung.web(
            fin, finanzfirma, verwalter=bekannt.get(k, (None, None))[1] == "Asset Management", umsatz_quartal=getattr(r, "revenue_growth", None),
            kgv_neu=getattr(r, "kgv_erwartet", None), kgv_lfd=getattr(r, "kgv_laufend", None),
            kgv_alt=getattr(r, "kgv_letzte12", None), market_cap=getattr(r, "market_cap", None),
            kurs=getattr(r, "kurs", None), kurs_eur=getattr(r, "kurs_eur", None), waehrung=getattr(r, "waehrung", None))
        kz = rows[-1]["kz"]  # Kennzahlen aus mehreren Jahresabschlüssen (fundamente.py)
        kz.update(fundamente.kennzahlen(jahreswerte.get(k, {}), kz.get("mg"), bool(kz.get("fin"))))
        if _txt(getattr(r, "kennzahlen_vom", None)):
            rows[-1]["kzv"] = r.kennzahlen_vom  # Datum der übernommenen Kennzahlen oder „fehlt“
        if r.market == "US" and r.ticker in neueste:
            aktienzahl_auffrischen(rows[-1], neueste[r.ticker], datum)
        if (sp := gegenprobe.pruefen(kz, amtlich.get(k), {e: jahresumsatz(j) for e, j in jahreswerte.get(k, {}).items()})):
            if k[1] == "US" and not kz.get("fin") and "kzv" not in rows[-1]:
                letzter = max(jahreswerte.get(k, {}), default=None)
                sp |= gegenprobe.quartal(kz.get("uq"), quartale.get(k[0]), datum, jahresumsatz(jahreswerte[k][letzter]) if letzter else None)
            rows[-1]["sp"] = sp | ({"c": sec_nummer[k]} if k in sec_nummer else {})  # c: Nummer bei der SEC und Art des Berichts, für den Link
        if echt := gewinnqualitaet.messen(jahreswerte.get(k), bool(kz.get("fin"))):
            rows[-1]["echt"] = echt
        if fakten := recherche.get(f"{r.market}:{r.ticker}"):
            rows[-1]["dos"] = fakten
        rows[-1]["kf"] = fundamente.teil(f"{r.market}:{r.ticker}")  # Nummer der Kursdatei
        rows[-1]["cur"] = _txt(getattr(r, "waehrung", None))
        if f"{r.market}:{r.ticker}" in ue:
            rows[-1]["ue"] = mit_abstand(ue[f"{r.market}:{r.ticker}"], getattr(r, "kurs", None), getattr(r, "waehrung", None))
        rows[-1].update(signale.get(k, {}))  # Freitagswerte, Zahlentermin, Quartalsumsätze (meine.py)
        if r.market == "US" and not kz.get("fin") and (e := max(jahreswerte.get(k, {}), default=None)):
            if neu := gegenprobe.quartalsreihe(rows[-1].get("uy"), quartale.get(r.ticker), jahresumsatz(jahreswerte[k][e])):
                log.info("Letztes Quartal von %s laut SEC %+.1f %% statt %+.1f %%", r.ticker, neu[0][1], rows[-1]["uy"][0][1])
                rows[-1]["uy"] = neu
        if k in sg:  # Treffer der Strategie-Screens (strategien_lauf.py), z. B. ["momentum", "darvas"]
            rows[-1]["sg"] = sg[k]
        if k in pz:  # Zusatzprüfungen der Spitzenwerte (Quartals-Check, 8-K, Insider, Kongress)
            rows[-1]["zp"] = pruefungen.web(pz[k])
        if k in dos:  # Pro und Contra nur für die Spitzenwerte
            rows[-1]["p"] = {"e": dos[k]["erstellt"], **dos[k]["dossier"],
                             "news": [{"h": n["h"], "u": n["u"], "q": n["q"], "d": n["d"], **({"alt": 1} if n.get("alt") else {})}
                                      for n in dos[k]["news"]]}
    meine.doppelnotierungen(rows)
    return rows


def export(datum: str, chart_daten: dict[str, dict] | None = None, auswahl: list[tuple[str, str]] | None = None) -> None:
    from .universe import load_universe

    uni = load_universe()
    names = {(u["ticker"], u["market"]): u["name"] for u in uni}
    indices = {(u["ticker"], u["market"]): u.get("indices", "") for u in uni}
    with db.connect() as conn:
        rows = ranking_rows(conn, datum, names, indices)
        freitage, _ = meine.laden(conn, datum)
        vorher, damals = frueherer_stand(conn, datum)
        for r in rows:
            if (r["t"], r["m"]) in damals:
                r["v0"] = damals[r["t"], r["m"]]
        regime = meine.marktlinie(conn, datum)
    WEB_DIR.mkdir(parents=True, exist_ok=True)
    (WEB_DIR / "ranking.json").write_text(
        json.dumps({"datum": datum, "freitage": freitage, "regime": regime, "vorher": vorher, "rows": rows}, ensure_ascii=False,
                   separators=(",", ":")), encoding="utf-8")
    if chart_daten is not None:
        chart_daten = charts_ergaenzen(chart_daten, auswahl, WEB_DIR / "charts.json", datum)
        (WEB_DIR / "charts.json").write_text(
            json.dumps({"datum": datum, "charts": chart_daten}, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8")
    log.info("Webdaten geschrieben: %d Aktien, %s", len(rows),
             "Charts unverändert" if chart_daten is None else f"{len(chart_daten)} Charts")


def run() -> int:
    with db.connect() as conn:
        datum = db.latest_ranking_date(conn)
        if not datum:
            log.error("Noch kein Ranking vorhanden")
            return 1
        today = pd.read_sql_query("SELECT * FROM rankings WHERE datum=?", conn, params=(datum,))
    auswahl = chart_auswahl(today)
    export(datum, charts(datum, auswahl), auswahl)
    try:
        welt_export()
    except Exception as e:
        log.warning("Welt-ETF-Export fehlgeschlagen: %s", e)
    try:
        fx_export()
    except Exception as e:
        log.warning("Export der Wechselkurse fehlgeschlagen: %s", e)
    return 0


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
