"""Kongress-Trades: Aktienkäufe und -verkäufe von Mitgliedern des US-Repräsentantenhauses (aus dem Skill „trader-pelosi“).
Aufruf: python -m aktien_radar.kongress

Abgeordnete müssen Käufe und Verkäufe nach dem STOCK Act melden (Periodic Transaction Report, PTR), spätestens
45 Tage nach dem Handel. Die Meldungen sind öffentlich: Index unter
https://disclosures-clerk.house.gov/public_disc/financial-pdfs/<JAHR>FD.zip, jede Meldung als PDF unter
https://disclosures-clerk.house.gov/public_disc/ptr-pdfs/<JAHR>/<DocID>.pdf. Das PDF wird mit `pdftotext -layout`
(poppler) gelesen; die Leseregeln (parse_ptr_text und Hilfsfunktionen) sind unverändert aus ptr.py übernommen.
Eingescannte Papiermeldungen haben keinen Text und werden nur gezählt. Senat: nicht abgedeckt (Zugang nur über eine
Nutzungsvereinbarung im Browser).

Einordnung (bitte im Briefing so wiedergeben): Seit dem STOCK Act fanden Belmont, Sacerdote, Sehgal und Van Hoek
(Journal of Public Economics 2022, Handel 2012–2020) keinen Mehrertrag der Kongress-Depots. Dazu kommt die Meldefrist
von bis zu 45 Tagen. Das ist eine Info, kein Kaufsignal, und ändert keinen Rang.

Ablauf je Lauf: neue Meldungen der letzten FENSTER_TAGE Tage lesen (höchstens MAX_DOKUMENTE, neueste zuerst),
Zeilen speichern, dann für die US-Spitzenwerte die Trades der letzten TRADE_TAGE Tage zusammenfassen.
"""

from __future__ import annotations

import datetime as _dt
import io
import logging
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, timedelta
from pathlib import Path

import requests

from . import db
from .collect import setup_logging

log = logging.getLogger("aktien_radar")
INDEX_URL = "https://disclosures-clerk.house.gov/public_disc/financial-pdfs/%dFD.zip"
PTR_URL = "https://disclosures-clerk.house.gov/public_disc/ptr-pdfs/%d/%s.pdf"
UA = "aktien-radar (privates Analysewerkzeug)"
FENSTER_TAGE = 60      # so weit zurück werden neue Meldungen gelesen
MAX_DOKUMENTE = 150    # je Lauf; der Rest folgt in der nächsten Woche
TRADE_TAGE = 90        # Trades je Spitzenwert, nach Handelstag
PAUSE = 0.3

TXN_TYPES = {"P": "Kauf", "S": "Verkauf", "S (partial)": "Teilverkauf", "E": "Tausch"}
OWNERS = {"SP": "Ehepartner", "JT": "gemeinsam", "DC": "Kind", "": "selbst"}
LATE_DAYS = 45
HINWEIS_KURZ = {"kongress_kauf": "Kongress-Kauf", "kongress_verkauf": "Kongress-Verkauf"}


class PtrError(Exception):
    pass


# ---------------------------------------------------------------- aus ptr.py übernommen

def iso(mdy):
    """'8/21/2026' or '08/21/2026' -> '2026-08-21' (two-digit years -> 20xx)."""
    m = re.match(r"^\s*(\d{1,2})/(\d{1,2})/(\d{2,4})\s*$", mdy or "")
    if not m:
        return None
    month, day, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if year < 100:
        year += 2000
    try:
        return _dt.date(year, month, day).isoformat()
    except ValueError:
        return None



def read_index_bytes(data):
    """Index XML bytes from the ZIP (or the XML itself)."""
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".xml")]
            if not names:
                raise PtrError("no XML inside the ZIP (files: %s)" % ", ".join(z.namelist()))
            return z.read(names[0])
    return data




TXN = re.compile(
    r"^\s*(?:(?P<owner>SP|JT|DC)\s+)?(?P<asset>.*?)\s+(?P<type>S \(partial\)|P|S|E)\s+"
    r"(?P<date>\d{2}/\d{2}/\d{4})\s+(?P<notified>\d{2}/\d{2}/\d{4})\s+(?P<amount>\S.*?)\s*$")
