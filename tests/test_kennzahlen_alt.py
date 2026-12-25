"""Halbe oder leere Yahoo-Antworten: letzte echte Kennzahlen übernehmen (rank.py). Alle Werte erfunden."""
import re
import shutil
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from aktien_radar import rank

HEUTE = date(2026, 6, 30)
LEER = {f: float("nan") for f in rank.UEBERNAHME}


def _zeile(t, **werte):
    return {"ticker": t, "market": "US", "sector": None, "industry": None, **LEER, **werte}


def _datei(ordner, alter, zeilen):
    pd.DataFrame(zeilen).to_csv(ordner / f"ranking_{(HEUTE - timedelta(days=alter)).isoformat()}.csv", index=False)


def test_halbe_antwort_wird_erkannt():
    assert rank.unvollstaendig(_zeile("A", earnings_yield=0.05))  # nur KGV-Teil angekommen
    assert not rank.unvollstaendig(_zeile("A", sector="Tech"))
    assert not rank.unvollstaendig(_zeile("A", roa=0.1))


def test_uebernahme_mit_altersgrenze(tmp_path):
    gut = {"sector": "Tech", "roa": 0.2, "gross_margin": 0.4, "earnings_yield": 0.01}
    _datei(tmp_path, 5, [_zeile("A", **gut)])
    _datei(tmp_path, rank.ALT_TAGE, [_zeile("B", **gut)])
    _datei(tmp_path, rank.ALT_TAGE + 1, [_zeile("C", **gut)])
    _datei(tmp_path, 1, [_zeile("A", sector="Unbekannt"), _zeile("D", sector="Unbekannt")])  # zweimal leer
    jetzt = pd.DataFrame([_zeile(t, earnings_yield=0.09) for t in "ABCD"] + [_zeile("E", sector="Tech", roa=0.3)])
    out = rank.kennzahlen_ergaenzen(jetzt, HEUTE, tmp_path, {("A", "US"): ("Tech", "Software")}).set_index("ticker")
    assert out.kennzahlen_vom["A"] == "2026-06-25" and out.kennzahlen_vom["B"] == (HEUTE - timedelta(days=rank.ALT_TAGE)).isoformat()
    assert out.kennzahlen_vom["C"] == out.kennzahlen_vom["D"] == "fehlt"
    assert pd.isna(out.kennzahlen_vom["E"]) and out.roa["E"] == 0.3
    # ganzer alter Satz, nicht mit dem neuen Teil vermischt
    assert (out.roa["A"], out.earnings_yield["A"], out.sector["A"], out.industry["A"]) == (0.2, 0.01, "Tech", "Software")
    assert out.earnings_yield["C"] == 0.09


def test_drei_montage_gesperrt_und_trotzdem_kennzahlen(tmp_path):
    echt = HEUTE - timedelta(days=19)  # Mittwoch vor dem ersten von drei gesperrten Montagen
    _datei(tmp_path, 19, [_zeile("A", sector="Tech", roa=0.2)])
    for alter in (14, 7):
        _datei(tmp_path, alter, [{**_zeile("A", sector="Tech"), "kennzahlen_vom": echt.isoformat()}])
    out = rank.kennzahlen_ergaenzen(pd.DataFrame([_zeile("A")]), HEUTE, tmp_path)
    assert out.kennzahlen_vom[0] == echt.isoformat() and out.roa[0] == 0.2


def test_uebernommenes_verlaengert_die_frist_nicht(tmp_path):
    _datei(tmp_path, rank.ALT_TAGE + 1, [_zeile("A", sector="Tech", roa=0.2)])
    _datei(tmp_path, 7, [{**_zeile("A", sector="Tech"), "kennzahlen_vom": "2026-06-10"}])  # so steht es im Verlauf
    out = rank.kennzahlen_ergaenzen(pd.DataFrame([_zeile("A")]), HEUTE, tmp_path)
    assert out.kennzahlen_vom[0] == "fehlt"


