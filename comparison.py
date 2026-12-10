"""Vergleichsansicht: normierte Wertentwicklung, Top/Flop-Filter und Rangliste.

Die Rechenfunktionen in diesem Modul kommen ohne Streamlit aus und lassen sich
einzeln testen (siehe tests/test_comparison.py). Nur `show_comparison_tab`
zeichnet die Oberfläche.
"""

import math

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

BENCHMARK_TICKER = "EUNL.DE"
BENCHMARK_LABEL = "MSCI World (EUNL.DE)"

TRADING_DAYS_PER_YEAR = 252

FILTER_ALL = "Alle"
FILTER_TOP = "Top"
FILTER_FLOP = "Flop"


def _clean_close(close):
    """Gibt die Schlusskurse ohne fehlende und nicht positive Werte zurück."""
    close = pd.Series(close, dtype="float64").dropna()
    return close[close > 0]


def normalize_to_100(close):
    """Normiert eine Kursreihe auf den Startwert 100."""
    close = _clean_close(close)
    if close.empty:
        return close
    return close / close.iloc[0] * 100


def periods_per_year(index):
    """Schätzt die Anzahl Kursbalken pro Jahr aus dem Zeitindex.

    Es wird angenommen, dass ein Jahr 252 Handelstage hat. Bei Intraday-Daten
    wird die mittlere Anzahl Balken je Handelstag aus den Daten abgeleitet,
    damit 5-Minuten- und Stundenbalken richtig hochgerechnet werden.
    """
    if len(index) == 0:
        return float(TRADING_DAYS_PER_YEAR)
    dates = pd.DatetimeIndex(index).normalize()
    trading_days = dates.nunique()
    bars_per_day = len(index) / trading_days if trading_days else 1.0
    return TRADING_DAYS_PER_YEAR * max(bars_per_day, 1.0)


def total_return_pct(close):
    """Rendite in Prozent vom ersten bis zum letzten Schlusskurs."""
    close = _clean_close(close)
    if len(close) < 2:
        return None
    return (close.iloc[-1] / close.iloc[0] - 1) * 100


def annualized_volatility_pct(close):
    """Annualisierte Volatilität in Prozent.

    Standardabweichung der einfachen Renditen je Kursbalken, hochgerechnet
    mit der Wurzel aus der Anzahl Balken pro Jahr.
    """
    close = _clean_close(close)
    returns = close.pct_change().dropna()
    if len(returns) < 2:
        return None
    return returns.std() * math.sqrt(periods_per_year(close.index)) * 100


def max_drawdown_pct(close):
    """Maximaler Drawdown in Prozent (0 oder negativ).

    Größter prozentualer Rückgang von einem bisherigen Höchststand bis zu
    einem späteren Tiefpunkt im betrachteten Zeitraum.
    """
    close = _clean_close(close)
    if len(close) < 2:
        return None
    drawdown = close / close.cummax() - 1
    return drawdown.min() * 100


def compute_metrics(close, benchmark_return=None):
    """Berechnet die Kennzahlen der Rangliste für eine Kursreihe.

    benchmark_return ist die Rendite des MSCI World im selben Zeitraum in
    Prozent. Der Abstand wird in Prozentpunkten angegeben.
    """
    ret = total_return_pct(close)
    if ret is not None and benchmark_return is not None:
        diff = ret - benchmark_return
    else:
        diff = None
    return {
        "return": ret,
        "volatility": annualized_volatility_pct(close),
        "max_drawdown": max_drawdown_pct(close),
        "vs_benchmark": diff,
    }


def filter_top_flop(returns, mode=FILTER_ALL, n=5):
    """Wählt Ticker nach Rendite aus.

    returns: dict Ticker -> Rendite in Prozent (None wird ignoriert).
    mode: "Alle", "Top" (beste zuerst) oder "Flop" (schlechteste zuerst).
    Rückgabe: Liste der Ticker in Anzeige-Reihenfolge.
    """
    valid = [(t, r) for t, r in returns.items() if r is not None and not math.isnan(r)]
    if mode == FILTER_FLOP:
        ordered = sorted(valid, key=lambda item: item[1])
    else:
        ordered = sorted(valid, key=lambda item: item[1], reverse=True)
    tickers = [t for t, _ in ordered]
    if mode in (FILTER_TOP, FILTER_FLOP):
        tickers = tickers[:max(int(n), 0)]
    return tickers


