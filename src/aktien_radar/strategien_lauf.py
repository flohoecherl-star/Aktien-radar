"""Lauf der Strategie-Screens für das ganze Universum. Aufruf: python -m aktien_radar.strategien_lauf

Holt 5 Jahre Tageskerzen (Yahoo), rechnet Momentum-Rotation, Trend-Dauerläufer, Darvas-Box und Nach-Zahlen-Kandidaten,
lädt Jahresabschlüsse für Qualität/F-Score/Altman-Z schrittweise in einen Zwischenspeicher (90 Tage gültig) und prüft
US-Spitzenwerte auf Insider-Kauf-Cluster (Finnhub). Ergebnis:
- Tabelle strategie_treffer (jeder Tag bleibt erhalten, damit sich später messen lässt, was die Listen taugten)
- data/strategien/briefing_<datum>.md (Abschnitt fürs Morgenbriefing)
- data/web/strategien.json (für die Ranglisten-Seite)
Ein Fehler in einer Strategie stoppt die anderen nicht.
"""

from __future__ import annotations

import io
import json
import logging
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import requests

from . import db, fundamente, insider_de, isin
from . import strategien as S
from .collect import setup_logging
from .config import DATA_DIR, MARKETS, load_settings
from .factors import MINOR_UNITS, PROFILES
from .sources import earnings, yahoo

log = logging.getLogger("aktien_radar")
OUT_DIR = DATA_DIR / "strategien"
WEB_DIR = DATA_DIR / "web"
LISTE_N = 10                 # je Markt und Strategie im Briefing
NACH_ZAHLEN_MAX = 150        # höchstens so viele Kurslücken mit Quartalszahlen abgleichen
BILANZ_NEU_JE_LAUF = int(os.getenv("STRATEGIE_BILANZEN_JE_LAUF") or 400)  # ca. 1,5 s je Wert
BILANZ_ALTER_TAGE = 90
BILANZ_HALB_TAGE = 6  # halbe Antworten beim nächsten Wochenlauf erneut holen
BILANZ_LEER_IN_FOLGE = 15  # so viele leere Antworten nacheinander gelten als Sperre
BILANZ_FORMAT_AB = "2026-12-22"
QUAL_MIN_ABDECKUNG = 0.7     # Qualitäts-Liste erst, wenn 70 % eines Marktes Abschlüsse haben
INSIDER_MAX = 560          # alle US-Aktien des Radars; Finnhub erlaubt 60 Abfragen je Minute, also rund zehn Minuten
INSIDER_ALT = 90           # älter als das darf der letzte Kauf eines übernommenen Treffers nicht sein
INSIDER_FEHLER = 8         # so viele Fehlschläge nacheinander: Quelle gesperrt, Rest beim nächsten Lauf
INSIDER_YAHOO_MAX = 90
# Nur Käufe am Markt; Zuteilungen, Optionen und Rückkäufe der Firma selbst zählen nicht
KAUF_TEXTE = ("Bought at price", "Purchase at price", "Acquisition in the public market")
OHNE_INSIDERDATEN = {"DE", "US"}   # DE kommt von der BaFin (insider_de.py), US über Finnhub
PROFIL_SPITZE = 15           # je Markt und Profil: diese Werte bekommen Prüfschicht und Insider-Check

SCHEMA = """
CREATE TABLE IF NOT EXISTS strategie_treffer (
    datum TEXT NOT NULL, strategie TEXT NOT NULL, ticker TEXT NOT NULL, market TEXT NOT NULL,
    rang INTEGER, wert REAL, status TEXT, text TEXT, details TEXT,
    PRIMARY KEY (datum, strategie, ticker, market)
);
CREATE TABLE IF NOT EXISTS bilanz_cache (   -- Jahresabschlüsse für Qualität, F-Score, Altman-Z (90 Tage gültig)
    ticker TEXT NOT NULL, market TEXT NOT NULL, updated TEXT NOT NULL,
    fin_ccy TEXT, trade_ccy TEXT, sector TEXT, industry TEXT, daten TEXT,
    PRIMARY KEY (ticker, market)
);
"""


def _schema(conn) -> None:
    conn.executescript(SCHEMA)


def _pct(v, n=0) -> str:
    return "–" if v is None or (isinstance(v, float) and not np.isfinite(v)) else f"{v * 100:+.{n}f} %".replace(".", ",")


def _num(v, n=2) -> str:
    return "–" if v is None or (isinstance(v, float) and not np.isfinite(v)) else f"{v:.{n}f}".replace(".", ",")


# ------------------------------------------------------------------ Daten

def kerzen_laden(universe: list[dict]) -> dict[tuple[str, str], pd.DataFrame]:
    symbole = {yahoo.yahoo_symbol(u["ticker"], u["market"]): (u["ticker"], u["market"]) for u in universe}
    roh = yahoo.fetch_ohlc(list(symbole), period="5y")
    out = {}
    for sym, d in roh.items():
        d = d.copy()
        if isinstance(d.index, pd.DatetimeIndex) and d.index.tz is not None:
            d.index = d.index.tz_localize(None)
        out[symbole[sym]] = d
    log.info("Strategien: Kerzen für %d von %d Aktien", len(out), len(symbole))
    return out


