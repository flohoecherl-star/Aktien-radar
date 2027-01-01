"""Daten für die Prüfhinweise im Reiter „Meine Aktien“ und für die Datenkorrekturen der Seite.

Hier werden nur neutrale Messwerte je Aktie gerechnet, für alle gleich. Die Regelwerte und die Käufe liegen
ausschließlich im privaten Speicher der Seite; dieses Modul kennt sie nicht. Nichts davon ändert Score, Rang,
Test-Depot oder Briefing.

- Freitagswerte: Abstand des Schlusskurses zur 200-Tage-Linie an den letzten abgeschlossenen Wochen.
- Nächster Zahlentermin aus den Yahoo-Kursdaten.
- Quartalsumsätze zum Vorjahresquartal. Yahoo liefert meist nur fünf Quartale, also nur einen Vergleich.
  Deshalb werden die Quartale über die Läufe hinweg gesammelt.
- Doppelnotierungen (dieselbe Firma unter zwei Kürzeln) und ein Ersatz für fehlende Sektoren.
"""

from __future__ import annotations

import json
import logging
import math
import os
import statistics
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from . import db, quartale
from .factors import fix_unit_jumps
from .sources.yahoo import yahoo_symbol

log = logging.getLogger("aktien_radar")

LINIE_TAGE = 200
FREITAGE = 26           # so weit zurück gehen die Wochenwerte; mehr kann man auf der Seite nicht einstellen
QUARTALE_EXPORT = 8
STARR = 30              # Handelstage mit exakt demselben Kurs, ab denen eine Notiz als tot gilt
KURS_ALT = 10           # Tage ohne Kurs, ab denen eine Aktie als nicht mehr gehandelt gilt
NEU_NACH_TAGEN = 27     # Quartalszahlen erneut holen, auch ohne bekannten Termin
NACHSCHAU = 10          # so viele Tage nach einem Zahlentermin wird bei jedem Lauf neu geholt
LEER_NACH_TAGEN = 6     # ohne Ergebnis schon im nächsten Lauf noch einmal (Yahoo drosselt zeitweise)
ABRUF_THREADS = 4
BLOCK = 50
JE_LAUF = int(os.getenv("MEINE_QUARTALE_JE_LAUF") or 2000)

SCHEMA = """
CREATE TABLE IF NOT EXISTS kurs_signale (   -- je Aktie der neueste Stand: Freitagswerte und Zahlentermin
    ticker TEXT NOT NULL, market TEXT NOT NULL, datum TEXT NOT NULL,
    freitage TEXT, termin TEXT, termin_ca INTEGER, letzter TEXT,  -- letzter: letzter Tag mit echtem Kurs
    fest TEXT,  -- fester Übernahmepreis: [Schwankung je Tag in %, Tag des Sprungs, Sprung in %]
    PRIMARY KEY (ticker, market)
);
CREATE TABLE IF NOT EXISTS quartal_umsatz ( -- über die Läufe gesammelt: {Quartalsende: Umsatz}
    ticker TEXT NOT NULL, market TEXT NOT NULL, abgerufen TEXT NOT NULL, daten TEXT NOT NULL,
    PRIMARY KEY (ticker, market)
);
CREATE TABLE IF NOT EXISTS quartal_gewinn ( -- genauso: {Quartalsende: Nettogewinn}, für die Ampel nach Quartalszahlen
    ticker TEXT NOT NULL, market TEXT NOT NULL, abgerufen TEXT NOT NULL, daten TEXT NOT NULL,
    PRIMARY KEY (ticker, market)
);
"""


def _tabellen(conn) -> None:
    conn.executescript(SCHEMA)
    if "letzter" not in {r[1] for r in conn.execute("PRAGMA table_info(kurs_signale)")}:  # Datenbank von vor dem 24.12.2026
        conn.execute("ALTER TABLE kurs_signale ADD COLUMN letzter TEXT")
    if "fest" not in {r[1] for r in conn.execute("PRAGMA table_info(kurs_signale)")}:
        conn.execute("ALTER TABLE kurs_signale ADD COLUMN fest TEXT")
    if "gemeldet" not in {r[1] for r in conn.execute("PRAGMA table_info(kurs_signale)")}:  # letzter verstrichener Zahlentermin
        conn.execute("ALTER TABLE kurs_signale ADD COLUMN gemeldet TEXT")


