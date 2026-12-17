"""Ansicht "Mein Depot": echte Buchungen (Kauf, Verkauf, Dividende) in SQLite.

Die Daten liegen in config/depot.db (siehe depot_db.py). Alle Beträge werden
in EUR erfasst, so wie sie auf der Abrechnung des Brokers stehen.
"""

from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yfinance as yf

import depot_db as db
import pp_import
from depot_db import DIVIDENDE, KAUF, VERKAUF, BuchungsFehler
from ticker_search import ist_wkn, kennungen_aus_suchbegriff, wkn_zu_isin

ETF_TYPES = ("ETF", "MUTUALFUND")


def _eur(value):
    if value is None:
        return "N/A"
    return f"{value:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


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

def _aktueller_kurs(ticker, load_stock_data):
    """Letzter Kurs in EUR oder None (z. B. wenn die Umrechnung fehlschlägt)."""
    try:
        hist, info = load_stock_data(ticker, "5d")
    except Exception:
        return None
    if hist.empty or info.get("currency") != "EUR":
        return None
    close = hist["Close"].dropna()
    return float(close.iloc[-1]) if not close.empty else None


# ---------------------------------------------------------------------------
# Tab: Bestand
# ---------------------------------------------------------------------------

def _tab_bestand(conn, load_stock_data):
    alle = db.buchungen(conn)
    if not alle:
        st.info("Noch keine Buchungen. Lege im Tab **➕ Buchung erfassen** deinen ersten Kauf an.")
        return
    papiere = {w["id"]: w for w in db.wertpapiere(conn)}
    positionen = db.positionen_berechnen(alle)

    offen, geschlossen, ohne_kurs = [], [], []
    for wp_id, p in positionen.items():
        w = papiere[wp_id]
        zeile = {"Wertpapier": w["name"], "Ticker": w["ticker"], "Typ": w["typ"], **p}
        if p["stueck"] > 0:
            kurs = _aktueller_kurs(w["ticker"], load_stock_data)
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

    if ohne_kurs:
        st.warning("Kein aktueller Kurs in EUR für: " + ", ".join(ohne_kurs) +
                   ". Kurswert und Gewinn dieser Positionen fehlen in den Summen. "
                   "Den Ticker kannst du unter „✏️ Ticker ändern“ korrigieren.")
    _ticker_aendern(conn, papiere, positionen, ohne_kurs, load_stock_data)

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
            "Erster Kauf": st.column_config.DateColumn(format="DD.MM.YYYY"),
        })
    else:
        st.caption("Keine offenen Positionen.")

    if geschlossen:
        with st.expander(f"Geschlossene Positionen ({len(geschlossen)})"):
            df = pd.DataFrame([{
                "Wertpapier": z["Wertpapier"], "Ticker": z["Ticker"],
                "Realisiert €": z["realisiert"], "Dividenden netto €": z["dividenden_netto"],
                "Steuern €": z["steuern"] + z["quellensteuer"],
            } for z in geschlossen])
            st.dataframe(df, hide_index=True, width="stretch", column_config={
                "Realisiert €": st.column_config.NumberColumn(format="%+.2f"),
                "Dividenden netto €": st.column_config.NumberColumn(format="%.2f"),
                "Steuern €": st.column_config.NumberColumn(format="%.2f"),
            })
            st.caption("Wertpapiere bleiben mit ihren Dividenden und Gewinnen erhalten, "
                       "auch wenn alle Stücke verkauft sind.")

    st.caption("Einstand = Kurswert der noch gehaltenen Stücke plus anteilige Kaufgebühren, "
               "nach FIFO (zuerst gekaufte Stücke werden zuerst verkauft). Kurse von Yahoo "
               "Finance, tagesgenau in EUR umgerechnet.")


