"""ETF-Labor aus Driftwerk (esscan/lab.py): fünf belegte Allokations-Strategien mit fairem Rückblick und
aktueller Aufteilung. Aufruf: python -m aktien_radar.labor

Warum ETFs: Ein ETF-Kursverlauf war damals wirklich so handelbar. Es fehlen keine Pleiten, also kein
Survivorship-Bias wie bei Einzelaktien-Rückblicken mit heutigen Indexmitgliedern.

Jede Strategie wird dreifach geprüft: gesamter Zeitraum, letzte 10 Jahre und seit Veröffentlichung (der ehrlichste
Test, McLean & Pontiff 2016). Maßstab: S&P 500 (SPY) und 60/40 (SPY/IEF). Fünf Strategien gleichzeitig getestet,
deshalb gilt die korrigierte Hürde t > 3 statt t > 2.

Kein Look-ahead: Signal mit dem Monatsschluss, Handel zum Schluss des nächsten Handelstags.
Ausnahme Monatswechsel: Der Börsenkalender ist im Voraus bekannt.
"""

from __future__ import annotations

import json
import logging
import sys
from dataclasses import dataclass
from datetime import date
from typing import Callable

import numpy as np
import pandas as pd

from . import statistik as ST
from .collect import setup_logging
from .config import DATA_DIR
from .strategien import signal_positions

log = logging.getLogger("aktien_radar")
WEB_DIR = DATA_DIR / "web"
CASH = "SHY"  # kurzlaufende US-Staatsanleihen als verzinste Kasse
SECTORS = ["XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY"]
START = "2003-01-01"
KOSTEN_BPS = 5.0
NAMEN = {"SPY": "US-Aktien (S&P 500)", "EFA": "Aktien Welt ohne USA", "IEF": "US-Staatsanleihen 7–10 J.",
         "VNQ": "US-Immobilien", "DBC": "Rohstoffe", "SHY": "Kasse (US-Staatsanleihen 1–3 J.)",
         "AGG": "US-Anleihen gesamt", "TLT": "US-Staatsanleihen 20+ J.", "GLD": "Gold",
         "XLB": "Sektor Grundstoffe", "XLE": "Sektor Energie", "XLF": "Sektor Finanzen", "XLI": "Sektor Industrie",
         "XLK": "Sektor Technologie", "XLP": "Sektor Basiskonsum", "XLU": "Sektor Versorger",
         "XLV": "Sektor Gesundheit", "XLY": "Sektor zyklischer Konsum"}


@dataclass(frozen=True)
class LabStrategy:
    key: str
    name: str
    published: int
    source: str
    idea: str
    tickers: tuple[str, ...]
    signal: Callable | None
    freq: str = "monthly"
    lag: int = 1
    kind: str = "strategy"  # strategy | benchmark
    caveat: str = ""


class Ctx:
    """Daten bis einschließlich Tag t. Spätere Kurse sind nicht erreichbar."""

    def __init__(self, C: np.ndarray, cols: dict[str, int], t: int, month_ends: list[int]):
        self.C, self.cols, self.t = C, cols, t
        self.me = [m for m in month_ends if m <= t]

    def px(self, s):
        return self.C[self.t, self.cols[s]]

    def ret_m(self, s, months: int, skip: int = 0) -> float:
        if len(self.me) < months + 1:
            return np.nan
        a = self.me[-1 - skip] if skip else self.t
        b = self.me[-1 - months]
        return float(self.C[a, self.cols[s]] / self.C[b, self.cols[s]] - 1)

    def sma_m(self, s, months: int = 10) -> float:
        if len(self.me) < months:
            return np.nan
        v = self.C[self.me[-months:], self.cols[s]]
        return float(np.mean(v)) if np.isfinite(v).all() else np.nan

    def vol(self, s, days: int = 63) -> float:
        c = self.C[max(0, self.t - days):self.t + 1, self.cols[s]]
        r = np.diff(c) / c[:-1]
        return float(np.nanstd(r) * np.sqrt(252)) if len(r) > 10 else np.nan


