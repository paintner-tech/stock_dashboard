"""Tab „🗄️ Datenbank“ in den Einstellungen: Datenbank-Explorer, nur lesend.

Die Logik steht in db_explorer.py.
"""

import streamlit as st

import db_explorer as ex

_EIGENE = "— eigene Abfrage —"


def _groesse(byte):
    for einheit in ("Byte", "KB", "MB", "GB"):
        if byte < 1024 or einheit == "GB":
            text = f"{byte:.0f} {einheit}" if einheit == "Byte" else f"{byte:.1f} {einheit}"
            return text.replace(".", ",")
        byte /= 1024


def _zahl(n):
    return f"{n:,}".replace(",", ".")


def _uebersicht(conn):
    s = ex.statistik(conn)
    t = s["tabellen"]
    c = st.columns(4)
    c[0].metric("Dateigröße", _groesse(s["dateigroesse"]))
    c[1].metric("Schema-Version", s["schema_version"],
                help="Version des Datenbankaufbaus (PRAGMA user_version). Steigt mit jeder "
                     "Änderung am Aufbau; das Dashboard bringt ältere Datenbanken selbst auf Stand.")
    c[2].metric("Tabellen", len(t))
    c[3].metric("Zeilen gesamt", _zahl(int(t["Zeilen"].sum())))
    st.dataframe(t, hide_index=True, width="stretch", column_config={
        "Zeilen": st.column_config.NumberColumn(format="localized"),
        "Inhalt": st.column_config.TextColumn(width="large")})
    st.caption(f"SQLite {s['sqlite_version']} · {_zahl(s['seiten'])} Seiten à {_zahl(s['seitengroesse'])} "
               f"Byte · davon ungenutzt: {_groesse(s['frei'])}")


def _tabelle_ansehen(conn):
    namen = ex.tabellen(conn)
    zeilen = {n: ex.zeilen_anzahl(conn, n) for n in namen}
    c = st.columns([2, 2, 2, 1])
    tabelle = c[0].selectbox("Tabelle", namen, key="dbx_tabelle",
                             index=namen.index("buchungen") if "buchungen" in namen else 0,
                             format_func=lambda n: f"{n} ({_zahl(zeilen[n])})")
    suche = c[1].text_input("Suchen", key=f"dbx_suche_{tabelle}", placeholder="in allen Spalten",
                            help="Zeigt nur Zeilen, in denen der Text in irgendeiner Spalte vorkommt. "
                                 "Groß-/Kleinschreibung egal.")
    spalten = ex.spalten(conn, tabelle)
    sortierung = c[2].selectbox("Sortieren nach", ["(gespeicherte Reihenfolge)"] + list(spalten["Spalte"]),
                                key=f"dbx_sort_{tabelle}")
    absteigend = c[3].toggle("absteigend", key=f"dbx_ab_{tabelle}")
    sortierung = None if sortierung.startswith("(") else sortierung

    c = st.columns([1, 1, 4], vertical_alignment="bottom")
    pro_seite = c[0].selectbox("Zeilen je Seite", [50, 100, 500, 1000], index=1, key="dbx_pro_seite")
    # Anzahl Treffer vorab, damit die Seitenzahl begrenzt werden kann
    _, gesamt = ex.tabelle_lesen(conn, tabelle, suche, limit=0)
    seiten = max(1, -(-gesamt // pro_seite))
    # Neuer Schlüssel bei anderer Tabelle, Suche oder Seitengröße: zurück auf Seite 1
    seite = c[1].number_input(f"Seite (von {seiten})", min_value=1, max_value=seiten, step=1,
                              key=f"dbx_seite_{tabelle}_{suche}_{pro_seite}")
    df, gesamt = ex.tabelle_lesen(conn, tabelle, suche, sortierung, absteigend,
                                  limit=pro_seite, offset=(seite - 1) * pro_seite)
    st.dataframe(df, hide_index=True, width="stretch")
    if gesamt:
        von = (seite - 1) * pro_seite + 1
        st.caption(f"Zeilen {_zahl(von)}–{_zahl(von + len(df) - 1)} von {_zahl(gesamt)}"
                   + (f" (gefiltert, Tabelle hat {_zahl(zeilen[tabelle])})" if suche.strip() else ""))
    else:
        st.caption("Keine Zeilen." if not suche.strip() else "Keine Treffer für diese Suche.")

    with st.expander(f"🧱 Aufbau der Tabelle „{tabelle}“"):
        st.dataframe(spalten, hide_index=True, width="stretch")
        idx = ex.indizes(conn, tabelle)
        if idx:
            st.markdown("**Indizes**")
            st.dataframe(idx, hide_index=True, width="stretch")
        st.markdown("**CREATE-Anweisung**")
        st.code(ex.create_sql(conn, tabelle), language="sql")


def _beispiel_uebernehmen():
    wahl = st.session_state["dbx_beispiel"]
    if wahl != _EIGENE:
        st.session_state["dbx_sql"] = ex.BEISPIELE[wahl]


def _sql_abfrage(conn):
    st.selectbox("Beispiel laden", [_EIGENE] + list(ex.BEISPIELE), key="dbx_beispiel",
                 on_change=_beispiel_uebernehmen)
    st.session_state.setdefault("dbx_sql", ex.BEISPIELE["Buchungen mit Wertpapier (neueste zuerst)"])
    with st.form("dbx_form", border=False):
        sql = st.text_area("SQL", key="dbx_sql", height=180,
                           help="Nur lesende Abfragen: SELECT, WITH … SELECT und PRAGMA ohne Wert "
                                "(z. B. PRAGMA table_info(buchungen)). Strg+Enter führt aus.")
        ausfuehren = st.form_submit_button("▶️ Ausführen", type="primary")
    if ausfuehren:
        try:
            st.session_state["dbx_ergebnis"] = (sql, *ex.abfrage(conn, sql), None)
        except ex.ExplorerFehler as exc:
            st.session_state["dbx_ergebnis"] = (sql, None, False, 0.0, str(exc))
    ergebnis = st.session_state.get("dbx_ergebnis")
    if not ergebnis:
        return
    gelaufen, df, gekuerzt, sekunden, fehler = ergebnis
    if gelaufen.strip() != sql.strip():
        st.caption("Ergebnis der zuletzt ausgeführten Abfrage. Geänderte Abfrage mit ▶️ ausführen.")
    if fehler:
        st.error(fehler)
        return
    st.dataframe(df, hide_index=True, width="stretch")
    text = f"{_zahl(len(df))} Zeilen in {sekunden * 1000:.0f} ms".replace(".", ",")
    if gekuerzt:
        st.warning(f"Es gibt mehr als {_zahl(ex.MAX_ZEILEN)} Zeilen; gezeigt werden die ersten "
                   f"{_zahl(ex.MAX_ZEILEN)}. Mit WHERE oder LIMIT einschränken.")
    st.caption(text)


def show_db_explorer():
    try:
        conn = ex.verbinden()
    except ex.ExplorerFehler as exc:
        st.info(str(exc))
        return
    try:
        st.caption("🔒 Nur lesend: Hier lässt sich nichts ändern. Buchungen bitte in „Mein Depot“ "
                   "bearbeiten, nur dort werden sie geprüft.")
        st.markdown("#### Übersicht")
        _uebersicht(conn)
        st.markdown("#### Tabelle ansehen")
        _tabelle_ansehen(conn)
        st.markdown("#### SQL-Abfrage")
        _sql_abfrage(conn)
    finally:
        conn.close()
