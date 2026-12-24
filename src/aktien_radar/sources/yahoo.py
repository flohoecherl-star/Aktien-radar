"""Kurse und Kennzahlen von Yahoo Finance über yfinance (inoffiziell, nur Übergangslösung bis EODHD)."""

from __future__ import annotations

import functools
import logging
import re
import time

import pandas as pd

from ..config import FULL_SYMBOL_MARKETS

log = logging.getLogger(__name__)


def yahoo_symbol(ticker: str, market: str) -> str:
    if market in FULL_SYMBOL_MARKETS:  # im Universum steht schon das vollständige Symbol, z. B. NESN.SW, 0005.HK
        return ticker
    return f"{ticker}.DE" if market == "DE" else ticker.replace(".", "-")


@functools.lru_cache(maxsize=64)
def fx_rate(frm: str | None, to: str | None) -> float | None:
    """Wechselkurs: 1 Einheit frm in to (letzter Schlusskurs von Yahoo, z. B. USDGBP=X). None bei Fehler."""
    if not frm or not to:
        return None
    if frm == to:
        return 1.0
    import yfinance as yf

    def quote(pair: str) -> float | None:
        try:
            close = yf.download(f"{pair}=X", period="10d", interval="1d", progress=False)["Close"].dropna()
            value = float(close.iloc[-1].iloc[0] if isinstance(close, pd.DataFrame) else close.iloc[-1])
            return value if value > 0 else None
        except Exception:
            return None

    value = quote(f"{frm}{to}")
    if value is None and "USD" not in (frm, to):  # seltene Paare (z. B. GEL/GBP) über den Dollar
        a, b = quote(f"{frm}USD"), quote(f"USD{to}")
        value = a * b if a and b else None
    if value is None:
        log.warning("Wechselkurs %s/%s nicht verfügbar", frm, to)
    return value


def fetch_fx_history(codes: list[str], start, retries: int = 2, pause: float = 5.0) -> pd.DataFrame:
    """Tägliche Wechselkurse: Einheiten der Währung pro 1 Euro (Yahoo EURUSD=X usw.), eine Spalte je Währung.
    Fehlende Paare (Yahoo drosselt zeitweise mit Fehler 429) werden nach einer Pause einzeln nachgeladen."""
    import yfinance as yf

    def load(cs: list[str]) -> pd.DataFrame:
        pairs = {f"EUR{c}=X": c for c in cs}
        try:
            data = yf.download(list(pairs), start=str(start), interval="1d", progress=False, auto_adjust=False)
            close = data["Close"] if isinstance(data.columns, pd.MultiIndex) else data[["Close"]].rename(
                columns={"Close": next(iter(pairs))})
        except Exception as e:
            log.error("Wechselkurse %s nicht verfügbar: %s", ", ".join(cs), e)
            return pd.DataFrame()
        close = close.rename(columns=pairs)
        return close[[c for c in close.columns if close[c].notna().any()]]

    if not codes:
        return pd.DataFrame()
    out = load(codes)
    for attempt in range(retries):
        missing = [c for c in codes if c not in out]
        if not missing:
            break
        time.sleep(pause * (attempt + 1))
        extra = [load([c]) for c in missing]
        out = pd.concat([out, *[e for e in extra if not e.empty]], axis=1)
    if isinstance(out.index, pd.DatetimeIndex) and out.index.tz is not None:
        out.index = out.index.tz_localize(None)
    return out


def fetch_prices(symbols: list[str], period: str = "14mo", start=None, interval: str = "1d",
                 bereinigt: bool = True) -> pd.DataFrame:
    """Schlusskurse (dividendenbereinigt), eine Spalte pro Symbol, standardmäßig täglich (interval "1mo" = monatlich).
    Mit start (Datum) ab diesem Tag statt period."""
    out = fetch_felder(symbols, ("Close",), period, start, interval, bereinigt)
    return out.get("Close", pd.DataFrame())


EREIGNISSE = {"Dividends", "Stock Splits"}  # Spalten, die Yahoo nur auf Wunsch und nicht immer liefert


def fetch_felder(symbols: list[str], felder: tuple[str, ...], period: str = "14mo", start=None, interval: str = "1d",
                 bereinigt: bool = True) -> dict[str, pd.DataFrame]:
    """Wie fetch_prices, aber mehrere Kursfelder (Close, High, Low, Volume) aus demselben Abruf."""
    import yfinance as yf

    frames: dict[str, list] = {f: [] for f in felder}
    for i in range(0, len(symbols), 100):  # in Blöcken, damit ein Fehler nicht alles stoppt
        chunk = symbols[i : i + 100]
        try:
            zeit = {"start": str(start)} if start is not None else {"period": period}
            data = yf.download(chunk, **zeit, interval=interval, auto_adjust=bereinigt, progress=False, threads=True,
                               **({"actions": True} if EREIGNISSE & set(felder) else {}))
            viele = isinstance(data.columns, pd.MultiIndex)
            da = [f for f in felder if f not in EREIGNISSE or f in (data.columns.get_level_values(0) if viele else data.columns)]
            teile = {f: data[f] if viele else data[[f]].rename(columns={f: chunk[0]}) for f in da}
            for f in da:
                frames[f].append(teile[f])
        except Exception as e:
            log.error("Kursabruf Block %d fehlgeschlagen: %s", i // 100, e)
    return {f: pd.concat(x, axis=1) for f, x in frames.items() if x}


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
    """Kennzahlen-Dict von Yahoo. Bei Fehler 401 („Invalid Crumb“) wirft yfinance oft keinen Fehler,
    sondern liefert ein fast leeres Dict; das gilt hier auch als Fehlschlag und wird wiederholt."""
    import yfinance as yf

    for attempt in range(retries + 1):
        try:
            info = yf.Ticker(symbol).info or {}
            if len(info) >= 5:
                return info
            err = "fast leere Antwort"
        except Exception as e:
            err = e
        if attempt == retries:
            log.warning("Kennzahlen %s nicht verfügbar: %s", symbol, err)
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
