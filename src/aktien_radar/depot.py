"""Top-5-Depot: Was wäre, wenn man ab dem 8.12.2026 jeweils die Top 5 der Rangliste gekauft hätte?
Aufruf: python -m aktien_radar.depot (rechnet nur mit Kursen, keine KI-Kosten)

Ein virtuelles Depot (Paper-Depot, kein echtes Geld) je Markt und Anlageprofil:
- Start fest am 8.12.2026 mit 10.000 €, gleich auf die Top 5 verteilt. Die Top 5 sind die ersten fünf der
  Briefing-Liste (Rangfolge des Profils, höchstens 2 bzw. 3 Werte je Sektor, ohne Werte mit großen Datenlücken).
- Bei jedem Lauf (heute montags, dazu auf Zuruf) wird auf die neuen Top 5 umgestellt: Wer herausfällt, wird
  verkauft; das Geld geht zu gleichen Teilen an die Neueinsteiger. Werte, die bleiben, werden nicht nachgekauft
  oder gekürzt (spart Gebühren; sie können dadurch über oder unter 20 % liegen).
- Gekauft und verkauft wird zum Schlusskurs des Lauftags. Der Lauf startet vor Börsenbeginn und kennt nur die
  Kurse bis zum Vortag: kein Blick in die Zukunft. Der Kauf erscheint deshalb erst beim nächsten Lauf in der Kurve.
- Kosten je Order: 1 € Gebühr plus Spread und Kursabweichung je Markt (SPREAD_BPS). Vor Steuern.
- Alles in Euro (so, wie ein Anleger in Euro es erlebt), Kurse inklusive Dividenden (dividendenbereinigt).
- Zweite Variante „mit Kasse-Regel“: Liegt der gleichgewichtete Markt am letzten Handelstag vor dem Lauf unter
  seiner 200-Tage-Linie (Regel der Momentum-Rotation), wird alles verkauft und Kasse gehalten (0 % Zins),
  bis ein Lauf wieder ein positives Regime sieht.
- Vergleich: ein Index bzw. Index-ETF je Markt (BENCHMARKS), einmal gekauft und gehalten, ohne Kosten.

Festgeschrieben werden nur die Eingaben (Kaufliste und Regime je Lauf, Tabelle depot_signale). Die Kurve wird bei
jedem Lauf aus diesen Listen und frischen Kursen neu gerechnet; so stört es nicht, wenn Yahoo nach einer
Dividende die alten Kurse neu bereinigt. Ein Rückblick vor dem 8.12.2026 ist bewusst nicht enthalten: Die
Kennzahlen von damals sind nicht gespeichert, ein Rückrechnen mit heutigen Kennzahlen wäre ein Blick in die Zukunft.
"""

from __future__ import annotations

import json
import logging
import math
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

from . import db
from .collect import setup_logging
from .config import DATA_DIR, MARKETS
from .factors import PROFILES, fix_unit_jumps

log = logging.getLogger("aktien_radar")
WEB_PATH = DATA_DIR / "web" / "depot.json"

START = date(2026, 12, 8)      # fest: erster Kauf zum Schlusskurs dieses Tages
TOP_N = 5
STARTWERT = 10_000.0           # € je Depot
GEBUEHR_EUR = 1.0              # je Order (Neobroker-Niveau)
SPREAD_BPS = {"DE": 10, "EU": 15, "US": 15, "INT": 25}  # Spread + Kursabweichung je Kauf bzw. Verkauf
REGIME_MAX_ALTER = 7           # Regime älter als so viele Tage vor dem Lauf gilt als unbekannt
MIN_TAGE_STATISTIK = 20        # erst ab so vielen Handelstagen Schwankung, t-Wert und „Jahre nötig“
ZIEL_VORSPRUNG = 0.03          # für „Jahre nötig“: 3 % Vorsprung pro Jahr nachweisen (t = 2)
VARIANTEN = {"voll": "immer investiert", "regel": "mit Kasse-Regel"}

