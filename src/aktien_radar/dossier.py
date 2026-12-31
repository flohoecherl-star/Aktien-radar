"""Pro und Contra der Spitzenwerte: Warum steht die Aktie oben, was spricht dagegen?

Aufruf: python -m aktien_radar.dossier   (nach rank, web und collect)

Grundsätze:
- Der Faktor-Score entscheidet über die Rangfolge, das Dossier nie. Es erklärt nur und sucht Gegenargumente.
- Jeder Punkt trägt seinen Beleg: Kennzahl (aus den gelieferten Daten), News (Nummer der Meldung) oder
  KI-Wissen (Trainingswissen des Modells, ungeprüft und möglicherweise veraltet).
- Gegenargumente sind Pflicht und mindestens so gründlich wie die Argumente dafür. Ein Dossier, das nur
  überzeugt, verstärkt Bestätigungsfehler; deshalb immer auch: Warum ist die Aktie günstig, was preist der
  Markt ein, und welche beobachtbaren Ereignisse würden die These widerlegen.
- Kosten: nur die Spitze des Briefing-Profils (je Markt TOP_N), ein Dossier bleibt bis zu GUELTIG_TAGE gültig
  und wird früher nur neu geschrieben, wenn eine neue relevante negative Meldung auftaucht.
"""

from __future__ import annotations

import json
import logging
import math
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from typing import Literal

import anthropic
import pandas as pd
from pydantic import BaseModel, Field

from . import db, pruefungen
from .briefing import MAX_LUECKEN, profile_top
from .collect import setup_logging
from .config import DATA_DIR, MARKETS, load_settings
from .factors import DEFAULT_PROFILE, NOT_FOR_FIN, PROFILES
from .sources import finnhub, googlenews
from .text import sauber
from .usage import TRACKER

log = logging.getLogger("aktien_radar")
TOP_N = 5  # je Markt, im Briefing-Profil
GUELTIG_TAGE = 7
NEWS_TAGE = 30
MAX_NEWS = 20
HISTORY_DIR = DATA_DIR / "history"
ZYKLISCH = {"Energy", "Basic Materials"}  # Gewinne schwanken mit Rohstoffpreisen: Gefahr der Spitzengewinn-Bewertung


class Punkt(BaseModel):
    text: str = Field(description="Ein bis zwei sachliche Sätze auf Deutsch, mit Zahl, wenn eine vorliegt")
    beleg: Literal["Kennzahl", "News", "KI-Wissen"] = Field(
        description="Kennzahl = steht in den gelieferten Daten; News = steht in einer gelieferten Meldung; "
                    "KI-Wissen = eigenes Wissen über die Firma, nicht in den Daten")
    news_nr: list[int] = Field(default_factory=list, description="Nummern der gelieferten Meldungen, nur bei beleg=News")


class Kennzahl(BaseModel):
    name: str = Field(description="Bezeichnung der Kennzahl, z. B. KGV (erwartet)")
    wert: str = Field(description="Wert genau wie in den gelieferten Kennzahlen, z. B. 14,7 oder 6,2 %")
    einordnung: str = Field(description="Ein Satz: hoch oder niedrig im Vergleich wozu (Sektormedian)? "
                                        "Bei Abweichung vom Standard-Set mit Halbsatz begründen")


class Schwerpunkt(BaseModel):
    schlagwort: str = Field(description="Zwei bis vier Wörter")
    text: str = Field(description="Zwei bis drei Sätze, firmenspezifisch, mit Zahl oder Ereignis")
    beleg: Literal["Kennzahl", "News", "KI-Wissen"]
    news_nr: list[int] = Field(default_factory=list, description="Nummern der gelieferten Meldungen, nur bei beleg=News")