# ------------------------------------------------------------------ Kurs steht still: kein Handel oder fester Übernahmepreis

def letzter_kurstag(close: pd.Series) -> str | None:
    """Letzter Tag mit echtem Kurs. Steht der Kurs seit STARR Handelstagen auf den Cent still, ist die Notiz tot:
    dann zählt der erste Tag des Stillstands."""
    c = close.dropna()
    if not len(c):
        return None
    gleich = 0
    for v in reversed(c.tolist()):
        if v != c.iloc[-1]:
            break
        gleich += 1
    return str(pd.Timestamp(c.index[-gleich if gleich >= STARR else -1]).date())


def fester_preis(close: pd.Series) -> list | None:
    """[Schwankung je Tag in %, Tag des Kurssprungs, Sprung in %], wenn sich der Kurs verhält wie bei einem festen Bar-Angebot:
    fast keine Bewegung in den letzten 20 Handelstagen, oder ein großer Sprung und seitdem Ruhe. Sonst None.
    Grenzen am 24.12.2026 an 1.564 Aktien geprüft: ruhige Versorger und Immobilienwerte liegen alle darüber."""
    c = close.dropna().tail(260)
    if len(c) < 150 or c.tail(STARR).nunique() == 1:
        return None
    r = c.pct_change().dropna()
    s20, frueh = float(r.iloc[-20:].std()), r.iloc[-220:-15]
    tag = frueh.idxmax()
    i, sprung = r.index.get_loc(tag), float(frueh.max())
    vor, nach = float(r.iloc[max(0, i - 60):i].std()) if i > 20 else None, float(r.iloc[i + 1:].std())
    ruhig = s20 <= 0.0045 and (vor is None or vor >= 2 * s20)
    danach = sprung >= 0.15 and nach <= 0.007 and vor is not None and nach <= 0.4 * vor
    return [round(100 * s20, 2), str(pd.Timestamp(tag).date()), round(100 * sprung)] if ruhig or danach else None


# ------------------------------------------------------------------ 200-Tage-Linie an Freitagen

def freitage(close: pd.Series, heute: date, n: int = FREITAGE) -> dict[str, float]:
    """{Freitag der Woche: Abstand zur 200-Tage-Linie in %} für die letzten n abgeschlossenen Wochen.
    Gezählt wird der letzte Handelstag der Woche (an Feiertagen der Donnerstag)."""
    c = close.dropna()
    if len(c) < LINIE_TAGE:
        return {}
    c = fix_unit_jumps(c)
    abstand = (c / c.rolling(LINIE_TAGE).mean() - 1) * 100
    woche = abstand.dropna().resample("W-FRI").last().dropna()
    woche = woche[[t.date() < heute for t in woche.index]].tail(n)
    return {t.date().isoformat(): round(float(v), 2) for t, v in woche.items()}


# ------------------------------------------------------------------ Zahlentermin

def naechster_termin(info: dict, heute: date) -> tuple[str | None, int]:
    """(Datum, geschätzt) des nächsten Zahlentermins. Vergangene Termine zählen nicht."""
    tage = {}
    for k in ("earningsTimestamp", "earningsTimestampStart", "earningsTimestampEnd"):
        v = info.get(k)
        if isinstance(v, (int, float)) and v > 0:
            tag = datetime.fromtimestamp(v, tz=timezone.utc).date()
            if tag >= heute:
                tage[k] = tag
    if not tage:
        return None, 0
    erster = min(tage.values())
    ende = tage.get("earningsTimestampEnd")
    return erster.isoformat(), int(bool(info.get("isEarningsDateEstimate")) or bool(ende and ende != erster))


