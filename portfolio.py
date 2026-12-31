"""Portfolio-Dashboard: eigene Aktien und ETFs mit Stückzahl auswerten."""


import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
import yfinance as yf

import portfolio_analysis as pa
from comparison import render_comparison
from buy_and_hold_score import calculate_buy_and_hold_details
from buffett_score import calculate_buffett_score
from trading_score import calculate_trading_score
from fundamental_analysis import show_fundamental_analysis

try:
    from chart_analysis import show_chart_analysis_dialog
except ImportError:  # pragma: no cover - wird in app.py bereits gemeldet
    show_chart_analysis_dialog = None


BENCHMARKS = {
    "MSCI World (iShares Core, EUR)": "EUNL.DE",
    "FTSE All-World (Vanguard, EUR)": "VWCE.DE",
    "S&P 500": "^GSPC",
    "DAX": "^GDAXI",
    "Euro Stoxx 50": "^STOXX50E",
    "Nasdaq 100": "^NDX",
    "Kein Benchmark": None,
}
CACHE_TTL = 3600


# ---------------------------------------------------------------------------
# Daten laden (gecacht)
# ---------------------------------------------------------------------------

@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def load_info(ticker):
    try:
        return dict(yf.Ticker(ticker).info or {})
    except Exception:
        return {}


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def load_fund_data(ticker):
    """Sektoren, Anlageklassen und Top-Holdings eines ETFs (falls verfügbar)."""
    result = {"sectors": {}, "assets": {}, "top_holdings": None}
    try:
        fd = yf.Ticker(ticker).funds_data
    except Exception:
        return result
    for key, attr in (("sectors", "sector_weightings"), ("assets", "asset_classes")):
        try:
            result[key] = dict(getattr(fd, attr) or {})
        except Exception:
            pass
    try:
        th = fd.top_holdings
        if th is not None and not th.empty:
            result["top_holdings"] = th.reset_index()
    except Exception:
        pass
    return result


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def load_history_eur(ticker, period, currency):
    """Tägliche Schlusskurse in EUR, mit tagesgenauem Wechselkurs."""
    stock = yf.Ticker(ticker)
    hist = stock.history(period=period, interval="1d", auto_adjust=True)
    if hist.empty:
        return pd.Series(dtype=float)
    # Waehrung bevorzugt aus den Metadaten der Kursdaten: Begrenzt Yahoo die
    # info-Abfrage, fehlt dort die Waehrung und es wuerde EUR angenommen.
    try:
        currency = (stock.history_metadata or {}).get("currency") or currency
    except Exception:
        pass
    iso, _ = pa.normalize_currency(currency)
    fx = None
    if iso != "EUR":
        fx_hist = yf.Ticker(f"EUR{iso}=X").history(period=period, interval="1d")
        fx = fx_hist["Close"] if not fx_hist.empty else None
    return pa.convert_close_to_eur(hist["Close"], currency, fx).rename(ticker)


def _fmt_eur(value):
    if value is None:
        return "N/A"
    return f"{value:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


def _fmt_pct(value, signed=True):
    if value is None or pd.isna(value):
        return "N/A"
    return f"{value:+.2f} %" if signed else f"{value:.2f} %"


# ---------------------------------------------------------------------------
# Sidebar: Positionen verwalten
# ---------------------------------------------------------------------------

def _sidebar(portfolio):
    st.sidebar.header("💼 Portfolio verwalten")

    query = st.sidebar.text_input("Aktie/ETF suchen (Name, Ticker, ISIN):", key="pf_search").strip()
    if query:
        try:
            quotes = yf.Search(query).quotes
        except Exception:
            quotes = []
            st.sidebar.error("Fehler bei der Suche.")
        if quotes:
            options = {}
            for q in quotes:
                sym = q.get("symbol")
                name = q.get("shortname", q.get("longname", sym))
                label = f"{name} ({sym}) [{q.get('exchange', 'N/A')}] · {q.get('quoteType', '')}"
                options[label] = sym
            label = st.sidebar.selectbox("Suchergebnisse:", list(options), key="pf_result")
            shares = st.sidebar.number_input("Stückzahl:", min_value=0.0, value=1.0, step=1.0,
                                             format="%.4f", key="pf_shares")
            symbol = options[label]
            quote_type = next((q.get("quoteType", "") for q in quotes if q.get("symbol") == symbol), "")
            core = st.sidebar.checkbox(
                "Core-Position", value=quote_type.upper() in pa.ETF_TYPES, key=f"pf_core_{symbol}",
                help="Core = langfristige Basis des Depots (typisch breite ETFs). "
                     "Nicht-Core = Beimischungen, z. B. Einzelaktien oder Themen-ETFs.")
            if st.sidebar.button("➕ Ins Portfolio übernehmen", use_container_width=True):
                if shares <= 0:
                    st.sidebar.warning("Bitte eine Stückzahl größer 0 eingeben.")
                else:
                    is_new = pa.add_position(portfolio, symbol, float(shares), core)
                    pa.save_portfolio(portfolio)
                    st.toast(f"{options[label]} {'hinzugefügt' if is_new else 'aufgestockt'}.")
                    st.rerun()
        elif not quotes and query:
            st.sidebar.info("Keine Ergebnisse gefunden.")

    st.sidebar.divider()
    st.sidebar.header("📅 Analyse-Einstellungen")
    bench_labels = list(BENCHMARKS)
    bench_values = list(BENCHMARKS.values())
    b_idx = bench_values.index(portfolio["benchmark"]) if portfolio["benchmark"] in bench_values else 0
    benchmark = BENCHMARKS[st.sidebar.selectbox("Benchmark:", bench_labels, index=b_idx, key="pf_bench")]

    if benchmark != portfolio["benchmark"]:
        portfolio["benchmark"] = benchmark
        pa.save_portfolio(portfolio)

    st.sidebar.caption("🔒 Deine Bestände liegen nur lokal in `config/portfolio.json` "
                       "und werden nicht in Git eingecheckt.")
    return benchmark


