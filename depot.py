"""Ansicht "Mein Depot": echte Buchungen (Kauf, Verkauf, Dividende, Split) in SQLite.

Die Daten liegen in config/depot.db (siehe depot_db.py). Alle Beträge werden
in EUR erfasst, so wie sie auf der Abrechnung des Brokers stehen.
"""

from datetime import date, timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yfinance as yf

import abrechnung_import as ai
import depot_analyse as da
import depot_db as db
import einstellungen as einst
import kurs_cache as kc
import pp_import
import sparplan_auto as auto
from depot_db import ARTEN, DIVIDENDE, KAUF, SPLIT, VERKAUF, BuchungsFehler
from ticker_search import ist_wkn, kennungen_aus_suchbegriff, wkn_zu_isin

ART_NAMEN = {SPLIT: "Split / Zusammenlegung"}
ETF_TYPES = ("ETF", "MUTUALFUND")


def _eur(value):
    if value is None:
        return "N/A"
    return f"{value:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


def _stk(value):
    return f"{value:.6f}".rstrip("0").rstrip(".").replace(".", ",")


def _art_text(b):
    """Buchungsart zur Anzeige, bei einem Split mit Verhältnis (z. B. „Zusammenlegung 9 → 8“)."""
    if b["art"] != SPLIT:
        return b["art"]
    name = "Zusammenlegung" if b["split_neu"] < b["split_alt"] else "Split"
    return f"{name} {_stk(b['split_alt'])} → {_stk(b['split_neu'])}"


def _pct(value):
    return "N/A" if value is None else f"{value:+.2f} %".replace(".", ",")


def _nonce(name):
    """Zähler für Widget-Schlüssel, damit Eingabefelder nach dem Speichern leer sind."""
    return st.session_state.setdefault(f"dp_nonce_{name}", 0)


def _reset(name):
    st.session_state[f"dp_nonce_{name}"] = _nonce(name) + 1


def _merke_meldung(text):
    """Meldung, die nach st.rerun() oben in der Ansicht angezeigt wird."""
    st.session_state["dp_meldung"] = text


# ---------------------------------------------------------------------------
# Kurse
# ---------------------------------------------------------------------------

def _kurse(conn, bedarf, erzwingen=False):
    """Tageskurse in EUR aus dem Kurs-Speicher (kurs_cache.py), bei Bedarf von Yahoo.

    bedarf: dict ticker -> erster benötigter Tag. Rückgabe: dict ticker ->
    Series in EUR oder None. Fehlgeschlagene Abrufe werden als Hinweis gezeigt.
    """
    if not bedarf:
        return {}
    alter = einst.lesen(conn, "kurse_max_alter_minuten")
    if kc.abruf_noetig(conn, bedarf, alter, erzwingen):
        with st.spinner(f"Lade Kurse von Yahoo Finance ({len(bedarf)} Wertpapier(e)) …"):
            kurse, fehler = kc.kurse_laden(conn, bedarf, alter, erzwingen, holen=kc.yahoo_holen)
    else:
        kurse, fehler = kc.kurse_laden(conn, bedarf, alter, holen=kc.yahoo_holen)
    if fehler:
        st.caption("⚠️ Abruf fehlgeschlagen, es werden die zuletzt gespeicherten Kurse verwendet: "
                   + ", ".join(fehler))
    return kurse


def _letzter_kurs(kurse):
    return float(kurse.iloc[-1]) if kurse is not None and not kurse.empty else None


# ---------------------------------------------------------------------------
# Tab: Bestand
# ---------------------------------------------------------------------------

def _tab_bestand(conn):
    alle = db.buchungen(conn)
    if not alle:
        st.info("Noch keine Buchungen. Lege im Tab **➕ Buchung erfassen** deinen ersten Kauf an.")
        return
    papiere = {w["id"]: w for w in db.wertpapiere(conn)}
    positionen = db.positionen_berechnen(alle)

    # Alle Kurse auf einmal: ab dem ersten Kauf je Wertpapier
    erster = {}
    for b in alle:
        erster.setdefault(b["wertpapier_id"], b["datum"])
    bedarf = {}
    for wp, ab in erster.items():
        t = papiere[wp]["ticker"]
        bedarf[t] = min(ab, bedarf.get(t, ab))
    c = st.columns([5, 1.3], vertical_alignment="center")
    neu_laden = c[1].button("🔄 Kurse neu laden", width="stretch", key="dp_kurse_neu",
                            help="Holt die Kurse sofort von Yahoo, ohne die eingestellte Wartezeit.")
    kurse_ticker = _kurse(conn, bedarf, erzwingen=neu_laden)
    kurse = {wp: kurse_ticker.get(papiere[wp]["ticker"]) for wp in erster}
    stand = kc.letzter_abruf(conn, bedarf)
    alter = einst.lesen(conn, "kurse_max_alter_minuten")
    c[0].caption((f"Kurse von Yahoo Finance, Stand {stand:%d.%m.%Y %H:%M} Uhr. " if stand else "")
                 + f"Sie werden nach {alter} Minuten neu geholt (einstellbar unter ⚙️ Einstellungen).")

    offen, geschlossen, ohne_kurs = [], [], []
    for wp_id, p in positionen.items():
        w = papiere[wp_id]
        zeile = {"Wertpapier": w["name"], "Ticker": w["ticker"], "Typ": w["typ"], **p}
        if p["stueck"] > 0:
            kurs = _letzter_kurs(kurse.get(wp_id))
            if kurs is None:
                ohne_kurs.append(w["ticker"])
            zeile["kurs"] = kurs
            zeile["kurswert"] = kurs * p["stueck"] if kurs is not None else None
            zeile["gewinn"] = zeile["kurswert"] - p["einstand"] if kurs is not None else None
            zeile["gewinn_pct"] = (zeile["gewinn"] / p["einstand"] * 100
                                   if kurs is not None and p["einstand"] > 0 else None)
            offen.append(zeile)
        else:
            geschlossen.append(zeile)
        zeile["wp_id"] = wp_id

    if ohne_kurs:
        st.warning("Kein aktueller Kurs in EUR für: " + ", ".join(ohne_kurs) +
                   ". Kurswert und Gewinn dieser Positionen fehlen in den Summen. "
                   "Den Ticker kannst du unter „✏️ Ticker ändern“ korrigieren.")
    _ticker_aendern(conn, papiere, positionen, ohne_kurs)

    einstand = sum(z["einstand"] for z in offen)
    kurswert = sum(z["kurswert"] for z in offen if z["kurswert"] is not None)
    einstand_mit_kurs = sum(z["einstand"] for z in offen if z["kurswert"] is not None)
    unrealisiert = kurswert - einstand_mit_kurs
    realisiert = sum(p["realisiert"] for p in positionen.values())
    div_netto = sum(p["dividenden_netto"] for p in positionen.values())
    kosten = sum(p["gebuehren"] for p in positionen.values())
    steuern = sum(p["steuern"] + p["quellensteuer"] for p in positionen.values())

    c = st.columns(3)
    c[0].metric("Depotwert", _eur(kurswert))
    c[1].metric("Einstand (offene Positionen)", _eur(einstand))
    c[2].metric("Kursgewinn offen", _eur(unrealisiert),
                delta=_pct(unrealisiert / einstand_mit_kurs * 100) if einstand_mit_kurs else None)
    c = st.columns(3)
    c[0].metric("Realisierte Gewinne", _eur(realisiert),
                help="Verkaufserlös nach Gebühren minus Einstand der verkauften Stücke (FIFO), "
                     "vor Steuern.")
    c[1].metric("Dividenden netto", _eur(div_netto),
                help="Bruttodividende minus Quellensteuer, Steuern und Gebühren.")
    c[2].metric("Gebühren / Steuern gesamt", f"{_eur(kosten)} / {_eur(steuern)}",
                help="Alle Gebühren (auch beim Kauf) und alle Steuern inkl. Quellensteuer.")

    # Kennzahlen und Charts für den gewählten Zeitraum; der IZF je Position gilt für denselben
    start, ende, name, werte = _entwicklung(alle, papiere, kurse)
    for z in offen + geschlossen:
        wp = z["wp_id"]
        z["izf"] = None
        if wp in werte.columns:
            zins = da.izf_zeitraum([b for b in alle if b["wertpapier_id"] == wp], werte[wp], start, ende)
            z["izf"] = zins * 100 if zins is not None else None
    izf_spalte = f"IZF % p.a. ({name})"

    st.markdown("#### Offene Positionen")
    if offen:
        df = pd.DataFrame([{
            "Wertpapier": z["Wertpapier"], "Ticker": z["Ticker"], "Typ": z["Typ"],
            "Stück": z["stueck"], "Einstand €": z["einstand"],
            "Einstand/Stück €": z["einstand"] / z["stueck"],
            "Kurs €": z["kurs"], "Kurswert €": z["kurswert"],
            "Gewinn €": z["gewinn"], "Gewinn %": z["gewinn_pct"],
            "Anteil %": (z["kurswert"] / kurswert * 100) if z["kurswert"] and kurswert else None,
            "Dividenden netto €": z["dividenden_netto"], "Realisiert €": z["realisiert"],
            izf_spalte: z["izf"],
            "Erster Kauf": pd.to_datetime(z["erster_kauf"]),
        } for z in offen]).sort_values("Kurswert €", ascending=False, na_position="last")
        st.dataframe(df, hide_index=True, width="stretch", column_config={
            "Stück": st.column_config.NumberColumn(format="%.4f"),
            "Einstand €": st.column_config.NumberColumn(format="%.2f"),
            "Einstand/Stück €": st.column_config.NumberColumn(format="%.2f"),
            "Kurs €": st.column_config.NumberColumn(format="%.2f"),
            "Kurswert €": st.column_config.NumberColumn(format="%.2f"),
            "Gewinn €": st.column_config.NumberColumn(format="%+.2f"),
            "Gewinn %": st.column_config.NumberColumn(format="%+.2f %%"),
            "Anteil %": st.column_config.NumberColumn(format="%.1f %%"),
            "Dividenden netto €": st.column_config.NumberColumn(format="%.2f"),
            "Realisiert €": st.column_config.NumberColumn(format="%+.2f"),
            izf_spalte: st.column_config.NumberColumn(format="%+.2f %%", help=_IZF_HILFE),
            "Erster Kauf": st.column_config.DateColumn(format="DD.MM.YYYY"),
        })
    else:
        st.caption("Keine offenen Positionen.")

    if geschlossen:
        with st.expander(f"Geschlossene Positionen ({len(geschlossen)})"):
            df = pd.DataFrame([{
                "Wertpapier": z["Wertpapier"], "Ticker": z["Ticker"],
                "Realisiert €": z["realisiert"], "Dividenden netto €": z["dividenden_netto"],
                "Steuern €": z["steuern"] + z["quellensteuer"], izf_spalte: z["izf"],
            } for z in geschlossen])
            st.dataframe(df, hide_index=True, width="stretch", column_config={
                izf_spalte: st.column_config.NumberColumn(format="%+.2f %%", help=_IZF_HILFE),
                "Realisiert €": st.column_config.NumberColumn(format="%+.2f"),
                "Dividenden netto €": st.column_config.NumberColumn(format="%.2f"),
                "Steuern €": st.column_config.NumberColumn(format="%.2f"),
            })
            st.caption("Wertpapiere bleiben mit ihren Dividenden und Gewinnen erhalten, "
                       "auch wenn alle Stücke verkauft sind.")

    st.caption("Einstand = Kurswert der noch gehaltenen Stücke plus anteilige Kaufgebühren, "
               "nach FIFO (zuerst gekaufte Stücke werden zuerst verkauft). Kurse von Yahoo "
               "Finance, tagesgenau in EUR umgerechnet.")


