"""Statistik für ehrliche Rückblicke: Kennzahlen einer Kurve, Mehrrendite mit t-Wert, Mehrfachtest-Korrektur
und Deflated Sharpe Ratio. Übernommen aus Driftwerk (esscan/stats.py und esscan/momentum.py).

Warum die Korrektur nötig ist: Wer 20 Strategie-Varianten testet, findet fast immer eine mit t > 2, auch wenn
keine einen echten Vorteil hat.
- Harvey, Liu & Zhu (2016): Ein neuer Befund sollte t > 3,0 erreichen statt 2,0.
- Bonferroni: Bei n Versuchen muss jeder einzelne 5 % / n unterschreiten.
- Bailey & López de Prado (2014): Deflated Sharpe Ratio, korrigiert um Zahl der Versuche, Schiefe und dicke Ränder.
"""

from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np
import pandas as pd

_N = NormalDist()
HLZ_HURDLE = 3.0


def monthly(eq: pd.Series) -> pd.Series:
    """Monatsrenditen einer Wertkurve."""
    if eq.empty:
        return eq
    m = eq.groupby([eq.index.year, eq.index.month]).last()
    out = m.pct_change().dropna()
    out.index = [f"{y}-{mo:02d}" for y, mo in out.index]
    return out


def perf(eq: pd.Series) -> dict:
    """Jahresrendite, Schwankung, Sharpe (ohne Zins), größter Rückgang."""
    eq = eq.dropna()
    if len(eq) < 30:
        return {"n_days": int(len(eq))}
    r = eq.pct_change().dropna()
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1 / years) - 1 if years > 0 else np.nan
    vol = r.std() * np.sqrt(252)
    dd = eq / eq.cummax() - 1
    return {"n_days": int(len(eq)), "years": round(years, 2), "total_return": round(float(eq.iloc[-1] / eq.iloc[0] - 1), 4),
            "cagr": round(float(cagr), 4), "vol": round(float(vol), 4),
            "sharpe": round(float(r.mean() * 252 / vol), 2) if vol > 0 else None,
            "max_dd": round(float(dd.min()), 4)}


def excess(a: pd.Series, b: pd.Series) -> dict:
    """Monatliche Mehrrendite a minus b mit t-Wert."""
    x = (monthly(a) - monthly(b)).dropna()
    if len(x) < 6:
        return {"n_months": int(len(x))}
    sd = x.std(ddof=1)
    return {"n_months": int(len(x)), "annualized": round(float(x.mean() * 12), 4),
            "t_stat": round(float(x.mean() / sd * np.sqrt(len(x))), 2) if sd > 0 else None,
            "hit_rate": round(float((x > 0).mean()), 3)}


def cut(eq: pd.Series, lo: str | None, hi: str | None = None) -> pd.Series:
    """Ausschnitt einer Wertkurve, neu auf 1 normiert."""
    s = eq
    if lo:
        s = s[s.index >= lo]
    if hi:
        s = s[s.index < hi]
    return s / s.iloc[0] if len(s) else s


def hurdle_t(n_trials: int, alpha: float = 0.05) -> float:
    """Bonferroni-Hürde für den t-Wert bei n Versuchen (zweiseitig)."""
    n = max(1, int(n_trials))
    return round(_N.inv_cdf(1 - alpha / (2 * n)), 2)


def expected_max_sharpe(n_trials: int, sd_trials: float) -> float:
    """Erwartetes bestes Sharpe-Verhältnis unter n Varianten ohne echten Vorteil (Bailey & López de Prado)."""
    n = max(1, int(n_trials))
    if n == 1 or not sd_trials or not np.isfinite(sd_trials):
        return 0.0
    g = 0.5772156649
    return float(sd_trials * ((1 - g) * _N.inv_cdf(1 - 1 / n) + g * _N.inv_cdf(1 - 1 / (n * math.e))))


def deflated_sharpe(returns, n_trials: int = 1) -> dict | None:
    """Deflated Sharpe Ratio auf Periodenrenditen. Nahe 1 = wahrscheinlich echt, um 0,5 = Zufall."""
    r = np.asarray([v for v in returns if v is not None and np.isfinite(v)], float)
    T = len(r)
    if T < 24 or r.std(ddof=1) == 0:
        return None
    sr = float(r.mean() / r.std(ddof=1))
    z = (r - r.mean()) / r.std(ddof=0)
    skew, kurt = float((z ** 3).mean()), float((z ** 4).mean())
    sr0 = expected_max_sharpe(n_trials, 1 / math.sqrt(T))
    den = math.sqrt(max(1e-12, 1 - skew * sr + (kurt - 1) / 4 * sr * sr))
    return {"n_periods": T, "dsr": round(_N.cdf((sr - sr0) * math.sqrt(T - 1) / den), 3),
            "psr": round(_N.cdf(sr * math.sqrt(T - 1) / den), 3)}


def multitest(t_raw: float | None, n_trials: int) -> dict:
    """Rohwert und korrigierte Hürde nebeneinander, mit einem Satz zur Einordnung."""
    n = max(1, int(n_trials))
    hurdle = max(HLZ_HURDLE, hurdle_t(n))
    ok = t_raw is not None and np.isfinite(t_raw)
    raw, cor = ok and t_raw >= 1.96, ok and t_raw >= hurdle
    if cor:
        text = f"t = {t_raw:.2f} liegt über der korrigierten Hürde {hurdle:.2f} ({n} Tests). Hält der Korrektur stand."
    elif raw:
        text = (f"t = {t_raw:.2f} wirkt einzeln signifikant, scheitert aber an der korrigierten Hürde {hurdle:.2f} "
                f"({n} Tests). Als möglichen Zufallsfund behandeln.")
    elif ok:
        text = f"t = {t_raw:.2f} liegt unter 1,96. Kein belegter Vorteil."
    else:
        text = "Kein t-Wert berechenbar (zu wenig Daten)."
    return {"t_raw": round(float(t_raw), 2) if ok else None, "n_trials": n, "hurdle": round(hurdle, 2),
            "passes_raw": bool(raw), "passes_corrected": bool(cor), "text": text}
