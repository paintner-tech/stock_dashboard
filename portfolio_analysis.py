"""Rechenlogik für das Portfolio-Dashboard (ohne Streamlit, dadurch testbar).

Alle Funktionen arbeiten mit einfachen pandas-Objekten und Dictionaries.
Die Oberfläche in portfolio.py lädt die Daten und ruft diese Funktionen auf.
"""

import json
from math import sqrt
from pathlib import Path

import numpy as np
import pandas as pd

from buffett_score import calculate_buffett_score
from buy_and_hold_score import (
    SETTINGS as BH_SETTINGS,
    _interpolate,
    _number,
    _select_pe,
    calculate_buy_and_hold_details,
)

PORTFOLIO_FILE = Path(__file__).parent / "config" / "portfolio.json"
TRADING_DAYS = 252

# Sektoren, wie yfinance sie für Aktien (info["sector"]) und für ETFs
# (funds_data.sector_weightings) liefert, auf deutsche Namen abgebildet.
SECTOR_LABELS = {
    "Technology": "Technologie",
    "Healthcare": "Gesundheit",
    "Financial Services": "Finanzen",
    "Consumer Cyclical": "Zyklischer Konsum",
    "Consumer Defensive": "Basiskonsum",
    "Utilities": "Versorger",
    "Energy": "Energie",
    "Industrials": "Industrie",
    "Basic Materials": "Rohstoffe",
    "Real Estate": "Immobilien",
    "Communication Services": "Kommunikation",
}
FUND_SECTOR_KEYS = {
    "technology": "Technology",
    "healthcare": "Healthcare",
    "financial_services": "Financial Services",
    "consumer_cyclical": "Consumer Cyclical",
    "consumer_defensive": "Consumer Defensive",
    "utilities": "Utilities",
    "energy": "Energy",
    "industrials": "Industrials",
    "basic_materials": "Basic Materials",
    "realestate": "Real Estate",
    "communication_services": "Communication Services",
}
DEFENSIVE_SECTORS = ("Gesundheit", "Basiskonsum", "Versorger")

REGION_BY_COUNTRY = {
    "United States": "Nordamerika", "Canada": "Nordamerika",
    "Germany": "Europa", "France": "Europa", "Netherlands": "Europa",
    "Switzerland": "Europa", "United Kingdom": "Europa", "Italy": "Europa",
    "Spain": "Europa", "Sweden": "Europa", "Denmark": "Europa",
    "Norway": "Europa", "Finland": "Europa", "Belgium": "Europa",
    "Ireland": "Europa", "Austria": "Europa", "Luxembourg": "Europa",
    "Portugal": "Europa", "Bermuda": "Nordamerika", "Cyprus": "Europa",
    "Japan": "Asien-Pazifik (Industrieländer)", "Australia": "Asien-Pazifik (Industrieländer)",
    "Singapore": "Asien-Pazifik (Industrieländer)", "Hong Kong": "Asien-Pazifik (Industrieländer)",
    "New Zealand": "Asien-Pazifik (Industrieländer)",
    "China": "Schwellenländer", "Taiwan": "Schwellenländer", "India": "Schwellenländer",
    "South Korea": "Schwellenländer", "Brazil": "Schwellenländer", "Mexico": "Schwellenländer",
    "South Africa": "Schwellenländer", "Indonesia": "Schwellenländer",
}
# Für ETFs liefert yfinance keine Länderaufteilung. Wir schätzen die Region
# grob anhand des Fondsnamens. Reihenfolge: spezifisch vor allgemein.
ETF_REGION_KEYWORDS = (
    (("emerging", "schwellen", " em "), "Schwellenländer"),
    (("all-world", "all world", "acwi", "world", "global", "welt"), "Global (ETF)"),
    (("s&p 500", "s&p500", "nasdaq", "usa", " us ", "u.s.", "america", "dow jones"), "Nordamerika"),
    (("dax", "germany", "deutschland", "europe", "euro stoxx", "stoxx", "msci emu", "eurozone"), "Europa"),
    (("japan", "pacific", "asia", "nikkei"), "Asien-Pazifik (Industrieländer)"),
)

ETF_TYPES = ("ETF", "MUTUALFUND")


# ---------------------------------------------------------------------------
# Speicherung
# ---------------------------------------------------------------------------

