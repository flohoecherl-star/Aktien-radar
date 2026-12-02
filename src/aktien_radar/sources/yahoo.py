"""Kurse und Kennzahlen von Yahoo Finance über yfinance (inoffiziell, nur Übergangslösung bis EODHD)."""

from __future__ import annotations

import logging
import re
import time

import pandas as pd

log = logging.getLogger(__name__)


def yahoo_symbol(ticker: str, market: str) -> str:
    return f"{ticker}.DE" if market == "DE" else ticker.replace(".", "-")


def fetch_prices(symbols: list[str], period: str = "14mo") -> pd.DataFrame:
    """Tägliche Schlusskurse, eine Spalte pro Symbol."""
    import yfinance as yf

    frames = []
    for i in range(0, len(symbols), 100):  # in Blöcken, damit ein Fehler nicht alles stoppt
        chunk = symbols[i : i + 100]
        try:
            data = yf.download(chunk, period=period, interval="1d", auto_adjust=True, progress=False, threads=True)
            close = data["Close"] if isinstance(data.columns, pd.MultiIndex) else data[["Close"]].rename(columns={"Close": chunk[0]})
            frames.append(close)
        except Exception as e:
            log.error("Kursabruf Block %d fehlgeschlagen: %s", i // 100, e)
    return pd.concat(frames, axis=1) if frames else pd.DataFrame()


def fetch_ohlc(symbols: list[str], period: str = "2y") -> dict[str, pd.DataFrame]:
    """Tageskerzen (Open/High/Low/Close/Volume) je Symbol, für die Charttechnik."""
    import yfinance as yf

    out: dict[str, pd.DataFrame] = {}
    for i in range(0, len(symbols), 50):
        chunk = symbols[i : i + 50]
        try:
            data = yf.download(chunk, period=period, interval="1d", auto_adjust=True, progress=False,
                               threads=True, group_by="ticker")
        except Exception as e:
            log.error("Kerzenabruf Block %d fehlgeschlagen: %s", i // 50, e)
            continue
        for sym in chunk:
            try:
                df = data[sym] if isinstance(data.columns, pd.MultiIndex) else data
                df = df.dropna(subset=["Close"])
                if not df.empty:
                    out[sym] = df
            except KeyError:
                log.warning("Keine Kerzen für %s", sym)
    return out


def fetch_info(symbol: str, retries: int = 2) -> dict:
    import yfinance as yf

    for attempt in range(retries + 1):
        try:
            return yf.Ticker(symbol).info or {}
        except Exception as e:
            if attempt == retries:
                log.warning("Kennzahlen %s nicht verfügbar: %s", symbol, e)
                return {}
            time.sleep(2 * (attempt + 1))
    return {}


def fetch_rd_intensity(symbol: str) -> float | None:
    """F&E-Ausgaben / Umsatz aus dem letzten Geschäftsjahr. None, wenn Yahoo keine Zeile liefert.
    0.0, wenn die Firma keine F&E ausweist (z. B. Banken), damit sie nicht täglich neu gefragt wird."""
    import yfinance as yf

    try:
        stmt = yf.Ticker(symbol).income_stmt
    except Exception as e:
        log.warning("Jahresabschluss %s nicht verfügbar: %s", symbol, e)
        return None
    if stmt is None or stmt.empty or "Total Revenue" not in stmt.index:
        return None
    revenue = stmt.loc["Total Revenue"].dropna()
    if revenue.empty or revenue.iloc[0] <= 0:
        return None
    if "Research And Development" not in stmt.index:
        return 0.0
    rd = stmt.loc["Research And Development"].dropna()
    return float(rd.iloc[0] / revenue.iloc[0]) if not rd.empty else 0.0


STATEMENT_ROWS = {
    "umsatz": ["Total Revenue"],
    "ebit": ["EBIT", "Operating Income"],
    "gewinn": ["Net Income", "Net Income Common Stockholders"],
    "eps": ["Diluted EPS", "Basic EPS"],
}
BALANCE_ROWS = {
    "aktiva": ["Total Assets"],
    "passiva": ["Total Liabilities Net Minority Interest", "Total Liabilities"],
}


def _rows(df, mapping) -> dict[str, list[float]]:
    """Jahreswerte je Kennzahl, älteste zuerst. Leere Liste, wenn die Zeile fehlt."""
    out = {}
    for key, names in mapping.items():
        out[key] = []
        if df is None or df.empty:
            continue
        for name in names:
            if name in df.index:
                s = df.loc[name].dropna().sort_index()
                out[key] = [float(v) for v in s.values]
                break
    return out


def fetch_statements(symbol: str) -> dict | None:
    """Jahresabschlüsse (bis 4 Jahre) für das catCapital-ähnliche Profil:
    Umsatz, EBIT, Nettogewinn, EPS sowie Aktiva und Verbindlichkeiten. None bei Fehler."""
    import yfinance as yf

    try:
        t = yf.Ticker(symbol)
        data = _rows(t.income_stmt, STATEMENT_ROWS)
        data.update(_rows(t.balance_sheet, BALANCE_ROWS))
    except Exception as e:
        log.warning("Jahresabschlüsse %s nicht verfügbar: %s", symbol, e)
        return None
    return data if any(data.values()) else None


def search_xetra_symbol(name: str) -> str | None:
    """Sucht das Xetra-Kürzel (ohne .DE) zu einem Firmennamen. None, wenn nichts Eindeutiges gefunden wird."""
    import yfinance as yf

    query = re.sub(r"\b(AG|SE|KGaA|GmbH|& Co\.?|N\.V\.|S\.A\.)\b", "", name).strip(" ,")
    try:
        quotes = yf.Search(query, max_results=8).quotes
    except Exception as e:
        log.warning("Yahoo-Suche für %s fehlgeschlagen: %s", name, e)
        return None
    for q in quotes:
        sym = q.get("symbol", "")
        if sym.endswith(".DE") and q.get("quoteType") == "EQUITY":
            return sym[:-3]
    return None
