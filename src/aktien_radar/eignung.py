"""Messwerte für den persönlichen Kriterien-Check auf der Ranglisten-Seite (Feld `kz` in ranking.json).

Der Rang sagt nur, wie eine Aktie im Vergleich zu anderen dasteht. Der Kriterien-Check fragt etwas anderes:
Erfüllt sie feste, selbst gewählte Mindestwerte? Hier werden nur die Messwerte gerechnet, für alle gleich.
Die persönlichen Schwellen stehen NICHT in diesem (öffentlichen) Repo, sondern im privaten Speicher der Seite.

Fehlt ein Wert oder ist er rechnerisch sinnlos (z. B. Wachstum ab einem Verlustjahr), bleibt er leer. Die Seite
zeigt dann „nicht prüfbar“ und wertet das nie als erfüllt. Kein Wert hier ändert den Rang.
"""

from __future__ import annotations

import io
import json
import logging
import math

import pandas as pd

from .factors import MINOR_UNITS, fin_kind

log = logging.getLogger("aktien_radar")

JAHRE = 3                 # Wachstum über drei Geschäftsjahre = vier Abschlüsse
MIN_JAHRE = 1.8           # weniger als zwei Jahre Abstand ist kein Mehrjahres-Wachstum
FIN_SPRUNG = 1.6          # ab diesem Sprung von Jahr zu Jahr sagt der Umsatz einer Bank oder Versicherung nichts über Wachstum
SCHAETZUNG_MAX = 8.0      # mehr als verachtfachen soll sich der Gewinn in einem Jahr: fast immer ein Datenfehler
EINMAL_FAKTOR = 2.0       # letzter Gewinn mindestens doppelt so hoch wie der erwartete: Einmalgewinn oder Einbruch


