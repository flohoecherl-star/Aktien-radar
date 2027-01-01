"""Gegenprobe der Kriterien mit den amtlichen Jahresberichten bei der US-Börsenaufsicht SEC.

Die Messwerte der Seite (`kz`) stammen aus Yahoo. Für US-Firmen liegen dieselben Geschäftsjahre auch aus den 10-K-Berichten vor
(Tabelle sec_jahre, gefüllt im Tenbagger-Schritt), für gut 100 Firmen außerhalb der USA aus 20-F und 40-F (sec_ausland.py). Hier werden vier Kriterien daraus ein zweites Mal gerechnet: Marge,
Umsatzwachstum über drei Jahre, drei Jahre Gewinn, freies Geld über drei Jahre. Die Seite zeigt beide Zahlen nebeneinander.

Reine Anzeige: Kein Wert hier ändert Messwerte, Kriterien, Note oder Rang. Weicht etwas ab, ist damit nicht gesagt, wer recht hat:
Verkauft eine Firma einen Teil, rechnet Yahoo die Vorjahre um, der alte Jahresbericht bleibt, wie er war (Feld `um`).
"""

from __future__ import annotations

from datetime import date

GLEICHES_ENDE = 10   # Tage, um die das Geschäftsjahresende abweichen darf (Garmin: 27.12. statt 31.12.)
PUNKTE = 1.0         # Prozentpunkte Abstand, bis zu denen zwei Werte als gleich gelten
UMSATZ_GLEICH = 0.01
QUARTAL_ANDERS = 5.0  # Prozentpunkte, ab denen Yahoos Quartalstabelle als falsch gilt
NEUERES_QUARTAL = 105  # Tage nach dem Quartalsende: Ab dann kann das nächste Quartal schon gemeldet sein


def _tage(a: str, b: str) -> int:
    return abs((date.fromisoformat(a[:10]) - date.fromisoformat(b[:10])).days)


def _jahr(sec: dict[str, dict], ende: str) -> str | None:
    return next((e for e in sec if _tage(e, ende) <= GLEICHES_ENDE), None)


def quartal(uq: float | None, sec: dict | None, stand: str, jahresumsatz: float | None) -> dict:
    """Umsatz des letzten Quartals gegen den Quartalsbericht (zahlen.sec_quartal): {uq: Wachstum laut SEC, uqe: Quartalsende, uqab: 1 bei
    Abweichung}. Leer, wenn sich nichts sicher sagen lässt: Yahoo nennt kein Quartalsende, und gleich nach einer Meldung ist es schon
    eins weiter als der letzte Bericht."""
    if uq is None or not sec:
        return {}
    werte = [w for w, u in sec["w"] if not jahresumsatz or u * 4 >= 0.5 * jahresumsatz]  # nur Nebenposten: nicht vergleichbar
    if not werte:
        return {}
    w = min(werte, key=lambda x: abs(x - uq))
    if abs(w - uq) <= PUNKTE:
        return {"uq": w, "uqe": sec["e"]}
    if sec.get("4") or _tage(stand, sec["e"]) > NEUERES_QUARTAL:
        return {}
    return {"uq": w, "uqe": sec["e"], "uqab": 1}


def quartalsreihe(uy: list[list] | None, sec: dict | None, jahresumsatz: float | None) -> list[list] | None:
    """Yahoos Quartalstabelle enthält vereinzelt falsche Umsätze (Cintas: 2,29 statt 3,01 Mrd. $) oder Vorjahre vor einem Teilverkauf
    (DuPont). Nennt der Quartalsbericht für dasselbe Quartal klar etwas anderes, gilt der Bericht; Ergebnis dann die Reihe mit
    berichtigtem neuesten Quartal, sonst None."""
    if not uy or not sec or sec.get("4") or _tage(uy[0][0], sec["e"]) > GLEICHES_ENDE:
        return None
    werte = [w for w, u in sec["w"] if jahresumsatz and u * 4 >= 0.5 * jahresumsatz]
    if not werte or min(abs(w - uy[0][1]) for w in werte) <= QUARTAL_ANDERS:
        return None
    return [[uy[0][0], min(werte, key=lambda w: abs(w - uy[0][1]))], *uy[1:]]