def load_portfolio(path=PORTFOLIO_FILE):
    """Lädt die Positionen. Fehlt die Datei, ist das Portfolio leer.

    Jede Position hat ticker, shares und core (True/False). Bei älteren
    Dateien ohne core steht dort None; die Oberfläche belegt den Wert dann
    einmalig vor (ETF = Core, Aktie = Nicht-Core).
    """
    default = {"positions": [], "benchmark": "EUNL.DE", "range": "1J"}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return default

    positions = []
    for entry in data.get("positions", []):
        ticker = str(entry.get("ticker", "")).strip().upper()
        shares = _number(entry.get("shares"))
        core = entry.get("core")
        if ticker and shares is not None and shares > 0:
            positions.append({"ticker": ticker, "shares": shares,
                              "core": core if isinstance(core, bool) else None})
    preset = data.get("range", default["range"])
    return {
        "positions": positions,
        "benchmark": data.get("benchmark", default["benchmark"]),
        "range": preset if preset in RANGE_PRESETS else default["range"],
    }


def save_portfolio(portfolio, path=PORTFOLIO_FILE):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(portfolio, f, indent=4, ensure_ascii=False)


def add_position(portfolio, ticker, shares, core=None):
    """Fügt eine Position hinzu oder stockt eine bestehende auf.

    Beim Aufstocken bleibt die bisherige Core-Einstufung erhalten.
    Gibt True zurück, wenn die Position neu ist.
    """
    ticker = ticker.strip().upper()
    for pos in portfolio["positions"]:
        if pos["ticker"] == ticker:
            pos["shares"] = pos["shares"] + shares
            return False
    portfolio["positions"].append({"ticker": ticker, "shares": shares, "core": core})
    return True


def edited_positions(rows):
    """Positionen aus der Bearbeiten-Tabelle; Ticker werden bereinigt.

    rows: Liste von dicts mit ticker, shares, core, delete.
    Gelöschte Positionen und solche mit Stückzahl 0 fallen weg.
    Rückgabe: (positionen, fehler); fehler ist None oder eine Meldung, z. B.
    bei leerem oder doppeltem Ticker. Dann wird nichts gespeichert.
    """
    positions, seen = [], set()
    for row in rows:
        if row.get("delete"):
            continue
        shares = _number(row.get("shares"))
        if shares is None or shares <= 0:
            continue
        ticker = row.get("ticker")
        ticker = ticker.strip().upper() if isinstance(ticker, str) else ""
        if not ticker:
            return None, "Ein Ticker ist leer. Bitte ausfüllen oder die Position löschen."
        if ticker in seen:
            return None, (f"Der Ticker {ticker} steht doppelt in der Tabelle. Bitte die "
                          "Stückzahl bei einer Position eintragen und die andere löschen.")
        seen.add(ticker)
        positions.append({"ticker": ticker, "shares": shares, "core": bool(row.get("core"))})
    return positions, None


def default_core(info):
    """Vorbelegung nach dem Core-Satellite-Ansatz: ETFs Core, Aktien nicht."""
    return is_etf(info)


# ---------------------------------------------------------------------------
# Core / Nicht-Core
# ---------------------------------------------------------------------------

FILTER_MODES = ("Alle", "Core", "Nicht-Core")


def filter_rows(rows, mode):
    """Positionen der gewählten Gruppe, mit Gewichten bezogen auf diese Gruppe.

    Gibt (Positionen, Anteil der Gruppe am Gesamtdepot in %) zurück. Die
    Eingabe bleibt unverändert.
    """
    total = sum(r["value"] for r in rows)
    if mode == "Core":
        chosen = [r for r in rows if r.get("core")]
    elif mode == "Nicht-Core":
        chosen = [r for r in rows if not r.get("core")]
    else:
        chosen = list(rows)
    subtotal = sum(r["value"] for r in chosen)
    result = [
        {**r, "weight": r["value"] / subtotal * 100 if subtotal else 0.0}
        for r in chosen
    ]
    return result, (subtotal / total * 100 if total else 0.0)


# ---------------------------------------------------------------------------
# Zeitraum
# ---------------------------------------------------------------------------

# Kurse werden für so viele Jahre geladen; der Zeitraum wird danach gewählt.
HISTORY_PERIOD = "10y"
RANGE_PRESETS = ("1M", "3M", "6M", "YTD", "1J", "3J", "5J", "Max")


def preset_start(preset, first, last):
    """Startdatum eines Schnellzeitraums, begrenzt auf die vorhandenen Daten."""
    first, last = pd.Timestamp(first), pd.Timestamp(last)
    offsets = {
        "1M": pd.DateOffset(months=1), "3M": pd.DateOffset(months=3),
        "6M": pd.DateOffset(months=6), "1J": pd.DateOffset(years=1),
        "3J": pd.DateOffset(years=3), "5J": pd.DateOffset(years=5),
    }
    if preset == "YTD":
        start = pd.Timestamp(year=last.year, month=1, day=1)
    elif preset in offsets:
        start = last - offsets[preset]
    else:
        start = first
    return max(start, first)


