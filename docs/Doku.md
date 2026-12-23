# 📚 Projektdokumentation & Glossar

Willkommen in der Dokumentation des **Aktien-Dashboards**! Diese Seite dient als Nachschlagewerk für technische Begriffe, Berechnungsformeln, Indikatoren und methodische Hintergründe, die im Projekt verwendet werden.

---
Mehr Detail ist hier zu finden: [Grundlagen](Math.md)
---

## 📈 1. Technische Chartanalyse

### Unterstützungen (Support) & Widerstände
* **Definition:** Eine *Unterstützung* ist eine Preisregion, in der die Aktie in der Vergangenheit verlässlich Käufer gefunden hat. Ein *Widerstand* ist eine Region, an der sie auf Verkaufsdruck gestoßen ist.
* **Berechnung (Robuste Quantile):** 
  Um zu verhindern, dass einzelne Crash-Tage oder extreme Ausreißer die Linien verzerren, werden die Linien aus den letzten **90 Kerzen** des gewählten Zeitraums über statistische Quantile berechnet:
  * **Support:** Das 5 %-Quantil (`quantile(0.05)`) der Tiefstkurse. Die extremsten 5 % der Ausreißer nach unten werden ignoriert.
  * **Widerstand:** Das 95 %-Quantil (`quantile(0.95)`) der Höchstkurse.

### RSI (Relative Strength Index)
* Misst die Geschwindigkeit und Veränderung von Kursbewegungen auf einer Skala von 0 bis 100 (nach J. Welles Wilder, meist über 14 Perioden).
* **Überkauft (> 70):** Kurzfristig erhöhte Rücksetzergefahr.
* **Überverkauft (< 30):** Eine technische Gegenbewegung könnte bevorstehen.

### Gleitende Durchschnitte (SMA 50 / SMA 200)
* Zeigen den durchschnittlichen Schlusskurs über einen definierten Zeitraum (50 oder 200 Perioden). Dienen zur Bestimmung des Übergeordneten Trends (Kurs über SMA = positiv).

### Bollinger Bänder – einfach erklärt

Bollinger Bänder sind ein technischer Indikator, der zeigt, wie stark sich ein Aktienkurs bewegt und wie weit der aktuelle Kurs von seinem Durchschnitt entfernt ist.

Die Bänder bestehen aus drei Linien:

- **Mittleres Band:** Der durchschnittliche Aktienkurs der letzten 20 Handelstage.
- **Oberes Band:** Zeigt einen Bereich oberhalb des Durchschnitts.
- **Unteres Band:** Zeigt einen Bereich unterhalb des Durchschnitts.

#### Wie funktionieren Bollinger Bänder?

Die Bollinger Bänder passen sich automatisch an die Schwankungen des Aktienkurses an.

- **Enge Bänder:** Der Aktienkurs bewegt sich relativ ruhig. Die Schwankungen sind gering.
- **Breite Bänder:** Der Aktienkurs schwankt stärker. Die Volatilität ist hoch.
- **Kurs am oberen Band:** Die Aktie zeigt aktuell eine relative Stärke.
- **Kurs am unteren Band:** Die Aktie zeigt aktuell eine relative Schwäche.

#### Wie kann man Bollinger Bänder interpretieren?

Bollinger Bänder helfen dabei, die aktuelle Kurssituation besser einzuschätzen.

Ein Kurs am unteren Band kann beispielsweise auf eine kurzfristige Schwäche hindeuten. Das bedeutet aber nicht automatisch, dass die Aktie günstig ist oder steigen wird.

In starken Aufwärtstrends kann eine Aktie längere Zeit am oberen Band entlanglaufen. In Abwärtstrends kann sie entsprechend am unteren Band bleiben.

### Verwendung im Aktien-Dashboard

Im Dashboard werden Bollinger Bänder verwendet, um:

