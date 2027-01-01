"""Jahreszahlen, Quartalsumsätze und Bewertungsgeschichte je Aktie für den Reiter „Zahlen“ der Aktienseite.

Schreibt data/web/zahlen/NN.json, aufgeteilt wie die Kursdateien (fundamente.teil), geladen erst beim Öffnen des Reiters:
{Aktie: {w: Währung der Abschlüsse, q: Quelle, e: [Geschäftsjahresende „JJJJ-MM“], u/g/f: Umsatz, Gewinn, freies Geld in Mio.,
 a: Aktienzahl in Mio. (um Splits bereinigt), qu: [[Quartalsende, Umsatz in Mio., Änderung zum Vorjahr in %]],
 k: {j: KGV heute, u/m/o: unteres Viertel, Mitte, oberes Viertel, v: Beginn „JJJJ-MM“}}}
Quellen: Jahresabschlüsse und Quartalsumsätze aus Yahoo (4 bis 5 Jahre), bei US-Firmen davor die Jahresberichte der SEC.
Reine Anzeige: ändert weder Score noch Rang noch die Messwerte der Kriterien.
"""

from __future__ import annotations

import json
import logging
import statistics
from bisect import bisect_right
from datetime import date, timedelta

import pandas as pd

from . import db, fundamente, sec8k, sec_ausland
from . import secdaten as sec
from .config import DATA_DIR
from .factors import MINOR_UNITS
from .meine import _tabellen as quartal_tabellen
from .meine import ohne_jahreswerte, vorjahresvergleiche
from .quartale import VORJAHR_SPIELRAUM
from .sources import yahoo

log = logging.getLogger("aktien_radar")
JAHRE = 10
BEKANNT_NACH = 75     # Tage nach Geschäftsjahresende, ab denen der Jahresgewinn in der Bewertung zählt
KGV_WOCHEN = 104      # mindestens zwei Jahre mit Gewinn, sonst keine Bewertungsgeschichte
KGV_MAX = 150         # darüber ist der Gewinn fast null: das KGV sagt nichts
MC_SPIEL = 0.35       # so weit darf Kurs × Aktienzahl vom Börsenwert abweichen (mehrere Aktiengattungen fallen damit auf)
PASST = 0.03          # so weit dürfen SEC und Yahoo im gemeinsamen Jahr auseinanderliegen
FREI_PASST = 0.10     # beim freien Geld ist die Abgrenzung nie ganz gleich

# Neue SEC-Nummer nach einem Umbau der Firma (2026): Die Jahre davor stehen unter der alten Nummer. Beide werden zusammengelegt
VORGAENGER = {"XOM": 34088, "SYY": 96021}
DECKBLATT_ALT = 200  # Tage, danach ist die Aktienzahl des Quartalsberichts nicht mehr aktuell

SCHEMA = """
CREATE TABLE IF NOT EXISTS sec_jahre (   -- US-Firmen: {Geschäftsjahresende: {u, g, f, x: Aktienzahl im Verhältnis zum letzten Jahr}}
    ticker TEXT PRIMARY KEY, abgerufen TEXT NOT NULL, daten TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sec_quartal (   -- US-Firmen: neuestes Quartal laut Bericht: {e: Ende, w: [[Wachstum zum Vorjahr in %, Umsatz] je Umsatzposten]}
    ticker TEXT PRIMARY KEY, daten TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sec_deckblatt (   -- US-Firmen: Aktienzahl auf dem Deckblatt des neuesten Berichts und ihr Wachstum in einem Jahr
    ticker TEXT PRIMARY KEY, tag TEXT NOT NULL, anzahl REAL NOT NULL, wachstum REAL NOT NULL
);
"""


def _rund(v: float | None) -> float | None:
    """In Millionen, vier geltende Ziffern."""
    return None if v is None else float(f"{v / 1e6:.4g}")


def _monat(e: str) -> str:
    return e[:7]


# ------------------------------------------------------------------ SEC: ältere Jahre der US-Firmen

