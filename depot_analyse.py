"""Kennzahlen für "Mein Depot": interner Zinsfuß, Performance und Drawdown.

Alles wird aus den Buchungen (depot_db.buchungen) und Tageskursen in EUR
berechnet. Dieses Modul kommt ohne Streamlit aus und lässt sich einzeln
testen (siehe tests/test_depot_analyse.py).

Begriffe
--------
Zahlungsströme aus Sicht des Anlegers:
    Kauf      -(Kurswert + Gebühren + Steuern)
    Verkauf   +(Kurswert - Gebühren - Steuern)
    Dividende +Netto (Brutto - Steuern - Quellensteuer - Gebühren)
    Heute     +aktueller Depotwert (nur beim internen Zinsfuß)

Interner Zinsfuß (IZF, XIRR): der Jahreszins, mit dem alle Zahlungen auf
heute abgezinst zusammen 0 ergeben. Er berücksichtigt, wann wie viel Geld
investiert war, und ist damit die persönliche Rendite.

Performance (TWR, zeitgewichtet): Tagesrenditen des Depots, bei denen Käufe,
Verkäufe und Dividenden herausgerechnet sind, aneinandergereiht. Sie zeigt,
wie gut die Anlagen selbst gelaufen sind, unabhängig davon, wann Geld
hinzukam (z. B. durch einen Sparplan). Der maximale Drawdown wird auf diesem
Index berechnet, damit Zukäufe einen Kurseinbruch nicht verdecken.
"""

from datetime import date
from math import sqrt

import pandas as pd

from depot_db import DIVIDENDE, KAUF, VERKAUF, netto_dividende

TRADING_DAYS = 252


# ---------------------------------------------------------------------------
# Zahlungsströme und interner Zinsfuß
# ---------------------------------------------------------------------------

def zahlung(b):
    """Zahlung einer Buchung aus Sicht des Anlegers (negativ = Geld ins Depot)."""
    if b["art"] == KAUF:
        return -(b["betrag"] + b["gebuehren"] + b["steuern"])
    if b["art"] == VERKAUF:
        return b["betrag"] - b["gebuehren"] - b["steuern"]
    return netto_dividende(b)


def zahlungen(buchungen, endwert=None, stichtag=None):
    """Liste (Datum, Betrag) aller Buchungen, optional mit dem Endwert am Stichtag."""
    fluesse = [(date.fromisoformat(b["datum"]), zahlung(b)) for b in buchungen]
    if endwert:
        fluesse.append((stichtag or date.today(), float(endwert)))
    return fluesse


def _barwert(fluesse, zins, t0):
    return sum(betrag / (1 + zins) ** ((d - t0).days / 365.0) for d, betrag in fluesse)


def xirr(fluesse):
    """Interner Zinsfuß p.a. als Dezimalzahl (0.07 = 7 %) oder None.

    fluesse: Liste (Datum, Betrag). Nötig sind mindestens eine negative und eine
    positive Zahlung an verschiedenen Tagen. Gelöst wird per Bisektion, die
    immer konvergiert, sobald ein Vorzeichenwechsel gefunden ist.
    """
    fluesse = [(d, float(b)) for d, b in fluesse if b]
    if not fluesse:
        return None
    if not any(b < 0 for _, b in fluesse) or not any(b > 0 for _, b in fluesse):
        return None
    t0 = min(d for d, _ in fluesse)
    if max(d for d, _ in fluesse) == t0:
        return None

    unten, oben = -0.9999, 1.0
    f_unten = _barwert(fluesse, unten, t0)
    f_oben = _barwert(fluesse, oben, t0)
    while f_unten * f_oben > 0 and oben < 1e6:
        oben *= 4
        f_oben = _barwert(fluesse, oben, t0)
    if f_unten * f_oben > 0:
        return None
    for _ in range(200):
        mitte = (unten + oben) / 2
        f_mitte = _barwert(fluesse, mitte, t0)
        if abs(f_mitte) < 1e-9 or oben - unten < 1e-10:
            return mitte
        if f_unten * f_mitte < 0:
            oben, f_oben = mitte, f_mitte
        else:
            unten, f_unten = mitte, f_mitte
    return (unten + oben) / 2