- die aktuelle Position des Aktienkurses innerhalb seiner Schwankungsbreite zu erkennen
- Phasen mit geringer oder hoher Volatilität sichtbar zu machen
- mögliche kurzfristige Übertreibungen im Kursverlauf zu erkennen
- die technische Analyse zusammen mit RSI und gleitenden Durchschnitten zu unterstützen

*Wichtig:* Bollinger Bänder sind kein eigenständiges Kauf- oder Verkaufssignal. Sie helfen bei der Einschätzung der aktuellen Marktsituation, ersetzen aber keine fundamentale Bewertung der Aktie.
---

## 🧾 1.1 Fundamentaldaten & Kennzahlen

### Eigenkapitalrendite (ROE - Return on Equity)
* **Formel:** {Nettogewinn} / {Eigenkapital}
* **Hinweis:** Bei kapitalleichten Technologiegiganten (wie Apple) können massive Aktienrückkäufe das Eigenkapital stark verringern, wodurch die Eigenkapitalrendite mathematisch extrem steigen (teilweise > 100 %) kann. Dies zeigt eine hohe Kapitaleffizienz, sollte aber immer im Kontext von Verschuldung und Cashflow betrachtet werden.

---

*Hinweis: Diese Dokumentation wird fortlaufend ergänzt.*

### 1.3 Bollinger Bänder

Die Bollinger Bänder sind ein technischer Indikator zur Analyse von Kursbewegungen und Volatilität. Sie zeigen, wie weit sich der aktuelle Aktienkurs von seinem gleitenden Durchschnitt entfernt hat und wie stark die Kursschwankungen momentan sind.

Die Bollinger Bänder bestehen aus drei Linien:

- **Mittleres Band:** Einfacher gleitender Durchschnitt (SMA) der letzten 20 Schlusskurse.
- **Oberes Band:** SMA 20 plus zwei Standardabweichungen.
- **Unteres Band:** SMA 20 minus zwei Standardabweichungen.

#### Berechnung

Das Dashboard verwendet die klassische Berechnung der Bollinger Bänder mit einem Zeitraum von 20 Perioden und einem Faktor von 2.

```python
# Mittleres Band: SMA 20
df["BB_Middle"] = df["Close"].rolling(
    window=20
).mean()

# Standardabweichung der letzten 20 Schlusskurse
std = df["Close"].rolling(
    window=20
).std()

# Oberes und unteres Band
df["BB_Upper"] = df["BB_Middle"] + (std * 2)
df["BB_Lower"] = df["BB_Middle"] - (std * 2)
```

Die Standardabweichung wird mit der Pandas-Standardmethode berechnet (Stichproben-Standardabweichung).

#### Interpretation

- **Kurs am unteren Band:** Der Kurs befindet sich relativ weit unterhalb seines Durchschnitts. Eine mögliche technische Gegenbewegung kann beobachtet werden.
- **Kurs am oberen Band:** Der Kurs befindet sich relativ weit oberhalb seines Durchschnitts. Eine mögliche kurzfristige Überdehnung kann vorliegen.
- **Enge Bänder:** Die Volatilität ist gering. Eine Phase niedriger Schwankungsbreite kann einer stärkeren Kursbewegung vorausgehen.
- **Weite Bänder:** Die Volatilität ist hoch und die Kursschwankungen sind ausgeprägter.

#### Wichtige Hinweise

Ein Berühren oder Überschreiten der Bollinger Bänder ist kein automatisches Kauf- oder Verkaufssignal.

In starken Aufwärts- oder Abwärtstrends kann sich der Kurs über längere Zeit entlang eines äußeren Bandes bewegen. Die Bänder sollten deshalb immer zusammen mit anderen Indikatoren wie RSI, SMA 50 und SMA 200 betrachtet werden.

Die Bollinger Bänder dienen ausschließlich der technischen Analyse und stellen keine eigenständige Anlageentscheidung dar.

## ⭐ 2. So funktionieren die Scores

