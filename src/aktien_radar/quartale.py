"""Quartals-Check der Spitzenwerte. Aufruf: python -m aktien_radar.quartale   (nach rank)

Übernommen aus dem Skill „trader-analyst“ (day-trader-skill), angepasst an das Wochen-Radar:
- Was übernommen ist: die Rechenregeln. Wachstum immer gegen dasselbe Quartal im Vorjahr (viele Firmen sind
  saisonal), Margen aus Quartalswerten, und der Warnhinweis, wenn der Nettogewinn über dem operativen Gewinn liegt
  (dann stecken Erträge außerhalb des Kerngeschäfts darin, z. B. Beteiligungen oder Steuereffekte).
- Was anders ist: die Quelle. Der Skill liest die SEC-Meldungen direkt (data.sec.gov). Die Seite ist in der
  Cloud-Umgebung gesperrt, und die SEC verlangt eine Kontakt-E-Mail im Abruf. Der Umweg über Finnhub
  (financials-reported) hatte im Test am 14.12.2026 Lücken (JPMorgan: Q2 und Q3 2026 fehlten) und auf ganze
  Zahlen gerundete Gewinne je Aktie (Coca-Cola). Deshalb Yahoo (Quartals-Gewinn-und-Verlust-Rechnung, alle Märkte,
  meist 5 Quartale). Stichprobe gegen die SEC-Meldungen: Apple Q1 2026 Nettogewinn 42,097 Mrd. $, JPMorgan Q1 2026
  16,494 Mrd. $, Coca-Cola Umsatz Q2 und Q3 2026 je 13,38 Mrd. $; alles gleich.
- Was nicht übernommen ist: Abschätzung, ob die nächsten Zahlen in einen Trade fallen (Tageshandel).

Grundsätze:
- Der Check ändert keinen Rang. Er liefert Prüfhinweise für Briefing, Dossier und Ranglisten-Seite.
- Keine KI, keine Kosten. Nur für die Spitzenwerte (je Markt die Top-Liste des Briefing-Profils und die Kurzlisten
  der anderen Profile), damit der Wochenlauf kaum länger dauert (etwa 1 bis 2 Minuten).
- Lieber kein Hinweis als ein falscher: Fehlt ein Wert oder das Vorjahresquartal, entfällt der Vergleich.
"""

from __future__ import annotations

import logging
import math
import sys
import time
from datetime import date, timedelta

import pandas as pd

from . import db
from .collect import setup_logging
from .config import MARKETS, load_settings
from .factors import DEFAULT_PROFILE, PROFILES
from .sources.yahoo import yahoo_symbol

log = logging.getLogger("aktien_radar")

ART = "quartale"
GUELTIG_TAGE = 6        # Wochenlauf: jede Woche frisch, ein zweiter Lauf in derselben Woche nutzt den Speicher
VORJAHR_SPIELRAUM = 20  # Tage; Yahoo setzt Quartalsenden auf das Monatsende (Apple: 27.06. -> 30.06.)
VERALTET_TAGE = 135     # letztes Quartalsende älter: Zahlen fehlen noch oder die Firma meldet nur halbjährlich
ZYKLISCH = {"Energy", "Basic Materials"}

# Schwellen der Hinweise (bewusst grob: ein Hinweis soll selten und dann wichtig sein)
UMSATZ_RUECKGANG = -5.0     # % zum Vorjahresquartal
GEWINN_EINBRUCH = -30.0     # % zum Vorjahresquartal
GEWINN_SPRUNG = 100.0       # % zum Vorjahresquartal, nur zyklische Sektoren (Spitzengewinn-Gefahr)
MARGE_SINKT = -3.0          # Prozentpunkte operative Marge zum Vorjahresquartal
SONDERPOSTEN_ANTEIL = 0.25  # Sondererträge (vor Steuern) ab diesem Anteil am Nettogewinn
# Nettogewinn erst ab 10 % über dem operativen Gewinn als Einmaleffekt werten: Zinserträge auf hohe Kassenbestände
# heben ihn oft um einige Prozent (Probelauf 14.12.2026: Andritz +8 %, Okta +8 %), das ist kein Sondereffekt
EINMAL_PUFFER = 0.10