def gesamtgewinn(buchungen, endwert):
    """Gewinn in EUR: Endwert plus alle Rückflüsse minus alles Investierte."""
    return float(endwert or 0) + sum(zahlung(b) for b in buchungen)


# ---------------------------------------------------------------------------
# Verlauf des Depots
# ---------------------------------------------------------------------------

def _stueck_aenderung(b):
    if b["art"] == KAUF:
        return b["stueck"]
    if b["art"] == VERKAUF:
        return -b["stueck"]
    return 0.0


def depot_verlauf(buchungen, kurse, bis=None):
    """Täglicher Verlauf von Depotwert, Investiertem und Performance.

    buchungen: Liste wie aus depot_db.buchungen.
    kurse:     dict wertpapier_id -> pd.Series mit Schlusskursen in EUR
               (Index: Tage ohne Zeitzone). Wertpapiere ohne Kurse werden
               mitsamt ihren Buchungen weggelassen.
    bis:       letzter Tag (Standard: letzter Kurs).

    Rückgabe: DataFrame je Tag mit den Spalten
        wert        Depotwert zum Schlusskurs
        fluss       Zufluss an diesem Tag (Käufe - Verkäufe - Dividenden netto)
        investiert  Summe Käufe minus Verkäufe bis zu diesem Tag
        rendite     Tagesrendite (zeitgewichtet, Zuflüsse herausgerechnet)
        index       Performance-Index, Start = 100
        drawdown    Abstand des Index zum bisherigen Höchststand in %
    Leer, wenn keine Daten vorliegen.
    """
    kurse = {wp: s.dropna() for wp, s in kurse.items() if s is not None and not s.dropna().empty}
    buchungen = [b for b in buchungen if b["wertpapier_id"] in kurse]
    if not buchungen:
        return pd.DataFrame()

    tage_buchung = pd.to_datetime([b["datum"] for b in buchungen])
    start = tage_buchung.min()
    ende = pd.Timestamp(bis) if bis is not None else max(s.index.max() for s in kurse.values())
    ende = max(ende, tage_buchung.max())
    tage = pd.DatetimeIndex(sorted(set(tage_buchung) | {
        t for s in kurse.values() for t in s.index if start <= t <= ende}))

    # Kurse: letzter bekannter Kurs, vor dem ersten Kurs der erste
    preise = pd.DataFrame({wp: s.reindex(s.index.union(tage)).sort_index().ffill().bfill()
                           .reindex(tage) for wp, s in kurse.items()})

    aenderung = pd.DataFrame(0.0, index=tage, columns=preise.columns)
    fluss = pd.Series(0.0, index=tage)
    investiert = pd.Series(0.0, index=tage)
    for b in buchungen:
        tag = pd.Timestamp(b["datum"])
        aenderung.loc[tag, b["wertpapier_id"]] += _stueck_aenderung(b)
        fluss.loc[tag] -= zahlung(b)
        if b["art"] != DIVIDENDE:
            investiert.loc[tag] -= zahlung(b)
    bestand = aenderung.cumsum().clip(lower=0)
    wert = (bestand * preise).sum(axis=1)

    # Tagesrendite wie in Portfolio Performance (TTWROR): Zuflüsse zählen ab
    # Tagesbeginn, Abflüsse bis Tagesende. Rendite = (Wert + Abfluss) / (Vortag + Zufluss) - 1
    vorher = wert.shift(1).fillna(0.0)
    nenner = vorher + fluss.clip(lower=0)
    rendite = ((wert - vorher - fluss) / nenner.where(nenner > 1e-9)).fillna(0.0)
    index = 100 * (1 + rendite).cumprod()

    return pd.DataFrame({
        "wert": wert, "fluss": fluss, "investiert": investiert.cumsum(), "rendite": rendite,
        # Startwert 100 (das eingezahlte Geld) zählt als erster Höchststand
        "index": index, "drawdown": (index / index.cummax().clip(lower=100) - 1) * 100,
    })


