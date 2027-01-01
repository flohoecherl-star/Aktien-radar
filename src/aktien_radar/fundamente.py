"""Zusätzliche Kennzahlen aus den Yahoo-Jahresabschlüssen und Kursverläufe für die Ranglisten-Seite.

Gerechnet wird für alle Aktien gleich. Ab wann ein Wert gut oder schlecht ist, entscheidet allein der private
Speicher der Seite; dieses Modul kennt keine Schwellen. Nichts davon ändert Score, Rang, Depot oder Briefing.
"""

from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from . import db, dividenden
from .sources import yahoo
from .sources.yahoo import yahoo_symbol

log = logging.getLogger("aktien_radar")

FELDER = ("OperatingRevenue", "TotalRevenue", "NetIncome", "EBIT", "OperatingIncome", "GrossProfit", "CostOfRevenue", "TotalAssets",
          "CurrentAssets", "CurrentLiabilities", "LongTermDebt", "OperatingCashFlow", "FreeCashFlow",
          "OrdinarySharesNumber", "InvestedCapital", "CashCashEquivalentsAndShortTermInvestments",
          "CashAndCashEquivalents",
          # nur für „Wie echt ist der Gewinn?“ (gewinnqualitaet.py)
          "StockBasedCompensation", "AccountsReceivable", "Inventory", "Goodwill", "InterestExpense")
STEUERFAKTOR = 0.75        # Teil der Definition: ROIC = operatives Ergebnis × 0,75 / eingesetztes Kapital ohne Bargeld
UEBER = 999.0              # Nenner nicht positiv: die Seite zeigt „über 100 %“ bzw. „auffällig“
AKTIEN_SPIEL = 1.002       # F-Score: bis 0,2 % mehr Aktien (Rundung, Mitarbeiteraktien) zählt nicht als Ausgabe
NEU_NACH_TAGEN = 90
FORMAT_AB = "2026-12-31"  # davor geholte Abschlüsse kennen Mitarbeiteraktien, offene Rechnungen, Lager, Firmenwert und Zinsen noch nicht
JAHR_SUCHE = 200   # so lange nach dem Geschäftsjahresende wird wöchentlich nach dem neuen Abschluss gefragt
OHNE_TERMIN = 75   # ohne bekannten Zahlentermin gilt der Abschluss nach so vielen Tagen als erschienen
LEER_NACH_TAGEN = 6
JAHRE_MAX = 10  # so viele Geschäftsjahre je Aktie bleiben gespeichert
JE_LAUF = int(os.getenv("FUNDAMENTE_JE_LAUF") or 2000)
ABRUF_THREADS = 4
GENUG = 0.6  # so viele Aktien müssen angekommen sein, sonst bleibt der Stand des letzten Laufs
BLOCK = 50
VWAP_TAGE = 252            # gleitender VWAP über ein Börsenjahr
VWAP_LUECKE = 0.10         # fehlt an mehr Tagen die Handelsmenge, gibt es keinen Wert
TEILE = 48                 # Kursdateien: je Gruppe eine, geladen erst beim Öffnen einer Aktie

SCHEMA = """
CREATE TABLE IF NOT EXISTS jahreswerte_cache (     -- Jahreswerte je Aktie: {Geschäftsjahresende: {Feld: Wert}}
    ticker TEXT NOT NULL, market TEXT NOT NULL, abgerufen TEXT NOT NULL, daten TEXT NOT NULL,
    PRIMARY KEY (ticker, market)
);
"""


def _zahl(v) -> float | None:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


# ------------------------------------------------------------------ Kennzahlen (reine Funktion)

def _netto_passt(gewinn, umsatz, mg) -> bool:
    """Passt die Netto-Marge mit diesem Umsatz zur Marge aus dem Radar (mg, in %)?"""
    if mg is None or gewinn is None or not umsatz:
        return True
    return abs(gewinn / umsatz * 100 - mg) <= max(2.0, abs(mg) * 0.2)


def _umsaetze(jahre: list[dict], mg) -> list[float | None]:
    """Umsatz je Jahr. Yahoo zählt ihn teils doppelt: Weicht die Netto-Marge des letzten Jahres deutlich von mg ab,
    gilt Bruttogewinn plus Umsatzkosten; passt auch das nicht, gibt es keinen Umsatz."""
    roh = [j.get("OperatingRevenue") or j.get("TotalRevenue") for j in jahre]
    if _netto_passt(jahre[-1].get("NetIncome"), roh[-1], mg):
        return roh
    ersatz = [j["GrossProfit"] + j["CostOfRevenue"] if j.get("GrossProfit") is not None
              and j.get("CostOfRevenue") is not None else None for j in jahre]
    return ersatz if _netto_passt(jahre[-1].get("NetIncome"), ersatz[-1], mg) else [None] * len(jahre)


