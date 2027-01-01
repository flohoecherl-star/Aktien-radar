# Aktien-Radar

Persönliches Werkzeug zur Aktienanalyse: Ein Wochenlauf prüft rund 1.600 Aktien, eine private Seite zeigt die Top 10 nach eigenen Kriterien,
das eigene Depot und was Rückschauen über Kaufen, Halten und Verkaufen sagen. Käufe, Kriterien und Regeln liegen nur im privaten Speicher der Seite.

> Nur für die eigene Nutzung. Keine Anlageberatung. Die KI-Bewertungen gelten als ungeprüft, bis ihre Trefferquote gemessen ist.

## Einmalig einrichten (Windows)

1. Python 3.11 oder neuer von https://www.python.org/downloads/ installieren. Bei der Installation **„Add python.exe to PATH“** anhaken.
2. Den Projektordner herunterladen (GitHub: grüner Button „Code“ → „Download ZIP“, entpacken).
3. Doppelklick auf **`einrichten.bat`**.
4. Die Datei **`.env`** im Projektordner mit dem Editor öffnen und eintragen:
   - `AKTIENRADAR_CLAUDE_KEY` (Claude-Key) von https://console.anthropic.com, nur für die kostenpflichtige Variante (dann auch `KI_MODUS=api`; siehe „KI-Texte ohne Zusatzkosten“)
   - `FINNHUB_API_KEY` von https://finnhub.io (kostenlos)
5. Doppelklick auf **`universum_aktualisieren.bat`**: lädt alle Werte aus DAX, MDAX, SDAX, STOXX Europe 600 (ohne deutsche Werte), S&P 500, Nasdaq 100, S&P/TSX 60, S&P/ASX 50 und Hang Seng, dazu als eigener Markt „Europa Nebenwerte“ (FTSE 250, SMI Mid, AMX, FTSE Italia Mid Cap), zusammen ca. 1.580.
6. Doppelklick auf **`themen_zuordnen.bat`**: Claude ordnet jeder Firma Themen zu (KI, Raumfahrt, Gesundheit …). Nur mit `KI_MODUS=api` (kostet wenige Euro); sonst erledigt das die Wochenaufgabe nach und nach.

## Benutzen

- **`nachrichten_holen.bat`**: holt neue Meldungen zur Fokusliste `config/watchlist.csv` (bewertet sie nur bei `KI_MODUS=api`). Ab Schritt 3 füllt das Screening diese Liste automatisch mit den besten Werten.
- **`universum_aktualisieren.bat`**: etwa einmal im Monat, wenn sich Indizes ändern.
- **`themen_zuordnen.bat`**: ordnet neue Firmen zu. Alle neu: `python -m aktien_radar.themes --alle` (etwa vierteljährlich).
- **`dashboard_starten.bat`**: öffnet das Dashboard im Browser.

Fehler landen in `data/logs/collect.log`.

## Wochenlauf und Briefing

`python -m aktien_radar.daily` erledigt alles in einem Lauf: Universum auffrischen, Themen ergänzen, Faktor-Ranking für alle Aktien, News für die besten 30, Briefing-Datei unter `data/briefings/`. In der Cloud läuft das jeden Montag als geplante Aufgabe (`docs/tageslauf.md`, gestartet mit `scripts/tageslauf.sh`). Werktags abends holt eine zweite Aufgabe nur Kurse und Meldungen für Depot und Favoriten (`docs/tagespruefung.md`).

Es gibt drei Anlageprofile. Im Dashboard schaltest du frei um, das Morgenbriefing nutzt `RADAR_PROFIL` in der `.env` (Standard `ausgewogen`) und zeigt die beiden anderen als Kurzliste:

| Profil | Gewichte | Schwankung |
|---|---|---|
| Defensiv | Bewertung, Qualität, Momentum, niedriges Risiko je 25 % | wird belohnt |
| Ausgewogen | Bewertung, Qualität, Momentum je ⅓ | nur Bremse: volatilste 15 % je Markt stehen hinten |
| Offensiv | Momentum 40 %, Wachstum 30 %, Qualität 30 % | zugelassen, nicht belohnt: volatilste 5 % und Verlustfirmen mit hoher Schwankung stehen hinten |

| Säule | Kennzahlen | Vergleich |
|---|---|---|
| Bewertung | EBITDA/Unternehmenswert, Free-Cashflow-Rendite, Gewinnrendite (Banken/Versicherer: Gewinn- und Buchwertrendite) | im Sektor |
| Qualität | Bruttomarge, Kapitalrendite (ROA), niedrige Verschuldung (Banken/Versicherer: ROA, Eigenkapitalrendite) | im Sektor |
| Momentum | 12-Monats-Rendite ohne letzten Monat | ganzer Markt |
| Risiko | niedrige Schwankung | ganzer Markt |
| Wachstum | Umsatz-, Gewinn- und erwartetes Gewinnwachstum (nur Offensiv) | ganzer Markt |

Deutschland, Europa (STOXX Europe 600 ohne deutsche Werte), USA und Welt (Kanada, Australien, Hongkong zusammen, einzeln wären die Vergleichsgruppen zu klein) werden getrennt gerankt. Yahoo mischt bei ausländischen Werten Währungen (London in Pence, Abschlüsse oft in Dollar); das Werkzeug rechnet EBITDA, Cashflow und Schulden in die Handelswährung um. Jede Säule wird nach dem Mitteln neu in Perzentile umgerechnet, damit alle Säulen gleich stark wirken. In keinem Profil kommt ein Wert mit schwachem Trend (Momentum unter 30) nach oben. Verluste und negatives Eigenkapital zählen als schlechte Werte, echte Datenlücken neutral. Mehr Risiko heißt bei Einzelaktien nicht automatisch mehr Rendite: Die schwankungsreichsten Aktien schneiden historisch im Schnitt schlechter ab. Begründung: `reports/Robuste Faktoren und Datenquellen.md` im Projektordner.

News fließen nicht in den Score ein, sie erscheinen nur als Warnhinweis. Jedes Tagesranking wird gespeichert, damit sich später messen lässt, ob die oberen Ränge besser abschneiden (`scripts/profilvergleich.py`). Datenquelle ist vorerst Yahoo Finance (inoffiziell), später EODHD.

## Die Ranglisten-Seite

Bereiche **Top 10**, **Vergleich**, **Treffer**, **Depot** (Käufe, Prüfregeln, Kriterien) und **Mehr** (Methode, Marktüberblick, Rangliste, Strategien, Sektoren, Test-Depot, Messlabor). Der Marktüberblick zeigt Kennzahlen zum Markt, die fünf Spitzenwerte, eine Punktwolke aller Aktien, eine Sektor-Wärmekarte, den Klumpen in den Top 20 und die Kurve des Test-Depots. In der Rangliste wählst du Markt und Profil; die Spalten lassen sich zwischen „Überblick“ (Stärken) und „Kursverlauf“ umschalten. Ein Klick auf eine Aktie öffnet die Einzelheiten mit den Reitern Überblick, Chart, Zahlen und (wenn ein KI-Dossier vorliegt) Pro & Contra. Eine Klumpenwarnung erscheint, wenn mindestens 4 der ersten 10 aus demselben Sektor stammen.

## Prüfen statt glauben (seit 21.12.2026)

- **Datenprüfung:** Unmögliche Yahoo-Werte (z. B. Bruttomarge 0 bei Banken) werden zur Datenlücke und je Aktie angezeigt. Grenzen in `datencheck.py`.
- **Messlabor:** Vergleicht jede gespeicherte Wochenrangliste nach 1, 3, 6 und 12 Monaten mit den späteren Kursen (Rang-IC). Erste Zahlen Anfang Januar 2027, belastbar frühestens nach 12 getrennten Zeiträumen.
- **Vergleichs-Score „Neu“:** zusätzlich Bruttogewinn je Bilanzsumme, Aktienausgabe und Änderungen der Gewinnschätzungen. Umschaltbar, entscheidet weder Depot noch Briefing.
- **Test-Depot:** zwei Nebenlinien ab der ersten Wochenliste nach dem 21.12.2026: „Handelsbremse“ (Verkauf erst hinter Rang 30) und „Breit“ (25 Werte). Regeln in `docs/depot_festlegung.md`.
- **Meine Aktien:** echte Käufe mit Grund und eigener Verkaufsregel, Vergleich mit dem Welt-ETF. Die Daten liegen im privaten Speicher der Seite, nicht in diesem Repository.
- **Insiderkäufe:** USA über Finnhub (Routinekäufe aussortiert), übriges Europa und Welt über Yahoo, soweit vorhanden (keine Daten für Frankreich, Niederlande, Schweiz u. a.), Deutschland aus der Datenbank der BaFin.

## Sektor-Performance

Die Ranglisten-Seite hat einen Reiter **Sektoren** (Sektor-Performance): ein Linienchart mit Startwert 100 (1 Monat, 3 Monate, 1 Jahr), Sektoren zum Ein- und Ausblenden und eine sortierbare Tabelle mit der Veränderung am letzten Tag, über 1 Monat, 3 Monate und 1 Jahr. „Aktien“ springt in die Rangliste, gefiltert auf den Sektor. Im Steckbrief jeder Aktie steht, wie ihr Sektor in den letzten 3 Monaten lief.