Das Dashboard zeigt drei Scores von **0 bis 100 Punkten**. Der Buy-&-Hold-Score trennt Unternehmensqualität und Aktienbewertung. Der Buffett-Score prüft ausgewählte Fundamentalkennzahlen anhand fester Schwellen. Der Trading-Score bewertet den Kursverlauf.

### 2.1 Buy-&-Hold-Score

Der Buy-&-Hold-Score bewertet Aktien aus Sicht einer langfristigen Anlage. Er setzt sich zu **60 % aus Unternehmensqualität** und zu **40 % aus Aktienbewertung** zusammen.

| Bereich | Kennzahl | Gewicht im Gesamtscore | Was bringt mehr Punkte? |
| --- | --- | ---: | --- |
| Qualität | Nettomarge | 25 % | Höhere Marge |
| Qualität | Eigenkapitalrendite (ROE) | 15 % | Höhere Rendite |
| Qualität | Verschuldung im Verhältnis zum Eigenkapital | 20 % | Geringere Verschuldung |
| Bewertung | Kurs-Gewinn-Verhältnis (KGV) | 30 % | Niedrigeres positives KGV |
| Bewertung | Kurs-Buchwert-Verhältnis (KBV) | 10 % | Niedrigeres positives KBV |

Jede Kennzahl erhält anhand festgelegter Stützpunkte einen Wert von 0 bis 100. Dazwischen wird linear interpoliert. Eine Nettomarge von 15 % ergibt zum Beispiel 65 Punkte für diese Kennzahl, eine Marge von 30 % ergibt 100 Punkte.

Die Bewertung verwendet bevorzugt das erwartete KGV (Forward-KGV) und greift bei Bedarf auf das historische KGV (Trailing-KGV) zurück. Fehlt das KBV, zählt das KGV innerhalb der Bewertung allein. Die Qualität erfordert mindestens zwei auswertbare Kennzahlen. Fehlt einer der beiden Teilwerte, entfällt der Gesamtscore. Liegt die Qualität unter 40 Punkten, ist der Gesamtscore auf höchstens 59 Punkte begrenzt.

### 2.2 Buffett-Score

Der Buffett-Score startet bei **40 Punkten**. Je nach Schwellenwerten für Nettomarge, Eigenkapitalrendite, Verschuldung, KGV und KBV kommen Punkte hinzu oder werden abgezogen.

Die Kennzahlen dienen als Anhaltspunkte für ein profitables, solide finanziertes Unternehmen zu einem angemessenen Preis. Ob das Unternehmen einen dauerhaften Wettbewerbsvorteil hat, lässt sich aus diesen Kennzahlen allein nicht ableiten.

### 2.3 Trading-Score

Der Trading-Score startet bei **50 Punkten**. Er bewertet das Momentum im ausgewählten Zeitraum, die Schwankungen zwischen aufeinanderfolgenden Kursbalken und die Nähe zum 52-Wochen-Hoch.

| Kriterium | Bedingung | Punkte |
| --- | --- | ---: |
| Momentum | Kursgewinn über 15 % | +25 |
| Momentum | Kursgewinn über 5 % bis einschließlich 15 % | +15 |
| Momentum | Kursverlust über 10 % | −20 |
| Volatilität | Standardabweichung der Renditen pro Kursbalken über 2,5 % | +20 |
| Volatilität | Standardabweichung der Renditen pro Kursbalken unter 1 % | −10 |
| 52-Wochen-Hoch | Weniger als 3 % unter dem Hoch, auf dem Hoch oder darüber | +15 |
| 52-Wochen-Hoch | Mehr als 30 % unter dem Hoch | −10 |

Alle übrigen Werte bringen für das jeweilige Kriterium 0 Zusatzpunkte. Bei weniger als sechs gültigen Schlusskursen gibt die Funktion 50 Punkte zurück. Hohe Volatilität bringt auch dann Pluspunkte, wenn die Schwankungen überwiegend durch fallende Kurse entstanden sind.

## 🏁 3. Vergleich & Rangliste

Der Tab **Vergleich & Rangliste** stellt alle Aktien des aktiven Dashboards im gewählten Zeitfenster nebeneinander. Alle Kurse sind in EUR umgerechnet.