_IZF_HILFE = ("Interner Zinsfuß: persönliche Rendite pro Jahr. Berücksichtigt, wann wie viel Geld "
              "investiert war, inklusive Gebühren, Steuern, Verkäufen und Netto-Dividenden. Bei "
              "kurzer Haltedauer (unter einem Jahr) schwankt der hochgerechnete Wert stark.")
_TWR_HILFE = ("Zeitgewichtete Rendite (TWR): Wertentwicklung der Anlagen, bei der Käufe, Verkäufe "
              "und Dividenden herausgerechnet sind. Unabhängig davon, wann wie viel Geld im Depot war.")


def _pct_oder_na(value, vorzeichen=True):
    if value is None:
        return "N/A"
    return (f"{value:+.2f} %" if vorzeichen else f"{value:.2f} %").replace(".", ",")


def _zeitraum_waehlen(erster, letzter):
    """Auswahl des Zeitraums. Rückgabe: (start, ende, Name)."""
    c = st.columns([2.6, 1, 3], vertical_alignment="bottom")
    wahl = c[0].segmented_control("Zeitraum", list(da.ZEITRAEUME) + ["Jahr"], default="Max",
                                  key="dp_zeitraum", help="Gilt für die Kennzahlen, die Charts "
                                  "Depotwert, Performance und Drawdown und den IZF der Positionen.")
    wahl = wahl or "Max"
    if wahl == "Jahr":
        jahre = list(range(letzter.year, erster.year - 1, -1))
        wahl = c[1].selectbox("Jahr", jahre, key="dp_zeitraum_jahr", label_visibility="collapsed")
    z = da.zeitraum(wahl, erster, letzter)
    if z is None:
        st.caption(f"Das Depot gibt es erst seit {erster:%d.%m.%Y}, gezeigt wird deshalb „Max“.")
        return None, letzter, "Max"
    return z[0], z[1], str(wahl)


def _zeitraum_text(start, ende, erster):
    return f"{(start or erster):%d.%m.%Y} bis {ende:%d.%m.%Y}"


def _zeitraum_tabelle(verlauf_ganz, buchungen, erster, letzter):
    """Kennzahlen für alle Zeiträume und Kalenderjahre nebeneinander."""
    zeilen = []
    namen = [k for k in da.ZEITRAEUME] + [str(j) for j in range(letzter.year, erster.year - 1, -1)]
    for name in namen:
        z = da.zeitraum(name, erster, letzter)
        if z is None:
            continue
        start, ende = z
        teil = da.ausschnitt(verlauf_ganz, start, ende)
        if teil is None or teil.empty:
            continue
        k = da.kennzahlen(teil)
        zins = da.izf_zeitraum(buchungen, verlauf_ganz["wert"], start, ende)
        zeilen.append({
            "Zeitraum": name, "Von": start or erster, "Bis": ende,
            "IZF % p.a.": zins * 100 if zins is not None else None,
            "Performance %": k["performance"], "Performance % p.a.": k["performance_pa"],
            "Max. Drawdown %": k["max_drawdown"], "Volatilität %": k["volatilitaet"],
            "Gewinn €": da.gewinn_zeitraum(buchungen, verlauf_ganz["wert"], start, ende),
        })
    if not zeilen:
        return
    st.markdown("##### Übersicht nach Zeitraum")
    df = pd.DataFrame(zeilen)
    zahlen = [s for s in df.columns if s not in ("Zeitraum", "Von", "Bis")]
    df[zahlen] = df[zahlen].astype(float)   # None -> leer statt "None"
    st.dataframe(df, hide_index=True, width="stretch", column_config={
        "Von": st.column_config.DateColumn(format="DD.MM.YYYY"),
        "Bis": st.column_config.DateColumn(format="DD.MM.YYYY"),
        "IZF % p.a.": st.column_config.NumberColumn(format="%+.2f %%", help=_IZF_HILFE),
        "Performance %": st.column_config.NumberColumn(format="%+.2f %%", help=_TWR_HILFE),
        "Performance % p.a.": st.column_config.NumberColumn(format="%+.2f %%",
                                                            help="Erst ab einem Jahr Laufzeit."),
        "Max. Drawdown %": st.column_config.NumberColumn(format="%.2f %%",
                                                         help="Größter Rückgang innerhalb des Zeitraums."),
        "Volatilität %": st.column_config.NumberColumn(format="%.2f %%"),
        "Gewinn €": st.column_config.NumberColumn(
            format="%+.2f", help="Wert am Ende minus Wert am Anfang, plus Verkäufe und Netto-"
                                 "Dividenden, minus Käufe im Zeitraum."),
    })
    st.caption("Ein Zeitraum geht vom Schlusskurs am Vortag des Starts aus: Der Depotwert zu Beginn "
               "zählt wie ein Kauf, der Wert am Ende wie ein Verkauf. Das erste und das laufende "
               "Jahr sind nur anteilig.")


def _entwicklung(alle, papiere, kurse):
    """Kennzahlen (IZF, Performance, Drawdown) und Charts zur Depotentwicklung.

    kurse: dict wertpapier_id -> Tageskurse in EUR (oder None).
    Rückgabe: (start, ende, Name des Zeitraums, Werte je Wertpapier und Tag).
    """
    fehlen = [papiere[wp]["ticker"] for wp, k in kurse.items() if k is None]
    mit_kurs = [b for b in alle if kurse.get(b["wertpapier_id"]) is not None]
    verlauf_ganz, werte = da.depot_verlauf_und_werte(mit_kurs, kurse)
    if verlauf_ganz.empty:
        st.info("Für Kennzahlen und Verlauf fehlen Kurse von Yahoo Finance.")
        return None, None, "Max", pd.DataFrame()
    erster, letzter = verlauf_ganz.index[0], verlauf_ganz.index[-1]

    start, ende, name = _zeitraum_waehlen(erster, letzter)
    verlauf = da.ausschnitt(verlauf_ganz, start, ende)
    k = da.kennzahlen(verlauf)
    zins = da.izf_zeitraum(mit_kurs, verlauf_ganz["wert"], start, ende)
    izf = zins * 100 if zins is not None else None
    gewinn = da.gewinn_zeitraum(mit_kurs, verlauf_ganz["wert"], start, ende)

    st.caption(f"Zeitraum {name}: {_zeitraum_text(start, ende, erster)}")
    c = st.columns(5)
    c[0].metric("Interner Zinsfuß p.a.", _pct_oder_na(izf), help=_IZF_HILFE)
    c[1].metric("Performance (TWR)", _pct_oder_na(k["performance"]),
                delta=(_pct_oder_na(k["performance_pa"]) + " p.a.") if k["performance_pa"] is not None else None,
                help=_TWR_HILFE + " Die p.a.-Angabe erscheint ab einem Jahr.")
    dd_hilfe = "Größter Rückgang des Performance-Index vom bisherigen Höchststand im Zeitraum."
    if k["max_drawdown_bis"] is not None:
        dd_hilfe += (f" Hoch am {k['max_drawdown_von']:%d.%m.%Y}, Tief am "
                     f"{k['max_drawdown_bis']:%d.%m.%Y}.")
    c[2].metric("Max. Drawdown", _pct_oder_na(k["max_drawdown"]),
                delta=(f"am Ende {_pct_oder_na(k['drawdown_aktuell'])}"
                       if k["drawdown_aktuell"] is not None else None),
                delta_color="off", delta_arrow="off", help=dd_hilfe)
    c[3].metric("Volatilität p.a.", _pct_oder_na(k["volatilitaet"], vorzeichen=False),
                help="Schwankung der täglichen Renditen, aufs Jahr hochgerechnet.")
    c[4].metric("Gewinn" if start is not None else "Gesamtgewinn", _eur(gewinn),
                help="Wert am Ende minus Wert am Anfang, plus Verkaufserlöse und Netto-Dividenden, "
                     "minus Käufe (inkl. Gebühren und Steuern) im Zeitraum.")

    if fehlen:
        st.caption("Ohne Kursverlauf und daher nicht enthalten: " + ", ".join(sorted(fehlen)))

    t = st.tabs(["💰 Depotwert", "📈 Performance", "📉 Drawdown", "📅 Rendite pro Jahr"])
    with t[0]:
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=verlauf.index, y=verlauf["investiert"], name="Investiert (Käufe − Verkäufe)",
                                 line=dict(color="#888", dash="dot", shape="hv"),
                                 hovertemplate="%{x|%d.%m.%Y}: %{y:,.2f} €<extra>Investiert</extra>"))
        fig.add_trace(go.Scatter(x=verlauf.index, y=verlauf["wert"], name="Depotwert",
                                 line=dict(color="#1f77b4", width=2),
                                 hovertemplate="%{x|%d.%m.%Y}: %{y:,.2f} €<extra>Depotwert</extra>"))
        fig.update_layout(height=420, margin=dict(l=20, r=20, t=30, b=20), yaxis_title="EUR",
                          hovermode="x unified",
                          legend=dict(orientation="h", y=1.1, x=1, xanchor="right"))
        st.plotly_chart(fig, use_container_width=True)
        st.caption("Depotwert zum Schlusskurs des Tages. Der Abstand zur gestrichelten Linie ist "
                   "der Kursgewinn; Dividenden sind darin nicht enthalten.")
    with t[1]:
        perf = verlauf["index"] - 100
        fig = go.Figure(go.Scatter(x=perf.index, y=perf, name="Performance", fill="tozeroy",
                                   line=dict(color="#2ca02c", width=2),
                                   hovertemplate="%{x|%d.%m.%Y}: %{y:+.2f} %<extra></extra>"))
        fig.update_layout(height=420, margin=dict(l=20, r=20, t=30, b=20), yaxis_title="%",
                          yaxis_ticksuffix=" %", showlegend=False)
        st.plotly_chart(fig, use_container_width=True)
        c = st.columns(2)
        c[0].metric("Bester Tag", _pct_oder_na(k["bester_tag"]))
        c[1].metric("Schlechtester Tag", _pct_oder_na(k["schlechtester_tag"]))
        st.caption(_TWR_HILFE + " Dividenden zählen als Ertrag.")
    with t[2]:
        dd = verlauf["drawdown"]
        fig = go.Figure(go.Scatter(x=dd.index, y=dd, name="Drawdown", fill="tozeroy",
                                   line=dict(color="#d62728", width=1.5),
                                   hovertemplate="%{x|%d.%m.%Y}: %{y:.2f} %<extra></extra>"))
        if k["max_drawdown_bis"] is not None:
            fig.add_trace(go.Scatter(
                x=[k["max_drawdown_bis"]], y=[k["max_drawdown"]], mode="markers+text",
                marker=dict(color="#d62728", size=10), text=[f"Max. {_pct_oder_na(k['max_drawdown'])}"],
                textposition="bottom center", hoverinfo="skip"))
        fig.update_layout(height=380, margin=dict(l=20, r=20, t=30, b=20), yaxis_title="%",
                          yaxis_ticksuffix=" %", showlegend=False)
        st.plotly_chart(fig, use_container_width=True)
        phasen = da.drawdown_phasen(verlauf)
        if phasen:
            st.markdown("##### Größte Rückgänge")
            st.dataframe(pd.DataFrame([{
                "Rückgang %": p["drawdown"], "Hoch": p["hoch"], "Tief": p["tief"],
                "Tage bis Tief": p["tage_bis_tief"], "Erholt am": p["erholt"],
                "Tage bis erholt": p["tage_bis_erholt"],
            } for p in phasen]), hide_index=True, width="stretch", column_config={
                "Rückgang %": st.column_config.NumberColumn(format="%.2f %%"),
                "Hoch": st.column_config.DateColumn(format="DD.MM.YYYY"),
                "Tief": st.column_config.DateColumn(format="DD.MM.YYYY"),
                "Erholt am": st.column_config.DateColumn(format="DD.MM.YYYY"),
            })
        st.caption("Abstand des Performance-Index (TWR) zum bisherigen Höchststand. Zukäufe, z. B. "
                   "per Sparplan, verdecken so keinen Kursrückgang.")
    with t[3]:
        jahre = da.rendite_pro_jahr(verlauf_ganz)
        fig = go.Figure(go.Bar(
            x=[str(j) for j in jahre.index], y=jahre.values,
            marker_color=["#2ca02c" if v >= 0 else "#d62728" for v in jahre.values],
            text=[_pct_oder_na(v) for v in jahre.values], textposition="outside",
            hovertemplate="%{x}: %{y:+.2f} %<extra></extra>"))
        fig.update_layout(height=360, margin=dict(l=20, r=20, t=30, b=20), yaxis_title="%",
                          yaxis_ticksuffix=" %", xaxis_type="category", showlegend=False)
        st.plotly_chart(fig, use_container_width=True)
        st.caption("Performance (TWR) je Kalenderjahr, unabhängig vom gewählten Zeitraum; das "
                   "erste und das laufende Jahr nur anteilig.")

    _zeitraum_tabelle(verlauf_ganz, mit_kurs, erster, letzter)
    return start, ende, name, werte


