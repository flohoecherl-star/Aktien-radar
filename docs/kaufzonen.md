# Kaufzonen täglich prüfen (Anleitung für die Prüfaufgabe)

Nur lesen: nichts committen, nichts am privaten Speicher ändern, keine Werte ins Repo schreiben.

1. `git fetch --depth=1 origin daten && git checkout FETCH_HEAD -- data/web/ranking.json`
2. Aus dem privaten Speicher der Seite nur das Dokument `_favoriten` lesen und seine Daten unverändert nach
   `/tmp/privat/favoriten.json` schreiben. Gibt es das Dokument nicht: fertig, keine Nachricht.
3. `PYTHONPATH=src python -m aktien_radar.kaufzonen /tmp/privat/favoriten.json` (bei fehlenden Paketen vorher
   `pip install -r requirements.txt`).
4. Steht etwas unter `neu`: eine Push-Nachricht senden (Werkzeug PushNotification), je Aktie
   „<Name> ist in deiner Kaufzone: Schlusskurs <Kurs> €“. Sonst keine Push-Nachricht.
5. Scheitert Schritt 3 (kein Kurs, Sperre): einmal eine kurze Push-Nachricht „Kaufzonen heute nicht geprüft“.
   Eine Sperre nicht umgehen.

Als letzte Nachricht kurz: wie viele geprüft, welche neu, welche ohne Kurs.
