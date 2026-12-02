# Aktien-Radar

Persönliches KI-Werkzeug zur Aktienanalyse: Nachrichten sammeln, von Claude bewerten lassen, im Browser-Dashboard ansehen.
Später kommen Fundamental-Screener, Charttechnik mit Backtest und Ranglisten-Profile dazu.

> Nur für die eigene Nutzung. Keine Anlageberatung. Die KI-Bewertungen gelten als ungeprüft, bis ihre Trefferquote gemessen ist.

## Einmalig einrichten (Windows)

1. Python 3.11 oder neuer von https://www.python.org/downloads/ installieren. Bei der Installation **„Add python.exe to PATH“** anhaken.
2. Den Projektordner herunterladen (GitHub: grüner Button „Code“ → „Download ZIP“, entpacken).
3. Doppelklick auf **`einrichten.bat`**.
4. Die Datei **`.env`** im Projektordner mit dem Editor öffnen und eintragen:
   - `ANTHROPIC_API_KEY` von https://console.anthropic.com
   - `FINNHUB_API_KEY` von https://finnhub.io (kostenlos)
5. Doppelklick auf **`universum_aktualisieren.bat`**: lädt alle Werte aus DAX, MDAX, TecDAX, SDAX, S&P 500 und Nasdaq 100 (ca. 700).
6. Doppelklick auf **`themen_zuordnen.bat`**: Claude ordnet jeder Firma Themen zu (KI, Raumfahrt, Gesundheit …). Einmalig, dauert eine Weile, kostet wenige Euro.

## Benutzen

- **`nachrichten_holen.bat`**: holt neue Meldungen zur Fokusliste `config/watchlist.csv` und lässt sie bewerten. Ab Schritt 3 füllt das Screening diese Liste automatisch mit den besten Werten.
- **`universum_aktualisieren.bat`**: etwa einmal im Monat, wenn sich Indizes ändern.
- **`themen_zuordnen.bat`**: ordnet neue Firmen zu. Alle neu: `python -m aktien_radar.themes --alle` (etwa vierteljährlich).
- **`dashboard_starten.bat`**: öffnet das Dashboard im Browser.

Fehler landen in `data/logs/collect.log`.

## Themen

Jede Firma bekommt bis zu 5 Themen mit einer Stärke von 1 bis 10. Maßgeblich ist der Umsatzanteil, nicht wie oft eine Firma ein Schlagwort benutzt. Grundlage ist das Wissen des KI-Modells, aktuelle Geschäftsänderungen kann es übersehen.

## Bewertungsschema einer Nachricht

| Feld | Skala | Bedeutung |
|---|---|---|
| Relevanz | 0–10 | Wie stark betrifft die Meldung Gewinn, Cashflow oder Risiko? |
| Richtung | positiv / negativ / neutral | Voraussichtliche Kurswirkung |
| Überraschung | 0–10 | Abweichung vom bisher Erwarteten |
| Quellenqualität | 0–10 | Pflichtmitteilung hoch, Gerücht niedrig |
| Signal | −10 bis +10 | Zusammenfassung, Gewichtung wird in Schritt 2 gegen echte Kursreaktionen geprüft |

## Für Entwickler

```
pip install -r requirements.txt
pytest
```