def sig_gtaa(x: Ctx) -> dict:
    """Faber (2007): fünf Anlageklassen je 20 %, jede nur über ihrem 10-Monats-Schnitt, sonst Kasse."""
    w = {}
    for s in ("SPY", "EFA", "IEF", "VNQ", "DBC"):
        sma = x.sma_m(s, 10)
        tgt = s if np.isfinite(sma) and x.px(s) > sma else CASH
        w[tgt] = w.get(tgt, 0) + 0.2
    return w


def sig_gem(x: Ctx) -> dict:
    """Antonacci (2014): US gegen Welt über 12 Monate; schlägt der Gewinner die Kasse nicht: Anleihen."""
    us, intl, cash = x.ret_m("SPY", 12), x.ret_m("EFA", 12), x.ret_m(CASH, 12)
    if not np.isfinite(us + intl + cash):
        return {}
    if us > cash:
        return {"SPY" if us >= intl else "EFA": 1.0}
    return {"AGG": 1.0}


def sig_sector(x: Ctx) -> dict:
    """Moskowitz & Grinblatt (1999): die drei stärksten US-Sektoren, 12 Monate ohne den letzten."""
    sc = {s: x.ret_m(s, 12, 1) for s in SECTORS}
    sc = {k: v for k, v in sc.items() if np.isfinite(v)}
    if len(sc) < 5:
        return {}
    return {s: 1 / 3 for s in sorted(sc, key=sc.get, reverse=True)[:3]}


def sig_riskparity(x: Ctx) -> dict:
    """Risikoparität ohne Hebel (Asness, Frazzini & Pedersen 2012): Gewicht umgekehrt zur Schwankung (3 Monate)."""
    v = {s: x.vol(s) for s in ("SPY", "TLT", "GLD", "DBC")}
    if not all(np.isfinite(a) and a > 0 for a in v.values()):
        return {}
    inv = {s: 1 / a for s, a in v.items()}
    tot = sum(inv.values())
    return {s: a / tot for s, a in inv.items()}


def tom_days(index: pd.DatetimeIndex, before: int = 3, after: int = 3) -> set[int]:
    """Handelstage im Monatswechsel-Fenster: 3 Tage vor dem letzten Handelstag bis 3 Tage danach (Etula u. a. 2020)."""
    out = set()
    for m in signal_positions(index):
        out.update(k for k in range(m - before, m + after + 1) if 0 <= k < len(index))
    return out


def make_tom(index: pd.DatetimeIndex):
    days = tom_days(index)
    return lambda x: {"SPY": 1.0} if (x.t + 1) in days else {CASH: 1.0}


STRATEGIES: list[LabStrategy] = [
    LabStrategy("gtaa", "Trendfolge über Anlageklassen", 2007, "Faber (2007)",
                "US-Aktien, Welt-Aktien, Anleihen, Immobilien, Rohstoffe je 20 %; jede Klasse nur über ihrem "
                "10-Monats-Schnitt, sonst Kasse.", ("SPY", "EFA", "IEF", "VNQ", "DBC", CASH), sig_gtaa,
                caveat="Nach Veröffentlichung deutlich schwächer. Stark in Crashs, schwach in Seitwärtsphasen."),
    LabStrategy("gem", "Dual Momentum (GEM)", 2014, "Antonacci (2014)",
                "Die stärkere von US- oder Welt-Aktien, solange sie mehr bringt als Kasse, sonst Anleihen.",
                ("SPY", "EFA", "AGG", CASH), sig_gem,
                caveat="Wenige Signale; Fehlsignale (2018, 2020) kosten viel."),
    LabStrategy("sector", "Sektor-Momentum", 1999, "Moskowitz & Grinblatt (1999)",
                "Die drei stärksten der neun US-Sektoren der letzten 12 Monate (ohne den letzten), monatlich.",
                ("SPY", *SECTORS), sig_sector,
                caveat="Immer zu 100 % in Aktien, schützt nicht vor Crashs; konzentriert auf drei Sektoren."),
    LabStrategy("riskparity", "Risikoparität", 2012, "Asness, Frazzini & Pedersen (2012)",
                "Aktien, lange Anleihen, Gold, Rohstoffe mit gleichem Risikobeitrag, monatlich, ohne Hebel.",
                ("SPY", "TLT", "GLD", "DBC"), sig_riskparity,
                caveat="Ohne Hebel renditeschwächer als Aktien; 2022 fielen Aktien und Anleihen gleichzeitig."),
    LabStrategy("tom", "Monatswechsel-Effekt", 2020, "Lakonishok & Smidt (1988); Etula u. a. (2020)",
                "Nur an den 7 Handelstagen rund um den Monatswechsel in US-Aktien, sonst Kasse.",
                ("SPY", CASH), None, freq="daily", lag=0,
                caveat="Klassisches 4-Tage-Fenster weitgehend verschwunden; nach Kosten und Steuern für "
                       "Privatanleger kaum umsetzbar (rund 24 Käufe im Jahr)."),
]
BENCHMARKS: list[LabStrategy] = [
    LabStrategy("spy", "S&P 500 kaufen und halten", 0, "Maßstab", "100 % SPY.", ("SPY",), lambda x: {"SPY": 1.0},
                kind="benchmark"),
    LabStrategy("6040", "60/40 Aktien/Anleihen", 0, "Maßstab", "60 % SPY, 40 % IEF, monatlich zurückgesetzt.",
                ("SPY", "IEF"), lambda x: {"SPY": 0.6, "IEF": 0.4}, kind="benchmark"),
]
UCITS_HINT = ("US-ETFs wie SPY sind für Privatanleger in der EU meist nicht kaufbar (kein Basisinformationsblatt). "
              "Zur Umsetzung gleichwertige UCITS-ETFs derselben Anlageklasse wählen; der Rückblick nutzt die US-Fonds "
              "wegen der langen Historie.")


