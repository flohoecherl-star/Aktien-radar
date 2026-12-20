"""Tägliches Faktor-Ranking für das ganze Universum. Aufruf: python -m aktien_radar.rank"""

from __future__ import annotations

import logging
import sys
import time
from datetime import date

import pandas as pd

from . import db, langfrist, sektoren
from .collect import setup_logging
from .config import DATA_DIR
from .factors import chance_score, currencies, fundamental_metrics, price_metrics, score
from .sources import yahoo
from .universe import load_universe

log = logging.getLogger("aktien_radar")
HISTORY_DIR = DATA_DIR / "history"


def build_metrics(universe: list[dict], pause: float = 0.3, prices: pd.DataFrame | None = None) -> pd.DataFrame:
    symbols = {yahoo.yahoo_symbol(u["ticker"], u["market"]): u for u in universe}
    if prices is None:
        prices = fetch_all_prices(universe)
    rows = []
    for i, (sym, u) in enumerate(symbols.items(), 1):
        info = yahoo.fetch_info(sym)
        close = prices[sym] if sym in prices else pd.Series(dtype=float)
        rows.append({
            "ticker": u["ticker"], "name": u["name"], "market": u["market"],
            "sector": info.get("sector"), "industry": info.get("industry"),
            "currency": info.get("currency"), "market_cap": _market_cap(info),
            **_fundamentals(info), **price_metrics(close),
        })
        if i % 100 == 0:
            log.info("Kennzahlen %d/%d", i, len(symbols))
        time.sleep(pause)
    retry_missing_info(rows, symbols, pause)
    return pd.DataFrame(rows)


def fetch_all_prices(universe: list[dict]) -> pd.DataFrame:
    symbols = [yahoo.yahoo_symbol(u["ticker"], u["market"]) for u in universe]
    prices = yahoo.fetch_prices(symbols, period="3y")  # 3 Jahre für den maximalen Rückgang
    log.info("Kurse für %d von %d Aktien", prices.shape[1], len(symbols))
    return prices


def _market_cap(info: dict) -> float | None:
    """Börsenwert in der Handelswährung, Haupteinheit (bei London-Werten in Pfund, geprüft an SHEL.L, Dez. 2026)."""
    v = info.get("marketCap")
    return float(v) if isinstance(v, (int, float)) and v > 0 else None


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
    """Yahoo antwortet zeitweise mit Fehler 401 (abgelaufenes Sitzungs-Cookie). Werte ohne Sektor
    und ohne Kennzahlen werden nach einer Pause ein zweites Mal abgefragt."""
    failed = [i for i, r in enumerate(rows) if not r.get("sector") and all(
        pd.isna(r.get(k)) for k in fundamental_metrics({}))]
    if not failed:
        return
    log.info("%d Aktien ohne Kennzahlen, zweiter Versuch in %.0f s", len(failed), wait)
    time.sleep(wait)
    by_ticker = {(u["ticker"], u["market"]): sym for sym, u in symbols.items()}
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
            recovered += 1
        time.sleep(pause)
    log.info("Zweiter Versuch: %d von %d nachgeladen", recovered, len(failed))


def run(today: date | None = None) -> int:
    today = today or date.today()
    universe = load_universe()
    if not universe:
        log.error("Universum leer. Zuerst 'python -m aktien_radar.universe' ausführen")
        return 1
    prices = fetch_all_prices(universe)
    metrics = attach_rd(build_metrics(universe, prices=prices))
    ranked = score(metrics).merge(chance_score(metrics), on=["ticker", "market"], how="left")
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
    try:  # Sektor-Performance ist Kontext, kein Teil des Rankings: ein Fehler stoppt den Lauf nicht
        sektoren.run(prices, metrics, today)
    except Exception as e:
        log.error("Sektor-Performance fehlgeschlagen: %s", e)
    return 0


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