def _bargeld(j: dict) -> float | None:
    v = j.get("CashCashEquivalentsAndShortTermInvestments")
    return j.get("CashAndCashEquivalents") if v is None else v


def _fscore(vor: dict, neu: dict, u_vor, u_neu) -> int | None:
    """Piotroski 0 bis 9. Fehlt ein Teil, gibt es keinen Wert. Ohne Langfristschulden-Zeile gelten sie als 0."""
    teile = ("NetIncome", "TotalAssets", "CurrentAssets", "CurrentLiabilities", "OperatingCashFlow",
             "OrdinarySharesNumber", "GrossProfit")
    if any(j.get(k) is None for j in (vor, neu) for k in teile) or not u_vor or not u_neu:
        return None
    if min(vor["TotalAssets"], neu["TotalAssets"], vor["CurrentLiabilities"], neu["CurrentLiabilities"]) <= 0:
        return None
    roa = [j["NetIncome"] / j["TotalAssets"] for j in (vor, neu)]
    schuld = [(j.get("LongTermDebt") or 0.0) / j["TotalAssets"] for j in (vor, neu)]
    liquid = [j["CurrentAssets"] / j["CurrentLiabilities"] for j in (vor, neu)]
    brutto = [vor["GrossProfit"] / u_vor, neu["GrossProfit"] / u_neu]
    umschlag = [u_vor / vor["TotalAssets"], u_neu / neu["TotalAssets"]]
    return int(sum((
        roa[1] > 0, neu["OperatingCashFlow"] > 0, roa[1] > roa[0], neu["OperatingCashFlow"] > neu["NetIncome"],
        schuld[1] < schuld[0] or schuld[1] == 0, liquid[1] > liquid[0],
        neu["OrdinarySharesNumber"] <= vor["OrdinarySharesNumber"] * AKTIEN_SPIEL, brutto[1] > brutto[0], umschlag[1] > umschlag[0],
    )))


def kennzahlen(daten: dict[str, dict], mg: float | None = None, finanzfirma: bool = False) -> dict:
    """daten: {Geschäftsjahresende: {Feld: Wert}}. Liefert die Felder für `kz`; was fehlt, fehlt ganz."""
    jahre = [daten[k] for k in sorted(daten)]
    jahre = [j for j in jahre if j.get("NetIncome") is not None or j.get("TotalAssets") is not None]
    if not jahre:
        return {}
    out: dict = {}
    g3 = [j.get("NetIncome") for j in jahre[-3:]]
    f3 = [j.get("FreeCashFlow") for j in jahre[-3:]]
    if len(g3) == 3 and None not in g3:
        out["ni3"] = int(all(v > 0 for v in g3))
    if len(f3) == 3 and None not in f3 and not finanzfirma:
        out["ccs"] = int(sum(f3) > 0)
        out["fn"] = sum(v < 0 for v in f3)
        if None not in g3 and len(g3) == 3 and sum(g3) > 0:
            out["cc"] = round(sum(f3) / sum(g3) * 100)
    if finanzfirma:  # Kapitalrendite, F-Score und Gewinnspitze sind bei Banken und Versicherern nicht sinnvoll
        return out
    u = _umsaetze(jahre, mg)
    # Operatives Ergebnis statt EBIT: Yahoos EBIT enthält Verkaufs- und Wertpapiergewinne (Boeing 2025: 9,7 Mrd. $, Alphabet: 24 Mrd. $).
    # Nur wenn es für alle verglichenen Jahre da ist, sonst durchgehend EBIT: nie beide Begriffe mischen.
    letzte = [j for j in jahre[-5:] if j.get("EBIT") is not None]
    feld = "OperatingIncome" if letzte and all(j.get("OperatingIncome") is not None for j in letzte) and jahre[-1].get("OperatingIncome") is not None else "EBIT"
    ebit = jahre[-1].get(feld)
    kapital = [j["InvestedCapital"] - _bargeld(j) for j in jahre[-2:]
               if j.get("InvestedCapital") is not None and _bargeld(j) is not None]
    if ebit is not None and len(kapital) == 2:
        schnitt = sum(kapital) / 2
        rendite = lambda e: round(e * STEUERFAKTOR / schnitt * 100, 1) if schnitt > 0 else (UEBER if e > 0 else 0.0)
        out["ro"] = rendite(ebit)
        if feld != "EBIT" and jahre[-1].get("EBIT") is not None and rendite(jahre[-1]["EBIT"]) - out["ro"] >= 3:
            out["rog"] = rendite(jahre[-1]["EBIT"])  # mit Einmalgewinnen: zeigt die Seite dazu
    if len(jahre) >= 2:
        fs = _fscore(jahre[-2], jahre[-1], u[-2], u[-1])
        if fs is not None:
            out["fs"] = fs
    marge = [j[feld] / x if j.get(feld) is not None and x else None for j, x in zip(jahre, u)]
    if marge[-1] is not None:
        out["om"] = round(marge[-1] * 100, 1)
        davor = [m for m in marge[-5:-1] if m is not None]
        if len(davor) >= 2:
            schnitt = sum(davor) / len(davor)
            out["pk"] = round(marge[-1] / schnitt, 2) if schnitt > 0 else UEBER
    return out