def _closes(kerzen: dict, market: str) -> pd.DataFrame:
    teile = {t: d["Close"] for (t, m), d in kerzen.items() if m == market}
    if not teile:
        return pd.DataFrame()
    c = pd.DataFrame(teile).sort_index()
    from .factors import fix_unit_jumps
    return c.apply(lambda s: fix_unit_jumps(s.dropna()).reindex(c.index))


def regime_speichern(conn, kerzen: dict, tage: int = 60) -> int:
    """Schreibt das Marktregime der letzten Handelstage je Markt in die Tabelle markt_regime. Ältere Tage werden
    bei jedem Lauf neu gerechnet (gleiche Regel, gleiche Kurse), ein Tag mit noch laufendem Handel wird beim
    nächsten Lauf überschrieben. Das Depot liest nur Tage vor seinem Kauftag."""
    n = 0
    for market in MARKETS:
        reg = S.regime_verlauf(_closes(kerzen, market), tage)
        rows = [(str(pd.Timestamp(d).date()), market, int(bool(r.ueber)), float(r.abstand))
                for d, r in reg.iterrows() if np.isfinite(r.abstand)]
        conn.executemany("INSERT OR REPLACE INTO markt_regime(datum, market, ueber_200, abstand) VALUES (?,?,?,?)", rows)
        n += len(rows)
    log.info("Marktregime: %d Tage gespeichert", n)
    return n


def reihum(todo: list[tuple[str, str]], cache: dict) -> list[tuple[str, str]]:
    """Zuerst die ganz fehlenden, und die Märkte im Wechsel: Sonst füllt sich ein Markt nach dem anderen,
    und die Qualitäts-Liste der übrigen Märkte bleibt tagelang leer (am 7.12.: USA und Welt 0 %)."""
    out = []
    for gruppe in (False, True):  # False = nicht im Speicher
        je_markt: dict[str, list] = {}
        for k in todo:
            if (k in cache) == gruppe:
                je_markt.setdefault(k[1], []).append(k)
        listen = list(je_markt.values())
        for i in range(max((len(x) for x in listen), default=0)):
            out += [x[i] for x in listen if i < len(x)]
    return out


def _enden(row: dict) -> tuple[str | None, str | None]:
    """(Ende des neuesten Jahres mit Gewinn, Ende des neuesten Jahres mit Umsatz) aus dem Zwischenspeicher."""
    d = json.loads(row.get("daten") or "{}")
    ende = lambda *felder: max((t[:10] for f in felder for t, v in (d.get(f) or {}).items() if v is not None), default=None)
    return ende("net"), ende("net", "revenue", "umsatz_gesamt", "umsatz_operativ")


def halbe_antwort(row: dict) -> bool:
    """Währung, Branche oder der ganze Abschluss fehlen: meist hat Yahoo mitten im Lauf gesperrt (Fehler 401)."""
    return not (row.get("daten") and row.get("fin_ccy") and row.get("trade_ccy") and row.get("sector"))


def bilanzen(conn, universe: list[dict], max_neu: int = BILANZ_NEU_JE_LAUF, pause: float = 0.3) -> dict:
    """Jahresabschlüsse aus dem Zwischenspeicher; fehlende oder alte werden nachgeladen (je Lauf höchstens max_neu)."""
    # Abschlüsse von vor BILANZ_FORMAT_AB kennen die zwei Umsatz-Definitionen noch nicht und werden einmal erneuert
    grenze = max((datetime.now(timezone.utc) - timedelta(days=BILANZ_ALTER_TAGE)).isoformat(), BILANZ_FORMAT_AB)
    bald = max((datetime.now(timezone.utc) - timedelta(days=BILANZ_HALB_TAGE)).isoformat(), BILANZ_FORMAT_AB)
    cache = {(r["ticker"], r["market"]): dict(r) for r in conn.execute("SELECT * FROM bilanz_cache")}
    heute, gemeldet = datetime.now(timezone.utc).date(), fundamente.meldetermine(conn)
    todo = [(u["ticker"], u["market"]) for u in universe
            if (k := (u["ticker"], u["market"])) not in cache or cache[k]["updated"] < (bald if halbe_antwort(cache[k]) else grenze)
            or fundamente.neues_jahr_offen(*_enden(cache[k]), cache[k]["updated"], heute, gemeldet.get(k))]
    todo = reihum(todo, cache)
    if todo:
        log.info("Jahresabschlüsse: %d fehlen oder sind alt, lade %d", len(todo), min(len(todo), max_neu))
    import yfinance as yf
    leer = 0
    for i, (t, m) in enumerate(todo[:max_neu], 1):
        if leer >= BILANZ_LEER_IN_FOLGE:
            log.warning("Jahresabschlüsse: %d Abrufe nacheinander ohne Ergebnis, Rest beim nächsten Lauf", leer)
            break
        sym = yahoo.yahoo_symbol(t, m)
        try:
            tk = yf.Ticker(sym)
            fin = S.tidy({"income": tk.income_stmt, "balance": tk.balance_sheet, "cashflow": tk.cashflow})
            info = yahoo.fetch_info(sym, retries=1)
        except Exception as e:  # ein Wert darf den Lauf nicht stoppen
            log.warning("Jahresabschluss %s nicht verfügbar: %s", sym, e)
            leer += 1
            continue
        alt = cache.get((t, m)) or {}
        leer = leer + 1 if fin.empty else 0
        if fin.empty and alt.get("daten"):  # leer heißt bei einer Sperre „keine Antwort“: ein vorhandener Abschluss bleibt
            time.sleep(pause)
            continue
        row = {"ticker": t, "market": m, "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "fin_ccy": info.get("financialCurrency") or info.get("currency") or alt.get("fin_ccy"),
               "trade_ccy": info.get("currency") or alt.get("trade_ccy"),
               "sector": info.get("sector") or alt.get("sector"), "industry": info.get("industry") or alt.get("industry"),
               "daten": fin.to_json(date_format="iso") if not fin.empty else ""}
        conn.execute("INSERT OR REPLACE INTO bilanz_cache VALUES (:ticker,:market,:updated,:fin_ccy,:trade_ccy,:sector,:industry,:daten)", row)
        cache[(t, m)] = row
        if i % 50 == 0:
            conn.commit()
            log.info("Jahresabschlüsse %d/%d", i, min(len(todo), max_neu))
        time.sleep(pause)
    return cache