def speichern(conn, metrics: pd.DataFrame, prices: pd.DataFrame, heute: date) -> None:
    """Freitagswerte und Termin je Aktie nach dem Ranking. Ohne neuen Termin bleibt ein noch künftiger stehen."""
    _tabellen(conn)
    alt = {(r["ticker"], r["market"]): r for r in conn.execute("SELECT * FROM kurs_signale")}
    for r in metrics.to_dict("records"):
        t, m = r["ticker"], r["market"]
        sym = yahoo_symbol(t, m)
        werte = freitage(prices[sym], heute) if sym in prices else {}
        letzter = letzter_kurstag(prices[sym]) if sym in prices else None
        letzter = letzter or (alt[(t, m)]["letzter"] if (t, m) in alt else None)
        fest = fester_preis(prices[sym]) if sym in prices else None
        termin, ca = r.get("termin"), r.get("termin_ca")
        if not isinstance(termin, str):
            vorher = alt.get((t, m))
            termin, ca = ((vorher["termin"], vorher["termin_ca"])
                          if vorher and (vorher["termin"] or "") >= heute.isoformat() else (None, 0))
        frueher = alt.get((t, m))
        gemeldet = frueher and (frueher["termin"] if "" < (frueher["termin"] or "") < heute.isoformat() else frueher["gemeldet"])
        conn.execute("INSERT OR REPLACE INTO kurs_signale (ticker, market, datum, freitage, termin, termin_ca, letzter, fest, gemeldet) "
                     "VALUES (?,?,?,?,?,?,?,?,?)",
                     (t, m, heute.isoformat(), json.dumps(werte, separators=(",", ":")), termin, int(ca or 0), letzter,
                      json.dumps(fest) if fest else None, gemeldet))


# ------------------------------------------------------------------ Quartalsumsätze

def zusammenfuehren(alt: dict[str, float], neu: list[dict], feld: str = "umsatz") -> dict[str, float]:
    """Neue Quartale ergänzen die gesammelten. Ein neuer Wert ersetzt den alten desselben Quartals."""
    frisch = {q["ende"]: q[feld] for q in neu if q.get(feld) is not None}
    daten = [date.fromisoformat(e) for e in frisch]
    out = {e: v for e, v in alt.items()
           if not any(abs((date.fromisoformat(e) - d).days) <= quartale.VORJAHR_SPIELRAUM for d in daten)}
    out.update(frisch)
    return dict(sorted(out.items(), reverse=True)[:QUARTALE_EXPORT + 4])


def ohne_jahreswerte(quartal: dict[str, float], jahre: dict[str, dict]) -> dict[str, float]:
    """Yahoo setzt bei manchen Firmen im letzten Quartal des Geschäftsjahres den Umsatz des ganzen Jahres ein (Cewe, Bouygues).
    Sind die drei Quartale davor bekannt, gilt Jahr minus diese drei, sonst fällt das Quartal weg."""
    out = dict(quartal)
    for ende, j in jahre.items():
        tag = date.fromisoformat(ende)
        q = next((e for e in quartal if abs((date.fromisoformat(e) - tag).days) <= 10), None)
        andere = [v for e, v in quartal.items() if e != q and v is not None and v > 0]
        ganze = [j.get(f) for f in ("TotalRevenue", "OperatingRevenue") if (j.get(f) or 0) > 0]
        if q is None or not quartal[q] or not andere or statistics.median(andere) > 0.6 * quartal[q]:
            continue
        ganz = next((g for g in ganze if abs(quartal[q] / g - 1) <= 0.06), None)
        if ganz is None:
            continue
        davor = [v for e, v in quartal.items() if v and 60 <= (tag - date.fromisoformat(e)).days <= 300]
        rest = quartal[q] - sum(davor)
        if len(davor) == 3 and 0.4 <= rest / statistics.median(davor) <= 2.5:
            out[q] = rest
        else:
            del out[q]
    plus = [v for v in out.values() if v and v > 0]
    if plus:  # Nach Umbauten zieht Yahoo alte Quartale vom neuen Jahreswert ab: Schaeffler −17,6 Mrd. €, DuPont −1,9 Mrd. $ Umsatz
        grenze = -0.8 * statistics.median(plus)  # kleine Minuswerte sind bei Beteiligungsfirmen echt
        out = {e: v for e, v in out.items() if v is None or v > grenze}
    return out