LABELS = [
    ("status", re.compile(r"^\s*F(?:ILING)?\s+S(?:TATUS)?\s*:\s*(.*)$", re.I)),
    ("description", re.compile(r"^\s*D(?:ESCRIPTION)?\s*:\s*(.*)$", re.I)),
    ("account", re.compile(r"^\s*S(?:UBHOLDING)?\s+O(?:F)?\s*:\s*(.*)$", re.I)),
    ("location", re.compile(r"^\s*L(?:OCATION)?\s*:\s*(.*)$", re.I)),
]
# Column headers repeat at the top of every page, sometimes in the middle of a
# row that continues on the next page: skip them without ending the row.
PAGE_HEADER = re.compile(r"^\s*(ID\s+Owner\s+Asset|Type\s+Date\b|Type$|Date$|Gains >$|\$200\?$)",
                         re.I)
END = re.compile(r"^\s*(\* For the complete|I CERTIFY|Digitally Signed|Filing ID #)", re.I)
AMOUNT = re.compile(r"\$([\d,]+)")
OPTION = re.compile(r"([\d,]+)\s+(call|put)\s+options?\b.*?strike price of \$([\d,.]+)"
                    r".*?expiration date of (\d{1,2}/\d{1,2}/\d{2,4})", re.I | re.S)
SHARES = re.compile(r"(?:purchased|sold|bought)\s+([\d,]+)\s+shares", re.I)


def _amount(text):
    nums = [int(x.replace(",", "")) for x in AMOUNT.findall(text or "")]
    low = nums[0] if nums else None
    high = nums[1] if len(nums) > 1 else None
    return low, high


def _finish(row, filed):
    asset = " ".join(row.pop("_asset").split())
    tick = re.findall(r"\(([A-Z][A-Z0-9.\-/]{0,9})\)", asset)
    code = re.findall(r"\[([A-Z]{2})\]", asset)
    row["ticker"] = tick[-1] if tick else None
    row["asset_type"] = code[-1] if code else None
    name = re.sub(r"\s*\[[A-Z]{2}\]", "", asset)
    if tick:
        name = re.sub(r"\s*\(%s\)" % re.escape(tick[-1]), "", name)
    row["asset"] = name.strip(" -")
    row["amount"] = " ".join(row["amount"].split())
    row["amount_low"], row["amount_high"] = _amount(row["amount"])
    row["description"] = " ".join(row.get("description", "").split()) or None
    opt = OPTION.search(row["description"] or "")
    if opt:
        row["option"] = {"contracts": int(opt.group(1).replace(",", "")),
                         "kind": opt.group(2).lower(),
                         "strike": float(opt.group(3).replace(",", "")),
                         "expires": iso(opt.group(4)),
                         "exercised": bool(re.match(r"\s*exercised\b", row["description"], re.I))}
    sh = SHARES.search(row["description"] or "")
    if sh:
        row["shares"] = int(sh.group(1).replace(",", ""))
    if filed and row["date"]:
        days = (_dt.date.fromisoformat(filed) - _dt.date.fromisoformat(row["date"])).days
        row["days_to_disclose"] = days
        row["late"] = days > LATE_DAYS
    return row