def _fin_frame(row: dict) -> pd.DataFrame:
    if not row or not row.get("daten"):
        return pd.DataFrame()
    df = pd.read_json(io.StringIO(row["daten"]))
    df.index = pd.to_datetime(df.index)
    if df.index.tz is not None:
        df.index = df.index.tz_localize(None)
    return df.sort_index()


def _preis_in_bilanzwaehrung(kurs: float, row: dict) -> float:
    trade = row.get("trade_ccy")
    major = MINOR_UNITS.get(trade, trade)
    px = kurs / 100 if trade in MINOR_UNITS else kurs
    fin = row.get("fin_ccy") or major
    if not fin or fin == major:
        return px
    fx = yahoo.fx_rate(fin, major)  # 1 Einheit Bilanzwährung in Handelswährung
    return px / fx if fx else np.nan


def insider_holen(ticker: str, key: str, heute: date) -> list[dict]:
    resp = requests.get("https://finnhub.io/api/v1/stock/insider-transactions",
                        params={"symbol": ticker, "from": str(heute - timedelta(days=4 * 365 + 30)), "to": str(heute),
                                "token": key}, timeout=20)
    if resp.status_code == 429:
        time.sleep(30)
        return insider_holen(ticker, key, heute)
    resp.raise_for_status()
    return (resp.json() or {}).get("data") or []


_INSIDER_CACHE: dict[str, pd.DataFrame] = {}
AUSFALL_TEXT = ("Diesmal waren die Insiderdaten außerhalb der USA bei Yahoo nicht abrufbar; "
                "die Liste enthält nur die USA.")


def insider_yahoo_holen(symbol: str) -> pd.DataFrame | None:
    import yfinance as yf

    if symbol in _INSIDER_CACHE:
        return _INSIDER_CACHE[symbol]
    return yf.Ticker(symbol).insider_transactions


def insider_vorab(holen=insider_yahoo_holen, pause: float = 0.5) -> int:
    """Holt die Yahoo-Insidertabellen der Spitzenwerte direkt nach der Rangliste. Am Ende des Laufs sperrt Yahoo
    diese Abfrage nach den vielen Abrufen davor oft (Probelauf 21.12.2026: 0 von 90 mit Daten)."""
    with db.connect() as conn:
        spitze = spitzenwerte(conn, db.latest_ranking_date(conn))
    for t, m in [k for k in spitze if k[1] not in OHNE_INSIDERDATEN][:INSIDER_YAHOO_MAX]:
        sym = yahoo.yahoo_symbol(t, m)
        try:
            tabelle = holen(sym)
            if tabelle is not None and not tabelle.empty:  # leer kann auch „gesperrt“ heißen: später neu fragen
                _INSIDER_CACHE[sym] = tabelle
        except Exception as e:
            log.info("Insider %s: %s", t, e)
        time.sleep(pause)
    log.info("Insider-Tabellen vorab geholt: %d", len(_INSIDER_CACHE))
    return len(_INSIDER_CACHE)


def yahoo_kaeufe(tabelle: pd.DataFrame | None, kurs_usd: float) -> list[dict]:
    """Yahoo-Insidertabelle -> Format von S.insider_cluster. Der Wert wird aus Stückzahl × aktuellem Kurs gerechnet,
    weil Yahoos Preis bei Doppelnotierungen in wechselnden Währungen steht."""
    if tabelle is None or tabelle.empty or not np.isfinite(kurs_usd) or kurs_usd <= 0:
        return []
    out = []
    for r in tabelle.to_dict("records"):
        text, name = str(r.get("Text") or ""), str(r.get("Insider") or "").strip()
        stueck, datum = r.get("Shares"), r.get("Start Date")
        if not text.startswith(KAUF_TEXTE) or str(r.get("Position") or "") == "Issuer" or not name:
            continue
        if pd.isna(stueck) or pd.isna(datum) or stueck <= 0:
            continue
        out.append({"transactionDate": str(pd.Timestamp(datum).date()), "change": float(stueck),
                    "transactionPrice": kurs_usd, "transactionCode": "P", "name": name})
    return out