def sec_jahre(g: dict, einheit: str = "USD") -> dict[str, dict]:
    """Umsatz, Gewinn, freies Geld und Aktienzahl (relativ zum letzten Jahr) je Geschäftsjahr aus den 10-K."""
    u, enger = sec.gesamtumsatz(g, einheit=einheit, felder=sec.UMSATZ + sec.VERSORGER), sec.jahreswerte(g, sec.UMSATZ, einheit=einheit)
    # „Revenues“ kleiner als der größte Posten: Umsatz nach Abzug durchgereichter Geschäfte (Williams). Den meint Yahoo
    enger |= {e: v for e, v in sec.jahreswerte(g, ("Revenues",), einheit=einheit).items() if e in u and v[0] != u[e][0]}
    n, c, i, bau = sec.gewinn_eigner(g, einheit), *(sec.jahreswerte(g, f, einheit=einheit) for f in (sec.CASHFLOW, sec.INVEST, sec.BAU))
    # Bauausgaben zählen nur dazu, wenn sie größer sind als der Hauptposten: Dann können sie kein Teil davon sein
    i = {e: v[0] + (b if (b := bau.get(e, (0,))[0]) > v[0] else 0) for e, v in i.items()}
    enden = sorted(u)[-(JAHRE + 1):]
    out = {}
    for e in enden:
        if out and (date.fromisoformat(e) - date.fromisoformat(max(out))).days < 300:
            continue  # umgestelltes Geschäftsjahr: kein volles Jahr Abstand
        x = 1.0 if e == enden[-1] else (1 / f if (f := sec.aktienfaktor(g, e, enden[-1])) else None)
        out[e] = {"u": u[e][0], **({"v": enger[e][0]} if e in enger and enger[e][0] != u[e][0] else {}),  # v: engerer Posten, falls Yahoo den meint
                  "g": n.get(e),
                  "f": c[e][0] - i[e] if e in c and e in i else None, "x": x}
    return out


def sec_quartal(d: dict) -> dict | None:
    """Neuestes Quartal und sein Umsatzwachstum zum Vorjahr, je Umsatzposten. Beide Zahlen stammen aus demselben 10-Q, also gleich abgegrenzt.
    Das vierte Quartal steht in keinem Bericht einzeln: Jahresumsatz minus die drei Quartale davor ({"4": 1}, weniger sicher)."""
    tage = lambda a, b: (date.fromisoformat(a) - date.fromisoformat(b)).days
    alle: dict[str, list] = {}
    vierte: dict[str, list] = {}
    for feld, zeilen in d.get("q", {}).items():
        je: dict[str, dict] = {}
        for _, ende, wert, eingereicht in sorted(zeilen, key=lambda z: z[3]):
            je.setdefault(eingereicht, {})[ende] = wert
        erst: dict[str, float] = {}
        neu = {}
        for bericht in je.values():
            for e, w in bericht.items():
                erst.setdefault(e, w)
            e = max(bericht)
            v = next((x for x in bericht if 350 <= tage(e, x) <= 378), None)
            if v and bericht[v] > 0:
                neu.setdefault(e, [round((bericht[e] / bericht[v] - 1) * 100, 1), bericht[e]])
        for e, w in neu.items():
            alle.setdefault(e, []).append(w)
        jahr = sec.jahreswerte(d["g"], (feld,))

        def viertes(ende):
            drei = [w for e, w in erst.items() if 80 <= tage(ende, e) <= 290]
            return jahr[ende][0] - sum(drei) if len(drei) == 3 else None
        if jahr:
            e = max(jahr)
            v = next((x for x in jahr if 350 <= tage(e, x) <= 378), None)
            a, b = viertes(e), v and viertes(v)
            if a and b and a > 0 and b > 0:
                vierte.setdefault(e, []).append([round((a / b - 1) * 100, 1), a])
    ende = max({*alle, *vierte}, default=None)
    return None if ende is None else {"e": ende, "w": alle[ende]} if ende in alle else {"e": ende, "w": vierte[ende], "4": 1}