def _ticker_aendern(conn, papiere, positionen, ohne_kurs):
    """Ticker eines Wertpapiers korrigieren, z. B. wenn Yahoo keinen Kurs liefert."""
    # Wertpapiere ohne Kurs zuerst, dann offene, dann verkaufte
    def rang(wp_id):
        w = papiere[wp_id]
        offen = positionen.get(wp_id, {}).get("stueck", 0) > 0
        return (w["ticker"] not in ohne_kurs, not offen, w["name"].lower())

    ids = sorted(papiere, key=rang)
    with st.expander("✏️ Ticker ändern", expanded=False):
        st.caption("Für Kurse braucht das Dashboard den Ticker, wie ihn Yahoo Finance kennt, "
                   "z. B. BMW.DE (Xetra) oder AIR.PA (Paris). Nachschlagen lässt er sich auf "
                   "finance.yahoo.com über Name oder ISIN. Die Buchungen bleiben erhalten, und "
                   "ein späterer Import aus Portfolio Performance übernimmt den neuen Ticker.")
        with st.form("dp_ticker_form", border=False):
            c = st.columns([3, 2, 1], vertical_alignment="bottom")
            wp_id = c[0].selectbox("Wertpapier", ids, format_func=lambda i: _wertpapier_label(papiere[i]),
                                   key="dp_ticker_wp")
            neu = c[1].text_input("Neuer Ticker", key="dp_ticker_neu", placeholder="z. B. BMW.DE")
            speichern = c[2].form_submit_button("💾 Ändern", width="stretch")
        if not speichern:
            return
        w = papiere[wp_id]
        try:
            alt = db.ticker_aendern(conn, wp_id, neu)
        except BuchungsFehler as exc:
            st.error(str(exc))
            return
        neu = neu.strip().upper()
        if alt == neu:
            st.info("Der Ticker ist unverändert.")
            return
        try:
            pp_import.zuordnung_merken(w.get("isin"), alt, neu)
            for k in db.fruehere_kennungen(conn, wp_id):  # PP kann noch die alte ISIN haben
                if k["isin"]:
                    pp_import.zuordnung_merken(k["isin"], alt, neu)
            gemerkt = ""
        except (OSError, ValueError) as exc:
            gemerkt = f" Für künftige Importe konnte er nicht gespeichert werden: {exc}"
        kurs = _letzter_kurs(_kurse(conn, {neu: date.today() - timedelta(days=10)}).get(neu))
        hinweis = (f" Aktueller Kurs: {_eur(kurs)}." if kurs is not None else
                   " Achtung: Auch für diesen Ticker liefert Yahoo keinen Kurs in EUR.")
        _merke_meldung(f"Ticker von {w['name']} geändert: {alt} → {neu}.{hinweis}{gemerkt}")
        st.rerun()


# ---------------------------------------------------------------------------
# Tab: Dividenden & Kosten
# ---------------------------------------------------------------------------

_MONATE = ("Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez")

# Spalte -> (Überschrift, Erklärung)
_ERTRAG_SPALTEN = {
    "dividenden_brutto": ("Div. brutto €", "Bruttodividenden"),
    "steuern_dividenden": ("Steuern Div. €", "Steuern auf Dividenden inkl. Quellensteuer"),
    "gebuehren_dividenden": ("Gebühren Div. €", "Gebühren auf Dividenden"),
    "dividenden_netto": ("Div. netto €", "Brutto minus Steuern und Gebühren auf Dividenden"),
    "gebuehren_handel": ("Gebühren Handel €", "Ordergebühren bei Kauf und Verkauf"),
    "steuern_handel": ("Steuern Handel €", "Steuern bei Kauf und Verkauf, meist Abgeltungsteuer "
                                           "auf Verkaufsgewinne"),
}


def _ertrag_tabelle(summen, erste_spalte, beschriftung):
    """Zeigt eine Tabelle mit den Summen je Gruppe und einer Summenzeile."""
    namen = [name for name, _ in _ERTRAG_SPALTEN.values()]
    zeilen = [{erste_spalte: beschriftung(k),
               **{name: z[feld] for feld, (name, _) in _ERTRAG_SPALTEN.items()}}
              for k, z in summen]
    if len(zeilen) > 1:
        zeilen.append({erste_spalte: "Summe", **{n: sum(z[n] for z in zeilen) for n in namen}})
    df = pd.DataFrame(zeilen)
    df[namen] = df[namen].astype(float)   # nur die Beträge; die erste Spalte bleibt Text ("Summe")
    st.dataframe(df, hide_index=True, width="stretch", column_config={
        name: st.column_config.NumberColumn(format="%.2f", help=hilfe)
        for name, hilfe in _ERTRAG_SPALTEN.values()})


def _dividenden_diagramm(x, y, titel):
    fig = go.Figure(go.Bar(x=x, y=y, text=[_eur(v) if v else "" for v in y], textposition="outside",
                           hovertemplate="%{x}: %{y:.2f} €<extra></extra>"))
    fig.update_layout(title=titel, height=340, margin=dict(l=20, r=20, t=40, b=20),
                      yaxis_title="EUR", xaxis_type="category", showlegend=False)
    st.plotly_chart(fig, use_container_width=True)


def _tab_ertraege(conn):
    alle = db.buchungen(conn)
    if not alle:
        st.info("Noch keine Buchungen.")
        return
    papiere = {w["id"]: w for w in db.wertpapiere(conn)}
    jahre = sorted({int(b["datum"][:4]) for b in alle}, reverse=True)

    c = st.columns([1, 1, 2])
    jahr = c[0].selectbox("Jahr", [None] + jahre, key="dp_ertrag_jahr",
                          format_func=lambda j: "Alle Jahre" if j is None else str(j))
    netto = c[1].radio("Dividenden", ["netto", "brutto"], horizontal=True,
                       key="dp_ertrag_netto") == "netto"
    feld = "dividenden_netto" if netto else "dividenden_brutto"

    gesamt = db.ertraege_und_kosten(alle, "jahr", jahr)
    summe = {f: sum(z[f] for z in gesamt.values()) for f in db.ERTRAG_FELDER}
    k = st.columns(4)
    k[0].metric("Dividenden brutto", _eur(summe["dividenden_brutto"]))
    k[1].metric("Dividenden netto", _eur(summe["dividenden_netto"]),
                help="Brutto minus Steuern (inkl. Quellensteuer) und Gebühren auf Dividenden.")
    k[2].metric("Steuern gesamt", _eur(summe["steuern_dividenden"] + summe["steuern_handel"]),
                help="Steuern auf Dividenden plus Steuern bei Kauf und Verkauf.")
    k[3].metric("Gebühren gesamt", _eur(summe["gebuehren_dividenden"] + summe["gebuehren_handel"]),
                help="Gebühren auf Dividenden plus Ordergebühren bei Kauf und Verkauf.")

    art = "netto" if netto else "brutto"
    if jahr is None:
        reihe = sorted(gesamt.items())
        _dividenden_diagramm([str(j) for j, _ in reihe], [z[feld] for _, z in reihe],
                             f"Dividenden {art} pro Jahr")
        st.markdown("#### Pro Jahr")
        _ertrag_tabelle(sorted(gesamt.items(), reverse=True), "Jahr", str)
    else:
        monate = db.ertraege_und_kosten(alle, "monat", jahr)
        _dividenden_diagramm(list(_MONATE), [monate.get(m, {}).get(feld, 0.0) for m in range(1, 13)],
                             f"Dividenden {art} {jahr} pro Monat")
        st.markdown(f"#### {jahr} pro Monat")
        _ertrag_tabelle(sorted(monate.items()), "Monat", lambda m: _MONATE[m - 1])

    st.markdown("#### Pro Wertpapier" + (f" ({jahr})" if jahr else ""))
    je_wp = db.ertraege_und_kosten(alle, "wertpapier", jahr)
    nur_div = st.checkbox("Nur Wertpapiere mit Dividenden", value=True, key="dp_ertrag_nur_div")
    reihe = sorted(((k, z) for k, z in je_wp.items() if z["dividenden_brutto"] > 0 or not nur_div),
                   key=lambda kz: -kz[1][feld])
    if reihe:
        _ertrag_tabelle(reihe, "Wertpapier",
                        lambda i: f"{papiere[i]['name']} ({papiere[i]['ticker']})")
    else:
        st.caption("Keine Dividenden in diesem Zeitraum.")
    st.caption("Zugeordnet wird nach Buchungsdatum. Steuern auf Dividenden enthalten die "
               "Quellensteuer. Steuern bei Kauf/Verkauf sind meist Abgeltungsteuer auf "
               "Verkaufsgewinne; Erstattungen, Vorabpauschale und Kontogebühren ohne Wertpapier "
               "sind nicht enthalten.")


