# Stock Dashboard

Ein kleines Aktien-Dashboard mit Python, Streamlit und yfinance. Ich nutze es, um Aktien aus meinen Watchlists zu vergleichen und mein eigenes Depot im Blick zu behalten. Alle Kurse werden tagesgenau in Euro umgerechnet, also mit dem Wechselkurs des jeweiligen Handelstages.

> [!WARNING]
> **Keine Anlageberatung.** Das Dashboard ist für die eigene Analyse gedacht und gibt keine Kauf- oder Verkaufsempfehlungen.
>
> Die Scores entstehen aus festen Regeln auf Basis von Kurs- und Fundamentaldaten. Ein hoher Score heißt nur, dass eine Aktie nach diesen Regeln viele Punkte bekommt, nicht dass sie steigen wird.
>
> Die Daten von Yahoo Finance können unvollständig, fehlerhaft oder verzögert sein. Vor einer Anlageentscheidung also lieber nochmal selbst nachschauen.

![Pic1](bilder/dashboard1.png)
![Pic2](bilder/dashboard2.png)
![Pic3](bilder/chart.png)

## Was es kann

Oben in der Sidebar lässt sich zwischen drei Ansichten wechseln.

### Watchlist-Dashboards

Bis zu vier Dashboards mit eigenen Aktienlisten, z. B. „Tech“ oder „Beobachten“. Aktien sucht man per Name oder Ticker und fügt sie direkt hinzu. Die Listen werden in `config/config.json` gespeichert.

Jede Aktie bekommt drei Scores:

- **Buy & Hold:** Qualität (Marge, Eigenkapitalrendite, Verschuldung) und Bewertung (KGV, KBV). Die Schwellen lassen sich in `config/buy_and_hold_score.json` anpassen.
- **Buffett:** strenger Value-Ansatz mit Burggraben, Bilanz und Sicherheitsmarge.
- **Trading:** kurzfristiges Momentum.

Dazu gibt es Charts als Linie, Fläche oder Candlestick und eine Chartanalyse mit RSI, gleitenden Durchschnitten, Bollinger-Bändern sowie Unterstützungen und Widerständen.

Im Tab **Vergleich & Rangliste** stehen alle Aktien eines Dashboards nebeneinander: Wertentwicklung auf 100 normiert (wahlweise logarithmisch), Top-/Flop-Filter nach Rendite und eine Rangliste mit Rendite, Volatilität, maximalem Drawdown und Abstand zum MSCI World (EUNL.DE).

### Mein Portfolio

Hier trage ich meine Aktien und ETFs mit Stückzahl ein. Jede Position ist außerdem als **Core** (die langfristige Basis, z. B. ein Welt-ETF) oder **Nicht-Core** (Beimischungen, z. B. Einzelaktien) eingestuft. Neue ETFs sind standardmäßig Core, Aktien Nicht-Core; ändern lässt sich das beim Hinzufügen oder später in der Tabelle „Positionen bearbeiten“ oben im Portfolio. Dort lässt sich auch der Ticker korrigieren, falls Yahoo für eine Position keine Kurse liefert.

Über den Tabs wählt man, ob alles, nur Core oder nur Nicht-Core ausgewertet wird. Die Anteile beziehen sich dann auf die gewählte Gruppe. Daneben stellt man den Zeitraum ein: per Schnellauswahl (1M bis 5J, Max = 10 Jahre) oder frei über einen Datums-Slider. Alle Tabs rechnen mit diesem Zeitraum.

Die Auswertung ist in sechs Tabs aufgeteilt:

- **Übersicht:** Depotwert, Anteil jeder Position, Entwicklung im gewählten Zeitraum.
- **Depot-Chart:** Verlauf des Depotwerts in EUR (wahlweise mit dem Benchmark, normiert auf den Depotwert am Start), alle Positionen im Vergleich oder das Depot gegen einen Index (MSCI World, S&P 500, DAX …) und Core gegen Nicht-Core. Darunter stehen Rendite, Volatilität, maximaler Rückgang und Beta.
- **Vergleich & Rangliste:** wie in den Watchlists, für die eigenen Positionen und mit ihrem Anteil am Depot. Verglichen wird mit dem gewählten Benchmark.
- **Einzelanalyse:** jede Position einzeln, mit denselben Scores und Charts wie in den Watchlists. Bei ETFs werden stattdessen Sektoren und die größten Positionen gezeigt.
- **Scores & Empfehlungen:** Buy-&-Hold- und Buffett-Score für das ganze Depot, gewichtet nach Positionswert. Man sieht, welche Aktien den Schnitt drücken und bei welchen Kennzahlen das Depot schwach ist. Außerdem lässt sich durchrechnen, wie sich die Scores ändern würden, wenn man eine Aktie aus den Watchlists dazukauft.
- **Diversifikation:** Verteilung auf Sektoren, Regionen und Währungen, Konzentration auf einzelne Werte und Korrelation der Positionen, jeweils mit Hinweisen, wo das Depot einseitig ist. Die Korrelationsmatrix ist in [docs/Doku.md](docs/Doku.md) (Abschnitt 6.2) erklärt.

Ein paar Einschränkungen:

- Der Verlauf rechnet mit den aktuellen Stückzahlen, frühere Käufe und Verkäufe sind nicht enthalten.
- ETFs bekommen keinen eigenen Score, weil es für sie keine Unternehmenskennzahlen gibt. In der Diversifikation zählen sie aber mit.
- Die Region eines ETFs wird aus seinem Namen abgeleitet, da yfinance keine Länderaufteilung liefert.

**Datenschutz:** Die Bestände liegen nur lokal in `config/portfolio.json`. Die Datei steht in der `.gitignore` und landet nicht auf GitHub.

### Mein Depot

Das echte Depot mit Buchungen: **Kauf**, **Verkauf**, **Dividende** und **Split / Zusammenlegung**, jeweils mit Datum, Gebühren und Steuern, bei Dividenden zusätzlich mit Quellensteuer. Alle Beträge werden in Euro eingetragen, so wie sie auf der Abrechnung des Brokers stehen.

- **Bestand:** Stückzahl, Einstand nach FIFO, aktueller Kurswert, Kursgewinn, realisierte Gewinne und erhaltene Dividenden je Position und für das ganze Depot. Dazu Kennzahlen und Charts zur Entwicklung:
  - **Interner Zinsfuß (IZF)** für das ganze Depot und je Position: die persönliche Rendite pro Jahr, mit Gebühren, Steuern, Verkäufen und Netto-Dividenden.
  - **Performance (TWR)**, zeitgewichtet wie in Portfolio Performance: Käufe, Verkäufe und Dividenden sind herausgerechnet, ein Sparplan verfälscht sie also nicht. Gesamt und ab einem Jahr auch p.a.
  - **Max. Drawdown** (größter Rückgang vom Höchststand, auf Basis der Performance) mit Chart und den größten Rückgängen samt Erholungsdauer, dazu Volatilität und Gesamtgewinn in Euro.
  - Charts: Depotwert gegen investiertes Kapital, Performance, Drawdown und Rendite pro Jahr.
  - **Zeitraum:** YTD, 1J, 3J, 5J, 10J, Max oder ein einzelnes Kalenderjahr. Die Auswahl gilt für die Kennzahlen, die Charts (außer Rendite pro Jahr) und die Spalte „IZF % p.a.“ der Positionen. Ein Zeitraum geht vom Schlusskurs am Vortag aus: Der Depotwert zu Beginn zählt für den IZF wie ein Kauf, der Wert am Ende wie ein Verkauf; der Drawdown wird nur innerhalb des Zeitraums gemessen. Die **Übersicht nach Zeitraum** zeigt IZF, Performance, Max. Drawdown, Volatilität und Gewinn für alle Zeiträume und Jahre nebeneinander.