| Einstellung | Bedeutung |
|---|---|
| Gleichgewichtet (Standard) | Jede Aktie zählt gleich: Entwicklung der durchschnittlichen Aktie des Sektors |
| Nach Börsenwert | Große Firmen zählen mehr, wie bei einem Sektor-ETF. Gewicht = Börsenwert am Startdatum (heute zurückgerechnet, kein Blick in die Zukunft). Die Spalte „Größter Wert“ zeigt Klumpen (im Test Dezember 2026: SAP rund 70 % von Technologie Deutschland, Deutsche Telekom rund 80 % von Kommunikation). Fehlen für mehr als 20 % der Firmen eines Sektors die Börsenwerte, gibt es die Variante dort nicht. |
| In Euro | Jede Kursreihe mit dem Tageskurs in Euro umgerechnet, so wie ein Anleger in Euro es erlebt. Nur so sind Märkte vergleichbar. |
| Ohne Währungseffekt | Entwicklung in der Heimatwährung (z. B. US-Aktien in Dollar) |

Gerechnet wird aus dem eigenen Universum mit der Yahoo-Branche, nicht aus Sektor-ETFs: So passen die Sektoren genau zur Rangliste, es gibt sie für jeden Markt (für den deutschen Markt gibt es keine Sektor-ETFs) und es braucht keinen zusätzlichen Kursabruf. Kurse sind dividendenbereinigt, es zählen nur abgeschlossene Handelstage. Sektoren mit weniger als 5 Aktien in einem Markt werden nicht gezeigt (in Deutschland Energie, Defensiver Konsum und Versorger). Grenze: Es zählen die heutigen Indexmitglieder.