# ---------------------------------------------------------------------------
# Eingabefelder für Buchungen (Erfassen und Bearbeiten)
# ---------------------------------------------------------------------------

def _zahl(col, label, key, start=0.0, **kw):
    """Zahlenfeld, dessen Wert im Session State liegt (für verknüpfte Felder).

    Der Startwert wird nur beim ersten Anzeigen gesetzt; danach können
    Callbacks den Wert ändern, ohne dass Streamlit warnt.
    """
    if key not in st.session_state:
        st.session_state[key] = float(start or 0)
    else:
        # Wert jedes Mal mitschicken: Wurde der erste Durchlauf abgebrochen, kennt der
        # Browser den Startwert nicht und würde 0 anzeigen.
        st.session_state[key] = st.session_state[key]
    kw.setdefault("min_value", 0.0)
    return col.number_input(label, key=key, **kw)


def _dividende_rechnen(prefix, quelle=None):
    """Hält Netto und Steuern einer Dividende stimmig.

    Wurde zuletzt Netto eingegeben, ergeben sich die Steuern als Differenz;
    sonst wird Netto aus Brutto minus Abzügen berechnet.
    """
    ss = st.session_state
    if quelle:
        ss[f"{prefix}_modus"] = quelle
    werte = {"brutto": ss.get(f"{prefix}_betrag", 0.0), "gebuehren": ss.get(f"{prefix}_gebuehren", 0.0),
             "quellensteuer": ss.get(f"{prefix}_qst", 0.0)}
    if ss.get(f"{prefix}_modus") == "netto":
        _, ss[f"{prefix}_steuern"] = db.dividende_aufteilen(netto=ss.get(f"{prefix}_netto", 0.0), **werte)
    else:
        ss[f"{prefix}_netto"], _ = db.dividende_aufteilen(steuern=ss.get(f"{prefix}_steuern", 0.0), **werte)


def _handel_rechnen(prefix, quelle):
    """Hält bei Kauf/Verkauf Stück, Kurs je Stück und Kurswert gesamt stimmig.

    Stück oder Kurs geändert -> Kurswert = Stück × Kurs.
    Kurswert geändert        -> Kurs = Kurswert / Stück.
    """
    ss = st.session_state
    stueck, kurs, betrag = ss[f"{prefix}_stueck"], ss[f"{prefix}_kurs"], ss[f"{prefix}_betrag"]
    if quelle == "betrag":
        if stueck > 0:
            ss[f"{prefix}_kurs"] = round(betrag / stueck, 4)
    elif kurs > 0:
        ss[f"{prefix}_betrag"] = round(stueck * kurs, 2)


def _splitfelder(prefix, v):
    c = st.columns(3)
    datum = c[0].date_input("Datum", min_value=date(1990, 1, 1), max_value=date.today(),
                            format="DD.MM.YYYY", key=f"{prefix}_datum",
                            help="Erster Tag mit der neuen Stückzahl. Käufe an diesem Tag zählen "
                                 "schon als neue Stücke.")
    alt = _zahl(c[1], "Aus alten Stück", f"{prefix}_alt", v.get("split_alt"), step=1.0, format="%.4f",
                help="Unilever 2025: aus 9 alten wurden 8 neue Aktien, also 9.")
    neu = _zahl(c[2], "werden neue Stück", f"{prefix}_neu", v.get("split_neu"), step=1.0, format="%.4f",
                help="Unilever 2025: 8. Bei einem Split 1 zu 10 steht links 1 und hier 10.")
    notiz = st.text_input("Notiz (optional)", key=f"{prefix}_notiz")
    return {"datum": datum, "stueck": None, "betrag": 0.0, "notiz": notiz,
            "split_alt": alt, "split_neu": neu}


def _split_vorschau(alle, wp_id, werte):
    alt, neu = werte["split_alt"], werte["split_neu"]
    vorher = db.bestand_vor_split(alle, wp_id, werte["datum"])
    text = f"Bestand vor dem {werte['datum']:%d.%m.%Y}: **{_stk(vorher)} Stück**"
    if alt > 0 and neu > 0:
        text += f" → danach **{_stk(round(vorher * neu / alt, db.SPLIT_STELLEN))} Stück**"
    st.markdown(text)
    st.caption("Der Einstand bleibt gleich und verteilt sich auf die neuen Stücke. Bitte mit der "
               "Mitteilung der Bank vergleichen; weicht der Bestand ab, fehlen meist Käufe davor. "
               "Zahlt die Bank Bruchstücke aus, diese danach als Verkauf buchen.")


def _buchungsfelder(art, prefix, vorgabe=None, bestand=None, neu_belegen=False):
    """Zeichnet die Eingabefelder und gibt die Werte als dict zurück.

    vorgabe: vorhandene Buchung (Bearbeiten) oder None (neue Buchung).
    bestand: aktueller Bestand. Bei einer neuen Dividende als Stückzahl vorgeschlagen,
             bei einem Verkauf Vorschlag und Obergrenze der Stückzahl.
    """
    v = vorgabe or {}
    prefix = f"{prefix}_{art}"  # eigene Felder je Buchungsart, nichts wird übernommen
    if neu_belegen:
        # Alte Werte dieser Felder verwerfen, damit alles aus der Vorgabe neu gefüllt wird
        for k in [k for k in st.session_state if str(k).startswith(prefix + "_")]:
            del st.session_state[k]
    # Startwerte über den Session State, nicht über value=: so übernehmen auch schon
    # angezeigte Felder eine neue Vorgabe (z. B. aus einer PDF-Abrechnung)
    st.session_state.setdefault(f"{prefix}_datum", date.fromisoformat(v["datum"]) if v else date.today())
    st.session_state.setdefault(f"{prefix}_notiz", v.get("notiz") or "")
    if art == SPLIT:
        return _splitfelder(prefix, v)
    c = st.columns(3 if art == DIVIDENDE else 4)
    datum = c[0].date_input("Datum", min_value=date(1990, 1, 1), max_value=date.today(),
                            format="DD.MM.YYYY", key=f"{prefix}_datum")
    quellensteuer = 0.0
    if art == DIVIDENDE:
        neu_rechnen = {"on_change": _dividende_rechnen, "args": (prefix,)}
        stueck_vorschlag = v.get("stueck") if vorgabe else bestand
        stueck = _zahl(c[1], "Stück (optional)", f"{prefix}_stueck", stueck_vorschlag,
                       step=1.0, format="%.6f", help="Stückzahl am Ex-Tag, nur zur Information.")
        betrag = _zahl(c[2], "Dividende brutto €", f"{prefix}_betrag", v.get("betrag"),
                       step=1.0, format="%.2f", **neu_rechnen)
        c = st.columns(4)
        quellensteuer = _zahl(c[0], "Quellensteuer €", f"{prefix}_qst", v.get("quellensteuer"),
                              step=1.0, format="%.2f", **neu_rechnen,
                              help="Im Ausland einbehaltene Steuer, z. B. 15 % bei US-Aktien.")
        gebuehren = _zahl(c[1], "Gebühren €", f"{prefix}_gebuehren", v.get("gebuehren"),
                          step=1.0, format="%.2f", **neu_rechnen)
        steuern = _zahl(c[2], "Steuern €", f"{prefix}_steuern", v.get("steuern"),
                        step=1.0, format="%.2f", on_change=_dividende_rechnen, args=(prefix, "steuern"),
                        help="Abgeltungsteuer, Solidaritätszuschlag und ggf. Kirchensteuer. "
                             "Wird berechnet, wenn du Netto einträgst.")
        netto = _zahl(c[3], "Dividende netto €", f"{prefix}_netto",
                      db.netto_dividende(v) if vorgabe else 0.0,
                      step=1.0, format="%.2f", on_change=_dividende_rechnen, args=(prefix, "netto"),
                      help="Gutschrift laut Abrechnung. Trägst du Netto ein, landet die Differenz "
                           "zu Brutto (nach Quellensteuer und Gebühren) bei den Steuern.")
        rest = betrag - netto - quellensteuer - gebuehren - steuern
        if betrag > 0 and abs(rest) > 0.005:
            st.warning(f"Brutto minus Abzüge ergibt {_eur(betrag - quellensteuer - gebuehren - steuern)}, "
                       f"eingetragen sind {_eur(netto)} netto. Bitte die Beträge prüfen.")
        else:
            st.caption("Netto eintragen → Steuern = Brutto − Netto − Quellensteuer − Gebühren. "
                       "Steuern eintragen → Netto wird berechnet.")
    else:
        rechnen = {"on_change": _handel_rechnen}
        stueck_start = v.get("stueck") if vorgabe else (bestand if art == VERKAUF else None)
        if f"{prefix}_kurs" not in st.session_state:
            st.session_state[f"{prefix}_kurs"] = (round(v["betrag"] / v["stueck"], 4)
                                                  if vorgabe and v.get("stueck") else 0.0)
        if art == VERKAUF and bestand is not None:
            # Höchstens so viele Stücke, wie im Bestand sind; neu vorbelegt mit dem ganzen Bestand
            stueck = _zahl(c[1], "Stück", f"{prefix}_stueck", stueck_start,
                           max_value=float(max(bestand, stueck_start or 0)), step=1.0, format="%.6f",
                           args=(prefix, "stueck"), **rechnen,
                           help=f"Verkaufbar: {bestand:g} Stück".replace(".", ","))
        else:
            stueck = _zahl(c[1], "Stück", f"{prefix}_stueck", stueck_start, step=1.0, format="%.6f",
                           args=(prefix, "stueck"), **rechnen)
        _zahl(c[2], "Kurs je Stück €", f"{prefix}_kurs", step=0.01, format="%.4f",
              args=(prefix, "kurs"), **rechnen, help="Ausführungskurs laut Abrechnung.")
        betrag = _zahl(c[3], "Kurswert gesamt €", f"{prefix}_betrag", v.get("betrag"), step=10.0,
                       format="%.2f", args=(prefix, "betrag"), **rechnen,
                       help="Stück × Kurs, ohne Gebühren und Steuern. Wird berechnet; weicht die "
                            "Abrechnung um Cents ab, hier den Betrag der Abrechnung eintragen.")
        c = st.columns(3)
        gebuehren = _zahl(c[0], "Gebühren €", f"{prefix}_gebuehren", v.get("gebuehren"), step=1.0,
                          format="%.2f", help="Provision, Börsenplatzentgelt, Fremdspesen.")
        steuern = _zahl(c[1], "Steuern €", f"{prefix}_steuern", v.get("steuern"), step=1.0,
                        format="%.2f", help="Abgeltungsteuer, Solidaritätszuschlag und ggf. Kirchensteuer.")
    notiz = st.text_input("Notiz (optional)", key=f"{prefix}_notiz")

    # Zusammenfassung wie auf der Abrechnung
    if art == KAUF and betrag > 0:
        st.caption(f"Belastung: **{_eur(betrag + gebuehren + steuern)}** "
                   f"(Kurswert {_eur(betrag)} + Gebühren + Steuern)")
    elif art == VERKAUF and betrag > 0:
        st.caption(f"Gutschrift: **{_eur(betrag - gebuehren - steuern)}** "
                   f"(Kurswert {_eur(betrag)} − Gebühren − Steuern)")

    return {"datum": datum, "stueck": stueck if stueck > 0 else None, "betrag": betrag,
            "gebuehren": gebuehren, "steuern": steuern, "quellensteuer": quellensteuer,
            "notiz": notiz}


