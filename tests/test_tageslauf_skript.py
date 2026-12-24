"""scripts/tageslauf.sh: losgelöst starten, in Stücken warten, Ende und Abbruch richtig melden (mit einem Ersatzbefehl)."""
import os
import signal
import subprocess
import time
from pathlib import Path

SKRIPT = Path(__file__).resolve().parents[1] / "scripts" / "tageslauf.sh"


def ruf(was, ort, befehl="true", warten="1"):
    umgebung = {**os.environ, "TAGESLAUF_ORT": str(ort), "TAGESLAUF_BEFEHL": befehl, "TAGESLAUF_WARTEN": warten}
    r = subprocess.run(["bash", str(SKRIPT), was], capture_output=True, text=True, env=umgebung, timeout=30)
    return r.returncode, r.stdout


def test_start_warten_ende(tmp_path):
    ort = tmp_path / "lauf"
    assert ruf("warten", ort)[1].startswith("NICHT GESTARTET")
    befehl = "echo '2026-01-01 INFO x: Schritt 1'; sleep 5; echo data/briefings/b.md; exit 3"
    assert ruf("start", ort, befehl)[1].startswith("Gestartet")
    code, text = ruf("warten", ort)
    assert code == 0 and "LÄUFT NOCH" in text and "Schritt 1" in text
    assert "nicht noch einmal" in ruf("start", ort, befehl)[1]  # kein zweiter Lauf daneben
    code, text = ruf("warten", ort, warten="20")
    assert code == 3 and "FERTIG mit Code 3" in text and text.strip().endswith("data/briefings/b.md")


def test_abbruch_wird_erkannt(tmp_path):
    ort = tmp_path / "lauf"
    ruf("start", ort, "sleep 30")
    time.sleep(0.5)
    os.killpg(os.getpgid(int((ort / "pid").read_text())), signal.SIGKILL)
    code, text = ruf("warten", ort, warten="5")
    assert code == 1 and text.startswith("ABGEBROCHEN")
