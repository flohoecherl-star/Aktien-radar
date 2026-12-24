"""Die Kurzfassung der Rückschauen muss zur großen Datei passen, sonst zeigt die Seite je nach Ansicht verschiedene Zahlen."""
import json
from pathlib import Path

ORT = Path(__file__).resolve().parents[1] / "src/aktien_radar"


def test_kurzfassung_passt_zur_grossen_datei():
    ganz, kurz = (json.loads((ORT / n).read_text(encoding="utf-8")) for n in ("rueckschau.json", "rueckschau_kurz.json"))
    assert ganz.pop("zeilen") and kurz == ganz, "scripts/rueckschau_kurz.py aufrufen"
    assert (ORT / "rueckschau_kurz.json").stat().st_size < 40_000
