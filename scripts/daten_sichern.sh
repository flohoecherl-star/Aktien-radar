#!/usr/bin/env bash
# Sichert die Tagesdaten als neuen Commit auf dem Branch `daten`, ohne Stash und ohne Merge.
# Die Dateien dieses Laufs sind immer der neueste Stand, deshalb werden sie einfach über den
# Stand von origin/daten gelegt. Ist jemand anderes schneller gepusht, wiederholt das Skript.
# Aufruf aus dem Repo-Ordner: bash scripts/daten_sichern.sh
set -euo pipefail

BRANCH=daten
FILES=(data/aktien_radar.db data/history data/briefings data/web data/isin_stand.csv data/logs/collect.log config/universe.csv config/universum_stand.txt config/ticker_lookup.csv)
REPO=$(pwd)
TMP=$(mktemp -d)
trap 'git -C "$REPO" worktree remove --force "$TMP" >/dev/null 2>&1 || true; rm -rf "$TMP"' EXIT

for attempt in 1 2 3; do
    git -C "$REPO" worktree remove --force "$TMP" >/dev/null 2>&1 || true
    rm -rf "$TMP" && mkdir -p "$TMP"
    if git -C "$REPO" fetch -q origin "$BRANCH" 2>/dev/null; then
        git -C "$REPO" worktree add -q --detach "$TMP" FETCH_HEAD
    else  # allererster Lauf: Branch ohne Vorgeschichte anlegen
        git -C "$REPO" worktree add -q --detach "$TMP" HEAD
        (cd "$TMP" && git checkout -q --orphan "$BRANCH" && git rm -rfq --ignore-unmatch .)
    fi
    for f in "${FILES[@]}"; do
        if [ -e "$REPO/$f" ]; then
            mkdir -p "$TMP/$(dirname "$f")"
            rm -rf "${TMP:?}/$f"
            cp -r "$REPO/$f" "$TMP/$f"
            rm -rf "$TMP/data/web/kurse" "$TMP/data/web/zahlen"  # jede Woche neu, nur für die Seite
            git -C "$TMP" add -f "$f"
        fi
    done
    if git -C "$TMP" diff --cached --quiet; then
        echo "Keine neuen Daten zu sichern"
        exit 0
    fi
    git -C "$TMP" -c user.name="Aktien-Radar" -c user.email="aktien-radar@users.noreply.github.com" \
        commit -qm "Tageslauf $(date +%F)"
    if git -C "$TMP" push -q origin "HEAD:refs/heads/$BRANCH"; then
        echo "Daten auf $BRANCH gesichert (Versuch $attempt)"
        exit 0
    fi
    echo "Push abgelehnt, neuer Versuch ..." >&2
    sleep $((attempt * 5))
done
echo "FEHLER: Daten konnten nicht auf $BRANCH gesichert werden" >&2
exit 1