Sektortrends fließen **nicht** in den Score ein. Das Momentum wird marktweit gerankt und enthält das Branchen-Momentum schon ([Moskowitz & Grinblatt 1999](https://ideas.repec.org/a/bla/jfinan/v54y1999i4p1249-1290.html)); ein eigener Sektor-Faktor würde es doppelt zählen, und Branchen-Momentum über kurze Zeiträume ist umstritten (Grundy & Martin 2001). Die Werte werden aber jeden Tag in der Tabelle `sektor_performance` gespeichert, damit sich später prüfen lässt, ob sie etwas vorhersagen.

## Top-5-Depot (Paper-Depot ab 8.12.2026)

Reiter **Test-Depot** der Ranglisten-Seite: Was wäre, wenn man ab dem 8. Dezember 2026 jeweils die Top 5 gekauft hätte? Ein virtuelles Depot mit 10.000 € je Markt und Profil (12 Depots), gerechnet nur mit Kursen, ohne KI-Kosten (`python -m aktien_radar.depot`, im Tageslauf automatisch). Die Regeln sind vorab festgelegt in [docs/depot_festlegung.md](docs/depot_festlegung.md) (Version 2 vom 9.12.2026).

| Regel | Umsetzung |
|---|---|
| Auswahl | die ersten 5 der Briefing-Liste des Profils (höchstens 2 je Sektor, Offensiv 3, ohne Werte mit vielen Datenlücken) |
| Umstellung | höchstens einmal je Woche, am ersten Ranglisten-Tag der Woche (normal der Montagslauf); weitere Läufe derselben Woche ändern nichts |
| Haltepuffer | ein Wert bleibt, solange er auf Rang 1 bis 15 steht; frei werdendes Geld geht zu gleichen Teilen an die besten noch nicht gehaltenen Top-5-Werte; kein Nachgewichten |
| Zeitpunkt | Schlusskurs des Lauftags; der Lauf kennt nur Kurse bis zum Vortag, der Kauf erscheint deshalb erst beim nächsten Lauf |
| Kosten | je Order 1 € (Welt 15 € Auslandsorder) plus Spread (DE 0,10 %, EU 0,15 %, US 0,15 %, Welt 0,25 %); dazu Empfindlichkeit bei 2 € je Order |
| Währung | alles in Euro, Kurse mit Dividenden |
| Hauptvergleich | der eigene Markt gleichgewichtet (alle Radar-Aktien des Markts zu gleichen Teilen, wöchentlich neu gewichtet, ohne Kosten) |
| Weitere Vergleiche | Welt-ETF Vanguard FTSE All-World (VWCE) für alle Märkte; Index (DAX, STOXX 600, S&P 500, je ⅓ EWC/EWA/EWH) nur zur Einordnung |
| Schattenlinien | ohne Haltepuffer (Tausch bei jedem Wochenwechsel); Kasse-Regel mit Band (raus unter −3 % zur 200-Tage-Linie des gleichgewichteten Markts, rein über +3 %, Kasse verzinst wie XEON); nach Steuer (26,375 %, Aktien-Verlusttopf, ohne Pauschbetrag; Welt-ETF mit 30 % Teilfreistellung) |
| Statistik | Hauptkennzahl = Schnitt des Vorsprungs der 12 Depots; t-Wert erst ab 52 Wochen auf Wochenrenditen, mit Hürde für 12 parallele Depots; davor nur Zufallsbereich und „Jahre nötig“ |

Festgeschrieben werden nur die Eingaben je Woche (Tabelle `depot_signale`: Top 5, Liste bis Rang 15, Marktregime; danach unveränderlich); die Kurven werden bei jedem Lauf aus ihnen und frischen Kursen neu gerechnet. Jeder Lauf landet zusätzlich in `depot_stand`. Ein Rückblick vor dem 8.12.2026 fehlt mit Absicht: die damaligen Kennzahlen sind nicht gespeichert, ein Rückrechnen mit heutigen Kennzahlen wäre ein Blick in die Zukunft.

## Themen

Jede Firma bekommt bis zu 5 Themen mit einer Stärke von 1 bis 10. Maßgeblich ist der Umsatzanteil, nicht wie oft eine Firma ein Schlagwort benutzt. Grundlage ist das Wissen des KI-Modells, aktuelle Geschäftsänderungen kann es übersehen.

## KI-Texte ohne Zusatzkosten

Standard: Die geplante Wochenaufgabe (Claude im Abo) schreibt die KI-Texte selbst, ohne Claude-API und ohne API-Schlüssel. Der Lauf legt dafür Aufträge unter `data/ki/` ab (Dossiers, Sichtung der Schlagzeilen, Themen neuer Firmen), die Aufgabe beantwortet sie, und `python -m aktien_radar.ki uebernehmen` prüft und speichert die Antworten ([Anleitung](docs/tageslauf.md), Schritt 2b). Das zählt zum Kontingent des Abos; Obergrenzen je Lauf: `KI_DOSSIERS` (10), `KI_MELDUNGEN` (300), `KI_THEMEN` (40). Ein Dossier gilt 14 Tage.

Die Rangliste hängt von nichts davon ab: Sie wird rein rechnerisch erstellt.

Wer doch die bezahlte Schnittstelle nutzen will, setzt `KI_MODUS=api` und `AKTIENRADAR_CLAUDE_KEY`. Dann gilt ein hartes Budget je Lauf (`KI_BUDGET_EUR`, Standard 1 €); was nicht mehr passt, holt der nächste Lauf nach.

## Quartalszahlen („Nach Zahlen“)

Die Yahoo-Webseite `finance.yahoo.com` ist in der Cloud gesperrt. Termin, Schätzung und Ist-Gewinn kommen deshalb aus: Finnhub-Zahlenkalender (US-Werte, genauer Meldetag), Yahoo-Datenschnittstelle (alle Märkte: Meldetermin aus den Kursdaten, Zahlen aus der Gewinnhistorie je Quartal; Treffer nur, wenn ein Termin bis 4 Tage vor der Kurslücke liegt) und als Rückfall die Yahoo-Webseite, wo sie erreichbar ist. Halbjahresmelder ohne Quartalsschätzungen (z. B. Nestlé) fallen heraus.

## Bewertungsschema einer Nachricht

| Feld | Skala | Bedeutung |
|---|---|---|
| Relevanz | 0–10 | Wie stark betrifft die Meldung Gewinn, Cashflow oder Risiko? |
| Richtung | positiv / negativ / neutral | Voraussichtliche Kurswirkung |
| Überraschung | 0–10 | Abweichung vom bisher Erwarteten |
| Quellenqualität | 0–10 | Pflichtmitteilung hoch, Gerücht niedrig |
| Signal | −10 bis +10 | Zusammenfassung, Gewichtung wird in Schritt 2 gegen echte Kursreaktionen geprüft |

## Strategie-Screens aus Driftwerk

Zusätzlich zum Faktor-Score laufen im Wochenlauf feste Strategie-Regeln aus dem Projekt Driftwerk über das ganze Universum (`python -m aktien_radar.strategien_lauf`, im Tageslauf automatisch). Sie ändern **keinen Rang**, sondern erscheinen als eigene Listen im Briefing, im Reiter „Strategien“ der Seite (aus `data/web/strategien.json`, das ETF-Labor aus `labor.json`) und als Markierung `sg` je Aktie in `ranking.json`. Jeder Tag wird in der Tabelle `strategie_treffer` gespeichert, damit sich später messen lässt, was die Listen taugten.

| Strategie | Regel in Kurzform | Belegstärke |
|---|---|---|
| Momentum-Rotation | monatlich die stärksten 10 % nach 12-1-Monats-Rendite, nur über der 200-Tage-Linie, Kasse wenn der Markt darunter liegt | gut belegt |
| Trend-Dauerläufer | gleichmäßiger 5-Jahres-Trend (Regressionsgerade, Rücksetzer), Score ab 75 | teilweise belegt |
| Darvas-Box | Ausbruch aus einer Wochen-Box am 52-Wochen-Hoch, nachgezogener Stop | schwach belegt |
| Nach Zahlen | Gewinn je Aktie ≥ 10 % über Schätzung, Kurslücke ≥ 2 %, Lücke hält; Stop, Ziel 1:3, bis Tag 7 | schwach belegt |
| Qualität nach Homm/Hessel | Burggraben, Wachstum, Bilanz, Abschlag zum fairen Wert aus den Jahresabschlüssen, Score ab 70 | teilweise belegt |
| Insider-Kauf-Cluster (USA) | ≥ 2 Insider kaufen in 30 Tagen für ≥ 100.000 $, Routine-Käufer ausgenommen (Finnhub) | belegt (USA) |

Dazu eine **Prüfschicht** für die Spitzenwerte der Profile (Piotroski F-Score ≤ 2 und Altman-Z unter 1,8 als Warnzeichen) und das **ETF-Labor** mit fünf Allokations-Strategien (Trendfolge nach Faber, Dual Momentum, Sektor-Momentum, Risikoparität, Monatswechsel), geprüft mit echten ETF-Kursen seit 2003 gegen S&P 500 und 60/40, mit Mehrfachtest-Hürde t > 3. Die Jahresabschlüsse werden schrittweise geladen (400 Firmen je Lauf, Märkte im Wechsel, `STRATEGIE_BILANZEN_JE_LAUF`), die Qualitäts-Liste erscheint je Markt ab 70 % Abdeckung.

Nicht übernommen: der 5-Minuten-Einstieg des Earnings-Modells (der Morgenlauf sieht nur Tageskerzen), Small-Cap-Score und Zehnbagger-Analyse (das Universum hat keine Small Caps), SEC-Wächter und Lazy Prices (brauchen direkten SEC-Zugang), Tagebuch, Steuer- und Risikorechner (Depot-Werkzeuge, keine Strategien).

## Quelle und Gegenprobe je Kriterium

- Unter „Kriterien“ steht bei jeder Zahl, woher sie kommt und von wann sie ist.
- `gegenprobe.py` rechnet bei US-Firmen Marge, Umsatzwachstum, drei Jahre Gewinn und freies Geld ein zweites Mal aus den Jahresberichten an die SEC (Feld `sp`). Am 1.1.2027 ging das bei 506 von 556 US-Aktien, bei 471 stimmte alles überein. Die meisten Abweichungen entstehen, weil Yahoo nach dem Verkauf von Firmenteilen die Vorjahre umrechnet.
- Für 107 Aktien außerhalb der USA gibt es seit dem 31.12.2026 dieselbe Gegenprobe (`sec_ausland.py`): SAP, ASML, Novo Nordisk, Shell und andere müssen auch bei der SEC berichten. Verglichen werden konnten 90, bei 79 stimmte alles überein. Banken bleiben außen vor.
- `sec_ausland.csv` ordnet Aktie und SEC-Nummer zu. Gleiche Namen reichen dafür nicht: Aufgenommen ist nur, wer in mindestens zwei Jahren denselben Umsatz auswies wie Yahoo. Der Umsatzposten ist so gewählt, dass er zu Yahoo passt. Die Probe zeigt also abweichende Jahre, nicht eine andere Umsatzdefinition.
- Aus denselben Berichten kommen ältere Jahre für „Zahlen“ auf der Aktienseite (bis zu zehn statt vier). Freies Geld älterer Jahre erscheint nur, wenn SEC und Yahoo es im gemeinsamen Jahr gleich abgrenzen, höchstens 10 % Abstand. Vorher gab es etwa bei GM einen Sprung, der keiner war.
- Yahoo liefert nur vier bis fünf Jahresabschlüsse und lässt das älteste oft weg. Ältere Jahre bleiben deshalb gespeichert (`fundamente.mit_frueheren_jahren`), sonst hätten 51 Aktien beim Erneuern ein Jahr verloren.
- Auch „Umsatz im letzten Quartal“ wird seit dem 1.1.2027 verglichen, mit dem 10-Q (`gegenprobe.quartal`): 456 US-Firmen, bei 434 stimmt es. Ab 105 Tagen nach dem Quartalsende kommt bei einer Abweichung keine Aussage, weil Yahoo dann schon das nächste Quartal nennen kann. Ohne SEC-Zahl vergleicht die Seite Yahoos Wachstum mit Yahoos eigener Quartalstabelle; die beiden widersprechen sich bei rund jeder achten Aktie.
- Gezählt wird der Gewinn der Aktionäre, ohne den Anteil von Mitbesitzern (`secdaten.gewinn_eigner`). Bis zum 1.1.2027 zählte er bei Firmen wie Freeport oder Simon Property mit und erzeugte falsche Warnungen.
- US-Aktien außerhalb der S&P-Listen holt `zahlen.sec_nachholen` über das Kürzel nach. Bekommt eine Firma nach einem Umbau eine neue SEC-Nummer (Exxon, Sysco 2026), gehört die alte in `VORGAENGER`, sonst fehlen die früheren Jahre.
- Die Gegenprobe ändert weder Kriterien noch Note. Für die übrigen Firmen gibt es keine freie zweite Quelle, das steht dort so.
- `scripts/top10.js` liest die Top 10 direkt aus der Seite. Das Montagsbriefing benutzt sie, damit es dieselben Aktien nennt.

## Wie echt ist der Gewinn?

- `gewinnqualitaet.py` rechnet aus den Jahresabschlüssen sechs Prüfungen, für alle Länder (Feld `echt`): Geld aus 100 € Gewinn über drei Jahre, Aktien als Gehalt gemessen am freien Geld, Tage bis Kunden zahlen, Tage im Lager, Aufpreise für gekaufte Firmen, Zinsdeckung.
- Die Grenzen stehen in `egPunkte` in `web/index.html`. Sie sind gesetzt, nicht erforscht, und ändern weder Note noch Rang. Bei Banken und Versicherern fehlt die Karte, dort haben die Zahlen eine andere Bedeutung.
- Beim ersten Lauf nach dem 31.12.2026 holt `fundamente.py` alle Jahresabschlüsse einmal neu, weil die Felder dafür fehlen (gemessen: rund 6 Minuten für 1.647 Aktien).
- `scripts/studie_gewinnqualitaet.py` prüft dieselben Grenzen an früheren Jahren (Feld `echt` in `rueckschau.json`). Ergebnis vom 31.12.2026 mit 2.311 US-Firmen: Mit zwei oder mehr Auffälligkeiten halbierten sich 7,3 statt 2,6 von 100 Kursen in einem Jahr, die mittlere Rendite war nicht belegbar schlechter. Ein hoher Aufpreis für Zukäufe war kein schlechtes Zeichen. Die Grenzen wurden danach nicht verändert.

## Kriterien-Check

Der Rang vergleicht Aktien nur miteinander. Der Kriterien-Check prüft dagegen feste Mindestwerte, die der Nutzer selbst gewählt hat (Wachstum, Marge, Schulden, KGV, Größe, Trend, Gewinnschätzungen, Markt). `eignung.py` rechnet dafür neutrale Messwerte je Aktie (Feld `kz` in `ranking.json`), die Seite vergleicht sie mit den Schwellen: Spalte und Filter in der Rangliste, Reiter „Kriterien“ je Aktie, Trefferliste im Überblick und eine Kontrolle beim Eintragen eines Kaufs. Fehlende Werte gelten als „nicht prüfbar“, nie als erfüllt. Der Rang ändert sich dadurch nicht.

Die Schwellen sind persönlich und stehen **nicht** in diesem öffentlichen Repo, sondern im privaten Speicher der Seite (Dokument `_kriterien`). Ohne dieses Dokument bleibt der Check ausgeblendet. Alle Werte lassen sich auf der Seite unter „Depot“ ändern; ein leeres Feld schaltet das Kriterium aus.

## Top 10, Vergleich und Kursverläufe

Die Seite rechnet die Auswahl selbst, weil die Schwellen privat sind. **Note** (0 bis 100) = Mittel aus Qualität, Sicherheit (wenige Risikomerkmale) und Aktienzahl (wenig neue Aktien). Sortiert wird zuerst nach den Perlen-Zeichen, dann nach der Note. Die **Top 10** besteht aus Aktien, die alle Pflicht-Kriterien erfüllen und keinen Hinweis haben, mit der eigenen Obergrenze je Sektor. Banken, Versicherer und Doppellistungen fehlen. Die Note sagt keinen Gewinn voraus. Die Reihenfolge ist mit runden Grenzen rückgerechnet (Feld `perlen.sortiert` in `rueckschau.json`): Bei zehn Aktien lag der Vorsprung im Bereich des Zufalls, bei zwanzig war er etwas deutlicher. Die Obergrenze je Sektor und Werte außerhalb der USA stecken nicht in der Rechnung.

`fundamente.py` holt dafür je Aktie Jahresabschlüsse (alle 90 Tage) für Gewinn in jedem Jahr, freien Cashflow, Kapitalrendite (EBIT × 0,75 durch eingesetztes Kapital ohne Bargeld), Piotroski-F-Score und Gewinnspitze (operative Marge gegen die Vorjahre). Außerdem schreibt der Lauf 10 Jahre Wochenkurse und 1 Jahr Tageskurse nach `data/web/kurse/` (48 Dateien, für alle Aktien, nicht im Branch `daten`). Die Seite lädt eine Datei erst, wenn sie gebraucht wird.

Die Kursdateien enthalten auch den gleitenden **VWAP** über 252 Handelstage (Summe aus typischem Tageskurs × Handelsmenge durch Summe der Menge). Er ist nur eine Info-Linie im 1-Jahres-Diagramm: kein Kriterium, keine Note. Fehlt an mehr als 10 % der Tage die Handelsmenge, gibt es keinen Wert. Bei europäischen Aktien zählt Yahoo meist nur eine Börse.

Neu sind auch zwei Warnungen für alle Aktien: „Billig nur durch Einmalgewinn?“ (erwartetes KGV mindestens doppelt so hoch wie das auf den letzten Gewinn) und der Abstand unter der 200-Tage-Linie.

## ISIN und Links zum Broker

`config/isin.csv` hält je Aktie die ISIN. Die Seite zeigt sie nur, wenn sie sicher ist: Prüfziffer stimmt, das amtliche EU-Register (ESMA FIRDS) führt sie aktuell an einer deutschen Börse unter passendem Firmennamen, und Wikidata (mit passender Börse) oder die Yahoo-Suche ordnet sie demselben Kürzel zu. Führt das Register unter dem Namen mehrere Aktien (andere Firma, Vorzugsaktie, Gattung), muss Yahoo bestätigen; dieselbe ISIN bei zwei Aktien wird gesperrt. Veraltete ISINs (z. B. nach einem Split) stehen nicht mehr im Register. Der Wochenlauf prüft sichere Einträge alle 4 Wochen nach und sucht höchstens 40 neue oder unsichere je Lauf; Änderungen stehen in `data/isin_stand.csv` (Branch `daten`). Fehlende ISINs deutscher Aktien ergänzt er aus den Meldungen der BaFin, wenn das Register sie als gehandelt führt und die Gattung passt (Stamm- oder Vorzugsaktie, keine Sonderlinie). Netzwerk-Freigaben: `registers.esma.europa.eu`, `query.wikidata.org`.

Für US-Aktien gibt es seit dem 31.12.2026 einen zweiten Weg (`isin_us.py`): Die SEC veröffentlicht jedes Quartal die Nummern aller großen US-Aktien (Liste 13(f)), „US“ davor und eine Prüfziffer dahinter ergeben die ISIN. Probe an 362 schon gesicherten: 315 gleich, 46 ohne Vorschlag, eine falsch (Shopify, Kanada). Auch hier entscheidet das EU-Register: Nur was dort unter demselben Firmennamen steht, gilt als sicher, die falsche fiel damit weg. So kamen 148 US-Aktien dazu, darunter Apple. Immobilienfirmen (REITs) führt das Register als eigene Gattung (`CB`), die vorher nicht abgefragt wurde.

## Favoriten

Bei jeder Aktie merkt „♡ Merken“ sie vor; unter Top 10 gibt es dafür den Reiter „Favoriten“ mit Note, Warnungen und der Kursänderung seit dem Merken. Gespeichert im privaten Speicher der Seite (Dokument `_favoriten`), nicht im Repository.

Es gibt zwei Arten: „Kauf geplant“ (oben, nach Abstand zur Kaufzone sortiert) und „Interessant“ (nur beobachten). Umschalten geht in der Liste und auf der Aktienseite (Feld `p`: 1 oder 0). Ohne eigene Wahl zählt ein Favorit mit Kaufzone als geplant. Nur geplante Käufe meldet „Heute“ beim Erreichen der Zone.

Zu jedem Favoriten lässt sich eine Kaufzone in Euro eintragen. Eine Aufgabe holt werktags abends die Schlusskurse und wichtige Meldungen zu Favoriten und Depot (`docs/tagespruefung.md`, `aktien_radar.tagesstand`) und legt sie privat im Dokument `_tag` ab. Noten, Top 10 und alle anderen Kurse bleiben wöchentlich. Mit dem Schlusskurs davor (`v`) zeigt „Heute“ für Depot und Favoriten auch die Änderung zum Vortag.

## Heute, Messung, Kaufmenge

- **Heute** (Startseite): erreichte Kaufzonen, ausgelöste Regeln im Depot, neue Warnungen und Quartalszahlen der nächsten 14 Tage.
- **Taugt deine Top 10?** Beim Öffnen hält die Seite je Datenstand die eigene Top 10 mit Kursen privat fest (`_verlauf-<Datum>`) und vergleicht die Kette mit dem Welt-ETF. Wochen, in denen die Seite nicht geöffnet wird, fehlen als eigener Stand. Aktien, die aus dem Radar fallen, zählen nicht mit.
- **Aktienseite:** Kurs zuerst, Kaufzone als grünes Band (mit dem Finger ziehbar), Kaufkurs als Linie, beides zum heutigen Wechselkurs.
- **Wie viel kaufen?** aus der privat gespeicherten Summe und den eigenen Regeln.

## Aktienseite: Überblick, Zahlen, Fakten, Kriterien

- **Zahlen** zeigt je Aktie bis zu 10 Geschäftsjahre (Umsatz, Gewinn, freies Geld, Marge, Aktienzahl), die letzten Quartalsumsätze und die Bewertung im Vergleich zur eigenen Vergangenheit. `zahlen.py` schreibt das im Wochenlauf nach `data/web/zahlen/` (48 kleine Dateien), ohne neuen Abruf außer Wechselkursen: 4 bis 5 Jahre aus Yahoo, bei US-Firmen ältere Jahre aus den SEC-Berichten des Tenbagger-Schritts, aber nur, wenn Umsatz und Gewinn im gemeinsamen Jahr übereinstimmen.
- Das KGV im Verlauf ist Kurs durch Gewinn des letzten damals veröffentlichten Geschäftsjahres. Passt Kurs × Aktienzahl nicht zum Börsenwert (mehrere Aktiengattungen), gibt es keinen Verlauf.
- „Was im Kurs schon steckt“ rechnet aus, wie stark der Gewinn 10 Jahre lang wachsen müsste, und vergleicht das mit der Häufigkeit aus der eigenen Rückschau. Rendite und KGV am Ende sind einstellbare Annahmen.

## Megatrends

- Unter „Mehr“, „Megatrends“: 18 Trends mit Fakten, Gegenargumenten und den Aktien des Radars. Die Pflicht-Kriterien kommen aus dem privaten Speicher und werden nur im Browser geprüft.
- `src/aktien_radar/megatrends.json` enthält nur Gepflegtes: Fakten mit Quelle und Datum (`ok: 0` = nicht am Original gelesen, die Seite sagt es dazu) und die Einordnung der Firmen (`kern`, `teil`, `rand`, `last`). Wachstum, KGV und Kurs rechnet die Seite jede Woche neu aus `ranking.json`.
- „Interessante Branchen“ steht in derselben Datei (Feld `branchen`): sieben Branchen aus einem Vergleich aller Branchen im Radar und einer Recherche, je Branche alle Firmen und darunter einige ausgesuchte (`fokus`) mit Grund, Hauptrisiko und Quelle. Die Seite warnt nach vier Monaten.
- `trendfirmen.csv` nennt Firmen, die hauptsächlich von einem Trend leben und in keinem Index stehen. Der Lauf nimmt sie wie alle anderen auf (`universe.mit_trendfirmen`).
- Nach fünf Monaten ohne Pflege warnt die Seite, dass die Fakten zu den Trends alt sind. Beim Erneuern jede Zahl an der Quelle nachlesen und `stand` setzen.
- `scripts/studie_themen.py` rechnet nach, was 77 Themen-ETFs nach dem Start brachten (Feld `themen` in `rueckschau.json`). Danach `rueckschau_kurz.py` starten.

## Übernahmen

- Der Wochenlauf erkennt am Kurs, wenn ein fester Kaufpreis wahrscheinlich ist: kaum Bewegung seit 20 Handelstagen, meist nach einem Sprung (`meine.fester_preis`, Feld `fp`). Am 24.12.2026 traf das 13 von 1.564 Aktien, zu allen fand die Recherche ein Übernahmeangebot.
- Belegte Fälle stehen mit Quelle, Datum und Angebotspreis in `uebernahmen.json` (Feld `ue`, mit Abstand des Kurses zum Angebot). Nach 270 Tagen ohne Pflege gilt ein Eintrag als überholt.
- Beides ist eine Warnung: Solche Aktien kommen nur mit „Auch Aktien mit Warnung zeigen“ in die Top 10. Rang und Punkte ändern sich nicht.
- Eine Notiz mit 30 Handelstagen exakt demselben Kurs gilt als tot (`lk`).

## Depot: Verkäufe, Dividenden, Verlauf, Sicherung

- Verkäufe (`vk`) und Dividenden (`dv`) hängen am gespeicherten Kauf; der Bestand ist Kauf minus Verkäufe. Ganz verkaufte Aktien fallen aus Regeln, Tagesstand und Aufteilung.
- „Wertverlauf“ rechnet jeden Tag mit Stückzahl, Schlusskurs und Wechselkurs von damals (`fx.json`, zwei Jahre) und legt dieselben Beträge in den Welt-ETF. Er erscheint ab zehn Handelstagen.
- „Daten sichern“ gibt alle eigenen Angaben als Text aus. „Zurückholen“ ergänzt nur, was fehlt, und überschreibt nie etwas.
- Notizen je Aktie liegen privat im Dokument `_notizen`.

## Suche, Marktlage, Termine, Datenstand, Lexikon

- **Suche** filtert alle Aktien oder die eigenen Treffer nach Markt, Sektor und bis zu 21 Messwerten; gemerkte Suchen liegen privat im Dokument `_filter`.
- **Marktlage** zeigt den Anteil der Aktien über ihrer 200-Tage-Linie, heute und an den letzten 26 Freitagen, je Markt. Ein Zustand, keine Prognose.
- **Termine** listet Quartalszahlen der nächsten acht Wochen für eigene Aktien, Top 10 oder alle Treffer.
- **Datenstand** sagt, wie frisch und vollständig die Daten sind. `datenpruefung.py` vergleicht jeden Wochenlauf mit dem vorigen (Kurssprünge, Börsenwert passt nicht zum Kurs, plötzlich fehlende Werte) und schreibt `status.json`.
- **Was sich geändert hat** (Top 10) nennt Zu- und Abgänge seit dem vorigen Wochenstand mit dem Grund.

## Dividenden

- `dividenden.py` rechnet aus dem ohnehin geholten Wochenkurs-Abruf Rendite, Jahressummen und Kürzungen (`dividenden.json`). Kein eigener Abruf.
- Gezeigt auf der Aktienseite unter „Zahlen“, in der Suche als Filter, im Vergleich und im Depot als erwartete Summe im Jahr.
- Sonderausschüttungen trennt Yahoo nicht ab; Zahlungen über dem Dreifachen der üblichen werden gekennzeichnet.

## Wenn Yahoo sperrt

- Vor der Abfrage aller Aktien fragt der Lauf drei zur Probe. Kommt nichts, wartet er bis zu drei Mal (2, 10 und 20 Minuten).
- Bleibt die Sperre, nutzt er die Kennzahlen des letzten Laufs (höchstens 28 Tage alt). KGV und Börsenwert rechnet er auf den neuen Kurs um.
- Fehlen sogar die Kurse, bricht er nach dem Warten ab. Die Seite vom letzten Mal bleibt stehen.
- Die Seite zeigt bei einzelnen Aktien „Zahlen vom …“. Betrifft es mehr als 30 % der Aktien, steht der Hinweis einmal oben auf „Heute“ und in der Top 10. Der Datenstand meldet es ebenfalls.
- Sind die Kurse älter als sechs Tage oder der Wochenlauf älter als zwölf, warnt „Heute“ mit „Die Daten sind alt“ statt „Nichts zu tun“.

## Regel-Check: laufen lassen

- „Und wenn du laufen lässt?“ rechnet ein ganzes Depot mit den eigenen Kriterien, nach Steuer und Gebühren, nur im Browser.
- Darunter steht, wie viele von 100 zufälligen Depots den S&P-500-ETF nach Steuer schlugen.
- Gegengerechnet mit `scripts/studie_halten.py`: gleiche Grenzen ergeben dieselben Werte.
- „Wie lange bleibt eine Firma ein Treffer?“ zählt in `rueckschau.json`, wie viele Firmen die Kriterien 1, 2, 3 und 5 Jahre später noch erfüllten. „Ohne Daten“ sind verschwundene Firmen, solche unter 1 Mrd. $ und solche ohne vollständigen Bericht.

## Was die Daten sagen

- Fasst alle Rückschauen in je einem Satz zusammen, mit „belegt“ oder „nicht belegt“. Die Sätze richten sich nach den Zahlen in `rueckschau.json` und `tenbagger.json`.

## Besondere Lagen

- Beobachtungsliste, ändert keinen Rang: echte Aktienrückkäufe, Insiderkäufe, Rauswürfe aus dem S&P 500, Abspaltungen und gemeldete Geschäfte von US-Abgeordneten.
- `sonderlagen.py` schreibt sie nach `data/web/sonder.json`. Quellen: Änderungstabellen der Wikipedia und Meldungen des Repräsentantenhauses. Fällt eine aus, bleiben die gesammelten Einträge.
- `praesident.py` liest die Pflichtmeldungen von Präsident Trump (OGE Form 278-T) aus eingescannten PDFs. Eine Zeile zählt nur, wenn Firma und Art eindeutig lesbar sind.
- `insider_de.py` holt die Eigengeschäfte von Führungskräften deutscher Firmen aus der Datenbank der BaFin, ein Abruf je Lauf. Umschichtungen (gekauft und zugleich verkauft) zählen nicht.
- Dafür muss die Umgebung `extapps2.oge.gov` und `portal.mvp.bafin.de` erlauben.
- Was solche Lagen früher brachten, messen `scripts/studie_sonderlagen.py` und `scripts/studie_rueckkauf.py` (Felder `sonder` und `rueckkauf`).
- `scripts/studie_dividende.py` vergleicht Aktien mit und ohne Dividende, die Dividende eingerechnet (Feld `dividende`).
- `scripts/studie_warten.py` prüft, ob Warten auf einen Rücksetzer oder Raten etwas bringen (Feld `warten`, Ansicht „Wann kaufen?“).
- `scripts/studie_einmal.py` prüft, ob Aktien, die nur durch einen Einmalgewinn günstig aussehen, schlechter laufen (Feld `einmal`).
- `scripts/studie_sturz.py` zählt sechs Risikomerkmale und wie oft sich solche Firmen binnen eines Jahres halbierten (Feld `sturz`, auf der Seite „Absturz-Check“).
- `scripts/rueckschau_kurz.py` nach jeder neuen Rückschau aufrufen: schreibt die Kurzfassung ohne Einzelwerte (4 statt 267 KB am Handy).
- `scripts/studie_kgv.py` vergleicht gute Firmen mit niedrigem und hohem KGV nach einem und drei Jahren (Feld `kgv`).
- `scripts/studie_zeit.py` zählt, wie oft DAX und S&P 500 nach 1 bis 20 Jahren noch im Minus lagen (Feld `zeit`, im Rechner).
- `scripts/studie_waehrung.py` misst, was Wechselkurse für Anleger mit Euro ausmachen (Feld `waehrung`).
- `scripts/studie_stutzen.py` vergleicht, ob man große Gewinner laufen lassen oder stutzen sollte (Feld `stutzen`).
- `scripts/studie_praesident.py` und `scripts/studie_insider_de.py` prüfen, ob Folgen sich gelohnt hätte (Felder `praesident` und `insider_de`). Beides: kein Vorteil belegt.
- Fällt eine Quelle mitten im Lauf aus, bleibt der letzte gute Stand: Test-Depot, Charts, Bewertungsgeschichte, Insiderkäufe, Kurse der besonderen Lagen.
- Insiderkäufe prüft der Lauf jetzt bei allen US-Aktien des Radars statt nur bei den Spitzenwerten. Das dauert rund zehn Minuten länger.

## „Was ist neu?“

- Neue Funktionen für den Nutzer in `NEUES` (`web/index.html`) oben eintragen, mit neuem Datum. „Heute“ weist dann einmal darauf hin.

## Kapitalrendite aus dem laufenden Geschäft

- Die Kapitalrendite (`ro`) rechnet mit dem operativen Ergebnis statt mit Yahoos EBIT. Das EBIT enthält Einmal- und Wertpapiergewinne.
- Weicht der alte Wert um mindestens 3 Punkte nach oben ab, steht er als `rog` dabei („mit Einmalgewinnen“). Fehlt das operative Ergebnis in einem der Jahre, gilt überall EBIT.
- Vor dem 26.12.2026 geholte Abschlüsse erneuert der Lauf einmal, nach den Kursverläufen (rund sieben Minuten).

## Verschwundene Firmen und Sonderdividenden

- Aktien, die in mindestens drei Läufen nie einen Kurs hatten, stehen nicht mehr auf der Seite. Ein einzelner Abruffehler reicht dafür nicht.
- War eine Dividendenzahlung ungewöhnlich hoch, rechnen Suche, Vergleich und Depot mit der üblichen Dividende. Das Jahr danach zählt nicht als Kürzung.

## Neue Jahresabschlüsse

- Hat eine Firma ihr neues Geschäftsjahr gemeldet und fehlt es hier oder hat Yahoo erst den Umsatz, fragt der Lauf jede Woche nach (`fundamente.neues_jahr_offen`), statt erst nach 90 Tagen.
- Bei US-Firmen kommen Gewinn und freies Geld des neuesten Jahres aus dem amtlichen Bericht der SEC, wenn Yahoo sie noch nicht hat und beide denselben Umsatz nennen (`eignung.aus_sec_ergaenzen`).

## Quellensteuer auf Dividenden

- Die Aktienseite (Zahlen) und das Depot (Planung) zeigen, was von ausländischen Dividenden bleibt. Tabelle `QST` in `web/index.html`.
- Quelle: Bundeszentralamt für Steuern, „Anrechenbare ausländische Quellensteuer“, Rechtsstand 1. Januar 2026. Für USA, Kanada und Frankreich gilt der tatsächliche Abzug laut ING. **Einmal im Jahr prüfen** und `QSTAND` anpassen.
- Rechnung für 100 € über dem Freibetrag: 100 − Abzug − (25 − anrechenbar) × 1,055.
- Land: aus der ISIN, sonst nach dem Börsenplatz. Fehlt ein Land in der amtlichen Tabelle, steht keine Zahl da.

## Vorabpauschale auf ETFs

- Depot → Planung zeigt, was die Bank Anfang Januar höchstens abbucht. Basiszins je Jahr in `BASISZINS` (`web/index.html`), 2026: 3,20 % (BMF, 13. Januar 2026).
- **Jedes Jahr im Januar ergänzen**, sobald das BMF den neuen Basiszins nennt. Ohne Eintrag steht die Karte nicht da.
- **Altersvorsorgedepot** (`AVD`, ab 1. Januar 2027): Zulage und Gegenargumente, Werte aus Suchauszügen der Bundesregierung und der Verbraucherzentrale, nicht im Gesetz nachgelesen. Bei Gelegenheit gegenprüfen.
- **Aktienverluste**: Der Hinweis im Steuerplan nennt BVerfG 2 BvL 3/21. Kommt die neue Regel, `freibetragStand` anpassen.

## Steuerplan

- Im Depot: welche Gewinne sich bis zum Freibetrag steuerfrei mitnehmen lassen, älteste Stücke zuerst, nach Abzug der Gebühren.

## Plan, Ampel und Tagebuch

- **Quartals-Ampel** auf „Heute“: neuestes Quartal gegen das Vorjahr, mit Umsatz, Gewinn und Marge. Nach einem Zahlentermin holt der Lauf die Quartale zehn Tage lang bei jedem Lauf neu.
- **Kaufplan** unter „Was ergänzt dein Depot?“: Betrag, Rhythmus und Gebühr sind eigene Angaben (`_plan`), das Ziel kommt aus den Prüfregeln.
- **Mein Ziel** unter „Depot“, „Ziel“ (`_ziel`, nur privat): Zielbetrag, Jahr und Sparrate, Fortschritt, drei Szenarien (4, 6 und 8 %), Etappen, Monate abhaken. Den ETF-Betrag teilt es sich mit `_plan`. Ein Monatsziel gibt es nur fürs Sparen, nie fürs Kaufen: Der Aktienanteil wartet im Aktien-Topf auf Kaufzone und Kriterien. Jahressparziel (`jz`) aus Sparrate und Extra-Überweisungen (`ex`: angelegt, Sparkonto oder Notgroschen) zeigt, wie viel früher das Ziel kommt. Die Aufteilung zwischen ETF und Aktien wählt man selbst. Dazu Notgroschen (zählt nicht zum Ziel), Crash-Test, Rückblick je Jahr, Sonderzahlungen und Zahltag für die Erinnerung auf „Heute“. Mit „Läuft per Dauerauftrag“ (`auto`) bucht die Seite jeden Monat ab dem Zahltag beim Öffnen selbst. Bei Rückstand nennt die Seite Rate oder Jahr, nie mehr Risiko.
- **ETF-Zielanteil** im Depot: zeigt die Abweichung und verteilt neues Geld ohne Verkauf.
- **Umsatz im Geschäftsjahr** als Prüfregel (`umsatzjahr`), ausgeschaltet, bis man sie einschaltet.
- **Tagebuch** (`_buch`): merkt auch geprüfte und nicht gekaufte Aktien und vergleicht beide Gruppen mit dem Welt-ETF.

## Urteil, Ampeln, Einfach und Genau

- Jede Aktienseite beginnt mit einer Karte: Urteil („Erfüllt deine Regeln“, „Erst prüfen“, „Passt nicht“), vier Ampeln (Gute Firma? Fairer Preis? Wie riskant? Passt ins Depot?) und je drei Gründe dafür und dagegen. Keine Empfehlung.
- Alles kommt aus `urteil(r)` in `web/index.html`; Listen, Vergleich, Depot und Kauf-Check nutzen dieselbe Funktion. Jedes Kriterium gehört zu genau einer Ampel (`LKRIT`, sonst „Gute Firma?“).
- „Passt nicht“: ein Pflicht-Kriterium ist verfehlt oder die Aktie wird nicht mehr gehandelt. „Erst prüfen“: Hinweis, Depot-Grenze, Kaufzone, naher Zahlentermin, Bank oder fehlende Werte. Fehlen alle Messwerte, gibt es kein Urteil.
- „Einfach | Genau“ oben rechts: Klasse `gn` erscheint nur in „Genau“, `ne` nur in „Einfach“. Neue Karten auf der Aktienseite mit `klapp()` bauen.
- `scripts/seite_pruefen.js` prüft bei jeder Aktie, dass sich Urteil, Ampeln und Kauf-Check nicht widersprechen.

## Dividenden

- Ansicht „Dividenden“ (Mehr): Rangliste nach Sicherheit, Portfolio, Kalender, Rechner nach Steuer samt Quellensteuer.
- Sicherheit 0 bis 100 rechnet `dividenden.sicherheit` nach fester Regel (Anteil am Gewinn und am freien Geld, Jahre ohne Kürzung, Schulden, Wachstum, drei Jahre Gewinn). Nicht Prüfbares zählt halb, Immobilienfirmen bekommen keine Punkte. Ergebnis im Feld `x` von `dividenden.json`.
- „Dividendenfalle“: ab 5 % Rendite mit zwei Warnzeichen, ab 8 % mit einem, oder wenn Gewinn und freies Geld nicht reichen.
- Kalender: Monat des Dividendenabschlags (Wochenkurse, auf den Monat genau). Das Portfolio steht eingefroren in `musterdepots.json`, gewählt von `scripts/muster_bauen.py`.

## Musterdepots

- Fünf Depots (Ruhig, Dividende, Wachstum, Zukunftstrends, Ausgewogen mit ETF-Kern), gewählt am 26.12.2026 von `scripts/muster_bauen.py` nach festen Regeln mit Grenzen je Branche, Land und Gleichlauf und höchstens zwei Wetten auf Rechenzentren. Die Liste `musterdepots.json` ist ab dem Start am 28.12.2026 eingefroren und wird nicht mehr geändert.
- `muster.py` misst jede Woche: seit dem Start (einmal gekauft, nie verändert, in Euro mit Dividenden, ohne Kosten) gegen den Welt-ETF, und getrennt davon Schwankung, Gleichlauf und Krisen der letzten zehn Jahre. Die Rückrechnung ist geschönt, deshalb zeigt die Seite dafür keine Rendite.

## Entdecken, Was wäre wenn, Depot-Baukasten

- „Entdecken“: Aktien als Karten wischen, rechts merken (Favorit), links weglegen (nur in diesem Browser, zurückholbar), mit Knöpfen und Pfeiltasten als Ersatz. Stapel: eigene Treffer, Dividenden, Megatrends.
- „Was wäre wenn?“ auf jeder Aktienseite: Gewinnwachstum und KGV in fünf Jahren einstellen, daraus Rendite im Jahr und fairer Kurs. Ohne Dividenden, keine Vorhersage.
- „Depot-Baukasten“: vom eigenen, leeren oder einem Musterdepot aus Aktien dazunehmen; zeigt Schwankung, schlimmsten Absturz, Branchen und riskanten Anteil vorher und nachher. Speichert nichts.

## Zukunftsmärkte

- Ergänzt die Megatrends um das Wann und Wie: vier gemessene Zeichen je Trend (verdient Geld, wächst schneller als andere, normaler Preis, nicht heiß gelaufen), fünf Wege hinein, sieben Lehren mit Quelle, sechs Fragen vor dem Kauf.
- Zeichen: `trendZeichen` in `web/index.html`, nur aus Firmen mit engem Bezug, unter fünf Firmen kein Ergebnis. Texte: Feld `einstieg` in `megatrends.json`. Quellen vom 26.12.2026 nur über die Websuche geprüft (`ok: 0`).

## Kauf-Check

- Jede Aktienseite zeigt vor dem Kauf an einer Stelle: Pflicht-Kriterien, Hinweise, Umsatz, Risikomerkmale, Einmalgewinn, naher Zahlentermin, Depot-Regeln, Kaufzone.
- Jeder verfehlte Punkt zählt einzeln. Der Seitentest rechnet die Zahl nach.

## Absturz-Check

- Sechs Risikomerkmale (`STURZM` in `web/index.html`, gleich in `scripts/studie_sturz.py`): Verlust, Schulden über 4 EBITDA, mindestens 5 % mehr Aktien, kein freies Geld über drei Jahre, unter 2 Mrd., Kurs um 30 % gefallen.
- Mit drei oder mehr halbierte sich der Kurs in der Rückschau bei rund 11 von 100 Firmen binnen eines Jahres, ohne Merkmal bei 2. Die mittlere Rendite war nicht schlechter: Die Merkmale zeigen Wagnis.
- Zu sehen bei jeder Aktie, im Vergleich, als Filter in der Suche und unter „Depot“, „Planung“ für das ganze Depot. Machte eine Firma seit ihrem Verlustjahr vier Quartale zusammen Gewinn, steht das daneben.

## Depot-Planung

- Karten für ETF-Kern, Freibetrag, Vorabpauschale, Dividenden nach Steuer, Verteilung, Wagnis, Währungen, echte Abstürze und Gleichlauf. Eine Sprungleiste (`SPRUNG`) führt zu ihnen; sie zeigt nur, was gerade da ist.
- Wechselt eine Firma ihr Börsenkürzel, finden Seite und Tagesstand Käufe und Favoriten über den gespeicherten Namen wieder (`kuerzelAngleichen`, `neue_kuerzel`), nur bei genau einem Treffer.

## Einstieg

- Jede Aktienseite schlägt eine Kaufzone vor (`einstiegZone`): 10 bis 15 % unter dem höchsten Wochenschluss eines Jahres, über einer steigenden 200-Tage-Linie, nie über der eigenen KGV-Grenze. Gespeichert wird erst auf Knopfdruck.
- „Was passieren muss“ (`einstiegFehlt`) nennt je offenem Punkt den Wert heute und das Ziel, bei KGV und Trend auch den nötigen Kurs.

## Kaufkandidaten

- `renderKand` teilt alle Aktien, die die Pflicht erfüllen, nach Art (`KKART`) und Preislage auf: in der Zone ohne Einwand, mit Einwand, Kurs noch darüber.
- Die Zonen brauchen alle Kursdateien. Die Seite holt sie einmal je Datenstand und merkt sich drei Zahlen je Aktie im Browser (`ar-zonen`). Der Wochenlauf ist nicht beteiligt.
- Erfolgskontrolle (`_kand`, nur privat): Jede Aktie zählt ab ihrem ersten Auftauchen gegen den Welt-ETF, getrennt nach „in der Zone“ und „noch darüber“. Gemerkt wird beim Öffnen, einmal je Datenstand.
- Kaufzettel: höchstens drei Aktien, je Sektor eine, ohne Einwand und nahe Zahlen; rechnet mit dem Aktien-Topf aus „Mein Ziel“.

## Kurzfristig und Optionen

- „Kurzfristig handeln“ (`renderKurz`) zeigt neun Regeln aus `scripts/studie_kurz.py` (Feld `kurz` in `rueckschau.json`, danach `rueckschau_kurz.py`). Nur „starker Rücksetzer im Aufwärtstrend“ hielt stand, auch mit anderen Grenzen und in Europa. Signale entstehen aus den Kursdateien des Wochenlaufs, die Messung danach liegt privat in `_kurz`.
- „Trading-Topf“ (`renderPapier`, Dokument `_papier`): Handeln nur auf dem Papier, getrennt vom Depot. Fester Betrag ohne Nachlegen, fester Verkaufstag nach 1 bis 4 Wochen, Kaufsperre ab der eigenen Verlustgrenze. Rechnet nach Gebühren und vergleicht je Kaufgrund mit dem Welt-ETF. „Heute“ erinnert an den Verkaufstag, der Tagesabruf holt Kurse offener Käufe mit.
- „Optionen“ (`renderOption`): Black-Scholes im Browser, Vergleich der bezahlten mit der gemessenen Schwankung und dieselbe Wette über alle Startwochen aus zehn Jahren. Optionspreise gibt man selbst ein, die Seite hat keine.

## 5-Minuten-Scan

- Mehr → „5-Minuten-Scan“ (`renderScan`): fünf Signale (Ausbruch, Käufe von Führungskräften, Schwung, Zahlen über Erwartung, steigende Schätzungen), dann fünf Risiko-Prüfungen, dann die eigenen Pflicht-Kriterien. Höchstens fünf Ideen, zwei je Sektor.
- Nutzt nur Daten des Wochenlaufs, keine KI-Kosten. Nennt keine Kursziele. „Weglassen“ schreibt ins Tagebuch und blendet die Aktie 30 Tage aus.

## Depot ergänzen

- „Was ergänzt dein Depot?“ zeigt die Top 10 neben den eigenen Aktien: Sektor-Regel, Schwankung mit und ohne die Aktie, naher Zahlentermin.
- Gerechnet wird nur im Browser, aus den Wochenkursen der letzten drei Jahre. Die Reihenfolge der Top 10 ändert sich dadurch nicht.

## Taugt die Note?

- `scripts/studie_note.py` prüft, ob die zehn besten Noten früher besser liefen als andere gute Firmen (Feld `note` in `rueckschau.json`).
- Ergebnis: nicht nachweisbar. Die Note ist deshalb nur eine Sortierung, die Pflicht-Kriterien sind der Filter.
- `scripts/studie_warnung.py` prüft vier Warnhinweise (Feld `warnung`). Ergebnis: Sie zeigen mehr Absturzgefahr, aber keine schlechtere mittlere Rendite.
- Nach `rueckschau_regeln.py` neu starten, zusammen mit `studie_verkauf.py`.

## Wann verkaufen?

- `scripts/studie_verkauf.py` misst, wie bisher gute US-Firmen im Jahr nach sieben Warnzeichen liefen (Feld `verkauf` in `rueckschau.json`). Nach `rueckschau_regeln.py` neu starten, damit alle Teile zusammenpassen.
- Ergebnis: Nur ein sinkender Umsatz hebt sich belegbar ab. Ein Kurssturz allein nicht.
- `scripts/studie_linie.py` misst dasselbe für die 200-Tage-Linie und den Abstand zum Zweijahreshoch, mit den Wochenkursen des Radars (Feld `linie`). Ergebnis: ein schwaches Zeichen.
- `scripts/studie_halten.py` rechnet ein ganzes Depot aus zwölf guten Firmen mit Steuer und Gebühren (Feld `halten`). Ergebnis: Die Verkaufsregel macht kaum einen Unterschied, die Auswahl einen großen.
- Reihenfolge nach einem neuen `rueckschau_regeln.py`: `studie_verkauf.py`, `studie_note.py`, `studie_halten.py`, `studie_warnung.py`, `studie_rueckkauf.py`, `studie_linie.py`, `studie_sonderlagen.py`, `studie_einmal.py`, `studie_sturz.py`, `studie_kgv.py`, zuletzt immer `rueckschau_kurz.py`.

## Ladezeit

- `linien.json` enthält alle kleinen Kurslinien in einer Datei (rund 250 KB). Die großen Kursdateien lädt die Seite nur für die geöffnete Aktie.
- `charts.json`, `sektoren.json`, `depot.json`, `strategien.json` und `labor.json` kommen erst, wenn eine Ansicht sie braucht.

## Aktiensplits

- Der Wochenlauf schreibt Splits der letzten zwei Jahre in `dividenden.json` (Feld `sp`). Die Seite rechnet Stückzahl, Kaufkurs und Verkäufe von Käufen vor dem Split um und sagt es dort. Abspaltungen mit krummem Verhältnis zählen nicht.
- Gespeichert wird die umgerechnete Fassung erst beim nächsten Ändern, mit dem Tag des letzten Splits (`spb`), damit nichts doppelt zählt.

## Claude fragen

- Auf der Aktienseite unter „Fakten“, für jede Aktie, nur auf Knopfdruck. Es zählt zum Claude-Kontingent dessen, der fragt (Fähigkeit `sample` der Seite, mit Websuche).
- **Neueste Fakten suchen** speichert Sätze privat im Dokument `_ki`. Sätze ohne https-Quelle verwirft die Seite. Sie sind als „nicht nachgeprüft“ gekennzeichnet und stehen getrennt von den geprüften Fakten.
- **Eigene Frage** bekommt die Zahlen der Seite mit. Käufe, Notizen, Kriterien und Regeln gehen nie hinaus; der Seitentest prüft das.

## Kurse: Liste und großes Diagramm

- „Kurse“ (`KART` in `web/index.html`) zeigt je Art eine eigene Auswahl: Für immer (Pflicht erfüllt), Trend (über steigendem 200-Tage-Schnitt, Schwung ab 80, 1 Jahr ab +15 %, höchstens 15 % unter dem Hoch), Wachstum (Umsatz ab +15 % im Jahr, letztes Quartal ab +10 %, Gewinn), Nebenwerte (unter 10 Mrd. €), Tenbagger, Meine, Alle. Die Regeln sortieren nur vor und sind keine geprüften Kaufsignale.
- Ab 900 Pixel Breite steht links die schmale Liste und rechts groß das Diagramm, Pfeiltasten blättern. Darunter führt Antippen direkt zum Diagramm der Aktienseite. Die Kurse stammen aus dem Wochenlauf und sind nicht live.
- „Punktekarte zeigen“ tauscht die Liste gegen die Karte (Achsen je Art). Der Platz auf der Karte beschreibt heute und sagt nichts voraus.
- Art, Anzahl, Reihenfolge und Punktekarte merkt sich der Browser.
- Ab 1.100 Pixel stehen auf der Aktienseite Diagramm und Urteil nebeneinander (`.akre`).

## Zehn Analysen

- Aktienseite → „Fakten“ (`TIEFE` in `web/index.html`). Neun schreibt Claude mit Websuche, nur auf Knopfdruck. Jeder Punkt hat eine https-Quelle oder heißt „Einschätzung“. Bewusst keine Punktzahlen und keine Kaufempfehlung.
- Gespeichert privat im Dokument `_tief`, höchstens 25 Analysen, die ältesten fallen heraus.
- Das Rechenmodell (`dcf`) rechnet die Seite selbst: freies Geld aus dem Schnitt der letzten drei Jahre, zehn Jahre, danach ewiges Wachstum. Nicht für Banken, Versicherer und Firmen ohne freies Geld.

## Seitentest

`node scripts/seite_pruefen.js` klickt die ganze Seite mit den aktuellen Daten und erfundenen privaten Angaben durch (vier Fenstergrößen, hell und dunkel) und meldet Skriptfehler, leere Werte und zu breite Ansichten. Dazu öffnet er jede Aktie in jedem Bereich auf dem schmalsten Handy. Weitere Fälle: ungewöhnliche Depots (Kaufkurs 0, unbekannte oder umbenannte Aktie, viele Aktien), alte Daten, gescheitertes Speichern und neue Daten mitten im Tippen. Neue Prüfungen immer gegen eine Fassung mit dem Fehler gegenprüfen. Mit `kurz` als zweiter Angabe nur Stichproben, mit `ziel` nur „Mein Ziel“, mit `karte` nur „Kurse“ am Computer, mit `bedienung` nur die Klickwege. Der Wochenlauf ruft ihn vor dem Aktualisieren auf.

## Tenbagger-Bereich

- Zeigt Firmen, die heute drei Merkmale früherer Verzehnfacher haben: Gewinn, Forschung ab 8 % vom Umsatz, Bruttogewinn ab 30 % der Bilanzsumme (`tenbagger.py`, läuft im Wochenlauf, Ergebnis `data/web/tenbagger.json`). Ändert keinen Score und keinen Rang.
- Geprüft werden der Radar, die Listen S&P 400 und S&P 600 und alle übrigen Firmen an NYSE und Nasdaq, die nach einer Vorauswahl mit den Sammelabfragen der SEC passen könnten (ab 50 Mio. $ Börsenwert). US-Zahlen kommen aus den Jahresberichten bei der SEC (`secdaten.py`), alle anderen von Yahoo.
- Die Regel stammt aus einer eigenen Rückschau über rund 5.000 US-Firmen einschließlich der verschwundenen: `PYTHONPATH=src python scripts/studie_tenbagger.py ARBEITSORDNER` (rund 20 Minuten) schreibt `tenbagger_studie.json` neu. Die Regel nicht ohne neue Rückschau ändern.
- Dieselbe Rückschau misst, wie tief Verzehnfacher unterwegs gefallen sind und was aus halbierten Aktien wurde. Die Seite zeigt das im Abschnitt „So holprig war der Weg“ und in der Einzelansicht jeder Aktie, die mindestens 50 % unter ihrem 3-Jahres-Hoch steht.
- Aktien ohne Kurs seit über 10 Tagen (übernommen oder von der Börse genommen) kommen weder in die Tenbagger-Liste noch in Top 10 oder „Beste je Sektor“ (`lk` in `ranking.json`). Fehlen sehr viele Kurse auf einmal, gilt das als Ausfall der Quelle und nichts wird aussortiert.
- Erfolgskontrolle: Jede Firma bleibt ab ihrer ersten Aufnahme in der Messung, auch wenn sie später aus der Liste fällt.
- Recherchierte Fakten zu einzelnen Firmen stehen in `tenbagger_dossiers.json`: jeder Satz mit Quelle und Datum, `ok: 1` nur nach einer zweiten Prüfung am Originaldokument. Die Seite warnt, wenn eine Recherche älter als vier Monate ist.
- Kurzbeschreibungen für Firmen außerhalb des Radars stehen mit Quelle in `tenbagger_texte.json`.

## Recherchierte Fakten zu eigenen Aktien

Die Aktienseite zeigt recherchierte Fakten auch aus dem privaten Dokument `_dossiers` (`{f: {"US:XYZ": {k, stand, wachstum, ausblick, abhaengigkeit, konkurrenz, risiken}}}`, gleiches Format wie `tenbagger_dossiers.json`). Fakten zu gehaltenen oder ausgewählten Aktien gehören nur dorthin, nie ins Repository.

## „Was die Zahlen nicht zeigen“

- Unter „Dagegen“ steht das schwerste recherchierte Risiko mit Quelle und Datum: ein Satz, den keine Kennzahl zeigt, zum Beispiel zwei Kunden mit 42 % vom Umsatz. Der Rest steht unter „Fakten“.
- Reihenfolge der Quellen: private Fakten (`_dossiers`), Tenbagger-Bereich, dann `src/aktien_radar/perlen_dossiers.json`. Diese Datei deckt nur Firmen aus der öffentlichen Perlen-Testliste ab (`PKORB` in `web/index.html`), Format wie `tenbagger_dossiers.json`, das schwerste Risiko zuerst.
- `ok: 1` nur bei Sätzen, die am Originalbericht an die SEC geprüft sind. Alles andere stammt aus dem Suchauszug der genannten Quelle.
- Nach 120 Tagen verschwindet das Gegenargument von selbst, unter „Fakten“ bleibt es mit Altershinweis. Neu recherchieren heißt: Sätze ersetzen und `stand` neu setzen.

## Meldungen zu Firmen

- `sources/googlenews.py` wirft Treffer weg, die eine andere Firma meinen (Namen wie Keller, Saga oder Anima), und alte Artikel, die Google neu datiert. Lieber eine Meldung zu wenig als eine falsche.
- `python -m aktien_radar.nachrichten 7 US:XYZ …` zeigt Meldungen der letzten Tage zu beliebigen Kürzeln, ohne etwas zu speichern. „Keine Meldung gefunden“ heißt nicht, dass nichts war.

## Regel-Check

Unter „Mehr“ rechnet die Seite aus, was die eigenen Pflicht-Kriterien an US-Firmen seit 2011 gebracht hätten, im Vergleich zum S&P 500. Gerechnet wird nur im Browser; die Schwellen verlassen den privaten Speicher nicht. Die Daten (`src/aktien_radar/rueckschau.json`, nur neutrale Messwerte) baut `scripts/rueckschau_regeln.py` aus dem Arbeitsordner von `studie_tenbagger.py`. Einmal im Jahr erneuern reicht.

## Wenn Yahoo keine Kennzahlen liefert

Liefert Yahoo für eine Aktie weder Sektor noch Bilanzquoten (auch bei halben Antworten), fragt der Lauf zweimal nach. Danach gelten die letzten echten Werte aus den Verlaufsdateien, höchstens 28 Tage alt; die Seite zeigt „Zahlen vom …“. Gibt es keine, kommt die Aktie nicht in die Top 10 oder „Beste je Sektor“. In der Verlaufsdatei bleiben übernommene Werte leer.

## Aussehen, Kerzen und Schalter „Warnung“

In der Einzelansicht gibt es „Linie | Kerzen“ (1 Jahr: Wochen, 3 und 5 Jahre: Monate, 10 Jahre: Quartale). Die Werte stehen in den Kursdateien (`kw`, `km`) und kommen aus demselben Kursabruf; Monate älter als zwei Jahre werden aus Wochenkursen gebildet. In den Top 10 zeigt „Auch Aktien mit Warnung zeigen“ zusätzlich Aktien, bei denen ein Hinweis-Kriterium auslöst; die Pflicht-Kriterien gelten immer.

## Meine Aktien: Prüfhinweise

Die Seite meldet je Kauf in zwei Stufen, nie „sofort verkaufen“. **Prüfen:** Umsatzwachstum mehrere Quartale in Folge unter einem Mindestwert, gesunkene Gewinnschätzungen der Analysten (90 Tage), Gewinn/Cashflow, Marge oder Verschuldung außerhalb der eigenen Kriterien-Schwellen (das KGV zählt nur beim Kauf), eine Aktie zu groß im Depot (auf Wunsch erst ab einer Mindestzahl an Aktien, mit Zielanteil). **Beobachten:** Kurs mehrere Freitage in Folge unter der 200-Tage-Linie, Kurs deutlich unter dem Kaufkurs (mit eigener Grenze für stark schwankende Aktien), Kurs deutlich unter dem höchsten Freitagsschluss seit dem Kauf (ohne Kaufdatum nicht prüfbar), Umsatzwachstum erst im letzten Quartal zu niedrig. Was schon beim Eintragen verfehlt war, wird nicht erneut gemeldet. Dazu Obergrenzen für die Zahl der Aktien und je Sektor, auch beim Eintragen eines Kaufs; dazu eine Obergrenze je Aktie beim Kauf und eine Zielzahl an Aktien. Die Regelwerte werden auf der Seite eingegeben und liegen nur im privaten Speicher (Dokument `_regeln`); im Code stehen keine Vorgaben. Ein leeres Feld schaltet die Regel aus. Fehlende Daten heißen „nicht prüfbar“ und gelten nie als bestanden.

Der Wochenlauf liefert dafür neutrale Werte je Aktie (`meine.py`): Abstand zur 200-Tage-Linie an den letzten Freitagen, Quartalsumsätze zum Vorjahresquartal und den nächsten Zahlentermin. Yahoo liefert meist nur fünf Quartale, also oft nur einen Vergleich; die Quartale werden deshalb über die Läufe gesammelt. Firmen mit Halbjahresberichten bleiben bei der Umsatzregel nicht prüfbar.

Datenkorrekturen, ohne Einfluss auf Score, Depot und Briefing: Margen über 100 % und die Verschuldung von Vermögensverwaltern sind nicht prüfbar, Jahresabschlüsse älter als etwa 15 Monate werden markiert, fehlt heute der Sektor, zählt der zuletzt bekannte, und Doppelnotierungen stehen in den Trefferlisten nur einmal.

## Zusatzprüfungen aus den Day-Trader-Skills

Aus dem Skill-Paket „day-trader-skill“ (11 Skills für Tageshandel mit US-Aktien) sind die Teile übernommen, die zu einem
wöchentlichen Faktor-Radar passen. Alle laufen im Wochenlauf ohne KI, nur für die Spitzenwerte, und ändern **keinen Rang**.
Sie erscheinen als Hinweis in den Top-Listen, als eigene Abschnitte im Briefing, im Dossier-Nutzertext und auf der
Ranglisten-Seite (`zp` je Aktie in `ranking.json`).

| Prüfung | Herkunft | Quelle | Märkte |
|---|---|---|---|
| Quartals-Check: Umsatz, Gewinn, Marge gegen das Vorjahresquartal; Einmaleffekt, Sonderertrag, Spitzengewinn bei Zyklikern, Verlust, alte Zahlen, unstimmige Daten (`quartale.py`) | trader-analyst | Yahoo-Quartalsabschlüsse (die SEC-Quelle des Skills deckt nur USA ab; Finnhub hatte Lücken) | alle |
| 8-K-Meldungen mit Item-Nummern, ernste Items als Warnung (`sec8k.py`) | trader-news | data.sec.gov, braucht `SEC_USER_AGENT` (Name und E-Mail) | USA |
| Kongress-Trades aus den PTR-Meldungen des Repräsentantenhauses (`kongress.py`, braucht `pdftotext`) | trader-pelosi | disclosures-clerk.house.gov | USA |
| Insider-Kauf-Cluster | gab es schon (Strategie-Screen) | Finnhub | USA |

Nicht übernommen: scanner, entry, exit, alerts, timemachine (1- bis 5-Minuten-Kurse, Tageshandel), budget, risk, broker
(echte Orders; das Paper-Depot hat feste Regeln bis 2027). Laufzeit im Probelauf 14.12.2026: Quartals-Check 49 s
(62 Werte), 8-K 7 s (16 Werte), Kongress 69 s beim ersten Lauf (85 Meldungen), danach weniger.

## Für Entwickler

```
pip install -r requirements.txt
pytest
```

## TradingView-Diagramm

- Die Aktienseite zeichnet Kerzen und Linie mit Lightweight Charts von TradingView (`web/lightweight-charts.js`, Version 5.3.0, Apache 2.0). Das Logo mit Link im Diagramm muss bleiben.
- Gezeigt werden die eigenen Wochenkurse, keine Live-Kurse. Fertige TradingView-Fenster (iframe) sperrt claude.ai; dafür gibt es den Knopf „Live bei TradingView öffnen“.
- Die Datei liegt neben der Seite und muss nur bei einer neuen Version mitgeschickt werden. Fehlt sie, lädt die Seite dieselbe Version von jsDelivr, sonst zeigt sie das eigene Diagramm.
- Prüfung: `node scripts/seite_pruefen.js ORDNER chart`