- **Dividende erfassen:** Neben Brutto, Quellensteuer, Steuern und Gebühren gibt es ein Feld **Netto**. Trägt man Brutto und Netto ein, landet die Differenz (nach Quellensteuer und Gebühren) bei den Steuern; trägt man stattdessen die Steuern ein, wird Netto berechnet.
- **Dividende aus PDF-Abrechnung:** Bei „Dividende“ die Abrechnung der Bank als PDF in das Feld ziehen oder auswählen. Wertpapier (über die ISIN), Zahltag als Datum, Stück, Brutto in Euro, Quellensteuer, Steuern (Kapitalertragsteuer, Soli, Kirchensteuer) und Netto werden vorausgefüllt; man prüft und speichert. Bei Fremdwährung wird mit dem Devisenkurs der Abrechnung umgerechnet, sodass Netto auf den Cent zur Gutschrift passt. Gibt es am selben Tag schon eine Dividende für das Wertpapier, erscheint eine Warnung. Hat das Wertpapier eine neue ISIN/WKN (z. B. Unilever nach der Aktienzusammenlegung 2025), schlägt das Dashboard das Wertpapier mit passendem Namen vor und ändert ISIN und WKN nach Bestätigung; die alten bleiben als frühere Kennungen gespeichert, auch bei einem Import aus Portfolio Performance. Stückzahlen werden dabei nicht angepasst, dafür gibt es die Buchungsart „Split / Zusammenlegung“. Bisher werden Abrechnungen der **ING** erkannt; die PDF wird nur gelesen, nicht gespeichert.
- **Kauf und Verkauf aus PDF-Abrechnung:** Geht genauso, auch für Sparplan-Ausführungen. Übernommen werden Ausführungstag, Stück, Kurswert in Euro, Gebühren und beim Verkauf die Steuern. Als Gebühren zählt die Differenz zwischen Kurswert (beim Verkauf nach Steuern) und Endbetrag, damit Belastung und Gutschrift auf den Cent stimmen. Ist das Wertpapier bei einem Kauf noch nicht im Depot, sucht das Dashboard es über die ISIN; das passende Suchergebnis wählt man selbst. Gewarnt wird bei einer Buchung am selben Tag, bei einer nahen Sparplan-Buchung und wenn mehr verkauft wurde, als im Bestand ist.
- **Split / Zusammenlegung:** Datum und Verhältnis eintragen, z. B. „aus 9 alten werden 8 neue“ (Unilever, 09.12.2025). Das Dashboard zeigt den Bestand davor und danach. Der Einstand bleibt gleich und verteilt sich auf die neuen Stücke; der neue Bestand wird auf 5 Nachkommastellen gerundet. Abspaltungen (Spin-offs) werden noch nicht unterstützt. Ein Import aus Portfolio Performance ersetzt alle Buchungen, auch Splits.
- **Sparpläne:** Wertpapier, Sparrate, Gebühren, Ausführungstag im Monat (z. B. 1. oder 23.), Intervall (monatlich bis jährlich), Start und optional Ende. Fällige Ausführungen erscheinen im Tab **🔁 Sparpläne** (oben in der Depot-Ansicht steht ein Hinweis) mit Datum, Kurs und Stückzahl, vorbelegt mit dem Yahoo-Schlusskurs des Ausführungstages. Nach dem Abgleich mit der Abrechnung bucht ein Klick den Kauf (Notiz „Sparplan“); schon anders erfasste Termine lassen sich überspringen. **Automatisch:** Was nach dem Termin noch offen ist, bucht das Dashboard beim Öffnen (am Ausführungstag ab 15:00 Uhr deutscher Zeit) selbst zum Kurs um 15:00 Uhr und zeigt oben einen Hinweis. Liefert Yahoo für den Tag keinen Kurs um 15:00 Uhr, zählt der Schlusskurs. Gibt es im Monat der Ausführung schon einen Kauf (von Hand gebucht, erfasst oder importiert), wird nicht automatisch gebucht. Solange der Tab „Sparpläne“ offen ist, wartet die Automatik. Abschalten lässt sie sich unter **⚙️ Einstellungen**. Sparpläne lassen sich pausieren (Termine in der Pause werden nicht nachgeholt) und bleiben bei einem Import aus Portfolio Performance erhalten.
- **Dividenden & Kosten:** Dividenden (brutto und netto), Steuern und Gebühren pro Jahr als Diagramm und Tabelle. Mit dem Jahresfilter sieht man ein Jahr aufgeteilt nach Monat und nach Wertpapier.
- **Buchung erfassen:** Im Feld „Wertpapier aus dem Depot oder neu suchen“ ein schon erfasstes Wertpapier wählen oder über „🔎 Neues Wertpapier suchen“ per Name, Ticker, ISIN oder WKN suchen und die Werte von der Abrechnung übernehmen. Deutsche WKN werden automatisch in die ISIN umgerechnet; ausländische Wertpapiere (z. B. irische ETFs) findet man über ISIN oder Namen. Wurde nach ISIN/WKN gesucht, werden sie gespeichert und in der Auswahlliste angezeigt. Bei Kauf und Verkauf trägt man Stück und **Kurs je Stück** ein, der **Kurswert gesamt** wird ausgerechnet (weicht die Abrechnung um Cents ab, lässt er sich überschreiben). Beim Verkauf ist das Feld Stück mit dem Bestand vorbelegt; mehr Stücke als vorhanden lassen sich nicht verkaufen.
- **Buchungen:** alle Buchungen mit Filter, nach Buchungsdatum oder „zuletzt erfasst zuerst“ sortiert. Eine Zeile anklicken (oder die Buchung im Auswahlfeld wählen), dann ändern oder löschen; Löschen fragt noch einmal nach.

