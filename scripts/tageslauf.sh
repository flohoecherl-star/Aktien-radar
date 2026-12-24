#!/usr/bin/env bash
# Startet den Tageslauf losgelöst von der Sitzung und wartet in Stücken auf sein Ende. Der Lauf braucht ein bis zwei Stunden, bei
# einer Yahoo-Sperre länger; ein einzelner Befehl der Sitzung würde vorher beendet (Vordergrund 10, Hintergrund 30 Minuten).
#   bash scripts/tageslauf.sh start    einmal
#   bash scripts/tageslauf.sh warten   so oft wiederholen, bis nicht mehr „LÄUFT NOCH“ kommt (je höchstens 9 Minuten)
set -uo pipefail
cd "$(dirname "$0")/.."
ORT="${TAGESLAUF_ORT:-/tmp/tageslauf}"
BEFEHL="${TAGESLAUF_BEFEHL:-python -m aktien_radar.daily}"
WARTEN="${TAGESLAUF_WARTEN:-540}"
laeuft() { [ -f "$ORT/pid" ] && [ ! -f "$ORT/ende" ] && kill -0 "$(cat "$ORT/pid")" 2>/dev/null; }

case "${1:-}" in
start)
    if laeuft; then echo "LÄUFT NOCH: seit $(cat "$ORT/start"), nicht noch einmal starten. Weiter mit: bash scripts/tageslauf.sh warten"; exit 0; fi
    rm -rf "$ORT" && mkdir -p "$ORT"
    date '+%F %H:%M' > "$ORT/start"
    PYTHONPATH=src setsid nohup bash -c "($BEFEHL) > '$ORT/ausgabe.txt' 2>&1; echo \$? > '$ORT/ende'" > /dev/null 2>&1 &
    echo $! > "$ORT/pid"
    echo "Gestartet. Weiter mit: bash scripts/tageslauf.sh warten"
    ;;
warten)
    [ -f "$ORT/pid" ] || { echo "NICHT GESTARTET: zuerst bash scripts/tageslauf.sh start"; exit 1; }
    bis=$((SECONDS + WARTEN))
    while laeuft && [ $SECONDS -lt $bis ]; do sleep 2; done
    if laeuft; then
        echo "LÄUFT NOCH: seit $(cat "$ORT/start"). Letzter Schritt:"
        grep -v -E 'yfinance|fast leere|Failed download' "$ORT/ausgabe.txt" | grep -E ' (INFO|WARNING) ' | tail -1
        exit 0
    fi
    sleep 1
    if [ ! -f "$ORT/ende" ]; then echo "ABGEBROCHEN: Der Lauf ist weg, ohne zu Ende zu kommen (Neustart der Umgebung?). Einmal neu starten."; exit 1; fi
    code=$(cat "$ORT/ende")
    echo "FERTIG mit Code $code (0 = gut). Ende der Ausgabe, die letzte Zeile ist der Pfad der Briefing-Datei:"
    tail -3 "$ORT/ausgabe.txt"
    exit "$code"
    ;;
*) echo "Aufruf: bash scripts/tageslauf.sh start | warten"; exit 2 ;;
esac