# Zeilen der Yahoo-Tabelle, die erste vorhandene gilt
ZEILEN = {
    "umsatz": ["Total Revenue", "Operating Revenue"],
    "bruttogewinn": ["Gross Profit"],
    "kosten_umsatz": ["Cost Of Revenue"],
    "operativ": ["Operating Income", "Total Operating Income As Reported"],
    "netto": ["Net Income", "Net Income Common Stockholders"],
    "eps": ["Diluted EPS"],
    "sonderposten": ["Total Unusual Items"],
    "vorsteuer": ["Pretax Income"],
    "steuer": ["Tax Provision"],
    "minderheiten": ["Minority Interests"],
    "aufgegeben": ["Net Income Discontinuous Operations"],
}
# Stimmigkeit: Nettogewinn ≈ Vorsteuergewinn − Steuern ± Minderheiten ± aufgegebene Bereiche. Weicht er stärker ab,
# ist die Yahoo-Zeile vermutlich falsch (Probelauf 14.12.2026: Cewe Q3 2026 Vorsteuer −4,2 Mio., Steuer −1,2 Mio.,
# Yahoo-Nettogewinn +21,5 Mio.). Dann keine Gewinn-Hinweise, sondern „Daten prüfen“.
STIMMIG_ANTEIL = 0.25   # vom erwarteten Nettogewinn
STIMMIG_UMSATZ = 0.02   # mindestens diese Abweichung vom Umsatz, damit Rundung bei kleinen Gewinnen nicht zählt

HINWEIS_KURZ = {
    "daten_pruefen": "Gewinndaten unstimmig",
    "einmaleffekt": "Einmaleffekt im Gewinn",
    "sonderertrag": "Sonderertrag im Gewinn",
    "gewinnsprung": "Gewinn mehr als verdoppelt",
    "verlust": "Quartalsverlust",
    "gewinn_einbruch": "Gewinn eingebrochen",
    "umsatz_rueckgang": "Umsatz rückläufig",
    "marge_sinkt": "Marge sinkt",
    "veraltet": "Quartalszahlen alt",
}


# ------------------------------------------------------------------ Daten