# ------------------------------------------------------------------ Abruf der Jahresabschlüsse

def abrufen(symbol: str) -> dict | None:
    """{Jahresende: {Feld: Wert}}; None, wenn der Abruf scheitert, {} ohne Daten."""
    import yfinance as yf

    try:
        tk = yf.Ticker(symbol)
        teile = [tk.get_income_stmt(pretty=False), tk.get_balance_sheet(pretty=False), tk.get_cashflow(pretty=False)]
    except Exception as e:  # ein Wert darf den Lauf nicht stoppen
        log.debug("Jahreswerte %s: %s", symbol, e)
        return None
    out: dict[str, dict] = {}
    for df in teile:
        if not isinstance(df, pd.DataFrame) or df.empty:
            continue
        for feld in FELDER:
            if feld in df.index:
                for ende, v in df.loc[feld].items():
                    v = _zahl(v)
                    if v is not None:
                        out.setdefault(str(pd.Timestamp(ende).date()), {}).setdefault(feld, v)
    return out


def mit_frueheren_jahren(neu: dict[str, dict], alt: dict[str, dict]) -> dict[str, dict]:
    """Yahoo liefert nur vier bis fünf Jahre und lässt das älteste beim nächsten Abruf oft weg. Was schon da war, bleibt erhalten, wenn
    beide im ältesten neuen Jahr denselben Umsatz oder Gewinn nennen (sonst hat die Firma umgerechnet oder die Währung gewechselt)."""
    if not neu or not alt:
        return neu
    erstes = min(neu)
    gleich = [abs(neu[erstes][f] / w - 1) <= 0.01 for f in ("TotalRevenue", "OperatingRevenue", "NetIncome")
              if (w := alt.get(erstes, {}).get(f)) and neu[erstes].get(f) is not None]
    if not gleich or not all(gleich):
        return neu
    frueher = sorted(e for e in alt if e < erstes)[-(JAHRE_MAX - len(neu)):] if len(neu) < JAHRE_MAX else []
    return {**neu, **{e: alt[e] for e in frueher}}


def neues_jahr_offen(voll: str | None, neuestes: str | None, abgerufen: str, heute: date, gemeldet: str | None = None) -> bool:
    """Gibt es wohl schon einen neueren Jahresabschluss als den gespeicherten? Dann jede Woche nachfragen statt erst nach 90 Tagen.
    voll: Ende des neuesten Jahres mit Gewinn, neuestes: Ende des neuesten Jahres überhaupt (Yahoo liefert nach der Meldung oft erst den
    Umsatz), gemeldet: letzter verstrichener Zahlentermin. Nach JAHR_SUCHE Tagen gilt wieder der normale Abstand."""
    if not voll or (heute - date.fromisoformat(abgerufen[:10])).days < 4:  # höchstens einmal je Wochenlauf
        return False
    if neuestes and neuestes > voll:
        return (heute - date.fromisoformat(neuestes)).days <= JAHR_SUCHE
    ende = date.fromisoformat(voll) + timedelta(days=365)
    seit = (heute - ende).days
    if not 0 < seit <= JAHR_SUCHE:
        return False
    return date.fromisoformat(gemeldet) >= ende + timedelta(days=10) if gemeldet else seit >= OHNE_TERMIN