def parse_ptr_text(text, filed=None):
    """Rows from `pdftotext -layout` output of a House PTR.

    Returns {"name", "status", "district", "doc_id", "filed", "rows": [...]}.
    Each row: owner, owner_name, asset, ticker, asset_type, type, type_name,
    date, notified, amount, amount_low, amount_high, status, description,
    account, option {contracts, kind, strike, expires}, shares,
    days_to_disclose, late."""
    head = {"name": None, "status": None, "district": None, "doc_id": None, "filed": filed}
    rows, cur, mode = [], None, None
    amount_open = False
    for raw in text.splitlines():
        line = raw.rstrip()
        s = line.strip()
        m = re.match(r"^Name:\s+(.*)$", s)
        if m and not head["name"]:
            head["name"] = m.group(1).strip()
            continue
        m = re.match(r"^Status:\s+(.*)$", s)
        if m and not head["status"]:
            head["status"] = m.group(1).strip()
            continue
        m = re.match(r"^State/District:\s*(\S+)", s)
        if m:
            head["district"] = m.group(1)
            continue
        m = re.search(r"Filing ID #(\d+)", s)
        if m:
            head["doc_id"] = m.group(1)
            continue
        m = re.match(r"^Digitally Signed:.*?,\s*(\d{2}/\d{2}/\d{4})", s)
        if m:
            head["filed"] = head["filed"] or iso(m.group(1))
            continue
        t = TXN.match(line)
        if t and iso(t.group("date")):
            if cur:
                rows.append(cur)
            owner = t.group("owner") or ""
            cur = {"owner": owner, "owner_name": OWNERS.get(owner, owner),
                   "_asset": t.group("asset"), "type": t.group("type"),
                   "type_name": TXN_TYPES.get(t.group("type"), t.group("type")),
                   "date": iso(t.group("date")), "notified": iso(t.group("notified")),
                   "amount": t.group("amount"), "status": None, "account": None}
            amount_open = cur["amount"].endswith("-")
            mode = "asset"
            continue
        if cur is None:
            continue
        if not s:
            if mode in ("description", "asset"):
                mode = "labels" if mode == "description" or "[" in cur["_asset"] else mode
            continue
        if PAGE_HEADER.match(s):
            continue
        if END.match(s):
            mode = "labels"
            continue
        label = next(((k, rx.match(line)) for k, rx in LABELS if rx.match(line)), None)
        if label:
            key, lm = label
            value = lm.group(1).strip()
            if key == "description":
                cur["description"] = value
                mode = "description"
            elif key in ("status", "account"):
                cur[key] = value
                mode = "labels"
            else:
                mode = "labels"
            continue
        if mode == "asset":
            parts = re.split(r"\s{2,}", s)
            if amount_open and re.fullmatch(r"\$[\d,]+", parts[-1]):
                cur["amount"] += " " + parts.pop()
                amount_open = False
            if parts and parts[0]:
                cur["_asset"] += " " + " ".join(parts)
        elif mode == "description":
            cur["description"] = cur.get("description", "") + " " + s
    if cur:
        rows.append(cur)
    head["rows"] = [_finish(r, head["filed"]) for r in rows]
    return head



def pdf_to_text(pdf_path):
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "-layout", pdf_path, "-"], capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.decode("utf-8", "replace") if out.returncode == 0 else None


# ---------------------------------------------------------------- Index, Abruf, Speichern