def simulate(index, C, cols, st: LabStrategy, sig_fn, cost_bps: float, start_pos: int) -> pd.Series:
    T, n = C.shape
    with np.errstate(divide="ignore", invalid="ignore"):
        R = np.vstack([np.zeros((1, n)), C[1:] / C[:-1] - 1])
    R = np.nan_to_num(R, nan=0.0, posinf=0.0, neginf=0.0)
    me = signal_positions(index)
    sig_days = set(me) if st.freq == "monthly" else set(range(T))
    w, eq, queue = np.zeros(n), np.ones(T), {}

    def to_vec(tgt):
        tw = np.zeros(n)
        for s_, x_ in tgt.items():
            tw[cols[s_]] += x_
        return tw

    for t in range(1, T):
        pr = float(w @ R[t])
        if pr:
            w = w * (1 + R[t]) / (1 + pr)
        e = eq[t - 1] * (1 + pr)
        if t in queue:
            tw = to_vec(queue.pop(t))
            e *= 1 - float(np.abs(tw - w).sum()) * cost_bps / 1e4
            w = tw
        eq[t] = e
        if t >= start_pos and t in sig_days:
            tgt = sig_fn(Ctx(C, cols, t, me))
            if tgt:
                if st.lag == 0:
                    tw = to_vec(tgt)
                    eq[t] *= 1 - float(np.abs(tw - w).sum()) * cost_bps / 1e4
                    w = tw
                elif t + st.lag < T:
                    queue[t + st.lag] = tgt
    return pd.Series(eq[start_pos:] / eq[start_pos], index=index[start_pos:])


def current_allocation(index, C, cols, st: LabStrategy, sig_fn) -> dict:
    """Gültige Aufteilung (letztes abgeschlossenes Monatsende) und Vorschau mit dem heutigen Kurs."""
    me = signal_positions(index)
    T = len(index) - 1
    if st.freq == "monthly" and me:
        return {"gueltig": {k: round(v, 3) for k, v in sig_fn(Ctx(C, cols, me[-1], me)).items()},
                "seit": str(index[me[-1]].date()),
                "vorschau": {k: round(v, 3) for k, v in sig_fn(Ctx(C, cols, T, me + [T])).items()},
                "naechstes_signal": str((index[-1] + pd.offsets.BMonthEnd(0)).date())}
    cal = pd.bdate_range(index[-1] - pd.offsets.BMonthEnd(1), index[-1] + pd.offsets.BMonthEnd(2))
    days = tom_days(cal)
    today = cal.get_indexer([index[-1]])[0]
    inwin = today in days
    nxt = next((cal[k] for k in sorted(days) if k > today and (k - 1) not in days), None)
    w = {"SPY": 1.0} if inwin else {CASH: 1.0}
    return {"gueltig": w, "seit": str(index[-1].date()), "vorschau": w,
            "naechstes_signal": str(nxt.date()) if nxt is not None else None}