class Dossier(BaseModel):
    kurzfassung: str = Field(description="Zwei Sätze: womit die Firma Geld verdient und warum sie im Ranking oben steht")
    kennzahlen: list[Kennzahl] = Field(description="Genau 3 Kennzahlen nach den Branchenregeln")
    chance: Schwerpunkt = Field(description="Die eine wichtigste Chance: konkreter Treiber dieser Firma, kein Allgemeinplatz")
    risiko: Schwerpunkt = Field(description="Das eine wesentlichste, firmenspezifische Risiko; genauso lang wie die Chance")
    besonderheit: list[Punkt] = Field(description="1 bis 3 Punkte: Geschäftsmodell, Marktstellung, Wettbewerbsvorteil")
    dafuer: list[Punkt] = Field(description="3 bis 5 Punkte, die für die Aktie sprechen")
    dagegen: list[Punkt] = Field(description="3 bis 5 Punkte, die gegen die Aktie sprechen, ebenso gründlich wie dafür")
    warum_guenstig: str = Field(description="Zwei bis drei Sätze: Was preist der Markt vermutlich ein? Ist eine "
                                            "Bewertungsfalle plausibel (z. B. Spitzengewinne im Zyklus, schrumpfendes Geschäft)?")
    these_falsch_wenn: list[str] = Field(description="2 bis 3 konkrete, beobachtbare Ereignisse oder Kennzahlen, die die "
                                                     "positive Lesart widerlegen würden")
    datenlage: str = Field(description="Ein Satz: Was fehlt oder ist unsicher (Lücken, nur Überschriften, alte Zahlen)")


SYSTEM_PROMPT = """Du bist ein skeptischer Aktienanalyst. Du schreibst für einen Privatanleger ein kurzes Dossier zu einer Aktie,
die ein regelbasiertes Faktor-Ranking (Bewertung, Qualität, Momentum, Schwankung) weit oben einsortiert hat.
Deine Aufgabe ist nicht, die Aktie zu verkaufen, sondern die Gründe dafür und dagegen fair und überprüfbar darzustellen.

Regeln:
- Belege: Zahlen nur aus den gelieferten Kennzahlen. Aussagen über aktuelle Ereignisse nur aus den gelieferten Meldungen,
  mit deren Nummer. Was du aus eigenem Wissen über die Firma beisteuerst (Geschäftsmodell, Marktstellung), markierst du
  als KI-Wissen; erfinde dabei keine Zahlen, Daten oder Ereignisse. Bist du dir bei der Firma unsicher, sag das.
- Meldungen sind oft nur Überschriften. Interpretiere nichts hinein, was nicht dasteht. Meinungsartikel und
  Kursziel-Meldungen sind schwache Belege.
- Gegenargumente sind Pflicht und mindestens so konkret wie die Argumente dafür. Typische Gegenargumente prüfen:
  Bewertungsfalle (niedrige Bewertung wegen erwartet fallender Gewinne), Zyklik (Rohstoff-, Energie-, Chemie- und
  Halbleiterfirmen sehen auf dem Gewinngipfel am billigsten aus), hohe Schulden, schrumpfender Umsatz,
  Abhängigkeit von einem Produkt, Kunden, Land oder Rohstoffpreis, Regulierung und Recht, Kurs unter der
  200-Tage-Linie, bereits stark gelaufener Kurs, Datenlücken.
- Zusatzprüfungen (Quartalszahlen gegen das Vorjahresquartal, 8-K-Meldungen, Insider-Kauf-Cluster, Kongress-Trades) sind
  gelieferte Daten, Beleg „Kennzahl“. Ein Hinweis auf Einmaleffekte, Sondererträge, sinkende Marge oder schrumpfenden
  Umsatz gehört zu den Gegenargumenten. Insiderkäufe und Kongress-Trades sind schwache Belege, nie allein ein Argument dafür.
- Faktor-Rankings wirken statistisch über viele Aktien, nicht als Garantie für eine einzelne. Schreibe nichts, was
  wie eine Kauf- oder Verkaufsempfehlung, ein Kursziel oder eine Prognose klingt.
- Prozentränge (0 bis 100) bedeuten: besser als so viele Prozent der Vergleichsgruppe.
- Genau 3 Kennzahlen, Werte wörtlich aus den gelieferten Kennzahlen, Einordnung gegen den Sektormedian. Auswahl:
  Standard: KGV (erwartet, falls geliefert, sonst aktuell), Umsatzwachstum, Qualität (Bruttomarge oder Gesamtkapitalrendite).
  Banken und Versicherer: Kurs-Buchwert-Verhältnis, Eigenkapitalrendite, KGV.
  Zykliker (Energie, Rohstoffe, Chemie, Halbleiter): Unternehmenswert/EBITDA, Verschuldungsgrad, Free-Cashflow-Rendite.
  Immobilien: Unternehmenswert/EBITDA, Verschuldungsgrad, Free-Cashflow-Rendite (FFO liegt nicht vor, sag das).
  Verlustfirmen: Umsatzwachstum, Bruttomarge, Free-Cashflow-Rendite.
  Weichst du vom Standard ab, begründe das in der Einordnung mit einem Halbsatz.
- Chance und Risiko: je die eine wichtigste, firmenspezifisch, mit Zahl oder Ereignis, gleich lang. Kein Allgemeinplatz
  wie Rezession, Marktschwankung oder KI-Boom ohne Bezug zur Firma.
- Schreibe sachlich, deutsch, ohne Werbesprache und ohne Ausrufezeichen."""