def deckblatt(dei: dict, splits: list[list], heute: date) -> tuple[str, float, float] | None:
    """(Tag, Aktienzahl, Wachstum in %) vom Deckblatt des neuesten Quartalsberichts gegenüber dem ein Jahr davor, Aktiensplits
    herausgerechnet. Zeigt neue Aktien Monate vor dem nächsten Jahresabschluss."""
    zeilen = sorted(dei.get("EntityCommonStockSharesOutstanding", {}).get("shares", []), key=lambda z: z[3])
    je = {z[1]: z[2] for z in zeilen if z[2]}  # die zuletzt eingereichte Zahl je Stichtag
    if not je or (heute - date.fromisoformat(max(je))).days > DECKBLATT_ALT:
        return None
    neu = max(je)
    tag = date.fromisoformat(neu)
    alt = min((e for e in je if 330 <= (tag - date.fromisoformat(e)).days <= 400),
              key=lambda e: abs((tag - date.fromisoformat(e)).days - 365), default=None)
    if alt is None:
        return None
    teiler = 1.0
    for t, f in splits:
        if alt < t <= neu:
            teiler *= f
    return neu, float(je[neu]), round((je[neu] / je[alt] / teiler - 1) * 100, 1)


def sec_ablegen(conn, daten: dict[str, dict], heute: date) -> None:
    """daten: {Kürzel: SEC-Daten aus secdaten.laden}. Aufruf im Tenbagger-Schritt, der diese Berichte ohnehin lädt."""
    conn.executescript(SCHEMA)
    try:
        splits = json.loads((DATA_DIR / "web" / "dividenden.json").read_text(encoding="utf-8")).get("sp")
    except (OSError, ValueError):
        splits = None
    for t, d in daten.items():
        b = deckblatt(d.get("dei", {}), splits.get(f"US:{t}", []), heute) if splits is not None else None
        if b:  # ohne Kenntnis der Splits sähe jeder wie eine riesige Kapitalerhöhung aus
            conn.execute("INSERT OR REPLACE INTO sec_deckblatt VALUES (?,?,?,?)", (t, *b))
        if q := sec_quartal(d):
            conn.execute("INSERT OR REPLACE INTO sec_quartal VALUES (?,?)", (t, json.dumps(q, separators=(",", ":"))))
        j = sec_jahre(d["g"])
        if j:
            conn.execute("INSERT OR REPLACE INTO sec_jahre VALUES (?,?,?)", (t, heute.isoformat(), json.dumps(j, separators=(",", ":"))))


def sec_nachholen(conn, radar: list[str], heute: date) -> int:
    """US-Aktien der Rangliste, die in den S&P-Listen fehlen oder dort unter einer Nummer ohne alte Berichte stehen (reine Anzeige)."""
    schon = {r["ticker"] for r in conn.execute("SELECT ticker FROM sec_jahre WHERE abgerufen = ?", (heute.isoformat(),))} - set(VORGAENGER)
    offen = [t for t in radar if t not in schon]
    ua = sec8k.user_agent()
    if not offen or not ua:
        return 0
    try:
        nummern = sec8k.SecClient(ua).ciks()
    except Exception as e:  # Zusatz: Ohne das Verzeichnis bleibt der Stand des letzten Laufs
        log.warning("SEC-Nummern nicht ladbar: %s", e)
        return 0
    je = {t: nummern[k] for t in offen if (k := t.upper().replace(".", "-")) in nummern}
    daten = sec.laden([*je.values(), *(VORGAENGER[t] for t in je if t in VORGAENGER)])
    fertig = {t: d for t, c in je.items() if (d := sec.verbinden(daten.get(c), daten.get(VORGAENGER.get(t))))}
    sec_ablegen(conn, fertig, heute)
    n = len(fertig)
    log.info("Jahresberichte der SEC für weitere US-Aktien der Rangliste: %d von %d", n, len(offen))
    return n


# ------------------------------------------------------------------ Zusammenführen (reine Funktionen)

def umsatz(j: dict) -> float | None:
    """Gesamtumsatz eines Jahres. Yahoos Feld „TotalRevenue“ stimmt bei US-Firmen in 97 von 100 Jahren mit dem Jahresbericht überein,
    „OperatingRevenue“ nur in 85 (Prüfung vom 24.12.2026 an 1.976 Jahren): dort fehlen etwa bei Hilton und Delta große Teile.
    Selten ist „TotalRevenue“ unsinnig; dann entscheidet Bruttogewinn plus Umsatzkosten."""
    o, t = j.get("OperatingRevenue"), j.get("TotalRevenue")
    if t is None or t <= 0:
        return o if o is not None else t
    if not o or o <= 0 or 0.4 <= t / o <= 2.5:
        return t
    if j.get("GrossProfit") is not None and j.get("CostOfRevenue") is not None:
        gk = j["GrossProfit"] + j["CostOfRevenue"]
        return o if abs(gk - o) <= 0.02 * o else t
    g = j.get("NetIncome")
    return t if g is None or abs(g) <= t else o