# ---------------------------------------------------------------------------
# Tab: Buchung erfassen
# ---------------------------------------------------------------------------

def _yahoo_suche(query):
    """Yahoo-Suche, liefert nur Treffer mit Symbol."""
    return [q for q in (yf.Search(query).quotes or []) if q.get("symbol")]


def _suche_ausfuehren(query):
    """Sucht nach Name, Ticker, ISIN oder WKN. Rückgabe: (Treffer, Hinweistext)."""
    query = query.strip()
    if ist_wkn(query):
        # Yahoo kennt keine WKN: zuerst über die daraus berechnete deutsche ISIN suchen
        isin = wkn_zu_isin(query)
        treffer = _yahoo_suche(isin)
        if treffer:
            return treffer, f"WKN {query.upper()} → ISIN {isin}: {len(treffer)} Treffer."
        treffer = _yahoo_suche(query)
        if treffer:
            return treffer, f"Suche nach „{query}“: {len(treffer)} Treffer."
        return [], (f"Keine Treffer für die WKN {query.upper()}. Ausländische Wertpapiere, z. B. "
                    "irische ETFs, lassen sich nicht über die WKN finden. Bitte ISIN oder Namen eingeben.")
    treffer = _yahoo_suche(query)
    if treffer:
        return treffer, f"Suche nach „{query}“: {len(treffer)} Treffer."
    return [], f"Keine Treffer für „{query}“. Name, Ticker, ISIN oder WKN eingeben."


def _wertpapier_suche(prefix):
    """Sucht ein neues Wertpapier. Rückgabe: (ticker, name, typ, isin, wkn) oder None.

    ISIN und WKN sind nur bekannt, wenn danach gesucht wurde (sonst None).

    Die Suche läuft in einem Formular (Knopf oder Enter) und die Treffer werden
    im Session State gehalten. So bleibt die Trefferliste stehen, während man
    die übrigen Felder ausfüllt.
    """
    ergebnis_key = f"{prefix}_suchergebnis"
    with st.form(f"{prefix}_suchform", border=False):
        c = st.columns([4, 1], vertical_alignment="bottom")
        query = c[0].text_input("Aktie/ETF suchen (Name, Ticker, ISIN oder WKN):",
                                key=f"{prefix}_suche")
        gesucht = c[1].form_submit_button("🔎 Suchen", width="stretch")
    if gesucht:
        if not query.strip():
            st.session_state[ergebnis_key] = ([], "Bitte einen Suchbegriff eingeben.")
        else:
            try:
                st.session_state[ergebnis_key] = (*_suche_ausfuehren(query),
                                                  *kennungen_aus_suchbegriff(query))
            except Exception as exc:
                st.session_state[ergebnis_key] = ([], f"Fehler bei der Suche: {exc}")

    treffer, hinweis, isin, wkn = (st.session_state.get(ergebnis_key, ()) + (None,) * 4)[:4]
    treffer = treffer or []
    if hinweis:
        (st.caption if treffer else st.warning)(hinweis)
    if not treffer:
        return None
    labels = {
        f"{' '.join(str(q.get('shortname') or q.get('longname') or q['symbol']).split())} "
        f"({q['symbol']}) [{q.get('exchDisp') or q.get('exchange', 'N/A')}] · {q.get('quoteType', '')}": q
        for q in treffer
    }
    q = labels[st.selectbox("Suchergebnisse:", list(labels), key=f"{prefix}_treffer")]
    typ = "ETF" if str(q.get("quoteType", "")).upper() in ETF_TYPES else "Aktie"
    return q["symbol"], q.get("longname") or q.get("shortname") or q["symbol"], typ, isin, wkn


def _wertpapier_label(w):
    """Anzeigetext eines Wertpapiers: Name (Ticker) · ISIN … · WKN …"""
    teile = [f"{w['name']} ({w['ticker']})"]
    if w.get("isin"):
        teile.append(f"ISIN {w['isin']}")
    if w.get("wkn"):
        teile.append(f"WKN {w['wkn']}")
    return " · ".join(teile)


def _kennung_zuordnen(conn, prefix, papiere, abrechnung):
    """Bietet an, einem Wertpapier die ISIN/WKN der Abrechnung zu geben.

    Rückgabe: id des Wertpapiers, wenn gerade bestätigt wurde, sonst None.
    """
    nach_id = {w["id"]: w for w in papiere}
    vorschlag = ai.wertpapier_vorschlagen(papiere, abrechnung.name)
    ids = list(nach_id)
    with st.container(border=True):
        st.markdown("**Hat das Wertpapier eine neue ISIN bekommen?** Das passiert z. B. nach einer "
                    "Aktienzusammenlegung.")
        wp_id = st.selectbox("Wertpapier im Depot", ids, format_func=lambda i: _wertpapier_label(nach_id[i]),
                             index=ids.index(vorschlag) if vorschlag is not None else None,
                             placeholder="Wertpapier wählen", key=f"{prefix}_kennung_{abrechnung.isin}")
        if wp_id is None:
            return None
        w = nach_id[wp_id]
        st.markdown(f"ISIN: {w.get('isin') or 'keine'} → **{abrechnung.isin}**  \n"
                    f"WKN: {w.get('wkn') or 'keine'} → **{abrechnung.wkn}**")
        st.caption("Alle Buchungen bleiben erhalten. Die alten Kennungen werden gemerkt, ältere "
                   "Abrechnungen werden also weiter erkannt. Stückzahlen ändern sich dadurch nicht: "
                   f"Eine Zusammenlegung danach über die Buchungsart „{ART_NAMEN[SPLIT]}“ erfassen.")
        if not st.button("✅ ISIN und WKN ändern", type="primary", key=f"{prefix}_kennung_ok"):
            return None
        try:
            db.kennung_aendern(conn, wp_id, abrechnung.isin, abrechnung.wkn)
        except BuchungsFehler as exc:
            st.error(str(exc))
            return None
    gemerkt = ""
    try:
        pp_import.zuordnung_uebertragen(w.get("isin"), abrechnung.isin)
    except (OSError, ValueError) as exc:
        gemerkt = f" Die Ticker-Zuordnung für künftige Importe konnte nicht ergänzt werden: {exc}"
    _merke_meldung(f"{w['name']} hat jetzt die ISIN {abrechnung.isin} und WKN {abrechnung.wkn}.{gemerkt}")
    return wp_id