def _f(v) -> float | None:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _pct(v) -> str:
    return "–" if v is None else f"{v * 100:.1f} %".replace(".", ",")


def _x(v) -> str:
    return "–" if v is None else f"{v:.1f}".replace(".", ",")


def auswahl(today: pd.DataFrame, profil: str = DEFAULT_PROFILE, n: int = TOP_N) -> list[tuple[str, str]]:
    """Je Markt die ersten n der Top-Liste des Briefing-Profils (mit Sektordeckel, ohne Datenlücken)."""
    ok = today[today["daten_luecken"] < MAX_LUECKEN]
    out: list[tuple[str, str]] = []
    for market in MARKETS:
        top = profile_top(ok[ok["market"] == market], profil, n)
        out += [(r.ticker, r.market) for r in top.itertuples()]
    return out


# Kennzahl -> (Bezeichnung, Formatierer, Umrechnung aus dem Rohwert)
KENNZAHLEN = [
    ("earnings_yield", "KGV (aktuell, letzte 12 Monate)", _x, lambda v: 1 / v if v and v > 0 else None),
    ("fwd_earnings_yield", "KGV (erwartet, Analysten)", _x, lambda v: 1 / v if v and v > 0 else None),
    ("ebitda_ev", "Unternehmenswert / EBITDA", _x, lambda v: 1 / v if v and v > 0 else None),
    ("fcf_yield", "Free-Cashflow-Rendite", _pct, lambda v: v),
    ("book_yield", "Kurs-Buchwert-Verhältnis", _x, lambda v: 1 / v if v and v > 0 else None),
    ("gross_margin", "Bruttomarge", _pct, lambda v: v),
    ("roa", "Gesamtkapitalrendite (ROA)", _pct, lambda v: v),
    ("roe", "Eigenkapitalrendite (ROE)", _pct, lambda v: v),
    ("debt_to_equity", "Verschuldungsgrad (Schulden/Eigenkapital in %)", _x, lambda v: v if v is not None and v < 1e5 else None),
    ("revenue_growth", "Umsatzwachstum (letztes Quartal zum Vorjahr)", _pct, lambda v: v),
    ("earnings_growth", "Gewinnwachstum (letztes Quartal zum Vorjahr)", _pct, lambda v: v),
    ("eps_forward_growth", "Erwartetes Gewinnwachstum je Aktie (Analysten)", _pct, lambda v: v),
    ("mom_12_1", "Kursentwicklung 12 Monate (ohne letzten Monat)", _pct, lambda v: v),
    ("volatility", "Schwankung pro Jahr", _pct, lambda v: v),
    ("trend_200", "Abstand zur 200-Tage-Linie", _pct, lambda v: v),
]


def ist_finanzwert(row: pd.Series) -> bool:
    """Banken und Versicherer: nur für sie wird der Buchwert erhoben (factors.FIN_ONLY)."""
    return _f(row.get("book_yield")) is not None


def kennzahlen_text(row: pd.Series, peers: pd.DataFrame) -> list[str]:
    """Rohkennzahlen mit dem Median der Vergleichsgruppe (gleicher Sektor im selben Markt)."""
    lines = []
    fin = ist_finanzwert(row)
    for col, label, fmt, conv in KENNZAHLEN:
        if col not in row or (fin and col in NOT_FOR_FIN):
            continue
        v = conv(_f(row[col]))
        if v is None:
            continue
        med = None
        if col in peers and len(peers) >= 5:
            vals = [conv(_f(x)) for x in peers[col]]
            vals = [x for x in vals if x is not None]
            med = float(pd.Series(vals).median()) if len(vals) >= 5 else None
        lines.append(f"- {label}: {fmt(v)}" + (f" (Median Sektor: {fmt(med)})" if med is not None else ""))
    return lines