def _ticker_aendern(conn, papiere, positionen, ohne_kurs, load_stock_data):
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
            gemerkt = ""
        except (OSError, ValueError) as exc:
            gemerkt = f" Für künftige Importe konnte er nicht gespeichert werden: {exc}"
        kurs = _aktueller_kurs(neu, load_stock_data)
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
    st.dataframe(pd.DataFrame(zeilen), hide_index=True, width="stretch", column_config={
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

def _buchungsfelder(art, prefix, vorgabe=None, bestand=None):
    """Zeichnet die Eingabefelder und gibt die Werte als dict zurück.

    vorgabe: vorhandene Buchung (Bearbeiten) oder None (neue Buchung).
    bestand: aktueller Bestand, wird bei einer neuen Dividende als Stückzahl vorgeschlagen.
    """
    v = vorgabe or {}
    prefix = f"{prefix}_{art}"  # eigene Felder je Buchungsart, nichts wird übernommen
    c = st.columns(3)
    datum = c[0].date_input("Datum", value=date.fromisoformat(v["datum"]) if v else date.today(),
                            min_value=date(1990, 1, 1), max_value=date.today(),
                            format="DD.MM.YYYY", key=f"{prefix}_datum")
    if art == DIVIDENDE:
        stueck_vorschlag = v.get("stueck") if vorgabe else bestand
        stueck = c[1].number_input("Stück (optional)", min_value=0.0, value=float(stueck_vorschlag or 0),
                                   step=1.0, format="%.6f", key=f"{prefix}_stueck",
                                   help="Stückzahl am Ex-Tag, nur zur Information.")
        betrag = c[2].number_input("Dividende brutto €", min_value=0.0,
                                   value=float(v.get("betrag") or 0), step=1.0, format="%.2f",
                                   key=f"{prefix}_betrag")
    else:
        stueck = c[1].number_input("Stück", min_value=0.0, value=float(v.get("stueck") or 0),
                                   step=1.0, format="%.6f", key=f"{prefix}_stueck")
        betrag = c[2].number_input("Kurswert €", min_value=0.0, value=float(v.get("betrag") or 0),
                                   step=10.0, format="%.2f", key=f"{prefix}_betrag",
                                   help="Stück × Kurs laut Abrechnung, ohne Gebühren und Steuern.")
    c = st.columns(3)
    gebuehren = c[0].number_input("Gebühren €", min_value=0.0, value=float(v.get("gebuehren") or 0),
                                  step=1.0, format="%.2f", key=f"{prefix}_gebuehren",
                                  help="Provision, Börsenplatzentgelt, Fremdspesen.")
    steuern = c[1].number_input("Steuern €", min_value=0.0, value=float(v.get("steuern") or 0),
                                step=1.0, format="%.2f", key=f"{prefix}_steuern",
                                help="Abgeltungsteuer, Solidaritätszuschlag und ggf. Kirchensteuer.")
    quellensteuer = 0.0
    if art == DIVIDENDE:
        quellensteuer = c[2].number_input("Quellensteuer €", min_value=0.0,
                                          value=float(v.get("quellensteuer") or 0), step=1.0,
                                          format="%.2f", key=f"{prefix}_qst",
                                          help="Im Ausland einbehaltene Steuer, z. B. 15 % bei US-Aktien.")
    notiz = st.text_input("Notiz (optional)", value=v.get("notiz") or "", key=f"{prefix}_notiz")

    # Zusammenfassung wie auf der Abrechnung
    if art == KAUF and betrag > 0:
        kurs = f", Kurs {_eur(betrag / stueck)}" if stueck > 0 else ""
        st.caption(f"Belastung: **{_eur(betrag + gebuehren + steuern)}**{kurs}")
    elif art == VERKAUF and betrag > 0:
        kurs = f", Kurs {_eur(betrag / stueck)}" if stueck > 0 else ""
        st.caption(f"Gutschrift: **{_eur(betrag - gebuehren - steuern)}**{kurs}")
    elif art == DIVIDENDE and betrag > 0:
        st.caption(f"Netto-Gutschrift: **{_eur(betrag - gebuehren - steuern - quellensteuer)}**")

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


def _tab_erfassen(conn):
    n = _nonce("erfassen")
    prefix = f"dp_neu_{n}"
    papiere = db.wertpapiere(conn)
    positionen = db.positionen_berechnen(db.buchungen(conn))

    art = st.radio("Buchungsart", [KAUF, VERKAUF, DIVIDENDE], horizontal=True, key="dp_art")

    wahl_neu = "🔎 Neues Wertpapier suchen"
    if art == KAUF:
        optionen = [wahl_neu] + [w["id"] for w in papiere]
    else:
        # Verkauf nur mit Bestand; Dividende für alle bekannten Wertpapiere
        optionen = [w["id"] for w in papiere
                    if art == DIVIDENDE or positionen.get(w["id"], {}).get("stueck", 0) > 0]
        if not optionen:
            st.info("Es gibt noch keine Wertpapiere mit Bestand. Erfasse zuerst einen Kauf."
                    if art == VERKAUF else "Es gibt noch keine Wertpapiere. Erfasse zuerst einen Kauf.")
            return
    namen = {w["id"]: _wertpapier_label(w) for w in papiere}
    hilfe = ("Liste der schon erfassten Wertpapiere. Tippen filtert die Liste (Name, Ticker, "
             "ISIN oder WKN). Ein neues Wertpapier über „🔎 Neues Wertpapier suchen“ "
             "und das Suchfeld darunter finden.")
    auswahl = st.selectbox("Wertpapier aus dem Depot oder neu suchen" if art == KAUF
                           else "Wertpapier aus dem Depot", optionen,
                           format_func=lambda o: namen.get(o, o), key=f"{prefix}_wp", help=hilfe)

    neu = None
    if auswahl == wahl_neu:
        neu = _wertpapier_suche(prefix)
        if neu is None:
            return
    else:
        bestand = positionen.get(auswahl, {}).get("stueck", 0)
        st.caption(f"Aktueller Bestand: {bestand:g} Stück".replace(".", ","))

    werte = _buchungsfelder(art, prefix, bestand=None if neu else positionen.get(auswahl, {}).get("stueck"))
    if st.button(f"💾 {art} speichern", type="primary", key=f"{prefix}_speichern"):
        try:
            wp_id = auswahl
            if neu is not None:
                wp_id = db.wertpapier_anlegen(conn, neu[0], neu[1], neu[2], isin=neu[3], wkn=neu[4])
            db.buchung_anlegen(conn, wp_id, art, **werte)
        except BuchungsFehler as exc:
            st.error(str(exc))
            return
        _merke_meldung(f"{art} gespeichert.")
        _reset("erfassen")
        st.rerun()


# ---------------------------------------------------------------------------
# Tab: Buchungen (Liste, bearbeiten, löschen)
# ---------------------------------------------------------------------------

def _gesamt(b):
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
    filter_art = c[1].multiselect("Buchungsart", [KAUF, VERKAUF, DIVIDENDE],
                                  default=[KAUF, VERKAUF, DIVIDENDE], key="dp_filter_art")
    liste = [b for b in alle if (filter_wp is None or b["wertpapier_id"] == filter_wp)
             and b["art"] in filter_art]
    liste = list(reversed(liste))  # neueste zuerst

    df = pd.DataFrame([{
        "Nr.": b["id"], "Datum": pd.to_datetime(b["datum"]), "Art": b["art"],
        "Wertpapier": b["name"], "Ticker": b["ticker"], "Stück": b["stueck"],
        "Kurswert/Brutto €": b["betrag"], "Gebühren €": b["gebuehren"], "Steuern €": b["steuern"],
        "Quellensteuer €": b["quellensteuer"], "Gesamt €": _gesamt(b), "Notiz": b["notiz"] or "",
    } for b in liste])
    st.dataframe(df, hide_index=True, width="stretch", column_config={
        "Datum": st.column_config.DateColumn(format="DD.MM.YYYY"),
        "Stück": st.column_config.NumberColumn(format="%.4f"),
        "Kurswert/Brutto €": st.column_config.NumberColumn(format="%.2f"),
        "Gebühren €": st.column_config.NumberColumn(format="%.2f"),
        "Steuern €": st.column_config.NumberColumn(format="%.2f"),
        "Quellensteuer €": st.column_config.NumberColumn(format="%.2f"),
        "Gesamt €": st.column_config.NumberColumn(
            format="%+.2f", help="Belastung (−) bzw. Gutschrift (+) laut Abrechnung"),
    })

    st.markdown("#### Buchung bearbeiten oder löschen")
    if not liste:
        return
    labels = {b["id"]: f"Nr. {b['id']} · {pd.to_datetime(b['datum']):%d.%m.%Y} · {b['art']} · "
                       f"{b['name']} · {_eur(b['betrag'])}" for b in liste}
    bid = st.selectbox("Buchung", list(labels), format_func=labels.get, key="dp_edit_wahl")
    b = next(x for x in liste if x["id"] == bid)
    prefix = f"dp_edit_{bid}_{_nonce('edit')}"
    werte = _buchungsfelder(b["art"], prefix, vorgabe=b)

    c = st.columns([1, 1, 2])
    if c[0].button("💾 Änderungen speichern", key=f"{prefix}_speichern"):
        try:
            db.buchung_aendern(conn, bid, **werte)
        except BuchungsFehler as exc:
            st.error(str(exc))
        else:
            _merke_meldung("Buchung geändert.")
            _reset("edit")
            st.rerun()
    sicher = c[2].checkbox("Ja, diese Buchung löschen", key=f"{prefix}_sicher")
    if c[1].button("🗑️ Löschen", disabled=not sicher, key=f"{prefix}_loeschen"):
        try:
            db.buchung_loeschen(conn, bid)
        except BuchungsFehler as exc:
            st.error(str(exc))
        else:
            _merke_meldung("Buchung gelöscht.")
            _reset("edit")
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
# Einstieg
# ---------------------------------------------------------------------------

def show_depot(load_stock_data):
    st.title("🏦 Mein Depot (in EUR)")
    # Fester Platz für Meldungen: Ein Element, das nur manchmal vor den Tabs steht,
    # würde die Tabs neu aufbauen und auf den ersten Tab zurückspringen lassen.
    meldung_slot = st.empty()
    meldung = st.session_state.pop("dp_meldung", None)
    if meldung:
        meldung_slot.success(meldung)
    try:
        conn = db.connect()
    except Exception as exc:
        st.error(f"Die Depot-Datenbank konnte nicht geöffnet werden: {exc}")
        return
    try:
        # Mit key und on_change="rerun" merkt sich Streamlit den gewählten Tab (nach dem
        # Speichern bleibt man im Tab) und führt nur den Inhalt des offenen Tabs aus.
        tabs = st.tabs(["📊 Bestand", "💶 Dividenden & Kosten", "➕ Buchung erfassen",
                        "📒 Buchungen"], key="dp_tabs", on_change="rerun")
        inhalte = (lambda: _tab_bestand(conn, load_stock_data),
                   lambda: _tab_ertraege(conn),
                   lambda: _tab_erfassen(conn),
                   lambda: _tab_buchungen(conn))
        for tab, inhalt in zip(tabs, inhalte):
            with tab:
                if tab.open:
                    inhalt()
    finally:
        conn.close()
    st.caption("🔒 Die Buchungen liegen nur lokal in `config/depot.db` und werden nicht in Git "
               "eingecheckt. Zum Sichern genügt es, diese Datei zu kopieren.")
