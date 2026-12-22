"""Tägliches Faktor-Ranking für das ganze Universum. Aufruf: python -m aktien_radar.rank"""

from __future__ import annotations

import logging
import math
import sys
import time
from datetime import date, timedelta

import pandas as pd

from . import datencheck, db, langfrist, meine, sektoren, zusatzkennzahlen
from .collect import setup_logging
from .config import DATA_DIR
from .factors import MINOR_UNITS, SCORE_VERSION, chance_score, currencies, fundamental_metrics, price_metrics, score
from .sources import yahoo
from .universe import load_universe

log = logging.getLogger("aktien_radar")
HISTORY_DIR = DATA_DIR / "history"


def build_metrics(universe: list[dict], pause: float = 0.3, prices: pd.DataFrame | None = None) -> pd.DataFrame:
    symbols = {yahoo.yahoo_symbol(u["ticker"], u["market"]): u for u in universe}
    if prices is None:
        prices = fetch_all_prices(universe)
    heute = date.today()
    rows = []
    for i, (sym, u) in enumerate(symbols.items(), 1):
        info = yahoo.fetch_info(sym)
        close = prices[sym] if sym in prices else pd.Series(dtype=float)
        rows.append({
            "ticker": u["ticker"], "name": u["name"], "market": u["market"],
            "sector": info.get("sector"), "industry": info.get("industry"),
            "currency": info.get("currency"), "market_cap": _market_cap(info),
            **_fundamentals(info), **_kgv(info), **price_metrics(close), "kurs": _letzter_kurs(close),
            **_termin(info, heute),
        })
        if i % 100 == 0:
            log.info("Kennzahlen %d/%d", i, len(symbols))
        time.sleep(pause)
    retry_missing_info(rows, symbols, pause)
    return pd.DataFrame(rows)


def _letzter_kurs(close: pd.Series) -> float | None:
    """Letzter Schlusskurs in der Handelswährung (London: Pence), für das Messlabor und „Meine Aktien“."""
    c = close.dropna()
    return float(c.iloc[-1]) if len(c) else None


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


def _market_cap(info: dict) -> float | None:
    """Börsenwert in der Handelswährung, Haupteinheit (bei London-Werten in Pfund, geprüft an SHEL.L, Dez. 2026)."""
    v = info.get("marketCap")
    return float(v) if isinstance(v, (int, float)) and v > 0 else None


def _termin(info: dict, heute: date) -> dict:
    tag, geschaetzt = meine.naechster_termin(info, heute)
    return {"termin": tag, "termin_ca": geschaetzt}


def _kgv(info: dict) -> dict:
    """Kurs-Gewinn-Verhältnisse für den Kriterien-Check: auf das nächste, das laufende Geschäftsjahr und die
    letzten zwölf Monate. Nur Anzeige und Prüfung, sie gehen nicht in den Score."""
    def zahl(key):
        v = info.get(key)
        return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else None
    laufend = zahl("priceEpsCurrentYear")
    if laufend is not None and info.get("currency") in MINOR_UNITS:
        laufend /= 100  # hier teilt Yahoo den Kurs in Pence durch den Gewinn in Pfund (Rolls-Royce: 3.316 statt 33)
    return {"kgv_erwartet": zahl("forwardPE"), "kgv_laufend": laufend, "kgv_letzte12": zahl("trailingPE")}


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
        failed = [i for i, r in enumerate(rows) if not r.get("sector") and all(
            pd.isna(r.get(k)) for k in fundamental_metrics({}))]
        if not failed:
            return
        log.info("%d Aktien ohne Kennzahlen, %d. Versuch in %.0f s", len(failed), runde, warten)
        time.sleep(warten)
        recovered = 0
        for i in failed:
            r = rows[i]
            info = yahoo.fetch_info(by_ticker[(r["ticker"], r["market"])])
            if info:
                r["sector"] = info.get("sector")
                r["industry"] = info.get("industry")
                r["currency"] = info.get("currency")
                r["market_cap"] = _market_cap(info)
                r.update(_fundamentals(info))
                r.update(_kgv(info))
                r.update(_termin(info, date.today()))
                recovered += 1
            time.sleep(pause)
        log.info("%d. Versuch: %d von %d nachgeladen", runde, recovered, len(failed))


def run(today: date | None = None) -> int:
    today = today or date.today()
    universe = load_universe()
    if not universe:
        log.error("Universum leer. Zuerst 'python -m aktien_radar.universe' ausführen")
        return 1
    prices = fetch_all_prices(universe)
    metrics = attach_rd(build_metrics(universe, prices=prices))
    metrics = attach_zusatz(metrics, universe)
    metrics = datencheck.pruefen(metrics)  # unplausible Yahoo-Werte werden zu Lücken, bevor gerechnet wird
    log.info("Datenprüfung: %d Aktien mit gestrichenen Werten", int((metrics["datenfehler"] != "").sum()))
    ranked = score(metrics).merge(chance_score(metrics), on=["ticker", "market"], how="left")
    ranked = ranked.merge(metrics[["ticker", "market", "kurs", "currency", "market_cap",
                                   "kgv_erwartet", "kgv_laufend", "kgv_letzte12"]].rename(
        columns={"currency": "waehrung"}), on=["ticker", "market"], how="left")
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
    ranked.to_csv(HISTORY_DIR / f"ranking_{today.isoformat()}.csv", index=False)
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
