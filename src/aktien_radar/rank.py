"""Tägliches Faktor-Ranking für das ganze Universum. Aufruf: python -m aktien_radar.rank"""

from __future__ import annotations

import logging
import sys
import time
from datetime import date

import pandas as pd

from . import db
from .collect import setup_logging
from .config import DATA_DIR
from .catcapital import cc_score, info_multiples, price_metrics_cc, statement_metrics
from .factors import chance_score, fundamental_metrics, price_metrics, score
from .sources import yahoo
from .universe import load_universe

log = logging.getLogger("aktien_radar")
HISTORY_DIR = DATA_DIR / "history"


def build_metrics(universe: list[dict], pause: float = 0.3) -> pd.DataFrame:
    symbols = {yahoo.yahoo_symbol(u["ticker"], u["market"]): u for u in universe}
    prices = yahoo.fetch_prices(list(symbols), period="3y")  # 3 Jahre für den maximalen Rückgang
    log.info("Kurse für %d von %d Aktien", prices.shape[1], len(symbols))
    rows = []
    for i, (sym, u) in enumerate(symbols.items(), 1):
        info = yahoo.fetch_info(sym)
        close = prices[sym] if sym in prices else pd.Series(dtype=float)
        rows.append({
            "ticker": u["ticker"], "name": u["name"], "market": u["market"],
            "sector": info.get("sector"), "industry": info.get("industry"),
            **fundamental_metrics(info), **price_metrics(close), **info_multiples(info), **price_metrics_cc(close),
        })
        if i % 100 == 0:
            log.info("Kennzahlen %d/%d", i, len(symbols))
        time.sleep(pause)
    retry_missing_info(rows, symbols, pause)
    return pd.DataFrame(rows)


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


def attach_statements(metrics: pd.DataFrame, pause: float = 0.3, max_new: int = 700) -> pd.DataFrame:
    """Jahresabschlüsse für das catCapital-ähnliche Profil, 90 Tage zwischengespeichert."""
    with db.connect() as conn:
        cache = db.fund_cache(conn)
        todo = [(r.ticker, r.market) for r in metrics.itertuples() if (r.ticker, r.market) not in cache][:max_new]
        if todo:
            log.info("Jahresabschlüsse für %d Aktien nachladen", len(todo))
        for i, (t, m) in enumerate(todo, 1):
            data = yahoo.fetch_statements(yahoo.yahoo_symbol(t, m))
            if data is not None:
                db.save_fund(conn, t, m, data)
                cache[(t, m)] = data
            if i % 100 == 0:
                conn.commit()
                log.info("Jahresabschlüsse %d/%d", i, len(todo))
            time.sleep(pause)
    extra = pd.DataFrame([statement_metrics(cache.get((t, m))) for t, m in zip(metrics["ticker"], metrics["market"])],
                         index=metrics.index)
    return pd.concat([metrics, extra], axis=1)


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
            r.update(fundamental_metrics(info))
            r.update(info_multiples(info))
            recovered += 1
        time.sleep(pause)
    log.info("Zweiter Versuch: %d von %d nachgeladen", recovered, len(failed))


def run(today: date | None = None) -> int:
    today = today or date.today()
    universe = load_universe()
    if not universe:
        log.error("Universum leer. Zuerst 'python -m aktien_radar.universe' ausführen")
        return 1
    metrics = attach_statements(attach_rd(build_metrics(universe)))
    ranked = (score(metrics).merge(chance_score(metrics), on=["ticker", "market"], how="left")
              .merge(cc_score(metrics), on=["ticker", "market"], how="left"))
    missing = (ranked["daten_luecken"] >= 5).sum()
    log.info("%d Aktien bewertet, %d mit großen Datenlücken", len(ranked), missing)
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    ranked.to_csv(HISTORY_DIR / f"ranking_{today.isoformat()}.csv", index=False)
    with db.connect() as conn:
        db.save_ranking(conn, today.isoformat(), ranked)
    return 0


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