# Vergleich je Markt: Symbol -> Handelswährung. Mehrere Symbole = gleiche Teile, gekauft und gehalten.
BENCHMARKS: dict[str, dict] = {
    "DE": {"label": "DAX", "text": "DAX (Performance-Index, mit Dividenden). Das Radar wählt auch aus MDAX und SDAX.",
           "symbole": {"^GDAXI": "EUR"}},
    "EU": {"label": "STOXX Europe 600", "text": "iShares STOXX Europe 600 (EXSA, mit Dividenden). Enthält anders als "
           "der Radar-Markt Europa auch deutsche Werte.", "symbole": {"EXSA.DE": "EUR"}},
    "US": {"label": "S&P 500", "text": "S&P 500 über den ETF SPY (mit Dividenden), in Euro umgerechnet.",
           "symbole": {"SPY": "USD"}},
    "INT": {"label": "Kanada/Australien/Hongkong", "text": "Je ein Drittel iShares MSCI Canada, Australia und Hong Kong "
            "(EWC, EWA, EWH, mit Dividenden), in Euro umgerechnet.", "symbole": {"EWC": "USD", "EWA": "USD", "EWH": "USD"}},
}


# ------------------------------------------------------------------ Kauflisten festschreiben

def top_liste(today: pd.DataFrame, market: str, profil: str, n: int = TOP_N) -> list[str]:
    """Die ersten n der Briefing-Liste eines Profils in einem Markt (Sektordeckel, ohne große Datenlücken)."""
    from .briefing import MAX_LUECKEN, profile_top

    ok = today[(today["market"] == market) & (today["daten_luecken"] < MAX_LUECKEN)]
    if PROFILES[profil]["rang"] not in ok or ok[PROFILES[profil]["rang"]].isna().all():
        return []
    return list(profile_top(ok, profil, n)["ticker"])


def regime_vor(conn, market: str, datum: str) -> tuple[int | None, str | None]:
    """Marktregime am letzten Handelstag vor datum (1 über, 0 unter der 200-Tage-Linie, None unbekannt)."""
    row = conn.execute("SELECT datum, ueber_200 FROM markt_regime WHERE market=? AND datum<? ORDER BY datum DESC LIMIT 1",
                       (market, datum)).fetchone()
    if not row:
        return None, None
    if date.fromisoformat(row["datum"]) < date.fromisoformat(datum) - timedelta(days=REGIME_MAX_ALTER):
        return None, row["datum"]
    return int(row["ueber_200"]), row["datum"]


def signale_aktualisieren(conn, heute: date | None = None) -> int:
    """Legt für jeden Ranking-Tag ab START die Kaufliste je Markt und Profil an. Ein schon angelegter Tag bleibt,
    wie er ist; nur am Lauftag selbst darf ein zweiter Lauf ihn ersetzen (der Kauf zum Schlusskurs steht noch aus).
    Fehlende Tage ab START werden aus der gespeicherten Rangliste dieses Tages nachgetragen (kein Blick in die
    Zukunft: die Rangliste war damals schon so gespeichert)."""
    heute = heute or date.today()
    tage = [r["datum"] for r in conn.execute("SELECT DISTINCT datum FROM rankings WHERE datum>=? ORDER BY datum",
                                             (START.isoformat(),))]
    vorhanden = {(r["datum"], r["profil"], r["market"]) for r in conn.execute("SELECT datum, profil, market FROM depot_signale")}
    neu = 0
    for d in tage:
        if date.fromisoformat(d) > heute:
            continue
        df = None
        for market in MARKETS:
            for profil in PROFILES:
                if (d, profil, market) in vorhanden and d != heute.isoformat():
                    continue
                if df is None:
                    df = pd.read_sql_query("SELECT * FROM rankings WHERE datum=?", conn, params=(d,))
                tickers = top_liste(df, market, profil)
                if not tickers:
                    continue
                reg, reg_stand = regime_vor(conn, market, d)
                conn.execute("INSERT OR REPLACE INTO depot_signale(datum, profil, market, tickers, regime, regime_stand, "
                             "erstellt) VALUES (?,?,?,?,?,?,?)",
                             (d, profil, market, ",".join(tickers), reg, reg_stand,
                              datetime.now(timezone.utc).isoformat(timespec="seconds")))
                neu += 1
    return neu


def signale_laden(conn) -> pd.DataFrame:
    return pd.read_sql_query("SELECT * FROM depot_signale ORDER BY datum", conn)


# ------------------------------------------------------------------ Kurse

def symbol(ticker: str, market: str) -> str:
    from .sources import yahoo
    return yahoo.yahoo_symbol(ticker, market)


def waehrung(ticker: str, market: str) -> str:
    from .sektoren import waehrung as w
    return w(ticker, market)