Denselben Tab gibt es auch unter **Mein Portfolio**. Dort werden die eigenen Positionen im oben gewählten Zeitraum verglichen, die Rangliste zeigt zusätzlich den **Anteil** jeder Position am heutigen Depotwert der gewählten Gruppe. Als Vergleichswert dient der in der Sidebar gewählte Benchmark (Standard: MSCI World).

### 3.1 Normierte Wertentwicklung

Jede Kursreihe wird auf den Startwert **100** normiert. Ein Wert von 120 bedeutet also +20 % seit Beginn des Zeitraums, 80 bedeutet −20 %. So lassen sich Aktien mit sehr unterschiedlichen Kursen in einem Chart vergleichen.

Mit dem Schalter **Logarithmische Skala** wird die y-Achse logarithmisch dargestellt. Gleiche Abstände entsprechen dann gleichen prozentualen Veränderungen: Der Schritt von 100 auf 110 ist genauso groß wie der von 200 auf 220. Dadurch bleiben auch kleinere Kursbewegungen sichtbar, wenn eine einzelne Aktie stark gestiegen ist. Der MSCI World kann als gestrichelte Linie eingeblendet werden.

### 3.2 Top-/Flop-Filter

| Auswahl | Wirkung |
| --- | --- |
| Alle | Alle Aktien, sortiert nach Rendite (beste zuerst) |
| Top | Die N Aktien mit der höchsten Rendite im Zeitraum |
| Flop | Die N Aktien mit der niedrigsten Rendite im Zeitraum (schlechteste zuerst) |

Die Anzahl N ist einstellbar (Standard: 5). Der Filter wirkt auf den Chart und die Rangliste.

### 3.3 Kennzahlen der Rangliste

| Spalte | Bedeutung |
| --- | --- |
| Rendite % | Veränderung vom ersten zum letzten Schlusskurs im Zeitraum |
| Volatilität % p.a. | Annualisierte Standardabweichung der Renditen je Kursbalken |
| Max. Drawdown % | Größter Rückgang von einem bisherigen Höchststand bis zu einem späteren Tief im Zeitraum |
| Abstand MSCI World (pp) | Rendite der Aktie minus Rendite des MSCI World im selben Zeitraum, in Prozentpunkten |