def test_halbe_antwort_wird_nachgefragt(monkeypatch):
    rows = [_zeile("A", earnings_yield=0.05, market_cap=1e9)]
    monkeypatch.setattr(rank.time, "sleep", lambda s: None)
    calls = []
    monkeypatch.setattr(rank.yahoo, "fetch_info", lambda s: calls.append(s) or {"marketCap": 2e9, "trailingPE": 10})
    rank.retry_missing_info(rows, {"A": {"ticker": "A", "market": "US"}})
    assert len(calls) == 2 and rows[0]["market_cap"] == 1e9  # zweimal halb: nichts ersetzt


def test_seitenskript_hat_keine_syntaxfehler(tmp_path):
    """Ein doppelter Name (const) legt die ganze Seite lahm; Node findet das ohne Browser."""
    node = shutil.which("node")
    if not node:
        pytest.skip("Node ist nicht installiert")
    seite = (Path(__file__).parents[1] / "web" / "index.html").read_text(encoding="utf-8")
    for i, skript in enumerate(re.findall(r"<script>(.*?)</script>", seite, re.S)):
        datei = tmp_path / f"{i}.js"
        datei.write_text(skript, encoding="utf-8")
        lauf = subprocess.run([node, "--check", str(datei)], capture_output=True, text=True)
        assert lauf.returncode == 0, lauf.stderr


VOLL = {"sector": "Technology", "grossMargins": 0.5, "returnOnAssets": 0.1, "returnOnEquity": 0.2, "debtToEquity": 50, "revenueGrowth": 0.1}


def test_yahoo_sperre_wird_abgewartet(monkeypatch):
    pausen, antworten = [], iter([{}, {}, {}, VOLL])
    monkeypatch.setattr(rank.time, "sleep", pausen.append)
    monkeypatch.setattr(rank.yahoo, "fetch_info", lambda s, retries=2: next(antworten))
    assert rank.yahoo_antwortet(["A", "B", "C", "D"], (60, 120)) and pausen == [60]


def test_yahoo_dauerhaft_gesperrt_fragt_nicht_alle_aktien_ab(monkeypatch):
    gefragt = []
    monkeypatch.setattr(rank.time, "sleep", lambda s: None)
    monkeypatch.setattr(rank.yahoo, "fetch_info", lambda s, retries=2: gefragt.append(s) or {})
    universum = [{"ticker": f"X{i}", "name": f"Firma {i}", "market": "US"} for i in range(200)]
    m = rank.build_metrics(universum, prices=pd.DataFrame())
    assert len(m) == 200 and len(gefragt) == 3 * (len(rank.WARTEN_BEI_SPERRE) + 1)
    assert all(rank.unvollstaendig(r) for r in m.to_dict("records"))  # danach greift kennzahlen_ergaenzen


def test_waehrung_boersenwert_und_kgv_werden_fortgeschrieben(tmp_path):
    alt = {"sector": "Tech", "roa": 0.2, "waehrung": "USD", "kurs": 100.0, "market_cap": 8e9, "kgv_erwartet": 20.0, "kgv_laufend": 24.0, "rev_90t": 0.03}
    _datei(tmp_path, 7, [_zeile("A", **alt), _zeile("B", **alt), _zeile("C", **alt)])
    neu = {"currency": None, "market_cap": None, "kgv_erwartet": None, "kgv_laufend": None, "kgv_letzte12": None}
    jetzt = pd.DataFrame([_zeile("A", kurs=110.0, **neu), _zeile("B", kurs=10.0, **neu), _zeile("C", kurs=110.0, **{**neu, "market_cap": 9e9, "currency": "EUR"})])
    out = rank.kennzahlen_ergaenzen(jetzt, HEUTE, tmp_path).set_index("ticker")
    assert out.currency["A"] == "USD" and out.market_cap["A"] == pytest.approx(8.8e9) and out.kgv_erwartet["A"] == pytest.approx(22)
    assert out.rev_90t["A"] == 0.03
    assert out.currency["B"] == "USD" and pd.isna(out.market_cap["B"]) and pd.isna(out.kgv_erwartet["B"])  # Split 10 zu 1
    assert out.market_cap["C"] == 9e9 and pd.isna(out.kgv_erwartet["C"])  # heutiger Wert gilt, andere Währung wird nicht gemischt