Verkaufte Wertpapiere bleiben mit ihren Dividenden und Gewinnen erhalten. Unterschied zu „Mein Portfolio“: Dort pflegt man nur die heutige Stückzahl, hier jede einzelne Buchung.

**Kurse:** Die Tageskurse werden in `config/depot.db` zwischengespeichert. Beim Öffnen holt das Dashboard nur fehlende und neue Tage von Yahoo Finance, für alle Wertpapiere gleichzeitig. Wie lange gespeicherte Kurse gelten, steht unter **⚙️ Einstellungen** (Standard 60 Minuten); der Knopf **🔄 Kurse neu laden** im Bestand holt sie sofort. Verwendet werden Schlusskurse ohne Dividendenbereinigung (Dividenden sind eigene Buchungen), Splits sind eingerechnet. Rechnet Yahoo nach einem Split die Vergangenheit um, wird der ganze Verlauf neu geladen.

### Menüleiste und Version

Oben in jeder Ansicht steht eine Menüleiste. **Datei → Anwendung schließen** beendet das Programm nach einer Rückfrage; den Browser-Tab schließt man selbst. **Hilfe → Über das Dashboard** zeigt Version und Ersteller, dazu die E-Mail-Adresse, wenn sie unter **⚙️ Einstellungen** eingetragen ist (nur lokal gespeichert).

Die Version kommt aus dem letzten Git-Tag, z. B. `1.0.0-1`. Kamen danach Änderungen dazu, steht das dabei: `1.0.0-1 (+3 Änderungen, abc1234)`. Ohne Git (z. B. nach einem ZIP-Download) ist die Version „unbekannt“. Neue Version auf dem Stand von `main` vergeben:

```bash
git tag 1.0.0-2
git push origin 1.0.0-2
```

### Einstellungen

Die Ansicht **⚙️ Einstellungen** hat zwei Tabs. **⚙️ Allgemein** sammelt Einstellungen, die in der Tabelle `einstellungen` von `config/depot.db` gespeichert werden (nur Werte, die vom Standard abweichen). Zurzeit: wie lange Kurse im Depot gelten, bevor sie neu geholt werden, ob fällige Sparpläne automatisch gebucht werden, und die E-Mail-Adresse für „Über das Dashboard“. Dort lässt sich auch der Kurs-Speicher neu laden oder leeren. Eine neue Einstellung braucht nur einen Eintrag in `EINSTELLUNGEN` in `einstellungen.py`; das Eingabefeld entsteht dann automatisch.