def _abrechnung_hochladen(conn, art, prefix, papiere, positionen):
    """Upload-Feld für die PDF-Abrechnung (Reinziehen oder Datei wählen).

    Bei einer neuen Datei wird sie gelesen, das Wertpapier über die ISIN im Depot
    gesucht und in der Auswahl darunter vorbelegt. Rückgabe: (wertpapier_id, Abrechnung)
    oder None. Bei einem Kauf ist wertpapier_id None, wenn das Wertpapier neu ist; dann
    ist die Suche darunter mit der ISIN vorbelegt.
    Muss vor der Wertpapier-Auswahl gezeichnet werden.
    """
    if art == VERKAUF:  # verkaufen lässt sich nur, was im Bestand ist
        papiere = [w for w in papiere if positionen.get(w["id"], {}).get("stueck", 0) > 0]
    datei = st.file_uploader(f"📄 {art}-Abrechnung als PDF hierher ziehen oder auswählen (optional)",
                             type=["pdf"], key=f"{prefix}_pdf",
                             help="Die Felder werden aus der Abrechnung vorausgefüllt. Bitte vor dem "
                                  "Speichern prüfen. Bisher: ING. Die PDF wird nur gelesen, nicht gespeichert.")
    ss = st.session_state
    stand_key = f"{prefix}_pdf_stand"
    if datei is None:
        ss.pop(stand_key, None)
        return None
    kennung = (datei.file_id, art)
    if ss.get(stand_key, (None,))[0] != kennung:
        try:
            abrechnung, fehler = ai.pdf_lesen(datei.getvalue(), art=art), None
        except ai.AbrechnungsFehler as exc:
            abrechnung, fehler = None, str(exc)
        wp_id = (db.wertpapier_finden(conn, abrechnung.isin, abrechnung.wkn)
                 if abrechnung else None)
        if wp_id is not None:
            if art != VERKAUF or any(w["id"] == wp_id for w in papiere):
                ss[f"{prefix}_wp"] = wp_id  # Auswahl darunter vorbelegen
                ss[f"{prefix}_wp{wp_id}_pdf_neu"] = True  # Felder einmal aus der Abrechnung füllen
        elif abrechnung and art == KAUF:
            ss[f"{prefix}_wp"] = WAHL_NEU
            ss[f"{prefix}_pdf_neu"] = True
            ss[f"{prefix}_suche"] = abrechnung.isin
            try:
                gefunden = _suche_ausfuehren(abrechnung.isin)
            except Exception as exc:  # Netz: Die Suche lässt sich darunter wiederholen
                gefunden = ([], f"Fehler bei der Suche: {exc}")
            ss[f"{prefix}_suchergebnis"] = (*gefunden, abrechnung.isin, abrechnung.wkn)
        ss[stand_key] = (kennung, abrechnung, fehler, wp_id)
    _, abrechnung, fehler, wp_id = ss[stand_key]
    if fehler:
        st.error(f"Die Abrechnung konnte nicht gelesen werden: {fehler}")
        return None
    kopf = (f"{abrechnung.bank}-Abrechnung gelesen: {abrechnung.name or abrechnung.isin} · "
            f"{'Zahltag' if art == DIVIDENDE else 'Ausführung'} {abrechnung.datum:%d.%m.%Y}")
    if abrechnung.netto is not None:
        kopf += f" · {'Belastung' if art == KAUF else 'Gutschrift'} {_eur(abrechnung.netto)}"
    if wp_id is not None and art == VERKAUF and all(w["id"] != wp_id for w in papiere):
        st.error(f"{kopf}. Von diesem Wertpapier ist kein Bestand vorhanden. Bitte zuerst den "
                 "fehlenden Kauf erfassen oder prüfen, ob der Verkauf schon gebucht ist.")
        return None
    if wp_id is None:
        if art == KAUF:
            st.info(f"{kopf}. Das Wertpapier (ISIN {abrechnung.isin}, WKN {abrechnung.wkn}) wurde im "
                    "Depot nicht gefunden. Ist es neu, unten das passende Suchergebnis wählen. Ist es "
                    "schon mit anderer oder ohne ISIN erfasst, hier zuordnen:")
        else:
            st.warning(f"{kopf}. Das Wertpapier (ISIN {abrechnung.isin}, WKN {abrechnung.wkn}) ist noch "
                       "nicht im Depot. Hat sich nur die ISIN geändert, hier zuordnen, sonst zuerst den "
                       "Kauf erfassen.")
        wp_id = _kennung_zuordnen(conn, prefix, papiere, abrechnung) if papiere else None
        if wp_id is not None:
            ss[f"{prefix}_wp"] = wp_id
            ss[f"{prefix}_wp{wp_id}_pdf_neu"] = True
            ss[stand_key] = (kennung, abrechnung, None, wp_id)
            st.rerun()
    else:
        st.success(f"{kopf}. Die Felder unten sind vorausgefüllt, bitte prüfen und speichern.")
    for hinweis in abrechnung.hinweise:
        st.caption(f"ℹ️ {hinweis}")
    doppelt = [b for b in db.buchungen(conn, wp_id) if b["art"] == art
               and b["datum"] == abrechnung.datum.isoformat()] if wp_id is not None else []
    if doppelt:
        st.warning(f"Für dieses Wertpapier gibt es am {abrechnung.datum:%d.%m.%Y} schon "
                   f"{'eine' if art == DIVIDENDE else 'einen'} {art} "
                   f"(Nr. {', '.join(str(b['id']) for b in doppelt)}). Bitte nicht doppelt buchen.")
    elif art == KAUF and wp_id is not None:
        # Die Sparplan-Automatik bucht zum Termin, die Bank führt oft Tage daneben aus
        nahe = [b for b in db.buchungen(conn, wp_id) if b["art"] == KAUF
                and str(b["notiz"] or "").startswith(db.SPARPLAN_NOTIZ)
                and abs((date.fromisoformat(b["datum"]) - abrechnung.datum).days) <= 7]
        if nahe:
            st.warning("Kurz davor oder danach ist schon eine Sparplan-Ausführung gebucht ("
                       + ", ".join(f"Nr. {b['id']} vom {date.fromisoformat(b['datum']):%d.%m.%Y}"
                                   for b in nahe)
                       + "). Ist es dieselbe, bitte dort im Tab „📒 Buchungen“ die Werte anpassen, "
                         "statt neu zu buchen.")
    if art == VERKAUF and wp_id is not None:
        bestand = positionen[wp_id]["stueck"]
        if abrechnung.stueck > bestand + db.EPS:
            st.warning(f"Verkauft wurden {_stk(abrechnung.stueck)} Stück, im Dashboard sind nur "
                       f"{_stk(bestand)}. Es fehlt also ein Kauf oder Split, bitte zuerst erfassen.")
    return wp_id, abrechnung


WAHL_NEU = "🔎 Neues Wertpapier suchen"


def _tab_erfassen(conn):
    n = _nonce("erfassen")
    prefix = f"dp_neu_{n}"
    papiere = db.wertpapiere(conn)
    alle = db.buchungen(conn)
    positionen = db.positionen_berechnen(alle)

    art = st.radio("Buchungsart", ARTEN, horizontal=True, key="dp_art",
                   format_func=lambda a: ART_NAMEN.get(a, a))
    importiert = None
    if art == KAUF or (art in (VERKAUF, DIVIDENDE) and papiere):
        importiert = _abrechnung_hochladen(conn, art, prefix, papiere, positionen)

    if art == KAUF:
        optionen = [WAHL_NEU] + [w["id"] for w in papiere]
    else:
        # Verkauf und Split nur mit Bestand; Dividende für alle bekannten Wertpapiere
        optionen = [w["id"] for w in papiere
                    if art == DIVIDENDE or positionen.get(w["id"], {}).get("stueck", 0) > 0]
        if not optionen:
            st.info("Es gibt noch keine Wertpapiere mit Bestand. Erfasse zuerst einen Kauf."
                    if art in (VERKAUF, SPLIT) else "Es gibt noch keine Wertpapiere. Erfasse zuerst einen Kauf.")
            return
    namen = {w["id"]: _wertpapier_label(w) for w in papiere}
    hilfe = ("Liste der schon erfassten Wertpapiere. Tippen filtert die Liste (Name, Ticker, "
             "ISIN oder WKN). Ein neues Wertpapier über „🔎 Neues Wertpapier suchen“ "
             "und das Suchfeld darunter finden.")
    auswahl = st.selectbox("Wertpapier aus dem Depot oder neu suchen" if art == KAUF
                           else "Wertpapier aus dem Depot", optionen,
                           format_func=lambda o: namen.get(o, o), key=f"{prefix}_wp", help=hilfe)

    neu = None
    if auswahl == WAHL_NEU:
        neu = _wertpapier_suche(prefix)
        if neu is None:
            return
    else:
        bestand = positionen.get(auswahl, {}).get("stueck", 0)
        st.caption(f"Aktueller Bestand: {bestand:g} Stück".replace(".", ","))

    if neu is None:
        prefix = f"{prefix}_wp{auswahl}"  # andere Aktie gewählt: Felder neu vorbelegen
    vorgabe, neu_belegen = None, False
    if importiert and importiert[0] == (auswahl if neu is None else None):
        vorgabe = importiert[1].buchungswerte()
        neu_belegen = st.session_state.pop(f"{prefix}_pdf_neu", False)
    werte = _buchungsfelder(art, prefix, vorgabe=vorgabe, neu_belegen=neu_belegen,
                            bestand=None if neu else positionen.get(auswahl, {}).get("stueck"))
    if art == SPLIT:
        _split_vorschau(alle, auswahl, werte)
    if st.button(f"💾 {ART_NAMEN.get(art, art)} speichern", type="primary", key=f"{prefix}_speichern"):
        try:
            wp_id = auswahl
            if neu is not None:
                wp_id = db.wertpapier_anlegen(conn, neu[0], neu[1], neu[2],
                                              isin=neu[3] or (vorgabe and importiert[1].isin),
                                              wkn=neu[4] or (vorgabe and importiert[1].wkn))
            bid = db.buchung_anlegen(conn, wp_id, art, **werte)
        except BuchungsFehler as exc:
            st.error(str(exc))
            return
        name = neu[1] if neu is not None else next(w["name"] for w in papiere if w["id"] == wp_id)
        stueck = f" · {werte['stueck']:g} Stück".replace(".", ",") if werte["stueck"] else ""
        betrag = f" · {_eur(werte['betrag'])}" if art != SPLIT else ""
        _merke_meldung(f"{_art_text({'art': art, **werte})} gespeichert: Nr. {bid} · "
                       f"{werte['datum']:%d.%m.%Y} · {name}{stueck}{betrag}. Zu finden im Tab „📒 Buchungen“.")
        _reset("erfassen")
        st.rerun()


# ---------------------------------------------------------------------------
# Tab: Buchungen (Liste, bearbeiten, löschen)
# ---------------------------------------------------------------------------

def _gesamt(b):
    if b["art"] == SPLIT:
        return None
    if b["art"] == KAUF:
        return -(b["betrag"] + b["gebuehren"] + b["steuern"])
    if b["art"] == VERKAUF:
        return b["betrag"] - b["gebuehren"] - b["steuern"]
    return db.netto_dividende(b)