def ptr_liste(xml_bytes: bytes) -> list[dict]:
    """Alle PTR-Meldungen (FilingType P) aus <JAHR>FD.xml, neueste zuerst."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise PtrError("Index ist kein gültiges XML: %s" % exc)
    out = []
    for m in root.iter("Member"):
        f = {c.tag: (c.text or "").strip() for c in m}
        if f.get("FilingType") != "P" or not f.get("DocID"):
            continue
        name = " ".join(x for x in (f.get("First"), f.get("Last"), f.get("Suffix")) if x)
        out.append({"doc_id": f["DocID"], "name": name, "wahlkreis": f.get("StateDst", ""),
                    "jahr": int(f.get("Year") or 0), "gemeldet": iso(f.get("FilingDate", ""))})
    return sorted(out, key=lambda r: (r["gemeldet"] or "", r["doc_id"]), reverse=True)


def _get(url: str, session=None) -> bytes:
    http = session or requests
    resp = http.get(url, headers={"User-Agent": UA}, timeout=60)
    resp.raise_for_status()
    return resp.content


def neue_meldungen(conn, heute: date, session=None) -> list[dict]:
    """PTRs der letzten FENSTER_TAGE Tage, die noch nicht gelesen sind (im Januar auch aus dem Vorjahres-Index)."""
    grenze = (heute - timedelta(days=FENSTER_TAGE)).isoformat()
    jahre = sorted({heute.year, (heute - timedelta(days=FENSTER_TAGE)).year}, reverse=True)
    alle = []
    for jahr in jahre:
        try:
            daten = _get(INDEX_URL % jahr, session)
        except requests.HTTPError as e:
            # Anfang Januar gibt es die Datei des neuen Jahres noch nicht: dann mit dem Vorjahr weitermachen
            if jahr == heute.year and len(jahre) > 1 and e.response is not None and e.response.status_code == 404:
                log.info("Kongress-Trades: Index %d noch nicht veröffentlicht", jahr)
                continue
            raise
        alle += ptr_liste(read_index_bytes(daten))
    gelesen = {r["doc_id"] for r in conn.execute("SELECT doc_id FROM kongress_dokumente")}
    neu = [r for r in alle if (r["gemeldet"] or "") >= grenze and r["doc_id"] not in gelesen]
    return sorted(neu, key=lambda r: (r["gemeldet"] or "", r["doc_id"]), reverse=True)


def speichern(conn, meldung: dict, status: str, zeilen: list[dict], heute: date) -> None:
    conn.execute("INSERT OR REPLACE INTO kongress_dokumente(doc_id, gemeldet, abgeordneter, wahlkreis, status, zeilen, gelesen)"
                 " VALUES (?,?,?,?,?,?,?)", (meldung["doc_id"], meldung["gemeldet"], meldung["name"],
                                              meldung["wahlkreis"], status, len(zeilen), heute.isoformat()))
    conn.execute("DELETE FROM kongress_trades WHERE doc_id=?", (meldung["doc_id"],))
    conn.executemany(
        """INSERT INTO kongress_trades(doc_id, nr, abgeordneter, wahlkreis, besitzer, ticker, wertpapier, art, datum,
           gemeldet, betrag_von, betrag_bis, tage_bis_meldung) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        [(meldung["doc_id"], i, meldung["name"], meldung["wahlkreis"], z.get("owner_name"), z.get("ticker"),
          z.get("asset"), z.get("type"), z.get("date"), meldung["gemeldet"], z.get("amount_low"), z.get("amount_high"),
          z.get("days_to_disclose")) for i, z in enumerate(zeilen)])


def lesen(meldung: dict, session=None, to_text=pdf_to_text) -> tuple[str, list[dict]]:
    """Eine Meldung herunterladen und lesen -> (Status, Zeilen)."""
    pdf = _get(PTR_URL % (meldung["jahr"], meldung["doc_id"]), session)
    with tempfile.TemporaryDirectory() as tmp:
        pfad = Path(tmp) / f"{meldung['doc_id']}.pdf"
        pfad.write_bytes(pdf)
        text = to_text(str(pfad))
    if not text or not text.strip():
        return "kein_text", []  # eingescannte Papiermeldung
    return "ok", parse_ptr_text(text, meldung["gemeldet"])["rows"]


# ---------------------------------------------------------------- Auswertung je Aktie

def _norm(t: str | None) -> str:
    return (t or "").upper().replace("-", ".").replace("/", ".")


def zusammenfassen(trades: list[dict], tage: int = TRADE_TAGE) -> dict:
    """Trades einer Aktie (Zeilen aus kongress_trades) -> Käufe, Verkäufe, Personen."""
    kaeufe = [t for t in trades if t["art"] == "P"]
    verk = [t for t in trades if t["art"] in ("S", "S (partial)")]
    h = (["kongress_kauf"] if kaeufe else []) + (["kongress_verkauf"] if verk else [])
    kurz: list[dict] = []
    for t in sorted(trades, key=lambda t: t["datum"] or "", reverse=True):
        z = {"name": t["abgeordneter"], "art": TXN_TYPES.get(t["art"], t["art"]), "datum": t["datum"],
             "gemeldet": t["gemeldet"], "von": t["betrag_von"], "bis": t["betrag_bis"], "besitzer": t["besitzer"]}
        gleich = next((k for k in kurz if all(k[f] == z[f] for f in z)), None)
        if gleich:  # derselbe Trade in mehreren Konten: einmal nennen, mit Anzahl
            gleich["n"] += 1
        else:
            kurz.append({**z, "n": 1})
    return {"status": "ok", "tage": tage, "kaeufe": len(kaeufe), "verkaeufe": len(verk), "trades": kurz[:8],
            "hinweise": h}