def meldetermine(conn) -> dict[tuple[str, str], str]:
    """{(Kürzel, Markt): letzter verstrichener Zahlentermin}; leer vor dem ersten Lauf mit dieser Spalte."""
    try:
        return {(r["ticker"], r["market"]): r["gemeldet"] for r in conn.execute("SELECT ticker, market, gemeldet FROM kurs_signale WHERE gemeldet IS NOT NULL")}
    except Exception:
        return {}


def holen(universe: list[dict], heute: date | None = None, abruf=abrufen, max_neu: int = JE_LAUF,
          threads: int = ABRUF_THREADS, nur: set | None = None) -> int:
    """nur: genau diese Aktien erneuern, unabhängig vom Alter."""
    heute = heute or date.today()
    with db.connect() as conn:
        conn.executescript(SCHEMA)
        stand = {(r["ticker"], r["market"]): (r["abgerufen"], r["daten"] != "{}")
                 for r in conn.execute("SELECT * FROM jahreswerte_cache")}
        gemeldet, enden = meldetermine(conn), {}
        vorher = {}
        for r in conn.execute("SELECT * FROM jahreswerte_cache WHERE daten != '{}'"):
            d = vorher[(r["ticker"], r["market"])] = json.loads(r["daten"])
            enden[(r["ticker"], r["market"])] = (max((e for e, z in d.items() if z.get("NetIncome") is not None), default=None), max(d, default=None))

    def faellig(u):
        k = (u["ticker"], u["market"])
        if nur is not None:
            return k in nur
        e = stand.get(k)
        if e and e[1] and neues_jahr_offen(*enden.get(k, (None, None)), e[0], heute, gemeldet.get(k)):
            return True
        return e is None or (heute - date.fromisoformat(e[0])).days >= (NEU_NACH_TAGEN if e[1] else LEER_NACH_TAGEN)

    picked = sorted((u for u in universe if faellig(u)), key=lambda u: (u["ticker"], u["market"]) in stand)[:max_neu]
    mit = 0
    with ThreadPoolExecutor(max_workers=threads) as pool:
        for i in range(0, len(picked), BLOCK):
            block = picked[i:i + BLOCK]
            ergebnisse = list(pool.map(lambda u: abruf(yahoo_symbol(u["ticker"], u["market"])), block))
            with db.connect() as conn:
                for u, d in zip(block, ergebnisse):
                    if d is None or (not d and stand.get((u["ticker"], u["market"]), ("", False))[1]):
                        continue  # keine Antwort oder plötzlich leer (Sperre): vorhandene Zahlen bleiben
                    d = mit_frueheren_jahren(d, vorher.get((u["ticker"], u["market"]), {}))
                    conn.execute("INSERT OR REPLACE INTO jahreswerte_cache VALUES (?,?,?,?)",
                                 (u["ticker"], u["market"], heute.isoformat(), json.dumps(d, separators=(",", ":"))))
                    mit += bool(d)
            if len(block) == BLOCK and not any(ergebnisse):  # Yahoo sperrt: Rest beim nächsten Lauf
                log.warning("Jahreswerte: %d Abrufe ohne Ergebnis, Rest beim nächsten Lauf", BLOCK)
                break
    log.info("Jahreswerte: %d fällig, %d mit Zahlen", len(picked), mit)
    return mit


def laden(conn) -> dict[tuple[str, str], dict]:
    conn.executescript(SCHEMA)
    out = {(r["ticker"], r["market"]): json.loads(r["daten"]) for r in conn.execute("SELECT * FROM jahreswerte_cache")}
    return gewinn_ergaenzen(conn, out)


def gewinn_ergaenzen(conn, alle: dict[tuple[str, str], dict]) -> dict[tuple[str, str], dict]:
    """Bei wenigen Firmen (etwa Intuitive Surgical) fehlt in diesem Abruf der Gewinn, der andere Zwischenspeicher
    (bilanz_cache, Spalte net) hat ihn. Ohne ihn wären „drei Jahre Gewinn“ und die Gewinn-Balken leer."""
    fehlt = [k for k, j in alle.items() if j and all(z.get("NetIncome") is None for z in j.values())]
    for t, m in fehlt:
        try:
            r = conn.execute("SELECT daten FROM bilanz_cache WHERE ticker=? AND market=?", (t, m)).fetchone()
            netto = json.loads(r["daten"]).get("net") or {} if r and r["daten"] else {}
        except (sqlite3.Error, ValueError, AttributeError):
            continue
        for ende, wert in netto.items():
            if wert is not None and ende[:10] in alle[(t, m)]:
                alle[(t, m)][ende[:10]]["NetIncome"] = float(wert)
    return alle