def treffer_insider_yahoo(kandidaten: list[tuple[str, str]], kerzen: dict, heute: date,
                          holen=insider_yahoo_holen, pause: float = 0.5,
                          status: dict | None = None) -> list[dict]:
    """Insider-Käufe außerhalb der USA (Yahoo), nur für die Spitzenwerte."""
    from .sektoren import waehrung

    rows, geprueft, mit_daten = [], 0, 0
    for t, m in [k for k in kandidaten if k[1] not in OHNE_INSIDERDATEN][:INSIDER_YAHOO_MAX]:
        k = kerzen.get((t, m))
        if k is None or k.empty:
            continue
        geprueft += 1
        try:
            tabelle = holen(yahoo.yahoo_symbol(t, m))
            if tabelle is None or tabelle.empty:
                continue
            mit_daten += 1
            fx = yahoo.fx_rate(waehrung(t, m), "USD")
            kurs = float(k["Close"].dropna().iloc[-1])
            if t.endswith(".L"):  # London: Kurse in Pence
                kurs /= 100
            c = S.insider_cluster(yahoo_kaeufe(tabelle, kurs * fx if fx else np.nan), heute)
        except Exception as e:
            log.info("Insider %s: %s", t, e)
            c = None
        time.sleep(pause)
        if c:
            summe = f"{c['usd']:,}".replace(",", ".")
            rows.append({"strategie": "insider", "ticker": t, "market": m, "wert": c["usd"], "status": "Kauf-Cluster",
                         "text": f"{c['personen']} Insider kauften {c['von']} bis {c['bis']} Aktien für heute rund "
                                 f"{summe} $ (Yahoo, Routinekäufe nicht erkennbar)", "details": c})
    for m in {r["market"] for r in rows}:
        for i, r in enumerate(sorted([r for r in rows if r["market"] == m], key=lambda r: -r["wert"]), 1):
            r["rang"] = i
    log.info("Insider außerhalb USA: %d Cluster, %d geprüft, %d mit Daten", len(rows), geprueft, mit_daten)
    if geprueft >= 10 and mit_daten == 0:
        log.warning("Insider außerhalb USA: Yahoo liefert gerade keine Daten")
        if status is not None:
            status["insider_ausfall"] = True
    return rows


# ------------------------------------------------------------------ Rechnen

def treffer_momentum(kerzen: dict, vormonat=lambda market, signal_datum: set()) -> list[dict]:
    """vormonat(market, signal_datum) liefert das Depot des vorigen Signals (Pufferzone gegen Umschichten)."""
    rows = []
    for market in MARKETS:
        c = _closes(kerzen, market)
        if c.empty:
            continue
        res = S.momentum_rotation(c)
        if res["signal_datum"]:
            res = S.momentum_rotation(c, vormonat(market, res["signal_datum"]))
        for i, p in enumerate(res["picks"], 1):
            kasse = res["regime"] is False
            text = (f"12-1-Rendite {_pct(p['mom'])}, Platz {p['rang_markt']} im Markt, Zielgewicht "
                    f"{_num(p['gewicht'] * 100, 1)} %" + (" (bleibt aus Vormonat)" if p["gehalten"] else ""))
            if kasse:
                text += "; Markt unter 200-Tage-Linie: Regel hält Kasse"
            elif i == len(res["picks"]) and sum(x["gewicht"] for x in res["picks"]) < 0.999:
                text += f"; nur {len(res['picks'])} Werte erfüllen die Regel, Rest des Depots bleibt Kasse"
            rows.append({"strategie": "momentum", "ticker": p["symbol"], "market": market, "rang": i, "wert": p["mom"],
                         "status": "Kasse (Marktregime)" if kasse else "im Depot", "text": text,
                         "details": {"signal_datum": res["signal_datum"], "gewicht": p["gewicht"], "regime": res["regime"],
                                     "n_ziel": res.get("n_ziel"), "n_universe": res["n_universe"]}})
    return rows


def treffer_wochen(kerzen: dict) -> tuple[list[dict], list[dict], dict]:
    """Trend-Dauerläufer und Darvas-Box (beide auf Wochenkerzen) plus Darvas-Rückblick je Markt."""
    dauer, darv, rueck = [], [], {}
    for market in MARKETS:
        c = _closes(kerzen, market)
        if c.empty:
            continue
        idx_w = S.markt_index(c).resample("W-FRI").last()
        scores, trades = [], []
        for (t, m), d in kerzen.items():
            if m != market:
                continue
            try:
                w = S.weekly(d)
                ts = S.trend_stabilitaet(w["Close"])
                if ts and ts["score"] >= S.DAUERLAEUFER_MIN:
                    scores.append((t, ts))
                dv = S.darvas(w)
            except Exception as e:
                log.warning("Wochen-Screens %s: %s", t, e)
                continue
            for tr in dv["trades"]:
                a, b = idx_w.asof(tr["entry_date"]), idx_w.asof(tr["exit_date"])
                trades.append({"ret": tr["ret"], "excess": tr["ret"] - (b / a - 1) if a and b else np.nan})
            if dv["status"] in ("Ausbruch", "Box fertig"):
                box = dv["box"] or {}
                last = float(w["Close"].iloc[-1])
                if dv["status"] == "Ausbruch":
                    e = dv["event"]
                    text = f"Wochenschluss {_num(e['close'])} über Box-Oberkante {_num(e['top'])}, Stop {_num(e['stop'])}"
                    abstand = e["close"] / e["top"] - 1
                else:
                    text = f"Box {_num(box.get('unten'))}–{_num(box.get('oben'))} steht seit {box.get('wochen')} Wochen, Kurs {_num(last)}"
                    abstand = last / box["oben"] - 1 if box.get("oben") else np.nan
                darv.append({"strategie": "darvas", "ticker": t, "market": market, "wert": _f(abstand),
                             "status": dv["status"], "text": text, "details": {"box": box}})
        for i, (t, ts) in enumerate(sorted(scores, key=lambda x: -x[1]["score"]), 1):
            dauer.append({"strategie": "dauerlaeufer", "ticker": t, "market": market, "rang": i, "wert": ts["score"],
                          "status": "Score ≥ 75",
                          "text": f"Score {ts['score']}: Trendgüte R² {_num(ts['r2'])}, Anstieg {_pct(ts['wachstum'])} pro Jahr, "
                                  f"größter Rücksetzer {_pct(ts['max_rueckgang'])}, {_pct(ts['ueber_trend'])} zur Trendlinie",
                          "details": ts})
        rueck[market] = S.darvas_rueckblick(pd.DataFrame(trades, columns=["ret", "excess"]))
    order = {"Ausbruch": 0, "Box fertig": 1}
    darv.sort(key=lambda r: (r["market"], order[r["status"]], -(r["wert"] or -9)))
    for market in MARKETS:
        for i, r in enumerate([r for r in darv if r["market"] == market], 1):
            r["rang"] = i
    return dauer, darv, rueck


