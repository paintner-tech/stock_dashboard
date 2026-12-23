"""Automatische Buchung fälliger Sparpläne zum Kurs um 15:00 Uhr (deutsche Zeit).

Beim Öffnen des Dashboards bucht automatisch_buchen() jede fällige Ausführung,
deren Ausführungszeit vorbei ist. Fällt der Termin auf einen Tag ohne Handel,
gilt der nächste Handelstag.

Kurs: letzter gehandelter Kurs bis 15:00 Uhr aus den Innertageskursen von Yahoo
(5-Minuten-Kurse für etwa 60 Tage, Stundenkurse für etwa zwei Jahre). Gibt es
für den Tag keinen, zählt der Schlusskurs, sobald der Tag vorbei ist.

Nicht automatisch gebucht wird, wenn es im Monat der Ausführung schon einen Kauf
gibt (schon_gekauft). Solche Termine bleiben fällig und lassen sich von Hand
buchen oder überspringen.

Dieses Modul kommt ohne Streamlit aus; die Abruffunktionen lassen sich für
Tests ersetzen (siehe tests/test_sparplan_auto.py).
"""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

import depot_db as db
import kurs_cache as kc
from portfolio_analysis import convert_close_to_eur, normalize_currency

ZONE = ZoneInfo("Europe/Berlin")
UHRZEIT = time(15, 0)
VERZUG = timedelta(minutes=30)   # Yahoo liefert Börsenkurse bis zu 15 Minuten verspätet
SUCHTAGE = 7                     # so viele Tage ab dem Termin wird ein Handelstag gesucht
KURS_15_UHR = "Kurs 15:00 Uhr"
SCHLUSSKURS = "Schlusskurs"


def jetzt_berlin():
    return datetime.now(ZONE)


def yahoo_innertags(ticker, soll, heute):
    """Innertageskurse ab dem Termin. Rückgabe: (Series, Balkenlänge, Währung).

    Der Index der Series ist der Beginn des Balkens, der Wert sein Schlusskurs.
    """
    alter = (heute - soll).days
    if alter > 720:
        return pd.Series(dtype=float), timedelta(0), None
    intervall, laenge = ("5m", timedelta(minutes=5)) if alter <= 55 else ("1h", timedelta(hours=1))
    import yfinance as yf  # erst hier, damit Tests ohne Netz auskommen

    t = yf.Ticker(ticker)
    ende = min(soll + timedelta(days=SUCHTAGE), heute + timedelta(days=1))
    hist = t.history(start=soll.isoformat(), end=ende.isoformat(), interval=intervall, auto_adjust=False)
    if hist is None or hist.empty or "Close" not in hist:
        return pd.Series(dtype=float), laenge, None
    try:
        waehrung = (t.history_metadata or {}).get("currency")
    except Exception:
        waehrung = None
    return hist["Close"], laenge, waehrung


def kurs_um_15(kurse, laenge, soll, jetzt):
    """Kurs um 15:00 Uhr am ersten Handelstag ab soll.

    Rückgabe: (Handelstag, Kurs). Handelstag None: keine Innertageskurse.
    Kurs None: an dem Tag (noch) kein Kurs bis 15:00 Uhr.
    """
    kurse = kurse.dropna()
    if kurse.empty:
        return None, None
    kurse = kurse.copy()
    kurse.index = pd.DatetimeIndex(kurse.index).tz_convert(ZONE)
    kurse = kurse[kurse.index.date >= soll].sort_index()
    if kurse.empty:
        return None, None
    tag = kurse.index[0].date()
    am_tag = kurse[kurse.index.date == tag]
    grenze = datetime.combine(tag, UHRZEIT, ZONE)
    # Liegt noch kein Balken ab 15:00 vor, können wegen der Verzögerung Kurse fehlen
    if am_tag.index[-1] < grenze and jetzt < grenze + VERZUG:
        return tag, None
    bis = am_tag[am_tag.index + laenge <= grenze]
    return tag, float(bis.iloc[-1]) if not bis.empty else None


def _monat(tag):
    return str(tag)[:7]


def schon_gekauft(conn, f):
    """True, wenn es für den Monat der Ausführung schon einen Kauf gibt.

    Käufe aus Sparplänen zählen nur für ihren eigenen Plan und den Monat ihres
    Termins. Alle anderen Käufe des Wertpapiers (von Hand erfasst, importiert)
    zählen im Monat des Termins und in den Tagen danach.
    """
    soll = date.fromisoformat(f["soll_datum"])
    eigene = conn.execute(
        "SELECT 1 FROM sparplan_ausfuehrungen WHERE sparplan_id = ? AND status = ? "
        "AND substr(soll_datum, 1, 7) = ?", (f["sparplan_id"], db.GEBUCHT, _monat(soll))).fetchone()
    if eigene:
        return True
    andere = conn.execute(
        "SELECT 1 FROM buchungen b WHERE b.wertpapier_id = ? AND b.art = ? "
        "AND (substr(b.datum, 1, 7) = ? OR b.datum BETWEEN ? AND ?) "
        "AND NOT EXISTS (SELECT 1 FROM sparplan_ausfuehrungen a WHERE a.buchung_id = b.id)",
        (f["wertpapier_id"], db.KAUF, _monat(soll), soll.isoformat(),
         (soll + timedelta(days=SUCHTAGE)).isoformat())).fetchone()
    return andere is not None