def _stats(eq: pd.Series, spy: pd.Series, b6040: pd.Series) -> dict:
    if eq is None or len(eq) < 60:
        return {}
    p = ST.perf(eq)
    sp, sb = spy.reindex(eq.index).ffill(), b6040.reindex(eq.index).ffill()
    p["vs_spy"] = ST.excess(eq, sp / sp.iloc[0])
    p["spy_sharpe"] = ST.perf(sp / sp.iloc[0]).get("sharpe")
    p["b6040_sharpe"] = ST.perf(sb / sb.iloc[0]).get("sharpe")
    p["spy_cagr"] = ST.perf(sp / sp.iloc[0]).get("cagr")
    return p


def verdict(r: dict, hurdle: float) -> str:
    """Schlägt die Strategie einen Maßstab? Geprüft in den letzten 10 Jahren UND seit Veröffentlichung."""
    tests = [b for b in (r.get("last10"), r.get("post_pub")) if b]
    if not tests:
        return "zu kurze Historie"
    more = all((b.get("vs_spy") or {}).get("annualized", -1) > 0 for b in tests)
    sig = all(((b.get("vs_spy") or {}).get("t_stat") or 0) >= hurdle for b in tests)
    sig_raw = all(((b.get("vs_spy") or {}).get("t_stat") or 0) >= 2 for b in tests)
    if more and sig:
        return "schlägt den S&P 500 belastbar"
    if more and sig_raw:
        return f"mehr Rendite als der S&P 500, scheitert aber an der korrigierten Hürde t > {hurdle:.1f}"
    if more:
        return "mehr Rendite als der S&P 500, aber nicht signifikant"
    if all((b.get("sharpe") or 0) > (b.get("spy_sharpe") or 0) for b in tests):
        return "weniger Rendite als der S&P 500, aber besseres Verhältnis zum Risiko"
    if all((b.get("sharpe") or 0) > (b.get("b6040_sharpe") or 0) for b in tests):
        return "hinter dem S&P 500, nach Risiko vor 60/40"
    return "schlägt keinen Maßstab"


def evaluate(closes: pd.DataFrame, cost_bps: float = KOSTEN_BPS, today: date | None = None) -> dict:
    closes = closes.sort_index()
    closes = closes[~closes.index.duplicated()].ffill(limit=5)
    index = closes.index
    cols = {s: i for i, s in enumerate(closes.columns)}
    C = closes.to_numpy(float)
    rows, curves, cur = [], {}, {}
    for st in STRATEGIES + BENCHMARKS:
        if not all(s in cols for s in st.tickers):
            log.warning("Labor: %s übersprungen, Kurse fehlen für %s", st.key, [s for s in st.tickers if s not in cols])
            continue
        sig_fn = make_tom(index) if st.key == "tom" else st.signal
        first_all = max(int(np.argmax(np.isfinite(C[:, cols[s]]))) for s in st.tickers)
        me = [m for m in signal_positions(index) if m >= first_all]
        warm = 13 if st.kind == "strategy" else 0
        if len(me) <= warm + 12:
            continue
        curves[st.key] = simulate(index, C, cols, st, sig_fn, cost_bps, me[warm])
        rows.append({"key": st.key, "name": st.name, "kind": st.kind, "published": st.published, "source": st.source,
                     "idea": st.idea, "caveat": st.caveat})
        cur[st.key] = current_allocation(index, C, cols, st, sig_fn)
    if "spy" not in curves or "6040" not in curves:
        return {"error": "SPY oder IEF fehlen: ohne Maßstab kein Vergleich."}
    spy, b6040 = curves["spy"], curves["6040"]
    today = pd.Timestamp(today or index[-1])
    ten = str((today - pd.DateOffset(years=10)).date())
    n_trials = sum(1 for r in rows if r["kind"] == "strategy")
    hurdle = max(ST.HLZ_HURDLE, ST.hurdle_t(n_trials))
    for r in rows:
        eq = curves[r["key"]]
        r["full"] = _stats(eq, spy, b6040)
        r["last10"] = _stats(ST.cut(eq, ten), spy, b6040) if eq.index[0] <= pd.Timestamp(ten) + pd.Timedelta(days=40) else {}
        if r["published"]:
            lo = max(f"{r['published']}-01-01", str(eq.index[0].date()))
            r["post_pub"] = _stats(ST.cut(eq, lo), spy, b6040) | {"from": lo}
        if r["kind"] == "strategy":
            b = r.get("last10") or r.get("full") or {}
            r["multitest"] = ST.multitest((b.get("vs_spy") or {}).get("t_stat"), n_trials)
            r["verdict"] = verdict(r, hurdle)
        else:
            r["verdict"] = "Maßstab"
    return {"erstellt": str(pd.Timestamp.now().round("s")), "kosten_bps": cost_bps, "ende": str(index[-1].date()),
            "zehn_jahre_ab": ten, "rows": rows, "aktuell": cur, "ucits_hinweis": UCITS_HINT, "hurde": hurdle,
            "n_tests": n_trials}


