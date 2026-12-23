"""Menüleiste oben im Dashboard: „Datei“ (Anwendung schließen) und „Hilfe“ (Über)."""

import os
import signal
import threading

import streamlit as st

import depot_db as db
import einstellungen as einst
from version import version

ERSTELLER = "Sascha Paintner"
SCHLIESSEN = "⏻ Anwendung schließen"
UEBER = "ℹ️ Über das Dashboard"


def _programm_beenden():
    os.kill(os.getpid(), signal.SIGTERM)


@st.dialog("Anwendung schließen")
def _schliessen_dialog():
    platz = st.empty()
    with platz.container():
        st.write("Das Dashboard wird beendet, auch in anderen offenen Browser-Tabs. "
                 "Zum erneuten Öffnen musst du es wieder starten.")
        c = st.columns(2)
        beenden = c[0].button("Ja, beenden", type="primary", key="menue_beenden", width="stretch")
        if c[1].button("Abbrechen", key="menue_abbrechen", width="stretch"):
            st.rerun()
    if beenden:
        platz.success("Das Dashboard ist beendet. Du kannst diesen Browser-Tab jetzt schließen.")
        # Kurz warten, damit die Meldung noch im Browser ankommt
        threading.Timer(1.0, _programm_beenden).start()


def _email():
    """E-Mail des Erstellers aus den Einstellungen (nur lokal gespeichert, nicht im Code)."""
    try:
        conn = db.connect()
    except Exception:
        return ""
    try:
        return einst.lesen(conn, "ersteller_email").strip()
    finally:
        conn.close()


@st.dialog("Über das Dashboard")
def _ueber_dialog():
    st.markdown("#### 📈 Aktien-Dashboard")
    st.markdown(f"**Version:** {version()}")
    st.markdown(f"**Ersteller:** {ERSTELLER}")
    email = _email()
    if email:
        st.markdown("**E-Mail:**")
        st.code(email, language=None)


def menueleiste():
    """Zeigt die Menüleiste. In app.py vor allen anderen Elementen aufrufen."""
    with st.container(horizontal=True, gap="small", key="menueleiste"):
        datei = st.menu_button("Datei", [SCHLIESSEN], type="tertiary", key="menue_datei")
        hilfe = st.menu_button("Hilfe", [UEBER], type="tertiary", key="menue_hilfe")
    if datei == SCHLIESSEN:
        _schliessen_dialog()
    elif hilfe == UEBER:
        _ueber_dialog()
