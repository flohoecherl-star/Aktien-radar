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
    _datei(tmp_path, 14, [_zeile("B", **gut)])
    _datei(tmp_path, 15, [_zeile("C", **gut)])
    _datei(tmp_path, 1, [_zeile("A", sector="Unbekannt"), _zeile("D", sector="Unbekannt")])  # zweimal leer
    jetzt = pd.DataFrame([_zeile(t, earnings_yield=0.09) for t in "ABCD"] + [_zeile("E", sector="Tech", roa=0.3)])
    out = rank.kennzahlen_ergaenzen(jetzt, HEUTE, tmp_path, {("A", "US"): ("Tech", "Software")}).set_index("ticker")
    assert out.kennzahlen_vom["A"] == "2026-06-25" and out.kennzahlen_vom["B"] == "2026-06-16"
    assert out.kennzahlen_vom["C"] == out.kennzahlen_vom["D"] == "fehlt"
    assert pd.isna(out.kennzahlen_vom["E"]) and out.roa["E"] == 0.3
    # ganzer alter Satz, nicht mit dem neuen Teil vermischt
    assert (out.roa["A"], out.earnings_yield["A"], out.sector["A"], out.industry["A"]) == (0.2, 0.01, "Tech", "Software")
    assert out.earnings_yield["C"] == 0.09


def test_uebernommenes_verlaengert_die_frist_nicht(tmp_path):
    _datei(tmp_path, 20, [_zeile("A", sector="Tech", roa=0.2)])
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