def test_revisionen_werden_bei_sperre_nicht_abgefragt(monkeypatch):
    monkeypatch.setattr(rank.zusatzkennzahlen, "abschluss_kennzahlen", lambda u: pd.DataFrame(u)[["ticker", "market"]])
    monkeypatch.setattr(rank.zusatzkennzahlen, "revisionen", lambda u: pytest.fail("darf nicht fragen"))
    out = rank.attach_zusatz(pd.DataFrame([_zeile("A"), _zeile("B")]), [{"ticker": "A", "market": "US"}, {"ticker": "B", "market": "US"}])
    assert out.rev_90t.isna().all() and len(out) == 2


def test_sperre_mitten_im_lauf(monkeypatch):
    gefragt = []
    monkeypatch.setattr(rank.time, "sleep", lambda s: None)
    monkeypatch.setattr(rank.yahoo, "fetch_info", lambda s, retries=2: gefragt.append(s) or (VOLL if len(gefragt) < 50 else {}))
    m = rank.build_metrics([{"ticker": f"X{i}", "name": f"Firma {i}", "market": "US"} for i in range(500)], prices=pd.DataFrame())
    assert len(m) == 500 and len(gefragt) < 50 + rank.LEER_IN_FOLGE + 3 * (len(rank.WARTEN_BEI_SPERRE) + 1) + 1
    assert sum(not rank.unvollstaendig(r) for r in m.to_dict("records")) == 48  # was da war, bleibt


def test_aelteste_kennzahlen_werden_zuerst_geholt(tmp_path, monkeypatch):
    werte = {"sector": "Tech", "roa": 0.2, "waehrung": "USD", "kurs": 100.0}
    _datei(tmp_path, 9, [_zeile("A", **werte), _zeile("B", **werte)])
    _datei(tmp_path, 2, [_zeile("A", **werte)])
    gefragt, markt = [], _zeile("A")["market"]
    monkeypatch.setattr(rank.time, "sleep", lambda s: None)
    monkeypatch.setattr(rank.yahoo, "fetch_info", lambda s, retries=2: (gefragt.append(s) if retries else None) or VOLL)
    firmen = [{"ticker": t, "name": t, "market": markt} for t in ("A", "B", "C")]
    sym = {rank.yahoo.yahoo_symbol(t, markt): u for t, u in zip("ABC", firmen)}
    assert [u["ticker"] for _, u in rank.reihenfolge(sym, HEUTE, tmp_path)] == ["C", "B", "A"]  # nie geholt, alt, frisch
    monkeypatch.setattr(rank, "fruehere_kennzahlen", lambda heute, ordner=None: {("A", markt): ("2026-01-02", {}), ("B", markt): ("2026-01-01", {})})
    m = rank.build_metrics(firmen, prices=pd.DataFrame())
    assert [s[0] for s in gefragt] == ["C", "B", "A"] and list(m.ticker) == ["A", "B", "C"]  # Ausgabe bleibt in Listenfolge


