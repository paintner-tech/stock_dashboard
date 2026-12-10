"""Tagesgenaue Umrechnung von Kursreihen in EUR.

Jeder Kursbalken wird mit dem EUR-Wechselkurs seines Handelstages umgerechnet.
Die Rechenfunktionen kommen ohne Netzwerk aus und lassen sich einzeln testen
(siehe tests/test_fx.py). Nur `fetch_fx_history` ruft yfinance auf.
"""

import pandas as pd
import yfinance as yf

PRICE_COLUMNS = ["Open", "High", "Low", "Close"]

# Yahoo liefert manche Kurse in Unterwährungen (z. B. London in Pence).
# Faktor = Anzahl Untereinheiten pro Haupteinheit.
SUB_CURRENCIES = {
    "GBp": ("GBP", 100.0),
    "GBX": ("GBP", 100.0),
    "ZAc": ("ZAR", 100.0),
    "ILA": ("ILS", 100.0),
}


def normalize_currency(currency):
    """Gibt (Hauptwährung, Teiler) für eine Yahoo-Währungsangabe zurück.

    Beispiel: "GBp" -> ("GBP", 100.0), "usd" -> ("USD", 1.0).
    Fehlt die Angabe, wird None zurückgegeben (keine Umrechnung).
    """
    if not currency:
        return None, 1.0
    if currency in SUB_CURRENCIES:
        return SUB_CURRENCIES[currency]
    return str(currency).upper(), 1.0


def _trading_dates(index):
    """Kalendertage der Kursbalken in der Zeitzone der Börse, ohne Zeitzone."""
    idx = pd.DatetimeIndex(index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    # Einheitliche Aufloesung, sonst verweigert merge_asof z. B. [us] gegen [s]
    return idx.normalize().as_unit("ns")


def daily_rates_for_index(index, fx_close):
    """Ordnet jedem Zeitpunkt den EUR-Kurs seines Handelstages zu.

    fx_close: Schlusskurse von EUR<Währung>=X (Einheiten Fremdwährung je EUR).
    Fehlt für einen Tag ein Wechselkurs (z. B. Feiertag), gilt der letzte
    bekannte Kurs davor; vor dem ersten bekannten Kurs der erste verfügbare.
    Rückgabe: Series mit gleichem Index wie `index`.
    """
    fx = pd.Series(fx_close, dtype="float64").dropna()
    fx = fx[fx > 0]
    if fx.empty:
        raise ValueError("Keine gültigen Wechselkurse")
    fx_daily = pd.Series(fx.values, index=_trading_dates(fx.index))
    fx_daily = fx_daily[~fx_daily.index.duplicated(keep="last")].sort_index()

    dates = _trading_dates(index)
    left = pd.DataFrame({"date": dates, "pos": range(len(dates))}).sort_values("date")
    right = pd.DataFrame({"date": fx_daily.index, "rate": fx_daily.values})
    merged = pd.merge_asof(left, right, on="date", direction="backward")
    merged["rate"] = merged["rate"].fillna(fx_daily.iloc[0])
    merged = merged.sort_values("pos")
    return pd.Series(merged["rate"].values, index=index)


def convert_hist_to_eur(hist, fx_close, divisor=1.0):
    """Rechnet OHLC-Kurse tagesgenau in EUR um.

    hist: Kursdaten in Originalwährung (ggf. Unterwährung, siehe divisor).
    fx_close: Schlusskurse von EUR<Währung>=X.
    divisor: Teiler für Unterwährungen (100 für Pence).
    Rückgabe: (umgerechnete Kopie von hist, Series der verwendeten Kurse).
    """
    rates = daily_rates_for_index(hist.index, fx_close)
    converted = hist.copy()
    for col in PRICE_COLUMNS:
        if col in converted.columns:
            converted[col] = converted[col] / divisor / rates
    return converted, rates


def fetch_fx_history(currency, start):
    """Lädt Tageskurse EUR<Währung>=X ab `start` (mit 10 Tagen Vorlauf)."""
    start = pd.Timestamp(start)
    if start.tzinfo is not None:
        start = start.tz_localize(None)
    start = (start - pd.Timedelta(days=10)).strftime("%Y-%m-%d")
    fx_hist = yf.Ticker(f"EUR{currency}=X").history(start=start, interval="1d")
    if fx_hist.empty:
        return pd.Series(dtype="float64")
    return fx_hist["Close"]