def jahre_yahoo(daten: dict[str, dict]) -> dict[str, dict]:
    out = {}
    for e in sorted(daten):
        j = daten[e]
        u = umsatz(j)
        if u is None and j.get("NetIncome") is None:
            continue
        out[e] = {"u": u, "g": j.get("NetIncome"), "f": j.get("FreeCashFlow"), "a": j.get("OrdinarySharesNumber")}
    return out


def zusammen(yh: dict[str, dict], se: dict[str, dict]) -> tuple[dict[str, dict], str]:
    """Yahoo-Jahre, davor die SEC-Jahre. Die SEC zählt nur, wenn Umsatz und Gewinn im ersten gemeinsamen Jahr passen."""
    if not yh or not se:
        return yh, "Yahoo"
    erstes = min(yh)
    gleich = sec.nahe(se, date.fromisoformat(erstes), 20)
    if gleich is None:
        return yh, "Yahoo"
    passt = lambda a, b: a is not None and b is not None and abs(a - b) <= PASST * max(abs(a), abs(b), 1)
    ums = lambda j, eng: j.get("v", j["u"]) if eng else j["u"]
    eng = not passt(yh[erstes]["u"], se[gleich]["u"])
    if eng and not passt(yh[erstes]["u"], ums(se[gleich], True)):
        return yh, "Yahoo"
    mit_g = passt(yh[erstes]["g"], se[gleich]["g"])
    # Freies Geld grenzen beide manchmal ganz verschieden ab (GM 2022: −5 statt +7 Mrd. $). Dann entstünde mitten im Diagramm ein Sprung
    mit_f = next((abs(j["f"] - se[k]["f"]) <= FREI_PASST * max(abs(j["f"]), abs(se[k]["f"])) for e, j in sorted(yh.items())
                  if j["f"] is not None and (k := sec.nahe(se, date.fromisoformat(e), 20)) and se[k]["f"] is not None), False)
    basis, x0 = yh[erstes]["a"], se[gleich].get("x")
    frueher, naechstes = [], gleich  # rückwärts, bis ein Jahr fehlt: Lücken würden die Balken verzerren
    for e in sorted((e for e in se if e < gleich), reverse=True):
        if (date.fromisoformat(naechstes) - date.fromisoformat(e)).days > 460:
            break
        frueher.append(e)
        naechstes = e
    out = {}
    for e in reversed(frueher):
        j = se[e]
        out[e] = {"u": ums(j, eng), "g": j["g"] if mit_g else None, "f": j["f"] if mit_f else None,
                  "a": basis * j["x"] / x0 if basis and x0 and j.get("x") else None}
    return {**out, **yh}, "SEC und Yahoo" if out else "Yahoo"


def kgv_verlauf(jahre: dict[str, dict], kurse: list[tuple[date, float]]) -> dict | None:
    """Kurs geteilt durch den Gewinn je Aktie des letzten Jahres, das damals schon veröffentlicht war.
    kurse: Wochenschlüsse in der Währung der Abschlüsse. Jahre mit Verlust haben kein KGV und fehlen."""
    enden = [e for e in sorted(jahre) if jahre[e]["g"] is not None and jahre[e]["a"]]
    if not enden or not kurse:
        return None
    ab = [date.fromisoformat(e) + timedelta(days=BEKANNT_NACH) for e in enden]
    werte: list[tuple[date, float]] = []
    for tag, p in kurse:
        i = bisect_right(ab, tag) - 1
        if i < 0 or (tag - ab[i]).days > 460:
            continue
        j = jahre[enden[i]]
        if j["g"] > 0 and p > 0:
            werte.append((tag, p * j["a"] / j["g"]))
    letzter = werte[-1] if werte and werte[-1][0] == kurse[-1][0] else None
    if len(werte) < KGV_WOCHEN or letzter is None:
        return None
    v = [w for _, w in werte]
    u, m, o = statistics.quantiles(v, n=4)
    if m > KGV_MAX or letzter[1] > KGV_MAX:
        return None
    return {"j": round(letzter[1], 1), "u": round(u, 1), "m": round(m, 1), "o": round(o, 1), "v": werte[0][0].isoformat()[:7]}