def treffer_nach_zahlen(kerzen: dict, pause: float = 0.5, heute: date | None = None,
                        quelle: earnings.Quartalszahlen | None = None) -> list[dict]:
    kand = []
    for (t, m), d in kerzen.items():
        try:
            k = S.gap_kandidat(d)
        except Exception as e:
            log.warning("Gap-Prüfung %s: %s", t, e)
            continue
        if k and not k["zu_weit"]:
            kand.append((t, m, k))
    kand.sort(key=lambda x: -x[2]["gap"])
    log.info("Nach Zahlen: %d Kurslücken, prüfe %d auf Quartalszahlen", len(kand), min(len(kand), NACH_ZAHLEN_MAX))
    if quelle is None:
        quelle = earnings.Quartalszahlen(load_settings().finnhub_api_key, heute or date.today())
    rows = []
    for t, m, k in kand[:NACH_ZAHLEN_MAX]:
        ed, herkunft = quelle.holen(t, m, yahoo.yahoo_symbol(t, m), date.fromisoformat(k["gap_datum"]))
        if herkunft != "Finnhub":  # Finnhub ist schon geladen, nur Yahoo-Abfragen brauchen Pausen
            time.sleep(pause)
        z = S.zahlen_pruefen(k, ed)
        if not z:
            continue
        z["quelle"] = herkunft
        status = "Ausstieg-Regel ausgelöst" if len(z["tells"]) >= 2 else f"Tag {z['tag']} von {S.HALTE_TAGE}"
        text = (f"Zahlen {z['zahlen_datum']} (Quelle {herkunft}): Gewinn je Aktie {_num(z['eps_ist'])} statt {_num(z['eps_schaetzung'])} "
                f"({_pct(z['ueberraschung'])}), Kurslücke {_pct(z['gap'], 1)}; Gap-Zone {_num(z['vortag'])}–{_num(z['eroeffnung'])}, "
                f"Regel-Stop {_num(z['stop'])}, Ziel 1:3 {_num(z['ziel'])}")
        if z["schaetzung_klein"]:
            text += "; Schätzung nahe null, Prozentwert übertreibt"
        if z["tells"]:
            text += "; Warnung: " + ", ".join(z["tells"])
        rows.append({"strategie": "nach_zahlen", "ticker": t, "market": m, "wert": z["ueberraschung"], "status": status,
                     "text": text, "details": z})
    z_ = quelle.zaehler
    log.info("Nach Zahlen: Quartalszahlen gefunden für %d (Finnhub %d, Yahoo %d, Yahoo-Webseite %d), ohne %d; %d Treffer",
             z_["finnhub"] + z_["yahoo"] + z_["webseite"], z_["finnhub"], z_["yahoo"], z_["webseite"], z_["keine"], len(rows))
    rows.sort(key=lambda r: (r["market"], -(r["wert"] or 0)))
    for market in MARKETS:
        for i, r in enumerate([r for r in rows if r["market"] == market], 1):
            r["rang"] = i
    return rows