def test_schaetzungstrend_bleibt_wenn_nur_der_zusatzabruf_fehlt(tmp_path):
    werte = {"sector": "Tech", "roa": 0.2, "waehrung": "USD", "kurs": 100.0}
    _datei(tmp_path, 5, [_zeile("A", **werte, rev_90t=0.03, rev_breite=0.5), _zeile("B", **werte, rev_90t=0.03)])
    leer = {"rev_90t": None, "rev_breite": None}
    out = rank.kennzahlen_ergaenzen(pd.DataFrame([_zeile("A", **werte, **leer), _zeile("B", **werte, **{**leer, "rev_90t": -0.1}), _zeile("C", **werte, **leer)]), HEUTE, tmp_path).set_index("ticker")
    assert out.rev_90t["A"] == 0.03 and out.rev_breite["A"] == 0.5 and out.rev_vom["A"] and pd.isna(out.kennzahlen_vom["A"])
    assert out.rev_90t["B"] == -0.1 and pd.isna(out.rev_vom["B"]) and pd.isna(out.rev_90t["C"])  # neuer Wert gilt; nie erfunden


def test_flackernde_sperre_haelt_den_lauf_nicht_stundenlang_auf(monkeypatch):
    """Die Probe klappt jedes Mal, danach kommt wieder nichts: früher eine Wartezeit je 20 Aktien."""
    gefragt, pausen = [], []
    monkeypatch.setattr(rank.time, "sleep", pausen.append)
    monkeypatch.setattr(rank.yahoo, "fetch_info", lambda s, retries=2: gefragt.append(s) or (VOLL if retries == 0 else {}))
    m = rank.build_metrics([{"ticker": f"X{i}", "name": f"Firma {i}", "market": "US"} for i in range(1500)], prices=pd.DataFrame())
    assert len(m) == 1500 and len(gefragt) == rank.SPERREN_MAX * (rank.LEER_IN_FOLGE + 1)


def test_nachladen_gibt_bei_sperre_auf(monkeypatch):
    gefragt = []
    monkeypatch.setattr(rank.time, "sleep", lambda s: None)
    monkeypatch.setattr(rank.yahoo, "fetch_info", lambda s, retries=2: gefragt.append(s) or {})
    zeilen = [{"ticker": f"X{i}", "market": "US", "sector": None} for i in range(300)]
    rank.retry_missing_info(zeilen, {f"X{i}": {"ticker": f"X{i}", "market": "US"} for i in range(300)})
    assert len(gefragt) == rank.LEER_IN_FOLGE


def test_fehlende_waehrung(tmp_path):
    from aktien_radar import db, strategien_lauf
    with db.connect(tmp_path / "w.db") as conn:
        strategien_lauf._schema(conn)
        conn.execute("INSERT INTO bilanz_cache VALUES ('B.L','EU','2026-01-01','USD','USD','','','')")
        m = pd.DataFrame([{"ticker": t, "market": "EU", "currency": c} for t, c in (("A.L", None), ("B.L", float("nan")), ("C.L", "GBP"), ("D.PA", None))])
        c = list(rank.waehrung_ergaenzen(m, conn).currency)
    assert c[:3] == ["GBp", "USD", "GBP"] and pd.isna(c[3])


def test_ohne_kurse_bricht_der_lauf_ab(monkeypatch):
    pausen, uni = [], [{"ticker": f"X{i}", "market": "US", "name": "X"} for i in range(10)]
    kurse = lambda n, tag="2026-06-29": pd.DataFrame({f"X{i}": [1.0] for i in range(n)}, index=pd.to_datetime([tag]))
    monkeypatch.setattr(rank.time, "sleep", pausen.append)
    antworten = iter([pd.DataFrame(), kurse(3), kurse(10, "2026-05-01"), kurse(8)])  # leer, zu wenige, zu alt, gut
    monkeypatch.setattr(rank, "fetch_all_prices", lambda u: next(antworten))
    assert rank.kurse_mit_geduld(uni, HEUTE, (60, 120, 180)).shape[1] == 8 and pausen == [60, 120, 180]
    monkeypatch.setattr(rank, "fetch_all_prices", lambda u: pd.DataFrame())
    monkeypatch.setattr(rank, "load_universe", lambda: uni)
    monkeypatch.setattr(rank, "build_metrics", lambda *a, **k: pytest.fail("darf nicht weiterrechnen"))
    assert rank.run(HEUTE) == 1
