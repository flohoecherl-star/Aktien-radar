# Tageslauf in der Cloud (Anleitung für die geplante Aufgabe)

Jede Cloud-Sitzung startet leer. Damit Datenbank, Themen und Tagesprotokoll erhalten bleiben,
liegen sie auf dem Branch `daten` (nur Daten, kein Code).

0. Pakete installieren (immer, auch wenn sie da zu sein scheinen; jede Cloud-Sitzung startet leer):
   ```
   pip install -q -r requirements.txt
   ```
1. Daten vom Vortag holen (beim allerersten Lauf gibt es den Branch noch nicht, dann überspringen):
   ```
   git fetch --depth=1 origin daten && git checkout origin/daten -- data/ config/universe.csv || true
   ```
2. Tageslauf ausführen:
   ```
   PYTHONPATH=src python -m aktien_radar.daily
   ```
   Die letzte Zeile der Ausgabe ist der Pfad der Briefing-Datei unter `data/briefings/`.
   Fehler stehen in `data/logs/collect.log`.
3. Daten sichern: Inhalt von `data/` (ohne `logs/`) und `config/universe.csv` als neuen Commit auf `daten` pushen:
   ```
   git stash -u && git checkout -B daten origin/daten 2>/dev/null || git checkout --orphan daten
   git stash pop; git add -f data/aktien_radar.db data/history data/briefings config/universe.csv
   git commit -m "Tageslauf $(date +%F)" && git push origin daten
   ```
4. Briefing schreiben: Aus der Briefing-Datei eine kurze, nüchterne Zusammenfassung auf Deutsch formulieren
   (Top-Werte je Markt, Neueinsteiger, auffällige Themen, Warnhinweise, Datenlücken) und am Ende eine Zeile „KI-Kosten dieses Laufs: ca. X €“ aus dem Abschnitt „KI-Kosten (Schätzung)“; liegt der Lauf über dem Tagesbudget, das deutlich sagen. Regeln:
   keine Kaufempfehlungen, keine erfundenen Zahlen, nur was in der Datei steht. Einstiegszonen nur als
   Risikomarken (z. B. Abstand zur 200-Tage-Linie), nie als Prognose.