def _ok(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _reihe(fin: pd.DataFrame, spalte: str) -> pd.Series:
    if fin is None or fin.empty or spalte not in fin:
        return pd.Series(dtype=float)
    return pd.to_numeric(fin[spalte].iloc[-(JAHRE + 1):], errors="coerce").dropna()


def wachstum_pro_jahr(s: pd.Series) -> float | None:
    """Durchschnittliches Wachstum pro Jahr vom ersten zum letzten Abschluss. Nur bei positivem Anfang und Ende."""
    if len(s) < 3:
        return None
    jahre = (s.index[-1] - s.index[0]).days / 365.25
    if jahre < MIN_JAHRE or s.iloc[0] <= 0 or s.iloc[-1] <= 0:
        return None
    return float((s.iloc[-1] / s.iloc[0]) ** (1 / jahre) - 1)


def ganzer_umsatz(gesamt: pd.Series, operativ: pd.Series, gewinn: pd.Series) -> pd.Series:
    """Yahoos Gesamtumsatz je Jahr. In wenigen Jahren steht dort Unsinn (negativ oder ein Tausendstel); passt dann der operative
    Umsatz zum Gewinn, gilt der. Sonst hätte eine Firma mit 23 Mrd. Umsatz eine Marge von minus 1.800 %."""
    out = gesamt.copy()
    for t, v in gesamt.items():
        o, g = operativ.get(t), gewinn.get(t)
        if o is None or not o > 0 or 0.4 <= v / o <= 2.5:
            continue
        if v <= 0 or (g is not None and abs(g) > v and abs(g) <= o):
            out[t] = o
    return out


def schuldenreihe(fin: pd.DataFrame) -> pd.DataFrame:
    """Schulden, Bargeld und EBITDA je Jahr. Zwei Lücken lassen sich streng füllen, immer zulasten der Firma:
    Fehlt die Schuldensumme (oft, weil es keine gibt) und das Bargeld deckt schon alle Verbindlichkeiten, gelten diese als Schulden.
    Fehlt das EBITDA, zählt das kleinere EBIT."""
    z = lambda s: pd.to_numeric(fin[s], errors="coerce") if s in fin else pd.Series(float("nan"), index=fin.index)
    k = pd.DataFrame({s: z(s) for s in ("debt", "cash", "ebitda")})
    liab, ebit = z("liab"), z("ebit")
    k["debt"] = k["debt"].fillna(liab.where(liab <= k["cash"]))
    k["ebitda"] = k["ebitda"].fillna(ebit.where(ebit > 0))
    return k.dropna()


def aus_abschluss(fin: pd.DataFrame, finanzfirma: bool = False, verwalter: bool = False) -> dict:
    """fin: eine Zeile je Geschäftsjahr, älteste zuerst (strategien.tidy)."""
    umsatz, gewinn, fcf = _reihe(fin, "umsatz_gesamt"), _reihe(fin, "net"), _reihe(fin, "fcf")
    if not len(umsatz):  # älterer Zwischenspeicher oder Yahoo ohne „Total Revenue“
        umsatz = _reihe(fin, "revenue")
    operativ = _reihe(fin, "umsatz_operativ")
    if len(operativ) and (not len(umsatz) or operativ.index[-1] > umsatz.index[-1]):
        umsatz = operativ  # Yahoo führt den Gesamtumsatz nicht bis zum neuesten Jahr: sonst wäre die Marge Jahre alt
    umsatz = ganzer_umsatz(umsatz, operativ, gewinn)
    out: dict = {"ug": wachstum_pro_jahr(umsatz), "gg": wachstum_pro_jahr(gewinn), "fg": wachstum_pro_jahr(fcf),
                 "mg": None, "nd": None, "gj": str(umsatz.index[-1].date()) if len(umsatz) else ""}
    if not finanzfirma and len(umsatz) > 1 and 330 <= (umsatz.index[-1] - umsatz.index[-2]).days <= 400 and umsatz.iloc[-2:].min() > 0:
        out["u1"] = float(umsatz.iloc[-1] / umsatz.iloc[-2] - 1)  # letztes Geschäftsjahr; laut studie_verkauf.py das brauchbarste Warnzeichen
    # zweite Umsatz-Definition: Weicht das Wachstum deutlich ab, zeigt die Seite beide Werte statt eines beliebigen
    zweit = wachstum_pro_jahr(operativ)
    if out["ug"] is not None and zweit is not None and abs(zweit - out["ug"]) >= 0.01:
        out["ug2"] = zweit
    gemeinsam = umsatz.index.intersection(gewinn.index)  # Yahoo hat vom neuesten Jahr manchmal erst den Umsatz
    if len(gemeinsam) and umsatz[gemeinsam[-1]] > 0:
        marge = float(gewinn[gemeinsam[-1]] / umsatz[gemeinsam[-1]])
        if marge <= 1:
            out["mg"] = marge
            if gemeinsam[-1] != umsatz.index[-1]:
                out["mgj"] = str(gemeinsam[-1].date())  # Marge noch aus dem Vorjahr: Der Gewinn des neuesten Jahres fehlt
        else:  # mehr Gewinn als Umsatz: meist Beteiligungserträge, als Marge sinnlos
            out["mgx"] = 1
    if not finanzfirma and fin is not None and {"net", "fcf"} <= set(fin):
        k = fin[["net", "fcf"]].apply(pd.to_numeric, errors="coerce").dropna().iloc[-JAHRE:]
        if len(k) == JAHRE:  # Gewinn UND freier Cashflow in jedem der letzten drei Jahre positiv?
            schlecht = [str(i.year) for i, z in k.iterrows() if z["net"] <= 0 or z["fcf"] <= 0]
            out["gp"], out["gpj"] = int(not schlecht), ", ".join(schlecht)
    if finanzfirma and any(a <= 0 or not 1 / FIN_SPRUNG <= b / a <= FIN_SPRUNG for a, b in zip(umsatz, umsatz.iloc[1:])):
        out["ug"] = None  # Versicherer: Kapitalerträge und neue Bilanzregeln lassen den Umsatz springen, das ist kein Wachstum
        out.pop("ug2", None)
    if finanzfirma:
        out["fin"] = 1  # Schulden gehören bei Banken und Versicherern zum Geschäft: nicht prüfbar
        return out
    if verwalter:
        out["am"] = 1  # Vermögensverwalter: Schulden und EBITDA enthalten das verwaltete Geschäft
        return out
    if fin is not None and {"debt", "cash", "ebitda"} <= set(fin):
        k = schuldenreihe(fin)
        if len(k):
            z = k.iloc[-1]
            if z["ebitda"] > 0:
                out["nd"] = float((z["debt"] - z["cash"]) / z["ebitda"])
            else:
                out["ev"] = 1  # operativer Verlust: Schulden lassen sich daraus nicht zurückzahlen
    return out


def einmalgewinn(kgv_alt, kgv_neu) -> bool:
    """Wirkt die Aktie nur günstig, weil der letzte Gewinn weit über dem erwarteten lag?"""
    return bool(_ok(kgv_alt) and _ok(kgv_neu) and kgv_alt > 0 and kgv_neu >= EINMAL_FAKTOR * kgv_alt)


def schaetzung_unplausibel(kgv_alt, kgv_lfd, kgv_neu) -> bool:
    """Passt das KGV auf den erwarteten Gewinn nicht zu den beiden anderen? Nach Aktiensplits rechnet Yahoo den Kurs um, die Schätzung
    aber oft monatelang nicht (Dino Polska: 2,1 statt rund 21). Nur wenn die Firma klar Gewinn macht, das laufende Jahr nicht
    widerspricht und sich der Gewinn in einem Jahr mehr als verachtfachen müsste."""
    if not (_ok(kgv_alt) and _ok(kgv_neu) and 0 < kgv_alt < 150 and kgv_neu > 0):
        return False
    if _ok(kgv_lfd) and not 0.5 <= kgv_lfd / kgv_alt <= 2:
        return False
    return min(kgv_alt, kgv_lfd if _ok(kgv_lfd) else kgv_alt) / kgv_neu > SCHAETZUNG_MAX


def boersenwert_eur(market_cap, kurs, kurs_eur, waehrung) -> float | None:
    """Börsenwert in Mrd. €. Der Wechselkurs steckt schon in Kurs und Euro-Kurs (London: Kurs in Pence)."""
    if not (_ok(market_cap) and _ok(kurs) and _ok(kurs_eur) and kurs > 0):
        return None
    haupt = kurs / 100 if waehrung in MINOR_UNITS else kurs
    return market_cap * kurs_eur / haupt / 1e9


def _r(v, n):
    return round(float(v), n) if _ok(v) else None


def web(fin: pd.DataFrame, finanzfirma: bool, *, verwalter: bool = False, umsatz_quartal=None, kgv_neu=None, kgv_lfd=None, kgv_alt=None,
        market_cap=None, kurs=None, kurs_eur=None, waehrung=None) -> dict:
    """Kompakte Form für ranking.json; Anteile in Prozent. Leere Felder fehlen ganz, damit die Datei klein bleibt."""
    a = aus_abschluss(fin, finanzfirma, verwalter)
    falsch = schaetzung_unplausibel(kgv_alt, kgv_lfd, kgv_neu)
    if falsch:
        kgv_neu = None
    out = {**{k: _r(a[k] * 100, 1) if _ok(a.get(k)) else None for k in ("ug", "ug2", "gg", "fg", "mg", "u1")},
           "nd": _r(a["nd"], 2), "gj": a["gj"], "fin": a.get("fin"), "ev": a.get("ev"),
           "gp": a.get("gp"), "gpj": a.get("gpj"), "mgx": a.get("mgx"), "mgj": a.get("mgj"), "am": a.get("am"),
           "uq": _r(umsatz_quartal * 100, 1) if _ok(umsatz_quartal) else None,
           # negatives erwartetes KGV = erwarteter Verlust; bleibt stehen, damit die Seite es als verfehlt zeigt
           "kn": _r(kgv_neu, 1), "kl": _r(kgv_lfd, 1), "ka": _r(kgv_alt, 1),
           "mc": _r(boersenwert_eur(market_cap, kurs, kurs_eur, waehrung), 2),
           "knx": 1 if falsch else None, "eg": 1 if einmalgewinn(kgv_alt, kgv_neu) else None}
    return {k: v for k, v in out.items() if v is not None and v != ""}


def aus_sec_ergaenzen(fin: pd.DataFrame, sec: dict | None) -> pd.DataFrame:
    """Nach einer Meldung hat Yahoo wochenlang erst den Umsatz des neuen Jahres. Gewinn und freies Geld stehen dann schon im amtlichen
    Jahresbericht (sec_jahre: {Ende: {u, g, f}}). Ergänzt nur Fehlendes im neuesten Jahr und nur, wenn beide denselben Umsatz nennen und
    im letzten gemeinsamen Jahr auch bei diesem Wert übereinstimmen: Freies Geld grenzen beide sonst teils ganz verschieden ab."""
    if not sec or fin.empty or "net" not in fin or pd.notna(fin["net"].iloc[-1]):
        return fin
    ende, umsatz = fin.index[-1], next((float(fin[s].iloc[-1]) for s in ("umsatz_gesamt", "revenue", "umsatz_operativ") if s in fin and pd.notna(fin[s].iloc[-1])), None)
    amtlich = lambda tag: next((z for e, z in sec.items() if abs((pd.Timestamp(e) - tag).days) <= 10), {})
    treffer = [z for z in [amtlich(ende)] if z]

    def gleich_abgegrenzt(spalte, feld):
        for tag, wert in fin[spalte].iloc[:-1].dropna().iloc[::-1].items():
            if (b := amtlich(tag).get(feld)) is not None:
                return abs(float(wert) - b) <= 0.1 * max(abs(float(wert)), abs(b))
        return False
    if not umsatz or not treffer or not treffer[0].get("u") or abs(treffer[0]["u"] / umsatz - 1) > 0.02:
        return fin
    out = fin.copy()
    for spalte, feld in (("net", "g"), ("fcf", "f")):
        if treffer[0].get(feld) is not None and spalte in out and pd.isna(out[spalte].iloc[-1]) and gleich_abgegrenzt(spalte, feld):
            out[spalte] = out[spalte].astype(float)
            out.iloc[-1, out.columns.get_loc(spalte)] = float(treffer[0][feld])
    return out


def abschluesse(conn) -> dict[tuple[str, str], tuple[pd.DataFrame, bool]]:
    """Zwischengespeicherte Jahresabschlüsse je Aktie und ob es eine Bank oder ein Versicherer ist
    (nur dort sind Schulden Teil des Geschäfts; Börsenbetreiber oder Kartenanbieter bleiben prüfbar)."""
    out = {}
    try:
        rows = conn.execute("SELECT ticker, market, industry, daten FROM bilanz_cache").fetchall()
    except Exception:  # erster Lauf: Tabelle gibt es noch nicht
        return out
    try:
        sec = {r["ticker"]: json.loads(r["daten"]) for r in conn.execute("SELECT ticker, daten FROM sec_jahre")}
    except Exception:  # vor dem ersten Tenbagger-Lauf
        sec = {}
    for r in rows:
        fin = pd.DataFrame()
        if r["daten"]:
            try:
                fin = pd.read_json(io.StringIO(r["daten"]))
                fin.index = pd.to_datetime(fin.index)
                fin = fin.sort_index()
            except ValueError:
                fin = pd.DataFrame()
        if r["market"] == "US" and not fin.empty:
            fin = aus_sec_ergaenzen(fin, sec.get(r["ticker"]) or sec.get(r["ticker"].replace(".", "-")))
        out[(r["ticker"], r["market"])] = (fin, fin_kind(r["industry"]) is not None)
    return out