def tickers() -> list[str]:
    return sorted({s for st in STRATEGIES + BENCHMARKS for s in st.tickers})


def kurse_laden(start: str = START) -> pd.DataFrame:
    import yfinance as yf
    data = yf.download(tickers(), start=start, interval="1d", auto_adjust=True, progress=False, threads=True)
    close = data["Close"] if isinstance(data.columns, pd.MultiIndex) else data
    if isinstance(close.index, pd.DatetimeIndex) and close.index.tz is not None:
        close.index = close.index.tz_localize(None)
    return close


def _alloc_text(w: dict) -> str:
    return ", ".join(f"{NAMEN.get(k, k)} ({k}) {v * 100:.0f} %" for k, v in sorted(w.items(), key=lambda x: -x[1])) or "–"


def briefing_lines(res: dict) -> list[str]:
    if not res or "error" in res:
        return []
    lines = [f"### ETF-Labor: fünf Allokations-Strategien (Kurse bis {res['ende']})", "",
             "Fairer Rückblick mit echten ETF-Kursen seit 2003, ohne Survivorship-Bias, nach "
             f"{res['kosten_bps']:.0f} Basispunkten Handelskosten, ohne Steuern. {res['n_tests']} Strategien gleichzeitig "
             f"getestet, deshalb gilt die Hürde t > {res['hurde']:.1f}. Urteil aus den letzten 10 Jahren und der Zeit seit "
             "Veröffentlichung.", ""]
    for r in res["rows"]:
        if r["kind"] != "strategy":
            continue
        a = res["aktuell"].get(r["key"], {})
        l10 = r.get("last10") or {}
        vs = l10.get("vs_spy") or {}
        lines.append(f"- **{r['name']}** ({r['source']}): {r['verdict']}. Letzte 10 Jahre {_pct(l10.get('cagr'))} p. a. "
                     f"(S&P 500 {_pct(l10.get('spy_cagr'))}), größter Rückgang {_pct(l10.get('max_dd'))}, "
                     f"Mehrrendite t = {_t(vs.get('t_stat'))}. Aufteilung seit {a.get('seit', '–')}: "
                     f"{_alloc_text(a.get('gueltig') or {})}"
                     + (f"; Vorschau mit heutigem Kurs: {_alloc_text(a.get('vorschau'))}"
                        if a.get("vorschau") and a.get("vorschau") != a.get("gueltig") else "")
                     + f". Nächstes Signal {a.get('naechstes_signal') or '–'}. Grenze: {r['caveat']}")
    lines += ["", res["ucits_hinweis"], ""]
    return lines


def _t(v) -> str:
    return "–" if v is None else f"{v:.2f}".replace(".", ",")


def _pct(v) -> str:
    return "–" if v is None else f"{v * 100:+.1f} %".replace(".", ",")


def run() -> dict:
    closes = kurse_laden()
    if closes.empty:
        log.error("ETF-Labor: keine Kursdaten")
        return {"error": "Keine Kursdaten."}
    res = evaluate(closes)
    WEB_DIR.mkdir(parents=True, exist_ok=True)
    (WEB_DIR / "labor.json").write_text(json.dumps(res, ensure_ascii=False, default=str), encoding="utf-8")
    return res


if __name__ == "__main__":
    setup_logging()
    r = run()
    print("\n".join(briefing_lines(r)) or r.get("error"))
    sys.exit(0 if "error" not in r else 1)