def yf_period_for(start, today=None):
    """Kleinster yfinance-Zeitraum, der ab start bis heute reicht."""
    today = pd.Timestamp(today) if today is not None else pd.Timestamp.today()
    days = (today.normalize() - pd.Timestamp(start).normalize()).days
    for period, limit in (("1mo", 28), ("3mo", 88), ("6mo", 180), ("1y", 362),
                          ("2y", 728), ("5y", 1824)):
        if days <= limit:
            return period
    return "10y"


def slice_range(obj, start, end):
    """Schneidet eine Series oder Tabelle mit Tagesindex auf [start, end]."""
    if obj is None:
        return None
    return obj.loc[(obj.index >= pd.Timestamp(start)) & (obj.index <= pd.Timestamp(end))]


# ---------------------------------------------------------------------------
# Kurse & Währung
# ---------------------------------------------------------------------------

def normalize_currency(currency):
    """Liefert (ISO-Währung, Teiler). Pence- und Cent-Notierungen teilen durch 100."""
    if not currency:
        return "EUR", 1.0
    if currency in ("GBp", "GBX"):
        return "GBP", 100.0
    if currency in ("ZAc", "ZAC"):
        return "ZAR", 100.0
    if currency in ("ILA",):
        return "ILS", 100.0
    return currency.upper(), 1.0


