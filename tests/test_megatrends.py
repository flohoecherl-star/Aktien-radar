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
        assert t["reife"] in ("frueh", "waechst", "etabliert") and t["kurz"] and t["warum"] and t["draussen"]
        keys = [f[0] for f in t["firmen"]]
        assert len(keys) == len(set(keys)) and all(re.fullmatch(r"(DE|EU|NEB|US|INT):\S+", k) for k in keys), t["id"]
        assert all(a in ("kern", "teil", "rand", "last") and w for _, a, w in t["firmen"]), t["id"]


def test_wochenlauf_schickt_die_datei_mit():
    assert '"megatrends.json": "src/aktien_radar/megatrends.json"' in (Path(__file__).resolve().parents[1] / "docs/tageslauf.md").read_text(encoding="utf-8")
    date.fromisoformat(M["stand"])