def _vorjahr(werte: dict[str, float], ende: str) -> float | None:
    """Wert des Quartals, das ein Jahr vorher endete (13-Wochen-Quartale verschieben sich um Tage)."""
    tag = date.fromisoformat(ende)
    return next((w for e, w in werte.items() if abs((tag - date.fromisoformat(e)).days - 365) <= VORJAHR_SPIELRAUM), None)


def quartal_berichtigen(quartale: dict[str, float], bericht: dict | None) -> dict[str, float]:
    """Neuestes Quartal aus dem 10-Q, wenn Yahoos Umsatz davon abweicht und schlechter zu den übrigen Quartalen passt (Cintas)."""
    if not bericht or bericht.get("4"):
        return quartale
    q = next((e for e in quartale if abs((date.fromisoformat(e) - date.fromisoformat(bericht["e"])).days) <= 10), None)
    andere = [v for e, v in quartale.items() if e != q and v and v > 0]
    if q is None or not quartale[q] or len(andere) < 3:
        return quartale
    amtlich, mitte = min((u for _, u in bericht["w"]), key=lambda u: abs(u - quartale[q])), statistics.median(andere)
    falsch = abs(amtlich / quartale[q] - 1) > 0.05 and abs(amtlich / mitte - 1) < 0.5 * abs(quartale[q] / mitte - 1)
    return {**quartale, q: amtlich} if falsch else quartale


def eintrag(jahre: dict[str, dict], quelle: str, waehrung: str, quartale: dict[str, float], heute: date, kgv: dict | None,
            gewinne: dict[str, float] | None = None) -> dict | None:
    enden = sorted(jahre)[-JAHRE:]
    if len(enden) < 2:
        return None
    z = {"w": waehrung, "q": quelle, "e": [_monat(e) for e in enden],
         **{k: [_rund(jahre[e][k]) for e in enden] for k in ("u", "g", "f", "a")}}
    if quartale:
        vor = {e: w for e, w in vorjahresvergleiche(quartale, heute)}
        g = {e: w for e, w in (gewinne or {}).items() if e in quartale}
        # Quartal, Umsatz, Umsatz zum Vorjahr in %, Gewinn, Gewinn im Vorjahresquartal
        z["qu"] = [[_monat(e), _rund(quartale[e]), vor.get(e), *([_rund(g[e]), _rund(_vorjahr(g, e))] if e in g else [])] for e in sorted(quartale)[-6:]]
    if kgv:
        z["k"] = kgv
    return z


# ------------------------------------------------------------------ Lauf

def _tage(k: dict) -> list[tuple[date, float]]:
    null = date(1970, 1, 1)
    w = [(null + timedelta(days=k["w0"] + 7 * i), c) for i, c in enumerate(k.get("wc") or []) if c is not None] if k.get("w0") else []
    letzter = null + timedelta(days=k["d"][-1])
    return [x for x in w if x[0] < letzter] + [(letzter, k["dc"][-1])]