def pruefen(kz: dict, sec: dict[str, dict] | None, umsatz_yahoo: dict[str, float] | None = None) -> dict | None:
    """kz: Messwerte aus eignung.web/fundamente.kennzahlen. sec: {Geschäftsjahresende: {u, v, g, f}}. umsatz_yahoo: {Ende: Umsatz}.
    Ergebnis {e: Geschäftsjahresende im Bericht, mg, ug, ni3, ccs: Wert laut SEC, ab: [abweichende Kriterien], um: 1 bei umgerechneten
    Vorjahren} oder None, wenn es für dieses Geschäftsjahr nichts Vergleichbares gibt."""
    if not sec or not kz.get("gj") or kz.get("fin"):  # Banken und Versicherer: Umsatz ist in beiden Quellen etwas anderes
        return None
    ende = _jahr(sec, kz["gj"])
    if not ende:
        return None
    tage = sorted(sec)
    i, neu = tage.index(ende), sec[ende]
    yahoo_neu = next((u for e, u in (umsatz_yahoo or {}).items() if u and _tage(e, ende) <= GLEICHES_ENDE), None)
    if yahoo_neu and (neu.get("u") or 0) < 0.5 * yahoo_neu:  # nur ein kleiner Nebenposten gemeldet (Vermieter: Mieten stehen woanders)
        neu = {k: v for k, v in neu.items() if k not in ("u", "v")}
    out: dict = {"e": ende}
    ab: list[str] = []

    if kz.get("mg") is not None and not kz.get("mgj") and neu.get("g") is not None and (neu.get("u") or 0) > 0:
        # v: engerer Umsatzposten des Berichts. Trifft einer von beiden Yahoos Wert, ist die Zahl bestätigt
        werte = [round(neu["g"] / u * 100, 1) for u in (neu["u"], neu.get("v")) if u and u > 0]
        werte = [w for w in werte if abs(w) <= 100]  # mehr Gewinn als Umsatz: Der Bericht nennt den Umsatz unter einem anderen Posten
        if werte:
            out["mg"] = min(werte, key=lambda w: abs(w - kz["mg"]))
            if abs(out["mg"] - kz["mg"]) > PUNKTE:
                ab.append("mg")

    if kz.get("ug") is not None and i >= 3 and 1000 <= _tage(tage[i - 3], ende) <= 1200:
        alt = sec[tage[i - 3]]
        jahre = _tage(tage[i - 3], ende) / 365.25
        paare = [(neu.get("u"), alt.get("u")), (neu.get("v", neu.get("u")), alt.get("v", alt.get("u")))]  # ohne v sind beide Posten gleich
        werte = [round(((n / a) ** (1 / jahre) - 1) * 100, 1) for n, a in paare if (n or 0) > 0 and (a or 0) > 0]
        if werte:
            soll = [w for w in (kz["ug"], kz.get("ug2")) if w is not None]
            out["ug"] = min(werte, key=lambda w: min(abs(w - s) for s in soll))
            if min(abs(out["ug"] - s) for s in soll) > PUNKTE:
                ab.append("ug")
                y = {e[:10]: u for e, u in (umsatz_yahoo or {}).items() if u}
                gleich = lambda tag, wert: any(_tage(e, tag) <= GLEICHES_ENDE and abs(u / wert - 1) <= UMSATZ_GLEICH for e, u in y.items())
                if gleich(ende, neu["u"]) and any(_tage(e, tage[i - 3]) <= GLEICHES_ENDE for e in y) and not gleich(tage[i - 3], alt["u"]):
                    out["um"] = 1

    if i >= 2 and _tage(tage[i - 2], ende) <= 800:
        drei = [sec[t] for t in tage[i - 2:i + 1]]
        for feld, k, regel in (("g", "ni3", lambda w: all(v > 0 for v in w)), ("f", "ccs", lambda w: sum(w) > 0)):
            w = [j.get(feld) for j in drei]
            if kz.get(k) is not None and None not in w:
                out[k] = int(regel(w))
                if out[k] != kz[k]:
                    ab.append(k)
    if len(out) == 1:
        return None
    if ab:
        out["ab"] = ab
    return out