def build_ranking_table(rows, benchmark_name="MSCI World"):
    """Erstellt die Rangliste als DataFrame, sortiert nach Rendite absteigend.

    rows: Liste von dicts mit name, ticker und den Schlüsseln aus compute_metrics,
    optional "weight" (Anteil am Depot in Prozent, nur im Portfolio).
    benchmark_name: Name des Vergleichswerts für die Spalte "Abstand ...".
    """
    diff_col = f"Abstand {benchmark_name} (pp)"
    has_weight = any(r.get("weight") is not None for r in rows)
    columns = ["Rang", "Aktie", "Ticker"] + (["Anteil %"] if has_weight else []) + [
        "Rendite %", "Volatilität % p.a.", "Max. Drawdown %", diff_col]
    if not rows:
        return pd.DataFrame(columns=columns)
    df = pd.DataFrame([{
        "Aktie": r["name"],
        "Ticker": r["ticker"],
        "Anteil %": r.get("weight"),
        "Rendite %": r["return"],
        "Volatilität % p.a.": r["volatility"],
        "Max. Drawdown %": r["max_drawdown"],
        diff_col: r["vs_benchmark"],
    } for r in rows])
    df = df.sort_values("Rendite %", ascending=False, na_position="last").reset_index(drop=True)
    df.insert(0, "Rang", range(1, len(df) + 1))
    return df[columns]


def load_watchlist_series(tickers, timeframe, load_stock_data):
    """Lädt Schlusskurse in EUR für die Watchlist über load_stock_data aus app.py.

    Rückgabe: (dict Ticker -> (Kursreihe, Name), Liste fehlgeschlagener Ticker).
    """
    data, failed = {}, []
    for ticker in tickers:
        try:
            hist, info = load_stock_data(ticker, timeframe)
        except Exception:
            failed.append(ticker)
            continue
        close = _clean_close(hist["Close"]) if not hist.empty else pd.Series(dtype="float64")
        if len(close) < 2:
            failed.append(ticker)
            continue
        name = " ".join(str(info.get("shortName") or ticker).split())
        data[ticker] = (close, name)
    return data, failed


def show_comparison_tab(tickers, timeframe, timeframe_label, load_stock_data):
    """Zeichnet den Tab "Vergleich & Rangliste" der Watchlist-Dashboards.

    load_stock_data ist die gecachte Ladefunktion aus app.py und liefert
    (hist, info) mit Kursen in EUR. Benchmark ist immer der MSCI World.
    """
    st.subheader(f"Vergleich & Rangliste | Zeitraum: {timeframe_label}")

    data, failed = load_watchlist_series(tickers, timeframe, load_stock_data)
    benchmark_close = None
    try:
        bm_hist, _ = load_stock_data(BENCHMARK_TICKER, timeframe)
        if not bm_hist.empty:
            benchmark_close = _clean_close(bm_hist["Close"])
    except Exception:
        benchmark_close = None

    if failed:
        st.warning("Keine Kursdaten für: " + ", ".join(failed))
    render_comparison(data, benchmark_close, "MSCI World", BENCHMARK_LABEL, key_prefix="cmp")