def run(heute: date | None = None) -> int:
    heute = heute or date.today()
    ordner, ziel = DATA_DIR / "web" / "kurse", DATA_DIR / "web" / "zahlen"
    ziel.mkdir(parents=True, exist_ok=True)
    with db.connect() as conn:
        conn.executescript(SCHEMA)
        quartal_tabellen(conn)
        alle = fundamente.laden(conn)
        quartale = {(r["ticker"], r["market"]): json.loads(r["daten"]) for r in conn.execute("SELECT * FROM quartal_umsatz")}
        bericht = {(r["ticker"], "US"): json.loads(r["daten"]) for r in conn.execute("SELECT * FROM sec_quartal")}
        gewinne = {(r["ticker"], r["market"]): json.loads(r["daten"]) for r in conn.execute("SELECT * FROM quartal_gewinn")}
        waehrung = {(r["ticker"], r["market"]): (r["fin_ccy"], r["trade_ccy"])
                    for r in conn.execute("SELECT ticker, market, fin_ccy, trade_ccy FROM bilanz_cache")}
        amtlich = {(r["ticker"], "US"): json.loads(r["daten"]) for r in conn.execute("SELECT * FROM sec_jahre")} | sec_ausland.laden(conn)
    codes = sorted({MINOR_UNITS.get(c, c) for p in waehrung.values() for c in p if c} - {"EUR"})
    try:
        rows = json.loads((DATA_DIR / "web" / "ranking.json").read_text(encoding="utf-8"))["rows"]
        wert = {(r["t"], r["m"]): (r.get("kz") or {}).get("mc") for r in rows}
    except (OSError, ValueError, KeyError):
        wert = {}
    try:
        fx = yahoo.fetch_fx_history(codes, heute - timedelta(days=366 * JAHRE)) if codes else pd.DataFrame()
    except Exception as e:
        log.error("Wechselkurse für die Bewertungsgeschichte nicht verfügbar: %s", e)
        fx = pd.DataFrame()
    fx = fx.sort_index().ffill()

    def umrechnen(reihe, fin, handel):
        """Kurse in die Währung der Abschlüsse; None ohne Wechselkurs."""
        haupt = MINOR_UNITS.get(handel, handel)
        teiler = 100 if handel in MINOR_UNITS else 1
        if haupt == fin:
            return [(t, p / teiler) for t, p in reihe]
        if any(c != "EUR" and c not in fx for c in (fin, haupt)):
            return None
        idx = pd.DatetimeIndex([pd.Timestamp(t) for t, _ in reihe])
        eine = lambda c: pd.Series(1.0, index=idx) if c == "EUR" else fx[c].reindex(fx.index.union(idx)).ffill().reindex(idx)
        kurs = eine(fin) / eine(haupt)
        return [(t, p / teiler * float(k)) for (t, p), k in zip(reihe, kurs) if pd.notna(k)]

    def kurs_da(fin, handel):
        return all(c == "EUR" or c in fx for c in (fin, MINOR_UNITS.get(handel, handel)))

    def aktienzahl_passt(s, jahre, reihe, fin):
        """Kurs × Aktienzahl gegen den Börsenwert (Mrd. €). Ohne Vergleichswert zählt die Aktienzahl nicht als geprüft."""
        mc, a = wert.get(s), next((jahre[e]["a"] for e in sorted(jahre, reverse=True) if jahre[e]["a"]), None)
        kurs = 1.0 if fin == "EUR" else float(fx[fin].dropna().iloc[-1]) if fin in fx and fx[fin].notna().any() else None
        return bool(mc and a and kurs and reihe) and abs(reihe[-1][1] * a / kurs / 1e9 / mc - 1) <= MC_SPIEL

    n = mit_kgv = 0
    for datei in sorted(ordner.glob("*.json")):
        out = {}
        try:
            vorher = json.loads((ziel / datei.name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            vorher = {}
        for key, k in json.loads(datei.read_text(encoding="utf-8")).items():
            markt, ticker = key.split(":", 1)
            s = (ticker, markt)
            jahre, quelle = zusammen(jahre_yahoo(alle.get(s, {})), amtlich.get(s, {}))
            fin, handel = waehrung.get(s, (None, None))
            if not jahre or not fin:
                continue
            reihe = umrechnen(_tage(k), fin, handel or fin)
            kgv = kgv_verlauf(jahre, reihe) if reihe and aktienzahl_passt(s, jahre, reihe, fin) else None
            if kgv is None and not kurs_da(fin, handel or fin):  # ohne Wechselkurs nicht rechenbar: letzter Stand bleibt
                kgv = (vorher.get(key) or {}).get("k")
            z = eintrag(jahre, quelle, fin, ohne_jahreswerte(quartal_berichtigen(quartale.get(s, {}), bericht.get(s)), alle.get(s, {})), heute, kgv, gewinne.get(s))
            if z:
                out[key] = z
                n += 1
                mit_kgv += "k" in z
        (ziel / datei.name).write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    log.info("Zahlen für die Aktienseite: %d Aktien, %d mit Bewertungsgeschichte", n, mit_kgv)
    return n