def _zahl(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def quartale_aus_tabelle(df: pd.DataFrame | None) -> list[dict]:
    """Yahoo-Tabelle (Zeilen = Posten, Spalten = Quartalsende) -> [{"ende": "JJJJ-MM-TT", "umsatz": …}],
    neuestes zuerst. Quartale ohne Umsatz und ohne Nettogewinn fallen weg (Yahoo füllt alte Spalten mit Lücken)."""
    if df is None or df.empty:
        return []
    out = []
    for col in df.columns:
        try:
            ende = pd.Timestamp(col).date().isoformat()
        except (TypeError, ValueError):
            continue
        q = {"ende": ende}
        for key, labels in ZEILEN.items():
            q[key] = next((v for lab in labels if lab in df.index and (v := _zahl(df.at[lab, col])) is not None), None)
        if q["bruttogewinn"] is None and q["umsatz"] is not None and q["kosten_umsatz"] is not None:
            q["bruttogewinn"] = q["umsatz"] - q["kosten_umsatz"]
        if q["umsatz"] is not None or q["netto"] is not None:
            out.append(q)
    return sorted(out, key=lambda q: q["ende"], reverse=True)


def abrufen(symbol: str, retries: int = 2) -> list[dict] | None:
    """Quartalszahlen von Yahoo. None bei Fehler (nicht dasselbe wie eine leere Liste: dann gibt es keine Zahlen)."""
    import yfinance as yf

    err = None
    for attempt in range(retries + 1):
        try:
            return quartale_aus_tabelle(yf.Ticker(symbol).quarterly_income_stmt)
        except Exception as e:  # Yahoo-Fehler (401/429) sind vorübergehend
            err = e
        time.sleep(2 * (attempt + 1))
    log.warning("Quartalszahlen %s nicht verfügbar: %s", symbol, err)
    return None


# ------------------------------------------------------------------ Rechnen

def _pct(neu: float | None, alt: float | None) -> float | None:
    """Veränderung in %. Kein Wert, wenn die Basis fehlt oder nicht positiv ist (vom Verlust in den Gewinn
    ist keine sinnvolle Prozentzahl)."""
    if neu is None or alt is None or alt <= 0:
        return None
    return round(100.0 * (neu - alt) / alt, 1)


def _marge(teil: float | None, ganz: float | None) -> float | None:
    if teil is None or not ganz or ganz <= 0:
        return None
    return round(100.0 * teil / ganz, 1)


def vorjahresquartal(quartale: list[dict], ende: str) -> dict | None:
    ziel = date.fromisoformat(ende) - timedelta(days=365)
    best = None
    for q in quartale:
        abstand = abs((date.fromisoformat(q["ende"]) - ziel).days)
        if abstand <= VORJAHR_SPIELRAUM and (best is None or abstand < best[0]):
            best = (abstand, q)
    return best[1] if best else None


def unstimmig(q: dict) -> bool:
    """True, wenn der Nettogewinn nicht zu Vorsteuergewinn und Steuern passt (Datenfehler bei Yahoo)."""
    netto, vor, steuer = q.get("netto"), q.get("vorsteuer"), q.get("steuer")
    if netto is None or vor is None or steuer is None:
        return False
    erwartet = vor - steuer + (q.get("minderheiten") or 0) + (q.get("aufgegeben") or 0)
    grenze = max(STIMMIG_ANTEIL * abs(erwartet), STIMMIG_UMSATZ * abs(q.get("umsatz") or 0))
    return abs(netto - erwartet) > grenze


def analyse(quartale: list[dict], heute: date, sektor: str | None = None) -> dict:
    """Letztes Quartal gegen das Vorjahresquartal, mit Hinweisen. Ohne Zahlen: {"status": "keine Daten"}."""
    if not quartale:
        return {"status": "keine Daten", "hinweise": []}
    cur = quartale[0]
    vj = vorjahresquartal(quartale[1:], cur["ende"]) or {}
    r = {
        "status": "ok", "ende": cur["ende"], "vorjahr_ende": vj.get("ende"),
        "umsatz": cur["umsatz"], "netto": cur["netto"], "operativ": cur["operativ"],
        "umsatz_yoy": _pct(cur["umsatz"], vj.get("umsatz")),
        # Im Verlust ist eine Prozentzahl irreführend (K+S: -5.913 % bei winziger Vorjahresbasis)
        "netto_yoy": _pct(cur["netto"], vj.get("netto")) if (cur["netto"] or 0) > 0 else None,
        "eps": cur["eps"], "eps_yoy": _pct(cur["eps"], vj.get("eps")),
        "bruttomarge": _marge(cur["bruttogewinn"], cur["umsatz"]),
        "op_marge": _marge(cur["operativ"], cur["umsatz"]),
        "op_marge_vj": _marge(vj.get("operativ"), vj.get("umsatz")),
        "netto_marge": _marge(cur["netto"], cur["umsatz"]),
        "aufgegeben": cur.get("aufgegeben"),
    }
    h = []
    netto, op = cur["netto"], cur["operativ"]
    cur_falsch, vj_falsch = unstimmig(cur), bool(vj) and unstimmig(vj)
    if cur_falsch or vj_falsch:  # Gewinnzahl nicht verlässlich: keine Gewinnvergleiche daraus
        h.append("daten_pruefen")
        r["netto_yoy"] = r["eps_yoy"] = None
    if cur_falsch:  # und keine Gewinn-Hinweise zum aktuellen Quartal
        netto = r["netto"] = r["netto_marge"] = None
    # Regel aus trader-analyst: Nettogewinn über operativem Gewinn -> Erträge außerhalb des Kerngeschäfts
    if netto is not None and op is not None and netto > 0 and (op <= 0 or netto > op * (1 + EINMAL_PUFFER)):
        h.append("einmaleffekt")
    elif (netto is not None and netto > 0 and cur["sonderposten"] is not None
          and cur["sonderposten"] >= SONDERPOSTEN_ANTEIL * netto):
        h.append("sonderertrag")
    if netto is not None and netto < 0:
        h.append("verlust")
    elif r["netto_yoy"] is not None and r["netto_yoy"] <= GEWINN_EINBRUCH:
        h.append("gewinn_einbruch")
    if sektor in ZYKLISCH and r["netto_yoy"] is not None and r["netto_yoy"] >= GEWINN_SPRUNG:
        h.append("gewinnsprung")
    if r["umsatz_yoy"] is not None and r["umsatz_yoy"] <= UMSATZ_RUECKGANG:
        h.append("umsatz_rueckgang")
    if r["op_marge"] is not None and r["op_marge_vj"] is not None and r["op_marge"] - r["op_marge_vj"] <= MARGE_SINKT:
        h.append("marge_sinkt")
    if (heute - date.fromisoformat(cur["ende"])).days > VERALTET_TAGE:
        h.append("veraltet")
    r["hinweise"] = h
    return r


# ------------------------------------------------------------------ Text

def _p(v: float | None, plus: bool = True) -> str:
    if v is None:
        return "–"
    return (f"{v:+.1f} %" if plus else f"{v:.1f} %").replace(".", ",")


def _datum(iso: str) -> str:
    return ".".join(reversed(iso.split("-")))


def kurztext(a: dict) -> str:
    """Ein Satz für Briefing, Dossier und Seite."""
    if a.get("status") != "ok":
        return "Keine Quartalszahlen bei Yahoo."
    teile = []
    if a["umsatz_yoy"] is not None:
        teile.append(f"Umsatz {_p(a['umsatz_yoy'])}")
    if a["netto_yoy"] is not None:
        teile.append(f"Nettogewinn {_p(a['netto_yoy'])}")
    if a["eps_yoy"] is not None and (a["netto"] or 0) > 0:
        teile.append(f"Gewinn je Aktie {_p(a['eps_yoy'])}")
    text = f"Quartal bis {_datum(a['ende'])}: "
    text += (", ".join(teile) + " zum Vorjahresquartal") if teile else (
        "kein Vergleich zum Vorjahresquartal möglich" if not a.get("vorjahr_ende") else "Vergleich unvollständig")
    if a["netto"] is not None and a["netto"] < 0:
        text += "; Nettoverlust im Quartal"
    if a["op_marge"] is not None:
        text += f"; operative Marge {_p(a['op_marge'], False)}"
        if a["op_marge_vj"] is not None:
            text += f" (Vorjahr {_p(a['op_marge_vj'], False)})"
    return text + "."


def hinweis_texte(a: dict) -> list[str]:
    """Erklärende Sätze zu den Hinweisen, nüchtern und ohne Urteil über die Aktie."""
    out = []
    for k in a.get("hinweise", []):
        if k == "daten_pruefen":
            out.append("Gewinnzahlen bei Yahoo in sich unstimmig (Nettogewinn passt nicht zu Vorsteuergewinn und Steuern); "
                       "betroffene Gewinnvergleiche weggelassen. Zahlen im Quartalsbericht der Firma prüfen.")
        elif k == "einmaleffekt":
            aufg, netto = a.get("aufgegeben"), a.get("netto")
            if aufg and netto and aufg >= 0.25 * abs(netto):
                quelle = (f"darunter ein Beitrag aufgegebener Geschäftsbereiche ({aufg / netto * 100:.0f} % des "
                          "Nettogewinns, z. B. Verkauf einer Sparte)")
            else:
                quelle = "z. B. Beteiligungen, Zinsen, Steuereffekte"
            out.append(f"Nettogewinn liegt über dem operativen Gewinn: Er enthält Erträge außerhalb des Kerngeschäfts "
                       f"({quelle}). Das KGV kann dadurch zu günstig wirken.")
        elif k == "sonderertrag":
            out.append("Sondererträge machen mindestens ein Viertel des Nettogewinns aus. Das KGV kann dadurch zu günstig wirken.")
        elif k == "gewinnsprung":
            out.append("Gewinn mehr als verdoppelt in einem zyklischen Sektor: Bewertung kann auf einem Spitzengewinn beruhen.")
        elif k == "verlust":
            out.append("Letztes Quartal mit Nettoverlust.")
        elif k == "gewinn_einbruch":
            out.append("Gewinn deutlich unter dem Vorjahresquartal: Kennzahlen der letzten 12 Monate können ihn noch "
                       "zu hoch zeigen.")
        elif k == "umsatz_rueckgang":
            out.append("Umsatz schrumpft gegenüber dem Vorjahresquartal.")
        elif k == "marge_sinkt":
            out.append(f"Operative Marge {_p(a['op_marge'] - a['op_marge_vj'], True).replace(' %', ' Prozentpunkte')} "
                       "zum Vorjahresquartal.")
        elif k == "veraltet":
            out.append(f"Letzte Quartalszahlen bei Yahoo vom {_datum(a['ende'])}: neuere fehlen noch, oder die Firma "
                       "meldet nur halbjährlich.")
    return out


# ------------------------------------------------------------------ Auswahl, Speichern, Lauf

def auswahl(today: pd.DataFrame, profil: str = DEFAULT_PROFILE) -> list[tuple[str, str]]:
    """Je Markt die Top-Liste des Briefing-Profils und die Kurzlisten der anderen Profile (ohne Datenlücken)."""
    from .briefing import MAX_LUECKEN, OTHER_TOP_N, TOP_N, profile_top

    ok = today[today["daten_luecken"] < MAX_LUECKEN]
    out: list[tuple[str, str]] = []
    for market in MARKETS:
        m = ok[ok["market"] == market]
        for name, prof in PROFILES.items():
            if prof["rang"] not in m or m[prof["rang"]].isna().all():
                continue
            for r in profile_top(m, name, TOP_N if name == profil else OTHER_TOP_N).itertuples():
                if (r.ticker, r.market) not in out:
                    out.append((r.ticker, r.market))
    return out


def laden(conn, max_alter_tage: int = 30, heute: date | None = None) -> dict[tuple[str, str], dict]:
    """Gespeicherte Checks: {(ticker, markt): Analyse-Dict mit "abgerufen"}."""
    return db.load_pruefungen(conn, ART, ((heute or date.today()) - timedelta(days=max_alter_tage)).isoformat())


def run(profil: str | None = None, heute: date | None = None, holen=abrufen, pause: float = 0.5) -> int:
    heute = heute or date.today()
    profil = profil or load_settings().profil
    if profil not in PROFILES:
        profil = DEFAULT_PROFILE
    with db.connect() as conn:
        datum = db.latest_ranking_date(conn)
        if not datum:
            log.error("Quartals-Check: noch kein Ranking vorhanden")
            return 1
        today = pd.read_sql_query("SELECT * FROM rankings WHERE datum=?", conn, params=(datum,))
        if PROFILES[profil]["rang"] not in today or today[PROFILES[profil]["rang"]].isna().all():
            profil = "defensiv"
        picked = auswahl(today, profil)
        frisch = set(laden(conn, GUELTIG_TAGE, heute))
        sektor = {(r.ticker, r.market): r.sector for r in today.itertuples()}
        neu = fehler = hinweise = 0
        for ticker, market in picked:
            if (ticker, market) in frisch:
                continue
            q = holen(yahoo_symbol(ticker, market))
            if q is None:  # Abruf gescheitert: alter Stand bleibt (bis 30 Tage), nichts Falsches speichern
                fehler += 1
                continue
            a = analyse(q, heute, sektor.get((ticker, market)))
            db.save_pruefung(conn, ART, ticker, market, heute.isoformat(), a)
            conn.commit()
            neu += 1
            hinweise += bool(a["hinweise"])
            time.sleep(pause)
    log.info("Quartals-Check: %d Spitzenwerte, %d neu geprüft (%d mit Hinweis), %d aus dem Speicher, %d Abrufe gescheitert",
             len(picked), neu, hinweise, len(picked) - neu - fehler, fehler)
    return 0


def briefing_lines(keys: list[tuple[str, str]], checks: dict, names: dict) -> list[str]:
    """Abschnitt fürs Briefing: wie viele geprüft, und die Werte mit Hinweis."""
    geprueft = [k for k in keys if k in checks and checks[k].get("status") == "ok"]
    if not geprueft:
        return []
    mit = [k for k in geprueft if checks[k]["hinweise"]]
    lines = ["## Quartals-Check der Spitzenwerte", "",
             f"Letztes Quartal gegen das Vorjahresquartal (Yahoo, Regeln aus trader-analyst). Geprüft: {len(geprueft)} "
             f"Werte der Top-Listen, davon {len(mit)} mit Hinweis. Prüfhinweise, kein Urteil; der Rang bleibt unverändert.", ""]
    for k in mit:
        a = checks[k]
        lines.append(f"- **{names.get(k, k[0])} ({k[0]}, {k[1]})**: {kurztext(a)} " + " ".join(hinweis_texte(a)))
    lines.append("")
    return lines


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