def render_comparison(data, benchmark_close, benchmark_name, benchmark_label,
                      key_prefix="cmp", weights=None, item_label="Aktie"):
    """Zeichnet Steuerung, normierten Chart und Rangliste.

    data: dict Ticker -> (Schlusskurse in EUR, Name).
    benchmark_close: Kursreihe des Vergleichswerts im selben Zeitraum oder None.
    benchmark_name: kurzer Name für Spalten und Texte, z. B. "MSCI World".
    benchmark_label: Name in der Chart-Legende, z. B. "MSCI World (EUNL.DE)".
    key_prefix: eindeutiger Präfix für die Streamlit-Widgets.
    weights: optional dict Ticker -> Anteil am Depot in Prozent.
    """
    if benchmark_close is not None:
        benchmark_close = _clean_close(benchmark_close)
    benchmark_return = total_return_pct(benchmark_close) if benchmark_close is not None else None
    has_benchmark = benchmark_close is not None and len(benchmark_close) >= 2

    if benchmark_return is None:
        st.warning(f"Keine Kursdaten für den Vergleichswert {benchmark_label}, "
                   f"der Abstand zum {benchmark_name} bleibt leer.")
    if not data:
        st.info("Für diese Auswahl liegen keine Kursdaten vor.")
        return

    # --- Steuerung ---
    c1, c2, c3 = st.columns([2, 1, 1])
    with c1:
        mode = st.radio("Anzeigen:", [FILTER_ALL, FILTER_TOP, FILTER_FLOP], horizontal=True,
                        key=f"{key_prefix}_filter_mode",
                        help="Top/Flop nach Rendite im gewählten Zeitraum")
    with c2:
        n = st.number_input("Anzahl:", min_value=1, max_value=50,
                            value=5, step=1, key=f"{key_prefix}_filter_n",
                            disabled=(mode == FILTER_ALL))
    with c3:
        log_scale = st.toggle("Logarithmische Skala", value=True, key=f"{key_prefix}_log_scale")
        show_benchmark = st.toggle(f"{benchmark_name} einblenden", value=True,
                                   key=f"{key_prefix}_show_benchmark", disabled=not has_benchmark)

    metrics = {t: compute_metrics(close, benchmark_return) for t, (close, _) in data.items()}
    selected = filter_top_flop({t: m["return"] for t, m in metrics.items()}, mode, n)

    # --- Normierter Chart ---
    st.markdown("#### Wertentwicklung (Start = 100)")
    fig = go.Figure()
    for ticker in selected:
        close, name = data[ticker]
        norm = normalize_to_100(close)
        fig.add_trace(go.Scatter(
            x=norm.index, y=norm, mode="lines", name=f"{ticker}",
            hovertemplate=f"{name}<br>%{{x|%d.%m.%Y %H:%M}}<br>%{{y:.1f}}<extra></extra>",
        ))
    if show_benchmark and has_benchmark:
        norm_bm = normalize_to_100(benchmark_close)
        fig.add_trace(go.Scatter(
            x=norm_bm.index, y=norm_bm, mode="lines", name=benchmark_label,
            line=dict(color="black", width=2, dash="dash"),
            hovertemplate=f"{benchmark_label}<br>%{{x|%d.%m.%Y %H:%M}}<br>%{{y:.1f}}<extra></extra>",
        ))
    fig.add_hline(y=100, line=dict(color="gray", width=1, dash="dot"))
    fig.update_layout(
        height=480,
        margin=dict(l=20, r=20, t=60, b=20),
        yaxis=dict(type="log" if log_scale else "linear", title="Index (Start = 100)"),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        hovermode="x unified" if len(selected) <= 8 else "closest",
    )
    st.plotly_chart(fig, use_container_width=True, key=f"{key_prefix}_chart")
    if log_scale:
        st.caption("Logarithmische Skala: Gleiche Abstände entsprechen gleichen prozentualen "
                   "Veränderungen. So bleiben auch kleinere Kursbewegungen sichtbar.")

    # --- Rangliste ---
    st.markdown("#### Rangliste der Einzelpositionen")
    rows = [{"ticker": t, "name": data[t][1], "weight": (weights or {}).get(t), **metrics[t]}
            for t in selected]
    table = build_ranking_table(rows, benchmark_name).rename(columns={"Aktie": item_label})
    if mode == FILTER_FLOP:
        table = table.sort_values("Rendite %", ascending=True).reset_index(drop=True)
        table["Rang"] = range(1, len(table) + 1)
    pct = st.column_config.NumberColumn(format="%.2f %%")
    st.dataframe(
        table,
        hide_index=True,
        use_container_width=True,
        key=f"{key_prefix}_table",
        column_config={
            "Rang": st.column_config.NumberColumn(width="small"),
            "Anteil %": pct,
            "Rendite %": pct,
            "Volatilität % p.a.": pct,
            "Max. Drawdown %": pct,
            f"Abstand {benchmark_name} (pp)": st.column_config.NumberColumn(format="%+.2f pp"),
        },
    )
    bm_text = f"{benchmark_return:+.2f} %" if benchmark_return is not None else "N/A"
    st.caption(
        f"Rendite {benchmark_label} im Zeitraum: **{bm_text}**. "
        "Volatilität = annualisierte Standardabweichung der Renditen je Kursbalken. "
        "Max. Drawdown = größter Rückgang von einem Höchststand im Zeitraum. "
        f"Abstand = Rendite minus Rendite des {benchmark_name} in Prozentpunkten. "
        "Spaltenköpfe anklicken, um anders zu sortieren."
    )