def vorjahresvergleiche(umsatz: dict[str, float], stand: date) -> list[list]:
    """[[Quartalsende, Veränderung zum Vorjahresquartal in %], …], neuestes zuerst, ohne Lücke in der Reihe.
    Leer, wenn das neueste Quartal zu alt ist oder kein Vergleich möglich ist."""
    q = [{"ende": e, "umsatz": v} for e, v in sorted(umsatz.items(), reverse=True)]
    if not q or (stand - date.fromisoformat(q[0]["ende"])).days > quartale.VERALTET_TAGE:
        return []
    out: list[list] = []
    for i, cur in enumerate(q[:QUARTALE_EXPORT]):
        if i and not 60 <= (date.fromisoformat(q[i - 1]["ende"]) - date.fromisoformat(cur["ende"])).days <= 120:
            break  # ein Quartal fehlt (oder die Firma meldet halbjährlich): nicht mehr „in Folge“
        vj = quartale.vorjahresquartal(q[i + 1:], cur["ende"])
        alt, neu = (vj or {}).get("umsatz"), cur["umsatz"]
        if alt is None or alt <= 0:
            break
        out.append([cur["ende"], round(100 * (neu - alt) / alt, 1)])
    return out


def _nach_termin(abgerufen: str, gemeldet: str | None) -> bool:
    """Seit dem letzten Abruf wurden Zahlen gemeldet (oder er lag weniger als NACHSCHAU Tage danach, Yahoo braucht oft etwas)."""
    return bool(gemeldet) and date.fromisoformat(abgerufen) < date.fromisoformat(gemeldet) + timedelta(days=NACHSCHAU)


def _faellig(universe: list[dict], stand: dict, heute: date, max_neu: int, gemeldet: dict | None = None, gewinn: set | None = None) -> list[dict]:
    def alter(u):
        eintrag = stand.get((u["ticker"], u["market"]))
        if eintrag is None:
            return None
        return (heute - date.fromisoformat(eintrag[0])).days, bool(eintrag[1])

    offen = []
    for u in universe:
        a = alter(u)
        k = (u["ticker"], u["market"])
        neu_gemeldet = a is not None and a[0] > 0 and _nach_termin(stand[k][0], (gemeldet or {}).get(k))
        ohne_gewinn = gewinn is not None and k not in gewinn  # Umsatz schon da, Gewinn noch nie geholt
        if a is None or neu_gemeldet or ohne_gewinn or a[0] >= (NEU_NACH_TAGEN if a[1] else LEER_NACH_TAGEN):
            offen.append((-1 if a is None else 0, -(a[0] if a else 0), len(offen), u))
    return [x[-1] for x in sorted(offen, key=lambda x: x[:3])][:max_neu]


def quartale_holen(universe: list[dict], heute: date | None = None, holen=None, max_neu: int = JE_LAUF,
                   threads: int = ABRUF_THREADS) -> int:
    """Holt fällige Quartalszahlen und sammelt die Umsätze. Gibt die Zahl der Aktien mit neuen Zahlen zurück."""
    heute = heute or date.today()
    holen = holen or (lambda symbol: quartale.abrufen(symbol, retries=1))
    with db.connect() as conn:
        _tabellen(conn)
        stand = {(r["ticker"], r["market"]): (r["abgerufen"], json.loads(r["daten"]))
                 for r in conn.execute("SELECT * FROM quartal_umsatz")}
        gewinn = {(r["ticker"], r["market"]): json.loads(r["daten"]) for r in conn.execute("SELECT * FROM quartal_gewinn")}
        gemeldet = {(r["ticker"], r["market"]): r["gemeldet"] for r in conn.execute("SELECT ticker, market, gemeldet FROM kurs_signale")}
    picked = _faellig(universe, stand, heute, max_neu, gemeldet, set(gewinn))
    ergebnisse: list = []
    with ThreadPoolExecutor(max_workers=threads) as pool:
        for i in range(0, len(picked), BLOCK):
            block = list(pool.map(lambda u: holen(yahoo_symbol(u["ticker"], u["market"])), picked[i:i + BLOCK]))
            ergebnisse += block
            if len(block) == BLOCK and all(q is None for q in block):  # Yahoo sperrt: nicht eine Stunde weiter probieren
                log.warning("Quartalsumsätze: %d Abrufe in Folge gescheitert, Rest beim nächsten Lauf", BLOCK)
                break
    mit = 0
    with db.connect() as conn:
        for u, q in zip(picked, ergebnisse):
            if q is None:  # Abruf gescheitert: beim nächsten Lauf erneut
                continue
            k = (u["ticker"], u["market"])
            daten = zusammenfuehren(stand.get(k, ("", {}))[1], q)
            conn.execute("INSERT OR REPLACE INTO quartal_umsatz VALUES (?,?,?,?)",
                         (*k, heute.isoformat(), json.dumps(daten, separators=(",", ":"))))
            conn.execute("INSERT OR REPLACE INTO quartal_gewinn VALUES (?,?,?,?)",
                         (*k, heute.isoformat(), json.dumps(zusammenfuehren(gewinn.get(k, {}), q, "netto"), separators=(",", ":"))))
            mit += bool(q)
    log.info("Quartalsumsätze: %d fällig, %d mit Zahlen", len(picked), mit)
    return mit