def treffer_qualitaet(cache: dict, kerzen: dict, universe: list[dict], heute: date) -> tuple[list[dict], dict, dict]:
    """Qualität nach Homm/Hessel, dazu F-Score/Altman-Z je Aktie (für die Prüfschicht) und Abdeckung je Markt."""
    asof = pd.Timestamp(heute)
    rows, pruef, abdeckung = [], {}, {}
    for market in MARKETS:
        uni = [u for u in universe if u["market"] == market]
        if not uni:
            continue
        scores = []
        mit = 0
        for u in uni:
            k = (u["ticker"], market)
            row = cache.get(k)
            if not row or not row.get("daten") or k not in kerzen:
                continue
            mit += 1
            try:
                fin = _fin_frame(row)
                px = _preis_in_bilanzwaehrung(float(kerzen[k]["Close"].dropna().iloc[-1]), row)
                q = S.qualitaet_hh(fin, asof, px, row.get("sector"), row.get("industry"))
                pruef[k] = S.pruefschicht(fin, asof, px, row.get("sector"), row.get("industry"))
            except Exception as e:
                log.warning("Qualität %s: %s", u["ticker"], e)
                continue
            if q:
                scores.append((u["ticker"], q))
        abdeckung[market] = mit / len(uni)
        if abdeckung[market] < QUAL_MIN_ABDECKUNG:
            continue
        top = sorted([s for s in scores if s[1]["score"] >= S.QUAL_MIN], key=lambda x: -x[1]["score"])
        for i, (t, q) in enumerate(top, 1):
            p = pruef.get((t, market), {})
            text = (f"Score {q['score']} (Burggraben {q['burggraben']}, Wachstum {q['wachstum']}, Bilanz {q['bilanz']}, "
                    f"Bewertung {q['bewertung']}); Abschlag zum fairen Wert {_pct(q['abschlag_fair'])}")
            if p.get("f_score") is not None:
                text += f", F-Score {p['f_score']}/9"
            rows.append({"strategie": "qualitaet_hh", "ticker": t, "market": market, "rang": i, "wert": q["score"],
                         "status": "25 % unter fairem Wert" if q["unter_fair_25"] else "Score ≥ 70", "text": text,
                         "details": {**q, **p}})
    return rows, pruef, abdeckung


def spitzenwerte(conn, datum: str | None) -> list[tuple[str, str]]:
    """Die besten Werte jedes Profils je Markt aus dem Faktor-Ranking (Prüfschicht und Insider-Check)."""
    if not datum:
        return []
    today = pd.read_sql_query("SELECT * FROM rankings WHERE datum=?", conn, params=(datum,))
    out = []
    for market in MARKETS:
        m = today[today["market"] == market]
        for p in PROFILES.values():
            if p["rang"] in m:
                for r in m.dropna(subset=[p["rang"]]).sort_values(p["rang"]).head(PROFIL_SPITZE).itertuples():
                    if (r.ticker, r.market) not in out:
                        out.append((r.ticker, r.market))
    return out


def treffer_insider(kandidaten: list[str], key: str | None, heute: date, pause: float = 1.1, status: dict | None = None) -> list[dict]:
    """status["insider_offen"]: Kürzel, die nicht geprüft werden konnten."""
    offen = set(kandidaten[:INSIDER_MAX])
    if status is not None:
        status["insider_offen"] = offen
    if not key:
        log.info("Insider-Check übersprungen: kein FINNHUB_API_KEY")
        return []
    rows, fehler = [], 0
    for i, t in enumerate(kandidaten[:INSIDER_MAX]):
        if i and i % 100 == 0:  # rund eine Viertelstunde ohne Meldung sähe wie ein Hänger aus
            log.info("Insider %d/%d", i, min(len(kandidaten), INSIDER_MAX))
        try:
            c = S.insider_cluster(insider_holen(t, key, heute), heute)
            fehler = 0
            offen.discard(t)
        except Exception as e:
            log.info("Insider %s: %s", t, e)
            c, fehler = None, fehler + 1
            if fehler >= INSIDER_FEHLER:
                log.warning("Insider: %d Abfragen nacheinander gescheitert, Rest beim nächsten Lauf", fehler)
                break
        time.sleep(pause)
        if c:
            rows.append({"strategie": "insider", "ticker": t, "market": "US", "wert": c["usd"], "status": "Kauf-Cluster",
                         "text": f"{c['personen']} Insider kauften {c['von']} bis {c['bis']} für zusammen "
                                 f"{c['usd']:,} $".replace(",", "."), "details": c})
    rows.sort(key=lambda r: -r["wert"])
    for i, r in enumerate(rows, 1):
        r["rang"] = i
    log.info("Insider: %d Cluster bei %d geprüften US-Werten", len(rows), min(len(kandidaten), INSIDER_MAX))
    return rows


def insider_von_zuletzt(conn, offen: set[str], heute: date) -> list[dict]:
    """Letzter bekannter Kauf-Cluster von US-Aktien, die heute nicht abfragbar waren; der letzte Kauf höchstens INSIDER_ALT Tage her."""
    if not offen:
        return []
    ab, out = (heute - timedelta(days=INSIDER_ALT)).isoformat(), {}
    for r in conn.execute("SELECT * FROM strategie_treffer WHERE strategie='insider' AND market='US' AND datum>=? AND datum<? ORDER BY datum",
                          (ab, heute.isoformat())):
        if r["ticker"] in offen and str(json.loads(r["details"] or "{}").get("bis") or "") >= ab:
            out[r["ticker"]] = {"strategie": "insider", "ticker": r["ticker"], "market": "US", "wert": r["wert"], "rang": r["rang"],
                                "status": r["status"], "text": r["text"], "details": json.loads(r["details"] or "{}")}
    if out:
        log.warning("Insider: %d US-Treffer vom letzten Lauf übernommen, weil heute nicht abfragbar", len(out))
    return list(out.values())


def _f(v):
    return None if v is None or not np.isfinite(v) else float(v)


# ------------------------------------------------------------------ Speichern und Ausgeben

