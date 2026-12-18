"""Tageskurse für "Mein Depot", zwischengespeichert in config/depot.db.

Ablauf von kurse_laden():
1. Für jeden Ticker prüfen, ob die gespeicherten Kurse reichen: weit genug
   zurück und jünger als die eingestellte Zeit (Einstellung
   kurse_max_alter_minuten).
2. Fehlende oder veraltete Ticker gleichzeitig bei Yahoo abrufen. Liegen
   schon Kurse vor, werden nur die letzten Tage nachgeladen.
3. Ändern sich dabei schon gespeicherte Kurse deutlich (z. B. nach einem
   Aktiensplit, Yahoo rechnet dann die Vergangenheit um), wird der ganze
   Verlauf neu geholt.
4. Wechselkurse (EURUSD=X usw.) laufen über denselben Speicher, danach wird
   tagesgenau in EUR umgerechnet.

Gespeichert wird der Schlusskurs in Originalwährung, nicht um Dividenden
bereinigt (auto_adjust=False): Dividenden stehen im Depot als eigene
Buchungen und dürfen nicht doppelt zählen. Splits sind eingerechnet.

Dieses Modul kommt ohne Streamlit aus; die Abruffunktion lässt sich für
Tests ersetzen (siehe tests/test_kurs_cache.py).
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import pandas as pd

from portfolio_analysis import convert_close_to_eur, normalize_currency, to_daily_index

PARALLEL = 8               # gleichzeitige Abrufe bei Yahoo
NACHLAUF_TAGE = 7          # beim Nachladen so viele Tage vor dem letzten Kurs beginnen
SPLIT_SCHWELLE = 0.02      # weicht ein gespeicherter Kurs um mehr ab: alles neu holen


def fx_ticker(iso):
    return f"EUR{iso}=X"


def yahoo_holen(ticker, start):
    """Schlusskurse ab start von Yahoo. Rückgabe: (Series, Währung laut Yahoo)."""
    import yfinance as yf  # erst hier, damit Tests ohne Netz auskommen

    t = yf.Ticker(ticker)
    hist = t.history(start=pd.Timestamp(start).strftime("%Y-%m-%d"), interval="1d", auto_adjust=False)
    if hist is None or hist.empty or "Close" not in hist:
        return pd.Series(dtype=float), None
    try:
        waehrung = (t.history_metadata or {}).get("currency")
    except Exception:
        waehrung = None
    return to_daily_index(hist["Close"].dropna()), waehrung


# ---------------------------------------------------------------------------
# Speicher
# ---------------------------------------------------------------------------

def _abruf(conn, ticker):
    row = conn.execute("SELECT * FROM kurs_abrufe WHERE ticker = ?", (ticker,)).fetchone()
    return dict(row) if row else None


def gespeichert(conn, ticker):
    """Gespeicherte Schlusskurse eines Tickers (Originalwährung) als Series."""
    rows = conn.execute("SELECT datum, kurs FROM kurse WHERE ticker = ? ORDER BY datum",
                        (ticker,)).fetchall()
    if not rows:
        return pd.Series(dtype=float)
    return pd.Series([r["kurs"] for r in rows], index=pd.to_datetime([r["datum"] for r in rows]))


def _schreiben(conn, ticker, kurse, waehrung, von, ganz, jetzt):
    """Speichert Kurse. ganz=True ersetzt alle Kurse des Tickers."""
    with conn:
        if ganz:
            conn.execute("DELETE FROM kurse WHERE ticker = ?", (ticker,))
        conn.executemany("INSERT OR REPLACE INTO kurse (ticker, datum, kurs) VALUES (?, ?, ?)",
                         [(ticker, d.strftime("%Y-%m-%d"), float(k)) for d, k in kurse.items()])
        alt = _abruf(conn, ticker)
        if not ganz and alt:
            von = min(von, alt["von"])
            waehrung = waehrung or alt["waehrung"]
        conn.execute("INSERT OR REPLACE INTO kurs_abrufe (ticker, waehrung, von, abgerufen) "
                     "VALUES (?, ?, ?, ?)", (ticker, waehrung, von, jetzt.isoformat(timespec="seconds")))


def letzter_abruf(conn, tickers):
    """Ältester Abrufzeitpunkt unter den Tickern (datetime) oder None."""
    zeiten = []
    for t in tickers:
        a = _abruf(conn, t)
        if a:
            zeiten.append(datetime.fromisoformat(a["abgerufen"]))
    return min(zeiten) if zeiten else None


def statistik(conn):
    """Anzahl Ticker und Tageskurse im Speicher, jüngster Abruf."""
    anzahl = conn.execute("SELECT COUNT(*) FROM kurs_abrufe").fetchone()[0]
    kurse = conn.execute("SELECT COUNT(*) FROM kurse").fetchone()[0]
    letzter = conn.execute("SELECT MAX(abgerufen) FROM kurs_abrufe").fetchone()[0]
    return {"ticker": anzahl, "kurse": kurse,
            "letzter_abruf": datetime.fromisoformat(letzter) if letzter else None}


def als_veraltet_markieren(conn):
    """Alle Kurse beim nächsten Laden neu abrufen (Kurse bleiben gespeichert)."""
    with conn:
        conn.execute("UPDATE kurs_abrufe SET abgerufen = '1970-01-01T00:00:00'")


def leeren(conn):
    """Löscht alle gespeicherten Kurse."""
    with conn:
        conn.execute("DELETE FROM kurse")
        conn.execute("DELETE FROM kurs_abrufe")


# ---------------------------------------------------------------------------
# Laden
# ---------------------------------------------------------------------------

def _plan(conn, bedarf, max_alter_minuten, erzwingen, jetzt):
    """Welche Ticker ab wann abgerufen werden: dict ticker -> (start, ganz)."""
    plan = {}
    grenze = jetzt - timedelta(minutes=max_alter_minuten)
    for ticker, ab in bedarf.items():
        ab = pd.Timestamp(ab).strftime("%Y-%m-%d")
        a = _abruf(conn, ticker)
        if a is None or a["von"] > ab:
            plan[ticker] = (ab, True)
            continue
        if not erzwingen and datetime.fromisoformat(a["abgerufen"]) >= grenze:
            continue
        letzter = conn.execute("SELECT MAX(datum) FROM kurse WHERE ticker = ?", (ticker,)).fetchone()[0]
        if letzter is None:
            plan[ticker] = (ab, True)
        else:
            start = (date.fromisoformat(letzter) - timedelta(days=NACHLAUF_TAGE)).isoformat()
            plan[ticker] = (max(start, ab), False)
    return plan


def abruf_noetig(conn, bedarf, max_alter_minuten, erzwingen=False, jetzt=None):
    """True, wenn kurse_laden() bei Yahoo abrufen würde (z. B. für eine Ladeanzeige)."""
    return bool(erzwingen or _plan(conn, bedarf, max_alter_minuten, False, jetzt or datetime.now()))


def _parallel(plan, holen):
    """Ruft alle Ticker gleichzeitig ab. Rückgabe: ticker -> (Series, Währung) oder Exception."""
    def eins(ticker):
        try:
            return ticker, holen(ticker, plan[ticker][0])
        except Exception as exc:  # Netz, unbekannter Ticker, ...
            return ticker, exc
    if not plan:
        return {}
    with ThreadPoolExecutor(max_workers=min(PARALLEL, len(plan))) as pool:
        return dict(pool.map(eins, list(plan)))


def _abweichung(alt, neu):
    """Größte relative Abweichung auf gemeinsamen Tagen (ohne den letzten, der sich noch ändert)."""
    gemeinsam = alt.index.intersection(neu.index)
    if len(gemeinsam) < 2:
        return 0.0
    gemeinsam = gemeinsam[:-1]
    a, n = alt.reindex(gemeinsam), neu.reindex(gemeinsam)
    return float(((n - a).abs() / a.abs().where(a != 0)).max(skipna=True) or 0.0)


def roh_laden(conn, bedarf, max_alter_minuten, erzwingen=False, holen=yahoo_holen, jetzt=None):
    """Lädt Kurse in Originalwährung. Rückgabe: (ticker -> (Series, Währung), Fehlerliste).

    bedarf: dict ticker -> erster benötigter Tag. Ein Ticker ohne Kurse liefert
    eine leere Series. Schlägt ein Abruf fehl, werden die gespeicherten Kurse
    verwendet und der Ticker in der Fehlerliste genannt.
    """
    jetzt = jetzt or datetime.now()
    plan = _plan(conn, bedarf, max_alter_minuten, erzwingen, jetzt)
    fehler = []
    ergebnis = _parallel(plan, holen)
    neu_ganz = {}
    for ticker, res in ergebnis.items():
        start, ganz = plan[ticker]
        if isinstance(res, Exception):
            fehler.append(ticker)
            continue
        kurse, waehrung = res
        if not ganz and _abweichung(gespeichert(conn, ticker), kurse) > SPLIT_SCHWELLE:
            neu_ganz[ticker] = (min(bedarf_ab(bedarf, ticker), _abruf(conn, ticker)["von"]), True)
            continue
        _schreiben(conn, ticker, kurse, waehrung, start, ganz, jetzt)
    # Verlauf hat sich rückwirkend geändert (Split): komplett neu
    for ticker, res in _parallel(neu_ganz, holen).items():
        if isinstance(res, Exception):
            fehler.append(ticker)
            continue
        _schreiben(conn, ticker, res[0], res[1], neu_ganz[ticker][0], True, jetzt)

    daten = {}
    for ticker in bedarf:
        a = _abruf(conn, ticker)
        daten[ticker] = (gespeichert(conn, ticker), a["waehrung"] if a else None)
    return daten, sorted(set(fehler))


def bedarf_ab(bedarf, ticker):
    return pd.Timestamp(bedarf[ticker]).strftime("%Y-%m-%d")


def kurse_laden(conn, bedarf, max_alter_minuten, erzwingen=False, holen=yahoo_holen, jetzt=None):
    """Tägliche Schlusskurse in EUR.

    bedarf: dict ticker -> erster benötigter Tag (date oder Text).
    Rückgabe: (dict ticker -> Series in EUR oder None, Liste der Ticker,
    deren Abruf fehlgeschlagen ist). None heißt: keine Kurse oder keine
    Umrechnung in EUR möglich.
    """
    roh, fehler = roh_laden(conn, bedarf, max_alter_minuten, erzwingen, holen, jetzt)

    # Wechselkurse ab dem frühesten Bedarf je Währung
    fx_bedarf = {}
    for ticker, (kurse, waehrung) in roh.items():
        iso, _ = normalize_currency(waehrung)
        if waehrung and iso != "EUR" and not kurse.empty:
            fx = fx_ticker(iso)
            ab = min(kurse.index[0], pd.Timestamp(bedarf[ticker])) - pd.Timedelta(days=10)
            fx_bedarf[fx] = min(fx_bedarf.get(fx, ab), ab)
    fx_roh, fx_fehler = roh_laden(conn, fx_bedarf, max_alter_minuten, erzwingen, holen, jetzt)
    fehler = sorted(set(fehler) | set(fx_fehler))

    eur = {}
    for ticker, (kurse, waehrung) in roh.items():
        if kurse.empty or not waehrung:
            eur[ticker] = None
            continue
        iso, _ = normalize_currency(waehrung)
        fx = fx_roh.get(fx_ticker(iso), (None, None))[0] if iso != "EUR" else None
        try:
            eur[ticker] = convert_close_to_eur(kurse, waehrung, fx)
        except ValueError:
            eur[ticker] = None
    return eur, fehler
