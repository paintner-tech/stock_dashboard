"""Führt die automatische Sparplan-Buchung beim Öffnen aus und zeigt den Hinweis dazu."""

from datetime import date, datetime, timedelta

import streamlit as st

import depot_db as db
import einstellungen as einst
import sparplan_auto as auto

SPARPLAN_TAB = "🔁 Sparpläne"
WARTEZEIT = timedelta(minutes=5)  # bis zum nächsten Versuch, wenn ein Kurs fehlte


def _zahl(wert, stellen):
    return f"{wert:,.{stellen}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _buchen():
    ss = st.session_state
    # Im offenen Sparplan-Tab bestätigt man von Hand, dort nicht dazwischenfunken
    if ss.get("dp_tabs") == SPARPLAN_TAB:
        return
    conn = db.connect()
    try:
        if not einst.lesen(conn, "sparplan_automatisch"):
            return
        offen = {(f["sparplan_id"], f["soll_datum"]) for f in auto.offene(conn)}
        if not offen:
            return
        letzter, zuletzt_offen = ss.get("sp_auto_versuch", (None, None))
        if letzter and offen == zuletzt_offen and datetime.now() - letzter < WARTEZEIT:
            return
        with st.spinner("Buche fällige Sparpläne …"):
            gebucht = auto.automatisch_buchen(conn)
        # Direkt nach dem Buchen merken, damit der Hinweis nicht verloren geht
        ss["sp_auto_gebucht"] = ss.get("sp_auto_gebucht", []) + gebucht
        ss["sp_auto_versuch"] = (datetime.now(), offen)
    finally:
        conn.close()


def _hinweis_schliessen():
    st.session_state.pop("sp_auto_gebucht", None)


def sparplaene_automatisch_buchen():
    """In app.py vor der gewählten Ansicht aufrufen."""
    # Fester Platz: Ein Element, das nur manchmal erscheint, würde die Tabs darunter neu aufbauen
    with st.container():
        try:
            _buchen()
        except Exception as exc:
            st.warning(f"Die Sparpläne konnten nicht automatisch gebucht werden: {exc}")
        gebucht = st.session_state.get("sp_auto_gebucht")
        if not gebucht:
            return
        zeilen = [f"- {date.fromisoformat(g['datum']):%d.%m.%Y}: **{g['name']}** ({g['ticker']}), "
                  f"{_zahl(g['betrag'], 2)} €, {_zahl(g['stueck'], 6)} Stück zu "
                  f"{_zahl(g['kurs'], 4)} € ({g['quelle']})" for g in gebucht]
        st.success(f"**🔁 {len(gebucht)} Sparplan-Ausführung(en) automatisch gebucht**\n\n"
                   + "\n".join(zeilen)
                   + "\n\nWeicht die Abrechnung der Bank ab, lässt sich die Buchung unter "
                     "„Mein Depot“ im Tab „📒 Buchungen“ ändern.")
        st.button("Hinweis schließen", key="sp_auto_ok", on_click=_hinweis_schliessen)