def je_aktie(conn, tickers: list[str], heute: date, tage: int = TRADE_TAGE) -> dict[str, dict]:
    grenze = (heute - timedelta(days=tage)).isoformat()
    rows = [dict(r) for r in conn.execute("SELECT * FROM kongress_trades WHERE datum >= ? AND ticker IS NOT NULL", (grenze,))]
    out = {}
    for t in tickers:
        treffer = [r for r in rows if _norm(r["ticker"]) == _norm(t)]
        if treffer:
            out[t] = zusammenfassen(treffer, tage)
    return out


def _betrag(v, b) -> str:
    def k(x):
        return f"{x / 1e6:.0f} Mio." if x >= 1e6 else f"{x / 1e3:.0f} Tsd."
    if v and b:
        return f"{k(v)}–{k(b)} $"
    return f"ab {k(v)} $" if v else "Betrag unbekannt"


def kurztext(a: dict) -> str:
    teile = [f"{t['name']} {t['art']}{' ' + str(t.get('n')) + '×' if t.get('n', 1) > 1 else ''} "
             f"{'.'.join(reversed((t['datum'] or '').split('-')))} ({_betrag(t['von'], t['bis'])}"
             + (f", {t['besitzer']}" if t['besitzer'] and t['besitzer'] != 'selbst' else "") + ")" for t in a["trades"][:4]]
    kauf = f"{a['kaeufe']} Kauf" if a["kaeufe"] == 1 else f"{a['kaeufe']} Käufe"
    verk = f"{a['verkaeufe']} Verkauf" if a["verkaeufe"] == 1 else f"{a['verkaeufe']} Verkäufe"
    return (f"Kongress-Trades in {a['tage']} Tagen: {kauf}, {verk}. "
            + "; ".join(teile) + ". Gemeldet mit bis zu 45 Tagen Verzug; Studien finden keinen Mehrertrag.")


def stand(conn, heute: date) -> dict:
    """Wie viele Meldungen der letzten FENSTER_TAGE Tage gelesen bzw. nicht lesbar waren."""
    grenze = (heute - timedelta(days=FENSTER_TAGE)).isoformat()
    r = {s: n for s, n in conn.execute(
        "SELECT status, COUNT(*) FROM kongress_dokumente WHERE gemeldet >= ? GROUP BY status", (grenze,))}
    return {"ok": r.get("ok", 0), "kein_text": r.get("kein_text", 0), "fehler": r.get("fehler", 0), "tage": FENSTER_TAGE}


def run(heute: date | None = None, session=None, to_text=pdf_to_text, max_dokumente: int = MAX_DOKUMENTE,
        pause: float = PAUSE) -> int:
    heute = heute or date.today()
    if to_text is pdf_to_text and not shutil.which("pdftotext"):
        log.error("Kongress-Trades: pdftotext (poppler-utils) fehlt, übersprungen")
        return 0
    with db.connect() as conn:
        try:
            neu = neue_meldungen(conn, heute, session)
        except Exception as e:
            log.error("Kongress-Trades: Index nicht abrufbar: %s", e)
            return 0
        rest = max(0, len(neu) - max_dokumente)
        gelesen = leer = fehler = zeilen = 0
        for m in neu[:max_dokumente]:
            try:
                status, rows = lesen(m, session, to_text)
            except Exception as e:  # Abruf gescheitert: nicht als gelesen merken, nächste Woche erneut
                log.warning("Kongress-Meldung %s nicht lesbar: %s", m["doc_id"], e)
                fehler += 1
                continue
            speichern(conn, m, status, rows, heute)
            conn.commit()
            gelesen += status == "ok"
            leer += status == "kein_text"
            zeilen += len(rows)
            time.sleep(pause)
    log.info("Kongress-Trades: %d Meldungen gelesen (%d Zeilen), %d eingescannt ohne Text, %d gescheitert, %d auf nächste Woche",
             gelesen, zeilen, leer, fehler, rest)
    return 0


if __name__ == "__main__":
    setup_logging()
    sys.exit(run())