def news_holen(ticker: str, name: str, market: str, finnhub_key: str | None) -> list[dict]:
    """Überschriften der letzten NEWS_TAGE Tage: Finnhub (nur US, mit Kurztext) und Google News."""
    items = []
    if market == "US" and finnhub_key:
        try:
            items += finnhub.fetch(ticker, finnhub_key, NEWS_TAGE)
        except Exception as e:
            log.warning("Dossier: Finnhub %s fehlgeschlagen: %s", ticker, e)
    try:
        items += googlenews.fetch(ticker, name, NEWS_TAGE, market=market, limit=MAX_NEWS)
    except Exception as e:
        log.warning("Dossier: Google News %s fehlgeschlagen: %s", ticker, e)
    seen, out = set(), []
    for it in sorted(items, key=lambda i: i.published_at, reverse=True):
        key = it.headline.lower()[:80]
        if key in seen:
            continue
        seen.add(key)
        out.append({"h": it.headline, "u": it.url, "q": it.source.split("/", 1)[-1],
                    "d": it.published_at.date().isoformat(), "s": (it.summary or "")[:300]})
    return out[:MAX_NEWS]


def bewertete_news(conn, ticker: str, market: str) -> list[dict]:
    """Bereits von der KI bewertete Meldungen (Relevanz ab 4) der letzten NEWS_TAGE Tage."""
    rows = conn.execute(
        """SELECT n.headline, n.url, n.source, n.published_at, n.summary, s.relevanz, s.richtung
           FROM news n JOIN news_scores s USING (uid)
           WHERE n.ticker=? AND n.market=? AND s.relevanz >= 4 AND n.published_at >= datetime('now', ?)
           ORDER BY n.published_at DESC LIMIT 10""",
        (ticker, market, f"-{NEWS_TAGE} days")).fetchall()
    return [{"h": r["headline"], "u": r["url"] or "", "q": (r["source"] or "").split("/", 1)[-1],
             "d": str(r["published_at"])[:10], "s": (r["summary"] or "")[:300],
             "k": f"Relevanz {r['relevanz']}, {r['richtung']}"} for r in rows]


def news_mischen(frisch: list[dict], bewertet: list[dict]) -> list[dict]:
    out, seen = [], set()
    for n in bewertet + frisch:  # bewertete zuerst, sie tragen die Einschätzung
        key = n["h"].lower()[:80]
        if key not in seen:
            seen.add(key)
            out.append(n)
    return sorted(out, key=lambda n: n["d"], reverse=True)[:MAX_NEWS]


def nutzer_text(name: str, ticker: str, market: str, row: pd.Series, profil: str, n_markt: int,
                kennzahlen: list[str], beschreibung: str, themen: list[str], technik: dict | None,
                news: list[dict]) -> str:
    prof = PROFILES[profil]
    saeulen = ", ".join(f"{lab} {_x(_f(row.get(col)))}" for col, lab in
                        (("bewertung", "Bewertung"), ("qualitaet", "Qualität"), ("momentum", "Momentum"),
                         ("risiko", "Niedriges Risiko"), ("o_wachstum", "Wachstum")) if _f(row.get(col)) is not None)
    teile = [
        f"Aktie: {name} (Ticker {ticker}, Markt {MARKETS.get(market, market)}, Sektor {row.get('sector') or 'unbekannt'})",
        f"Profil {prof['label']}: Rang {int(row[prof['rang']])} von {n_markt}, Score {_x(_f(row[prof['score']]))}.",
        f"Säulen als Prozentrang 0–100 (Bewertung und Qualität im Sektor, sonst im Markt): {saeulen}.",
        f"Fehlende Kennzahlen: {int(row.get('daten_luecken') or 0)}.",
    ]
    if row.get("sector") in ZYKLISCH:
        teile.append("Hinweis: zyklischer Sektor, prüfe die Gefahr einer Bewertung auf Spitzengewinnen.")
    teile += ["", "Kennzahlen (Yahoo, letzte verfügbare Werte):", *kennzahlen]
    if beschreibung:
        teile += ["", f"Kurzbeschreibung aus der Themen-Einordnung: {beschreibung}"]
    if themen:
        teile.append("Themen: " + "; ".join(themen))
    if technik:
        teile += ["", f"Charttechnik (Regel): {technik.get('kurztext')}"]
    teile += ["", f"Meldungen der letzten {NEWS_TAGE} Tage (neueste zuerst, oft nur Überschrift):"]
    if news:
        for i, n in enumerate(news, 1):
            extra = f" [{n['k']}]" if n.get("k") else ""
            teile.append(f"{i}. {n['d']} · {n['q']}: {n['h']}{extra}" + (f" — {n['s']}" if n.get("s") else ""))
    else:
        teile.append("(keine Meldungen gefunden)")
    return "\n".join(teile)