Als Stellvertreter für den MSCI World dient der **iShares Core MSCI World UCITS ETF (EUNL.DE)**, der an der Xetra in EUR notiert. Dividenden sind in keiner Kennzahl enthalten. Die Formeln stehen in den [Grundlagen](Math.md#8-normierte-wertentwicklung).

## 💱 4. Währungsumrechnung in EUR

Alle Kurse werden in Euro angezeigt. Für Aktien in Fremdwährung lädt das Dashboard die historischen Tageskurse des Wechselkurses `EUR<Währung>=X` (z. B. `EURUSD=X`) und rechnet **jeden Kursbalken mit dem Wechselkurs seines Handelstages** um:

$$
P^{EUR}_t=\frac{P_t}{FX_t}
$$

$FX_t$ ist der Schlusskurs des Wechselkurses (Einheiten Fremdwährung je Euro) am Handelstag des Balkens. Intraday-Balken eines Tages verwenden denselben Tageskurs. Fehlt an einem Tag ein Wechselkurs (z. B. Feiertag), gilt der letzte bekannte Kurs davor.

Dadurch enthält die Rendite in EUR auch den **Währungseffekt**: Steigt eine US-Aktie in Dollar um 10 % und wird der Dollar gleichzeitig 5 % schwächer, liegt die Rendite in Euro bei etwa +4,5 %.

**Aktuelle Kennzahlen** wie Vortagesschluss, 52-Wochen-Hoch/-Tief, Dividende und Gewinn je Aktie werden mit dem aktuellen Wechselkurs umgerechnet.

**Unterwährungen:** Börsen wie London notieren in Pence (`GBp`). Kurse werden dann zuerst durch 100 geteilt und anschließend aus Pfund umgerechnet. Dividende und Gewinn je Aktie liefert Yahoo bereits in Pfund.

Kann der Wechselkurs nicht geladen werden, bleiben die Kurse in Originalwährung und werden auch so beschriftet.

## 🏦 5. Mein Depot (Buchungen)

In der Ansicht **Mein Depot** wird jede Buchung einzeln erfasst. Bestände und Kennzahlen werden immer aus den Buchungen berechnet. Alle Beträge sind in Euro, so wie sie auf der Abrechnung stehen.

**Wertpapier wählen:** Das Feld „Wertpapier aus dem Depot oder neu suchen“ listet die schon erfassten Wertpapiere; Tippen filtert die Liste. Ein neues Wertpapier sucht man über „🔎 Neues Wertpapier suchen“ und das Suchfeld darunter (Name, Ticker, ISIN oder WKN). Wurde beim ersten Kauf nach ISIN oder WKN gesucht, werden beide gespeichert und in der Liste angezeigt; bei deutschen Wertpapieren ergibt sich die eine aus der anderen (ISIN = DE000 + WKN + Prüfziffer). Danach findet man das Wertpapier in der Liste auch über ISIN oder WKN.

### 5.1 Buchungsarten

| Art | Kurswert / Brutto | Gebühren | Steuern | Quellensteuer | Wirkung |
| --- | --- | --- | --- | --- | --- |
| Kauf | Stück × Kurs | Provision, Spesen | selten (z. B. Finanztransaktionssteuer) | – | Belastung = Kurswert + Gebühren + Steuern |
| Verkauf | Stück × Kurs | Provision, Spesen | Abgeltungsteuer, Soli, Kirchensteuer | – | Gutschrift = Kurswert − Gebühren − Steuern |
| Dividende | Bruttodividende | ggf. Spesen | Abgeltungsteuer, Soli, Kirchensteuer | im Ausland einbehalten | Netto = Brutto − Quellensteuer − Steuern − Gebühren |

Ein Verkauf ist nur möglich, wenn zu seinem Datum genug Stücke im Bestand sind. Das gilt auch beim Ändern und Löschen: Ein Kauf, den ein späterer Verkauf braucht, lässt sich nicht löschen. Am selben Tag werden Käufe vor Verkäufen verrechnet.

### 5.2 Einstand und Gewinne (FIFO)

- **Einstand** eines Kaufs = Kurswert + Gebühren + Steuern (Anschaffungsnebenkosten).
- Bei einem Verkauf werden die **zuerst gekauften Stücke zuerst** verkauft (FIFO), so wie auch das Finanzamt rechnet. Der Einstand der verkauften Stücke wird anteilig aus diesen Käufen genommen.
- Ein **Split** oder eine **Zusammenlegung** ändert nur die Stückzahl jedes Kaufs, nicht seinen Einstand. Er gilt ab Beginn des Buchungstages. Für den Verlauf wird der frühere Bestand in heutige Stücke umgerechnet, weil Yahoo auch die alten Kurse so angibt.
- **Realisierter Gewinn** = Kurswert des Verkaufs − Verkaufsgebühren − Einstand der verkauften Stücke. Er ist **vor Steuern** angegeben, die Steuern werden getrennt summiert.
- **Kursgewinn offen** = aktueller Kurswert − Einstand der noch gehaltenen Stücke.

Beispiel: Kauf 10 Stück für 1.000 € und 10 Stück für 2.000 €, dann Verkauf von 15 Stück für 3.000 € mit 10 € Gebühren. Verkauft werden 10 Stück aus dem ersten Kauf (1.000 €) und 5 aus dem zweiten (1.000 €). Realisierter Gewinn: 3.000 € − 10 € − 2.000 € = 990 €. Im Bestand bleiben 5 Stück mit 1.000 € Einstand.

### 5.3 Dividenden & Kosten pro Jahr

Der Tab **💶 Dividenden & Kosten** summiert die Buchungen nach Buchungsjahr. „Alle Jahre“ zeigt ein Balkendiagramm der Dividenden pro Jahr und eine Jahrestabelle; bei einem einzelnen Jahr gibt es das Diagramm und die Tabelle pro Monat. Darunter steht immer die Aufteilung pro Wertpapier, auch für verkaufte Wertpapiere. Das Diagramm lässt sich zwischen netto und brutto umschalten.

| Spalte | Inhalt |
| --- | --- |
| Div. brutto | Bruttodividenden |
| Steuern Div. | Steuern und Quellensteuer auf Dividenden |
| Gebühren Div. | Gebühren auf Dividenden |
| Div. netto | Brutto − Steuern Div. − Gebühren Div. |
| Gebühren Handel | Ordergebühren bei Kauf und Verkauf |
| Steuern Handel | Steuern bei Kauf und Verkauf, meist Abgeltungsteuer auf Verkaufsgewinne |

Kontobuchungen ohne Wertpapier (z. B. Depotgebühren, Vorabpauschale, Steuererstattungen) kennt das Dashboard nicht, sie fehlen in diesen Summen.

### 5.4 Speicherung

Die Daten liegen in der SQLite-Datenbank `config/depot.db` (nur lokal, nicht in Git). Wertpapiere bleiben erhalten, auch wenn alle Stücke verkauft sind, damit ihre Dividenden und Gewinne erhalten bleiben. Ein Wertpapier lässt sich erst löschen, wenn es keine Buchungen mehr hat.

Die Datenbank hat eine Versionsnummer. Kommen später neue Tabellen oder Felder dazu, wird sie beim nächsten Start automatisch erweitert, ohne dass vorhandene Buchungen verloren gehen.


### 5.5 Sparpläne automatisch buchen

Beim Öffnen des Dashboards werden fällige Sparplan-Ausführungen gebucht, am Ausführungstag ab 15:00 Uhr deutscher Zeit. Ein Hinweis oben auf der Seite nennt jede Buchung mit Stück und Kurs.

- **Kurs:** letzter gehandelter Kurs bis 15:00 Uhr, umgerechnet in Euro. Yahoo liefert Kurse verspätet; fehlt der Kurs noch, folgt der nächste Versuch nach 5 Minuten bzw. beim nächsten Öffnen. Gibt es für den Tag keinen Kurs um 15:00 Uhr (z. B. bei Terminen, die Jahre zurückliegen, oder US-Börsen, die erst um 15:30 Uhr öffnen), zählt ab dem Folgetag der Schlusskurs.
- **Kein Handel am Termin:** Es gilt der nächste Handelstag.
- **Stück** = Sparrate / Kurs. Die Gebühren kommen aus dem Sparplan.
- **Keine Doppelbuchung:** Gibt es im Monat des Termins (oder in den 7 Tagen danach) schon einen Kauf des Wertpapiers, wird nicht automatisch gebucht. Käufe aus einem anderen Sparplan zählen dabei nicht. Der Termin bleibt im Tab „🔁 Sparpläne“ stehen und lässt sich von Hand buchen oder überspringen.
- **Von Hand buchen** geht weiterhin. Solange der Tab „🔁 Sparpläne“ offen ist, bucht die Automatik nichts.

Abschalten: **⚙️ Einstellungen** → „Fällige Sparpläne automatisch buchen“.

## 💼 6. Mein Portfolio

### 6.1 Depotwert in EUR mit Benchmark

Im Tab **Depot-Chart & Analyse** zeigt die Ansicht „💶 Depotwert in EUR“ den Verlauf des Depots in Euro. Mit dem Häkchen „… einblenden“ läuft der in der Sidebar gewählte Benchmark (z. B. MSCI World) als zweite Linie mit.

Damit beide Linien vergleichbar sind, wird der Benchmark auf den **Depotwert am Starttag** normiert:

$$
\text{Benchmark}_t^{\text{EUR}} = \text{Depotwert}_{\text{Start}} \cdot \frac{\text{Kurs Benchmark}_t}{\text{Kurs Benchmark}_{\text{Start}}}
$$

Die orange Linie zeigt also: **So viel wäre das Depot heute wert, wenn derselbe Betrag am Starttag im Benchmark angelegt worden wäre.** Liegt die blaue Fläche darüber, hat das Depot besser abgeschnitten. Unter dem Chart steht die Differenz in Euro.

Der Vergleich gilt immer für die Auswahl oben bei „Auswertung für“: Bei **Core** oder **Nicht-Core** startet der Benchmark mit dem Wert dieser Gruppe. Wie bei der Depotlinie gilt: gerechnet wird mit den heutigen Stückzahlen, Käufe und Verkäufe in der Vergangenheit sind nicht berücksichtigt.

### 6.2 Korrelationsmatrix

Im Tab **Diversifikation** zeigt der Bereich „🔗 Korrelationsmatrix der Tagesrenditen“, wie ähnlich sich die Positionen bewegen.

**Was wird gerechnet?** Für jede Position werden die täglichen Renditen in EUR im gewählten Zeitraum bestimmt (Kurs heute / Kurs gestern − 1). Für jedes Paar von Positionen wird daraus der Korrelationskoeffizient nach Pearson berechnet. Ein Paar braucht dafür mindestens 20 gemeinsame Handelstage.

$$
\rho_{A,B} = \frac{\operatorname{Kov}(r_A, r_B)}{\sigma_A \cdot \sigma_B}
$$

**Was zeigt die Matrix?** Jede Zelle ist ein Paar, Zeilen und Spalten sind die Positionen. Die Diagonale ist immer 1 (jede Position mit sich selbst), die Matrix ist spiegelbildlich.

| Wert | Farbe | Bedeutung |
| --- | --- | --- |
| nahe +1 | dunkelrot | Die beiden bewegen sich fast immer gleich: steigt die eine, steigt meist auch die andere. |
| um 0 | weiß | Die Tagesbewegungen hängen kaum zusammen. |
| negativ | blau | Gegenläufig: fällt die eine, steigt eher die andere (bei Aktien selten). |

**Was kann man daraus erkennen?**

- **Klumpenrisiko:** Rote Blöcke zeigen Positionen, die sich gegenseitig kaum absichern, z. B. mehrere Tech- oder Halbleiterwerte. Fällt der Sektor, fallen alle zusammen.
- **Doppelte Positionen:** Werte über etwa 0,9 deuten auf fast dasselbe Investment hin, z. B. zwei ETFs auf den gleichen Index oder ein ETF und seine größten Einzelwerte.
- **Diversifikation:** Positionen mit niedriger Korrelation zum Rest glätten die Schwankungen des Depots. Das Depot schwankt dann weniger als der Durchschnitt seiner Positionen.
- **Ø Korrelation:** Die Kennzahl darüber ist der Mittelwert aller Paare. Unter 0,4 gilt das Depot als gut gestreut, über 0,6 bewegen sich die Positionen sehr ähnlich. Daraus entstehen auch die Hinweise im Tab.

**Grenzen:**

- Korrelation sagt nichts über die **Höhe** der Rendite oder Schwankung: Zwei Aktien können stark korreliert sein, obwohl eine doppelt so stark schwankt.
- Sie ändert sich mit der Zeit. In **Krisen steigen Korrelationen** meist stark an, die Streuung hilft dann weniger als die Matrix in ruhigen Zeiten zeigt. Ein längerer Zeitraum gibt ein stabileres Bild.
- Weil in EUR gerechnet wird, steckt auch der **Währungseffekt** drin: Zwei US-Aktien wirken durch den gemeinsamen Dollarkurs etwas ähnlicher.
- Börsen mit **unterschiedlichen Handelszeiten** (z. B. Frankfurt und New York) haben verschobene Schlusskurse. Die Korrelation zwischen ihnen wird dadurch eher unterschätzt.