def run(heute: date | None = None) -> int:
    from .universe import load_universe

    quartale_holen(load_universe(), heute)
    return 0


# ------------------------------------------------------------------ Seiten-Daten

def laden(conn, datum: str) -> tuple[list[str], dict[tuple[str, str], dict]]:
    """(Freitage, neuester zuerst; je Aktie die Zusatzfelder fr, et, ee, uy, lk, fp für ranking.json).
    lk nur bei Aktien, die seit über KURS_ALT Tagen keinen Kurs mehr haben: der letzte Kurstag oder "" (nie einer)."""
    _tabellen(conn)
    stand = date.fromisoformat(datum)
    signale = {(r["ticker"], r["market"]): r for r in conn.execute("SELECT * FROM kurs_signale")}
    werte = {k: json.loads(r["freitage"] or "{}") for k, r in signale.items()}
    tage = sorted({t for w in werte.values() for t in w if t < datum}, reverse=True)[:FREITAGE]
    out: dict[tuple[str, str], dict] = {}
    grenze = (stand - timedelta(days=KURS_ALT)).isoformat()
    neu = max((r["datum"] for r in signale.values()), default="")  # nur Aktien des letzten Laufs, nicht längst entfallene
    aktuell = {k: r["letzter"] or "" for k, r in signale.items() if r["datum"] == neu}
    ohne = {k: v for k, v in aktuell.items() if v < grenze}
    if len(ohne) > 0.05 * len(aktuell):  # so viele auf einmal: Yahoo-Ausfall, nicht der Abschied von der Börse
        ohne = {}
    for k, r in signale.items():
        x = out.setdefault(k, {})
        if k in ohne:
            x["lk"] = ohne[k]
        elif r["fest"] and r["datum"] == neu:
            x["fp"] = json.loads(r["fest"])
        fr = [werte[k].get(t) for t in tage]
        while fr and fr[-1] is None:
            fr.pop()
        if fr:
            x["fr"] = fr
        if (r["termin"] or "") >= datum:
            x["et"] = r["termin"]
            if r["termin_ca"]:
                x["ee"] = 1
    from . import fundamente

    jahre = fundamente.laden(conn)
    for r in conn.execute("SELECT * FROM quartal_umsatz").fetchall():
        uy = vorjahresvergleiche(ohne_jahreswerte(json.loads(r["daten"]), jahre.get((r["ticker"], r["market"]), {})), stand)
        if uy:
            out.setdefault((r["ticker"], r["market"]), {})["uy"] = uy
    return tage, out