class DossierWriter:
    def __init__(self, model: str, effort: str = "low", client: anthropic.Anthropic | None = None,
                 api_key: str | None = None):
        self.model = model
        self.effort = effort
        self.client = client or anthropic.Anthropic(api_key=api_key)

    def write(self, text: str) -> Dossier | None:
        try:
            response = self.client.messages.parse(
                model=self.model,
                max_tokens=6000,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": text}],
                output_config={"effort": self.effort},
                output_format=Dossier,
            )
        except (anthropic.RateLimitError, anthropic.APIConnectionError):
            log.warning("Dossier: Claude gerade nicht erreichbar")
            return None
        except anthropic.APIStatusError as e:
            log.error("Dossier: Claude-Fehler %s", e.status_code)
            return None
        TRACKER.record("dossier", self.model, getattr(response, "usage", None))
        if response.stop_reason == "refusal" or response.parsed_output is None:
            log.warning("Dossier: keine Antwort (stop_reason=%s)", response.stop_reason)
            return None
        return response.parsed_output


_ZAHL = re.compile(r"-?\d+(?:[.,]\d+)?")


def bereinigen(d: Dossier, n_news: int, daten: str = "") -> Dossier:
    """News-Nummern außerhalb der gelieferten Liste entfernen; News-Belege ohne gültige Nummer gelten als KI-Wissen.
    Kennzahl-Werte, deren Zahl nicht in den gelieferten Daten steht, werden als ungeprüft markiert."""
    for p in [*d.besonderheit, *d.dafuer, *d.dagegen, d.chance, d.risiko]:
        p.news_nr = [i for i in p.news_nr if 1 <= i <= n_news]
        if p.beleg == "News" and not p.news_nr:
            p.beleg = "KI-Wissen"
        if p.beleg != "News":
            p.news_nr = []
    if daten:
        for k in d.kennzahlen:
            zahlen = _ZAHL.findall(k.wert)
            if zahlen and not all(z.replace(".", ",") in daten for z in zahlen):
                k.wert += " (nicht in den Daten, ungeprüft)"
    d.kennzahlen = d.kennzahlen[:3]
    return d


def faellig_grund(conn, ticker: str, market: str, heute: date, gueltig_tage: int = GUELTIG_TAGE) -> int | None:
    """Warum ein Dossier neu geschrieben werden muss, als Dringlichkeit: 0 = fehlt (oder altes Format),
    1 = seitdem relevante negative Meldung, 2 = älter als gueltig_tage. None = noch gültig."""
    row = conn.execute("SELECT erstellt, inhalt, news FROM dossiers WHERE ticker=? AND market=?", (ticker, market)).fetchone()
    if row is None or "kennzahlen" not in json.loads(row["inhalt"] or "{}"):  # fehlend oder altes Format
        return 0
    neu = conn.execute(
        """SELECT 1 FROM news n JOIN news_scores s USING (uid)
           WHERE n.ticker=? AND n.market=? AND s.richtung='negativ' AND s.relevanz >= 6 AND s.scored_at > ?""",
        (ticker, market, row["erstellt"])).fetchone()
    if neu is not None:
        return 1
    if ohne_alte_meldungen(json.loads(row["inhalt"]), json.loads(row["news"] or "[]"))[2]:  # beruft sich auf neu datierte alte Artikel
        return 1
    erstellt = date.fromisoformat(row["erstellt"][:10])
    return 2 if (heute - erstellt).days >= gueltig_tage else None


def faellig(conn, ticker: str, market: str, heute: date) -> bool:
    """Neu schreiben, wenn kein Dossier da ist, es älter als GUELTIG_TAGE ist oder seitdem eine relevante
    negative Meldung dazukam."""
    return faellig_grund(conn, ticker, market, heute) is not None


