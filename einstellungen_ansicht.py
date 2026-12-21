"""Ansicht "⚙️ Einstellungen" (Tabs „Allgemein“ und „Datenbank“).

Die Eingabefelder entstehen aus einstellungen.EINSTELLUNGEN, gruppiert nach
"bereich". Gespeichert wird in der Tabelle `einstellungen` von config/depot.db.
"""

from itertools import groupby

import streamlit as st

import depot_db as db
import einstellungen as einst
import kurs_cache as kc


def _feld(schluessel, b, wert):
    """Eingabefeld passend zum Typ der Einstellung."""
    key = f"einst_{schluessel}"
    if b["typ"] is bool:
        return st.checkbox(b["titel"], value=wert, help=b.get("hilfe"), key=key)
    if b["typ"] in (int, float):
        schritt = 1 if b["typ"] is int else 0.1
        return st.number_input(b["titel"], value=wert, min_value=b.get("min"), max_value=b.get("max"),
                               step=schritt, help=b.get("hilfe"), key=key)
    return st.text_input(b["titel"], value=str(wert), help=b.get("hilfe"), key=key)


def _kurs_speicher(conn):
    st.markdown("#### Kurs-Speicher")
    s = kc.statistik(conn)
    letzter = f", letzter Abruf {s['letzter_abruf']:%d.%m.%Y %H:%M} Uhr" if s["letzter_abruf"] else ""
    anzahl = f"{s['kurse']:,}".replace(",", ".")
    st.caption(f"Gespeichert: {s['ticker']} Wertpapiere und Wechselkurse mit zusammen "
               f"{anzahl} Tageskursen{letzter}. "
               "Beim Öffnen von „Mein Depot“ werden nur fehlende und neue Tage nachgeladen.")
    c = st.columns([1.4, 1.2, 2])
    if c[0].button("🔄 Beim nächsten Öffnen neu laden", key="einst_kurse_veraltet",
                   help="Die gespeicherten Kurse bleiben, beim nächsten Öffnen werden neue Tage geholt."):
        kc.als_veraltet_markieren(conn)
        st.success("Die Kurse werden beim nächsten Öffnen von „Mein Depot“ neu geholt.")
    sicher = c[2].checkbox("Ja, alle gespeicherten Kurse löschen", key="einst_kurse_sicher")
    if c[1].button("🗑️ Kurs-Speicher leeren", disabled=not sicher, key="einst_kurse_leeren",
                   help="Alle Kurse werden beim nächsten Öffnen komplett neu geladen. Buchungen "
                        "bleiben unverändert."):
        kc.leeren(conn)
        st.success("Kurs-Speicher geleert.")


def show_einstellungen():
    st.title("⚙️ Einstellungen")
    # Wie in „Mein Depot“: gewählter Tab bleibt erhalten, nur der offene Tab wird ausgeführt
    tabs = st.tabs(["⚙️ Allgemein", "🗄️ Datenbank"], key="einst_tabs", on_change="rerun")
    if tabs[0].open:
        with tabs[0]:
            _allgemein()
    if tabs[1].open:
        with tabs[1]:
            from db_explorer_ansicht import show_db_explorer
            show_db_explorer()


def _allgemein():
    try:
        conn = db.connect()
    except Exception as exc:
        st.error(f"Die Datenbank konnte nicht geöffnet werden: {exc}")
        return
    try:
        werte = einst.alle(conn)
        with st.form("einst_form", border=False):
            neu = {}
            reihen = groupby(einst.EINSTELLUNGEN.items(), key=lambda kv: kv[1]["bereich"])
            for bereich, eintraege in reihen:
                st.markdown(f"#### {bereich}")
                for schluessel, b in eintraege:
                    neu[schluessel] = _feld(schluessel, b, werte[schluessel])
            gespeichert = st.form_submit_button("💾 Speichern", type="primary")
        if gespeichert:
            try:
                for schluessel, wert in neu.items():
                    einst.speichern(conn, schluessel, wert)
            except einst.EinstellungsFehler as exc:
                st.error(str(exc))
            else:
                st.success("Einstellungen gespeichert.")
        st.divider()
        _kurs_speicher(conn)
    finally:
        conn.close()
    st.caption("Die Einstellungen liegen in `config/depot.db` (Tabelle `einstellungen`). "
               "Nur Werte, die vom Standard abweichen, werden gespeichert.")