def kennzahlen(verlauf):
    """Kennzahlen aus depot_verlauf.

    Rückgabe: dict mit performance (% gesamt), performance_pa (% p.a., ab
    einem Jahr), volatilitaet (% p.a.), max_drawdown (%), max_drawdown_von,
    max_drawdown_bis (Hoch und Tief), drawdown_aktuell (%), bester_tag,
    schlechtester_tag (%). Fehlende Werte sind None.
    """
    ergebnis = dict.fromkeys(("performance", "performance_pa", "volatilitaet", "max_drawdown",
                              "max_drawdown_von", "max_drawdown_bis", "drawdown_aktuell",
                              "bester_tag", "schlechtester_tag"))
    if verlauf is None or len(verlauf) < 2:
        return ergebnis
    index = verlauf["index"]
    ergebnis["performance"] = (index.iloc[-1] / 100 - 1) * 100
    tage = (index.index[-1] - index.index[0]).days
    if tage >= 350:
        ergebnis["performance_pa"] = ((index.iloc[-1] / 100) ** (365.25 / tage) - 1) * 100

    # Nur Börsentage mit Bestand (Wochenend-Buchungen hätten Rendite 0)
    renditen = verlauf["rendite"][(verlauf["wert"].shift(1) > 0) & (verlauf.index.day_of_week < 5)]
    if len(renditen) >= 2:
        ergebnis["volatilitaet"] = renditen.std() * sqrt(TRADING_DAYS) * 100
        ergebnis["bester_tag"] = renditen.max() * 100
        ergebnis["schlechtester_tag"] = renditen.min() * 100

    dd = verlauf["drawdown"]
    tief = dd.idxmin()
    ergebnis["max_drawdown"] = float(dd.min())
    ergebnis["max_drawdown_bis"] = tief
    ergebnis["max_drawdown_von"] = (index.loc[:tief].idxmax() if index.loc[:tief].max() >= 100
                                    else index.index[0])
    ergebnis["drawdown_aktuell"] = float(dd.iloc[-1])
    return ergebnis


def rendite_pro_jahr(verlauf):
    """Performance (TWR) je Kalenderjahr in %: Series Jahr -> Prozent."""
    if verlauf is None or verlauf.empty:
        return pd.Series(dtype=float)
    faktor = (1 + verlauf["rendite"]).groupby(verlauf.index.year).prod()
    return (faktor - 1) * 100


def drawdown_phasen(verlauf, anzahl=5):
    """Die größten Rückgänge des Performance-Index.

    Rückgabe: Liste von dicts (hoch, tief, erholt oder None, drawdown in %,
    tage_bis_tief, tage_bis_erholt oder None), nach Tiefe sortiert.
    """
    if verlauf is None or verlauf.empty:
        return []
    index, dd = verlauf["index"], verlauf["drawdown"]
    phasen, hoch, tief = [], None, None
    for tag, wert in dd.items():
        if wert < 0:
            if hoch is None:
                hoch = index.loc[:tag].idxmax() if index.loc[:tag].max() >= 100 else index.index[0]
                tief = tag
            elif wert < dd.loc[tief]:
                tief = tag
        elif hoch is not None:
            phasen.append((hoch, tief, tag))
            hoch = tief = None
    if hoch is not None:
        phasen.append((hoch, tief, None))
    ergebnis = [{
        "hoch": h, "tief": t, "erholt": e, "drawdown": float(dd.loc[t]),
        "tage_bis_tief": (t - h).days, "tage_bis_erholt": (e - h).days if e is not None else None,
    } for h, t, e in phasen]
    ergebnis.sort(key=lambda p: p["drawdown"])
    return [p for p in ergebnis if p["drawdown"] < -0.5][:anzahl]


def naechster_handelstag(tag):
    """Samstag/Sonntag -> folgender Montag, sonst der Tag selbst."""
    tag = pd.Timestamp(tag)
    return (tag + pd.Timedelta(days=7 - tag.day_of_week)).date() if tag.day_of_week >= 5 else tag.date()


def kurs_am(kurse, tag):
    """Schlusskurs am ersten Handelstag ab tag. Ohne Kurs ab tag: der letzte davor.

    Rückgabe: (Datum, Kurs) oder (None, None).
    """
    if kurse is None:
        return None, None
    kurse = kurse.dropna()
    if kurse.empty:
        return None, None
    tag = pd.Timestamp(tag)
    ab = kurse[kurse.index >= tag]
    if not ab.empty:
        return ab.index[0].date(), float(ab.iloc[0])
    return kurse.index[-1].date(), float(kurse.iloc[-1])