def reihenfolge(picked: list[tuple[str, str]], gruende: dict[tuple[str, str], int],
                stand: dict[tuple[str, str], str] | None = None) -> list[tuple[str, str]]:
    """Fällige Dossiers in der Reihenfolge, in der das Budget sie bekommt: erst fehlende, dann solche mit neuer
    negativer Meldung, dann abgelaufene; innerhalb davon Platz 1 aller Märkte vor Platz 2 usw.
    Was heute nicht mehr ins Budget passt, bleibt mit dem alten Stand sichtbar und kommt morgen dran.
    Mit stand (Erstellzeit je Aktie) kommt bei gleichem Grund das älteste zuerst, damit bei einer Obergrenze
    je Lauf auch die hinteren Plätze an die Reihe kommen."""
    platz: dict[tuple[str, str], int] = {}
    zaehler: dict[str, int] = {}
    for k in picked:
        zaehler[k[1]] = zaehler.get(k[1], 0) + 1
        platz[k] = zaehler[k[1]]
    faellige = [k for k in picked if k in gruende]
    return sorted(faellige, key=lambda k: (gruende[k], (stand or {}).get(k, ""), platz[k]))


def grundlage(profil: str) -> tuple[str, str, pd.DataFrame, dict] | None:
    """(Datum, Profil, Ranking mit Rohkennzahlen, Namen) des letzten Laufs; None ohne Ranking."""
    if profil not in PROFILES:
        profil = DEFAULT_PROFILE
    from .universe import load_universe

    names = {(u["ticker"], u["market"]): u["name"] for u in load_universe()}
    with db.connect() as conn:
        datum = db.latest_ranking_date(conn)
        if not datum:
            return None
        today = pd.read_sql_query("SELECT * FROM rankings WHERE datum=?", conn, params=(datum,))
    hist = HISTORY_DIR / f"ranking_{datum}.csv"
    roh = pd.read_csv(hist) if hist.exists() else today  # Rohkennzahlen stehen nur in der Tages-CSV
    roh = roh.drop(columns=[c for c in roh.columns if c in today.columns and c not in ("ticker", "market")])
    full = today.merge(roh, on=["ticker", "market"], how="left")
    if {"earnings_yield", "eps_forward_growth"} <= set(full.columns):  # erwartetes KGV = aktuelles KGV / (1 + Wachstum)
        g = full["eps_forward_growth"]
        full["fwd_earnings_yield"] = (full["earnings_yield"] * (1 + g)).where((full["earnings_yield"] > 0) & (g > -1))
    if PROFILES[profil]["rang"] not in full or full[PROFILES[profil]["rang"]].isna().all():
        profil = "defensiv"
    return datum, profil, full, names


def unterlagen(conn, ticker: str, market: str, datum: str, profil: str, full: pd.DataFrame, names: dict,
               pruef: dict, finnhub_key: str | None) -> tuple[str, list[dict]]:
    """Alles, was der Schreiber eines Dossiers zu einer Aktie bekommt: (Text, Meldungen mit Links)."""
    row = full[(full["ticker"] == ticker) & (full["market"] == market)].iloc[0]
    peers = full[(full["market"] == market) & (full["sector"] == row["sector"])]
    fin = ist_finanzwert(row)
    if fin:  # Banken und Versicherer nur untereinander vergleichen
        peers = full[(full["market"] == market) & full["book_yield"].notna()]
    name = names.get((ticker, market), ticker)
    besch = conn.execute("SELECT beschreibung FROM companies WHERE ticker=? AND market=?",
                         (ticker, market)).fetchone()
    themen = [f"{r['thema']} (Stärke {r['staerke']}): {r['begruendung']}" for r in conn.execute(
        "SELECT thema, staerke, begruendung FROM company_themes WHERE ticker=? AND market=? ORDER BY staerke DESC",
        (ticker, market))]
    tech = conn.execute("SELECT kurztext FROM technik WHERE datum=? AND ticker=? AND market=?",
                        (datum, ticker, market)).fetchone()
    news = news_mischen(news_holen(ticker, name, market, finnhub_key), bewertete_news(conn, ticker, market))
    # Fremde Texte entschärfen: ohne Steuerzeichen und Links, gekürzt (Links bleiben in "u" für die Seite)
    news = [{**n, "h": sauber(n["h"], 250), "s": sauber(n["s"], 300), "q": sauber(n["q"], 60)} for n in news]
    text = nutzer_text(name, ticker, market, row, profil, int((full["market"] == market).sum()),
                       kennzahlen_text(row, peers), besch["beschreibung"] if besch else "", themen,
                       dict(tech) if tech else None, news)
    if pruef.get((ticker, market)):
        text += "\n".join(["", *pruefungen.dossier_text(pruef[(ticker, market)])])
    if fin:
        text += ("\n\nHinweis: Bank oder Versicherer; Vergleichsgruppe sind die Banken und Versicherer des Marktes. "
                 "EBITDA, Free Cashflow, Bruttomarge und Verschuldungsgrad sind hier nicht aussagekräftig.")
    return text, news