def speichern(conn, datum: str, rows: list[dict]) -> None:
    conn.execute("DELETE FROM strategie_treffer WHERE datum=?", (datum,))
    conn.executemany(
        "INSERT OR REPLACE INTO strategie_treffer VALUES (?,?,?,?,?,?,?,?,?)",
        [(datum, r["strategie"], r["ticker"], r["market"], r.get("rang"), _f(r.get("wert")), r.get("status"),
          r.get("text"), json.dumps(r.get("details") or {}, ensure_ascii=False, default=str)) for r in rows])


def gehaltene_momentum(conn, market: str, signal_datum: str) -> set[str]:
    """Momentum-Depot des vorigen Signals (jüngstes Signaldatum vor dem aktuellen) für einen Markt."""
    best, out = "", set()
    for r in conn.execute("SELECT ticker, details FROM strategie_treffer WHERE strategie='momentum' AND market=?", (market,)):
        s = json.loads(r["details"] or "{}").get("signal_datum") or ""
        if not s or s >= signal_datum or s < best:
            continue
        if s > best:
            best, out = s, set()
        out.add(r["ticker"])
    return out


def briefing_markdown(datum: str, rows: list[dict], names: dict, rueck: dict, abdeckung: dict,
                      warnungen: list[tuple[str, str, list[str]]], labor: dict | None = None) -> str:
    lines = [f"## Strategie-Screens (Driftwerk, feste Regeln, keine Prognose) · Kurse vom {datum}", "",
             "Getrennt vom Faktor-Score: Die Screens ändern keinen Rang. Einstufung nach Belegstärke in Klammern. "
             "Kaufzonen, Stops und Ziele sind Regelwerte, keine Kursziele.", ""]
    for key, st in S.STRATEGIEN.items():
        mine = [r for r in rows if r["strategie"] == key]
        lines += [f"### {st.label} ({st.einstufung})", "", f"Regel: {st.regel}", ""]
        if key == "qualitaet_hh":
            fehlt = [f"{MARKETS[m]} {a * 100:.0f} %" for m, a in abdeckung.items() if a < QUAL_MIN_ABDECKUNG]
            if fehlt:
                lines += ["Jahresabschlüsse noch im Aufbau (geladen: " + ", ".join(fehlt) +
                          f"); die Liste erscheint je Markt ab {QUAL_MIN_ABDECKUNG * 100:.0f} %.", ""]
        if key == "momentum" and mine:
            regs = {r["market"]: r["details"].get("regime") for r in mine}
            lines.append("Marktregime (gleichgewichteter Markt über 200-Tage-Linie): " + ", ".join(
                f"{MARKETS[m]} {'positiv' if v else 'negativ, Regel hält Kasse' if v is False else 'unbekannt'}"
                for m, v in regs.items()) + f". Signal vom {mine[0]['details'].get('signal_datum')}.")
            lines.append("")
        if not mine:
            lines += ["Heute keine Treffer.", ""]
        for market, label in MARKETS.items():
            mm = sorted([r for r in mine if r["market"] == market], key=lambda r: r.get("rang") or 999)
            if not mm:
                continue
            lines.append(f"**{label}** ({len(mm)} Treffer" + (f", die ersten {LISTE_N}" if len(mm) > LISTE_N else "") + "):")
            for r in mm[:LISTE_N]:
                lines.append(f"- {names.get((r['ticker'], market), r['ticker'])} ({r['ticker']}) · {r['status']}: {r['text']}")
            lines.append("")
        if key == "darvas" and rueck:
            lines.append("Rückblick 5 Jahre, alle Darvas-Trades im Universum (heutige Indexmitglieder, also geschönt): " + "; ".join(
                f"{MARKETS[m]}: {b['n']} Trades, Treffer {b['treffer'] * 100:.0f} %, Mehrrendite je Trade "
                f"{_pct(b.get('mehrrendite'), 1)}, t = {_num(b.get('t'))}" for m, b in rueck.items() if b.get("n")) + ".")
            lines.append("")
        lines += [f"*Belege:* {st.beleg}. *Grenzen:* {st.grenzen}", ""]
    if warnungen:
        lines += ["### Prüfschicht: Warnzeichen bei Spitzenwerten der Profile", "",
                  "Aus den Jahresabschlüssen (Piotroski F-Score, Altman-Z). Kein Ausschluss, nur ein Grund zum Nachsehen.", ""]
        for t, m, w in warnungen:
            lines.append(f"- {names.get((t, m), t)} ({t}, {MARKETS.get(m, m)}): " + "; ".join(w))
        lines.append("")
    if labor:
        from .labor import briefing_lines
        lines += briefing_lines(labor)
    return "\n".join(lines)


def briefing_lines(datum: str) -> list[str]:
    """Für briefing.py: den fertigen Abschnitt dieses Tages anhängen, falls der Strategie-Lauf geklappt hat."""
    path = OUT_DIR / f"briefing_{datum}.md"
    try:
        return path.read_text(encoding="utf-8").splitlines() + [""] if path.exists() else []
    except OSError:
        return []


