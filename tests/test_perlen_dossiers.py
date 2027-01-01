"""Recherchierte Fakten zu Perlen: Format, Quelle und Datum je Satz."""

import json
import re
from datetime import date

import pytest

from aktien_radar.web import FAKTEN, ZWEITE_AKTIE

DATEN = json.loads(FAKTEN.read_text(encoding="utf-8"))
TEILE = {"risiken", "ausblick", "wachstum", "abhaengigkeit", "konkurrenz"}


def test_zweite_aktien_zeigen_auf_vorhandene_fakten():
    assert DATEN and all(k in DATEN and z not in DATEN for z, k in ZWEITE_AKTIE.items())


@pytest.mark.parametrize("k", DATEN)
def test_jeder_satz_hat_quelle_und_datum(k):
    d = DATEN[k]
    assert d["k"] == k and re.fullmatch(r"(DE|EU|US|INT|NEB):\S+", k)
    assert set(d) - {"k", "stand"} <= TEILE
    assert d["risiken"], "ohne Risiko bliebe das Gegenargument leer"
    stand = date.fromisoformat(d["stand"])
    for f in (f for t in TEILE for f in d.get(t, [])):
        assert re.fullmatch(r"https://\S+", f["url"]) and f["q"]
        assert date.fromisoformat(f["d"] if len(f["d"]) == 10 else f["d"] + "-01") <= stand
        assert f["t"].endswith(".") and len(f["t"]) <= 260
        # Geprüft heißt: am Originalbericht bei der US-Börsenaufsicht
        assert f.get("ok", 0) == int(f["url"].startswith("https://www.sec.gov/"))
        assert not re.search(r"\b(kaufen Sie|jetzt kaufen|verkaufen Sie|Kaufempfehlung)\b", f["t"], re.I)
