"""Einstellungen des Dashboards, gespeichert in der Tabelle `einstellungen` von config/depot.db.

Jede Einstellung ist in EINSTELLUNGEN beschrieben (Typ, Standardwert, Grenzen,
Beschriftung). Die Ansicht "⚙️ Einstellungen" (einstellungen_ansicht.py) baut
ihre Eingabefelder aus dieser Liste. Eine neue Einstellung braucht daher nur
einen neuen Eintrag hier; gespeichert wird nur, was vom Standard abweicht.

Dieses Modul kommt ohne Streamlit aus und lässt sich einzeln testen
(siehe tests/test_einstellungen.py).
"""

from datetime import datetime

# schluessel -> Beschreibung
#   bereich:  Überschrift in der Einstellungsansicht
#   titel:    Beschriftung des Eingabefelds
#   typ:      int, float, bool oder str
#   standard: Wert, solange nichts gespeichert ist
#   min/max:  Grenzen für Zahlen (optional)
#   hilfe:    Erklärung (optional)
EINSTELLUNGEN = {
    "kurse_max_alter_minuten": {
        "bereich": "Kurse (Mein Depot)",
        "titel": "Kurse neu holen nach (Minuten)",
        "typ": int, "standard": 60, "min": 1, "max": 1440,
        "hilfe": "So lange werden die gespeicherten Kurse verwendet, danach holt das Dashboard "
                 "neue Kurse von Yahoo Finance. Mit „🔄 Kurse neu laden“ im Bestand geht es "
                 "jederzeit sofort.",
    },
    "sparplan_automatisch": {
        "bereich": "Sparpläne (Mein Depot)",
        "titel": "Fällige Sparpläne automatisch buchen",
        "typ": bool, "standard": True,
        "hilfe": "Beim Öffnen des Dashboards werden fällige Ausführungen zum Kurs um 15:00 Uhr "
                 "gebucht. Gibt es im selben Monat schon einen Kauf, wird nicht automatisch "
                 "gebucht. Aus: Jede Ausführung wird von Hand bestätigt.",
    },
    "ersteller_email": {
        "bereich": "Über das Dashboard",
        "titel": "E-Mail des Erstellers",
        "typ": str, "standard": "",
        "hilfe": "Erscheint oben im Menü unter „Hilfe“ → „Über das Dashboard“. Die Adresse wird nur "
                 "lokal gespeichert, nicht im Programmcode. Leer: Es wird keine angezeigt.",
    },
}


class EinstellungsFehler(ValueError):
    """Ungültiger Wert oder unbekannte Einstellung."""


def _beschreibung(schluessel):
    try:
        return EINSTELLUNGEN[schluessel]
    except KeyError:
        raise EinstellungsFehler(f"Unbekannte Einstellung: {schluessel}") from None


def _umwandeln(schluessel, wert):
    """Wandelt wert in den Typ der Einstellung und prüft die Grenzen."""
    b = _beschreibung(schluessel)
    typ = b["typ"]
    try:
        if typ is bool:
            wert = wert if isinstance(wert, bool) else str(wert).strip().lower() in ("1", "true", "ja")
        else:
            wert = typ(wert)
    except (TypeError, ValueError):
        raise EinstellungsFehler(f"{b['titel']}: ungültiger Wert {wert!r}.") from None
    if typ in (int, float):
        if "min" in b and wert < b["min"]:
            raise EinstellungsFehler(f"{b['titel']}: mindestens {b['min']}.")
        if "max" in b and wert > b["max"]:
            raise EinstellungsFehler(f"{b['titel']}: höchstens {b['max']}.")
    return wert


def lesen(conn, schluessel):
    """Wert einer Einstellung (gespeichert oder Standard)."""
    b = _beschreibung(schluessel)
    row = conn.execute("SELECT wert FROM einstellungen WHERE schluessel = ?", (schluessel,)).fetchone()
    if row is None:
        return b["standard"]
    try:
        return _umwandeln(schluessel, row["wert"])
    except EinstellungsFehler:
        return b["standard"]  # ungültig gespeichert (z. B. Grenzen geändert): Standard


def alle(conn):
    """Alle Einstellungen als dict schluessel -> Wert."""
    return {k: lesen(conn, k) for k in EINSTELLUNGEN}


def speichern(conn, schluessel, wert):
    """Speichert eine Einstellung. Der Standardwert wird nicht gespeichert, sondern gelöscht."""
    wert = _umwandeln(schluessel, wert)
    with conn:
        if wert == EINSTELLUNGEN[schluessel]["standard"]:
            conn.execute("DELETE FROM einstellungen WHERE schluessel = ?", (schluessel,))
        else:
            conn.execute("INSERT OR REPLACE INTO einstellungen (schluessel, wert, geaendert) "
                         "VALUES (?, ?, ?)",
                         (schluessel, str(wert), datetime.now().isoformat(timespec="seconds")))
    return wert