def to_daily_index(series):
    """Entfernt die Zeitzone und setzt jeden Wert auf den Handelstag (00:00)."""
    s = series.copy()
    idx = pd.DatetimeIndex(s.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    s.index = idx.normalize()
    return s[~s.index.duplicated(keep="last")].sort_index()


def convert_close_to_eur(close, currency, fx_close=None):
    """Rechnet eine Kursreihe tagesgenau in EUR um.

    fx_close ist der Kurs EUR<Währung>=X (wie viele Einheiten der Fremdwährung
    ein Euro kostet). Fehlende Tage werden mit dem letzten bekannten Kurs
    gefüllt, am Anfang mit dem ersten.
    """
    close = to_daily_index(close)
    iso, divisor = normalize_currency(currency)
    close = close / divisor
    if iso == "EUR":
        return close
    if fx_close is None or len(fx_close) == 0:
        raise ValueError(f"Kein Wechselkurs für {iso} verfügbar.")
    fx = to_daily_index(fx_close)
    fx = fx[fx > 0]
    fx = fx.reindex(fx.index.union(close.index)).sort_index().ffill().bfill()
    return close / fx.reindex(close.index)


# Weniger Kurse als das reichen nicht für einen Verlauf (rund ein Handelsmonat).
MIN_HISTORY_POINTS = 20


def split_short_series(price_series, min_points=MIN_HISTORY_POINTS):
    """Trennt Kursreihen ab, die für einen gemeinsamen Verlauf zu kurz sind.

    build_price_frame beginnt erst, wenn alle Positionen Kurse haben. Liefert
    Yahoo für eine Position nur wenige Kurse (z. B. nach einem Tickerwechsel
    oder an einem wenig gehandelten Börsenplatz), bliebe für das ganze Depot
    nur ein paar Tage übrig. Solche Reihen kommen deshalb nicht in den Chart.
    Sind alle Reihen kurz, wird nichts abgetrennt.
    Rückgabe: (verwendbare Reihen, Liste der abgetrennten Ticker).
    """
    kept, short = {}, []
    for ticker, series in price_series.items():
        if series.dropna().shape[0] >= min_points:
            kept[ticker] = series
        else:
            short.append(ticker)
    if not kept:
        return dict(price_series), []
    return kept, short


def build_price_frame(price_series):
    """Fasst Kursreihen (Ticker -> Series in EUR) zu einer Tabelle zusammen.

    Lücken durch unterschiedliche Börsenfeiertage werden mit dem letzten Kurs
    gefüllt. Die Tabelle beginnt erst, wenn für alle Positionen Kurse
    vorliegen, damit der Depotwert keine künstlichen Sprünge macht.
    Rückgabe: (Tabelle, Ticker, die den Startzeitpunkt nach hinten schieben).
    """
    if not price_series:
        return pd.DataFrame(), []
    frame = pd.concat(price_series, axis=1).sort_index().ffill()
    first_valid = {t: frame[t].first_valid_index() for t in frame.columns}
    first_valid = {t: d for t, d in first_valid.items() if d is not None}
    if not first_valid:
        return pd.DataFrame(), []
    overall_start = frame.index[0]
    start = max(first_valid.values())
    late = [t for t, d in first_valid.items() if d > overall_start and d == start]
    frame = frame.loc[start:].dropna(axis=1, how="all")
    return frame, late


def portfolio_value_series(prices, shares):
    """Depotwert je Tag mit den heutigen Stückzahlen."""
    cols = [t for t in prices.columns if t in shares]
    return (prices[cols] * pd.Series({t: shares[t] for t in cols})).sum(axis=1)


def normalize_pct(frame_or_series):
    """Prozentuale Entwicklung seit dem ersten Wert (Start = 0 %)."""
    first = frame_or_series.bfill().iloc[0]
    return (frame_or_series / first - 1) * 100


def scale_to_reference(series, reference):
    """Skaliert series so, dass sie am eigenen Starttag den Wert von reference hat.

    Damit läuft z. B. ein Benchmark im Depotwert-Chart in EUR mit: „So hätte sich
    der Depotwert vom Start an entwickelt, wäre er im Benchmark angelegt gewesen.“
    Maßgeblich ist der Wert von reference am Starttag von series (oder der letzte
    davor, sonst der erste). Rückgabe None, wenn eine Reihe leer ist.
    """
    series = series.dropna() if series is not None else None
    reference = reference.dropna() if reference is not None else None
    if series is None or reference is None or series.empty or reference.empty or series.iloc[0] == 0:
        return None
    ref_start = reference.asof(series.index[0])
    if pd.isna(ref_start):
        ref_start = reference.iloc[0]
    return series / series.iloc[0] * ref_start


# ---------------------------------------------------------------------------
# Kennzahlen eines Kursverlaufs
# ---------------------------------------------------------------------------

def performance_metrics(values, benchmark=None):
    """Rendite, Volatilität, Drawdown und optional Beta zum Benchmark."""
    values = values.dropna()
    result = {
        "total_return": None, "cagr": None, "volatility": None,
        "max_drawdown": None, "best_day": None, "worst_day": None,
        "beta": None, "correlation": None, "benchmark_return": None,
    }
    if len(values) < 2 or values.iloc[0] <= 0:
        return result

    result["total_return"] = (values.iloc[-1] / values.iloc[0] - 1) * 100
    days = (values.index[-1] - values.index[0]).days
    if days >= 350:  # ab rund einem Jahr (Handelstage enden oft vor dem Stichtag)
        result["cagr"] = ((values.iloc[-1] / values.iloc[0]) ** (365.25 / days) - 1) * 100

    returns = values.pct_change().dropna()
    if len(returns) >= 2:
        result["volatility"] = returns.std() * sqrt(TRADING_DAYS) * 100
        result["best_day"] = returns.max() * 100
        result["worst_day"] = returns.min() * 100

    drawdown = drawdown_series(values)
    result["max_drawdown"] = drawdown.min()

    if benchmark is not None:
        bench = benchmark.dropna()
        if len(bench) >= 2:
            result["benchmark_return"] = (bench.iloc[-1] / bench.iloc[0] - 1) * 100
        joined = pd.concat([returns, bench.pct_change()], axis=1, join="inner").dropna()
        if len(joined) >= 20:
            var = joined.iloc[:, 1].var()
            if var > 0:
                result["beta"] = joined.iloc[:, 0].cov(joined.iloc[:, 1]) / var
            result["correlation"] = joined.iloc[:, 0].corr(joined.iloc[:, 1])
    return result


def drawdown_series(values):
    """Abstand zum bisherigen Höchststand in Prozent (0 oder negativ)."""
    return (values / values.cummax() - 1) * 100


# Nachkauf-Stufen: Abstand zum Allzeithoch in Prozent, ab dem nachgekauft wird.
DIP_LEVELS = (10, 20, 30)


def distance_from_high(values):
    """Abstand des letzten Werts zum Höchststand der ganzen Reihe.

    Rückgabe: dict mit high, high_date, last, last_date und pct (0 oder
    negativ), oder None, wenn die Reihe leer ist.
    """
    values = values.dropna() if values is not None else None
    if values is None or values.empty or values.max() <= 0:
        return None
    high_date = values.idxmax()
    high = values.loc[high_date]
    last = values.iloc[-1]
    return {"high": high, "high_date": high_date, "last": last,
            "last_date": values.index[-1], "pct": (last / high - 1) * 100}


def dip_stage(pct, levels=DIP_LEVELS):
    """Welche Nachkauf-Stufe ist bei pct (z. B. -14.2) erreicht?

    Rückgabe: (erreichte Stufe oder None, nächste Stufe oder None,
    Prozentpunkte bis zur nächsten Stufe oder None).
    """
    levels = sorted(levels)
    drop = -pct
    reached = [lvl for lvl in levels if drop >= lvl]
    upcoming = [lvl for lvl in levels if drop < lvl]
    nxt = upcoming[0] if upcoming else None
    return (reached[-1] if reached else None, nxt,
            (nxt - drop) if nxt is not None else None)


def correlation_matrix(prices, min_days=20):
    returns = prices.pct_change().dropna(how="all")
    if len(returns) < min_days or returns.shape[1] < 2:
        return None
    return returns.corr(min_periods=min_days)


def average_pairwise_correlation(corr):
    if corr is None or corr.shape[0] < 2:
        return None
    values = corr.values[np.triu_indices_from(corr.values, k=1)]
    values = values[~np.isnan(values)]
    return float(values.mean()) if len(values) else None


# ---------------------------------------------------------------------------
# Scores
# ---------------------------------------------------------------------------

def is_etf(info):
    return (info or {}).get("quoteType", "").upper() in ETF_TYPES


def position_scores(info, hist=None):
    """Scores einer Position. ETFs bekommen bewusst keine Firmen-Scores."""
    if is_etf(info) or not info:
        return {"bh": None, "quality": None, "valuation": None, "buffett": None}
    details = calculate_buy_and_hold_details(info, hist)
    has_fundamentals = any(
        info.get(k) is not None
        for k in ("profitMargins", "returnOnEquity", "debtToEquity", "forwardPE", "trailingPE")
    )
    return {
        "bh": details["score"],
        "quality": details["quality_score"],
        "valuation": details["valuation_score"],
        "buffett": calculate_buffett_score(info, hist) if has_fundamentals else None,
    }


def weighted_score(rows, key):
    """Wertgewichteter Durchschnitt eines Scores.

    rows: Liste von Dicts mit "value" (EUR) und dem Score unter key.
    Rückgabe: (Score oder None, Abdeckung in % des Depotwerts).
    """
    total = sum(r["value"] for r in rows if r["value"] > 0)
    covered = [(r["value"], r[key]) for r in rows if r["value"] > 0 and r.get(key) is not None]
    covered_value = sum(v for v, _ in covered)
    if not covered_value or not total:
        return None, 0.0
    return sum(v * s for v, s in covered) / covered_value, covered_value / total * 100


def score_drag(rows, key, portfolio_score):
    """Wie stark jede Position den Gesamtscore hebt (+) oder drückt (−).

    Beitrag = Gewicht innerhalb der bewerteten Positionen × (Score − Durchschnitt).
    Die Summe aller Beiträge ist 0.
    """
    covered = [r for r in rows if r["value"] > 0 and r.get(key) is not None]
    total = sum(r["value"] for r in covered)
    if not total or portfolio_score is None:
        return []
    return sorted(
        (
            {"ticker": r["ticker"], "name": r.get("name", r["ticker"]), "score": r[key],
             "weight": r["value"] / total * 100,
             "effect": r["value"] / total * (r[key] - portfolio_score)}
            for r in covered
        ),
        key=lambda d: d["effect"],
    )


def simulate_addition(rows, key, new_value, new_score):
    """Gesamtscore, wenn eine Position mit new_score für new_value EUR dazukommt."""
    if new_score is None:
        return weighted_score(rows, key)[0]
    extra = {"value": new_value, key: new_score}
    return weighted_score(list(rows) + [extra], key)[0]


# Ziele für die Hebel-Analyse. "better" gibt an, ob höhere Werte besser sind.
# Die Schwellen entsprechen den Stufen, ab denen Buffett-Score und B&H-Score
# deutlich Punkte vergeben (siehe buffett_score.py und buy_and_hold_score.json).
METRIC_TARGETS = {
    "profitMargins": {"label": "Nettomarge", "target": 0.20, "better": "high", "fmt": "pct"},
    "returnOnEquity": {"label": "Eigenkapitalrendite (ROE)", "target": 0.15, "better": "high", "fmt": "pct"},
    "debtToEquity": {"label": "Verschuldung (Debt/Equity)", "target": 60.0, "better": "low", "fmt": "raw_pct"},
    "pe": {"label": "KGV", "target": 18.0, "better": "low", "fmt": "ratio"},
    "priceToBook": {"label": "KBV", "target": 2.5, "better": "low", "fmt": "ratio"},
}

METRIC_ADVICE = {
    "profitMargins": (
        "Unternehmen mit hoher Preissetzungsmacht und Nettomargen über 20 % beimischen "
        "(typisch z. B. für Software, Plattformen, starke Konsummarken oder Medizintechnik). "
        "Positionen mit Margen unter 10 % senken beide Scores spürbar."
    ),
    "returnOnEquity": (
        "Kapitaleffiziente Unternehmen mit einer Eigenkapitalrendite über 15 % "
        "(Buffett-Score: Bonus ab 15 %, volle Punkte ab 25 %) stärker gewichten."
    ),
    "debtToEquity": (
        "Bilanzstarke, gering verschuldete Unternehmen (Debt/Equity unter 60 %, ideal unter 20 %) "
        "bevorzugen. Hoch verschuldete Titel (über 120 %) kosten im Buffett-Score bis zu 30 Punkte."
    ),
    "pe": (
        "Das Depot ist im Schnitt teuer bewertet. Günstiger bewertete Qualitätsaktien mit einem KGV "
        "unter 16–18 erhöhen den Bewertungsteil; alternativ das Gewicht sehr hoch bewerteter "
        "Wachstumswerte (KGV über 35) reduzieren."
    ),
    "priceToBook": (
        "Substanzwerte mit niedrigem Kurs-Buchwert-Verhältnis (unter 2,5, Buffett-Bonus unter 1,5) "
        "beimischen – typisch z. B. für Versicherer, Banken, Industrie- oder Rohstoffunternehmen."
    ),
}


def _metric_value(info, key):
    if key == "pe":
        pe, _, note = _select_pe(info)
        return pe if note is None else None
    value = _number(info.get(key))
    if key in ("priceToBook", "debtToEquity") and (value is None or value < 0):
        return None
    return value


def metric_profile(rows):
    """Wertgewichtete Kennzahlen und B&H-Punkte des Aktienteils.

    KGV und KBV werden harmonisch gemittelt (über Gewinn- bzw. Buchrendite),
    so wie es bei Indizes üblich ist. Ausreißer mit sehr hohem KGV verzerren
    den Mittelwert dadurch nicht.
    """
    anchors = BH_SETTINGS["anchors"]
    profile = {}
    for key, meta in METRIC_TARGETS.items():
        pairs = []
        for r in rows:
            info = r.get("info")
            if r["value"] <= 0 or not info or is_etf(info):
                continue
            value = _metric_value(info, key)
            if value is not None:
                pairs.append((r["value"], value, r))
        if not pairs:
            profile[key] = None
            continue
        total = sum(w for w, _, _ in pairs)
        if key in ("pe", "priceToBook"):
            inv = sum(w / v for w, v, _ in pairs if v > 0) / total
            avg = 1 / inv if inv > 0 else None
        else:
            avg = sum(w * v for w, v, _ in pairs) / total
        points = sum(w * _interpolate(v, anchors[key]) for w, v, _ in pairs) / total
        target = meta["target"]
        misses = [
            r["ticker"] for _, v, r in sorted(pairs, key=lambda p: -p[0])
            if (v < target if meta["better"] == "high" else v > target)
        ]
        loss_tickers = []
        if key == "pe":
            loss_tickers = [
                r["ticker"] for r in rows
                if r.get("info") and not is_etf(r["info"]) and _select_pe(r["info"])[2] is not None
            ]
        profile[key] = {
            **meta, "value": avg, "points": points, "misses": misses,
            "losses": loss_tickers, "coverage": len(pairs),
        }
    return profile


def score_recommendations(profile, max_items=3):
    """Die schwächsten Kennzahlen mit konkreten Hinweisen, schwächste zuerst."""
    weak = [
        (key, data) for key, data in profile.items()
        if data is not None and data["points"] < 70
    ]
    weak.sort(key=lambda kd: kd[1]["points"])
    result = []
    for key, data in weak[:max_items]:
        result.append({"key": key, **data, "advice": METRIC_ADVICE[key]})
    return result


# ---------------------------------------------------------------------------
# Diversifikation
# ---------------------------------------------------------------------------

def etf_region(name):
    text = f" {(name or '').lower()} "
    for keywords, region in ETF_REGION_KEYWORDS:
        if any(k in text for k in keywords):
            return region
    return "ETF (Region unbekannt)"


def exposures(rows):
    """Aufteilung des Depotwerts nach Sektor, Region, Land, Währung und Typ.

    rows brauchen: ticker, value, info und optional fund_sectors
    (Dict Sektor-Schlüssel -> Anteil) und fund_assets (Dict mit Anteilen
    stockPosition / bondPosition / cashPosition).
    Rückgabe: Dict Name -> pandas.Series in % des Depotwerts.
    """
    total = sum(r["value"] for r in rows if r["value"] > 0)
    buckets = {k: {} for k in ("sector", "region", "country", "currency", "type")}
    if not total:
        return {k: pd.Series(dtype=float) for k in buckets}

    def add(kind, label, value):
        buckets[kind][label] = buckets[kind].get(label, 0.0) + value / total * 100

    for r in rows:
        value = r["value"]
        if value <= 0:
            continue
        info = r.get("info") or {}
        name = info.get("longName") or info.get("shortName") or r["ticker"]
        iso, _ = normalize_currency(info.get("currency"))
        add("currency", iso, value)

        if is_etf(info):
            add("type", "ETF / Fonds", value)
            region = etf_region(name)
            add("region", region, value)
            add("country", region if region != "Global (ETF)" else "Global (ETF)", value)

            assets = r.get("fund_assets") or {}
            stock_share = _number(assets.get("stockPosition"))
            bond_share = _number(assets.get("bondPosition")) or 0.0
            if stock_share is None:
                stock_share = 1.0 - bond_share if bond_share else 1.0
            if bond_share > 0:
                add("sector", "Anleihen", value * bond_share)
            other = max(0.0, 1.0 - stock_share - bond_share)
            if other > 0.005:
                add("sector", "Cash / Sonstiges", value * other)

            sectors = {
                FUND_SECTOR_KEYS.get(k, k): _number(v) or 0.0
                for k, v in (r.get("fund_sectors") or {}).items()
            }
            sector_sum = sum(sectors.values())
            if sector_sum > 0 and stock_share > 0:
                for sector, share in sectors.items():
                    add("sector", SECTOR_LABELS.get(sector, sector),
                        value * stock_share * share / sector_sum)
            elif stock_share > 0:
                add("sector", "ETF (Sektoren unbekannt)", value * stock_share)
        else:
            add("type", "Aktie", value)
            sector = info.get("sector")
            add("sector", SECTOR_LABELS.get(sector, sector or "Unbekannt"), value)
            country = info.get("country") or "Unbekannt"
            add("country", country, value)
            add("region", REGION_BY_COUNTRY.get(country, "Sonstige / Unbekannt"), value)

    return {
        k: pd.Series(v, dtype=float).sort_values(ascending=False)
        for k, v in buckets.items()
    }


def concentration(weights_pct, etf_tickers=()):
    """Konzentrationsmaße aus Positionsgewichten in %.

    ETFs streuen intern über viele Unternehmen. Für die effektive Anzahl
    der Positionen (1 / Summe der quadrierten Gewichte) zählen sie deshalb
    als voll gestreut und tragen nichts zur Konzentration bei.
    """
    w = pd.Series(weights_pct, dtype=float).sort_values(ascending=False) / 100
    if w.empty:
        return {"hhi": None, "effective_n": None, "top1": None, "top5": None}
    hhi = float((w.drop(labels=list(etf_tickers), errors="ignore") ** 2).sum())
    return {
        "hhi": hhi,
        "effective_n": 1 / hhi if hhi > 0 else None,
        # Größte Einzelaktie; ein großer ETF ist kein Klumpenrisiko.
        "top1": float(w.drop(labels=list(etf_tickers), errors="ignore").max() * 100)
                if len(w.drop(labels=list(etf_tickers), errors="ignore")) else None,
        "top5": float(w.iloc[:5].sum() * 100),
    }


def diversification_findings(rows, exp, conc, avg_corr=None):
    """Regelbasierte Hinweise zur Streuung. Liste von (Stufe, Text).

    Stufen: "warn" (deutliches Klumpenrisiko), "info" (Verbesserungsidee),
    "ok" (erfüllt).
    """
    findings = []
    names = {r["ticker"]: (r.get("info") or {}).get("shortName") or r["ticker"] for r in rows}
    total = sum(r["value"] for r in rows if r["value"] > 0) or 1
    stock_rows = [r for r in rows if r["value"] > 0 and not is_etf(r.get("info"))]
    etf_share = exp["type"].get("ETF / Fonds", 0.0)

    # 1. Einzelpositionen
    big = [(r, r["value"] / total * 100) for r in stock_rows if r["value"] / total > 0.10]
    for r, w in sorted(big, key=lambda x: -x[1]):
        level = "warn" if w > 20 else "info"
        findings.append((level,
            f"**{names[r['ticker']]}** macht **{w:.1f} %** des Depots aus. Einzelaktien über 10 % "
            f"(deutlich: über 20 %) erhöhen das Einzelwertrisiko. Neue Käufe eher in andere Positionen lenken."))
    if not big and stock_rows:
        findings.append(("ok", "Keine Einzelaktie macht mehr als 10 % des Depots aus."))

    # 2. Effektive Anzahl Positionen
    eff = conc.get("effective_n")
    if eff is not None:
        if eff < 8:
            findings.append(("warn",
                f"Effektiv streut das Depot nur über **{eff:.1f} gleich große Positionen** "
                f"(Top 5 = {conc['top5']:.0f} %). Mehr Positionen oder ein breiter ETF als Basis verringern das Risiko."))
        elif eff < 15:
            findings.append(("info",
                f"Effektive Positionsanzahl **{eff:.1f}**. Ab etwa 15–20 ähnlich gewichteten Einzelwerten "
                f"sinkt das unternehmensspezifische Risiko deutlich."))
        else:
            findings.append(("ok", f"Effektive Positionsanzahl {eff:.1f} – gute Streuung über Einzelwerte."))

    # 3. Sektoren
    sectors = exp["sector"].drop(labels=["Anleihen", "Cash / Sonstiges", "Unbekannt",
                                         "ETF (Sektoren unbekannt)"], errors="ignore")
    for sector, w in sectors.items():
        if w > 40:
            findings.append(("warn", f"Sektor **{sector}** hat **{w:.0f} %** Anteil – starkes Klumpenrisiko."))
        elif w > 25:
            findings.append(("info", f"Sektor **{sector}** ist mit **{w:.0f} %** übergewichtet (Welt-Index: kein Sektor dauerhaft über ~25–30 % außer Technologie)."))
    known = [s for s in sectors.index if sectors[s] >= 2]
    missing_def = [s for s in DEFENSIVE_SECTORS if s not in known]
    if missing_def and len(stock_rows) >= 3:
        findings.append(("info",
            "Kaum oder keine defensiven Sektoren: **" + ", ".join(missing_def) + "**. "
            "Solche Branchen schwanken meist weniger mit der Konjunktur und stabilisieren das Depot in Abschwüngen."))
    all_sectors = set(SECTOR_LABELS.values())
    missing = sorted(all_sectors - set(known))
    if len(known) < 6 and missing:
        findings.append(("info",
            f"Das Depot deckt **{len(known)} von 11 Sektoren** ab. Nicht vertreten: " + ", ".join(missing) + "."))

    # 4. Regionen
    regions = exp["region"].drop(labels=["Global (ETF)"], errors="ignore")
    for region, w in regions.items():
        if w > 70 and region not in ("Sonstige / Unbekannt", "ETF (Region unbekannt)"):
            findings.append(("warn" if w > 85 else "info",
                f"**{w:.0f} %** des Depots entfallen auf **{region}**. Andere Regionen (z. B. "
                f"{'Europa' if region != 'Europa' else 'Nordamerika'}, Asien-Pazifik oder Schwellenländer) "
                f"verteilen das Länder- und Währungsrisiko."))
    if "Schwellenländer" not in exp["region"].index and exp["region"].get("Global (ETF)", 0) < 10:
        findings.append(("info",
            "Keine Schwellenländer im Depot. Ein kleiner Anteil (z. B. über einen Emerging-Markets-ETF) "
            "erweitert die regionale Streuung."))

    # 5. Währungen
    if not exp["currency"].empty:
        top_cur, top_w = exp["currency"].index[0], exp["currency"].iloc[0]
        if top_cur != "EUR" and top_w > 70:
            findings.append(("info",
                f"**{top_w:.0f} %** notieren in **{top_cur}**. Wechselkursschwankungen wirken sich damit stark "
                f"auf deine EUR-Rendite aus."))

    # 6. ETF-Basis
    if etf_share == 0 and len(stock_rows) < 15:
        findings.append(("info",
            "Kein ETF im Depot. Ein breiter Welt-ETF als Basis (Core-Satellite-Ansatz) streut mit einer "
            "Position über tausende Unternehmen."))
    elif etf_share > 0:
        findings.append(("ok", f"ETFs machen {etf_share:.0f} % des Depots aus und sorgen für Grundstreuung."))

    # 7. Korrelation
    if avg_corr is not None:
        if avg_corr > 0.6:
            findings.append(("warn",
                f"Die Positionen bewegen sich sehr ähnlich (mittlere Korrelation **{avg_corr:.2f}**). "
                f"Werte aus anderen Branchen/Regionen mit geringerer Korrelation glätten die Schwankungen."))
        elif avg_corr > 0.4:
            findings.append(("info", f"Mittlere Korrelation der Positionen: **{avg_corr:.2f}** (unter 0,4 gilt als gut gestreut)."))
        else:
            findings.append(("ok", f"Geringe mittlere Korrelation ({avg_corr:.2f}) – die Positionen ergänzen sich."))

    order = {"warn": 0, "info": 1, "ok": 2}
    return sorted(findings, key=lambda f: order[f[0]])
