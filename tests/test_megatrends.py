"""megatrends.json: jeder Fakt mit Quelle und Datum, jede Firma nur einmal je Trend, Texte ohne Reste."""
import json
import re
from datetime import date
from pathlib import Path

M = json.loads((Path(__file__).resolve().parents[1] / "src/aktien_radar/megatrends.json").read_text(encoding="utf-8"))


def test_jeder_fakt_hat_quelle_und_datum():
    for t in M["trends"]:
        assert t["fakten"], t["id"]
        for f in t["fakten"] + t["gegen"]:
            assert f["url"].startswith("https://") and f["q"] and f["t"].endswith(".") and f["ok"] in (0, 1), f
            assert re.fullmatch(r"20\d\d(-\d\d(-\d\d)?)?", f["d"]) and f["d"] <= M["stand"], f


def test_firmen_sind_eindeutig_und_eingeordnet():
    assert len({t["id"] for t in M["trends"]}) == len(M["trends"])
    for t in M["trends"]:
        assert t["reife"] in ("frueh", "waechst", "etabliert") and t["kurz"] and t["warum"] and "draussen" in t
        keys = [f[0] for f in t["firmen"]]
        assert len(keys) == len(set(keys)) and all(re.fullmatch(r"(DE|EU|NEB|US|INT):\S+", k) for k in keys), t["id"]
        assert all(a in ("kern", "teil", "rand", "last") and w for _, a, w, *_ in t["firmen"]), t["id"]


def test_wochenlauf_schickt_die_datei_mit():
    assert '"megatrends.json": "src/aktien_radar/megatrends.json"' in (Path(__file__).resolve().parents[1] / "docs/tageslauf.md").read_text(encoding="utf-8")
    date.fromisoformat(M["stand"])


def test_branchen_haben_gegenargumente_und_ein_risiko_je_aktie():
    b = M["branchen"]
    date.fromisoformat(b["stand"])
    assert len({t["id"] for t in b["liste"]}) == len(b["liste"]) and not {t["id"] for t in b["liste"]} & {t["id"] for t in M["trends"]}
    for f in [b["warnung"], *b["regeln"], *(f for t in b["liste"] for f in t["fakten"] + t["gegen"])]:
        assert f["url"].startswith("https://") and f["q"] and f["t"].endswith(".") and re.fullmatch(r"(19|20)\d\d(-\d\d(-\d\d)?)?", f["d"]), f
    for t in b["liste"]:
        assert t["lage"] in ("stark", "gemischt", "wette") and len(t["gegen"]) >= 2, t["id"]
        keys = [f[0] for f in t["firmen"]]
        assert len(keys) == len(set(keys)) and len(keys) >= 20, t["id"]  # alle Firmen der Branche, nicht nur die ausgesuchten
        for f in (f for f in t["firmen"] if f[1] == "fokus"):
            assert f[2] and f[3] and f[4]["url"].startswith("https://"), f


def test_jede_trendfirma_steht_in_einem_trend():
    import csv
    pfad = Path(__file__).resolve().parents[1] / "src/aktien_radar/trendfirmen.csv"
    with open(pfad, newline="", encoding="utf-8") as f:
        neu = {f'{r["market"]}:{r["ticker"]}' for r in csv.DictReader(f)}
    assert neu <= {f[0] for t in M["trends"] for f in t["firmen"]}
