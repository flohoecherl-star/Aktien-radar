"""Tägliches Faktor-Ranking für das ganze Universum. Aufruf: python -m aktien_radar.rank"""

from __future__ import annotations

import logging
import math
import sys
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

from . import datencheck, db, langfrist, meine, sektoren, zusatzkennzahlen
from .collect import setup_logging
from .config import DATA_DIR
from .factors import GROWTH_METRICS, METRICS, MINOR_UNITS, SCORE_VERSION, chance_score, currencies, fundamental_metrics, price_metrics, score
from .sources import yahoo
from .universe import load_universe

log = logging.getLogger("aktien_radar")
HISTORY_DIR = DATA_DIR / "history"


LEER_IN_FOLGE = 20  # so viele leere Antworten nacheinander gelten als Sperre mitten im Lauf
WARTEN_BEI_SPERRE = (120, 600, 1200)  # Sekunden, zusammen rund eine halbe Stunde
SPERREN_MAX = 3  # antwortet Yahoo immer nur kurz und sperrt wieder, ist nach so vielen Sperren im Lauf Schluss


def yahoo_antwortet(symbole: list[str], warten: tuple[int, ...] = WARTEN_BEI_SPERRE) -> bool:
    """Fragt drei Aktien zur Probe. Liefert keine davon Kennzahlen, bremst Yahoo gerade: abwarten statt alle Aktien
    vergeblich einzeln abzufragen, das würde die Sperre nur verlängern. False = auch nach dem Warten keine Antwort."""
    probe = [symbole[i * len(symbole) // 3] for i in range(min(3, len(symbole)))]
    for runde in range(len(warten) + 1):
        for sym in probe:
            info = yahoo.fetch_info(sym, retries=0)
            if info and not unvollstaendig({"sector": info.get("sector"), **_fundamentals(info)}):
                return True
        if runde < len(warten):
            log.warning("Yahoo liefert keine Kennzahlen (Probe mit %d Aktien), nächster Versuch in %d min", len(probe), warten[runde] // 60)
            time.sleep(warten[runde])
    log.warning("Yahoo liefert weiter keine Kennzahlen: Der Lauf nutzt die Werte früherer Läufe, soweit vorhanden")
    return False


def build_metrics(universe: list[dict], pause: float = 0.3, prices: pd.DataFrame | None = None, ordner=None) -> pd.DataFrame:
    symbols = {yahoo.yahoo_symbol(u["ticker"], u["market"]): u for u in universe}
    if prices is None:
        prices = fetch_all_prices(universe)
    heute = date.today()
    rows = []
    antwortet, leer, sperren = yahoo_antwortet(list(symbols)), 0, 0
    for i, (sym, u) in enumerate(reihenfolge(symbols, heute, ordner), 1):
        info = waehrung_bereinigt(split_bereinigt(yahoo.fetch_info(sym), heute)) if antwortet else {}
        leer = 0 if info else leer + 1
        if antwortet and leer >= LEER_IN_FOLGE:  # die Lücken holt danach retry_missing_info
            sperren, leer = sperren + 1, 0
            if sperren >= SPERREN_MAX:
                log.warning("Yahoo sperrt zum %d. Mal: Für die übrigen Aktien gelten die Werte früherer Läufe", sperren)
                antwortet = False
            else:
                antwortet = yahoo_antwortet(list(symbols))
        close = prices[sym] if sym in prices else pd.Series(dtype=float)
        rows.append({
            "ticker": u["ticker"], "name": u["name"], "market": u["market"],
            "sector": info.get("sector"), "industry": info.get("industry"),
            "currency": info.get("currency"), "market_cap": _market_cap(info),
            **_fundamentals(info), **_kgv(info), **price_metrics(close), "kurs": _letzter_kurs(close),
            **_termin(info, heute), "waehrungsfehler": info.get("waehrungsfehler") or "",
        })
        if i % 100 == 0:
            log.info("Kennzahlen %d/%d", i, len(symbols))
        if antwortet:
            time.sleep(pause)
    platz = {(u["ticker"], u["market"]): i for i, u in enumerate(symbols.values())}
    rows.sort(key=lambda r: platz[(r["ticker"], r["market"])])  # Ausgabe wie die Aktienliste
    if antwortet:
        retry_missing_info(rows, symbols, pause)
    return pd.DataFrame(rows)


def reihenfolge(symbols: dict[str, dict], heute: date, ordner=None) -> list[tuple[str, dict]]:
    """Die ältesten Kennzahlen zuerst. Sperrt Yahoo mitten im Lauf (24.12.2026: nach rund 750 Aktien), trifft es sonst jede Woche
    dieselben, bis deren Werte zu alt sind."""
    alt = fruehere_kennzahlen(heute, ordner)
    return sorted(symbols.items(), key=lambda x: alt.get((x[1]["ticker"], x[1]["market"]), ("", {}))[0])  # stabil: gleich alte bleiben in Listenfolge


# Stammen nur aus Yahoos Kennzahlen-Antwort. Fehlen sie alle samt Sektor, kam die Antwort leer oder nur halb
# (Fehler 401 „Invalid Crumb“: Börsenwert und KGV sind da, der Rest fehlt).
KERN = ("gross_margin", "roa", "roe", "debt_to_equity", "revenue_growth")
UEBERNAHME = [*(m for m, (saeule, _) in METRICS.items() if saeule in ("bewertung", "qualitaet")), *GROWTH_METRICS]
# Ebenfalls aus der Kennzahlen-Antwort: ohne Währung kein Euro-Kurs, ohne Börsenwert und KGV erfüllt keine Aktie die eigenen Kriterien.
# Börsenwert und KGV hängen am Kurs und werden mit der Kursänderung seit dem Abruf fortgeschrieben.
KURSWERTE = ("market_cap", "kgv_erwartet", "kgv_laufend", "kgv_letzte12")
REVISIONEN = ("rev_90t", "rev_breite")  # kommen aus derselben Schnittstelle
KURSSPANNE = (0.6, 1.6)  # größere Sprünge sind eher ein Aktiensplit als eine echte Bewegung: dann bleibt die Lücke
# So alt dürfen Kennzahlen höchstens sein (ab dem Tag ihres Abrufs). Vier Wochen: Sperrt Yahoo an drei Montagen nacheinander, bliebe die
# Seite mit 14 Tagen ganz ohne Kennzahlen und Top 10. Börsenwert und KGV folgen dem Kurs, der Rest ändert sich nur mit neuen Abschlüssen
ALT_TAGE = 28


def unvollstaendig(r) -> bool:
    sektor = r.get("sector")
    ohne_sektor = sektor is None or pd.isna(sektor) or sektor in ("", "Unbekannt")
    return ohne_sektor and all(pd.isna(r.get(k)) for k in KERN)


def fruehere_kennzahlen(heute: date, ordner=None) -> dict[tuple[str, str], tuple[str, dict]]:
    """{(Kürzel, Markt): (Abrufdatum, Werte)} aus den Verlaufsdateien der letzten ALT_TAGE Tage, neueste zuerst.
    Übernommene Werte stehen dort leer (siehe run), deshalb zählt immer das echte Abrufdatum."""
    out: dict = {}
    for datei in sorted((ordner or HISTORY_DIR).glob("ranking_*.csv"), reverse=True):
        try:
            tag = date.fromisoformat(datei.stem.removeprefix("ranking_"))
        except ValueError:
            continue
        if not 0 <= (heute - tag).days <= ALT_TAGE:
            continue
        for r in pd.read_csv(datei, dtype={"ticker": str, "market": str}, keep_default_na=True).to_dict("records"):
            k = (r["ticker"], r["market"])
            selbst_uebernommen = pd.notna(r.get("kennzahlen_vom"))  # verlängert die Frist nicht
            if k not in out and not selbst_uebernommen and not unvollstaendig(r):
                out[k] = (tag.isoformat(), {f: r.get(f) for f in ("sector", *UEBERNAHME, "waehrung", "kurs", *KURSWERTE, *REVISIONEN)})
    return out


def kurswerte_fortschreiben(neu: dict, alt: dict) -> dict:
    """Währung, Schätzungs-Revisionen, Börsenwert und KGV einer früheren Antwort; die beiden letzten auf den heutigen Kurs umgerechnet.
    Nur für heute fehlende Felder."""
    zahl = lambda v: float(v) if v is not None and pd.notna(v) else None
    out = {}
    cur = neu.get("currency") if isinstance(neu.get("currency"), str) else None
    if cur is None and isinstance(alt.get("waehrung"), str):
        out["currency"] = alt["waehrung"]
    kurs, vorher = zahl(neu.get("kurs")), zahl(alt.get("kurs"))
    faktor = kurs / vorher if kurs and vorher and (cur is None or cur == alt.get("waehrung")) else None
    out.update({f: zahl(alt.get(f)) for f in REVISIONEN if zahl(neu.get(f)) is None and zahl(alt.get(f)) is not None})
    if faktor and KURSSPANNE[0] < faktor < KURSSPANNE[1]:
        out.update({f: zahl(alt.get(f)) * faktor for f in KURSWERTE if zahl(neu.get(f)) is None and zahl(alt.get(f)) is not None})
    return out


def kennzahlen_ergaenzen(metrics: pd.DataFrame, heute: date, ordner=None,
                         branchen: dict | None = None) -> pd.DataFrame:
    """Spalte kennzahlen_vom: leer = von heute, Datum = übernommen, „fehlt“ = auch nichts Älteres vorhanden.
    Übernommen wird immer der ganze Satz eines Tages, damit nichts Neues und Altes vermischt wird."""
    out = metrics.copy()
    out["kennzahlen_vom"] = out["rev_vom"] = None
    alt = None
    ohne_rev = lambda r: all(r.get(f) is None or pd.isna(r.get(f)) for f in REVISIONEN)
    for i, r in zip(out.index, out.to_dict("records")):
        if not unvollstaendig(r):
            if ohne_rev(r):  # nur der Zusatzabruf fehlte: Ohne Schätzungstrend gälte der Hinweis als nicht erfüllt
                alt = fruehere_kennzahlen(heute, ordner) if alt is None else alt
                vom, werte = alt.get((r["ticker"], r["market"]), (None, {}))
                for f in (f for f in REVISIONEN if werte.get(f) is not None and pd.notna(werte.get(f))):
                    out.at[i, f], out.at[i, "rev_vom"] = werte[f], vom
            continue
        if alt is None:
            alt = fruehere_kennzahlen(heute, ordner)
        k = (r["ticker"], r["market"])
        if k not in alt:
            out.at[i, "kennzahlen_vom"] = "fehlt"
            continue
        out.at[i, "kennzahlen_vom"], werte = alt[k]
        for f, v in {**{f: werte.get(f) for f in ("sector", *UEBERNAHME)}, **kurswerte_fortschreiben(r, werte)}.items():
            out.at[i, f] = v
        if branchen and k in branchen:  # Banken und Versicherer werden anders verglichen
            out.at[i, "industry"] = branchen[k][1]
    alte = out["kennzahlen_vom"].notna() & (out["kennzahlen_vom"] != "fehlt")
    log.info("Kennzahlen: %d Aktien mit älteren Werten, %d ohne; Schätzungstrend bei %d von früher", alte.sum(),
             (out["kennzahlen_vom"] == "fehlt").sum(), out["rev_vom"].notna().sum())
    return out


def _letzter_kurs(close: pd.Series) -> float | None:
    """Letzter Schlusskurs in der Handelswährung (London: Pence), für das Messlabor und „Meine Aktien“."""
    c = close.dropna()
    return float(c.iloc[-1]) if len(c) else None


def waehrung_ergaenzen(metrics: pd.DataFrame, conn) -> pd.DataFrame:
    """Fehlt Yahoos Währungsangabe, gilt die des letzten Jahresabschluss-Abrufs. Londoner Aktien ohne jede Angabe gelten als Pence:
    So notieren dort fast alle, und Pfund anzunehmen machte den Kurs hundertmal zu hoch."""
    try:
        bekannt = {(r["ticker"], r["market"]): r["trade_ccy"] for r in conn.execute(
            "SELECT ticker, market, trade_ccy FROM bilanz_cache WHERE trade_ccy IS NOT NULL")}
    except Exception:  # Tabelle gibt es beim ersten Lauf noch nicht
        bekannt = {}
    out = metrics.copy()
    out["currency"] = [c if isinstance(c, str) and c else bekannt.get((t, m)) or ("GBp" if t.endswith(".L") else None)
                       for t, m, c in zip(out["ticker"], out["market"], out["currency"])]
    return out


def kurse_in_euro(ranked: pd.DataFrame, heute: date) -> pd.Series:
    """Letzter Kurs in Euro je Aktie (für „Meine Aktien“ auf der Seite). Ohne Wechselkurs bleibt die Lücke."""
    cur = pd.Series([sektoren.waehrung(t, m, c) for t, m, c in
                     zip(ranked["ticker"], ranked["market"], ranked["waehrung"])], index=ranked.index)
    teiler = ranked["waehrung"].map(lambda c: 100 if c in MINOR_UNITS else 1)  # London: Pence -> Pfund
    codes = sorted({c for c in cur if c != "EUR"})
    fx = {}
    try:
        kurse = yahoo.fetch_fx_history(codes, heute - timedelta(days=12)) if codes else pd.DataFrame()
        fx = {c: float(kurse[c].dropna().iloc[-1]) for c in kurse.columns if kurse[c].notna().any()}
    except Exception as e:
        log.error("Wechselkurse für die Kurse in Euro nicht verfügbar: %s", e)
    faktor = cur.map(lambda c: 1.0 if c == "EUR" else fx.get(c))
    return pd.to_numeric(ranked["kurs"], errors="coerce") / teiler / pd.to_numeric(faktor, errors="coerce")


def attach_zusatz(metrics: pd.DataFrame, universe: list[dict]) -> pd.DataFrame:
    """Kennzahlen des Vergleichs-Scores. Jede Quelle für sich: ein Fehler lässt nur ihre Spalten leer."""
    for name, fn in (("Abschluss-Kennzahlen", zusatzkennzahlen.abschluss_kennzahlen),
                     ("Schätzungs-Revisionen", zusatzkennzahlen.revisionen)):
        if fn is zusatzkennzahlen.revisionen and len(metrics) and all(unvollstaendig(r) for r in metrics.to_dict("records")):
            log.warning("%s übersprungen: Yahoo antwortet nicht (dieselbe Schnittstelle wie die Kennzahlen)", name)
            metrics = metrics.assign(rev_90t=np.nan, rev_breite=np.nan)
            continue
        try:
            metrics = metrics.merge(fn(universe), on=["ticker", "market"], how="left")
        except Exception as e:
            log.error("%s fehlgeschlagen: %s", name, e)
    return metrics


def fetch_all_prices(universe: list[dict]) -> pd.DataFrame:
    symbols = [yahoo.yahoo_symbol(u["ticker"], u["market"]) for u in universe]
    prices = yahoo.fetch_prices(symbols, period="3y")  # 3 Jahre für den maximalen Rückgang
    log.info("Kurse für %d von %d Aktien", prices.shape[1], len(symbols))
    return prices


GENUG_KURSE = 0.6  # Anteil der Aktien mit einem Kurs der letzten zehn Tage; darunter gilt der Abruf als gesperrt


def kurse_mit_geduld(universe: list[dict], heute: date, warten: tuple[int, ...] = WARTEN_BEI_SPERRE) -> pd.DataFrame | None:
    """Kurse aller Aktien. Fehlen zu viele, wird gewartet und neu gefragt. None = weiter keine Kurse: Dann bricht der Lauf ab,
    denn eine Rangliste ohne Kurse würde die gute vom letzten Lauf ersetzen."""
    for runde in range(len(warten) + 1):
        p = fetch_all_prices(universe)
        grenze = heute - timedelta(days=10)
        neu = p[[t.date() >= grenze for t in p.index]] if len(p) else p
        da = int(neu.notna().any().sum()) if len(neu) else 0
        if da >= GENUG_KURSE * len(universe):
            return p
        log.warning("Nur für %d von %d Aktien gibt es aktuelle Kurse", da, len(universe))
        if runde < len(warten):
            log.warning("Nächster Versuch in %d min", warten[runde] // 60)
            time.sleep(warten[runde])
    return None


def _market_cap(info: dict) -> float | None:
    """Börsenwert in der Handelswährung, Haupteinheit (bei London-Werten in Pfund, geprüft an SHEL.L, Dez. 2026)."""
    v = info.get("marketCap")
    return float(v) if isinstance(v, (int, float)) and v > 0 else None


def _termin(info: dict, heute: date) -> dict:
    tag, geschaetzt = meine.naechster_termin(info, heute)
    return {"termin": tag, "termin_ca": geschaetzt}


def kgv_in_einer_waehrung(kgv: float, kurs: float | None, erwartet: float | None) -> float | None:
    """Yahoo teilt beim laufenden Jahr den Kurs in Handelswährung durch den Gewinn in Berichtswährung (Hexagon: Kronen durch Euro,
    338 statt 30). kurs: Wert einer Einheit Handelswährung in Berichtswährung. Bei wenigen Firmen stimmt die Zahl schon; liegen die
    Währungen weit auseinander, zeigt das der Abstand zum KGV auf das nächste Jahr, das Yahoo richtig rechnet."""
    if not kurs:
        return None
    neu = kgv * kurs
    if not 0.5 < kurs < 2 and erwartet and erwartet > 0 and kgv > 0:
        return min((kgv, neu), key=lambda v: abs(math.log(v / erwartet)))
    return neu


def split_bereinigt(info: dict, heute: date) -> dict:
    """Nach einem Aktiensplit steht der erwartete Gewinn je Aktie bei Yahoo manchmal noch auf dem alten Stand (Keyence nach 5:1:
    KGV 8 statt 41). Korrigiert wird nur, wenn er sich vom Gewinn des laufenden Jahres (sonst der letzten zwölf Monate)
    ungefähr um den Split-Faktor unterscheidet."""
    try:
        a, b = (float(x) for x in str(info.get("lastSplitFactor")).split(":"))
        faktor, tag = a / b, datetime.fromtimestamp(info["lastSplitDate"], timezone.utc).date()
        verhaeltnis = float(info["forwardEps"]) / float(info.get("epsCurrentYear") or info["trailingEps"])
        if (heute - tag).days > 400 or abs(math.log(faktor)) < 0.6 or abs(math.log(verhaeltnis / faktor)) > 0.35:
            return info
        return {**info, "forwardEps": info["forwardEps"] / faktor, "forwardPE": info["forwardPE"] * faktor}
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return info


def waehrung_bereinigt(info: dict) -> dict:
    """Bei wenigen Firmen steht der erwartete Gewinn oder der Buchwert je Aktie bei Yahoo in der Währung des Abschlusses statt in
    der des Kurses (TBC Bank: Lari statt Pfund, KGV 2,3 statt rund 8,5; Octave: Dollar statt Kronen, 163 statt rund 15).

    Geprüft wird nur, wenn beide Währungen mindestens um den Faktor 3 auseinanderliegen: Dann ist der Fehler am Abstand zu den
    letzten zwölf Monaten erkennbar. Passt die umgerechnete Zahl dazu, wird sie genommen; wird sie nur weniger falsch, bleibt eine
    Lücke. Der Buchwert muss zu Gewinn je Aktie und Eigenkapitalrendite passen (Buchwert = Gewinn / Rendite), sonst Lücke."""
    fin, trade = currencies(info)
    if not fin or not trade or MINOR_UNITS.get(fin, fin) == trade:
        return info

    def zahl(key):
        v = info.get(key)
        return float(v) if isinstance(v, (int, float)) and math.isfinite(v) and v > 0 else None
    faktor = yahoo.fx_rate(trade, MINOR_UNITS.get(fin, fin))  # Wert einer Einheit Handelswährung in Berichtswährung
    if not faktor or abs(math.log(faktor)) < math.log(3):
        return info
    neu, notizen = dict(info), []
    erwartet, zwoelf = zahl("forwardPE"), zahl("trailingPE")
    if erwartet and zwoelf:
        vorher, nachher = abs(math.log(erwartet / zwoelf)), abs(math.log(erwartet * faktor / zwoelf))
        if nachher < 0.4 and vorher > 0.8:
            neu["forwardPE"] = erwartet * faktor
            if zahl("forwardEps"):
                neu["forwardEps"] = info["forwardEps"] / faktor
            notizen.append(f"erwartetes KGV {erwartet:.1f} in {fin} statt {trade}, umgerechnet")
        elif vorher > nachher + 0.8:
            neu["forwardPE"] = neu["forwardEps"] = None
            notizen.append(f"erwartetes KGV {erwartet:.1f} vermutlich in {fin} statt {trade}")
    buch, gewinn, rendite = zahl("bookValue"), zahl("trailingEps"), zahl("returnOnEquity")
    if buch and gewinn and rendite:
        soll = gewinn / rendite
        if abs(math.log(buch / soll)) > 0.8 and abs(math.log(buch / faktor / soll)) < 0.4:
            neu["bookValue"] = None
            notizen.append(f"Buchwert je Aktie vermutlich in {fin} statt {trade}")
    if notizen:
        neu["waehrungsfehler"] = "; ".join(notizen).replace(".", ",")
        log.info("Währung bereinigt: %s", neu["waehrungsfehler"])
    return neu


def _kgv(info: dict) -> dict:
    """Kurs-Gewinn-Verhältnisse für den Kriterien-Check: auf das nächste, das laufende Geschäftsjahr und die
    letzten zwölf Monate. Nur Anzeige und Prüfung, sie gehen nicht in den Score."""
    def zahl(key):
        v = info.get(key)
        return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else None
    laufend = zahl("priceEpsCurrentYear")
    if laufend is not None and info.get("currency") in MINOR_UNITS:
        laufend /= 100  # hier teilt Yahoo den Kurs in Pence durch den Gewinn in Pfund (Rolls-Royce: 3.316 statt 33)
    erwartet, (bericht, handel) = zahl("forwardPE"), currencies(info)
    if laufend is not None and MINOR_UNITS.get(bericht, bericht) != handel:
        laufend = kgv_in_einer_waehrung(laufend, yahoo.fx_rate(handel, bericht), erwartet)
    return {"kgv_erwartet": erwartet, "kgv_laufend": laufend, "kgv_letzte12": zahl("trailingPE")}


def _fundamentals(info: dict) -> dict:
    """Kennzahlen mit Umrechnung der Abschlusswährung in die Handelswährung (z. B. Shell: Dollar in Pfund)."""
    fin, trade = currencies(info)
    fx = yahoo.fx_rate(fin, trade) if fin and trade and fin != trade else 1.0
    return fundamental_metrics(info, fx)


def attach_rd(metrics: pd.DataFrame, pause: float = 0.3, max_new: int = 700) -> pd.DataFrame:
    """F&E-Quote aus dem Zwischenspeicher. Fehlende oder alte Werte werden nachgeladen
    (beim ersten Mal alle, danach nur, was älter als 90 Tage ist)."""
    with db.connect() as conn:
        cache = db.rd_cache(conn)
        todo = [(r.ticker, r.market) for r in metrics.itertuples() if (r.ticker, r.market) not in cache][:max_new]
        if todo:
            log.info("F&E-Quote für %d Aktien nachladen", len(todo))
        for i, (t, m) in enumerate(todo, 1):
            value = yahoo.fetch_rd_intensity(yahoo.yahoo_symbol(t, m))
            if value is not None:
                db.save_rd(conn, t, m, value)
                cache[(t, m)] = value
            if i % 100 == 0:
                conn.commit()
                log.info("F&E %d/%d", i, len(todo))
            time.sleep(pause)
    out = metrics.copy()
    out["rd_intensity"] = pd.to_numeric(
        pd.Series([cache.get((t, m)) for t, m in zip(out["ticker"], out["market"])], index=out.index), errors="coerce")
    return out


def retry_missing_info(rows: list[dict], symbols: dict, pause: float = 0.3, wait: float = 30.0) -> None:
    """Yahoo antwortet zeitweise mit Fehler 401 (abgelaufenes Sitzungs-Cookie) oder bremst. Werte ohne Sektor
    und ohne Kennzahlen werden nach einer Pause erneut abgefragt, bei Bedarf noch einmal nach einer längeren."""
    by_ticker = {(u["ticker"], u["market"]): sym for sym, u in symbols.items()}
    for runde, warten in enumerate((wait, 6 * wait), 2):
        failed = [i for i, r in enumerate(rows) if unvollstaendig(r)]
        if not failed:
            return
        log.info("%d Aktien ohne Kennzahlen, %d. Versuch in %.0f s", len(failed), runde, warten)
        time.sleep(warten)
        recovered = leer = 0
        for i in failed:
            if leer >= LEER_IN_FOLGE:  # Sperre: nicht stundenlang weiter fragen
                log.warning("Nachladen abgebrochen: %d leere Antworten in Folge", leer)
                return
            r = rows[i]
            info = waehrung_bereinigt(split_bereinigt(yahoo.fetch_info(by_ticker[(r["ticker"], r["market"])]), date.today()))
            leer = 0 if info else leer + 1
            neu = _fundamentals(info) if info else {}
            # eine wieder nur halbe Antwort ersetzt nichts, außer es gab noch gar nichts
            if info and (not unvollstaendig({"sector": info.get("sector"), **neu}) or not r.get("market_cap")):
                r["sector"] = info.get("sector")
                r["industry"] = info.get("industry")
                r["currency"] = info.get("currency")
                r["market_cap"] = _market_cap(info)
                r.update(neu)
                r.update(_kgv(info))
                r.update(_termin(info, date.today()))
                r["waehrungsfehler"] = info.get("waehrungsfehler") or ""
                recovered += 1
            time.sleep(pause)
        log.info("%d. Versuch: %d von %d nachgeladen", runde, recovered, len(failed))


def run(today: date | None = None) -> int:
    today = today or date.today()
    universe = load_universe()
    if not universe:
        log.error("Universum leer. Zuerst 'python -m aktien_radar.universe' ausführen")
        return 1
    prices = kurse_mit_geduld(universe, today)
    if prices is None:
        log.error("Yahoo liefert keine Kurse: Lauf abgebrochen, die Rangliste vom letzten Mal bleibt stehen. Später erneut starten")
        return 1
    metrics = attach_rd(build_metrics(universe, prices=prices))
    metrics = attach_zusatz(metrics, universe)
    with db.connect() as conn:
        branchen = meine.branchen(conn)
    metrics = kennzahlen_ergaenzen(metrics, today, branchen=branchen)
    with db.connect() as conn:
        metrics = waehrung_ergaenzen(metrics, conn)
    metrics = datencheck.pruefen(metrics)  # unplausible Yahoo-Werte werden zu Lücken, bevor gerechnet wird
    log.info("Datenprüfung: %d Aktien mit gestrichenen Werten", int((metrics["datenfehler"] != "").sum()))
    ranked = score(metrics).merge(chance_score(metrics), on=["ticker", "market"], how="left")
    ranked = ranked.merge(metrics[["ticker", "market", "kurs", "currency", "market_cap",
                                   "kgv_erwartet", "kgv_laufend", "kgv_letzte12"]].rename(
        columns={"currency": "waehrung"}), on=["ticker", "market"], how="left")
    ranked = ranked.merge(metrics[["ticker", "market", "kennzahlen_vom"]], on=["ticker", "market"], how="left")
    ranked["score_version"] = SCORE_VERSION
    ranked["kurs_eur"] = kurse_in_euro(ranked, today)
    # Langfrist-Kennzahlen erst NACH dem Score anhängen: reine Anzeige, kein Einfluss auf den Rang
    try:
        ranked = ranked.merge(langfrist.berechnen(universe, prices), on=["ticker", "market"], how="left")
    except Exception as e:
        log.error("Langfrist-Kennzahlen fehlgeschlagen: %s", e)
    missing = (ranked["daten_luecken"] >= 5).sum()
    log.info("%d Aktien bewertet, %d mit großen Datenlücken", len(ranked), missing)
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    verlauf = ranked.copy()  # übernommene Werte nicht als heutige ablegen
    verlauf.loc[verlauf["kennzahlen_vom"].notna(), [c for c in UEBERNAHME if c in verlauf]] = float("nan")
    alt_rev = {(t, m) for t, m, v in zip(metrics["ticker"], metrics["market"], metrics["rev_vom"]) if pd.notna(v)}
    verlauf.loc[[k in alt_rev for k in zip(verlauf["ticker"], verlauf["market"])], [c for c in REVISIONEN if c in verlauf]] = float("nan")
    verlauf.to_csv(HISTORY_DIR / f"ranking_{today.isoformat()}.csv", index=False)
    with db.connect() as conn:
        db.save_ranking(conn, today.isoformat(), ranked)
    try:  # Freitagswerte und Zahlentermine für „Meine Aktien“; kein Teil des Rankings
        with db.connect() as conn:
            meine.speichern(conn, metrics, prices, today)
    except Exception as e:
        log.error("Kurs-Signale fehlgeschlagen: %s", e)
    try:  # Sektor-Performance ist Kontext, kein Teil des Rankings: ein Fehler stoppt den Lauf nicht
        sektoren.run(prices, metrics, today)
    except Exception as e:
        log.error("Sektor-Performance fehlgeschlagen: %s", e)
    return 0


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
