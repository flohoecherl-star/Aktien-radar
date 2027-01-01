"""„Wie echt ist der Gewinn?“: sechs Prüfungen, ob hinter dem gemeldeten Gewinn auch Geld steht (reine Anzeige der Seite, Feld `echt`).

Gerechnet aus den Yahoo-Jahresabschlüssen (fundamente.py), für alle Länder gleich. Ändert weder Note noch Rang noch Kriterien.

- Geld je 100 € Gewinn (gg): laufender Geldzufluss durch Gewinn, über drei Jahre. Dauerhaft unter 100 heißt, der Gewinn steht zum Teil
  nur in den Büchern (offene Rechnungen, Lager). Sloan (1996): Solcher Gewinn hält schlechter. Der Kursvorteil daraus ist seither
  weitgehend verschwunden (Green, Hand, Soliman 2011), als Warnsignal bleibt es brauchbar.
- Aktien als Gehalt (sf, sb): in % vom freien Geld und vom Umsatz. Das freie Geld zählt diese Kosten nicht mit, die Aktionäre zahlen sie über
  neue Aktien oder Rückkäufe. Mohanram, White, Zhao (2020, Review of Accounting Studies): Firmen mit viel davon sind höher bewertet und
  brachten danach weniger.
- Offene Rechnungen (to, tv) und Lager (lo, lv): Tage Umsatz bzw. Kosten, die gebunden sind, jetzt und im Vorjahr.
- Firmenwert (gw): Anteil der Bilanz, der aus Aufpreisen für gekaufte Firmen besteht und bei Misserfolg abgeschrieben wird.
- Zinslast (zd): Wie oft der operative Gewinn die Zinsen deckt.

Fehlt ein Posten, fehlt die Prüfung; nichts wird geschätzt. Banken und Versicherer: keine Prüfung, die Posten bedeuten dort etwas anderes.
"""

from __future__ import annotations

from datetime import date

JAHRE = 3


def _abstand(a: str, b: str) -> int:
    return abs((date.fromisoformat(a[:10]) - date.fromisoformat(b[:10])).days)


def _umsatz(j: dict) -> float | None:
    from .zahlen import umsatz

    u = umsatz(j)
    return u if u and u > 0 else None


def messen(daten: dict[str, dict] | None, finanzfirma: bool = False) -> dict | None:
    """daten: {Geschäftsjahresende: {Feld: Wert}} aus fundamente.laden. None, wenn weniger als zwei Prüfungen möglich sind."""
    if not daten or finanzfirma:
        return None
    # Das neueste Jahr zählt erst, wenn der ganze Abschluss da ist: Kurz nach der Meldung liefert Yahoo oft nur den Umsatz
    enden = sorted(e for e, j in daten.items() if j.get("NetIncome") is not None and j.get("OperatingCashFlow") is not None and _umsatz(j))
    if not enden:
        return None
    ende = enden[-1]
    j, u = daten[ende], _umsatz(daten[ende])
    vor = next((daten[e] for e in enden[:-1] if 340 <= _abstand(e, ende) <= 390), None)
    out: dict = {"e": ende}

    drei = [daten[e] for e in enden[-JAHRE:] if _abstand(e, ende) <= 365 * (JAHRE - 1) + 15]
    gewinn = sum(x["NetIncome"] for x in drei)
    if len(drei) == JAHRE and gewinn > 0:
        out["gg"] = round(sum(x["OperatingCashFlow"] for x in drei) / gewinn * 100)

    aktien, frei = j.get("StockBasedCompensation"), j.get("FreeCashFlow")
    if aktien is not None and aktien >= 0:
        out["sb"] = round(aktien / u * 100, 1)
        if frei is not None and frei > 0:
            out["sf"] = round(aktien / frei * 100)

    def tage(feld: str, bezug) -> tuple[int, int] | None:
        jetzt, davor = j.get(feld), (vor or {}).get(feld)
        a, b = bezug(j), bezug(vor) if vor else None
        if not a or not b or a <= 0 or b <= 0 or jetzt is None or davor is None or jetzt < 0 or davor <= 0:
            return None
        return round(jetzt / a * 365), round(davor / b * 365)
    if t := tage("AccountsReceivable", _umsatz):
        out["to"], out["tv"] = t
    if t := tage("Inventory", lambda x: x.get("CostOfRevenue")):
        out["lo"], out["lv"] = t

    if j.get("TotalAssets") and j["TotalAssets"] > 0 and j.get("Goodwill") is not None and j["Goodwill"] >= 0:
        out["gw"] = round(j["Goodwill"] / j["TotalAssets"] * 100)
    operativ = j.get("OperatingIncome") if j.get("OperatingIncome") is not None else j.get("EBIT")
    zins = abs(j["InterestExpense"]) if j.get("InterestExpense") is not None else None
    if operativ is not None and zins:
        out["zd"] = round(min(operativ / zins, 999), 1)
    return out if sum(k in out for k in ("gg", "sf", "to", "lo", "gw", "zd")) >= 2 else None