# ------------------------------------------------------------------ Kursverläufe

def teil(key: str) -> int:
    """Nummer der Kursdatei einer Aktie („US:AAPL“)."""
    return zlib.crc32(key.encode()) % TEILE


def _tag(t) -> int:
    return (pd.Timestamp(t).date() - date(1970, 1, 1)).days


def vwap(schluss: pd.Series, hoch: pd.Series, tief: pd.Series, menge: pd.Series) -> pd.Series:
    """Gleitender VWAP: Summe(typischer Kurs × Menge) / Summe(Menge), typischer Kurs = (Hoch + Tief + Schluss) / 3.
    Alle Reihen in derselben Einheit und mit demselben Index. Tage ohne Menge zählen nicht mit."""
    gut = hoch.notna() & tief.notna() & (menge > 0)
    # Hoch oder Tief in anderer Einheit als der Schluss (Pence statt Pfund): Tag nicht verwenden
    gut &= (hoch / schluss < 30) & (schluss / tief < 30)
    geld = ((hoch + tief + schluss) / 3 * menge).where(gut, 0.0).rolling(VWAP_TAGE).sum()
    stueck = menge.where(gut, 0.0).rolling(VWAP_TAGE).sum()
    luecken = (~gut).astype(int).rolling(VWAP_TAGE).sum()
    return (geld / stueck).where((luecken <= VWAP_TAGE * VWAP_LUECKE) & (stueck > 0))


def _buendeln(df: pd.DataFrame, anfang) -> list[list]:
    """[[Tag, Start, Hoch, Tief, Ende]] je Gruppe; anfang macht aus jedem Datum den Gruppenbeginn."""
    out: list[list] = []
    for t, (o, h, l, c) in zip(df.index, df[["Open", "High", "Low", "Close"]].itertuples(index=False)):
        if pd.isna(c):
            continue
        o = c if pd.isna(o) else o
        # Fehlende oder unmögliche Werte (andere Einheit, Datenfehler): nur Start und Ende zählen
        h = max(o, c) if pd.isna(h) or h < max(o, c) or h > 30 * c else h
        l = min(o, c) if pd.isna(l) or l > min(o, c) or l <= c / 30 else l
        tag = _tag(anfang(t))
        if out and out[-1][0] == tag:
            z = out[-1]
            z[2], z[3], z[4] = max(z[2], h), min(z[3], l), c
        else:
            out.append([tag, o, h, l, c])
    return out


def kerzen(tage: pd.DataFrame, wochen: pd.DataFrame) -> tuple[list, list]:
    """(Wochenkerzen für 1 Jahr, Monatskerzen für 10 Jahre). tage und wochen: Spalten Open, High, Low, Close,
    bereits in derselben Einheit wie die Linie. Monate kommen aus Tageskursen, ältere aus Wochenkursen
    (eine Woche zählt dort ganz zu dem Monat, in dem ihr Freitag liegt)."""
    montag = lambda t: t - timedelta(days=t.weekday())
    erster = lambda t: t.replace(day=1)
    jahr = tage[tage.index >= tage.index[-1] - timedelta(days=366)]
    woche = _buendeln(jahr, montag)
    ab = erster(tage.index[0] + pd.offsets.MonthBegin(1))  # erster voller Monat mit Tageskursen
    monat = _buendeln(tage[tage.index >= ab], erster)
    if len(wochen):
        frueher = wochen.set_axis(wochen.index + pd.Timedelta(days=4))  # Montag der Woche -> Freitag
        monat = _buendeln(frueher[frueher.index < ab], erster) + monat
    r = lambda z: [z[0]] + [float(f"{v:.5g}") for v in z[1:]]
    return [r(z) for z in woche], [r(z) for z in monat]


