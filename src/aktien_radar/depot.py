"""Top-5-Depot: Was wäre, wenn man ab dem 8.12.2026 jeweils die Top 5 der Rangliste gekauft hätte?
Aufruf: python -m aktien_radar.depot (rechnet nur mit Kursen, keine KI-Kosten)

Regeln (Version 2, festgelegt am 9.12.2026 vor dem ersten bewerteten Lauf, siehe docs/depot_festlegung.md):
- 12 virtuelle Depots (4 Märkte x 3 Profile), je 10.000 €, Start fest am 8.12.2026, gleich auf die Top 5 verteilt.
  Top 5 = die ersten fünf der Briefing-Liste des Profils (höchstens 2 bzw. 3 Werte je Sektor, ohne große Datenlücken).
- Umgestellt wird höchstens einmal je Kalenderwoche: am ersten Ranglisten-Tag der Woche (normal der Montagslauf).
  Zusatzläufe in derselben Woche ändern den Bestand nicht; ein zweiter Lauf am selben Tag ersetzt die Liste noch.
- Haltepuffer: Ein Wert bleibt, solange er in der Briefing-Liste des Profils auf Rang 1 bis 15 steht. Frei werdendes
  Geld geht zu gleichen Teilen an die besten noch nicht gehaltenen Werte der Top 5. Bleibende Werte werden nicht neu
  gewichtet. Schattenlinie „ohne Puffer“: die alte Regel (verkaufen, sobald ein Wert aus den Top 5 fällt).
- Gekauft und verkauft wird zum Schlusskurs des Lauftags; der Lauf kennt nur Kurse bis zum Vortag.
- Kosten je Order: Gebühr (GEBUEHR_EUR, für „Welt“ eine Auslandsorder) plus Spread (SPREAD_BPS). Alles in Euro,
  Kurse mit Dividenden.
- Schattenlinie „Kasse-Regel“: verkauft alles, wenn der gleichgewichtete Markt am Vortag mehr als 3 % unter seiner
  200-Tage-Linie liegt, und steigt erst wieder ein, wenn er mehr als 3 % darüber liegt (Band gegen Fehlsignale).
  Die Kasse wächst mit einem Geldmarkt-ETF (XEON).
- Schattenkonto „nach Steuer“: Gewinne werden beim Verkauf mit 26,375 % versteuert (Aktien-Verlusttopf, ohne
  Pauschbetrag, ohne Steuer auf Dividenden), dazu der Wert nach Steuer bei Verkauf heute.
- Hauptvergleich: der gleichgewichtete eigene Markt (alle Aktien des Universums, wöchentlich gleich gewichtet, mit
  Dividenden, in Euro). Dazu der Marktindex als Referenz und ein Welt-ETF (VWCE) als echte Alternative, mit Steuer.

Festgeschrieben werden nur die Eingaben (Kaufliste, Liste bis Rang 15 und Regime je Woche, Tabelle depot_signale).
Die Kurven werden bei jedem Lauf aus diesen Listen und frischen Kursen neu gerechnet. Ein Rückblick vor dem 8.12.2026
fehlt bewusst: Die damaligen Kennzahlen sind nicht gespeichert, ein Rückrechnen wäre ein Blick in die Zukunft.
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

REGEL_VERSION = 2
FESTGELEGT = "2026-12-09"
START = date(2026, 12, 8)      # fest: erster Kauf zum Schlusskurs dieses Tages
AUSWERTUNG = ["2027-12-08", "2028-12-08", "2029-12-08"]  # vorab festgelegte Auswertungstermine
TOP_N = 5
HALTE_RANG = 15                # Haltepuffer: bleibt, solange Rang <= 15 in der Briefing-Liste
GENUG = 0.6                    # Anteil der Aktien mit Kursen, ab dem ein neuer Stand den alten ersetzt
STARTWERT = 10_000.0           # € je Depot
GEBUEHR_EUR = {"DE": 1.0, "EU": 1.0, "US": 1.0, "INT": 15.0}  # je Order; Welt = Auslandsorder
SPREAD_BPS = {"DE": 10, "EU": 15, "US": 15, "INT": 25}        # Spread + Kursabweichung je Kauf bzw. Verkauf
GEBUEHR_TEST = 2.0             # Kosten-Empfindlichkeit: was wäre bei 2 € je Order (z. B. Scalable Xetra/gettex)
REGIME_BAND = 0.03             # Kasse-Regel: raus unter -3 %, rein über +3 % Abstand zur 200-Tage-Linie
REGIME_MAX_ALTER = 7           # Regime älter als so viele Tage vor dem Lauf gilt als unbekannt
STEUER = 0.26375               # Abgeltungsteuer + Soli, ohne Kirchensteuer
TEILFREISTELLUNG = 0.30        # Aktien-ETF
MIN_WOCHEN_TE = 8              # ab so vielen Wochen wird die Abweichung gemessen statt angenommen
TE_ANNAHME = 0.20              # sonst angenommen: 20 % pro Jahr (5-Aktien-Depot, Recherche 8.12.2026)
MIN_WOCHEN_T = 52              # t-Wert erst nach einem Jahr (gegen voreiliges Nachschauen)
ZIEL_VORSPRUNG = 0.03          # „Jahre nötig“: 3 % Vorsprung pro Jahr bei t = 2
N_DEPOTS = 12                  # für die Mehrfachtest-Hürde
# Nur diese Märkte werden gehandelt (vorab festgelegt). Neue Radar-Märkte (z. B. Europa Nebenwerte) ändern das Depot nicht.
DEPOT_MAERKTE = ("DE", "EU", "US", "INT")
# Nebenlinien, festgelegt am 21.12.2026 (docs/depot_festlegung.md), ab der ersten Wochenliste danach:
NEBEN_START = date(2026, 12, 22)
BREMSE_RANG = 30               # Handelsbremse: Top 5 kaufen, halten bis Rang 30 der Rangliste
BREIT_N = 25                   # Breit: 25 Werte kaufen ...
BREIT_HALTE = 50               # ... halten bis Rang 50
BREIT_JE_SEKTOR = 5
MIN_ABDECKUNG = 0.3            # Markttag: mindestens so viele Aktien des Marktes haben einen Kurs

INDEX: dict[str, dict] = {
    "DE": {"label": "DAX", "text": "DAX (Performance-Index, mit Dividenden), nur die 40 größten Werte.",
           "symbole": {"^GDAXI": "EUR"}},
    "EU": {"label": "STOXX Europe 600", "text": "iShares STOXX Europe 600 (EXSA, mit Dividenden), enthält anders als der "
           "Radar-Markt Europa auch deutsche Werte.", "symbole": {"EXSA.DE": "EUR"}},
    "US": {"label": "S&P 500", "text": "S&P 500 über den ETF SPY (mit Dividenden), in Euro.", "symbole": {"SPY": "USD"}},
    "INT": {"label": "Kanada/Australien/Hongkong", "text": "Je ein Drittel iShares MSCI Canada, Australia und Hong Kong "
            "(EWC, EWA, EWH, mit Dividenden), in Euro.", "symbole": {"EWC": "USD", "EWA": "USD", "EWH": "USD"}},
}
WELT = {"symbol": "VWCE.DE", "label": "Welt-ETF (VWCE)",
        "text": "Vanguard FTSE All-World, thesaurierend, in Euro: die einfache Alternative zum Selbstauswählen."}
KASSE = {"symbol": "XEON.DE", "text": "Kasse verzinst wie der Geldmarkt-ETF Xtrackers EUR Overnight Rate Swap (XEON)."}


# ------------------------------------------------------------------ Kauflisten festschreiben

def top_liste(today: pd.DataFrame, market: str, profil: str, n: int = HALTE_RANG) -> list[str]:
    """Die ersten n der Briefing-Liste eines Profils in einem Markt (Sektordeckel, ohne große Datenlücken)."""
    from .briefing import MAX_LUECKEN, profile_top

    ok = today[(today["market"] == market) & (today["daten_luecken"] < MAX_LUECKEN)]
    if PROFILES[profil]["rang"] not in ok or ok[PROFILES[profil]["rang"]].isna().all():
        return []
    return list(profile_top(ok, profil, n)["ticker"])


def neben_listen(today: pd.DataFrame, market: str, profil: str) -> tuple[list[str], list[str]]:
    """(Handelsbremse: Rang 1 bis 30 der Rangliste, Breit: Liste bis Rang 50 mit höchstens 5 je Sektor)."""
    from .briefing import MAX_LUECKEN, diversified_top

    rang = PROFILES[profil]["rang"]
    ok = today[(today["market"] == market) & (today["daten_luecken"] < MAX_LUECKEN)]
    if rang not in ok or ok[rang].isna().all():
        return [], []
    bremse = list(ok.dropna(subset=[rang]).sort_values(rang).head(BREMSE_RANG)["ticker"])
    breit = list(diversified_top(ok, BREIT_HALTE, BREIT_JE_SEKTOR, rang)["ticker"])
    return bremse, breit


def regime_vor(conn, market: str, datum: str) -> tuple[int | None, str | None, float | None]:
    """Marktregime am letzten Handelstag vor datum: (1 über / 0 unter der 200-Tage-Linie, Stand, Abstand)."""
    row = conn.execute("SELECT datum, ueber_200, abstand FROM markt_regime WHERE market=? AND datum<? "
                       "ORDER BY datum DESC LIMIT 1", (market, datum)).fetchone()
    if not row:
        return None, None, None
    if date.fromisoformat(row["datum"]) < date.fromisoformat(datum) - timedelta(days=REGIME_MAX_ALTER):
        return None, row["datum"], None
    return int(row["ueber_200"]), row["datum"], row["abstand"]


def wochen_erste(tage: list[str]) -> list[str]:
    """Der erste Ranglisten-Tag jeder Kalenderwoche (nur dann wird umgestellt)."""
    erste: dict[tuple[int, int], str] = {}
    for d in sorted(tage):
        erste.setdefault(tuple(date.fromisoformat(d).isocalendar()[:2]), d)
    return sorted(erste.values())


def signale_aktualisieren(conn, heute: date | None = None) -> int:
    """Legt für den ersten Ranglisten-Tag jeder Woche ab START die Listen je Markt und Profil an. Ein schon angelegter
    Tag bleibt, wie er ist (Einträge aus Version 1 ohne Rang-15-Liste werden einmal ergänzt); nur am Lauftag selbst darf ein zweiter Lauf ihn ersetzen (Kauf zum Schlusskurs steht noch
    aus). Fehlende Wochen werden aus der damals gespeicherten Rangliste nachgetragen (kein Blick in die Zukunft)."""
    heute = heute or date.today()
    alle = [r["datum"] for r in conn.execute("SELECT DISTINCT datum FROM rankings WHERE datum>=? AND datum<=?",
                                             (START.isoformat(), heute.isoformat()))]
    # Einträge aus Version 1 ohne Liste bis Rang 15 werden aus derselben gespeicherten Rangliste ergänzt
    vorhanden = {(r["datum"], r["profil"], r["market"]) for r in
                 conn.execute("SELECT datum, profil, market FROM depot_signale WHERE liste IS NOT NULL AND liste<>''")}
    neu = 0
    for d in wochen_erste(alle):
        df = None
        for market in DEPOT_MAERKTE:
            for profil in PROFILES:
                if (d, profil, market) in vorhanden and d != heute.isoformat():
                    continue
                if df is None:
                    df = pd.read_sql_query("SELECT * FROM rankings WHERE datum=?", conn, params=(d,))
                liste = top_liste(df, market, profil)
                if not liste:
                    continue
                reg, reg_stand, abstand = regime_vor(conn, market, d)
                bremse, breit = (neben_listen(df, market, profil) if date.fromisoformat(d) >= NEBEN_START
                                 else ([], []))
                conn.execute("INSERT OR REPLACE INTO depot_signale(datum, profil, market, tickers, liste, liste_bremse, "
                             "liste_breit, regime, regime_stand, regime_abstand, erstellt) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                             (d, profil, market, ",".join(liste[:TOP_N]), ",".join(liste), ",".join(bremse) or None,
                              ",".join(breit) or None, reg, reg_stand, abstand,
                              datetime.now(timezone.utc).isoformat(timespec="seconds")))
                neu += 1
    return neu


def signale_laden(conn) -> pd.DataFrame:
    """Gespeicherte Listen, nur der erste Tag je Woche (Zusatztage aus Version 1 zählen nicht)."""
    df = pd.read_sql_query("SELECT * FROM depot_signale ORDER BY datum", conn)
    return df[df["datum"].isin(wochen_erste(list(df["datum"].unique())))].reset_index(drop=True)


def kasse_flags(signale: list[dict], band: float = REGIME_BAND) -> list[bool]:
    """Kasse-Regel mit Band: raus unter -band, rein über +band, dazwischen bleibt der letzte Zustand.
    Unbekanntes Regime ändert nichts. Ohne Abstand (alte Einträge) zählt das reine Über/Unter."""
    out, kasse = [], False
    for s in signale:
        a, r = s.get("regime_abstand"), s.get("regime")
        if a is not None and np.isfinite(a):
            if a < -band:
                kasse = True
            elif a > band:
                kasse = False
        elif r in (0, 1):
            kasse = r == 0
        out.append(kasse)
    return out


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
    fehlt = set()
    if fx is not None and not fx.empty:
        fx = fx.copy()
        fx.index = pd.to_datetime(fx.index).normalize()
        fx = fx[~fx.index.duplicated(keep="last")].sort_index()
    spalten = {}
    for c in kurse.columns:
        cur = waehrungen.get(c, "EUR")
        if cur == "EUR":
            spalten[c] = kurse[c]
        elif fx is None or fx.empty or cur not in fx:
            fehlt.add(cur)
            spalten[c] = kurse[c]
        else:
            f = fx[cur].reindex(fx.index.union(kurse.index)).ffill().reindex(kurse.index).bfill()
            spalten[c] = kurse[c] / f
    return pd.DataFrame(spalten, index=kurse.index), sorted(fehlt)


# ------------------------------------------------------------------ Simulation (rein, ohne Netzwerk)

@dataclass
class Ergebnis:
    werte: pd.Series                       # Depotwert in € je Handelstag ab dem ersten Kauf
    wechsel: list[dict] = field(default_factory=list)
    bestand: dict[str, dict] = field(default_factory=dict)  # Ticker -> {wert, basis, kauf_datum, kauf_wert}
    kasse: float = 0.0
    kosten: float = 0.0
    orders: int = 0
    umsatz_verkauf: float = 0.0
    steuer: float = 0.0                    # gezahlte Steuer (nur Schattenkonto)
    verlusttopf: float = 0.0
    in_kasse: bool = False
    offen: dict | None = None              # Kaufliste, deren Kauftag noch keinen Schlusskurs hat

    def wert_nach_steuer(self) -> float | None:
        """Wert, wenn heute alles verkauft würde: offene Gewinne abzüglich Verlusttopf versteuert."""
        if self.werte.empty:
            return None
        g = sum(b["wert"] - b["basis"] for b in self.bestand.values())
        return float(self.werte.iloc[-1] - STEUER * max(0.0, g - self.verlusttopf))


def simulieren(signale: list[dict], kurse: pd.DataFrame, puffer: int | None = HALTE_RANG, kasse_regel: bool = False,
               steuer: bool = False, spread_bps: float = 10.0, gebuehr: float = 1.0, startwert: float = STARTWERT,
               kasse_kurs: pd.Series | None = None, n_werte: int = TOP_N) -> Ergebnis:
    """signale: [{"datum", "tickers" (Top 5), "liste" (bis Rang 15), "kasse" (bool, nur für kasse_regel)}] aufsteigend.
    kurse: Euro-Kurse (Handelstage x Ticker), nur abgeschlossene Tage. Ausführung zum Schlusskurs des ersten
    Handelstags ab dem Signaltag. puffer: Wert bleibt, solange er unter den ersten puffer der Liste steht (None =
    nur solange in den Top 5). kasse_kurs: Kurs des Geldmarkt-ETFs, damit verzinst sich die Kasse."""
    spread = spread_bps / 10_000
    tage = kurse.index
    F = kurse.ffill(limit=5)
    K = None
    if kasse_kurs is not None and len(kasse_kurs.dropna()):
        K = kasse_kurs.reindex(kasse_kurs.index.union(tage)).ffill().reindex(tage)
    ausfuehrung: dict[pd.Timestamp, dict] = {}
    offen = None
    for s in signale:
        pos = tage.searchsorted(pd.Timestamp(s["datum"]))
        if pos >= len(tage):
            offen = s  # Kauftag noch ohne Schlusskurs: erscheint beim nächsten Lauf
            continue
        ausfuehrung[tage[pos]] = s
    res = Ergebnis(werte=pd.Series(dtype=float), offen=offen, kasse=startwert)
    if not ausfuehrung:
        return res
    werte, vorher = {}, None
    bestand: dict[str, dict] = {}
    for t in tage[tage.searchsorted(min(ausfuehrung)):]:
        if vorher is not None:
            for x, b in bestand.items():
                p0, p1 = F.at[vorher, x], F.at[t, x]
                if pd.notna(p0) and pd.notna(p1) and p0 > 0:
                    b["wert"] *= p1 / p0
            if K is not None and res.kasse > 0:
                k0, k1 = K.at[vorher], K.at[t]
                if pd.notna(k0) and pd.notna(k1) and k0 > 0:
                    res.kasse *= k1 / k0
        if t in ausfuehrung:
            s = ausfuehrung[t]
            kasse = kasse_regel and bool(s.get("kasse"))
            top = [x for x in s["tickers"] if x in F and pd.notna(F.at[t, x])]
            liste = s.get("liste") or s["tickers"]
            halten = set(liste[:puffer]) if puffer else set(s["tickers"])
            bleibt = [] if kasse else [x for x in bestand if x in halten and x in F and pd.notna(F.at[t, x])]
            frei = 0 if kasse else max(0, n_werte - len(bleibt))
            kauf = [] if kasse else [x for x in top if x not in bestand][:frei]
            ohne_kurs = [] if kasse else [x for x in s["tickers"] if x not in top]
            verkauf = [x for x in bestand if x not in bleibt]
            kosten = 0.0
            for x in verkauf:
                b = bestand.pop(x)
                k = b["wert"] * spread + gebuehr
                erloes = b["wert"] - k
                res.kasse += erloes
                kosten += k
                res.umsatz_verkauf += b["wert"]
                res.orders += 1
                if steuer:
                    gewinn = erloes - b["basis"]
                    if gewinn > 0:
                        st = STEUER * max(0.0, gewinn - res.verlusttopf)
                        res.verlusttopf = max(0.0, res.verlusttopf - gewinn)
                        res.kasse -= st
                        res.steuer += st
                    else:
                        res.verlusttopf -= gewinn
            if kauf and res.kasse > gebuehr * len(kauf):
                je = res.kasse / len(kauf)
                for x in kauf:
                    k = je * spread + gebuehr
                    bestand[x] = {"wert": je - k, "basis": je, "kauf_datum": str(t.date()), "kauf_wert": je - k}
                    kosten += k
                    res.orders += 1
                res.kasse = 0.0
            res.kosten += kosten
            res.in_kasse = not bestand
            res.wechsel.append({"datum": s["datum"], "ausgefuehrt": str(t.date()), "verkauf": verkauf, "kauf": kauf,
                                "kasse": kasse, "kosten": round(kosten, 2), "ohne_kurs": ohne_kurs,
                                "regime_abstand": s.get("regime_abstand")})
        werte[t] = sum(b["wert"] for b in bestand.values()) + res.kasse
        vorher = t
    res.werte = pd.Series(werte, dtype=float)
    res.bestand = bestand
    return res


def _woche(index: pd.DatetimeIndex) -> list[tuple[int, int]]:
    return [tuple(t.isocalendar()[:2]) for t in index]


def gleichgewichtet(kurse: pd.DataFrame, index: pd.DatetimeIndex, ab: pd.Timestamp, startwert: float = STARTWERT) -> pd.Series:
    """Gleichgewichteter Markt: alle Aktien zu gleichen Teilen, am ersten Handelstag jeder Kalenderwoche neu gleich
    gewichtet, dazwischen gehalten (wie das Depot, ohne Kosten). Startet am Tag ab mit startwert."""
    if kurse is None or kurse.empty or ab is None:
        return pd.Series(dtype=float)
    F = kurse.reindex(kurse.index.union(index)).ffill(limit=5).reindex(index).loc[ab:]
    if F.empty:
        return pd.Series(dtype=float)
    out, wert, basis = {}, startwert, None
    gruppen: dict[tuple[int, int], list] = {}
    for t, w in zip(F.index, _woche(F.index)):
        gruppen.setdefault(w, []).append(t)
    for tage in gruppen.values():
        d0 = tage[0]
        if basis is not None:  # alte Gewichte bis zum Schluss des ersten Wochentags gehalten, dann neu gewichtet
            wert = wert * _mittel(F.loc[d0] / F.loc[basis])
        p0 = F.loc[d0]
        for d in tage:
            out[d] = wert * _mittel(F.loc[d] / p0)
        basis = d0
    return pd.Series(out, dtype=float)


def _mittel(r: pd.Series) -> float:
    r = r[np.isfinite(r)].clip(0.2, 5.0)  # Datenfehler (Einheitensprung, Ausreißer) nicht überbewerten
    return float(r.mean()) if len(r) else 1.0


def gehalten(kurse: pd.DataFrame | None, ab: pd.Timestamp, index: pd.DatetimeIndex, startwert: float = STARTWERT) -> pd.Series:
    """Gleiche Teile der Vergleichswerte, am Tag ab gekauft und gehalten, ohne Kosten; auf index ausgerichtet."""
    if kurse is None or kurse.empty or ab is None:
        return pd.Series(dtype=float)
    k = kurse.reindex(kurse.index.union(index)).ffill(limit=5).reindex(index).loc[ab:]
    if k.empty:
        return pd.Series(dtype=float)
    basis = k.bfill().iloc[0]
    teile = [k[c] / basis[c] for c in k.columns if pd.notna(basis[c]) and basis[c] > 0]
    if not teile:
        return pd.Series(dtype=float)
    return pd.concat(teile, axis=1).mean(axis=1) * startwert


def etf_nach_steuer(wert: float | None, startwert: float = STARTWERT) -> float | None:
    """Welt-ETF bei Verkauf heute: 30 % Teilfreistellung (Aktienfonds). Die Vorabpauschale ist vereinfacht nicht
    gerechnet; sie wird beim Verkauf angerechnet und verschiebt nur den Zeitpunkt."""
    if wert is None:
        return None
    return float(wert - STEUER * (1 - TEILFREISTELLUNG) * max(0.0, wert - startwert))


def max_rueckgang(werte: pd.Series) -> float | None:
    if werte is None or len(werte) < 2:
        return None
    return float((werte / werte.cummax() - 1).min())


def wochenwerte(s: pd.Series) -> pd.Series:
    """Letzter Wert jeder Kalenderwoche. Wochen- statt Tagesrenditen: verschiedene Börsenschlusszeiten verzerren
    tägliche Vergleiche, vor allem im Markt Welt."""
    s = s.dropna()
    if s.empty:
        return s
    return s.groupby(pd.Index(_woche(s.index)), sort=False).last()


def statistik(werte: pd.Series, markt: pd.Series) -> dict:
    """Abweichung zum gleichgewichteten Markt, „Jahre nötig“ und, erst ab 52 Wochen, t-Wert mit Mehrfachtest-Hürde."""
    from .statistik import multitest

    w = wochenwerte(werte)
    m = wochenwerte(markt.reindex(werte.index).ffill())
    ex = (w.pct_change() - m.pct_change()).dropna()
    n = len(ex)
    out: dict = {"wochen": n}
    if n >= MIN_WOCHEN_TE and ex.std() > 0:
        out["te_pa"], out["te_annahme"] = float(ex.std() * math.sqrt(52)), False
    else:
        out["te_pa"], out["te_annahme"] = TE_ANNAHME, True
    out["jahre_noetig"] = (2 * out["te_pa"] / ZIEL_VORSPRUNG) ** 2
    if n >= MIN_WOCHEN_T and ex.std() > 0:
        t = float(ex.mean() / ex.std() * math.sqrt(n))
        mt = multitest(t, N_DEPOTS)
        out.update({"t_wert": t, "huerde": mt["hurdle"], "t_text": mt["text"]})
    return out


def kennzahlen(res: Ergebnis, markt: pd.Series, index_r: pd.Series, welt: pd.Series, gebuehr: float,
               startwert: float = STARTWERT) -> dict:
    werte = res.werte
    if werte.empty:
        return {"tage": 0}
    r = float(werte.iloc[-1] / startwert - 1)
    out = {"tage": len(werte) - 1, "wert": round(float(werte.iloc[-1]), 2), "rendite": r,
           "max_dd": max_rueckgang(werte), "kosten": round(res.kosten, 2), "kosten_pct": res.kosten / startwert,
           "orders": res.orders, "umschlag": res.umsatz_verkauf / float(werte.mean()),
           "kosten_test": round(res.kosten + res.orders * max(0.0, GEBUEHR_TEST - gebuehr), 2)}
    for name, b in (("markt", markt), ("index", index_r), ("welt", welt)):
        b = b.reindex(werte.index).ffill().dropna() if b is not None and len(b) else pd.Series(dtype=float)
        if len(b):
            out[f"{name}_rendite"] = float(b.iloc[-1] / b.iloc[0] - 1)
    if "markt_rendite" in out:
        out["vorsprung"] = r - out["markt_rendite"]
    if "welt_rendite" in out:
        out["vorsprung_welt"] = r - out["welt_rendite"]
    if markt is not None and len(markt):
        out.update(statistik(werte, markt))
    return out


def _f(v, n=4):
    if isinstance(v, (bool, np.bool_)):
        return bool(v)
    if isinstance(v, (int, np.integer)):
        return int(v)
    if isinstance(v, str) or v is None:
        return v
    return None if not math.isfinite(float(v)) else round(float(v), n)


def _basis100(s: pd.Series, index: pd.DatetimeIndex) -> list:
    if s is None or s.empty:
        return [None] * len(index)
    x = s.reindex(index) / STARTWERT * 100
    return [None if pd.isna(v) else round(float(v), 2) for v in x]


# ------------------------------------------------------------------ Lauf

def _liste(r) -> dict:
    tick = r.tickers.split(",")
    liste = r.liste.split(",") if isinstance(getattr(r, "liste", None), str) and r.liste else tick
    reg = getattr(r, "regime", None)
    abst = getattr(r, "regime_abstand", None)
    teile = lambda name: v.split(",") if isinstance(v := getattr(r, name, None), str) and v else []  # noqa: E731
    return {"datum": r.datum, "tickers": tick, "liste": liste,
            "bremse": teile("liste_bremse"), "breit": teile("liste_breit"),
            "regime": None if reg is None or pd.isna(reg) else int(reg),
            "regime_abstand": None if abst is None or pd.isna(abst) else float(abst),
            "regime_stand": r.regime_stand if isinstance(getattr(r, "regime_stand", None), str) else None}


def berechnen(signale: pd.DataFrame, kurse_eur: pd.DataFrame, extra: dict, namen: dict[tuple[str, str], str],
              heute: date) -> dict:
    """Alle Depots aus festen Listen und Euro-Kursen. kurse_eur: Spalten "Markt:Ticker" (alle Aktien des Universums;
    dasselbe Kürzel gibt es in zwei Märkten, z. B. MRK). extra: {"index": {Markt: DataFrame}, "welt": Series,
    "kasse": Series}. Ergebnis im Format von data/web/depot.json."""
    maerkte: dict[str, dict] = {}
    for market in DEPOT_MAERKTE:
        sig_m = signale[signale["market"] == market]
        if sig_m.empty:
            continue
        spalten = [c for c in kurse_eur.columns if c.startswith(f"{market}:")]
        uni = kurse_eur[spalten].copy()
        uni.columns = [c.split(":", 1)[1] for c in uni.columns]
        uni = uni.dropna(how="all")
        if uni.empty:
            continue
        kal = uni.index[uni.notna().sum(axis=1) >= max(1, MIN_ABDECKUNG * uni.notna().any().sum())]
        uni = uni.reindex(kal)
        gebuehr, spread = GEBUEHR_EUR.get(market, 1.0), SPREAD_BPS.get(market, 15)
        profile, erster = {}, None
        for profil in PROFILES:
            sp = sig_m[sig_m["profil"] == profil]
            if sp.empty:
                continue
            liste = [_liste(r) for r in sp.itertuples()]
            for s, k in zip(liste, kasse_flags(liste)):
                s["kasse"] = k
            teil = {
                "voll": simulieren(liste, uni, HALTE_RANG, spread_bps=spread, gebuehr=gebuehr),
                "ohne_puffer": simulieren(liste, uni, None, spread_bps=spread, gebuehr=gebuehr),
                "regel": simulieren(liste, uni, HALTE_RANG, kasse_regel=True, spread_bps=spread, gebuehr=gebuehr,
                                    kasse_kurs=extra.get("kasse")),
                "steuer": simulieren(liste, uni, HALTE_RANG, steuer=True, spread_bps=spread, gebuehr=gebuehr),
            }
            bremse = [{**s, "liste": list(dict.fromkeys(s["tickers"] + s["bremse"]))} for s in liste if s["bremse"]]
            if bremse:
                teil["bremse"] = simulieren(bremse, uni, BREMSE_RANG + TOP_N, spread_bps=spread, gebuehr=gebuehr)
            breit = [{**s, "tickers": s["breit"][:BREIT_N], "liste": s["breit"]} for s in liste if s["breit"]]
            if breit:
                teil["breit"] = simulieren(breit, uni, BREIT_HALTE, spread_bps=spread, gebuehr=gebuehr, n_werte=BREIT_N)
            for res in teil.values():
                if not res.werte.empty:
                    erster = res.werte.index[0] if erster is None else min(erster, res.werte.index[0])
            profile[profil] = (liste, teil)
        if not profile:
            continue
        index = kal[kal >= erster] if erster is not None else pd.DatetimeIndex([])
        markt = gleichgewichtet(uni, index, erster) if erster is not None else pd.Series(dtype=float)
        idx_r = gehalten(extra.get("index", {}).get(market), erster, index)
        welt_k = extra.get("welt")
        welt = gehalten(welt_k.to_frame("w") if welt_k is not None and len(welt_k) else None, erster, index)
        out_p = {}
        for profil, (liste, teil) in profile.items():
            voll = teil["voll"]
            gesamt = sum(x["wert"] for x in voll.bestand.values()) + voll.kasse
            letzte = liste[-1]
            rang = {t: i + 1 for i, t in enumerate(letzte["liste"])}
            bestand = [{"t": x, "n": namen.get((x, market), x), "seit": pos["kauf_datum"],
                        "gewicht": _f(pos["wert"] / gesamt if gesamt else None),
                        "rendite": _f(pos["wert"] / pos["kauf_wert"] - 1 if pos["kauf_wert"] else None),
                        "rang": rang.get(x), "kurs_alt": _kurs_alt(uni, x)}
                       for x, pos in sorted(voll.bestand.items(), key=lambda kv: -kv[1]["wert"])]
            varianten = {}
            for var, res in teil.items():
                k = kennzahlen(res, markt, idx_r, welt, gebuehr)
                varianten[var] = {"w": _basis100(res.werte, index), **{a: _f(v) for a, v in k.items()},
                                  "in_kasse": res.in_kasse, "kasse": round(res.kasse, 2)}
            st = teil["steuer"]
            varianten["steuer"].update({"steuer_gezahlt": round(st.steuer, 2), "verlusttopf": round(st.verlusttopf, 2),
                                        "wert_nach_steuer": _f(st.wert_nach_steuer(), 2)})
            out_p[profil] = {
                "varianten": varianten,
                "bestand": bestand,
                "wechsel": [{**w, "verkauf": [[t, namen.get((t, market), t)] for t in w["verkauf"]],
                             "kauf": [[t, namen.get((t, market), t)] for t in w["kauf"]]} for w in voll.wechsel],
                "wechsel_regel": [{"datum": w["datum"], "kasse": w["kasse"], "abstand": _f(w["regime_abstand"])}
                                  for w in teil["regel"].wechsel],
                "offen": ({"datum": voll.offen["datum"],
                           "tickers": [[t, namen.get((t, market), t)] for t in voll.offen["tickers"]]}
                          if voll.offen else None),
                "liste": {"datum": letzte["datum"], "regime": letzte.get("regime"),
                          "regime_abstand": _f(letzte.get("regime_abstand")), "regime_stand": letzte.get("regime_stand"),
                          "kasse": bool(letzte.get("kasse")),
                          "tickers": [[t, namen.get((t, market), t)] for t in letzte["tickers"]]},
            }
        welt_wert = float(welt.iloc[-1]) if len(welt.dropna()) else None
        maerkte[market] = {
            "d": [str(t.date()) for t in index],
            "markt": _basis100(markt, index), "index": _basis100(idx_r, index), "welt": _basis100(welt, index),
            "markt_n": int(uni.notna().any().sum()),
            "index_info": {"label": INDEX[market]["label"], "text": INDEX[market]["text"]},
            "welt_nach_steuer": _f(etf_nach_steuer(welt_wert), 2),
            "gebuehr": gebuehr, "spread_bps": spread,
            "profile": out_p,
        }
    stand = max((m["d"][-1] for m in maerkte.values() if m["d"]), default=None)
    return {"erstellt": heute.isoformat(), "start": START.isoformat(), "kurs_stand": stand,
            "regel_version": REGEL_VERSION, "festgelegt": FESTGELEGT, "auswertung": AUSWERTUNG,
            "haupt": hauptkennzahl(maerkte),
            "welt_info": {"label": WELT["label"], "text": WELT["text"]}, "kasse_info": KASSE["text"],
            "annahmen": {"startwert": STARTWERT, "top_n": TOP_N, "halte_rang": HALTE_RANG, "gebuehr_eur": GEBUEHR_EUR,
                         "spread_bps": SPREAD_BPS, "gebuehr_test": GEBUEHR_TEST, "regime_band": REGIME_BAND,
                         "steuer": STEUER, "te_annahme": TE_ANNAHME, "min_wochen_t": MIN_WOCHEN_T,
                         "ziel_vorsprung": ZIEL_VORSPRUNG, "n_depots": N_DEPOTS, "bremse_rang": BREMSE_RANG,
                         "breit_n": BREIT_N, "breit_halte": BREIT_HALTE, "neben_start": NEBEN_START.isoformat()},
            "maerkte": maerkte}


def hauptkennzahl(maerkte: dict) -> dict:
    """Vorab festgelegte Hauptkennzahl: durchschnittlicher Vorsprung aller Depots (mit Haltepuffer, nach Kosten)
    gegen ihren gleichgewichteten Markt. Ab 12 Monaten zusätzlich ein t-Wert auf den Monatsdurchschnitten."""
    vors, monat = [], []
    for m in maerkte.values():
        if not m["d"]:
            continue
        d = pd.to_datetime(m["d"])
        mk = pd.Series(m["markt"], index=d, dtype=float)
        for p in m["profile"].values():
            v = p["varianten"]["voll"]
            if v.get("vorsprung") is not None:
                vors.append(v["vorsprung"])
            w = pd.Series(v["w"], index=d, dtype=float)
            ex = (w.resample("ME").last().pct_change() - mk.resample("ME").last().pct_change()).dropna()
            if len(ex):
                monat.append(ex)
    out = {"n_depots": len(vors), "vorsprung_mittel": _f(float(np.mean(vors))) if vors else None, "monate": 0}
    if monat:
        mittel = pd.concat(monat, axis=1).mean(axis=1).dropna()
        out["monate"] = int(len(mittel))
        if len(mittel) >= 12 and mittel.std() > 0:
            out["t_wert"] = _f(float(mittel.mean() / mittel.std() * math.sqrt(len(mittel))), 2)
    return out


def _kurs_alt(k: pd.DataFrame, x: str) -> str | None:
    """Letzter echter Kurs, wenn er mehr als 7 Tage vor dem letzten Handelstag liegt (Handel ausgesetzt, Übernahme)."""
    if k.empty or x not in k or k[x].dropna().empty:
        return None
    letzter = k[x].last_valid_index()
    return str(letzter.date()) if letzter < k.index[-1] - pd.Timedelta(days=7) else None


def kurse_laden(signale: pd.DataFrame, heute: date) -> tuple[pd.DataFrame, dict, list[str]]:
    """Euro-Kurse des ganzen Universums (für den gleichgewichteten Markt) ab kurz vor dem Start, dazu Index-ETFs,
    Welt-ETF und Geldmarkt-ETF. Nur Kurse, keine KI."""
    from .sources import yahoo
    from .universe import load_universe

    ab = START - timedelta(days=10)
    paare = {(u["ticker"], u["market"]) for u in load_universe()}
    for spalte in ("tickers", "liste", "liste_bremse", "liste_breit"):
        if spalte in signale:
            paare |= {(t, m) for m, ts in zip(signale["market"], signale[spalte]) if isinstance(ts, str)
                      for t in ts.split(",") if t}
    sym = {symbol(t, m): (t, m) for t, m in sorted(paare)}
    isym = {s: (m, cur) for m, b in INDEX.items() for s, cur in b["symbole"].items()}
    roh = bereinigen(yahoo.fetch_prices(list(sym) + list(isym) + [WELT["symbol"], KASSE["symbol"]], start=ab), heute)
    cur = {s: waehrung(t, m) for s, (t, m) in sym.items()} | {s: c for s, (m, c) in isym.items()}
    codes = sorted({c for c in cur.values() if c != "EUR"})
    fx = yahoo.fetch_fx_history(codes, ab) if codes else pd.DataFrame()
    eur, fehlt = in_euro(roh, cur, fx)
    aktien = eur[[s for s in sym if s in eur]].rename(columns={s: f"{sym[s][1]}:{sym[s][0]}" for s in sym})
    extra = {"index": {m: eur[[s for s, (mm, _) in isym.items() if mm == m and s in eur]] for m in INDEX},
             "welt": eur[WELT["symbol"]] if WELT["symbol"] in eur else pd.Series(dtype=float),
             "kasse": eur[KASSE["symbol"]] if KASSE["symbol"] in eur else pd.Series(dtype=float)}
    log.info("Depot: Kurse für %d von %d Aktien", aktien.shape[1], len(sym))
    if fehlt:
        log.warning("Depot: Wechselkurs fehlt für %s, diese Werte unumgerechnet", ", ".join(fehlt))
    return aktien, extra, fehlt


def stand_speichern(conn, lauf: str, daten: dict) -> None:
    rows = []
    for market, m in daten["maerkte"].items():
        for profil, p in m["profile"].items():
            for var, v in p["varianten"].items():
                rows.append((lauf, market, profil, var, m["d"][-1] if m["d"] else None, v.get("tage"), v.get("wert"),
                             v.get("rendite"), v.get("markt_rendite"), v.get("max_dd"), v.get("kosten"), v.get("orders")))
    conn.executemany("INSERT OR REPLACE INTO depot_stand(lauf, market, profil, variante, kurs_stand, tage, wert, rendite, "
                     "bench_rendite, max_dd, kosten, orders) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)


def genug_kurse(kurse: pd.DataFrame, soll: int) -> bool:
    """Sperrt Yahoo mitten im Lauf, darf ein fast leeres Ergebnis den bisherigen Verlauf nicht ersetzen."""
    return kurse.shape[1] >= GENUG * soll and kurse.tail(5).notna().any().sum() >= GENUG * soll


def run(heute: date | None = None) -> int:
    from .universe import load_universe

    heute = heute or date.today()
    with db.connect() as conn:
        neu = signale_aktualisieren(conn, heute)
        signale = signale_laden(conn)
    if signale.empty:
        log.info("Depot: noch keine Rangliste ab %s", START.isoformat())
        return 0
    log.info("Depot: %d Listen neu, %d Wochen seit %s", neu, signale["datum"].nunique(), START.isoformat())
    kurse, extra, ohne_fx = kurse_laden(signale, heute)
    if not genug_kurse(kurse, len(load_universe())):
        log.error("Depot: zu wenige Kurse (%d Aktien), der bisherige Stand bleibt", kurse.shape[1])
        return 1
    namen = {(u["ticker"], u["market"]): u["name"] for u in load_universe()}
    daten = berechnen(signale, kurse, extra, namen, heute)
    daten["ohne_fx"] = ohne_fx
    with db.connect() as conn:
        stand_speichern(conn, datetime.now(timezone.utc).isoformat(timespec="seconds"), daten)
    WEB_PATH.parent.mkdir(parents=True, exist_ok=True)
    WEB_PATH.write_text(json.dumps(daten, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    log.info("Depot: Kurse bis %s, Vorsprung zum gleichgewichteten Markt: %s", daten["kurs_stand"], ", ".join(
        f"{m} {p} {_pct(v['varianten']['voll'].get('vorsprung'))}" for m, x in daten["maerkte"].items()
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
    h = d.get("haupt", {})
    termine = ", ".join(date.fromisoformat(x).strftime("%d.%m.%Y") for x in d.get("auswertung", []))
    lines = [f"## Top-5-Depot (Paper-Depot seit {start}, Regeln Version {d.get('regel_version', 1)}, Kurse bis "
             f"{d.get('kurs_stand') or '–'})", "",
             "Virtuell je 10.000 €, Kauf aus den Top 5, Halten bis Rang 15, höchstens eine Umstellung je Woche, Kosten je "
             "Order plus Spread, in Euro. Hauptvergleich: der gleichgewichtete eigene Markt. Kurze Laufzeit: statistisch "
             "nicht aussagekräftig.", "",
             f"Hauptkennzahl (vorab festgelegt): Vorsprung der {h.get('n_depots', 0)} Depots gegen ihren gleichgewichteten "
             f"Markt im Schnitt {_pct(h.get('vorsprung_mittel'))}. Auswertung erst am {termine}.", "",
             "| Markt | Profil | Depot | Markt gleichgew. | Vorsprung | ohne Puffer | Kasse-Regel | Welt-ETF | Orders | Wochen |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for market, m in d["maerkte"].items():
        for p in PROFILES:
            x = m["profile"].get(p)
            if not x:
                continue
            v, o, r = x["varianten"]["voll"], x["varianten"]["ohne_puffer"], x["varianten"]["regel"]
            lines.append(f"| {MARKETS[market]} | {PROFILES[p]['label']}{' (Briefing)' if p == profil else ''} | "
                         f"{_pct(v.get('rendite'))} | {_pct(v.get('markt_rendite'))} | {_pct(v.get('vorsprung'))} | "
                         f"{_pct(o.get('rendite'))} | {_pct(r.get('rendite'))}{' (Kasse)' if r.get('in_kasse') else ''} | "
                         f"{_pct(v.get('welt_rendite'))} | {v.get('orders', 0)} | {v.get('wochen', 0)} |")
    lines.append("")
    neben = []
    for key, label in (("bremse", "Handelsbremse (halten bis Rang 30)"), ("breit", "Breit (25 Werte)")):
        werte = [x["varianten"][key]["vorsprung"] for m in d["maerkte"].values() for x in m["profile"].values()
                 if x["varianten"].get(key, {}).get("vorsprung") is not None]
        if werte:
            neben.append(f"{label}: {_pct(float(np.mean(werte)))} gegen den Markt")
    if neben:
        lines += ["Nebenlinien im Schnitt (kürzere Laufzeit, nicht direkt vergleichbar): " + "; ".join(neben) + ".", ""]
    for market, m in d["maerkte"].items():
        x = m["profile"].get(profil)
        if not x:
            continue
        teile = [f"{n} ({t})" for t, n in x["liste"]["tickers"]]
        a = x["liste"].get("regime_abstand")
        lines.append(f"- {MARKETS[market]}, Top 5 vom {x['liste']['datum']}: {', '.join(teile)}. Markt "
                     f"{'–' if a is None else _pct(a)} zur 200-Tage-Linie"
                     f"{', Kasse-Regel hält Kasse' if x['liste'].get('kasse') else ''}.")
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
