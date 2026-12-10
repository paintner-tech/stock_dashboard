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


def build_ranking_table(rows):
    """Erstellt die Rangliste als DataFrame, sortiert nach Rendite absteigend.

    rows: Liste von dicts mit name, ticker und den Schlüsseln aus compute_metrics.
    """
    columns = ["Rang", "Aktie", "Ticker", "Rendite %", "Volatilität % p.a.",
               "Max. Drawdown %", "Abstand MSCI World (pp)"]
    if not rows:
        return pd.DataFrame(columns=columns)
    df = pd.DataFrame([{
        "Aktie": r["name"],
        "Ticker": r["ticker"],
        "Rendite %": r["return"],
        "Volatilität % p.a.": r["volatility"],
        "Max. Drawdown %": r["max_drawdown"],
        "Abstand MSCI World (pp)": r["vs_benchmark"],
    } for r in rows])
    df = df.sort_values("Rendite %", ascending=False, na_position="last").reset_index(drop=True)
    df.insert(0, "Rang", range(1, len(df) + 1))
    return df[columns]


def show_comparison_tab(tickers, timeframe, timeframe_label, load_stock_data):
    """Zeichnet den Tab "Vergleich & Rangliste".

    load_stock_data ist die gecachte Ladefunktion aus app.py und liefert
    (hist, info) mit Kursen in EUR.
    """
    st.subheader(f"Vergleich & Rangliste | Zeitraum: {timeframe_label}")

    data = {}
    failed = []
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

    benchmark_close = None
    benchmark_return = None
    try:
        bm_hist, _ = load_stock_data(BENCHMARK_TICKER, timeframe)
        if not bm_hist.empty:
            benchmark_close = _clean_close(bm_hist["Close"])
            benchmark_return = total_return_pct(benchmark_close)
    except Exception:
        benchmark_close = None

    if failed:
        st.warning("Keine Kursdaten für: " + ", ".join(failed))
    if benchmark_return is None:
        st.warning(f"Benchmark {BENCHMARK_LABEL} konnte nicht geladen werden, "
                   "der Abstand zum MSCI World bleibt leer.")
    if not data:
        st.info("Für diese Auswahl liegen keine Kursdaten vor.")
        return

    # --- Steuerung ---
    c1, c2, c3 = st.columns([2, 1, 1])
    with c1:
        mode = st.radio("Anzeigen:", [FILTER_ALL, FILTER_TOP, FILTER_FLOP], horizontal=True,
                        key="cmp_filter_mode",
                        help="Top/Flop nach Rendite im gewählten Zeitraum")
    with c2:
        n = st.number_input("Anzahl:", min_value=1, max_value=50,
                            value=5, step=1, key="cmp_filter_n",
                            disabled=(mode == FILTER_ALL))
    with c3:
        log_scale = st.toggle("Logarithmische Skala", value=True, key="cmp_log_scale")
        show_benchmark = st.toggle("MSCI World einblenden", value=True, key="cmp_show_benchmark",
                                   disabled=benchmark_close is None or benchmark_close.empty)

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
    if show_benchmark and benchmark_close is not None and not benchmark_close.empty:
        norm_bm = normalize_to_100(benchmark_close)
        fig.add_trace(go.Scatter(
            x=norm_bm.index, y=norm_bm, mode="lines", name=BENCHMARK_LABEL,
            line=dict(color="black", width=2, dash="dash"),
            hovertemplate=f"{BENCHMARK_LABEL}<br>%{{x|%d.%m.%Y %H:%M}}<br>%{{y:.1f}}<extra></extra>",
        ))
    fig.add_hline(y=100, line=dict(color="gray", width=1, dash="dot"))
    fig.update_layout(
        height=480,
        margin=dict(l=20, r=20, t=60, b=20),
        yaxis=dict(type="log" if log_scale else "linear", title="Index (Start = 100)"),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        hovermode="x unified" if len(selected) <= 8 else "closest",
    )
    st.plotly_chart(fig, use_container_width=True)
    if log_scale:
        st.caption("Logarithmische Skala: Gleiche Abstände entsprechen gleichen prozentualen "
                   "Veränderungen. So bleiben auch kleinere Kursbewegungen sichtbar.")

    # --- Rangliste ---
    st.markdown("#### Rangliste der Einzelpositionen")
    rows = [{"ticker": t, "name": data[t][1], **metrics[t]} for t in selected]
    table = build_ranking_table(rows)
    if mode == FILTER_FLOP:
        table = table.sort_values("Rendite %", ascending=True).reset_index(drop=True)
        table["Rang"] = range(1, len(table) + 1)
    pct = st.column_config.NumberColumn(format="%.2f %%")
    st.dataframe(
        table,
        hide_index=True,
        use_container_width=True,
        column_config={
            "Rang": st.column_config.NumberColumn(width="small"),
            "Rendite %": pct,
            "Volatilität % p.a.": pct,
            "Max. Drawdown %": pct,
            "Abstand MSCI World (pp)": st.column_config.NumberColumn(format="%+.2f pp"),
        },
    )
    bm_text = f"{benchmark_return:+.2f} %" if benchmark_return is not None else "N/A"
    st.caption(
        f"Rendite {BENCHMARK_LABEL} im Zeitraum: **{bm_text}**. "
        "Volatilität = annualisierte Standardabweichung der Renditen je Kursbalken. "
        "Max. Drawdown = größter Rückgang von einem Höchststand im Zeitraum. "
        "Abstand = Rendite der Aktie minus Rendite des MSCI World in Prozentpunkten. "
        "Spaltenköpfe anklicken, um anders zu sortieren."
    )
