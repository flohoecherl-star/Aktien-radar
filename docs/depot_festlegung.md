# Top-5-Depot: Vorab-Festlegung

**Version 2, festgelegt am 9. Dezember 2026.** Version 1 (PR 24, 8.12.2026) lief nur einen Tag und wird nicht ausgewertet.

Diese Datei legt fest, *bevor* Ergebnisse vorliegen, was gemessen wird und wann. Zweck: Später soll niemand (auch nicht Claude) Regeln oder Kennzahlen so wählen können, dass das Ergebnis gut aussieht. Jede Änderung an den Regeln unten startet eine **neue Version als parallele Linie**; die laufende Version wird nicht umgeschrieben. Code: `src/aktien_radar/depot.py` (`REGEL_VERSION = 2`).

## Frage

Hätte ein Privatanleger, der jede Woche die Top 5 der Briefing-Liste eines Profils kauft, nach Kosten mehr verdient als mit dem gleichgewichteten Markt, aus dem die Liste wählt? Und mehr als mit einem Welt-ETF-Sparplan?

## Regeln (eingefroren)

- 12 Depots: Märkte DE, EU, US, Welt × Profile Defensiv, Ausgewogen, Offensiv; je 10.000 €, Start 8.12.2026.
- Auswahl: die ersten 5 der Briefing-Liste des Profils (Sektordeckel, ohne Werte mit ≥ 4 fehlenden Kennzahlen).
- Umstellung höchstens einmal je Kalenderwoche, am ersten Ranglisten-Tag der Woche, zum Schlusskurs dieses Tages.
- Haltepuffer: Ein Wert bleibt bis Rang 15. Frei werdendes Geld geht zu gleichen Teilen an die besten noch nicht gehaltenen Top-5-Werte. Kein Nachgewichten.
- Kosten: 1 € je Order (Welt: 15 €) plus Spread DE 0,10 %, EU/US 0,15 %, Welt 0,25 %. Euro, Kurse mit Dividenden.
- Eingaben werden je Woche in `depot_signale` eingefroren, nur aus der an diesem Tag gespeicherten Rangliste.

## Nebenlinien, festgelegt am 21. Dezember 2026

Sie gelten ab der ersten Wochenliste nach dem 21.12.2026 und werden **nicht** auf die Wochen davor zurückgerechnet. Sie sind Nebenkennzahlen; die Hauptkennzahl und die Regeln oben bleiben unverändert.

- **Handelsbremse:** gekauft werden dieselben Top 5, gehalten wird bis Rang 30 der Rangliste des Profils (ohne Sektordeckel). Frage: Lohnt selteneres Handeln nach Kosten und Steuern?
- **Breit (25 Werte):** 25 Werte mit höchstens 5 je Sektor, gehalten bis Rang 50. Gleiche Kosten je Order. Frage: Was bringt Streuung gegenüber 5 Werten? (In „Welt“ drücken 25 Auslandsorders zu je 15 € das Ergebnis sichtbar.)

Ab demselben Datum gehen die Kennzahlen vor dem Score durch eine Plausibilitätsprüfung (`datencheck.py`): unmögliche Yahoo-Werte werden zu Lücken. Das ist eine Fehlerkorrektur der Eingaben (Score-Version 1.1), keine neue Auswahlregel. Der Vergleichs-Score „Neu“ wählt **nicht** für das Depot aus. Der Markt „Europa Nebenwerte“ wird nicht gehandelt.

## Hauptkennzahl (die eine Zahl, die zählt)

**Mittlerer Vorsprung der 12 Depots (mit Haltepuffer, nach Kosten, vor Steuern) gegenüber ihrem gleichgewichteten Markt**, als Prozentpunkte Gesamtrendite seit Start.

Alles andere ist Nebenkennzahl: einzelne Depots, Linie ohne Puffer, Kasse-Regel, nach Steuer, Welt-ETF, Cap-Index, maximaler Rückgang, Umschlag.

## Auswertungstermine

8. Dezember 2027 (12 Monate), 8. Dezember 2028 (24 Monate), 8. Dezember 2029 (36 Monate). Zwischenstände auf der Seite sind keine Ergebnisse.

## Erfolgskriterium (bescheiden, weil die Statistik nicht mehr hergibt)

Nach 36 Monaten gilt die Rangliste als „brauchbar für eigene Auswahl“, wenn

1. die Hauptkennzahl nicht deutlich negativ ist (nicht unter −2 Prozentpunkte pro Jahr), und
2. die Kosten (Gebühren + Spread) unter etwa 1 % pro Jahr des Depotwerts bleiben.

Ein statistischer Beweis echter Mehrrendite ist **nicht** das Ziel: Bei einer Abweichung von 15 bis 25 % pro Jahr vom Markt bräuchte ein Nachweis von 3 % Vorsprung Jahrzehnte. Ein t-Wert wird erst ab 52 Wochen gezeigt (Wochenrenditen, Hürde 3,0 wegen 12 paralleler Depots). Schlägt eines der 12 Depots den Markt deutlich, ist das allein kein Beleg.

Liegt die Hauptkennzahl nach 36 Monaten klar unter dem Welt-ETF nach Steuer, ist die ehrliche Folgerung: Für das eigene Geld ist der Welt-ETF-Sparplan die bessere Wahl.

## Nicht erlaubt

- Rückwirkende Änderung von Regeln, Kosten, Startdatum oder Vergleich.
- Depots aus der Auswertung nehmen, weil sie schlecht laufen.
- Rückrechnen vor den 8.12.2026 mit heutigen Kennzahlen.