def _tab_buchungen(conn):
    alle = db.buchungen(conn)
    if not alle:
        st.info("Noch keine Buchungen.")
        return

    c = st.columns(2)
    papiere = sorted({(b["wertpapier_id"], f"{b['name']} ({b['ticker']})") for b in alle},
                     key=lambda x: x[1])
    filter_wp = c[0].selectbox("Wertpapier", [None] + [p[0] for p in papiere],
                               format_func=lambda i: "Alle" if i is None else dict(papiere)[i],
                               key="dp_filter_wp")
    filter_art = c[1].multiselect("Buchungsart", ARTEN, default=ARTEN, key="dp_filter_art",
                                  format_func=lambda a: ART_NAMEN.get(a, a))
    sortierung = st.radio("Sortierung", ["Buchungsdatum (neueste zuerst)", "Zuletzt erfasst zuerst"],
                          horizontal=True, key="dp_sortierung", label_visibility="collapsed")
    liste = [b for b in alle if (filter_wp is None or b["wertpapier_id"] == filter_wp)
             and b["art"] in filter_art]
    if sortierung.startswith("Zuletzt"):
        liste.sort(key=lambda b: b["id"], reverse=True)
    else:
        liste = list(reversed(liste))  # neueste zuerst
    if len(liste) < len(alle):
        st.caption(f"{len(liste)} von {len(alle)} Buchungen, ein Filter ist aktiv.")

    df = pd.DataFrame([{
        "Nr.": b["id"], "Datum": pd.to_datetime(b["datum"]), "Art": _art_text(b),
        "Wertpapier": b["name"], "Ticker": b["ticker"], "Stück": b["stueck"],
        "Kurswert/Brutto €": b["betrag"] if b["art"] != SPLIT else None, "Gebühren €": b["gebuehren"], "Steuern €": b["steuern"],
        "Quellensteuer €": b["quellensteuer"], "Gesamt €": _gesamt(b), "Notiz": b["notiz"] or "",
    } for b in liste])
    # Zeile anklicken wählt die Buchung zum Bearbeiten. Der Schlüssel hängt an Filter und
    # Sortierung, damit eine alte Auswahl nicht auf eine andere Zeile rutscht.
    tabelle_key = f"dp_buch_tabelle_{filter_wp}_{'-'.join(filter_art)}_{sortierung[:5]}"
    auswahl = st.dataframe(df, hide_index=True, width="stretch", key=tabelle_key,
                           on_select="rerun", selection_mode="single-row", column_config={
        "Datum": st.column_config.DateColumn(format="DD.MM.YYYY"),
        "Stück": st.column_config.NumberColumn(format="%.4f"),
        "Kurswert/Brutto €": st.column_config.NumberColumn(format="%.2f"),
        "Gebühren €": st.column_config.NumberColumn(format="%.2f"),
        "Steuern €": st.column_config.NumberColumn(format="%.2f"),
        "Quellensteuer €": st.column_config.NumberColumn(format="%.2f"),
        "Gesamt €": st.column_config.NumberColumn(
            format="%+.2f", help="Belastung (−) bzw. Gutschrift (+) laut Abrechnung"),
    })
    st.caption("Zum Bearbeiten oder Löschen eine Zeile links anklicken oder die Buchung unten auswählen.")

    st.markdown("#### Buchung bearbeiten oder löschen")
    if not liste:
        return
    labels = {b["id"]: f"Nr. {b['id']} · {pd.to_datetime(b['datum']):%d.%m.%Y} · {_art_text(b)} · "
                       f"{b['name']}" + (f" · {_eur(b['betrag'])}" if b["art"] != SPLIT else "")
              for b in liste}
    # Neu angeklickte Zeile übernehmen (nur bei einer Änderung, damit die Auswahlliste frei bleibt)
    zeilen = auswahl.selection.rows if auswahl else []
    angeklickt = liste[zeilen[0]]["id"] if zeilen and zeilen[0] < len(liste) else None
    if angeklickt is not None and angeklickt != st.session_state.get("dp_buch_angeklickt"):
        st.session_state["dp_edit_wahl"] = angeklickt
    st.session_state["dp_buch_angeklickt"] = angeklickt
    if st.session_state.get("dp_edit_wahl") not in labels:
        st.session_state.pop("dp_edit_wahl", None)  # z. B. durch Filter ausgeblendet
    bid = st.selectbox("Buchung", list(labels), format_func=labels.get, key="dp_edit_wahl")
    b = next(x for x in liste if x["id"] == bid)
    prefix = f"dp_edit_{bid}_{_nonce('edit')}"
    bestand = None
    if b["art"] == VERKAUF:
        # Obergrenze: heutiger Bestand (in Stücken von damals) plus die Stücke dieses Verkaufs
        heute = db.positionen_berechnen(alle).get(b["wertpapier_id"], {}).get("stueck", 0)
        bestand = heute / db.split_faktor_nach(alle, b["wertpapier_id"], b["datum"]) + b["stueck"]
    # Andere Buchung gewählt oder in der Datenbank geändert: Felder neu aus der Buchung füllen
    signatur = tuple(b[k] for k in ("id", "art", "datum", "stueck", "betrag", "gebuehren", "steuern",
                                    "quellensteuer", "notiz", "split_alt", "split_neu"))
    neu_belegen = st.session_state.get("dp_edit_signatur") != signatur
    st.session_state["dp_edit_signatur"] = signatur
    werte = _buchungsfelder(b["art"], prefix, vorgabe=b, bestand=bestand, neu_belegen=neu_belegen)

    c = st.columns([1.3, 1, 3])
    if c[0].button("💾 Änderungen speichern", type="primary", key=f"{prefix}_speichern"):
        try:
            db.buchung_aendern(conn, bid, **werte)
        except BuchungsFehler as exc:
            st.error(str(exc))
        else:
            _merke_meldung(f"Buchung Nr. {bid} geändert.")
            _reset("edit")
            st.rerun()
    if c[1].button("🗑️ Löschen", key=f"{prefix}_loeschen"):
        st.session_state["dp_loeschen_bid"] = bid
    if st.session_state.get("dp_loeschen_bid") == bid:
        with st.container(border=True):
            st.warning(f"Buchung **{labels[bid]}** wirklich löschen?")
            cc = st.columns([1.3, 1, 3])
            if cc[0].button("Ja, endgültig löschen", type="primary", key=f"{prefix}_loeschen_ja"):
                st.session_state.pop("dp_loeschen_bid", None)
                try:
                    db.buchung_loeschen(conn, bid)
                except BuchungsFehler as exc:
                    st.error(f"Löschen nicht möglich: {exc}")
                else:
                    _merke_meldung(f"Buchung Nr. {bid} gelöscht.")
                    _reset("edit")
                    st.rerun()
            if cc[1].button("Abbrechen", key=f"{prefix}_loeschen_nein"):
                st.session_state.pop("dp_loeschen_bid", None)
                st.rerun()

    ohne = [w for w in db.wertpapiere(conn)
            if not any(x["wertpapier_id"] == w["id"] for x in alle)]
    if ohne:
        with st.expander(f"Wertpapiere ohne Buchungen ({len(ohne)})"):
            for w in ohne:
                cc = st.columns([4, 1])
                cc[0].write(f"{w['name']} ({w['ticker']})")
                if cc[1].button("🗑️", key=f"dp_wp_del_{w['id']}", help="Wertpapier löschen"):
                    db.wertpapier_loeschen(conn, w["id"])
                    st.rerun()


# ---------------------------------------------------------------------------
# Tab: Sparpläne
# ---------------------------------------------------------------------------

def _datum_de(value):
    return date.fromisoformat(str(value)).strftime("%d.%m.%Y") if value else ""


def _sparplan_rechnen(key, quelle):
    """Hält Sparrate, Kurs und Stück einer Ausführung stimmig."""
    ss = st.session_state
    betrag, kurs, stueck = ss[f"{key}_betrag"], ss[f"{key}_kurs"], ss[f"{key}_stueck"]
    if quelle == "stueck":
        if stueck > 0:
            ss[f"{key}_kurs"] = round(betrag / stueck, 4)
    elif kurs > 0:
        ss[f"{key}_stueck"] = round(betrag / kurs, 6)


def _ausfuehrung_vorschlag(conn, f):
    """Vorschlag für Ausführungstag und Kurs einer fälligen Ausführung."""
    soll = date.fromisoformat(f["soll_datum"])
    tag = min(da.naechster_handelstag(soll), date.today())
    kurs_tag, kurs = da.kurs_am(_kurse(conn, {f["ticker"]: soll}).get(f["ticker"]), tag)
    if kurs_tag is not None and kurs_tag >= soll:
        tag = kurs_tag
    if kurs:
        # Yahoo-Kurs auf die Stücke vor einem späteren Split zurückrechnen
        kurs *= db.split_faktor_nach(db.buchungen(conn, f["wertpapier_id"]), f["wertpapier_id"], tag)
    return tag, kurs_tag, kurs


def _faellige_bestaetigen(conn, faellig):
    n = _nonce("spar")
    st.caption("Diese Ausführungen sind fällig. Datum, Sparrate, Kurs und Stück sind mit dem "
               "Schlusskurs von Yahoo vorbelegt; bitte mit der Abrechnung abgleichen und dann buchen. "
               "Schon anders erfasste Ausführungen (z. B. per Import) einfach überspringen.")
    if einst.lesen(conn, "sparplan_automatisch"):
        st.caption("🤖 Was du nicht selbst buchst, wird beim nächsten Öffnen des Dashboards nach dem "
                   "Termin (ab 15:00 Uhr) automatisch zum Kurs um 15:00 Uhr gebucht. Gibt es im selben "
                   "Monat schon einen Kauf, bleibt die Ausführung hier stehen.")
    zeilen = []
    for f in faellig:
        key = f"dp_sp_{f['sparplan_id']}_{f['soll_datum']}_{n}"
        if f"{key}_kurs" not in st.session_state:
            tag, kurs_tag, kurs = _ausfuehrung_vorschlag(conn, f)
            st.session_state[f"{key}_datum"] = tag
            st.session_state[f"{key}_kurs"] = round(kurs, 4) if kurs else 0.0
            st.session_state[f"{key}_stueck"] = round(f["betrag"] / kurs, 6) if kurs else 0.0
            st.session_state[f"{key}_kurs_info"] = (
                f"Schlusskurs vom {kurs_tag:%d.%m.%Y} (Yahoo)" if kurs else
                "Kein Kurs von Yahoo, bitte Kurs oder Stück eintragen.")
        with st.container(border=True):
            st.markdown(f"**{f['name']}** ({f['ticker']}) · Termin {_datum_de(f['soll_datum'])} · "
                        f"Sparrate {_eur(f['betrag'])}")
            c = st.columns([2, 2, 2, 2, 2, 1.4, 1.4], vertical_alignment="bottom")
            st.session_state[f"{key}_datum"] = st.session_state[f"{key}_datum"]  # wie in _zahl()
            c[0].date_input("Datum", min_value=date(1990, 1, 1), max_value=date.today(),
                            format="DD.MM.YYYY", key=f"{key}_datum")
            rechnen = {"on_change": _sparplan_rechnen}
            _zahl(c[1], "Sparrate €", f"{key}_betrag", f["betrag"], step=1.0, format="%.2f",
                  args=(key, "betrag"), **rechnen)
            _zahl(c[2], "Kurs €", f"{key}_kurs", 0.0, step=0.01, format="%.4f",
                  args=(key, "kurs"), **rechnen)
            _zahl(c[3], "Stück", f"{key}_stueck", 0.0, step=0.001, format="%.6f",
                  args=(key, "stueck"), **rechnen)
            _zahl(c[4], "Gebühren €", f"{key}_gebuehren", f["gebuehren"], step=0.5, format="%.2f")
            buchen = c[5].button("✅ Buchen", key=f"{key}_buchen", width="stretch")
            skip = c[6].button("⏭️ Überspringen", key=f"{key}_skip", width="stretch")
            st.caption(st.session_state[f"{key}_kurs_info"])
            if auto.schon_gekauft(conn, f):
                st.caption("ℹ️ In diesem Monat gibt es schon einen Kauf dieses Wertpapiers, deshalb wird "
                           "nicht automatisch gebucht. Bitte buchen oder überspringen.")
        zeilen.append((f, key))
        if buchen and _ausfuehrung_buchen(conn, f, key):
            _merke_meldung(f"Sparplan-Ausführung {f['name']} vom {_datum_de(f['soll_datum'])} gebucht.")
            _reset("spar")
            st.rerun()
        if skip:
            db.sparplan_ueberspringen(conn, f["sparplan_id"], f["soll_datum"])
            _merke_meldung(f"Ausführung {f['name']} vom {_datum_de(f['soll_datum'])} übersprungen.")
            _reset("spar")
            st.rerun()

    if len(zeilen) > 1 and st.button(f"✅ Alle {len(zeilen)} buchen", type="primary", key=f"dp_sp_alle_{n}"):
        gebucht = sum(_ausfuehrung_buchen(conn, f, key) for f, key in zeilen)
        _merke_meldung(f"{gebucht} von {len(zeilen)} Sparplan-Ausführungen gebucht.")
        _reset("spar")
        st.rerun()