def run(profil: str | None = None, heute: date | None = None) -> int:
    """Dossiers über die bezahlte Schnittstelle (nur KI_MODUS=api; sonst schreibt sie die Wochenaufgabe, ki.py)."""
    settings = load_settings()
    if not settings.anthropic_api_key:
        log.warning("Kein API-Weg (KI_MODUS=api und Claude-Key): Dossiers werden übersprungen")
        return 0
    heute = heute or date.today()
    daten = grundlage(profil or settings.profil)
    if daten is None:
        return 1
    datum, profil, full, names = daten
    writer = DossierWriter(settings.dossier_model, settings.dossier_effort, api_key=settings.anthropic_api_key)

    picked = auswahl(full, profil)
    geschrieben = verschoben = 0
    with db.connect() as conn:
        pruef = pruefungen.laden(conn, heute)
        gruende = {k: g for k in picked if (g := faellig_grund(conn, k[0], k[1], heute)) is not None}
        liste = reihenfolge(picked, gruende)
        for n_, (ticker, market) in enumerate(liste):
            if not TRACKER.erlaubt("dossier", settings.dossier_model):
                verschoben = len(liste) - n_
                TRACKER.verschoben["dossier"] = verschoben
                break
            text, news = unterlagen(conn, ticker, market, datum, profil, full, names, pruef, settings.finnhub_api_key)
            d = writer.write(text)
            if d is None:
                continue
            d = bereinigen(d, len(news), text)
            db.save_dossier(conn, ticker, market, datetime.now(timezone.utc).isoformat(timespec="seconds"),
                            settings.dossier_model, profil, d.model_dump_json(), json.dumps(news, ensure_ascii=False))
            conn.commit()
            geschrieben += 1
            time.sleep(1.0)  # Google News schonen
    log.info("Dossiers: %d neu geschrieben, %d wegen KI-Budget auf morgen verschoben, %d Spitzenwerte insgesamt",
             geschrieben, verschoben, len(picked))
    return 0


def ohne_alte_meldungen(inhalt: dict, news: list[dict]) -> tuple[dict, list[dict], int]:
    """Google datierte Anfang Dezember 2026 alte Analystenartikel neu; das Dossier von SFC Energy nannte deshalb „gekappte Ziele“ als
    Risiko. Punkte, die nur auf solchen Meldungen stehen, fallen weg. Rest: (Inhalt, Meldungen mit Feld „alt“, Zahl der zitierten alten)."""
    news = [{**n, "alt": True} if googlenews.neu_datiert(n.get("h", "")) else n for n in news]
    alt = {i for i, n in enumerate(news, 1) if n.get("alt")}
    if not alt:
        return inhalt, news, 0
    inhalt, zitiert = dict(inhalt), set()
    for feld in ("besonderheit", "dafuer", "dagegen"):
        punkte = inhalt.get(feld) or []
        zitiert |= {i for x in punkte for i in x.get("news_nr") or []} & alt
        inhalt[feld] = [x for x in punkte if not (x.get("news_nr") and set(x["news_nr"]) <= alt)]
    for feld in ("chance", "risiko"):
        nr = set((inhalt.get(feld) or {}).get("news_nr") or [])
        zitiert |= nr & alt
        if nr and nr <= alt:
            inhalt[feld] = None
    return inhalt, news, len(zitiert)


def laden(conn, keys: list[tuple[str, str]] | None = None, max_alter_tage: int = 21) -> dict[tuple[str, str], dict]:
    """Gespeicherte Dossiers als dict: {(ticker, markt): {"erstellt", "dossier", "news"}}."""
    grenze = (datetime.now(timezone.utc) - timedelta(days=max_alter_tage)).isoformat()
    out = {}
    for r in conn.execute("SELECT * FROM dossiers WHERE erstellt >= ?", (grenze,)):
        k = (r["ticker"], r["market"])
        if keys is None or k in keys:
            inhalt, news, alt = ohne_alte_meldungen(json.loads(r["inhalt"]), json.loads(r["news"]))
            out[k] = {"erstellt": r["erstellt"][:10], "dossier": {**inhalt, "alt": alt} if alt else inhalt, "news": news}
    return out


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