Der Tab **🗄️ Datenbank** ist ein Datenbank-Explorer für `config/depot.db`, **nur lesend**: Übersicht mit Dateigröße, Schema-Version und Zeilen je Tabelle; jede Tabelle durchsuchen, sortieren und seitenweise ansehen, dazu ihr Aufbau (Spalten, Schlüssel, Indizes, CREATE-Anweisung); eigene SQL-Abfragen mit fertigen Beispielen (höchstens 10.000 Zeilen, Abbruch nach 10 Sekunden). Ändern lässt sich dort nichts: Die Datei wird schreibgeschützt geöffnet, und nur SELECT, WITH und lesende PRAGMAs sind erlaubt. Buchungen also weiter in „Mein Depot“ bearbeiten.

#### Buchungen aus Portfolio Performance übernehmen

Wer seine Buchungen in [Portfolio Performance](https://www.portfolio-performance.info) (PP) pflegt, kann sie mit `pp_import.py` übernehmen, statt sie abzutippen. Dazu die Datei in PP als XML speichern (*Datei > Speichern unter > XML*, ohne Verschlüsselung) und dann:

```bash
python3 pp_import.py ~/Dokumente/depot.xml            # Vorschau, dann Rückfrage
python3 pp_import.py ~/Dokumente/depot.xml --pruefen  # zusätzlich Ticker bei Yahoo prüfen
```

- Alle Depots aus PP werden zu einem zusammengeführt, Umbuchungen zwischen ihnen fallen weg. Der Name des PP-Depots steht in der Notiz jeder Buchung.
- Übernommen werden alle Wertpapiere mit allen ihren Käufen, Verkäufen und Dividenden, auch komplett verkaufte. Diese stehen im Dashboard unter „Geschlossene Positionen“ und zählen bei Dividenden, Steuern und Gebühren pro Jahr mit. Hat ein Wertpapier in PP einen negativen Bestand, wird es mit einem Hinweis weggelassen.
- Einlieferungen zählen als Kauf, Auslieferungen als Verkauf. Kontobuchungen ohne Wertpapier (Einlagen, Entnahmen, Zinsen) werden übersprungen und in der Vorschau aufgelistet.
- PP speichert bei Käufen den Betrag inklusive Gebühren und bei Dividenden den Nettobetrag. Das Skript rechnet das auf Kurswert bzw. Bruttodividende um. Die Steuern einer Dividende landen unter „Steuern“, weil PP die Quellensteuer nicht getrennt ausweist.
- **Der Import ersetzt alle bisherigen Buchungen in „Mein Depot“.** Vorher legt er eine Sicherung an (`config/depot.db.vor-import-DATUM-UHRZEIT`). Ein erneuter Import bringt das Dashboard wieder auf den Stand der PP-Datei, Duplikate entstehen so nicht.
- Als Ticker dient das Ticker-Symbol aus PP. Mit `--pruefen` wird es bei Yahoo nachgeschlagen und notfalls über die ISIN ersetzt. Eigene Zuordnungen kommen in `config/pp_ticker.json`, z. B. `{"NL0000235190": "AIR.DE"}` (Schlüssel ist die ISIN oder, wenn PP keine kennt, der Ticker aus PP). Sie haben immer Vorrang.
- Liefert Yahoo für ein Wertpapier keinen Kurs, lässt sich der Ticker in „Mein Depot“ im Tab **Bestand** unter „✏️ Ticker ändern“ korrigieren. Die Buchungen bleiben erhalten, und die Änderung wird automatisch in `config/pp_ticker.json` eingetragen, sodass ein späterer Import sie nicht überschreibt.
- Nur Buchungen in EUR werden übernommen; ist eine in einer anderen Währung, bricht das Skript mit einer Meldung ab.

**Datenschutz und Sicherung:** Die Buchungen liegen nur lokal in der SQLite-Datenbank `config/depot.db`, die ebenfalls in der `.gitignore` steht. Zum Sichern genügt es, diese Datei zu kopieren, am besten regelmäßig (z. B. per Cronjob).

## Installation

```bash
git clone https://github.com/paintner-tech/stock_dashboard.git
cd stock_dashboard
```

Virtuelle Umgebung anlegen (optional, aber empfohlen):

```bash
python3 -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate
```

Abhängigkeiten installieren und starten:

```bash
pip install -r requirements.txt
streamlit run app.py
```

Danach läuft das Dashboard unter http://localhost:8501.

### Optional: Depot-Datenbank ansehen

Das Dashboard braucht dafür nichts zusätzlich, das Python-Modul `sqlite3` ist in Python eingebaut. Deshalb steht es auch **nicht** in der `requirements.txt` (`pip install sqlite3` würde fehlschlagen). Um selbst in `config/depot.db` zu schauen, gibt es das Kommandozeilen-Programm `sqlite3` als Systempaket:

```bash
sudo apt install sqlite3
```

Datenbank **nur lesend** öffnen, damit nichts versehentlich geändert wird:

```bash
sqlite3 -readonly -header -column config/depot.db
```

Nützliche Befehle darin:

```sql
.tables
.schema buchungen
SELECT * FROM wertpapiere;
SELECT b.datum, b.art, w.name, b.stueck, b.betrag, b.gebuehren, b.steuern
  FROM buchungen b JOIN wertpapiere w ON w.id = b.wertpapier_id
  ORDER BY b.datum;
PRAGMA user_version;   -- Version des Datenbankschemas
.quit
```

Buchungen als CSV exportieren, z. B. für Excel:

```bash
sqlite3 -readonly -header -csv config/depot.db "SELECT * FROM buchungen" > buchungen.csv
```

Mit grafischer Oberfläche geht es mit dem **DB Browser for SQLite** (`sudo apt install sqlitebrowser`, für Windows/Mac unter sqlitebrowser.org).

Buchungen bitte nur im Dashboard ändern: Nur dort wird geprüft, ob z. B. ein Verkauf mehr Stücke hätte als vorhanden.

Tests ausführen:

```bash
python3 -m unittest discover -s tests
```

## Dateien

| Datei | Inhalt |
| --- | --- |
| `app.py` | Einstieg, Watchlist-Dashboards |
| `portfolio.py` | Oberfläche der Portfolio-Ansicht |
| `portfolio_analysis.py` | Berechnungen fürs Portfolio |
| `depot.py` | Oberfläche der Depot-Ansicht |
| `depot_db.py` | Datenbank (SQLite) und Berechnungen fürs Depot |
| `depot_analyse.py` | Interner Zinsfuß, Performance (TWR) und Drawdown fürs Depot |
| `kurs_cache.py` | Gespeicherte Tageskurse fürs Depot, paralleler Abruf von Yahoo |
| `sparplan_auto.py`, `sparplan_auto_ansicht.py` | Automatische Buchung fälliger Sparpläne und der Hinweis dazu |
| `menue.py`, `version.py` | Menüleiste und Version aus dem Git-Tag |
| `einstellungen.py`, `einstellungen_ansicht.py` | Einstellungen (Datenbank) und ihre Ansicht |
| `db_explorer.py`, `db_explorer_ansicht.py` | Datenbank-Explorer (nur lesend) und seine Ansicht |
| `pp_import.py` | Übernahme der Buchungen aus Portfolio Performance |
| `abrechnung_import.py` | Liest PDF-Abrechnungen der Bank (ING: Kauf, Verkauf, Dividende) |
| `comparison.py` | Vergleich & Rangliste (Watchlist und Portfolio) |
| `fx.py` | tagesgenaue Umrechnung in EUR für die Watchlists |
| `tests/` | Unittests |
| `buy_and_hold_score.py`, `buffett_score.py`, `trading_score.py` | die drei Scores |
| `chart_analysis.py` | technische Chartanalyse |
| `fundamental_analysis.py` | Einordnung der Fundamentaldaten |
| `config/` | Einstellungen und Watchlists, lokal auch das Portfolio |

Mehr zu den Kennzahlen und Formeln steht in der [Dokumentation](docs/Doku.md).
