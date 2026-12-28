"""Taugen bekannte Regeln für den Handel über Stunden oder Tage? Schreibt `kurz` in rueckschau.json.

Tageskurse: heutige Mitglieder des S&P 500 seit 2005. Signal am Schluss, Kauf zur nächsten Eröffnung, Verkauf zur Eröffnung nach
der festen Haltezeit. Stundenkurse: ein Drittel davon, rund drei Jahre, Kauf zum Schluss der Signalstunde, Verkauf zum Handelsschluss.
`plus` ist der Ertrag je Handel vor Kosten, `mehr` der Unterschied zum Schnitt aller Aktien über genau dieselbe Zeit. Die Spanne
kommt aus gezogenen Monaten (95 %). Nachteil: Nur Firmen, die es heute noch im Index gibt; das schönt `plus`, `mehr` kaum.
Die Regel „sturz“ wird zusätzlich mit anderen Grenzen und Haltezeiten, ohne 2008, 2009 und 2020 und an europäischen Aktien geprüft (eu.pkl).
Aufruf: python scripts/studie_kurz.py d.pkl h.pkl eu.pkl (yfinance-Tabellen Open/High/Low/Close/Volume, Spalten je Kürzel), danach rueckschau_kurz.py
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ZIEL = Path(__file__).resolve().parents[1] / "src/aktien_radar/rueckschau.json"


def messen(roh, mehr, tag, start_zweite, zug=2000):
    """roh und mehr je Handel in %, tag: Datum. Monate werden gezogen, weil Signale am selben Tag zusammenhängen."""
    df = pd.DataFrame({"r": roh, "m": mehr, "t": pd.DatetimeIndex(tag)}).dropna()
    if df.empty:
        return {"n": 0}
    g = df.groupby(df.t.dt.year * 12 + df.t.dt.month).agg(s=("m", "sum"), n=("m", "size")).to_numpy(float)
    z = g[np.random.default_rng(7).integers(0, len(g), (zug, len(g)))].sum(1)
    v = np.percentile(z[:, 0] / z[:, 1], [2.5, 97.5])
    alt = df.t < start_zweite
    return {"n": len(df), "treffer": round(float((df.r > 0).mean() * 100)), "plus": round(float(df.r.mean()), 2), "mehr": round(float(df.m.mean()), 2),
            "von": round(float(v[0]), 2), "bis": round(float(v[1]), 2), "erste": round(float(df.m[alt].mean()), 2), "zweite": round(float(df.m[~alt].mean()), 2),
            "schlecht": round(float(np.percentile(df.r, 5)), 1)}


def tage(d):
    d = d.drop(columns="SPY", level=1, errors="ignore")
    o, h, l, c, v = (d[k].astype("float64") for k in ("Open", "High", "Low", "Close", "Volume"))
    r = c.pct_change(fill_method=None)
    o, c = o.where(o > 0), c.where(c > 0)
    linie, auf = c.rolling(200).mean(), None
    auf = c > linie
    delta = c.diff()
    ewm = lambda x, n: x.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rsi2 = 100 - 100 / (1 + ewm(delta.clip(lower=0), 2) / ewm(-delta.clip(upper=0), 2))
    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    kreuz = macd > macd.ewm(span=9, adjust=False).mean()
    luecke, vmal = o / c.shift(1) - 1, v / v.rolling(50).mean().shift(1)
    m20 = c.rolling(20).mean()
    neu = lambda x: x & ~x.shift(1, fill_value=False)
    regeln = {
        "ueberverkauft": (neu((rsi2 < 10) & auf), 5),
        "sturz": (neu((c / c.shift(5) - 1 < -.10) & auf), 5),
        "drei": (neu((r < 0) & (r.shift(1) < 0) & (r.shift(2) < 0) & auf), 3),
        "ausbruch": (neu((c > h.rolling(20).max().shift(1)) & auf), 10),
        "luecke": ((luecke > .04) & (vmal > 2) & (c > o), 10),
        "schnitt": (neu((l <= m20) & (c > m20) & auf & (m20 > m20.shift(10))), 5),
        "macd": (neu(kreuz) & auf, 10),
    }
    aus = {}
    for k, (sig, n) in regeln.items():
        e = (o.shift(-1 - n) / o.shift(-1) - 1) * 100
        e = e.where(e.abs() < 100)
        mehr = e.sub(e.mean(axis=1), axis=0)
        t, a = np.nonzero((sig & linie.notna() & e.notna()).to_numpy())
        aus[k] = {**messen(e.to_numpy()[t, a], mehr.to_numpy()[t, a], c.index[t], pd.Timestamp("2016-01-01")), "tage": n}
    nacht, tagsueber = (o / c.shift(1) - 1) * 100, (c / o - 1) * 100
    teil = {k: round(float(x.where(x.abs() < 50).mean(axis=1).mean()), 3) for k, x in (("nacht", nacht), ("tag", tagsueber))}
    return aus, teil


def stunden(d):
    d = d.drop(columns=["SPY", "QQQ"], level=1, errors="ignore")
    d = d[[t.minute == 30 for t in d.index]]
    tag = pd.Series(d.index.date, index=d.index)
    voll = tag.map(tag.value_counts()) == 7  # nur ganze Handelstage
    d, tag = d[voll], tag[voll]
    form = lambda x: x.to_numpy(float).reshape(-1, 7, x.shape[1])
    h, l, c, v = (form(d[k]) for k in ("High", "Low", "Close", "Volume"))
    datum = pd.DatetimeIndex(tag.to_numpy()[::7])
    preis = (h + l + c) / 3
    with np.errstate(all="ignore"):
        vwap = np.nancumsum(preis * v, 1) / np.nancumsum(v, 1)
        rest = (c[:, -1:, :] / c - 1) * 100  # vom Schluss jeder Stunde bis Handelsschluss
    mitte = np.nanmean(rest, axis=2, keepdims=True)
    ueber = c > vwap
    sig = {"eroeffnung": c > h[:, :1, :], "vwap": np.zeros_like(ueber)}
    sig["eroeffnung"][:, 0] = False
    sig["vwap"][:, 2:] = ueber[:, 2:] & ~ueber[:, 1:-1] & ueber[:, :1]  # Tag beginnt darüber, fällt darunter, schließt wieder darüber
    aus, halb = {}, datum[len(datum) // 2]
    for k, s in sig.items():
        s = s & np.isfinite(rest) & np.isfinite(vwap)
        s[:, 5:] = False
        s &= np.cumsum(s, 1) == 1  # nur das erste Signal am Tag
        t, i, a = np.nonzero(s)
        aus[k] = {**messen(rest[t, i, a], (rest - mitte)[t, i, a], datum[t], halb), "tage": 0}
    return aus, [str(datum[0].date()), str(datum[-1].date())]


def sturz(d):
    d = d.drop(columns="SPY", level=1, errors="ignore")
    o, c = d["Open"].astype("float64"), d["Close"].astype("float64")
    o, c = o.where(o > 0), c.where(c > 0).ffill(limit=5)
    linie, fall, jahr = c.rolling(200).mean(), c / c.shift(5) - 1, c.index.year
    kw = pd.Series(c.index.to_period("W"), index=c.index)
    letzter = (kw != kw.shift(-1)).to_numpy()[:, None]  # letzter Handelstag der Woche: So sieht die Seite die Kurse

    def lauf(grenze=-.10, n=5, ohne=(), auf=True, woche=False):
        s = (fall < grenze) & ((c > linie) if auf else (c < linie))
        e = (o.shift(-1 - n) / o.shift(-1) - 1) * 100
        e = e.where(e.abs() < 100)
        mehr = e.sub(e.mean(axis=1), axis=0)
        s = (s & letzter if woche else s & ~s.shift(1, fill_value=False)) & e.notna() & linie.notna() & ~np.isin(jahr, ohne)[:, None]
        t, a = np.nonzero(s.to_numpy())
        x = messen(e.to_numpy()[t, a], mehr.to_numpy()[t, a], c.index[t], pd.Timestamp("2016-01-01"))
        je = pd.Series(mehr.to_numpy()[t, a]).groupby(jahr[t]).mean()
        x["jahre"] = [int((je > 0).sum()), len(je)]
        return x

    return {"grund": lauf(), "woche": lauf(woche=True), "grenzen": {str(int(-g * 100)): lauf(g) for g in (-.06, -.08, -.12, -.15)}, "tage": {str(n): lauf(n=n) for n in (1, 3, 10, 20)},
            "ohne_krise": lauf(ohne=(2008, 2009, 2020)), "abwaerts": lauf(auf=False)}


def main():
    d, h = (pd.read_pickle(p) for p in sys.argv[1:3])
    eu = pd.read_pickle(sys.argv[3])
    a, teil = tage(d)
    b, zeit = stunden(h)
    erg = {"stand": str(d.index[-1].date()), "von": int(d.index[0].year), "firmen": int(d["Close"].shape[1] - 1), "regeln": {**a, **b}, "stunden": zeit, **teil, "sturz": {"us": sturz(d), "eu": sturz(eu), "eu_firmen": int(eu["Close"].shape[1] - 1)}}
    j = json.loads(ZIEL.read_text(encoding="utf-8"))
    j["kurz"] = erg
    if "--zeigen" not in sys.argv:
        ZIEL.write_text(json.dumps(j, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    for k, x in erg["regeln"].items():
        print(f"{k:14}", x)
    print({k: x for k, x in erg.items() if k not in ("regeln", "sturz")})
    print({k: (x["mehr"], x["von"], x["bis"], x["jahre"]) for k, x in (("us", erg["sturz"]["us"]["grund"]), ("eu", erg["sturz"]["eu"]["grund"]))})


if __name__ == "__main__":
    main()