def _position_editor(portfolio, rows):
    """Tabelle zum Ändern von Stückzahl und Core-Einstufung (alle Positionen)."""
    names = {r["ticker"]: r["name"] for r in rows}
    with st.expander("✏️ Positionen bearbeiten: Ticker, Stückzahl, Core / Nicht-Core, löschen"):
        df = pd.DataFrame(portfolio["positions"]).rename(
            columns={"ticker": "Ticker", "shares": "Stück", "core": "Core"})
        df.insert(0, "Name", df["Ticker"].map(names).fillna(df["Ticker"]))
        df["Core"] = df["Core"].fillna(False).astype(bool)
        df["Löschen"] = False
        st.caption("Haken bei **Core** = Basis des Depots. Fehlen für eine Position die Kurse, "
                   "den **Ticker** so eintragen, wie ihn Yahoo Finance kennt (z. B. BMW.DE). "
                   "Nach dem Ändern auf „Speichern“ klicken.")
        edited = st.data_editor(
            df, hide_index=True, use_container_width=True, key="pf_editor",
            column_config={
                "Name": st.column_config.TextColumn(disabled=True),
                "Ticker": st.column_config.TextColumn(help="Ticker bei Yahoo Finance, z. B. BMW.DE"),
                "Stück": st.column_config.NumberColumn(min_value=0.0, step=1.0, format="%.4f"),
                "Core": st.column_config.CheckboxColumn(help="Core-Position (Basis des Depots)"),
                "Löschen": st.column_config.CheckboxColumn(help="Position beim Speichern entfernen"),
            },
        )
        if st.button("💾 Änderungen speichern", key="pf_save"):
            positions, error = pa.edited_positions([
                {"ticker": row["Ticker"], "shares": row["Stück"], "core": row["Core"],
                 "delete": row["Löschen"]}
                for _, row in edited.iterrows()
            ])
            if error:
                st.error(error)
            else:
                portfolio["positions"] = positions
                pa.save_portfolio(portfolio)
                st.rerun()


# ---------------------------------------------------------------------------
# Daten für alle Positionen zusammenstellen
# ---------------------------------------------------------------------------

def _collect(portfolio):
    """Lädt Infos und Kurse aller Positionen (immer HISTORY_PERIOD)."""
    rows, series, errors = [], {}, []
    needs_save = False
    progress = st.progress(0.0, text="Lade Kursdaten …")
    positions = portfolio["positions"]
    for i, pos in enumerate(positions):
        ticker = pos["ticker"]
        progress.progress((i + 1) / len(positions), text=f"Lade {ticker} …")
        info = load_info(ticker)
        try:
            close = load_history_eur(ticker, pa.HISTORY_PERIOD, info.get("currency", "EUR"))
        except Exception as exc:
            close = pd.Series(dtype=float)
            errors.append(f"{ticker}: {exc}")
        if close.empty:
            errors.append(f"{ticker}: keine Kursdaten. Den Ticker kannst du oben unter "
                          "„Positionen bearbeiten“ ändern.")
        else:
            series[ticker] = close

        if pos.get("core") is None and info:
            pos["core"] = pa.default_core(info)
            needs_save = True
        fund = load_fund_data(ticker) if pa.is_etf(info) else {}
        price = float(close.dropna().iloc[-1]) if not close.dropna().empty else None
        value = price * pos["shares"] if price is not None else 0.0
        rows.append({
            "ticker": ticker,
            "name": info.get("shortName") or info.get("longName") or ticker,
            "shares": pos["shares"],
            "price": price,
            "value": value,
            "perf": None,
            "core": bool(pos.get("core")),
            "info": info,
            "is_etf": pa.is_etf(info),
            "fund_sectors": fund.get("sectors"),
            "fund_assets": fund.get("assets"),
            "top_holdings": fund.get("top_holdings"),
            **pa.position_scores(info),
        })
    progress.empty()
    if needs_save:
        pa.save_portfolio(portfolio)
    return rows, series, errors


# ---------------------------------------------------------------------------
# Auswahl oberhalb der Tabs: Gruppe und Zeitraum
# ---------------------------------------------------------------------------

def _group_control(portfolio):
    mode = st.segmented_control("Auswertung für:", pa.FILTER_MODES, default="Alle",
                                key="pf_group", help="Core = Basis des Depots, Nicht-Core = Beimischungen. "
                                "Einstufung oben unter „Positionen bearbeiten“.")
    return mode or "Alle"


def _range_control(portfolio, first, last):
    """Schnellbuttons und Datums-Slider. Gibt (Start, Ende) als Timestamp zurück."""
    first_d, last_d = first.date(), last.date()

    def preset_dates(preset):
        return pa.preset_start(preset, first, last).date(), last_d

    def on_preset():
        preset = st.session_state.get("pf_preset")
        if preset:
            st.session_state["pf_range"] = preset_dates(preset)
            portfolio["range"] = preset
            pa.save_portfolio(portfolio)

    def on_slider():
        # Wer den Slider bewegt, hat einen eigenen Zeitraum: kein Button mehr aktiv.
        st.session_state["pf_preset"] = None

    if "pf_preset" not in st.session_state:
        st.session_state["pf_preset"] = portfolio["range"]
    current = st.session_state.get("pf_range")
    if current is None:
        current = preset_dates(st.session_state["pf_preset"] or "1J")
    # Nach neuen Daten oder einem Filterwechsel muss der Bereich in die Grenzen passen.
    start_d = min(max(current[0], first_d), last_d)
    end_d = min(max(current[1], start_d), last_d)
    if st.session_state.get("pf_preset"):
        start_d, end_d = preset_dates(st.session_state["pf_preset"])
    st.session_state["pf_range"] = (start_d, end_d)

    col_a, col_b = st.columns([1, 1])
    with col_a:
        st.segmented_control("Zeitraum:", pa.RANGE_PRESETS, key="pf_preset", on_change=on_preset)
    with col_b:
        if first_d < last_d:
            st.slider("Zeitraum frei wählen:", min_value=first_d, max_value=last_d, key="pf_range",
                      format="DD.MM.YYYY", on_change=on_slider)
    start_d, end_d = st.session_state["pf_range"]
    if start_d >= end_d:
        start_d = first_d
    return pd.Timestamp(start_d), pd.Timestamp(end_d)


# ---------------------------------------------------------------------------
# Tabs
# ---------------------------------------------------------------------------