def bereinigen(roh: pd.DataFrame, bis: date) -> pd.DataFrame:
    """Nur abgeschlossene Handelstage vor dem Lauftag (der laufende Tag hätte einen Zwischenkurs),
    Pence/Pfund-Sprünge repariert, Tage ohne jeden Kurs entfernt."""
    if roh.empty:
        return roh
    p = roh.copy()
    p.index = pd.to_datetime(p.index)
    if getattr(p.index, "tz", None) is not None:
        p.index = p.index.tz_localize(None)
    p.index = p.index.normalize()
    p = p[~p.index.duplicated(keep="last")].sort_index()
    p = p[p.index < pd.Timestamp(bis)]
    out = {}
    for c in p.columns:
        s = pd.to_numeric(p[c], errors="coerce").dropna()
        s = s[s > 0]
        if len(s):
            out[c] = fix_unit_jumps(s) if len(s) > 1 else s
    return pd.DataFrame(out).reindex(p.index).dropna(how="all")


def in_euro(kurse: pd.DataFrame, waehrungen: dict[str, str], fx: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Kurse in Euro. fx: Einheiten der Fremdwährung je 1 Euro (Spalte = Währung). Gibt auch die Währungen zurück,
    für die kein Kurs da war (diese Werte bleiben unumgerechnet; die Seite sagt das dazu)."""
    out, fehlt = kurse.copy(), set()
    if fx is not None and not fx.empty:
        fx = fx.copy()
        fx.index = pd.to_datetime(fx.index).normalize()
        fx = fx[~fx.index.duplicated(keep="last")].sort_index()
    for c in kurse.columns:
        cur = waehrungen.get(c, "EUR")
        if cur == "EUR":
            continue
        if fx is None or fx.empty or cur not in fx:
            fehlt.add(cur)
            continue
        f = fx[cur].reindex(fx.index.union(kurse.index)).ffill().reindex(kurse.index).bfill()
        out[c] = kurse[c] / f
    return out, sorted(fehlt)


# ------------------------------------------------------------------ Simulation (rein, ohne Netzwerk)

@dataclass
class Ergebnis:
    werte: pd.Series                       # Depotwert in € je Handelstag ab dem ersten Kauf
    wechsel: list[dict] = field(default_factory=list)
    bestand: dict[str, dict] = field(default_factory=dict)  # Ticker -> {wert, kauf_datum, kauf_wert}
    kasse: float = 0.0
    kosten: float = 0.0
    orders: int = 0
    umsatz_verkauf: float = 0.0
    in_kasse: bool = False
    offen: dict | None = None              # Kaufliste, deren Kauftag noch keinen Schlusskurs hat


def simulieren(signale: list[dict], kurse: pd.DataFrame, variante: str = "voll", spread_bps: float = 10.0,
               gebuehr: float = GEBUEHR_EUR, startwert: float = STARTWERT) -> Ergebnis:
    """signale: [{"datum": "JJJJ-MM-TT", "tickers": [...], "regime": 1/0/None}] aufsteigend. kurse: Euro-Kurse
    (Handelstage x Ticker), nur abgeschlossene Tage. Gekauft/verkauft wird zum Schlusskurs des ersten Handelstags
    ab dem Signaltag. Variante "regel": bei regime 0 alles in Kasse; unbekanntes Regime ändert nichts an der Regel
    (investiert bleiben bzw. investieren)."""
    spread = spread_bps / 10_000
    tage = kurse.index
    F = kurse.ffill(limit=5)
    ausfuehrung: dict[pd.Timestamp, dict] = {}
    offen = None
    for s in signale:
        d = pd.Timestamp(s["datum"])
        pos = tage.searchsorted(d)
        if pos >= len(tage):
            offen = s  # Kauftag noch ohne Schlusskurs: erscheint beim nächsten Lauf
            continue
        ausfuehrung[tage[pos]] = s  # mehrere Läufe vor demselben Handelstag: der letzte gilt
    res = Ergebnis(werte=pd.Series(dtype=float), offen=offen, kasse=startwert)
    if not ausfuehrung:
        return res
    erster = min(ausfuehrung)
    werte, vorher = {}, None
    bestand: dict[str, dict] = {}
    for t in tage[tage.searchsorted(erster):]:
        if vorher is not None:  # Kursentwicklung seit dem Vortag
            for x, b in bestand.items():
                p0, p1 = F.at[vorher, x], F.at[t, x]
                if pd.notna(p0) and pd.notna(p1) and p0 > 0:
                    b["wert"] *= p1 / p0
        if t in ausfuehrung:
            s = ausfuehrung[t]
            regime_neg = variante == "regel" and s.get("regime") == 0
            ziel = [] if regime_neg else [x for x in s["tickers"] if x in F and pd.notna(F.at[t, x])]
            ohne_kurs = [] if regime_neg else [x for x in s["tickers"] if x not in ziel]
            verkauf = [x for x in bestand if x not in ziel]
            kauf = [x for x in ziel if x not in bestand]
            kosten = 0.0
            for x in verkauf:
                v = bestand.pop(x)["wert"]
                k = v * spread + gebuehr
                res.kasse += v - k
                kosten += k
                res.umsatz_verkauf += v
                res.orders += 1
            if kauf and res.kasse > gebuehr * len(kauf):
                je = res.kasse / len(kauf)
                for x in kauf:
                    k = je * spread + gebuehr
                    bestand[x] = {"wert": je - k, "kauf_datum": str(t.date()), "kauf_wert": je - k}
                    kosten += k
                    res.orders += 1
                res.kasse = 0.0
            res.kosten += kosten
            res.in_kasse = not bestand
            res.wechsel.append({"datum": s["datum"], "ausgefuehrt": str(t.date()), "verkauf": verkauf, "kauf": kauf,
                                "regime": s.get("regime"), "kasse": regime_neg, "kosten": round(kosten, 2),
                                "ohne_kurs": ohne_kurs})
        werte[t] = sum(b["wert"] for b in bestand.values()) + res.kasse
        vorher = t
    res.werte = pd.Series(werte, dtype=float)
    res.bestand = bestand
    return res


def benchmark_reihe(kurse: pd.DataFrame, ab: pd.Timestamp, index: pd.DatetimeIndex, startwert: float = STARTWERT) -> pd.Series:
    """Gleiche Teile der Vergleichswerte, am Tag ab gekauft und gehalten, ohne Kosten; auf index ausgerichtet."""
    if kurse.empty or ab is None:
        return pd.Series(dtype=float)
    k = kurse.reindex(kurse.index.union(index)).ffill(limit=5).reindex(index)
    k = k.loc[ab:]
    basis = k.iloc[0]
    teile = [k[c] / basis[c] for c in k.columns if pd.notna(basis[c]) and basis[c] > 0]
    if not teile:
        return pd.Series(dtype=float)
    return pd.concat(teile, axis=1).mean(axis=1) * startwert


def max_rueckgang(werte: pd.Series) -> float | None:
    if werte is None or len(werte) < 2:
        return None
    return float((werte / werte.cummax() - 1).min())


def kennzahlen(werte: pd.Series, bench: pd.Series, res: Ergebnis, startwert: float = STARTWERT) -> dict:
    """Rendite, Vergleich, Rückgang, Kosten und, ab MIN_TAGE_STATISTIK Handelstagen, wie aussagekräftig das ist."""
    if werte.empty:
        return {"tage": 0}
    tage = len(werte) - 1
    r = float(werte.iloc[-1] / startwert - 1)
    out = {"tage": tage, "wert": round(float(werte.iloc[-1]), 2), "rendite": r, "max_dd": max_rueckgang(werte),
           "kosten": round(res.kosten, 2), "kosten_pct": res.kosten / startwert, "orders": res.orders,
           "umschlag": res.umsatz_verkauf / float(werte.mean()) if len(werte) else 0.0}
    if bench is not None and len(bench.dropna()) >= 1:
        b = bench.dropna()
        out["bench_rendite"] = float(b.iloc[-1] / b.iloc[0] - 1)
        out["bench_max_dd"] = max_rueckgang(b)
        out["vorsprung"] = r - out["bench_rendite"]
    if tage >= MIN_TAGE_STATISTIK:
        tr = werte.pct_change().dropna()
        out["vol_pa"] = float(tr.std() * math.sqrt(252))
        if bench is not None and len(bench.dropna()) > MIN_TAGE_STATISTIK:
            ex = (tr - bench.reindex(werte.index).ffill().pct_change()).dropna()
            if len(ex) > 2 and ex.std() > 0:
                te = float(ex.std() * math.sqrt(252))
                out["te_pa"] = te
                out["t_wert"] = float(ex.mean() / ex.std() * math.sqrt(len(ex)))
                out["jahre_noetig"] = (2 * te / ZIEL_VORSPRUNG) ** 2  # t = 2 bei 3 % Vorsprung pro Jahr
    return out


def _f(v, n=4):
    return None if v is None or (isinstance(v, float) and not math.isfinite(v)) else round(float(v), n)


def _basis100(s: pd.Series, index: pd.DatetimeIndex) -> list:
    if s is None or s.empty:
        return [None] * len(index)
    x = s.reindex(index) / STARTWERT * 100
    return [None if pd.isna(v) else round(float(v), 2) for v in x]


# ------------------------------------------------------------------ Lauf

def berechnen(signale: pd.DataFrame, kurse_eur: pd.DataFrame, bench_eur: dict[str, pd.DataFrame],
              namen: dict[tuple[str, str], str], heute: date) -> dict:
    """Alle Depots aus festen Kauflisten und Euro-Kursen (Spalten = "Markt:Ticker", denn dasselbe Kürzel gibt es in
    zwei Märkten, z. B. MRK = Merck KGaA und Merck & Co; Benchmarks je Markt getrennt).
    Ergebnis im Format von data/web/depot.json."""
    maerkte: dict[str, dict] = {}
    for market in MARKETS:
        sig_m = signale[signale["market"] == market]
        if sig_m.empty:
            continue
        tick = sorted({t for ts in sig_m["tickers"] for t in ts.split(",")})
        k = kurse_eur.reindex(columns=[f"{market}:{t}" for t in tick if f"{market}:{t}" in kurse_eur.columns])
        k.columns = [c.split(":", 1)[1] for c in k.columns]
        b = bench_eur.get(market, pd.DataFrame())
        kal = k.dropna(how="all").index.union(b.dropna(how="all").index) if not b.empty else k.dropna(how="all").index
        k = k.reindex(kal)
        profile, erster_tag = {}, None
        for profil in PROFILES:
            sp = sig_m[sig_m["profil"] == profil]
            if sp.empty:
                continue
            liste = [{"datum": r.datum, "tickers": r.tickers.split(","),
                      "regime": None if pd.isna(r.regime) else int(r.regime),
                      "regime_stand": r.regime_stand if isinstance(r.regime_stand, str) else None} for r in sp.itertuples()]
            teil = {}
            for var in VARIANTEN:
                res = simulieren(liste, k, var, SPREAD_BPS.get(market, 15))
                if not res.werte.empty:
                    erster_tag = res.werte.index[0] if erster_tag is None else min(erster_tag, res.werte.index[0])
                teil[var] = res
            profile[profil] = (liste, teil)
        if not profile:
            continue
        index = kal[kal >= erster_tag] if erster_tag is not None else pd.DatetimeIndex([])
        bench = benchmark_reihe(b, erster_tag, index) if erster_tag is not None else pd.Series(dtype=float)
        out_p = {}
        for profil, (liste, teil) in profile.items():
            voll = teil["voll"]
            gesamt = sum(x["wert"] for x in voll.bestand.values()) + voll.kasse
            bestand = []
            for x, pos in sorted(voll.bestand.items(), key=lambda kv: -kv[1]["wert"]):
                bestand.append({"t": x, "n": namen.get((x, market), x), "seit": pos["kauf_datum"],
                                "gewicht": _f(pos["wert"] / gesamt if gesamt else None),
                                "rendite": _f(pos["wert"] / pos["kauf_wert"] - 1 if pos["kauf_wert"] else None),
                                "kurs_alt": _kurs_alt(k, x)})
            letzte = liste[-1]
            out_p[profil] = {
                "varianten": {var: {"w": _basis100(teil[var].werte, index),
                                    **{a: _f(v) if isinstance(v, float) else v
                                       for a, v in kennzahlen(teil[var].werte, bench, teil[var]).items()},
                                    "in_kasse": teil[var].in_kasse, "kasse": round(teil[var].kasse, 2)}
                              for var in VARIANTEN},
                "bestand": bestand,
                "wechsel": [{**w, "verkauf": [[t, namen.get((t, market), t)] for t in w["verkauf"]],
                             "kauf": [[t, namen.get((t, market), t)] for t in w["kauf"]]}
                            for w in teil["voll"].wechsel],
                "wechsel_regel": [{"datum": w["datum"], "kasse": w["kasse"], "regime": w["regime"]} for w in teil["regel"].wechsel],
                "offen": ({"datum": voll.offen["datum"], "regime": voll.offen.get("regime"),
                           "tickers": [[t, namen.get((t, market), t)] for t in voll.offen["tickers"]]}
                          if voll.offen else None),
                "liste": {"datum": letzte["datum"], "regime": letzte.get("regime"), "regime_stand": letzte.get("regime_stand"),
                          "tickers": [[t, namen.get((t, market), t)] for t in letzte["tickers"]]},
            }
        maerkte[market] = {
            "d": [str(t.date()) for t in index],
            "bench": _basis100(bench, index),
            "benchmark": {"label": BENCHMARKS[market]["label"], "text": BENCHMARKS[market]["text"],
                          "rendite": _f(float(bench.iloc[-1] / bench.iloc[0] - 1)) if len(bench.dropna()) else None,
                          "max_dd": _f(max_rueckgang(bench.dropna()))},
            "spread_bps": SPREAD_BPS.get(market, 15),
            "profile": out_p,
        }
    stand = max((m["d"][-1] for m in maerkte.values() if m["d"]), default=None)
    return {"erstellt": heute.isoformat(), "start": START.isoformat(), "kurs_stand": stand,
            "annahmen": {"startwert": STARTWERT, "top_n": TOP_N, "gebuehr_eur": GEBUEHR_EUR, "spread_bps": SPREAD_BPS,
                         "min_tage_statistik": MIN_TAGE_STATISTIK, "ziel_vorsprung": ZIEL_VORSPRUNG},
            "maerkte": maerkte}


def _kurs_alt(k: pd.DataFrame, x: str) -> str | None:
    """Letzter echter Kurs, wenn er mehr als 7 Tage vor dem letzten Handelstag liegt (Handel ausgesetzt, Übernahme)."""
    if x not in k or k[x].dropna().empty or k.empty:
        return None
    letzter = k[x].last_valid_index()
    return str(letzter.date()) if letzter < k.index[-1] - pd.Timedelta(days=7) else None


def kurse_laden(signale: pd.DataFrame, heute: date) -> tuple[pd.DataFrame, dict[str, pd.DataFrame], list[str]]:
    """Euro-Kurse aller Werte, die je in einem Depot waren, und der Vergleichswerte. Nur ein paar Dutzend Symbole."""
    from .sources import yahoo

    ab = START - timedelta(days=10)
    paare = sorted({(t, m) for m, ts in zip(signale["market"], signale["tickers"]) for t in ts.split(",")})
    sym = {symbol(t, m): (t, m) for t, m in paare}
    bsym = {s: (m, cur) for m, b in BENCHMARKS.items() for s, cur in b["symbole"].items()}
    roh = yahoo.fetch_prices(list(sym) + list(bsym), start=ab)
    roh = bereinigen(roh, heute)
    cur = {s: waehrung(t, m) for s, (t, m) in sym.items()} | {s: c for s, (m, c) in bsym.items()}
    codes = sorted({c for c in cur.values() if c != "EUR"})
    fx = yahoo.fetch_fx_history(codes, ab) if codes else pd.DataFrame()
    eur, fehlt = in_euro(roh, cur, fx)
    aktien = eur[[s for s in sym if s in eur]].rename(columns={s: f"{sym[s][1]}:{sym[s][0]}" for s in sym})
    bench = {m: eur[[s for s, (mm, _) in bsym.items() if mm == m and s in eur]] for m in BENCHMARKS}
    fehlen = sorted({sym[s][0] for s in sym if s not in eur})
    if fehlen:
        log.warning("Depot: keine Kurse für %s", ", ".join(fehlen))
    if fehlt:
        log.warning("Depot: Wechselkurs fehlt für %s, diese Werte unumgerechnet", ", ".join(fehlt))
    return aktien, bench, fehlt


def stand_speichern(conn, lauf: str, daten: dict) -> None:
    rows = []
    for market, m in daten["maerkte"].items():
        for profil, p in m["profile"].items():
            for var, v in p["varianten"].items():
                rows.append((lauf, market, profil, var, m["d"][-1] if m["d"] else None, v.get("tage"), v.get("wert"),
                             v.get("rendite"), v.get("bench_rendite"), v.get("max_dd"), v.get("kosten"), v.get("orders")))
    conn.executemany("INSERT OR REPLACE INTO depot_stand(lauf, market, profil, variante, kurs_stand, tage, wert, rendite, "
                     "bench_rendite, max_dd, kosten, orders) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)


def run(heute: date | None = None) -> int:
    from .universe import load_universe

    heute = heute or date.today()
    with db.connect() as conn:
        neu = signale_aktualisieren(conn, heute)
        signale = signale_laden(conn)
    if signale.empty:
        log.info("Depot: noch keine Rangliste ab %s", START.isoformat())
        return 0
    log.info("Depot: %d Kauflisten neu, %d Läufe seit %s", neu, signale["datum"].nunique(), START.isoformat())
    kurse, bench, ohne_fx = kurse_laden(signale, heute)
    namen = {(u["ticker"], u["market"]): u["name"] for u in load_universe()}
    daten = berechnen(signale, kurse, bench, namen, heute)
    daten["ohne_fx"] = ohne_fx
    with db.connect() as conn:
        stand_speichern(conn, datetime.now(timezone.utc).isoformat(timespec="seconds"), daten)
    WEB_PATH.parent.mkdir(parents=True, exist_ok=True)
    WEB_PATH.write_text(json.dumps(daten, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    log.info("Depot: Kurse bis %s, %s", daten["kurs_stand"], ", ".join(
        f"{m} {p} {_pct(v['varianten']['voll'].get('rendite'))}" for m, x in daten["maerkte"].items()
        for p, v in x["profile"].items()))
    return 0


# ------------------------------------------------------------------ Briefing

def _pct(v, n=1) -> str:
    return "–" if v is None else f"{v * 100:+.{n}f} %".replace(".", ",")


def briefing_lines(profil: str) -> list[str]:
    """Abschnitt fürs Briefing aus data/web/depot.json (leer, wenn es die Datei noch nicht gibt)."""
    if not WEB_PATH.exists():
        return []
    try:
        d = json.loads(WEB_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    start = date.fromisoformat(d["start"]).strftime("%d.%m.%Y")
    lines = [f"## Top-5-Depot (Paper-Depot seit {start}, Kurse bis {d.get('kurs_stand') or '–'})", "",
             f"Virtuell je 10.000 €, Top 5 des Profils je Markt, Umstellung bei jedem Lauf zum Schlusskurs, "
             f"Kosten 1 € je Order plus Spread, in Euro, vor Steuern. Kurze Laufzeit: statistisch nicht aussagekräftig.", "",
             "| Markt | Profil | Depot | mit Kasse-Regel | Vergleich | Vorsprung | max. Rückgang | Orders | Handelstage |",
             "|---|---|---|---|---|---|---|---|---|"]
    for market, m in d["maerkte"].items():
        for p in PROFILES:
            x = m["profile"].get(p)
            if not x:
                continue
            v, r = x["varianten"]["voll"], x["varianten"]["regel"]
            lines.append(f"| {MARKETS[market]} | {PROFILES[p]['label']}{' (Briefing)' if p == profil else ''} | "
                         f"{_pct(v.get('rendite'))} | {_pct(r.get('rendite'))}{' (Kasse)' if r.get('in_kasse') else ''} | "
                         f"{m['benchmark']['label']} {_pct(v.get('bench_rendite'))} | {_pct(v.get('vorsprung'))} | "
                         f"{_pct(v.get('max_dd'))} | {v.get('orders', 0)} | {v.get('tage', 0)} |")
    lines.append("")
    for market, m in d["maerkte"].items():
        x = m["profile"].get(profil)
        if not x:
            continue
        reg = x["liste"].get("regime")
        reg_txt = "über" if reg == 1 else "unter" if reg == 0 else "unbekannt, bezogen auf"
        teile = [f"{n} ({t})" for t, n in x["liste"]["tickers"]]
        lines.append(f"- {MARKETS[market]}, Kaufliste vom {x['liste']['datum']}: {', '.join(teile)}. "
                     f"Markt {reg_txt} der 200-Tage-Linie.")
        if x["wechsel"]:
            w = x["wechsel"][-1]
            if w["verkauf"] or w["kauf"]:
                lines.append(f"  Letzter Wechsel {w['ausgefuehrt']}: raus {', '.join(t for t, _ in w['verkauf']) or '–'}, "
                             f"rein {', '.join(t for t, _ in w['kauf']) or '–'}.")
    lines.append("")
    return lines


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
