"""Strategie-Screens aus Driftwerk, als reine Regeln ohne Netzwerk (Daten holt strategien_lauf.py).

Die Screens ändern den Faktor-Score und die Profile nicht. Sie sind zusätzliche, getrennte Listen mit fester Regel.
Jede Strategie trägt ihre Belegstärke mit sich, damit das Briefing sie ehrlich einordnet:

| Schlüssel     | Strategie                     | Belegt durch                                              | Einstufung        |
|---------------|-------------------------------|-----------------------------------------------------------|-------------------|
| momentum      | Momentum-Rotation             | Jegadeesh/Titman 1993, Asness u. a. 2013, Faber 2007      | gut belegt        |
| dauerlaeufer  | Trend-Dauerläufer             | verwandt: Da/Gurun/Warachka 2014 („frog in the pan“)      | teilweise belegt  |
| darvas        | Darvas-Box (Wochenbasis)      | Darvas 1960, Bulkowski (nicht begutachtet)                | schwach belegt    |
| nach_zahlen   | Nach Zahlen (Earnings-Drift)  | Bernard/Thomas 1989; seit ca. 2006 bei US-Standardwerten   | schwach belegt    |
|               |                               | kaum noch messbar (Martineau 2022)                        |                   |
| qualitaet_hh  | Qualität nach Homm/Hessel     | deckt sich mit Profitabilität/Qualität (Novy-Marx 2013,   | teilweise belegt  |
|               |                               | Asness/Frazzini/Pedersen 2019); Punkteschema eigen        |                   |
| insider       | Insider-Kauf-Cluster          | Cohen/Malloy/Pomorski 2012                                | belegt (USA)      |

Prüfschicht ohne eigene Liste: Piotroski F-Score (Piotroski 2000) und Altman-Z (Altman 1968) als Warnzeichen.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Strategie:
    key: str
    label: str
    regel: str
    beleg: str
    einstufung: str  # gut belegt | belegt (USA) | teilweise belegt | schwach belegt
    grenzen: str


STRATEGIEN: dict[str, Strategie] = {s.key: s for s in [
    Strategie("momentum", "Momentum-Rotation",
              "Einmal im Monat die stärksten 10 % des Marktes nach 12-Monats-Rendite ohne den letzten Monat "
              "(10 bis 25 Werte), nur Aktien über ihrer 200-Tage-Linie, nur wenn der Markt selbst über seiner "
              "200-Tage-Linie liegt (sonst Kasse). Ruhige Werte bekommen mehr Gewicht, höchstens 10 % je Wert.",
              "Jegadeesh & Titman 1993; Asness, Moskowitz & Pedersen 2013; Faber 2007 (Trendfilter); "
              "Daniel & Moskowitz 2016 (Momentum-Crashs)", "gut belegt",
              "Monatliches Umschichten kostet Gebühren und in Deutschland laufend Abgeltungsteuer. "
              "Nach Veröffentlichung im Schnitt deutlich schwächer (McLean & Pontiff 2016)."),
    Strategie("dauerlaeufer", "Trend-Dauerläufer",
              "Regressionsgerade durch 5 Jahre Wochenkurse (logarithmisch): Güte der Anpassung 45 %, "
              "Steigung 30 %, kleiner größter Rücksetzer 25 %. Liste ab Score 75.",
              "Eigene Umsetzung aus Driftwerk. Verwandt: Da, Gurun & Warachka 2014 (gleichmäßiges Momentum "
              "hält länger an als sprunghaftes)", "teilweise belegt",
              "Der Score selbst ist nicht als Strategie getestet. Lange ruhige Trends können abrupt enden."),
    Strategie("darvas", "Darvas-Box",
              "Wochenkerzen: neues 52-Wochen-Hoch, Box-Oberkante steht nach 3 Wochen ohne höheres Hoch, "
              "Unterkante nach 3 Wochen ohne tieferes Tief. Ausbruch = Wochenschluss über der Oberkante, "
              "Stop = Wochenschluss unter der Unterkante, Stop zieht mit jeder höheren Box nach.",
              "Darvas 1960; Bulkowski (eigene, nicht begutachtete Tests: auf Wochenbasis +6,9 % je Trade)",
              "schwach belegt",
              "Keine begutachtete Studie belegt einen Vorteil nach Kosten. Nur als Chartsignal verstehen."),
    Strategie("nach_zahlen", "Nach Zahlen (Earnings-Drift)",
              "In den letzten 7 Handelstagen Quartalszahlen mit Gewinn je Aktie mindestens 10 % über der Schätzung, "
              "Kurslücke nach oben von mindestens 2 % und 0,5 ATR, Schluss am Zahlentag über der Gap-Mitte, "
              "Lücke seither nicht geschlossen. Stop: Vortagesschluss minus 0,1 ATR, Ziel 1:3, Haltedauer bis Tag 7.",
              "Bernard & Thomas 1989 (Drift nach Gewinnüberraschungen); Jegadeesh & Livnat 2006", "schwach belegt",
              "Bei US-Standardwerten seit etwa 2006 kaum noch nachweisbar (Martineau 2022). Der Driftwerk-Einstieg "
              "im 5-Minuten-Takt ist im Morgenlauf nicht möglich, hier gilt nur die Tageskerze. Ohne Umsatzprüfung."),
    Strategie("qualitaet_hh", "Qualität nach Homm/Hessel",
              "Burggraben 35 % (Kapitalrendite, Margen, stabile Marge, Cash-Umwandlung), Wachstum 20 %, Bilanz 15 %, "
              "Bewertung 30 % (fairer Wert aus vorsichtigem Cashflow-Modell, volle Punkte ab 25 % darunter). "
              "Aus den Jahresabschlüssen, Liste ab Score 70.",
              "Kriterien aus „Die Prinzipien des Wohlstands“ (Homm/Hessel 2022), Punkteschema von Driftwerk; "
              "inhaltlich nah am Qualitätsfaktor (Novy-Marx 2013; Asness, Frazzini & Pedersen 2019)",
              "teilweise belegt",
              "Überschneidet sich stark mit den Säulen Bewertung und Qualität des Faktor-Scores. Der faire Wert hängt "
              "an Annahmen (9 % Zins, höchstens 12 % Wachstum). Kein offizieller Score der Autoren."),
    Strategie("insider", "Insider-Kauf-Cluster",
              "Mindestens zwei verschiedene Insider kaufen innerhalb von 30 Tagen zusammen für mindestens "
              "100.000 $ Aktien am Markt (Meldecode P), in den letzten 90 Tagen. Wer in den drei Vorjahren "
              "jeweils im selben Monat kaufte, zählt als Routine-Käufer und wird ignoriert.",
              "Cohen, Malloy & Pomorski 2012 (opportunistische Insider-Käufe)", "belegt (USA)",
              "USA: SEC-Meldungen über Finnhub; Finnhub nennt keine Funktion des Insiders, Großaktionäre über 10 % "
              "zählen mit. Europa und Welt: Yahoo, nur wo es Daten gibt (vor allem Großbritannien, Spanien, Kanada, "
              "Hongkong, Australien; für Frankreich, Niederlande und die Schweiz meist nichts), nur für die Spitzenwerte geprüft. "
              "Deutschland: Datenbank der BaFin, ab 50.000 €. Außerhalb der USA lassen sich Routine-Käufe nicht erkennen, "
              "und die Studie dazu stammt aus den USA."),
]}


def _r(v, n=2):
    return None if v is None or not np.isfinite(v) else round(float(v), n)


def lin(x, lo, hi):
    """Linear zwischen schlecht (0) und gut (1), außerhalb gekappt. Fehlend bleibt fehlend."""
    if x is None or not np.isfinite(x):
        return None
    return float(np.clip((x - lo) / (hi - lo), 0, 1))


def _blend(items: list[tuple[float | None, float]], need: float = 0.5) -> float | None:
    got = [(v, w) for v, w in items if v is not None]
    tot = sum(w for _, w in items)
    if not got or sum(w for _, w in got) < need * tot:
        return None
    return sum(v * w for v, w in got) / sum(w for _, w in got)


def weekly(d: pd.DataFrame) -> pd.DataFrame:
    """Tageskerzen -> Wochenkerzen (Freitag)."""
    agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last"}
    return d[list(agg)].resample("W-FRI").agg(agg).dropna(subset=["Close"])


def atr(d: pd.DataFrame, n: int = 14) -> pd.Series:
    prev = d["Close"].shift()
    tr = pd.concat([d["High"] - d["Low"], (d["High"] - prev).abs(), (d["Low"] - prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


# ------------------------------------------------------------------ 1. Momentum-Rotation

TOP_FRAC, MIN_NAMES, MAX_NAMES, HOLD_BUFFER = 0.10, 10, 25, 2.0
LOOKBACK, SKIP, TREND_SMA, VOL_DAYS, MAX_WEIGHT = 252, 21, 200, 63, 0.10


def signal_positions(index: pd.DatetimeIndex) -> list[int]:
    """Positionen der letzten Handelstage abgeschlossener Monate (der laufende Monat zählt nicht)."""
    ym = index.year * 12 + index.month
    return [i for i in range(len(index) - 1) if ym[i] != ym[i + 1]]


def n_target(n_universe: int) -> int:
    n = int(round(TOP_FRAC * n_universe))
    return max(min(MIN_NAMES, max(1, n_universe // 3)), min(MAX_NAMES, n))


def markt_index(closes: pd.DataFrame) -> pd.Series:
    """Gleichgewichteter Marktindex aus dem eigenen Universum (für das Marktregime; gibt es für alle Märkte)."""
    r = closes.pct_change(fill_method=None).clip(-0.5, 1.0)
    return (1 + r.mean(axis=1).fillna(0)).cumprod()


def regime_verlauf(closes: pd.DataFrame, tage: int = 60) -> pd.DataFrame:
    """Marktregime der letzten Tage: gleichgewichteter Marktindex über seiner 200-Tage-Linie (dieselbe Regel wie
    bei der Momentum-Rotation, aber für jeden Handelstag statt nur zum Monatsende). Spalten ueber (bool) und
    abstand (Index / 200-Tage-Linie - 1), Index = Handelstag. Leer, wenn weniger als 200 Tage Kurse da sind."""
    if closes.empty:
        return pd.DataFrame(columns=["ueber", "abstand"])
    idx = markt_index(closes.sort_index().ffill(limit=5))
    sma = idx.rolling(TREND_SMA).mean()
    ok = sma.notna()
    out = pd.DataFrame({"ueber": (idx > sma)[ok], "abstand": (idx / sma - 1)[ok]})
    return out.tail(tage)


def momentum_rotation(closes: pd.DataFrame, gehalten: set[str] | None = None, t: int | None = None) -> dict:
    """Zielportfolio zum letzten abgeschlossenen Monatsende (oder Tag t). closes: Spalten = Aktien eines Marktes.
    gehalten: bisherige Werte; sie bleiben, solange sie unter den besten n x 2 sind (weniger Umschichtung)."""
    closes = closes.sort_index().ffill(limit=5)
    if t is None:
        sig = signal_positions(closes.index)
        if not sig:
            return {"picks": [], "regime": None, "signal_datum": None, "n_universe": 0}
        t = sig[-1]
    if t < LOOKBACK:
        return {"picks": [], "regime": None, "signal_datum": None, "n_universe": 0}
    C = closes.to_numpy(float)
    now, recent, past = C[t], C[t - SKIP], C[t - LOOKBACK]
    with np.errstate(divide="ignore", invalid="ignore"):
        score = recent / past - 1.0
    sma = closes.rolling(TREND_SMA, min_periods=TREND_SMA).mean().to_numpy(float)[t]
    uni = np.isfinite(score) & np.isfinite(now)
    eligible = uni & np.isfinite(sma) & (now > sma)
    n = n_target(int(uni.sum()))
    order = [i for i in np.argsort(-np.where(uni, score, -np.inf), kind="stable") if uni[i]]
    rank = {int(i): r for r, i in enumerate(order)}
    cols = list(closes.columns)
    held = {cols.index(s) for s in (gehalten or set()) if s in cols}
    picks = [i for i in order if i in held and eligible[i] and rank[int(i)] < n * HOLD_BUFFER][:n]
    for i in order[:n]:
        if len(picks) >= n:
            break
        if eligible[i] and i not in picks:
            picks.append(i)
    rets = closes.pct_change(fill_method=None).to_numpy(float)[max(1, t - VOL_DAYS + 1):t + 1]
    vol = np.nanstd(rets, axis=0) if len(rets) > 2 else np.ones(len(cols))
    w = _inv_vol_weights([vol[i] for i in picks])
    idx = markt_index(closes.iloc[: t + 1])
    regime = bool(idx.iloc[-1] > idx.rolling(TREND_SMA).mean().iloc[-1]) if len(idx) >= TREND_SMA else None
    return {
        "picks": [{"symbol": cols[i], "mom": _r(score[i], 4), "rang_markt": rank[int(i)] + 1, "gewicht": _r(wi, 4),
                   "gehalten": i in held} for i, wi in zip(picks, w)],
        "regime": regime, "signal_datum": str(closes.index[t].date()), "n_universe": int(uni.sum()), "n_ziel": n,
    }


def _inv_vol_weights(vols: list[float]) -> list[float]:
    """Ruhige Werte größer, höchstens MAX_WEIGHT je Wert. Reichen die Werte dafür nicht (unter 10 Werte bei 10 %),
    bleibt der Rest Kasse statt die Obergrenze zu brechen."""
    if not vols:
        return []
    v = np.array([x if np.isfinite(x) and x > 0 else np.nan for x in vols])
    v = np.where(np.isfinite(v), v, np.nanmedian(v) if np.isfinite(v).any() else 1.0)
    if len(v) * MAX_WEIGHT <= 1 + 1e-12:
        return [MAX_WEIGHT] * len(v)
    w = (1 / v) / (1 / v).sum()
    for _ in range(50):  # Wasserstand-Verfahren: Überschuss auf die Werte unter der Grenze verteilen
        over = w > MAX_WEIGHT + 1e-12
        if not over.any():
            break
        extra = (w[over] - MAX_WEIGHT).sum()
        w[over] = MAX_WEIGHT
        free = w < MAX_WEIGHT - 1e-12
        w[free] += extra * w[free] / w[free].sum()
    return [float(x) for x in w]


# ------------------------------------------------------------------ 2. Trend-Dauerläufer

DAUERLAEUFER_MIN = 75


def trend_stabilitaet(close_w: pd.Series, years: int = 5) -> dict | None:
    """Score 1-100 aus Regressionsgerade durch den logarithmierten Wochenkurs. None bei weniger als 4 Jahren."""
    c = close_w.dropna().tail(years * 52)
    c = c[c > 0]
    if len(c) < 4 * 52 * years / 5:
        return None
    y = np.log(c.to_numpy(float))
    x = np.arange(len(y)) / 52.0
    slope, icpt = np.polyfit(x, y, 1)
    fit = slope * x + icpt
    ss_res, ss_tot = float(((y - fit) ** 2).sum()), float(((y - y.mean()) ** 2).sum())
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else 0.0
    dd = float((c / c.cummax() - 1).min())
    growth = float(np.exp(slope) - 1)
    s = 0.45 * lin(r2, 0.5, 0.95) + 0.30 * lin(growth, 0.0, 0.20) + 0.25 * lin(dd, -0.50, -0.15)
    if growth <= 0:
        s = min(s, 0.10)
    return {"score": int(np.clip(round(s * 100), 1, 100)), "r2": round(r2, 3), "wachstum": round(growth, 4),
            "max_rueckgang": round(dd, 4), "ueber_trend": round(float(np.exp(y[-1] - fit[-1]) - 1), 4)}


# ------------------------------------------------------------------ 3. Darvas-Box

def darvas(w: pd.DataFrame, cost_bps: float = 10.0) -> dict:
    """Zustandsautomat auf Wochenkerzen (aus Driftwerk). Liefert Trades, offene Position, aktuelle Box und Status."""
    H, L, C, O = (w[c].to_numpy(float) for c in ("High", "Low", "Close", "Open"))
    n = len(w)
    if n < 60:
        return {"trades": [], "open": None, "box": None, "status": "zu kurze Historie", "event": None}
    prior_high = pd.Series(H).rolling(52).max().shift(1).to_numpy()
    tj = bj = None
    top_ok = bot_ok = False
    pos, trades, last_event = None, [], None
    for i in range(52, n):
        ready = tj is not None and top_ok and bot_ok
        if pos is not None and C[i] < pos["stop"]:  # Ausstieg
            if i + 1 < n:
                px = O[i + 1]
                trades.append({"entry_i": pos["i"], "exit_i": i + 1, "entry": pos["px"], "exit": px,
                               "ret": px / pos["px"] - 1 - 2 * cost_bps / 1e4})
                pos = None
            else:
                pos["exit_signal"] = True
            tj = bj = None
            top_ok = bot_ok = False
            ready = False
        elif pos is None and ready and C[i] > H[tj]:  # Einstieg mit der Box, wie sie bis zur Vorwoche stand
            box_top, box_bot = H[tj], L[bj]
            if i + 1 < n:
                pos = {"i": i + 1, "px": O[i + 1], "stop": box_bot, "top": box_top}
            else:
                last_event = {"type": "breakout", "top": box_top, "stop": box_bot, "close": C[i]}
        if pos is None and tj is not None and bot_ok and C[i] < L[bj]:  # fertige Box ohne Kauf nach unten verlassen
            tj = bj = None
            top_ok = bot_ok = False
        if np.isfinite(prior_high[i]) and H[i] >= prior_high[i] and (tj is None or H[i] >= H[tj]):  # Box-Bildung
            tj, top_ok, bj, bot_ok = i, False, i, False
        elif tj is not None:
            if not top_ok and i - tj >= 3:
                top_ok = True
            if L[i] < L[bj]:
                bj, bot_ok = i, False
            elif not bot_ok and i - bj >= 3:
                bot_ok = True
                if pos is not None and top_ok and L[bj] > pos["stop"]:
                    pos["stop"] = L[bj]  # Stop zieht mit der höheren Box nach
    box = ({"oben": float(H[tj]), "unten": float(L[bj]), "fertig": bool(top_ok and bot_ok), "wochen": int(n - 1 - tj)}
           if tj is not None else None)
    if last_event:
        status = "Ausbruch"
    elif pos is not None and pos.get("exit_signal"):
        status = "Verkaufssignal"
    elif pos is not None:
        status = "im Trend"
    elif box and box["fertig"]:
        status = "Box fertig"
    elif box:
        status = "Box entsteht"
    else:
        status = "kein Setup"
    op = None
    if pos is not None:
        op = {"einstieg_datum": str(w.index[pos["i"]].date()), "einstieg": float(pos["px"]), "stop": float(pos["stop"]),
              "rendite": float(C[-1] / pos["px"] - 1), "wochen": int(n - 1 - pos["i"])}
    for tr in trades:
        tr["entry_date"], tr["exit_date"] = w.index[tr["entry_i"]], w.index[tr["exit_i"]]
    return {"trades": trades, "open": op, "box": box, "status": status, "event": last_event}


def darvas_rueckblick(trades: pd.DataFrame) -> dict:
    """trades: ret, excess (Rendite minus gleichgewichteter Markt im selben Zeitraum)."""
    if trades.empty:
        return {"n": 0}
    r, x = trades["ret"], trades["excess"].dropna()
    sd = x.std(ddof=1) if len(x) > 2 else np.nan
    return {"n": int(len(r)), "treffer": round(float((r > 0).mean()), 3), "mittel": round(float(r.mean()), 4),
            "mehrrendite": round(float(x.mean()), 4) if len(x) else None,
            "t": round(float(x.mean() / sd * np.sqrt(len(x))), 2) if np.isfinite(sd) and sd > 0 else None}


# ------------------------------------------------------------------ 4. Nach Zahlen (Earnings-Drift, Tagesnäherung)

GAP_MIN, GAP_MAX, GAP_ATR, SURPRISE_MIN, HALTE_TAGE, MAX_STOP = 0.02, 0.40, 0.5, 0.10, 7, 0.12


def gap_kandidat(d: pd.DataFrame, tage: int = HALTE_TAGE) -> dict | None:
    """Jüngste Kurslücke nach oben in den letzten `tage` Handelstagen, die bis heute hält. None ohne Kandidat."""
    d = d[["Open", "High", "Low", "Close"]].astype(float).dropna()
    if len(d) < 40:
        return None
    a = atr(d)
    n = len(d)
    for g in range(n - 1, max(n - 1 - tage, 20) - 1, -1):
        prev, op = d["Close"].iloc[g - 1], d["Open"].iloc[g]
        gap = op / prev - 1
        if not (GAP_MIN <= gap <= GAP_MAX and op - prev >= GAP_ATR * a.iloc[g - 1]):
            continue
        mitte = (prev + op) / 2
        danach = d["Close"].iloc[g:]
        if danach.iloc[0] < mitte or (danach < prev).any():  # schwacher Zahlentag oder Lücke geschlossen
            return None
        tells = []
        if len(danach) > 1 and danach.iloc[1] < op:
            tells.append("Tag 1 schloss unter dem Eröffnungskurs des Zahlentags")
        if (danach < mitte).sum() >= 2:
            tells.append("zwei Schlusskurse unter der Gap-Mitte")
        stop = prev - 0.1 * a.iloc[g - 1]
        risiko = mitte - stop
        return {"gap_datum": str(d.index[g].date()), "tag": n - 1 - g, "gap": round(float(gap), 4),
                "vortag": _r(prev), "eroeffnung": _r(op), "mitte": _r(mitte), "kurs": _r(d["Close"].iloc[-1]),
                "stop": _r(stop), "ziel": _r(mitte + 3 * risiko), "stop_abstand": _r(risiko / mitte, 4),
                "zu_weit": bool(risiko / mitte > MAX_STOP), "tells": tells}
    return None


def zahlen_pruefen(kandidat: dict, earnings: pd.DataFrame | None) -> dict | None:
    """Gleicht die Kurslücke mit Quartalszahlen ab (yfinance get_earnings_dates: EPS Estimate, Reported EPS).
    Zahlen dürfen am Gap-Tag oder bis 4 Tage davor liegen (nach Börsenschluss, Wochenende)."""
    if earnings is None or earnings.empty or not {"EPS Estimate", "Reported EPS"} <= set(earnings.columns):
        return None
    gd = pd.Timestamp(kandidat["gap_datum"])
    idx = pd.to_datetime(earnings.index)
    idx = idx.tz_localize(None) if idx.tz is not None else idx
    for ts, (_, row) in zip(idx, earnings.iterrows()):
        if not (gd - pd.Timedelta(days=4) <= ts.normalize() <= gd):
            continue
        est, rep = row.get("EPS Estimate"), row.get("Reported EPS")
        if not (isinstance(est, (int, float)) and isinstance(rep, (int, float)) and np.isfinite(est) and np.isfinite(rep)):
            return None
        if rep - est < 0.01 or est == 0:
            return None
        surprise = (rep - est) / abs(est)
        if surprise < SURPRISE_MIN:
            return None
        return {**kandidat, "eps_schaetzung": _r(est, 3), "eps_ist": _r(rep, 3), "ueberraschung": _r(surprise, 4),
                "schaetzung_klein": bool(abs(est) < 0.10 or est < 0), "zahlen_datum": str(ts.date())}
    return None


# ------------------------------------------------------------------ 5. Qualität nach Homm/Hessel + Prüfschicht

ROWS = {
    "revenue": ["Total Revenue", "Operating Revenue"],
    # Yahoo lässt „Total Revenue“ zeitweise weg; dann stünde oben still der operative Umsatz. Deshalb beide merken.
    "umsatz_gesamt": ["Total Revenue"],
    "umsatz_operativ": ["Operating Revenue"],
    "gross": ["Gross Profit"],
    "net": ["Net Income", "Net Income Common Stockholders", "Net Income From Continuing Operation Net Minority Interest"],
    "ebit": ["EBIT", "Operating Income"],
    "ebitda": ["EBITDA", "Normalized EBITDA"],
    "assets": ["Total Assets"],
    "cur_assets": ["Current Assets"],
    "cur_liab": ["Current Liabilities"],
    "lt_debt": ["Long Term Debt", "Long Term Debt And Capital Lease Obligation"],
    "liab": ["Total Liabilities Net Minority Interest", "Total Liabilities"],
    "equity": ["Stockholders Equity", "Common Stock Equity", "Total Equity Gross Minority Interest"],
    "retained": ["Retained Earnings"],
    "shares": ["Ordinary Shares Number", "Share Issued"],
    "cfo": ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"],
    "capex": ["Capital Expenditure"],
    "fcf": ["Free Cash Flow"],
    "interest": ["Interest Expense", "Interest Expense Non Operating"],
    "cash": ["Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"],
    "debt": ["Total Debt"],
}
QUAL_MIN = 70
CAT_W = {"burggraben": 35, "wachstum": 20, "bilanz": 15, "bewertung": 30}
FIN_WORDS = ("financ", "bank", "insur")
NO_ALTMAN = FIN_WORDS + ("utilit", "real estate", "reit")


def tidy(statements: dict) -> pd.DataFrame:
    """Jahresabschlüsse (income, balance, cashflow wie von yfinance) -> eine Zeile je Geschäftsjahr, älteste zuerst."""
    frames = [statements.get(k) for k in ("income", "balance", "cashflow")]
    frames = [f for f in frames if isinstance(f, pd.DataFrame) and not f.empty]
    if not frames:
        return pd.DataFrame()
    allrows = pd.concat(frames)
    allrows = allrows[~allrows.index.duplicated()]
    out = {}
    for key, names in ROWS.items():
        for nm in names:
            if nm in allrows.index:
                out[key] = pd.to_numeric(allrows.loc[nm], errors="coerce")
                break
    df = pd.DataFrame(out)
    df.index = pd.to_datetime(df.index)
    df = df.sort_index()
    if "fcf" not in df and {"cfo", "capex"} <= set(df):
        df["fcf"] = df["cfo"] + df["capex"]  # Capex ist negativ verbucht
    return df


def _g(row, k):
    v = row.get(k) if row is not None else None
    return float(v) if v is not None and np.isfinite(v) else np.nan


def is_financial(sector: str | None, industry: str | None = None) -> bool:
    t = f"{sector or ''} {industry or ''}".lower()
    return any(k in t for k in FIN_WORDS)


def fair_value_equity(fcf0: float, growth: float, net_debt: float, discount: float = 0.09, terminal: float = 0.025) -> float:
    """Vorsichtiges Zwei-Phasen-Modell: 5 Jahre Wachstum (höchstens 12 %), 5 Jahre Abklingen auf 3 %, danach 2,5 %."""
    g = float(np.clip(growth if np.isfinite(growth) else 0.03, 0.0, 0.12))
    v, cf = 0.0, fcf0
    for y in range(1, 11):
        gy = g if y <= 5 else g + (0.03 - g) * (y - 5) / 5
        cf *= 1 + gy
        v += cf / (1 + discount) ** y
    v += cf * (1 + terminal) / (discount - terminal) / (1 + discount) ** 10
    return v - (net_debt if np.isfinite(net_debt) else 0.0)


def qualitaet_hh(fin: pd.DataFrame, asof: pd.Timestamp, price_fin: float, sector: str | None = None,
                 industry: str | None = None, availability_days: int = 100) -> dict | None:
    """Qualitäts-Score 1-100 (aus Driftwerk screens.quality). price_fin = Kurs in der Bilanzwährung.
    Nutzt nur Abschlüsse, die zum Stichtag schon veröffentlicht waren (Geschäftsjahresende + 100 Tage)."""
    if fin is None or fin.empty or not np.isfinite(price_fin) or price_fin <= 0:
        return None
    k = fin[fin.index + pd.Timedelta(days=availability_days) <= asof]
    if len(k) < 2:
        return None
    cur, first = k.iloc[-1], k.iloc[0]
    yrs = len(k) - 1
    sh = _g(cur, "shares")
    if not (np.isfinite(sh) and sh > 0):
        return None
    mcap = price_fin * sh
    fin_co = is_financial(sector, industry)
    col = lambda c: pd.to_numeric(k[c], errors="coerce") if c in k else pd.Series(np.nan, index=k.index)  # noqa: E731
    rev, ebit, ni, fcf, eq, assets = col("revenue"), col("ebit"), col("net"), col("fcf"), col("equity"), col("assets")
    debt, cash = col("debt"), col("cash")
    invested = (eq + debt.fillna(0) - cash.fillna(0)).where(lambda x: x > 0)
    roic = float((ebit * 0.75 / invested).mean()) if not fin_co else np.nan
    roe = float((ni / eq.where(eq > 0)).mean())
    gm = float((col("gross") / rev).iloc[-1]) if not fin_co else np.nan
    gpa = float((col("gross") / assets).iloc[-1]) if not fin_co else np.nan
    opm = ebit / rev
    opm_sd = float(opm.std()) if opm.notna().sum() >= 3 else np.nan
    conv = float(fcf.sum() / ni.sum()) if ni.sum() > 0 and not fin_co else np.nan

    def cagr(series):
        v = series.dropna()
        if len(v) < 2:
            return np.nan, np.nan
        a, b = float(v.iloc[0]), float(v.iloc[-1])
        n = max((v.index[-1] - v.index[0]).days / 365.25, 0.5)
        return (float((b / a) ** (1 / n) - 1) if a > 0 and b > 0 else np.nan), a

    rev_g, _ = cagr(rev)
    ni_g, ni_first = cagr(ni)
    if not np.isfinite(ni_g) and np.isfinite(ni_first) and ni_first <= 0 < _g(cur, "net"):
        ni_g = 0.20  # Sprung aus dem Verlust in den Gewinn zählt als starkes Wachstum
    up = float((rev.diff().dropna() > 0).mean()) if rev.notna().sum() >= 2 else np.nan
    ebitda = _g(cur, "ebitda")
    net_debt = _g(cur, "debt") - (_g(cur, "cash") if np.isfinite(_g(cur, "cash")) else 0.0)
    nd_ebitda = (net_debt / ebitda if np.isfinite(net_debt) and np.isfinite(ebitda) and ebitda > 0
                 else (0.0 if np.isfinite(net_debt) and net_debt <= 0 else np.nan))
    intr = abs(_g(cur, "interest"))
    cover = (_g(cur, "ebit") / intr if np.isfinite(intr) and intr > 0
             else (20.0 if np.isfinite(_g(cur, "ebit")) and _g(cur, "ebit") > 0 else np.nan))
    dil = (sh / _g(first, "shares")) ** (1 / yrs) - 1 if np.isfinite(_g(first, "shares")) and _g(first, "shares") > 0 else np.nan
    fcf0 = float(fcf.tail(3).mean()) if fcf.notna().any() else np.nan
    fcf_yield = fcf0 / mcap if np.isfinite(fcf0) and not fin_co else np.nan
    ey = _g(cur, "net") / mcap if np.isfinite(_g(cur, "net")) else np.nan
    disc = np.nan
    if not fin_co and np.isfinite(fcf0) and fcf0 > 0:
        fv = fair_value_equity(fcf0, rev_g, net_debt)
        disc = 1 - mcap / fv if fv > 0 else -1.0  # positiv = Kurs unter fairem Wert
    pb = mcap / _g(cur, "equity") if _g(cur, "equity") > 0 else np.nan
    neg = lambda v: -v if np.isfinite(v) else np.nan  # noqa: E731

    if fin_co:
        cats = {
            "burggraben": _blend([(lin(roe, 0.06, 0.18), 1)]),
            "wachstum": _blend([(lin(rev_g, 0.0, 0.12), 8), (lin(ni_g, 0.0, 0.15), 6), (lin(up, 0.34, 1.0), 6)]),
            "bilanz": _blend([(lin(neg(dil), -0.05, 0.0), 1)]),
            "bewertung": _blend([(lin(ey, 0.04, 0.11), 2), (lin(neg(pb), -2.5, -0.8), 1)]),
        }
    else:
        cats = {
            "burggraben": _blend([(lin(roic, 0.05, 0.25), 12), (lin(gm, 0.20, 0.60), 6), (lin(neg(opm_sd), -0.06, -0.01), 6),
                                  (lin(gpa, 0.10, 0.45), 6), (lin(conv, 0.4, 1.1), 5)]),
            "wachstum": _blend([(lin(rev_g, 0.0, 0.15), 8), (lin(ni_g, 0.0, 0.20), 6), (lin(up, 0.34, 1.0), 6)]),
            "bilanz": _blend([(lin(neg(nd_ebitda), -4.0, -0.5), 8), (lin(cover, 2, 12), 4), (lin(neg(dil), -0.05, 0.0), 3)]),
            "bewertung": _blend([(lin(disc, -0.30, 0.25) if np.isfinite(disc) else (0.0 if np.isfinite(fcf0) else None), 20),
                                 (lin(fcf_yield, 0.01, 0.07), 10)]),
        }
    if cats["burggraben"] is None or cats["bewertung"] is None:
        return None
    # Plausibilität: so etwas gibt es nicht, das sind falsche Währungen oder Aktienzahlen
    if (np.isfinite(fcf_yield) and fcf_yield > 0.6) or (np.isfinite(pb) and pb < 0.03) or (np.isfinite(disc) and disc > 0.98):
        return None
    wsum = sum(CAT_W[c] for c, v in cats.items() if v is not None)
    total = sum(CAT_W[c] * v for c, v in cats.items() if v is not None) / wsum * 100
    return {"score": int(np.clip(round(total), 1, 100)),
            **{c: (None if v is None else int(round(v * 100))) for c, v in cats.items()},
            "roic": _r(roic, 4), "roe": _r(roe, 4), "umsatz_wachstum": _r(rev_g, 4), "fcf_rendite": _r(fcf_yield, 4),
            "abschlag_fair": _r(disc, 4), "kbv": _r(pb, 2), "jahre": int(len(k)), "finanzwert": fin_co,
            "unter_fair_25": bool(np.isfinite(disc) and disc >= 0.25)}


def piotroski(cur: pd.Series, prev: pd.Series) -> int | None:
    """F-Score 0-9 (Piotroski 2000). None, wenn weniger als 7 Punkte prüfbar sind."""
    a0, a1 = _g(prev, "assets"), _g(cur, "assets")
    ni0, ni1, cfo1 = _g(prev, "net"), _g(cur, "net"), _g(cur, "cfo")
    fin = lambda *xs: all(np.isfinite(x) for x in xs)  # noqa: E731
    checks = [
        ni1 > 0 if fin(ni1) else None,
        cfo1 > 0 if fin(cfo1) else None,
        (ni1 / a1 > ni0 / a0) if fin(ni1, ni0, a1, a0) and a0 and a1 else None,
        (cfo1 > ni1) if fin(cfo1, ni1) else None,
        (_g(cur, "lt_debt") / a1 <= _g(prev, "lt_debt") / a0) if fin(_g(cur, "lt_debt"), _g(prev, "lt_debt"), a0, a1) and a0 and a1 else None,
        (_g(cur, "cur_assets") / _g(cur, "cur_liab") > _g(prev, "cur_assets") / _g(prev, "cur_liab"))
        if fin(_g(cur, "cur_assets"), _g(cur, "cur_liab"), _g(prev, "cur_assets"), _g(prev, "cur_liab"))
        and _g(cur, "cur_liab") and _g(prev, "cur_liab") else None,
        (_g(cur, "shares") <= _g(prev, "shares") * 1.005) if fin(_g(cur, "shares"), _g(prev, "shares")) else None,
        (_g(cur, "gross") / _g(cur, "revenue") > _g(prev, "gross") / _g(prev, "revenue"))
        if fin(_g(cur, "gross"), _g(cur, "revenue"), _g(prev, "gross"), _g(prev, "revenue"))
        and _g(cur, "revenue") and _g(prev, "revenue") else None,
        (_g(cur, "revenue") / a1 > _g(prev, "revenue") / a0) if fin(_g(cur, "revenue"), _g(prev, "revenue"), a0, a1) and a0 and a1 else None,
    ]
    known = [c for c in checks if c is not None]
    return int(sum(bool(c) for c in known)) if len(known) >= 7 else None


def altman_z(row: pd.Series, mcap: float, sector: str | None = None, industry: str | None = None) -> float:
    """Altman (1968). Unter 1,81 = Pleitezone. Nicht für Banken, Versicherer, Versorger und Immobilienfirmen."""
    t = f"{sector or ''} {industry or ''}".lower()
    if any(w in t for w in NO_ALTMAN):
        return np.nan
    ta, tl = _g(row, "assets"), _g(row, "liab")
    if not (np.isfinite(ta) and ta > 0 and np.isfinite(tl) and tl > 0):
        return np.nan
    wc = _g(row, "cur_assets") - _g(row, "cur_liab")
    parts = [1.2 * wc / ta, 1.4 * _g(row, "retained") / ta, 3.3 * _g(row, "ebit") / ta, 0.6 * mcap / tl,
             1.0 * _g(row, "revenue") / ta]
    if sum(np.isfinite(x) for x in parts) < 4:
        return np.nan
    return float(np.nansum(parts))


def pruefschicht(fin: pd.DataFrame, asof: pd.Timestamp, price_fin: float, sector=None, industry=None,
                 availability_days: int = 100) -> dict:
    """F-Score und Altman-Z aus dem letzten bekannten Abschluss, dazu Warnzeichen."""
    k = fin[fin.index + pd.Timedelta(days=availability_days) <= asof] if fin is not None and not fin.empty else pd.DataFrame()
    if len(k) < 2:
        return {"f_score": None, "altman_z": None, "warnungen": []}
    cur, prev = k.iloc[-1], k.iloc[-2]
    f = None if is_financial(sector, industry) else piotroski(cur, prev)
    sh = _g(cur, "shares")
    z = altman_z(cur, price_fin * sh, sector, industry) if np.isfinite(sh) and np.isfinite(price_fin) else np.nan
    warn = []
    if np.isfinite(z) and z < 1.81:
        warn.append(f"Altman-Z {z:.1f} (Pleitezone unter 1,8)")
    if f is not None and f <= 2:
        warn.append(f"F-Score {f} von 9 (schwach)")
    return {"f_score": f, "altman_z": _r(z, 2), "warnungen": warn}


# ------------------------------------------------------------------ 6. Insider-Kauf-Cluster (USA)

INSIDER_TAGE, INSIDER_FENSTER, INSIDER_MIN_USD, INSIDER_MIN_PERSONEN = 90, 30, 100_000, 2


def insider_cluster(transaktionen: list[dict], heute: date) -> dict | None:
    """Finnhub /stock/insider-transactions -> jüngster Kauf-Cluster der letzten 90 Tage oder None."""
    kaeufe = []
    for t in transaktionen or []:
        try:
            d = date.fromisoformat(str(t.get("transactionDate"))[:10])
            n, px = float(t.get("change") or 0), float(t.get("transactionPrice") or 0)
        except (TypeError, ValueError):
            continue
        if t.get("transactionCode") == "P" and n > 0 and px > 0 and t.get("name"):
            kaeufe.append({"datum": d, "name": str(t["name"]).strip(), "usd": n * px})
    if not kaeufe:
        return None
    routine = set()
    for name in {k["name"] for k in kaeufe}:
        mine = [k["datum"] for k in kaeufe if k["name"] == name]
        for d in mine:
            if d < heute - timedelta(days=INSIDER_TAGE):
                continue
            if all(any(x.year == d.year - j and x.month == d.month for x in mine) for j in (1, 2, 3)):
                routine.add(name)
    neu = sorted([k for k in kaeufe if k["datum"] >= heute - timedelta(days=INSIDER_TAGE) and k["name"] not in routine],
                 key=lambda k: k["datum"])
    best = None
    for i, a in enumerate(neu):
        fenster = [k for k in neu[i:] if k["datum"] <= a["datum"] + timedelta(days=INSIDER_FENSTER)]
        personen = {k["name"] for k in fenster}
        summe = sum(k["usd"] for k in fenster)
        if len(personen) >= INSIDER_MIN_PERSONEN and summe >= INSIDER_MIN_USD:
            best = {"von": str(a["datum"]), "bis": str(max(k["datum"] for k in fenster)), "personen": len(personen),
                    "usd": round(summe), "namen": sorted(personen)[:5], "routine_ignoriert": len(routine)}
    return best