def _tab_overview(rows, total, values, mode, group_share):
    stocks = [r for r in rows if not r["is_etf"]]
    etfs = [r for r in rows if r["is_etf"]]
    change = None
    if values is not None and len(values) >= 2:
        change = values.iloc[-1] - values.iloc[0]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("💶 Depotwert", _fmt_eur(total),
              delta=f"{_fmt_eur(change)} im Zeitraum" if change is not None else None)
    c2.metric("📦 Positionen", f"{len(rows)}")
    c3.metric("🏢 Aktien / 🧺 ETFs", f"{len(stocks)} / {len(etfs)}")
    if mode == "Alle":
        core_share = sum(r["weight"] for r in rows if r["core"])
        c4.metric("🧱 Core / Nicht-Core", f"{core_share:.0f} % / {100 - core_share:.0f} %")
    else:
        c4.metric(f"🧱 Anteil {mode} am Gesamtdepot", f"{group_share:.1f} %")

    table = pd.DataFrame([{
        "Name": r["name"],
        "Ticker": r["ticker"],
        "Typ": "ETF" if r["is_etf"] else "Aktie",
        "Core": "Core" if r["core"] else "Nicht-Core",
        "Stück": r["shares"],
        "Kurs (EUR)": r["price"],
        "Wert (EUR)": r["value"],
        "Anteil %": r["weight"],
        "Zeitraum %": r["perf"],
        "B&H": r["bh"],
        "Buffett": r["buffett"],
        "Sektor": pa.SECTOR_LABELS.get(r["info"].get("sector"), r["info"].get("sector"))
                  if not r["is_etf"] else "ETF",
    } for r in rows]).sort_values("Wert (EUR)", ascending=False)

    st.dataframe(
        table, hide_index=True, use_container_width=True,
        column_config={
            "Stück": st.column_config.NumberColumn(format="%.4g"),
            "Kurs (EUR)": st.column_config.NumberColumn(format="%.2f €"),
            "Wert (EUR)": st.column_config.NumberColumn(format="%.2f €"),
            "Anteil %": st.column_config.ProgressColumn(format="%.1f %%", min_value=0, max_value=100),
            "Zeitraum %": st.column_config.NumberColumn(format="%+.2f %%"),
            "B&H": st.column_config.NumberColumn(format="%d"),
            "Buffett": st.column_config.NumberColumn(format="%d"),
        },
    )

    st.caption("Tipp: Ein Klick auf eine Spaltenüberschrift sortiert die Tabelle, z. B. nach Core.")

    fig = px.sunburst(table, path=["Core", "Name"], values="Wert (EUR)")
    fig.update_traces(textinfo="label+percent root",
                      hovertemplate="%{label}<br>%{value:,.2f} €<br>%{percentRoot:.1%}<extra></extra>")
    fig.update_layout(height=420, margin=dict(l=10, r=10, t=40, b=10),
                      title="Gewichtung nach Depotwert (innen Core / Nicht-Core)")
    st.plotly_chart(fig, use_container_width=True)


def _benchmark_short(benchmark):
    """Kurzname des Benchmarks für Legenden, z. B. "MSCI World"."""
    label = next((k for k, v in BENCHMARKS.items() if v == benchmark), "Benchmark")
    return label.split(" (")[0] if benchmark else "Benchmark"


def _dip_section(values_full, bench_full, start, bench_name):
    """Abstand zum Allzeithoch von Benchmark und Depot mit Nachkauf-Stufen."""
    levels = pa.DIP_LEVELS
    st.markdown("#### 🎯 Abstand zum Allzeithoch & Nachkauf-Stufen")
    candidates = ((bench_name, bench_full, "#ff7f0e"), ("Mein Depot", values_full, "#1f77b4"))
    items = [(name, s, color, pa.distance_from_high(s)) for name, s, color in candidates]
    items = [it for it in items if it[3] is not None]
    if not items:
        st.info("Für den Abstand zum Hoch liegen keine Kursdaten vor.")
        return

    cols = st.columns(len(items))
    for col, (name, _, _, d) in zip(cols, items):
        stage, nxt, rest = pa.dip_stage(d["pct"], levels)
        if stage is not None:
            signal = f"🟢 Nachkauf-Stufe −{stage} % erreicht"
            if nxt is not None:
                signal += f" · noch {rest:.1f} %-Pkt. bis −{nxt} %"
        else:
            signal = f"⚪ noch {rest:.1f} %-Pkt. bis zur Stufe −{nxt} %"
        col.metric(f"{name}: Abstand zum Allzeithoch", _fmt_pct(d["pct"]),
                   help=f"Hoch am {d['high_date']:%d.%m.%Y}, letzter Wert {d['last_date']:%d.%m.%Y}.")
        col.markdown(signal)
        col.caption(f"Allzeithoch {d['high_date']:%d.%m.%Y} · "
                    + " · ".join(f"−{lvl} % bei {_fmt_eur(d['high'] * (1 - lvl / 100))}" for lvl in levels))

    fig = go.Figure()
    lo = 0.0
    for name, s, color, _ in items:
        dd = pa.drawdown_series(s.dropna()).loc[lambda x: x.index >= start]
        if dd.empty:
            continue
        lo = min(lo, dd.min())
        fig.add_trace(go.Scatter(x=dd.index, y=dd, mode="lines", name=name, line=dict(width=2, color=color),
                                 hovertemplate="%{x|%d.%m.%Y}<br>%{y:.2f} %<extra>" + name + "</extra>"))
    for lvl, dash in zip(levels, ("dot", "dash", "solid")):
        fig.add_hline(y=-lvl, line=dict(color="#2ca02c", width=1, dash=dash),
                      annotation_text=f"−{lvl} %", annotation_position="bottom right")
    fig.update_yaxes(title="Abstand zum Allzeithoch", ticksuffix=" %",
                     range=[min(lo, -max(levels)) * 1.1, 1])
    fig.update_layout(height=340, margin=dict(l=20, r=20, t=20, b=20), hovermode="x unified",
                      legend=dict(orientation="h", y=-0.2))
    st.plotly_chart(fig, use_container_width=True)
    st.caption("Das Allzeithoch bezieht sich auf die gesamte geladene Historie (bis zu 10 Jahre), "
               "unabhängig vom gewählten Zeitraum; der Chart zeigt den gewählten Zeitraum. "
               "Der Depotwert rechnet mit deinen heutigen Stückzahlen. Grüne Linien = Nachkauf-Stufen.")