def _ausfuehrung_buchen(conn, f, key):
    """Bucht eine Ausführung mit den Werten aus den Eingabefeldern. True bei Erfolg."""
    ss = st.session_state
    try:
        if ss[f"{key}_stueck"] <= 0:
            raise BuchungsFehler("Bitte Kurs oder Stückzahl eintragen.")
        db.sparplan_ausfuehren(conn, f["sparplan_id"], f["soll_datum"], ss[f"{key}_datum"],
                               stueck=ss[f"{key}_stueck"], betrag=ss[f"{key}_betrag"],
                               gebuehren=ss[f"{key}_gebuehren"])
    except BuchungsFehler as exc:
        st.error(f"{f['name']} ({_datum_de(f['soll_datum'])}): {exc}")
        return False
    return True


def _sparplan_status(p):
    if not p["aktiv"]:
        return "⏸️ pausiert"
    if p["ende"] and date.fromisoformat(p["ende"]) < date.today():
        return "⏹️ beendet"
    return "▶️ aktiv"


def _sparplan_felder(prefix, p=None):
    """Eingabefelder eines Sparplans. Rückgabe: dict für sparplan_anlegen/-aendern."""
    p = p or {}
    c = st.columns(4)
    betrag = c[0].number_input("Sparrate €", min_value=0.0, value=float(p.get("betrag") or 50.0),
                               step=5.0, format="%.2f", key=f"{prefix}_betrag",
                               help="Anlagebetrag je Ausführung (Kurswert).")
    gebuehren = c[1].number_input("Gebühren je Ausführung €", min_value=0.0,
                                  value=float(p.get("gebuehren") or 0.0), step=0.5, format="%.2f",
                                  key=f"{prefix}_gebuehren")
    tag = c[2].number_input("Ausführungstag im Monat", min_value=1, max_value=31,
                            value=int(p.get("tag") or 1), step=1, key=f"{prefix}_tag",
                            help="z. B. 1 oder 23. Gibt es den Tag im Monat nicht (31.), gilt der "
                                 "Monatsletzte. Fällt er aufs Wochenende, wird der nächste "
                                 "Handelstag vorgeschlagen.")
    intervall = c[3].selectbox("Intervall", list(db.INTERVALLE), format_func=db.INTERVALLE.get,
                               index=list(db.INTERVALLE).index(int(p.get("intervall") or 1)),
                               key=f"{prefix}_intervall")
    c = st.columns(4)
    start = c[0].date_input("Erste Ausführung ab",
                            value=date.fromisoformat(p["start"]) if p.get("start") else date.today(),
                            min_value=date(1990, 1, 1), format="DD.MM.YYYY", key=f"{prefix}_start")
    mit_ende = c[1].checkbox("Mit Enddatum", value=bool(p.get("ende")), key=f"{prefix}_mit_ende")
    ende = None
    if mit_ende:
        ende = c[2].date_input("Letzte Ausführung bis",
                               value=date.fromisoformat(p["ende"]) if p.get("ende") else date.today(),
                               min_value=date(1990, 1, 1), format="DD.MM.YYYY", key=f"{prefix}_ende")
    werte = {"betrag": betrag, "gebuehren": gebuehren, "tag": int(tag), "intervall": intervall,
             "start": start, "ende": ende}
    vorschau = {"tag": int(tag), "intervall": intervall, "start": start.isoformat(),
                "ende": ende.isoformat() if ende else None, "aktiv": 1}
    termine = db.sparplan_termine(vorschau, date.today())
    naechster = db.naechster_termin(vorschau)
    info = f"Nächste Ausführung: {naechster:%d.%m.%Y}" if naechster else "Keine weitere Ausführung."
    if termine and not p:
        info += (f" · {len(termine)} Termin(e) bis heute werden als fällig vorgeschlagen "
                 "(einzeln buchen oder überspringen, sonst bucht das Dashboard sie automatisch, "
                 "falls das in den Einstellungen an ist).")
    st.caption(info)
    return werte


def _sparplan_neu(conn):
    n = _nonce("sp_neu")
    prefix = f"dp_spneu_{n}"
    papiere = db.wertpapiere(conn)
    wahl_neu = "🔎 Neues Wertpapier suchen"
    namen = {w["id"]: _wertpapier_label(w) for w in papiere}
    auswahl = st.selectbox("Wertpapier", [wahl_neu] + list(namen), format_func=lambda o: namen.get(o, o),
                           index=1 if namen else 0, key=f"{prefix}_wp")
    neu = None
    if auswahl == wahl_neu:
        neu = _wertpapier_suche(prefix)
        if neu is None:
            return
    werte = _sparplan_felder(prefix)
    if st.button("💾 Sparplan anlegen", type="primary", key=f"{prefix}_speichern"):
        try:
            wp_id = auswahl
            if neu is not None:
                wp_id = db.wertpapier_anlegen(conn, neu[0], neu[1], neu[2], isin=neu[3], wkn=neu[4])
            db.sparplan_anlegen(conn, wp_id, **werte)
        except BuchungsFehler as exc:
            st.error(str(exc))
            return
        _merke_meldung("Sparplan angelegt.")
        _reset("sp_neu")
        st.rerun()


def _sparplan_bearbeiten(conn, plaene):
    labels = {p["id"]: f"{p['name']} ({p['ticker']}) · {_eur(p['betrag'])} am {p['tag']}. · "
                       f"{db.INTERVALLE[p['intervall']]} · {_sparplan_status(p)}" for p in plaene}
    pid = st.selectbox("Sparplan", list(labels), format_func=labels.get, key="dp_sp_edit_wahl")
    p = next(x for x in plaene if x["id"] == pid)
    prefix = f"dp_spedit_{pid}_{_nonce('sp_edit')}"
    werte = _sparplan_felder(prefix, p)
    c = st.columns([1.3, 1.3, 1, 2])
    if c[0].button("💾 Änderungen speichern", key=f"{prefix}_speichern"):
        try:
            db.sparplan_aendern(conn, pid, **werte)
        except BuchungsFehler as exc:
            st.error(str(exc))
        else:
            _merke_meldung("Sparplan geändert.")
            _reset("sp_edit")
            st.rerun()
    if c[1].button("▶️ Fortsetzen" if not p["aktiv"] else "⏸️ Pausieren", key=f"{prefix}_pause",
                   help="Termine während der Pause werden nicht nachgeholt."):
        db.sparplan_aktiv_setzen(conn, pid, not p["aktiv"])
        _merke_meldung("Sparplan fortgesetzt." if not p["aktiv"] else "Sparplan pausiert.")
        _reset("sp_edit")
        st.rerun()
    sicher = c[3].checkbox("Ja, Sparplan löschen", key=f"{prefix}_sicher",
                           help="Bereits gebuchte Käufe bleiben erhalten.")
    if c[2].button("🗑️ Löschen", disabled=not sicher, key=f"{prefix}_loeschen"):
        db.sparplan_loeschen(conn, pid)
        _merke_meldung("Sparplan gelöscht. Die gebuchten Käufe bleiben erhalten.")
        _reset("sp_edit")
        st.rerun()


def _tab_sparplaene(conn):
    st.markdown("#### Fällige Ausführungen")
    faellig = db.faellige_ausfuehrungen(conn)
    if faellig:
        _faellige_bestaetigen(conn, faellig)
    else:
        st.caption("Keine fälligen Ausführungen. Am Ausführungstag erscheinen sie hier zum Bestätigen.")

    plaene = db.sparplaene(conn)
    st.markdown("#### Meine Sparpläne")
    if plaene:
        df = pd.DataFrame([{
            "Wertpapier": f"{p['name']} ({p['ticker']})", "Sparrate €": p["betrag"],
            "Gebühren €": p["gebuehren"], "Ausführung": f"am {p['tag']}., {db.INTERVALLE[p['intervall']]}",
            "Start": _datum_de(p["start"]), "Ende": _datum_de(p["ende"]) or "–",
            "Status": _sparplan_status(p),
            "Nächste": _datum_de(db.naechster_termin(p)) or "–",
            "Gebucht": p["gebucht"],
        } for p in plaene])
        st.dataframe(df, hide_index=True, width="stretch", column_config={
            "Sparrate €": st.column_config.NumberColumn(format="%.2f"),
            "Gebühren €": st.column_config.NumberColumn(format="%.2f"),
            "Nächste": st.column_config.TextColumn(help="Nächste Ausführung"),
            "Gebucht": st.column_config.NumberColumn(help="Anzahl gebuchter Ausführungen"),
        })
        st.caption(f"Summe aktiver Sparraten pro Monat: "
                   f"{_eur(sum(p['betrag'] / p['intervall'] for p in plaene if _sparplan_status(p) == '▶️ aktiv'))}")
    else:
        st.caption("Noch keine Sparpläne.")

    with st.expander("➕ Neuer Sparplan", expanded=not plaene):
        _sparplan_neu(conn)
    if plaene:
        with st.expander("✏️ Sparplan bearbeiten, pausieren oder löschen"):
            _sparplan_bearbeiten(conn, plaene)


# ---------------------------------------------------------------------------
# Einstieg
# ---------------------------------------------------------------------------

def show_depot():
    st.title("🏦 Mein Depot (in EUR)")
    # Fester Platz für Meldungen: Ein Element, das nur manchmal vor den Tabs steht,
    # würde die Tabs neu aufbauen und auf den ersten Tab zurückspringen lassen.
    meldung_slot = st.empty()
    hinweis_slot = st.empty()
    meldung = st.session_state.pop("dp_meldung", None)
    if meldung:
        meldung_slot.success(meldung)
    try:
        conn = db.connect()
    except Exception as exc:
        st.error(f"Die Depot-Datenbank konnte nicht geöffnet werden: {exc}")
        return
    try:
        faellig = len(db.faellige_ausfuehrungen(conn))
        if faellig:
            hinweis_slot.info(f"🔁 {faellig} Sparplan-Ausführung(en) warten auf Bestätigung: "
                              "Tab **🔁 Sparpläne**.")
        # Mit key und on_change="rerun" merkt sich Streamlit den gewählten Tab (nach dem
        # Speichern bleibt man im Tab) und führt nur den Inhalt des offenen Tabs aus.
        tabs = st.tabs(["📊 Bestand", "💶 Dividenden & Kosten", "➕ Buchung erfassen",
                        "🔁 Sparpläne", "📒 Buchungen"], key="dp_tabs", on_change="rerun")
        inhalte = (lambda: _tab_bestand(conn),
                   lambda: _tab_ertraege(conn),
                   lambda: _tab_erfassen(conn),
                   lambda: _tab_sparplaene(conn),
                   lambda: _tab_buchungen(conn))
        for tab, inhalt in zip(tabs, inhalte):
            with tab:
                if tab.open:
                    inhalt()
    finally:
        conn.close()
    st.caption("🔒 Die Buchungen liegen nur lokal in `config/depot.db` und werden nicht in Git "
               "eingecheckt. Zum Sichern genügt es, diese Datei zu kopieren.")
