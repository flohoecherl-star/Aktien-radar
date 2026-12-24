"""Schreibt rueckschau_kurz.json: alle Ergebnisse der Rückschauen ohne die 14.000 Einzelwerte, die nur der Regel-Check braucht.

So lädt die Seite am Handy 4 statt 267 KB. Nach jeder neuen Rückschau aufrufen (ein Test prüft, ob beide Dateien zusammenpassen):
python scripts/rueckschau_kurz.py
"""

import json
from pathlib import Path

ORT = Path(__file__).resolve().parents[1] / "src/aktien_radar"


def kurz(ganz: dict) -> dict:
    return {k: v for k, v in ganz.items() if k != "zeilen"}


if __name__ == "__main__":
    ganz = json.loads((ORT / "rueckschau.json").read_text(encoding="utf-8"))
    (ORT / "rueckschau_kurz.json").write_text(json.dumps(kurz(ganz), separators=(",", ":")), encoding="utf-8")