def _tab_chart(rows, prices, values, bench, late, mode, bench_name="Benchmark",
               values_full=None, bench_full=None):
    if values is None or len(values) < 2:
        st.warning("Für den Gesamtchart liegen zu wenige Kursdaten vor.")
        return
    if late:
        st.info("Der Chart beginnt erst am " + values.index[0].strftime("%d.%m.%Y") +
                ", weil für " + ", ".join(late) + " vorher keine Kurse vorliegen.")

    views = ["💶 Depotwert in EUR", "📊 Positionen im Vergleich (%)", "🏁 Benchmark-Vergleich (%)"]
    if mode == "Alle":
        views.append("🧱 Core vs. Nicht-Core (%)")
    view = st.radio("Ansicht", views, horizontal=True, key="pf_chart_view")

    fig = go.Figure()
    bench_eur = None
    if view.startswith("💶"):
        fig.add_trace(go.Scatter(x=values.index, y=values, mode="lines", fill="tozeroy",
                                 name="Depotwert", line=dict(width=2, color="#1f77b4"),
                                 hovertemplate="%{x|%d.%m.%Y}<br>%{y:,.2f} €<extra>Depotwert</extra>"))
        lo, hi = values.min(), values.max()
        if bench is not None and len(bench) >= 2:
            if st.checkbox(f"{bench_name} einblenden (auf den Depotwert am Start normiert)", value=True,
                           key="pf_chart_bench_eur"):
                bench_eur = pa.scale_to_reference(bench, values)
            if bench_eur is not None:
                fig.add_trace(go.Scatter(x=bench_eur.index, y=bench_eur, mode="lines", name=bench_name,
                                         line=dict(width=2, color="#ff7f0e"),
                                         hovertemplate="%{x|%d.%m.%Y}<br>%{y:,.2f} €<extra>" +
                                         bench_name + "</extra>"))
                lo, hi = min(lo, bench_eur.min()), max(hi, bench_eur.max())
        pad = (hi - lo) * 0.1 or hi * 0.05
        fig.update_yaxes(range=[lo - pad, hi + pad], title="EUR")
    elif view.startswith("📊"):
        names = {r["ticker"]: r["name"] for r in rows}
        norm = pa.normalize_pct(prices)
        for t in norm.columns:
            fig.add_trace(go.Scatter(x=norm.index, y=norm[t], mode="lines", name=names.get(t, t),
                                     hovertemplate="%{x|%d.%m.%Y}<br>%{y:+.2f} %<extra>" + t + "</extra>"))
        fig.add_trace(go.Scatter(x=values.index, y=pa.normalize_pct(values), mode="lines",
                                 name="Gesamtdepot", line=dict(width=4, color="black", dash="dot")))
        fig.update_yaxes(title="Veränderung %", ticksuffix=" %")
    elif view.startswith("🧱"):
        shares = {r["ticker"]: r["shares"] for r in rows}
        for label, flag, color in (("Core", True, "#1f77b4"), ("Nicht-Core", False, "#ff7f0e")):
            cols = [r["ticker"] for r in rows if r["core"] == flag and r["ticker"] in prices.columns]
            if cols:
                group = pa.portfolio_value_series(prices[cols], shares)
                fig.add_trace(go.Scatter(x=group.index, y=pa.normalize_pct(group), mode="lines",
                                         name=label, line=dict(width=3, color=color)))
        fig.add_trace(go.Scatter(x=values.index, y=pa.normalize_pct(values), mode="lines",
                                 name="Gesamtdepot", line=dict(width=2, color="black", dash="dot")))
        fig.update_yaxes(title="Veränderung %", ticksuffix=" %")
    else:
        fig.add_trace(go.Scatter(x=values.index, y=pa.normalize_pct(values), mode="lines",
                                 name="Mein Depot", line=dict(width=3, color="#1f77b4")))
        if bench is not None and len(bench) >= 2:
            fig.add_trace(go.Scatter(x=bench.index, y=pa.normalize_pct(bench), mode="lines",
                                     name="Benchmark", line=dict(width=2, color="#ff7f0e")))
        else:
            st.info("Kein Benchmark gewählt oder keine Benchmark-Daten verfügbar.")
        fig.update_yaxes(title="Veränderung %", ticksuffix=" %")

    fig.update_layout(height=480, margin=dict(l=20, r=20, t=30, b=20), hovermode="x unified",
                      legend=dict(orientation="h", y=-0.15))
    st.plotly_chart(fig, use_container_width=True)
    if bench_eur is not None:
        diff = values.iloc[-1] - bench_eur.iloc[-1]
        st.caption(f"**{bench_name}** startet mit dem Depotwert vom {bench_eur.index[0]:%d.%m.%Y} "
                   f"({_fmt_eur(bench_eur.iloc[0])}) und zeigt, was daraus im {bench_name} geworden wäre: "
                   f"heute {_fmt_eur(bench_eur.iloc[-1])}. Dein Depot liegt mit {_fmt_eur(values.iloc[-1])} "
                   f"{'darüber' if diff >= 0 else 'darunter'} ({'+' if diff >= 0 else '−'}{_fmt_eur(abs(diff))}).")
    st.caption("Der Verlauf rechnet mit deinen **heutigen** Stückzahlen: So hätte sich das jetzige Depot "
               "im Zeitraum entwickelt. Käufe/Verkäufe in der Vergangenheit sind nicht berücksichtigt. "
               "Kurse sind dividendenbereinigt und tagesgenau in EUR umgerechnet.")

    _dip_section(values_full, bench_full if bench is not None else None, values.index[0], bench_name)

    # --- Kennzahlen ---
    st.markdown("#### 📐 Risiko- & Renditekennzahlen")
    m = pa.performance_metrics(values, bench)
    c = st.columns(4)
    c[0].metric("Rendite Zeitraum", _fmt_pct(m["total_return"]),
                delta=(f"{m['total_return'] - m['benchmark_return']:+.2f} %-Pkt. vs. Benchmark"
                       if m["benchmark_return"] is not None and m["total_return"] is not None else None))
    c[1].metric("Rendite p.a.", _fmt_pct(m["cagr"]), help="Nur ab einem Zeitraum von 1 Jahr.")
    c[2].metric("Volatilität p.a.", _fmt_pct(m["volatility"], signed=False),
                help="Schwankungsbreite der Tagesrenditen, aufs Jahr hochgerechnet.")
    c[3].metric("Max. Drawdown", _fmt_pct(m["max_drawdown"]),
                help="Größter Verlust vom bisherigen Höchststand im Zeitraum.")
    c = st.columns(4)
    c[0].metric("Bester Tag", _fmt_pct(m["best_day"]))
    c[1].metric("Schlechtester Tag", _fmt_pct(m["worst_day"]))
    c[2].metric("Beta zum Benchmark", f"{m['beta']:.2f}" if m["beta"] is not None else "N/A",
                help="1 = schwankt wie der Benchmark, >1 stärker, <1 schwächer.")
    c[3].metric("Korrelation zum Benchmark",
                f"{m['correlation']:.2f}" if m["correlation"] is not None else "N/A")

    col_a, col_b = st.columns(2)
    with col_a:
        dd = pa.drawdown_series(values)
        fig_dd = go.Figure(go.Scatter(x=dd.index, y=dd, fill="tozeroy", mode="lines",
                                      line=dict(color="#d62728")))
        fig_dd.update_layout(title="Drawdown (Abstand zum Hoch)", height=300,
                             margin=dict(l=10, r=10, t=40, b=10), yaxis=dict(ticksuffix=" %"))
        st.plotly_chart(fig_dd, use_container_width=True)
    with col_b:
        shares = {r["ticker"]: r["shares"] for r in rows}
        contrib = pd.Series({
            t: (prices[t].iloc[-1] - prices[t].iloc[0]) * shares[t] for t in prices.columns
        }).sort_values()
        names = {r["ticker"]: r["name"] for r in rows}
        fig_c = go.Figure(go.Bar(
            x=contrib.values, y=[names.get(t, t) for t in contrib.index], orientation="h",
            marker_color=["#2ca02c" if v >= 0 else "#d62728" for v in contrib.values],
            hovertemplate="%{y}: %{x:,.2f} €<extra></extra>"))
        fig_c.update_layout(title="Beitrag zur Wertänderung (EUR)", height=300,
                            margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(fig_c, use_container_width=True)


def _tab_compare(rows, prices, bench, benchmark, total):
    """Normierte Wertentwicklung, Top/Flop-Filter und Rangliste der Positionen.

    Nutzt die schon geladenen Tageskurse in EUR (gewählter Zeitraum) und den in
    der Sidebar gewählten Benchmark.
    """
    data = {}
    for r in rows:
        if r["ticker"] in prices.columns:
            data[r["ticker"]] = (prices[r["ticker"]], " ".join(str(r["name"]).split()))
    weights = {r["ticker"]: r["value"] / total * 100 for r in rows if total}
    label = next((k for k, v in BENCHMARKS.items() if v == benchmark), "Benchmark")
    short = _benchmark_short(benchmark)
    render_comparison(data, bench, short, label, key_prefix="pf_cmp",
                      weights=weights, item_label="Position")
    st.caption("Der Anteil bezieht sich auf den heutigen Depotwert der gewählten Gruppe. "
               "Den Vergleichswert wählst du links unter „Benchmark“.")


def _tab_detail(rows, start, end, load_stock_data):
    labels = {f"{r['name']} ({r['ticker']})": r for r in sorted(rows, key=lambda r: -r["value"])}
    choice = st.selectbox("Position auswählen:", list(labels), key="pf_detail")
    r = labels[choice]
    info = r["info"]

    c = st.columns(4)
    c[0].metric("Stück", f"{r['shares']:g}")
    c[1].metric("Kurs (EUR)", _fmt_eur(r["price"]))
    c[2].metric("Positionswert", _fmt_eur(r["value"]), delta=_fmt_pct(r["perf"]) + " im Zeitraum")
    c[3].metric("Anteil an der Auswahl", f"{r['weight']:.1f} %",
                delta="Core" if r["core"] else "Nicht-Core", delta_color="off")

    try:
        hist, det_info = load_stock_data(r["ticker"], pa.yf_period_for(start))
        if not hist.empty:
            idx = pd.DatetimeIndex(hist.index)
            idx = idx.tz_localize(None) if idx.tz is not None else idx
            hist = hist[(idx.normalize() >= start) & (idx.normalize() <= end)]
    except Exception:
        hist, det_info = pd.DataFrame(), info

    if r["is_etf"]:
        st.info("ℹ️ ETF/Fonds: Buffett- und Buy-&-Hold-Score bewerten einzelne Unternehmen und werden "
                "für ETFs nicht berechnet. Der ETF zählt aber voll in die Diversifikationsanalyse.")
    else:
        bh = calculate_buy_and_hold_details(det_info, hist)
        scores = [
            ("🛡️ B&H Gesamt", bh["score"]), ("⭐ B&H Qualität", bh["quality_score"]),
            ("🏷️ B&H Bewertung", bh["valuation_score"]),
            ("🎩 Buffett Score", calculate_buffett_score(det_info, hist)),
            ("📈 Trading Score", calculate_trading_score(det_info, hist) if not hist.empty else None),
        ]
        cols = st.columns(5)
        for col, (label, val) in zip(cols, scores):
            col.metric(label, f"{val if val is not None else 'N/A'} / 100")
            if val is not None:
                col.progress(val / 100)

    if not hist.empty:
        fig = go.Figure(go.Scatter(x=hist.index, y=hist["Close"], mode="lines", name=r["ticker"],
                                   line=dict(width=2, color="#1f77b4")))
        fig.update_layout(height=380, margin=dict(l=20, r=20, t=20, b=20),
                          yaxis_title="EUR", xaxis=dict(rangeslider=dict(visible=True)))
        st.plotly_chart(fig, use_container_width=True)
        if show_chart_analysis_dialog and st.button(
                f"🔍 Erweiterte Chartanalyse für {r['ticker']} öffnen", use_container_width=True,
                key=f"pf_chart_btn_{r['ticker']}"):
            show_chart_analysis_dialog(r["ticker"], hist, det_info)
    else:
        st.warning("Keine Kursdaten verfügbar.")

    if r["is_etf"]:
        col_a, col_b = st.columns(2)
        with col_a:
            sectors = {pa.SECTOR_LABELS.get(pa.FUND_SECTOR_KEYS.get(k, k), k): v * 100
                       for k, v in (r["fund_sectors"] or {}).items() if v}
            if sectors:
                s = pd.Series(sectors).sort_values()
                fig_s = go.Figure(go.Bar(x=s.values, y=s.index, orientation="h"))
                fig_s.update_layout(title="Sektoren im ETF", height=380,
                                    margin=dict(l=10, r=10, t=40, b=10), xaxis=dict(ticksuffix=" %"))
                st.plotly_chart(fig_s, use_container_width=True)
            else:
                st.caption("Keine Sektordaten für diesen ETF verfügbar.")
        with col_b:
            th = r["top_holdings"]
            if th is not None:
                st.markdown("**Größte Positionen im ETF**")
                th = th.copy()
                if "Holding Percent" in th.columns:
                    th["Holding Percent"] = th["Holding Percent"] * 100
                st.dataframe(th, hide_index=True, use_container_width=True, column_config={
                    "Holding Percent": st.column_config.NumberColumn("Anteil", format="%.2f %%")})
            expense = info.get("netExpenseRatio") or info.get("annualReportExpenseRatio")
            if expense:
                st.write(f"**Laufende Kosten (TER):** {expense:.2f} %")
            if info.get("totalAssets"):
                st.write(f"**Fondsvolumen:** {info['totalAssets'] / 1e9:,.1f} Mrd.")
    else:
        st.markdown("---")
        show_fundamental_analysis(det_info)


def _tab_scores(rows, config, owned):
    stock_rows = [r for r in rows if not r["is_etf"]]
    if not stock_rows:
        st.info("Im Portfolio sind keine Einzelaktien. Die Scores bewerten Unternehmen; für reine ETF-Depots "
                "findest du Hinweise im Tab **Diversifikation**.")
        return

    bh, bh_cov = pa.weighted_score(rows, "bh")
    quality, _ = pa.weighted_score(rows, "quality")
    valuation, _ = pa.weighted_score(rows, "valuation")
    buffett, bf_cov = pa.weighted_score(rows, "buffett")

    st.markdown("#### 🏆 Portfolio-Scores (wertgewichtet, nur Aktien)")
    cols = st.columns(4)
    for col, (label, val) in zip(cols, [("🛡️ B&H Gesamt", bh), ("⭐ B&H Qualität", quality),
                                        ("🏷️ B&H Bewertung", valuation), ("🎩 Buffett Score", buffett)]):
        col.metric(label, f"{val:.0f} / 100" if val is not None else "N/A")
        if val is not None:
            col.progress(min(max(val / 100, 0.0), 1.0))
    st.caption(f"Berechnet über {bh_cov:.0f} % (B&H) bzw. {bf_cov:.0f} % (Buffett) des Depotwerts. "
               "ETFs und Aktien ohne ausreichende Fundamentaldaten sind ausgeklammert. "
               "Jede Aktie zählt mit ihrem Anteil am Wert.")

    # --- Treiber & Bremser ---
    st.markdown("#### ⚖️ Welche Positionen heben oder drücken den Score?")
    key = st.radio("Score:", ["Buy & Hold", "Buffett"], horizontal=True, key="pf_drag_key")
    skey, sval = ("bh", bh) if key == "Buy & Hold" else ("buffett", buffett)
    drag = pa.score_drag(rows, skey, sval)
    if drag:
        df = pd.DataFrame(drag)
        fig = go.Figure(go.Bar(
            x=df["effect"], y=[f"{n} ({s:.0f})" for n, s in zip(df["name"], df["score"])],
            orientation="h", marker_color=["#d62728" if e < 0 else "#2ca02c" for e in df["effect"]],
            hovertemplate="%{y}<br>Effekt: %{x:+.1f} Punkte<extra></extra>"))
        fig.update_layout(height=max(250, 32 * len(df)), margin=dict(l=10, r=10, t=10, b=10),
                          xaxis_title="Punkte über/unter dem Portfolio-Schnitt × Gewicht")
        st.plotly_chart(fig, use_container_width=True)
        worst = [d for d in drag if d["effect"] < -1][:3]
        if worst:
            st.markdown("**Größte Bremser:** " + ", ".join(
                f"{d['name']} (Score {d['score']:.0f}, Gewicht {d['weight']:.1f} %, {d['effect']:+.1f} Pkt.)"
                for d in worst))

    # --- Hebel ---
    st.markdown("#### 🎯 So könnten die Scores steigen")
    profile = pa.metric_profile(rows)
    prof_df = pd.DataFrame([
        {"Kennzahl": d["label"], "Depot-Schnitt": _fmt_metric(d["value"], d["fmt"]),
         "Ziel": ("≥ " if d["better"] == "high" else "≤ ") + _fmt_metric(d["target"], d["fmt"]),
         "B&H-Punkte": round(d["points"]),
         "Aktien außerhalb des Ziels": ", ".join(d["misses"][:6]) + (" …" if len(d["misses"]) > 6 else "")}
        for d in profile.values() if d is not None
    ])
    if not prof_df.empty:
        st.dataframe(prof_df, hide_index=True, use_container_width=True,
                     column_config={"B&H-Punkte": st.column_config.ProgressColumn(
                         min_value=0, max_value=100, format="%d")})
        st.caption("KGV und KBV sind harmonisch gemittelt (wie bei Indizes üblich). "
                   "B&H-Punkte: wertgewichtete Punkte je Kennzahl nach buy_and_hold_score.json.")

    recs = pa.score_recommendations(profile)
    if recs:
        for rec in recs:
            with st.container(border=True):
                st.markdown(f"**{rec['label']}** – Depot-Schnitt {_fmt_metric(rec['value'], rec['fmt'])}, "
                            f"nur {rec['points']:.0f} von 100 Punkten")
                st.write(rec["advice"])
                if rec.get("losses"):
                    st.caption("Mit Verlusten (Bewertungsteil = 0): " + ", ".join(rec["losses"]))
    else:
        st.success("Alle Kennzahlen liegen im Schnitt im guten Bereich (≥ 70 Punkte).")

    low_quality = [r for r in stock_rows if r["quality"] is not None and r["quality"] < 40]
    if low_quality:
        st.warning("Qualitätsdeckel: Bei " + ", ".join(r["name"] for r in low_quality) +
                   " liegt die Qualität unter 40. Der B&H-Score dieser Aktien ist auf maximal 59 begrenzt – "
                   "eine günstige Bewertung gleicht das nicht aus.")

    # --- Simulation mit Watchlist-Kandidaten ---
    st.markdown("#### 🧪 Simulation: Was bringt eine neue Position?")
    st.caption("Rechnet aus, wie sich die Portfolio-Scores und die Sektorstreuung ändern würden, wenn du "
               "einen Betrag in eine Aktie aus deinen Watchlist-Dashboards (oder einen eigenen Ticker) investierst.")
    total = sum(r["value"] for r in rows)
    c1, c2 = st.columns([1, 2])
    amount = c1.number_input("Betrag (EUR):", min_value=100.0, value=float(max(500, round(total * 0.05, -2))),
                             step=100.0, key="pf_sim_amount")
    extra = c2.text_input("Zusätzliche Ticker (kommagetrennt, optional):", key="pf_sim_extra")
    if st.toggle("Kandidaten berechnen (lädt Daten für alle Watchlist-Werte)", key="pf_sim_toggle"):
        candidates = []
        for tickers in (config or {}).get("categories", {}).values():
            candidates += [t for t in tickers if t not in owned and t not in candidates]
        candidates += [t.strip().upper() for t in extra.split(",")
                       if t.strip() and t.strip().upper() not in owned and t.strip().upper() not in candidates]
        sectors_now = pa.exposures(rows)["sector"]
        result = []
        with st.spinner("Berechne Kandidaten …"):
            for t in candidates:
                info = load_info(t)
                if not info or pa.is_etf(info):
                    continue
                sc = pa.position_scores(info)
                sector = pa.SECTOR_LABELS.get(info.get("sector"), info.get("sector") or "Unbekannt")
                new_bh = pa.simulate_addition(rows, "bh", amount, sc["bh"])
                new_bf = pa.simulate_addition(rows, "buffett", amount, sc["buffett"])
                result.append({
                    "Ticker": t, "Name": info.get("shortName", t), "Sektor": sector,
                    "B&H": sc["bh"], "Buffett": sc["buffett"],
                    "Δ B&H": (new_bh - bh) if new_bh is not None and bh is not None else None,
                    "Δ Buffett": (new_bf - buffett) if new_bf is not None and buffett is not None else None,
                    "Sektor-Anteil heute %": float(sectors_now.get(sector, 0.0)),
                })
        if result:
            df = pd.DataFrame(result)
            df["Rang"] = df[["Δ B&H", "Δ Buffett"]].fillna(-99).sum(axis=1) - df["Sektor-Anteil heute %"] / 20
            df = df.sort_values("Rang", ascending=False).drop(columns="Rang")
            st.dataframe(df, hide_index=True, use_container_width=True, column_config={
                "Δ B&H": st.column_config.NumberColumn(format="%+.1f"),
                "Δ Buffett": st.column_config.NumberColumn(format="%+.1f"),
                "Sektor-Anteil heute %": st.column_config.NumberColumn(format="%.1f %%"),
            })
            st.caption("Sortiert nach Score-Verbesserung, Kandidaten aus bisher schwach vertretenen Sektoren "
                       "rutschen nach oben. Dies ist eine Rechnung nach festen Regeln, keine Kaufempfehlung.")
        else:
            st.info("Keine bewertbaren Kandidaten gefunden.")


def _fmt_metric(value, fmt):
    if value is None:
        return "N/A"
    if fmt == "pct":
        return f"{value * 100:.1f} %"
    if fmt == "raw_pct":
        return f"{value:.0f} %"
    return f"{value:.1f}"


def _tab_diversification(rows, prices):
    exp = pa.exposures(rows)
    weights = {r["ticker"]: r["weight"] for r in rows}
    conc = pa.concentration(weights, [r["ticker"] for r in rows if r["is_etf"]])
    corr = pa.correlation_matrix(prices) if prices is not None and not prices.empty else None
    avg_corr = pa.average_pairwise_correlation(corr)

    c = st.columns(4)
    c[0].metric("Effektive Positionsanzahl", f"{conc['effective_n']:.1f}" if conc["effective_n"] else "N/A",
                help="1 / Summe der quadrierten Gewichte. Entspricht der Anzahl gleich großer Positionen "
                     "mit derselben Konzentration. ETFs gelten dabei als in sich voll gestreut.")
    c[1].metric("Größte Einzelaktie", f"{conc['top1']:.1f} %" if conc["top1"] is not None else "N/A")
    c[2].metric("Top 5 zusammen", f"{conc['top5']:.1f} %" if conc["top5"] is not None else "N/A")
    c[3].metric("Ø Korrelation", f"{avg_corr:.2f}" if avg_corr is not None else "N/A",
                help="Mittlere Korrelation der Tagesrenditen aller Positionspaare im gewählten Zeitraum.")

    st.markdown("#### 💡 Hinweise zur Streuung")
    icons = {"warn": "⚠️", "info": "💡", "ok": "✅"}
    for level, text in pa.diversification_findings(rows, exp, conc, avg_corr):
        st.markdown(f"{icons[level]} {text}")

    st.markdown("#### 🧩 Aufteilung")
    col_a, col_b = st.columns(2)
    for col, key, title in ((col_a, "sector", "Sektoren (ETFs durchgerechnet)"),
                            (col_b, "region", "Regionen")):
        s = exp[key]
        if not s.empty:
            fig = px.pie(names=s.index, values=s.values, hole=0.45, title=title)
            fig.update_traces(textposition="inside", textinfo="percent+label")
            fig.update_layout(height=380, margin=dict(l=10, r=10, t=40, b=10), showlegend=False)
            col.plotly_chart(fig, use_container_width=True)
    col_c, col_d = st.columns(2)
    for col, key, title in ((col_c, "currency", "Handelswährungen"), (col_d, "type", "Anlagetyp")):
        s = exp[key]
        if not s.empty:
            fig = go.Figure(go.Bar(x=s.values, y=s.index, orientation="h",
                                   hovertemplate="%{y}: %{x:.1f} %<extra></extra>"))
            fig.update_layout(title=title, height=260, margin=dict(l=10, r=10, t=40, b=10),
                              xaxis=dict(ticksuffix=" %"), yaxis=dict(autorange="reversed"))
            col.plotly_chart(fig, use_container_width=True)
    st.caption("Regionen von ETFs werden aus dem Fondsnamen abgeleitet, da yfinance keine Länderaufteilung "
               "liefert. Die Handelswährung eines ETFs sagt nichts über die Währungen seiner Inhalte aus.")

    if corr is not None:
        with st.expander("🔗 Korrelationsmatrix der Tagesrenditen"):
            names = {r["ticker"]: r["name"] for r in rows}
            labels = [names.get(t, t) for t in corr.columns]
            fig = go.Figure(go.Heatmap(z=corr.values, x=labels, y=labels, zmin=-1, zmax=1,
                                       colorscale="RdBu_r", text=corr.round(2).values,
                                       texttemplate="%{text}"))
            fig.update_layout(height=max(350, 40 * len(labels)), margin=dict(l=10, r=10, t=10, b=10))
            st.plotly_chart(fig, use_container_width=True)
            st.caption("Werte nahe 1: bewegen sich gleich. Nahe 0: unabhängig. Negativ: gegenläufig.")


# ---------------------------------------------------------------------------
# Einstiegspunkt
# ---------------------------------------------------------------------------

def show_portfolio_dashboard(load_stock_data, config=None):
    st.title("💼 Mein Portfolio (in EUR)")
    portfolio = pa.load_portfolio()
    benchmark = _sidebar(portfolio)

    if not portfolio["positions"]:
        st.info("Dein Portfolio ist noch leer. Suche links in der Sidebar nach einer Aktie oder einem ETF, "
                "gib die Stückzahl ein und übernimm sie ins Portfolio.")
        return

    # Der Platzhalter hält die Bearbeiten-Tabelle oben, gefüllt wird sie erst nach
    # dem Laden, damit vorbelegte Core-Werte und Namen schon sichtbar sind.
    editor_slot = st.container()
    all_rows, series, errors = _collect(portfolio)
    with editor_slot:
        _position_editor(portfolio, all_rows)
    for err in errors:
        st.warning(f"⚠️ {err}")

    mode = _group_control(portfolio)
    rows, group_share = pa.filter_rows(all_rows, mode)
    if not rows:
        st.info(f"Keine Positionen in der Gruppe **{mode}**. Die Einstufung änderst du oben "
                "unter „Positionen bearbeiten“.")
        return

    chart_series, short = pa.split_short_series({r["ticker"]: series[r["ticker"]]
                                                 for r in rows if r["ticker"] in series})
    if short:
        names = {r["ticker"]: r["name"] for r in rows}
        st.warning(
            "⚠️ Für " + ", ".join(f"**{names.get(t, t)}** ({t}, {series[t].dropna().shape[0]} Kurs(e))"
                                  for t in short) +
            " liefert Yahoo Finance zu wenige Kurse. Diese Positionen fehlen im Depot-Chart und in den "
            "Verlaufskennzahlen, zählen aber im Depotwert, in den Scores und in der Diversifikation. "
            "Oft hilft ein anderer Börsenplatz, z. B. `.DE` (Xetra) statt `.PA` oder `.L`. Den Ticker "
            "änderst du oben unter „Positionen bearbeiten“.")
    full_prices, late = pa.build_price_frame(chart_series)
    if full_prices.empty:
        st.warning("Für die Auswahl liegen keine Kursdaten vor.")
        return
    start, end = _range_control(portfolio, full_prices.index[0], full_prices.index[-1])
    prices = pa.slice_range(full_prices, start, end)
    if mode != "Alle":
        st.caption(f"Ausgewertet wird nur **{mode}**: {_fmt_eur(sum(r['value'] for r in rows))}, "
                   f"das sind {group_share:.1f} % des Gesamtdepots. Alle Anteile beziehen sich auf diese Auswahl.")

    values = None
    values_full = pa.portfolio_value_series(full_prices, {r["ticker"]: r["shares"] for r in rows})
    if len(prices) >= 1:
        values = pa.portfolio_value_series(prices, {r["ticker"]: r["shares"] for r in rows})
        for r in rows:
            col = prices[r["ticker"]].dropna() if r["ticker"] in prices.columns else pd.Series(dtype=float)
            if len(col) >= 2 and col.iloc[0] > 0:
                r["perf"] = (col.iloc[-1] / col.iloc[0] - 1) * 100

    bench = bench_full = None
    if benchmark:
        try:
            b_info = load_info(benchmark)
            bench_full = load_history_eur(benchmark, pa.HISTORY_PERIOD, b_info.get("currency", "EUR"))
            bench = pa.slice_range(bench_full, start, end)
            if values is not None and not bench.empty:
                bench = bench.loc[bench.index >= values.index[0]]
        except Exception:
            bench = bench_full = None

    total = sum(r["value"] for r in rows)
    tabs = st.tabs(["📋 Übersicht", "📈 Depot-Chart & Analyse", "🏁 Vergleich & Rangliste",
                    "🔍 Einzelanalyse", "🎯 Scores & Empfehlungen", "🧩 Diversifikation"])
    with tabs[0]:
        _tab_overview(rows, total, values, mode, group_share)
    with tabs[1]:
        _tab_chart(rows, prices, values, bench, late, mode, _benchmark_short(benchmark),
                   values_full, bench_full)
    with tabs[2]:
        _tab_compare(rows, prices, bench, benchmark, total)
    with tabs[3]:
        _tab_detail(rows, start, end, load_stock_data)
    with tabs[4]:
        _tab_scores(rows, config, {r["ticker"] for r in all_rows})
    with tabs[5]:
        _tab_diversification(rows, prices)

    st.caption("⚠️ Keine Anlageberatung. Scores und Hinweise beruhen auf festen Regeln und den Daten von "
               "Yahoo Finance, die unvollständig oder verzögert sein können.")