def marktlinie(conn, datum: str) -> dict[str, list]:
    """{Markt: [Abstand des gleichgewichteten Markts zu seiner 200-Tage-Linie in %, Stand]}."""
    try:
        rows = conn.execute("""SELECT r.market, r.abstand, r.datum FROM markt_regime r
                               JOIN (SELECT market, MAX(datum) AS d FROM markt_regime WHERE datum<=? GROUP BY market) m
                                 ON m.market=r.market AND m.d=r.datum""", (datum,)).fetchall()
    except Exception:  # Tabelle gibt es erst nach dem ersten Strategie-Lauf
        return {}
    return {r["market"]: [round(r["abstand"] * 100, 1), r["datum"]] for r in rows
            if r["abstand"] is not None and math.isfinite(r["abstand"])}


def branchen(conn) -> dict[tuple[str, str], tuple[str | None, str | None]]:
    """(Sektor, Branche) je Aktie aus den früher geholten Daten: letzter bekannter Sektor, Branche aus den Abschlüssen."""
    out: dict[tuple[str, str], tuple] = {}
    for r in conn.execute("SELECT ticker, market, sector FROM rankings WHERE sector IS NOT NULL "
                          "AND sector NOT IN ('', 'Unbekannt') ORDER BY datum"):
        out[(r["ticker"], r["market"])] = (r["sector"], None)
    try:
        for r in conn.execute("SELECT ticker, market, sector, industry FROM bilanz_cache"):
            k = (r["ticker"], r["market"])
            out[k] = (r["sector"] or out.get(k, (None, None))[0], r["industry"])
    except Exception:  # erster Lauf: Tabelle gibt es noch nicht
        pass
    return out


RECHTSFORM = re.compile(r"\((class|klasse) [a-z]\)|\b(inc|incorporated|corporation|corp|company|plc|nv|sa|se|ag|ltd|"
                        r"limited|holding|holdings|the)\b")


def _name(n: str) -> str:
    n = re.sub(r"(?<=\b[a-z])\.", "", n.lower())  # n.v. -> nv
    return re.sub(r"[^a-z0-9]", "", RECHTSFORM.sub("", n))


def _gleiche_zahlen(a: dict, b: dict) -> bool:
    """Gleicher Abschluss: Stichtag, Marge und Wachstum passen. Trennt z. B. Heineken von Heineken Holding."""
    if a.get("gj") != b.get("gj"):
        return False
    return all((a.get(k) is None) == (b.get(k) is None) and (a.get(k) is None or abs(a[k] - b[k]) <= 1)
               for k in ("ug", "mg"))


def schaetzung_abgleichen(gleich: list[dict]) -> None:
    """Dieselbe Firma an zwei Börsen: Weicht das KGV auf den erwarteten Gewinn stark ab, gilt das der besser verfolgten Notierung,
    erkennbar an der Schätzung für das laufende Jahr (Airbus: Xetra 43,9, Paris 24,8). Der Kursunterschied wird umgerechnet."""
    gut = [r for r in gleich if (r["kz"].get("kn") or 0) > 0 and r["kz"].get("kl") is not None and r.get("k")]
    if not gut:
        return
    for r in gleich:
        kn = r["kz"].get("kn")
        if r["kz"].get("kl") is None and kn and kn > 0 and r.get("k") and 0.9 < r["k"] / gut[0]["k"] < 1.1:
            soll = gut[0]["kz"]["kn"] * r["k"] / gut[0]["k"]
            if not 0.8 < kn / soll < 1.25:
                r["kz"]["kn"] = round(soll, 1)


def doppelnotierungen(rows: list[dict]) -> None:
    """Setzt `dl` (gemeinsamer Schlüssel) bei Zeilen, die dieselbe Firma unter zwei Kürzeln sind."""
    nach_name: dict[str, list[dict]] = {}
    for r in rows:
        if _name(r["n"]):
            nach_name.setdefault(_name(r["n"]), []).append(r)
    for gruppe in nach_name.values():
        rest = gruppe
        while len(rest) > 1:
            erste = rest[0]
            gleich = [r for r in rest if r is erste or _gleiche_zahlen(erste.get("kz", {}), r.get("kz", {}))]
            if len(gleich) > 1:
                for r in gleich:
                    r["dl"] = f"{erste['m']}:{erste['t']}"
                schaetzung_abgleichen(gleich)
            rest = [r for r in rest if all(r is not g for g in gleich)]