def offene(conn, jetzt=None):
    """Fällige Ausführungen, die jetzt automatisch gebucht werden dürfen."""
    jetzt = jetzt or jetzt_berlin()
    bis = jetzt.date() if jetzt.time() >= UHRZEIT else jetzt.date() - timedelta(days=1)
    return [f for f in db.faellige_ausfuehrungen(conn, bis) if not schon_gekauft(conn, f)]


def _in_eur(conn, tag, kurs, waehrung, holen_tage):
    """Rechnet einen Kurs mit dem Wechselkurs des Tages in EUR um (None: nicht möglich)."""
    iso, _ = normalize_currency(waehrung)
    if iso is None:
        return None
    fx = None
    if iso != "EUR":
        ticker = kc.fx_ticker(iso)
        roh, _ = kc.roh_laden(conn, {ticker: tag - timedelta(days=10)}, 60, holen=holen_tage)
        fx = roh[ticker][0]
    try:
        return float(convert_close_to_eur(pd.Series([kurs], index=[pd.Timestamp(tag)]), waehrung, fx).iloc[0])
    except ValueError:
        return None


def _schlusskurse(conn, faellig, holen_tage):
    """Frische Schlusskurse in EUR je Ticker; Ticker mit fehlgeschlagenem Abruf fehlen."""
    bedarf = {}
    for f in faellig:
        bedarf[f["ticker"]] = min(bedarf.get(f["ticker"], f["soll_datum"]), f["soll_datum"])
    if not bedarf:
        return {}
    # erzwingen: Ein gespeicherter Kurs kann noch von vor Börsenschluss stammen
    kurse, fehler = kc.kurse_laden(conn, bedarf, 60, erzwingen=True, holen=holen_tage)
    return {t: k for t, k in kurse.items() if k is not None and t not in fehler}


def _schlusskurs(kurse, soll, heute):
    """(Tag, Schlusskurs) am ersten abgeschlossenen Handelstag ab soll oder (None, None)."""
    if kurse is None:
        return None, None
    kurse = kurse.dropna()
    ab = kurse[(kurse.index >= pd.Timestamp(soll))
               & (kurse.index < pd.Timestamp(soll + timedelta(days=SUCHTAGE)))]
    if ab.empty or ab.index[0].date() >= heute:
        return None, None
    return ab.index[0].date(), float(ab.iloc[0])


def automatisch_buchen(conn, jetzt=None, holen=yahoo_innertags, holen_tage=kc.yahoo_holen):
    """Bucht alle fälligen Ausführungen, für die es einen Kurs gibt.

    Rückgabe: Liste von dicts (name, ticker, soll_datum, datum, betrag, stueck,
    kurs, quelle, buchung_id). Was sich nicht buchen lässt, bleibt fällig.
    """
    jetzt = jetzt or jetzt_berlin()
    faellig = offene(conn, jetzt)
    if not faellig:
        return []
    heute = jetzt.date()

    def innertags(auftrag):
        try:
            return auftrag, holen(auftrag[0], auftrag[1], heute)
        except Exception as exc:  # Netz, unbekannter Ticker, ...
            return auftrag, exc

    auftraege = sorted({(f["ticker"], date.fromisoformat(f["soll_datum"])) for f in faellig})
    with ThreadPoolExecutor(max_workers=min(kc.PARALLEL, len(auftraege))) as pool:
        antworten = dict(pool.map(innertags, auftraege))

    vorschlaege, ohne = [], []
    for f in faellig:
        soll = date.fromisoformat(f["soll_datum"])
        antwort = antworten[(f["ticker"], soll)]
        if isinstance(antwort, Exception):
            continue  # Abruf fehlgeschlagen: später noch einmal versuchen
        kurse, laenge, waehrung = antwort
        tag, kurs = kurs_um_15(kurse, laenge, soll, jetzt)
        if kurs is not None:
            kurs = _in_eur(conn, tag, kurs, waehrung, holen_tage)
        if kurs:
            vorschlaege.append((f, tag, kurs, KURS_15_UHR))
        elif tag is None or tag < heute:
            ohne.append(f)
    schluss = _schlusskurse(conn, ohne, holen_tage)
    for f in ohne:
        tag, kurs = _schlusskurs(schluss.get(f["ticker"]), date.fromisoformat(f["soll_datum"]), heute)
        if kurs:
            vorschlaege.append((f, tag, kurs, SCHLUSSKURS))

    gebucht = []
    for f, tag, kurs, quelle in sorted(vorschlaege, key=lambda v: (v[0]["soll_datum"], v[0]["name"])):
        # Noch einmal prüfen: Der Abruf dauert, inzwischen kann von Hand gebucht worden sein
        if schon_gekauft(conn, f):
            continue
        # Yahoo rechnet Kurse vor einem Split auf heutige Stücke um
        kurs *= db.split_faktor_nach(db.buchungen(conn, f["wertpapier_id"]), f["wertpapier_id"], tag)
        stueck = round(f["betrag"] / kurs, 6)
        try:
            bid = db.sparplan_ausfuehren(conn, f["sparplan_id"], f["soll_datum"], tag, stueck,
                                         f["betrag"], f["gebuehren"],
                                         notiz=f"{db.SPARPLAN_NOTIZ} (automatisch, {quelle})")
        except (db.BuchungsFehler, sqlite3.IntegrityError):
            continue  # z. B. gleichzeitig in einem zweiten Browserfenster gebucht
        gebucht.append({"name": f["name"], "ticker": f["ticker"], "soll_datum": f["soll_datum"],
                        "datum": tag.isoformat(), "betrag": f["betrag"], "stueck": stueck,
                        "kurs": kurs, "quelle": quelle, "buchung_id": bid})
    return gebucht