def reihe(woche: pd.Series, tag: pd.Series, heute: date, hoch: pd.Series | None = None,
          tief: pd.Series | None = None, menge: pd.Series | None = None, start: pd.Series | None = None,
          wochen: pd.DataFrame | None = None) -> dict | None:
    """10 Jahre Freitagsschlüsse und 1 Jahr Tagesschlüsse mit 200-Tage-Linie und VWAP, ohne Dividendenbereinigung."""
    from .factors import fix_unit_jumps

    d = tag.dropna()
    if len(d) < 20:
        return None
    roh, d = d, fix_unit_jumps(d)
    dv = None
    if hoch is not None and tief is not None and menge is not None:
        faktor = d / roh  # dieselbe Umrechnung wie beim Schlusskurs
        dv = vwap(d, hoch.reindex(d.index) * faktor, tief.reindex(d.index) * faktor, menge.reindex(d.index))
    linie = d.rolling(200).mean()
    ein_jahr = d[d.index >= d.index[-1] - timedelta(days=366)]
    w = woche.dropna()
    w = fix_unit_jumps(w).resample("W-FRI").last() if len(w) else w
    w = w[[t.date() < heute for t in w.index]]
    r = lambda v: None if pd.isna(v) else float(f"{v:.5g}")
    extra = {}
    if start is not None and hoch is not None and tief is not None:
        f = d / roh
        tage_df = pd.DataFrame({"Open": start.reindex(d.index) * f, "High": hoch.reindex(d.index) * f,
                                "Low": tief.reindex(d.index) * f, "Close": d})
        wo = pd.DataFrame()
        if wochen is not None and len(wochen):
            roh_w = wochen.dropna(subset=["Close"])
            if len(roh_w):
                wo = roh_w.mul(fix_unit_jumps(roh_w["Close"]) / roh_w["Close"], axis=0)
        extra["kw"], extra["km"] = kerzen(tage_df, wo)
    return {**extra, "w0": _tag(w.index[0]) if len(w) else None, "wc": [r(v) for v in w],
            "d": [_tag(t) for t in ein_jahr.index], "dc": [r(v) for v in ein_jahr],
            "ds": [r(linie[t]) for t in ein_jahr.index],
            "dv": [None if dv is None else r(dv[t]) for t in ein_jahr.index]}


ZIFFERN = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"  # 64 Höhenstufen, ein Zeichen je Punkt


def _linie(werte: list[float], punkte: int) -> str:
    """Kurslinie als Zeichenkette: höchstens so viele gleichmäßig verteilte Punkte, Tief = A, Hoch = _."""
    if len(werte) > punkte:
        werte = [werte[round(i * (len(werte) - 1) / (punkte - 1))] for i in range(punkte)]
    tief, hoch = min(werte), max(werte)
    return "".join(ZIFFERN[round(63 * (v - tief) / (hoch - tief)) if hoch > tief else 32] for v in werte)


def minilinie(x: dict) -> list | None:
    """[Linie 5 Jahre, Änderung in %, Linie 1 Jahr, Änderung in %, Änderung in 4 Wochen in %] aus einem Eintrag der Kursdateien.
    So braucht die Startseite für die kleinen Kurslinien eine Datei mit rund 250 KB statt vieler großer."""
    tag = [v for v in x.get("dc") or [] if v]
    if len(tag) < 22:
        return None
    lang = [v for v in (x.get("wc") or [])[-260:] if v] + [tag[-1]]
    prozent = lambda a, b: round((b / a - 1) * 100, 1)
    return [_linie(lang, 80) if len(lang) > 4 else "", prozent(lang[0], lang[-1]) if len(lang) > 4 else None,
            _linie(tag, 40), prozent(tag[0], tag[-1]), prozent(tag[-22], tag[-1])]