def web_export(datum: str, rows: list[dict], abdeckung: dict, rueck: dict, status: dict | None = None) -> None:
    WEB_DIR.mkdir(parents=True, exist_ok=True)
    data = {"datum": datum,
            "strategien": {k: {"label": s.label, "regel": s.regel, "beleg": s.beleg, "einstufung": s.einstufung,
                               "grenzen": s.grenzen + (f" {AUSFALL_TEXT}" if k == "insider" and (status or {}).get(
                                   "insider_ausfall") else "")} for k, s in S.STRATEGIEN.items()},
            "treffer": [{"s": r["strategie"], "t": r["ticker"], "m": r["market"], "r": r.get("rang"), "st": r["status"],
                         "x": r["text"]} for r in rows],
            "abdeckung_qualitaet": abdeckung, "darvas_rueckblick": rueck}
    (WEB_DIR / "strategien.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str),
                                             encoding="utf-8")


def run(heute: date | None = None) -> int:
    from .universe import load_universe

    heute = heute or date.today()
    universe = load_universe()
    if not universe:
        log.error("Strategien: Universum leer")
        return 1
    names = {(u["ticker"], u["market"]): u["name"] for u in universe}
    kerzen = kerzen_laden(universe)
    if not kerzen:
        log.error("Strategien: keine Kursdaten")
        return 1
    datum = heute.isoformat()  # wie das Faktor-Ranking (rank.run), damit beide Tabellen zusammenpassen
    kurs_stand = max(d.index[-1] for d in kerzen.values()).date().isoformat()
    rows: list[dict] = []
    rueck, abdeckung, pruef, warnungen = {}, {}, {}, []
    status: dict = {}
    with db.connect() as conn:
        _schema(conn)
        spitze = spitzenwerte(conn, db.latest_ranking_date(conn))
        try:  # Marktregime je Tag für das Top-5-Depot (depot.py, Variante mit Kasse-Regel)
            regime_speichern(conn, kerzen)
        except Exception as e:
            log.error("Marktregime fehlgeschlagen: %s", e)
        schritte = [
            ("Momentum-Rotation", lambda: rows.extend(treffer_momentum(kerzen, lambda m, s: gehaltene_momentum(conn, m, s)))),
            ("Wochen-Screens", lambda: _wochen(kerzen, rows, rueck)),
            ("Nach Zahlen", lambda: rows.extend(treffer_nach_zahlen(kerzen, heute=heute))),
            ("Qualität", lambda: _qualitaet(conn, universe, kerzen, heute, rows, pruef, abdeckung)),
        ]
        for name, fn in schritte:
            try:
                fn()
            except Exception as e:
                log.error("Strategie %s fehlgeschlagen: %s", name, e)
        us = [t for t, m in spitze if m == "US"] + sorted({r["ticker"] for r in rows if r["market"] == "US"})
        us += sorted(u["ticker"] for u in universe if u["market"] == "US")  # Spitzenwerte zuerst, dann alle übrigen
        try:
            rows.extend(treffer_insider(list(dict.fromkeys(us)), load_settings().finnhub_api_key, heute, status=status))
            rows.extend(insider_von_zuletzt(conn, status.get("insider_offen") or set(), heute))
        except Exception as e:
            log.error("Strategie Insider fehlgeschlagen: %s", e)
        try:
            rows.extend(treffer_insider_yahoo(spitze, kerzen, heute, status=status))
        except Exception as e:
            log.error("Strategie Insider (außerhalb USA) fehlgeschlagen: %s", e)
        try:  # Deutschland: amtliche Meldungen der BaFin, ein einziger Abruf für alle Aktien
            try:
                n = insider_de.sammeln(conn, heute)
            except Exception as e:  # die gesammelten Meldungen bleiben nutzbar
                n = 0
                log.warning("BaFin nicht abrufbar (%s), frühere Meldungen bleiben", e)
            rows.extend(deutsch := insider_de.treffer(conn, universe, {t: i for (t, m), i in isin.sichere().items() if m == "DE"}, heute))
            log.info("Insider Deutschland: %d Meldungen gelesen, %d Kauf-Cluster", n, len(deutsch))
        except Exception as e:
            log.error("Strategie Insider (Deutschland) fehlgeschlagen: %s", e)
        warnungen = [(t, m, pruef[(t, m)]["warnungen"]) for t, m in spitze if pruef.get((t, m), {}).get("warnungen")]
        speichern(conn, datum, rows)
    labor = None
    try:
        from . import labor as L
        labor = L.run()
    except Exception as e:
        log.error("ETF-Labor fehlgeschlagen: %s", e)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    md = briefing_markdown(kurs_stand, rows, names, rueck, abdeckung, warnungen, labor)
    if status.get("insider_ausfall"):
        md += f"\n\n*{AUSFALL_TEXT}*\n"
    (OUT_DIR / f"briefing_{datum}.md").write_text(md, encoding="utf-8")
    web_export(datum, rows, abdeckung, rueck, status)
    log.info("Strategien: %d Treffer (%s)", len(rows), ", ".join(
        f"{k} {sum(r['strategie'] == k for r in rows)}" for k in S.STRATEGIEN))
    return 0


def _wochen(kerzen, rows, rueck):
    dauer, darv, r = treffer_wochen(kerzen)
    rows.extend(dauer + darv)
    rueck.update(r)


def _qualitaet(conn, universe, kerzen, heute, rows, pruef, abdeckung):
    cache = bilanzen(conn, universe)
    conn.commit()
    q, p, a = treffer_qualitaet(cache, kerzen, universe, heute)
    rows.extend(q)
    pruef.update(p)
    abdeckung.update(a)


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