def kurse_schreiben(universe: list[dict], ziel: Path, heute: date | None = None, holen=None, holen_tage=None) -> int:
    """data/web/kurse/NN.json für alle Aktien (ohne Auswahl, damit sie keine Schwellen verrät)."""
    heute = heute or date.today()
    holen = holen or (lambda s, **kw: yahoo.fetch_felder(s, ("Open", "High", "Low", "Close", "Dividends"), bereinigt=False, **kw))
    holen_tage = holen_tage or (lambda s: yahoo.fetch_felder(s, ("Open", "High", "Low", "Close", "Volume", "Stock Splits"),
                                                             period="2y",
                                                             bereinigt=False))
    ziel.mkdir(parents=True, exist_ok=True)
    gruppen: list[list[dict]] = [[] for _ in range(TEILE)]
    for u in universe:
        gruppen[teil(f"{u['market']}:{u['ticker']}")].append(u)
    start = time.time()
    n, div, ohne, geteilt, mini = 0, {}, [], {}, {}
    for nr, gruppe in enumerate(gruppen):
        symbole = [yahoo_symbol(u["ticker"], u["market"]) for u in gruppe]
        woche = holen(symbole, period="10y", interval="1wk") if symbole else pd.DataFrame()
        if isinstance(woche, pd.DataFrame):  # nur Schlusskurse
            woche = {"Close": woche}
        schluss = woche.get("Close", pd.DataFrame())
        tage = holen_tage(symbole) if symbole else {}
        tag = tage.get("Close", pd.DataFrame())
        spalte = lambda f, s: tage[f][s] if f in tage and s in tage[f] else None
        out = {}
        for u, s in zip(gruppe, symbole):
            if s not in tag:
                continue
            if sp := dividenden.splits(tage.get("Stock Splits", {}).get(s)):
                geteilt[f"{u['market']}:{u['ticker']}"] = sp
            wochen = (pd.DataFrame({f: df[s] for f, df in woche.items() if s in df and f != "Dividends"}) if s in schluss else None)
            if s in woche.get("Dividends", ()) and s in schluss and len(schluss[s].dropna()) and len(tag[s].dropna()):
                y = dividenden.auswerten(woche["Dividends"][s], float(tag[s].dropna().iloc[-1]), heute, schluss[s].dropna().index[0].date())
                if y:
                    div[f"{u['market']}:{u['ticker']}"] = y
                else:
                    ohne.append(f"{u['market']}:{u['ticker']}")
            if wochen is not None:
                wochen = wochen[[t.date() < heute for t in wochen.index]] if len(wochen) else wochen
                wochen = wochen if {"Open", "High", "Low", "Close"} <= set(wochen.columns) else None
            x = reihe(schluss[s] if s in schluss else pd.Series(dtype=float), tag[s], heute,
                      spalte("High", s), spalte("Low", s), spalte("Volume", s), spalte("Open", s), wochen)
            if x:
                out[f"{u['market']}:{u['ticker']}"] = x
                if m := minilinie(x):
                    mini[f"{u['market']}:{u['ticker']}"] = m
        voll = sum(bool(x["wc"]) for x in out.values())
        if voll < GENUG * len(symbole):  # halbe Antwort oder Sperre: Die Datei vom letzten Lauf ist besser als eine mit Lücken
            log.warning("Kursdatei %02d: nur %d von %d Aktien vollständig, alte Datei bleibt", nr, voll, len(symbole))
        else:
            (ziel / f"{nr:02d}.json").write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
        n += len(out)
    if len(div) + len(ohne) >= GENUG * len(universe):  # sonst bleibt die alte Datei stehen
        (ziel.parent / "dividenden.json").write_text(json.dumps({"stand": heute.isoformat(), "w": div, "ohne": ohne, "sp": geteilt}, separators=(",", ":")), encoding="utf-8")
    if len(mini) > 0.5 * len(universe):
        (ziel.parent / "linien.json").write_text(json.dumps(mini, separators=(",", ":")), encoding="utf-8")
    log.info("Kursverläufe: %d von %d Aktien, %.0f s", n, len(universe), time.time() - start)
    return n


def altes_format(conn) -> set[tuple[str, str]]:
    """Vor FORMAT_AB geholte Abschlüsse, denen neue Felder fehlen: einmal erneuern."""
    return {(r["ticker"], r["market"]) for r in conn.execute(
        "SELECT ticker, market FROM jahreswerte_cache WHERE abgerufen < ? AND daten != '{}'", (FORMAT_AB,))}


def run(heute: date | None = None) -> int:
    from .config import DATA_DIR
    from .universe import load_universe

    uni = load_universe()
    holen(uni, heute)
    kurse_schreiben(uni, DATA_DIR / "web" / "kurse", heute)
    with db.connect() as conn:
        alt = altes_format(conn) & {(u["ticker"], u["market"]) for u in uni}
    if alt:  # zuletzt: Sperrt Yahoo dabei, sind Fälliges und Kurse schon da, der Rest folgt beim nächsten Lauf
        log.info("Jahreswerte: %d Abschlüsse im alten Format, werden erneuert", len(alt))
        holen(uni, heute, nur=alt)
    return 0
