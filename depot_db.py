"""Datenhaltung und Berechnungen für die Ansicht "Mein Depot" (SQLite).

Gespeichert werden Wertpapiere, Buchungen (Kauf, Verkauf, Dividende, Split),
Sparpläne mit ihren erledigten Ausführungen, Einstellungen und
zwischengespeicherte Tageskurse.
Bestände, Einstand und Gewinne werden immer aus den Buchungen berechnet.
Alle Beträge sind in EUR, so wie sie auf der Abrechnung des Brokers stehen.

Wertpapiere bleiben erhalten, auch wenn alle Stücke verkauft sind. Damit
bleiben auch ihre Dividenden und Verkaufsgewinne erhalten.

Dieses Modul kommt ohne Streamlit aus und lässt sich einzeln testen
(siehe tests/test_depot_db.py).
"""

import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

DEPOT_FILE = Path(__file__).parent / "config" / "depot.db"

KAUF = "Kauf"
VERKAUF = "Verkauf"
DIVIDENDE = "Dividende"
SPLIT = "Split"  # Aktiensplit oder Zusammenlegung: aus split_alt Stück werden split_neu
ARTEN = (KAUF, VERKAUF, DIVIDENDE, SPLIT)

# Reihenfolge innerhalb eines Tages: erst kaufen, dann verkaufen. So ist ein
# Kauf und Verkauf am selben Tag möglich, egal in welcher Reihenfolge erfasst.
# Ein Split gilt ab Tagesbeginn, Käufe an diesem Tag sind schon neue Stücke.
_ART_REIHENFOLGE = {SPLIT: -1, KAUF: 0, DIVIDENDE: 1, VERKAUF: 2}

EPS = 1e-9

# Nach einem Split wird der Bestand so gerundet, wie Banken Bruchstücke ausweisen.
# Sonst ließe sich der ausgewiesene Bestand nicht ganz verkaufen.
SPLIT_STELLEN = 5


class BuchungsFehler(ValueError):
    """Eine Buchung ist ungültig, z. B. Verkauf von mehr Stücken als vorhanden."""


# ---------------------------------------------------------------------------
# Schema und Versionen
# ---------------------------------------------------------------------------
#
# Jede Änderung am Schema bekommt einen neuen Eintrag in MIGRATIONEN. Beim
# Öffnen werden alle noch fehlenden Schritte ausgeführt; die erreichte Version
# steht in PRAGMA user_version. Bestehende Schritte nie ändern, nur neue
# anhängen (z. B. ALTER TABLE ... ADD COLUMN oder CREATE TABLE).

MIGRATIONEN = [
    # Version 1: Wertpapiere und Buchungen
    """
    CREATE TABLE wertpapiere (
        id        INTEGER PRIMARY KEY,
        ticker    TEXT NOT NULL UNIQUE,
        name      TEXT NOT NULL,
        typ       TEXT NOT NULL DEFAULT 'Aktie',
        isin      TEXT,
        angelegt  TEXT NOT NULL
    );
    CREATE TABLE buchungen (
        id             INTEGER PRIMARY KEY,
        wertpapier_id  INTEGER NOT NULL REFERENCES wertpapiere(id) ON DELETE RESTRICT,
        art            TEXT NOT NULL CHECK (art IN ('Kauf', 'Verkauf', 'Dividende')),
        datum          TEXT NOT NULL,
        stueck         REAL,
        betrag         REAL NOT NULL CHECK (betrag >= 0),
        gebuehren      REAL NOT NULL DEFAULT 0 CHECK (gebuehren >= 0),
        steuern        REAL NOT NULL DEFAULT 0 CHECK (steuern >= 0),
        quellensteuer  REAL NOT NULL DEFAULT 0 CHECK (quellensteuer >= 0),
        notiz          TEXT,
        erfasst        TEXT NOT NULL
    );
    CREATE INDEX idx_buchungen_wertpapier ON buchungen(wertpapier_id, datum);
    """,
    # Version 2: WKN zum Wertpapier
    """
    ALTER TABLE wertpapiere ADD COLUMN wkn TEXT;
    """,
    # Version 3: Sparpläne und ihre Ausführungen (gebucht oder übersprungen)
    """
    CREATE TABLE sparplaene (
        id             INTEGER PRIMARY KEY,
        wertpapier_id  INTEGER NOT NULL REFERENCES wertpapiere(id) ON DELETE RESTRICT,
        betrag         REAL NOT NULL CHECK (betrag > 0),
        gebuehren      REAL NOT NULL DEFAULT 0 CHECK (gebuehren >= 0),
        tag            INTEGER NOT NULL CHECK (tag BETWEEN 1 AND 31),
        intervall      INTEGER NOT NULL DEFAULT 1 CHECK (intervall IN (1, 2, 3, 6, 12)),
        start          TEXT NOT NULL,
        ende           TEXT,
        aktiv          INTEGER NOT NULL DEFAULT 1,
        angelegt       TEXT NOT NULL
    );
    CREATE TABLE sparplan_ausfuehrungen (
        id             INTEGER PRIMARY KEY,
        sparplan_id    INTEGER NOT NULL REFERENCES sparplaene(id) ON DELETE CASCADE,
        soll_datum     TEXT NOT NULL,
        status         TEXT NOT NULL CHECK (status IN ('gebucht', 'uebersprungen')),
        buchung_id     INTEGER REFERENCES buchungen(id) ON DELETE SET NULL,
        erfasst        TEXT NOT NULL,
        UNIQUE (sparplan_id, soll_datum)
    );
    """,
    # Version 4: Einstellungen und gespeicherte Tageskurse (siehe einstellungen.py, kurs_cache.py)
    """
    CREATE TABLE einstellungen (
        schluessel  TEXT PRIMARY KEY,
        wert        TEXT NOT NULL,
        geaendert   TEXT NOT NULL
    );
    CREATE TABLE kurse (
        ticker  TEXT NOT NULL,
        datum   TEXT NOT NULL,
        kurs    REAL NOT NULL,
        PRIMARY KEY (ticker, datum)
    ) WITHOUT ROWID;
    CREATE TABLE kurs_abrufe (
        ticker     TEXT PRIMARY KEY,
        waehrung   TEXT,
        von        TEXT NOT NULL,
        abgerufen  TEXT NOT NULL
    );
    """,
    # Version 5: frühere ISIN/WKN eines Wertpapiers (z. B. nach einer Aktienzusammenlegung)
    """
    CREATE TABLE fruehere_kennungen (
        id             INTEGER PRIMARY KEY,
        wertpapier_id  INTEGER NOT NULL REFERENCES wertpapiere(id) ON DELETE CASCADE,
        isin           TEXT,
        wkn            TEXT,
        geaendert      TEXT NOT NULL
    );
    """,
    # Version 6: Buchungsart Split. SQLite kann ein CHECK nicht ändern, deshalb wird die
    # Tabelle neu angelegt und umkopiert (migrate schaltet dafür die Fremdschlüssel ab).
    """
    CREATE TABLE buchungen_neu (
        id             INTEGER PRIMARY KEY,
        wertpapier_id  INTEGER NOT NULL REFERENCES wertpapiere(id) ON DELETE RESTRICT,
        art            TEXT NOT NULL CHECK (art IN ('Kauf', 'Verkauf', 'Dividende', 'Split')),
        datum          TEXT NOT NULL,
        stueck         REAL,
        betrag         REAL NOT NULL CHECK (betrag >= 0),
        gebuehren      REAL NOT NULL DEFAULT 0 CHECK (gebuehren >= 0),
        steuern        REAL NOT NULL DEFAULT 0 CHECK (steuern >= 0),
        quellensteuer  REAL NOT NULL DEFAULT 0 CHECK (quellensteuer >= 0),
        notiz          TEXT,
        erfasst        TEXT NOT NULL,
        split_alt      REAL,
        split_neu      REAL,
        CHECK (art <> 'Split' OR (split_alt > 0 AND split_neu > 0
                                  AND split_alt IS NOT NULL AND split_neu IS NOT NULL))
    );
    INSERT INTO buchungen_neu (id, wertpapier_id, art, datum, stueck, betrag, gebuehren, steuern,
                               quellensteuer, notiz, erfasst)
        SELECT id, wertpapier_id, art, datum, stueck, betrag, gebuehren, steuern,
               quellensteuer, notiz, erfasst FROM buchungen;
    DROP TABLE buchungen;
    ALTER TABLE buchungen_neu RENAME TO buchungen;
    CREATE INDEX idx_buchungen_wertpapier ON buchungen(wertpapier_id, datum);
    """,
]

SCHEMA_VERSION = len(MIGRATIONEN)


def connect(path=DEPOT_FILE):
    """Öffnet die Datenbank, legt sie bei Bedarf an und bringt das Schema auf Stand."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    migrate(conn)
    return conn


def migrate(conn):
    """Führt alle noch fehlenden Schema-Schritte aus. Gibt die neue Version zurück."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise RuntimeError(
            f"Die Datenbank hat Version {version}, dieses Programm kennt nur bis "
            f"{SCHEMA_VERSION}. Bitte das Dashboard aktualisieren.")
    if version == SCHEMA_VERSION:
        return SCHEMA_VERSION
    # Beim Ersetzen einer Tabelle würden aktive Fremdschlüssel Verweise auf sie löschen.
    # Der Schalter wirkt nur außerhalb einer Transaktion.
    fremdschluessel = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        for nummer in range(version, SCHEMA_VERSION):
            # Schritt und neue Versionsnummer in einer Transaktion: ganz oder gar nicht
            conn.executescript("BEGIN;" + MIGRATIONEN[nummer] +
                               f";PRAGMA user_version = {nummer + 1};COMMIT;")
    except sqlite3.Error:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.execute(f"PRAGMA foreign_keys = {fremdschluessel}")
    return SCHEMA_VERSION


def _jetzt():
    return datetime.now().isoformat(timespec="seconds")


def _datum_text(value):
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.isoformat()
    return date.fromisoformat(str(value)).isoformat()


# ---------------------------------------------------------------------------
# Wertpapiere
# ---------------------------------------------------------------------------

def wertpapier_anlegen(conn, ticker, name, typ="Aktie", isin=None, wkn=None):
    """Legt ein Wertpapier an oder gibt die id des vorhandenen zurück.

    Fehlen beim vorhandenen Wertpapier ISIN oder WKN, werden sie ergänzt.
    """
    ticker = str(ticker).strip().upper()
    if not ticker:
        raise BuchungsFehler("Ticker fehlt.")
    isin = str(isin or "").strip().upper() or None
    wkn = str(wkn or "").strip().upper() or None
    row = conn.execute("SELECT id FROM wertpapiere WHERE ticker = ?", (ticker,)).fetchone()
    if row:
        if isin or wkn:
            with conn:
                conn.execute("UPDATE wertpapiere SET isin = COALESCE(isin, ?), wkn = COALESCE(wkn, ?) "
                             "WHERE id = ?", (isin, wkn, row["id"]))
        return row["id"]
    with conn:
        cur = conn.execute(
            "INSERT INTO wertpapiere (ticker, name, typ, isin, wkn, angelegt) VALUES (?, ?, ?, ?, ?, ?)",
            (ticker, " ".join(str(name or ticker).split()), typ, isin, wkn, _jetzt()))
    return cur.lastrowid


def wertpapiere(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM wertpapiere ORDER BY name")]


def fruehere_kennungen(conn, wertpapier_id):
    """Frühere ISIN/WKN eines Wertpapiers, älteste zuerst."""
    return [dict(r) for r in conn.execute(
        "SELECT isin, wkn, geaendert FROM fruehere_kennungen WHERE wertpapier_id = ? ORDER BY id",
        (wertpapier_id,))]


def wertpapier_finden(conn, isin=None, wkn=None):
    """id des Wertpapiers mit dieser ISIN, sonst WKN (oder None).

    Aktuelle Kennungen gehen vor früheren.
    """
    for tabelle, spalte in (("wertpapiere", "id"), ("fruehere_kennungen", "wertpapier_id")):
        for feld, wert in (("isin", isin), ("wkn", wkn)):
            wert = str(wert or "").strip().upper()
            if not wert:
                continue
            row = conn.execute(f"SELECT {spalte} FROM {tabelle} WHERE UPPER({feld}) = ? "
                               "ORDER BY id DESC", (wert,)).fetchone()
            if row:
                return row[0]
    return None


def kennung_aendern(conn, wertpapier_id, isin, wkn=None):
    """Gibt einem Wertpapier eine neue ISIN und WKN, z. B. nach einer Kapitalmaßnahme.

    Die bisherigen Kennungen bleiben als frühere erhalten, damit auch ältere
    Abrechnungen das Wertpapier finden. Buchungen bleiben unverändert.
    """
    isin = str(isin or "").strip().upper()
    wkn = str(wkn or "").strip().upper() or None
    if not isin:
        raise BuchungsFehler("ISIN fehlt.")
    alt = conn.execute("SELECT isin, wkn FROM wertpapiere WHERE id = ?", (wertpapier_id,)).fetchone()
    if alt is None:
        raise BuchungsFehler(f"Wertpapier {wertpapier_id} gibt es nicht.")
    if (alt["isin"], alt["wkn"]) == (isin, wkn):
        return
    anderes = conn.execute("SELECT name FROM wertpapiere WHERE (isin = ? OR wkn = ?) AND id <> ?",
                           (isin, wkn, wertpapier_id)).fetchone()
    if anderes:
        raise BuchungsFehler(f"Die ISIN {isin} oder WKN {wkn} hat schon „{anderes['name']}“.")
    with conn:
        if alt["isin"] or alt["wkn"]:
            conn.execute("INSERT INTO fruehere_kennungen (wertpapier_id, isin, wkn, geaendert) "
                         "VALUES (?, ?, ?, ?)", (wertpapier_id, alt["isin"], alt["wkn"], _jetzt()))
        conn.execute("UPDATE wertpapiere SET isin = ?, wkn = ? WHERE id = ?",
                     (isin, wkn, wertpapier_id))


def ticker_aendern(conn, wertpapier_id, neuer_ticker):
    """Ändert den Ticker eines Wertpapiers. Gibt den alten Ticker zurück.

    Buchungen hängen an der id des Wertpapiers und bleiben erhalten.
    """
    neuer_ticker = str(neuer_ticker or "").strip().upper()
    if not neuer_ticker:
        raise BuchungsFehler("Ticker fehlt.")
    row = conn.execute("SELECT ticker FROM wertpapiere WHERE id = ?", (wertpapier_id,)).fetchone()
    if row is None:
        raise BuchungsFehler(f"Wertpapier {wertpapier_id} gibt es nicht.")
    if row["ticker"] == neuer_ticker:
        return row["ticker"]
    anderes = conn.execute("SELECT name FROM wertpapiere WHERE ticker = ? AND id <> ?",
                           (neuer_ticker, wertpapier_id)).fetchone()
    if anderes:
        raise BuchungsFehler(f"Den Ticker {neuer_ticker} hat schon „{anderes['name']}“.")
    with conn:
        conn.execute("UPDATE wertpapiere SET ticker = ? WHERE id = ?", (neuer_ticker, wertpapier_id))
    return row["ticker"]


def wertpapier_loeschen(conn, wertpapier_id):
    """Löscht ein Wertpapier. Nur möglich, wenn es keine Buchungen mehr hat."""
    anzahl = conn.execute("SELECT COUNT(*) FROM buchungen WHERE wertpapier_id = ?",
                          (wertpapier_id,)).fetchone()[0]
    if anzahl:
        raise BuchungsFehler(f"Das Wertpapier hat noch {anzahl} Buchung(en) und kann nicht "
                             "gelöscht werden.")
    plaene = conn.execute("SELECT COUNT(*) FROM sparplaene WHERE wertpapier_id = ?",
                          (wertpapier_id,)).fetchone()[0]
    if plaene:
        raise BuchungsFehler(f"Das Wertpapier hat noch {plaene} Sparplan/Sparpläne und kann "
                             "nicht gelöscht werden.")
    with conn:
        conn.execute("DELETE FROM wertpapiere WHERE id = ?", (wertpapier_id,))


# ---------------------------------------------------------------------------
# Buchungen
# ---------------------------------------------------------------------------

def _pruefe_felder(b):
    if b["art"] not in ARTEN:
        raise BuchungsFehler(f"Unbekannte Buchungsart: {b['art']}")
    for feld in ("betrag", "gebuehren", "steuern", "quellensteuer"):
        if (b.get(feld) or 0) < 0:
            raise BuchungsFehler(f"{feld.capitalize()} darf nicht negativ sein.")
    if b["art"] in (KAUF, VERKAUF):
        if not b.get("stueck") or b["stueck"] <= 0:
            raise BuchungsFehler("Bei Kauf und Verkauf muss die Stückzahl größer 0 sein.")
        if b["betrag"] <= 0:
            raise BuchungsFehler("Bei Kauf und Verkauf muss der Kurswert größer 0 sein.")
    if b["art"] == DIVIDENDE:
        if b["betrag"] <= 0:
            raise BuchungsFehler("Bei einer Dividende muss der Bruttobetrag größer 0 sein.")
        abzug = (b.get("gebuehren") or 0) + (b.get("steuern") or 0) + (b.get("quellensteuer") or 0)
        if abzug > b["betrag"] + EPS:
            raise BuchungsFehler("Steuern und Gebühren sind höher als die Bruttodividende.")
    if b["art"] == SPLIT:
        alt, neu = b.get("split_alt") or 0, b.get("split_neu") or 0
        if alt <= 0 or neu <= 0:
            raise BuchungsFehler("Beim Verhältnis müssen alte und neue Stück größer 0 sein.")
        if abs(alt - neu) < EPS:
            raise BuchungsFehler("Alte und neue Stück sind gleich, damit ändert sich nichts.")
    if date.fromisoformat(b["datum"]) > date.today():
        raise BuchungsFehler("Das Datum liegt in der Zukunft.")


def _datum_de(iso):
    return date.fromisoformat(iso).strftime("%d.%m.%Y")


def _sortierschluessel(b):
    return (b["datum"], _ART_REIHENFOLGE[b["art"]], b.get("id") or 0)


def _nach_split(stueck, b):
    """Bestand nach einem Split, gerundet wie bei der Bank."""
    return round(stueck * b["split_neu"] / b["split_alt"], SPLIT_STELLEN)


def bestand_vor_split(alle_buchungen, wertpapier_id, datum):
    """Bestand eines Wertpapiers am Ende des Vortags von datum."""
    datum = _datum_text(datum)
    vorher = [b for b in alle_buchungen if b["wertpapier_id"] == wertpapier_id and b["datum"] < datum]
    return positionen_berechnen(vorher).get(wertpapier_id, {}).get("stueck", 0.0)


def split_faktor_nach(alle_buchungen, wertpapier_id, datum):
    """Faktor aller Splits nach datum: aus 1 Stück von damals wurden heute so viele.

    Yahoo rechnet alte Kurse auf heutige Stücke um. Kurs von damals = Yahoo-Kurs × Faktor.
    """
    datum = _datum_text(datum)
    faktor = 1.0
    for b in alle_buchungen:
        if b["art"] == SPLIT and b["wertpapier_id"] == wertpapier_id and b["datum"] > datum:
            faktor *= b["split_neu"] / b["split_alt"]
    return faktor


def _pruefe_bestand(buchungen_eines_wertpapiers):
    """Stellt sicher, dass der Bestand zu keinem Zeitpunkt negativ wird."""
    bestand = 0.0
    for b in sorted(buchungen_eines_wertpapiers, key=_sortierschluessel):
        if b["art"] == SPLIT:
            bestand = _nach_split(bestand, b)
        elif b["art"] == KAUF:
            bestand += b["stueck"]
        elif b["art"] == VERKAUF:
            if b["stueck"] > bestand + EPS:
                raise BuchungsFehler(
                    f"Verkauf am {_datum_de(b['datum'])} über {b['stueck']:g} Stück, "
                    f"zu diesem Zeitpunkt sind nur {bestand:g} Stück im Bestand.")
            bestand -= b["stueck"]


def _buchung_aus_eingabe(wertpapier_id, art, datum, betrag, stueck=None, gebuehren=0.0,
                         steuern=0.0, quellensteuer=0.0, notiz=None, split_alt=None, split_neu=None):
    if art == SPLIT:  # ein Split bewegt kein Geld
        stueck, betrag, gebuehren, steuern = None, 0.0, 0.0, 0.0
    return {
        "wertpapier_id": int(wertpapier_id),
        "art": art,
        "datum": _datum_text(datum),
        "stueck": float(stueck) if stueck not in (None, "") else None,
        "betrag": float(betrag),
        "gebuehren": float(gebuehren or 0),
        "steuern": float(steuern or 0),
        "quellensteuer": float(quellensteuer or 0) if art == DIVIDENDE else 0.0,
        "notiz": (str(notiz).strip() or None) if notiz is not None else None,
        "split_alt": float(split_alt or 0) if art == SPLIT else None,
        "split_neu": float(split_neu or 0) if art == SPLIT else None,
    }


def buchung_anlegen(conn, wertpapier_id, art, datum, betrag=0.0, stueck=None, gebuehren=0.0,
                    steuern=0.0, quellensteuer=0.0, notiz=None, split_alt=None, split_neu=None):
    """Legt eine Buchung an und gibt ihre id zurück.

    betrag: Kauf/Verkauf = Kurswert (Stück x Kurs) in EUR ohne Gebühren und
    Steuern; Dividende = Bruttobetrag in EUR.
    stueck: bei Dividende optional (Stückzahl am Ex-Tag, nur zur Info).
    split_alt, split_neu: nur beim Split, aus split_alt Stück werden split_neu.
    """
    neu = _buchung_aus_eingabe(wertpapier_id, art, datum, betrag, stueck, gebuehren,
                               steuern, quellensteuer, notiz, split_alt, split_neu)
    _pruefe_felder(neu)
    bisher = buchungen(conn, wertpapier_id)
    if art == SPLIT:
        if bestand_vor_split(bisher, neu["wertpapier_id"], neu["datum"]) <= EPS:
            raise BuchungsFehler(f"Vor dem {_datum_de(neu['datum'])} gab es keinen Bestand.")
        if any(b["art"] == SPLIT and b["datum"] == neu["datum"] for b in bisher):
            raise BuchungsFehler(f"Am {_datum_de(neu['datum'])} ist schon ein Split erfasst.")
    _pruefe_bestand(bisher + [neu])
    with conn:
        cur = conn.execute(
            "INSERT INTO buchungen (wertpapier_id, art, datum, stueck, betrag, gebuehren, steuern, "
            "quellensteuer, notiz, erfasst, split_alt, split_neu) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (neu["wertpapier_id"], neu["art"], neu["datum"], neu["stueck"], neu["betrag"],
             neu["gebuehren"], neu["steuern"], neu["quellensteuer"], neu["notiz"], _jetzt(),
             neu["split_alt"], neu["split_neu"]))
    return cur.lastrowid


def buchung_aendern(conn, buchung_id, **felder):
    """Ändert eine Buchung. Nicht übergebene Felder bleiben unverändert."""
    alt = conn.execute("SELECT * FROM buchungen WHERE id = ?", (buchung_id,)).fetchone()
    if alt is None:
        raise BuchungsFehler(f"Buchung {buchung_id} gibt es nicht.")
    werte = {k: alt[k] for k in ("wertpapier_id", "art", "datum", "betrag", "stueck",
                                 "gebuehren", "steuern", "quellensteuer", "notiz",
                                 "split_alt", "split_neu")}
    werte.update(felder)
    neu = _buchung_aus_eingabe(**werte)
    neu["id"] = buchung_id
    _pruefe_felder(neu)
    # Bestand prüfen: für das neue und, falls gewechselt, auch das alte Wertpapier
    for wp in {neu["wertpapier_id"], alt["wertpapier_id"]}:
        andere = [b for b in buchungen(conn, wp) if b["id"] != buchung_id]
        _pruefe_bestand(andere + ([neu] if neu["wertpapier_id"] == wp else []))
    with conn:
        conn.execute(
            "UPDATE buchungen SET wertpapier_id = ?, art = ?, datum = ?, stueck = ?, betrag = ?, "
            "gebuehren = ?, steuern = ?, quellensteuer = ?, notiz = ?, split_alt = ?, split_neu = ? "
            "WHERE id = ?",
            (neu["wertpapier_id"], neu["art"], neu["datum"], neu["stueck"], neu["betrag"],
             neu["gebuehren"], neu["steuern"], neu["quellensteuer"], neu["notiz"],
             neu["split_alt"], neu["split_neu"], buchung_id))


def buchung_loeschen(conn, buchung_id):
    """Löscht eine Buchung, sofern der Bestand danach nicht negativ wird."""
    alt = conn.execute("SELECT * FROM buchungen WHERE id = ?", (buchung_id,)).fetchone()
    if alt is None:
        return
    rest = [b for b in buchungen(conn, alt["wertpapier_id"]) if b["id"] != buchung_id]
    _pruefe_bestand(rest)
    with conn:
        conn.execute("DELETE FROM buchungen WHERE id = ?", (buchung_id,))


def buchungen(conn, wertpapier_id=None):
    """Alle Buchungen (optional eines Wertpapiers), chronologisch sortiert."""
    sql = ("SELECT b.*, w.ticker, w.name FROM buchungen b "
           "JOIN wertpapiere w ON w.id = b.wertpapier_id")
    params = ()
    if wertpapier_id is not None:
        sql += " WHERE b.wertpapier_id = ?"
        params = (wertpapier_id,)
    rows = [dict(r) for r in conn.execute(sql, params)]
    return sorted(rows, key=_sortierschluessel)


# ---------------------------------------------------------------------------
# Berechnungen
# ---------------------------------------------------------------------------

def kosten_kauf(b):
    """Einstand eines Kaufs: Kurswert plus Gebühren und Steuern (Anschaffungsnebenkosten)."""
    return b["betrag"] + b["gebuehren"] + b["steuern"]


def netto_dividende(b):
    return b["betrag"] - b["gebuehren"] - b["steuern"] - b["quellensteuer"]


def positionen_berechnen(alle_buchungen):
    """Berechnet je Wertpapier Bestand, Einstand und Gewinne nach FIFO.

    Rückgabe: dict wertpapier_id -> {
        stueck, einstand, realisiert, verkaufserloes, dividenden_brutto,
        dividenden_netto, gebuehren, steuern, quellensteuer, erster_kauf }
    realisiert = Verkaufserlös (Kurswert - Gebühren) minus FIFO-Einstand der
    verkauften Stücke, vor Steuern. Steuern werden getrennt summiert.
    """
    ergebnis = {}
    lots = {}
    for b in sorted(alle_buchungen, key=_sortierschluessel):
        wp = b["wertpapier_id"]
        p = ergebnis.setdefault(wp, {
            "stueck": 0.0, "einstand": 0.0, "realisiert": 0.0, "verkaufserloes": 0.0,
            "dividenden_brutto": 0.0, "dividenden_netto": 0.0, "gebuehren": 0.0,
            "steuern": 0.0, "quellensteuer": 0.0, "erster_kauf": None,
        })
        offene = lots.setdefault(wp, [])
        p["gebuehren"] += b["gebuehren"]
        p["steuern"] += b["steuern"]
        p["quellensteuer"] += b["quellensteuer"]

        if b["art"] == SPLIT:
            # Nur die Stücke ändern sich; Einstand und Kaufdatum jedes Kaufs bleiben
            vorher = sum(lot[0] for lot in offene)
            faktor = _nach_split(vorher, b) / vorher if vorher > EPS else 0.0
            for lot in offene:
                lot[0] *= faktor
        elif b["art"] == KAUF:
            offene.append([b["stueck"], kosten_kauf(b)])
            p["erster_kauf"] = p["erster_kauf"] or b["datum"]
        elif b["art"] == VERKAUF:
            zu_verkaufen = b["stueck"]
            kosten = 0.0
            while zu_verkaufen > EPS and offene:
                lot = offene[0]
                anteil = min(lot[0], zu_verkaufen)
                lot_kosten = lot[1] * anteil / lot[0]
                kosten += lot_kosten
                lot[0] -= anteil
                lot[1] -= lot_kosten
                zu_verkaufen -= anteil
                if lot[0] <= EPS:
                    offene.pop(0)
            if zu_verkaufen > EPS:
                raise BuchungsFehler(f"Verkauf am {_datum_de(b['datum'])} übersteigt den Bestand.")
            erloes = b["betrag"] - b["gebuehren"]
            p["verkaufserloes"] += erloes
            p["realisiert"] += erloes - kosten
        else:
            p["dividenden_brutto"] += b["betrag"]
            p["dividenden_netto"] += netto_dividende(b)

        p["stueck"] = sum(lot[0] for lot in offene)
        p["einstand"] = sum(lot[1] for lot in offene)
        if p["stueck"] <= EPS:
            p["stueck"] = 0.0
            p["einstand"] = 0.0
    return ergebnis


# Spalten der Auswertung "Dividenden & Kosten"
ERTRAG_FELDER = ("dividenden_brutto", "steuern_dividenden", "gebuehren_dividenden",
                 "dividenden_netto", "gebuehren_handel", "steuern_handel")


def ertraege_und_kosten(alle_buchungen, gruppe="jahr", jahr=None):
    """Summiert Dividenden, Steuern und Gebühren nach Jahr, Monat oder Wertpapier.

    gruppe: "jahr" (Schlüssel 2024), "monat" (Schlüssel 1..12) oder
            "wertpapier" (Schlüssel wertpapier_id).
    jahr:   nur Buchungen dieses Jahres (None = alle).

    Rückgabe: dict Schlüssel -> {ERTRAG_FELDER: Summe in EUR}
      steuern_dividenden = Steuern + Quellensteuer der Dividenden
      gebuehren_handel   = Gebühren bei Kauf und Verkauf
      steuern_handel     = Steuern bei Kauf und Verkauf (meist Abgeltungsteuer
                           auf Verkaufsgewinne)
    Gruppen ohne jede Buchung fehlen; Gruppen nur mit Käufen erscheinen mit 0.
    """
    ergebnis = {}
    for b in alle_buchungen:
        datum = date.fromisoformat(b["datum"])
        if jahr is not None and datum.year != int(jahr):
            continue
        schluessel = {"jahr": datum.year, "monat": datum.month,
                      "wertpapier": b["wertpapier_id"]}[gruppe]
        z = ergebnis.setdefault(schluessel, dict.fromkeys(ERTRAG_FELDER, 0.0))
        if b["art"] == DIVIDENDE:
            z["dividenden_brutto"] += b["betrag"]
            z["steuern_dividenden"] += b["steuern"] + b["quellensteuer"]
            z["gebuehren_dividenden"] += b["gebuehren"]
            z["dividenden_netto"] += netto_dividende(b)
        else:
            z["gebuehren_handel"] += b["gebuehren"]
            z["steuern_handel"] += b["steuern"] + b["quellensteuer"]
    return ergebnis


def dividende_aufteilen(brutto, netto=None, steuern=None, gebuehren=0.0, quellensteuer=0.0):
    """Ergänzt bei einer Dividende Netto oder Steuern aus den übrigen Werten.

    Mit netto: Steuern = Brutto - Netto - Gebühren - Quellensteuer.
    Sonst:     Netto   = Brutto - Steuern - Gebühren - Quellensteuer.
    Rückgabe: (netto, steuern), auf Cent gerundet. Ist die Differenz negativ
    (Netto höher als möglich), sind die Steuern 0 und das Netto unverändert.
    """
    brutto, gebuehren, quellensteuer = float(brutto or 0), float(gebuehren or 0), float(quellensteuer or 0)
    if netto is not None:
        return round(float(netto), 2), round(max(0.0, brutto - float(netto) - gebuehren - quellensteuer), 2)
    steuern = float(steuern or 0)
    return round(max(0.0, brutto - steuern - gebuehren - quellensteuer), 2), round(steuern, 2)


# ---------------------------------------------------------------------------
# Sparpläne
# ---------------------------------------------------------------------------
#
# Ein Sparplan erzeugt zu festen Terminen (Tag im Monat, alle n Monate) fällige
# Ausführungen. Gebucht wird erst nach Bestätigung, weil die Stückzahl erst mit
# der Abrechnung feststeht. Jede bestätigte oder übersprungene Ausführung steht
# in sparplan_ausfuehrungen; damit wird kein Termin doppelt vorgeschlagen.

INTERVALLE = {1: "monatlich", 2: "alle 2 Monate", 3: "vierteljährlich", 6: "halbjährlich",
              12: "jährlich"}
SPARPLAN_NOTIZ = "Sparplan"
GEBUCHT = "gebucht"
UEBERSPRUNGEN = "uebersprungen"


def _termin(jahr, monat, tag):
    """Datum tag.monat.jahr; gibt es den Tag nicht (z. B. 31.4.), der Monatsletzte."""
    for t in range(min(int(tag), 31), 27, -1):
        try:
            return date(jahr, monat, t)
        except ValueError:
            continue
    return date(jahr, monat, min(int(tag), 28))


def _plus_monate(jahr, monat, n):
    index = jahr * 12 + (monat - 1) + n
    return index // 12, index % 12 + 1


def sparplan_termine(plan, bis=None):
    """Alle Ausführungstermine eines Sparplans von start bis bis (inkl.) bzw. ende.

    Der erste Termin ist der erste Ausführungstag am oder nach dem Start, danach
    alle `intervall` Monate.
    """
    bis = date.fromisoformat(_datum_text(bis)) if bis is not None else date.today()
    start = date.fromisoformat(plan["start"])
    if plan.get("ende"):
        bis = min(bis, date.fromisoformat(plan["ende"]))
    jahr, monat = start.year, start.month
    if _termin(jahr, monat, plan["tag"]) < start:
        jahr, monat = _plus_monate(jahr, monat, 1)
    termine = []
    while True:
        termin = _termin(jahr, monat, plan["tag"])
        if termin > bis:
            return termine
        termine.append(termin)
        jahr, monat = _plus_monate(jahr, monat, int(plan["intervall"]))


def naechster_termin(plan, ab=None):
    """Nächster Termin nach dem Tag ab (Standard: heute), None wenn keiner mehr kommt."""
    ab = date.fromisoformat(_datum_text(ab)) if ab is not None else date.today()
    if not plan["aktiv"]:
        return None
    termine = sparplan_termine(plan, ab + timedelta(days=400))
    spaeter = [t for t in termine if t > ab]
    return spaeter[0] if spaeter else None


def _pruefe_sparplan(p):
    if p["betrag"] <= 0:
        raise BuchungsFehler("Der Sparbetrag muss größer 0 sein.")
    if p["gebuehren"] < 0:
        raise BuchungsFehler("Gebühren dürfen nicht negativ sein.")
    if not 1 <= p["tag"] <= 31:
        raise BuchungsFehler("Der Ausführungstag muss zwischen 1 und 31 liegen.")
    if p["intervall"] not in INTERVALLE:
        raise BuchungsFehler(f"Unbekanntes Intervall: {p['intervall']}")
    if p["ende"] and p["ende"] < p["start"]:
        raise BuchungsFehler("Das Ende liegt vor dem Start.")


def _sparplan_aus_eingabe(wertpapier_id, betrag, tag, start, gebuehren=0.0, intervall=1, ende=None):
    return {
        "wertpapier_id": int(wertpapier_id),
        "betrag": float(betrag),
        "gebuehren": float(gebuehren or 0),
        "tag": int(tag),
        "intervall": int(intervall),
        "start": _datum_text(start),
        "ende": _datum_text(ende) if ende else None,
    }


def sparplan_anlegen(conn, wertpapier_id, betrag, tag, start, gebuehren=0.0, intervall=1, ende=None):
    """Legt einen Sparplan an und gibt seine id zurück.

    betrag: Sparrate in EUR (Kurswert je Ausführung), gebuehren: je Ausführung.
    tag: Ausführungstag im Monat (1-31, in kurzen Monaten der Monatsletzte).
    """
    p = _sparplan_aus_eingabe(wertpapier_id, betrag, tag, start, gebuehren, intervall, ende)
    _pruefe_sparplan(p)
    with conn:
        cur = conn.execute(
            "INSERT INTO sparplaene (wertpapier_id, betrag, gebuehren, tag, intervall, start, ende, "
            "aktiv, angelegt) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)",
            (p["wertpapier_id"], p["betrag"], p["gebuehren"], p["tag"], p["intervall"], p["start"],
             p["ende"], _jetzt()))
    return cur.lastrowid


def sparplan_aendern(conn, sparplan_id, **felder):
    """Ändert einen Sparplan. Nicht übergebene Felder bleiben unverändert."""
    alt = conn.execute("SELECT * FROM sparplaene WHERE id = ?", (sparplan_id,)).fetchone()
    if alt is None:
        raise BuchungsFehler(f"Sparplan {sparplan_id} gibt es nicht.")
    werte = {k: alt[k] for k in ("wertpapier_id", "betrag", "tag", "start", "gebuehren",
                                 "intervall", "ende")}
    werte.update(felder)
    p = _sparplan_aus_eingabe(**werte)
    _pruefe_sparplan(p)
    with conn:
        conn.execute(
            "UPDATE sparplaene SET wertpapier_id = ?, betrag = ?, gebuehren = ?, tag = ?, "
            "intervall = ?, start = ?, ende = ? WHERE id = ?",
            (p["wertpapier_id"], p["betrag"], p["gebuehren"], p["tag"], p["intervall"],
             p["start"], p["ende"], sparplan_id))


def sparplan_aktiv_setzen(conn, sparplan_id, aktiv, heute=None):
    """Pausiert einen Sparplan oder setzt ihn fort.

    Beim Fortsetzen werden Termine aus der Pause nicht nachgeholt: Der Start
    rückt auf heute, sofern er davor liegt.
    """
    heute = _datum_text(heute or date.today())
    with conn:
        if aktiv:
            conn.execute("UPDATE sparplaene SET aktiv = 1, start = MAX(start, ?) WHERE id = ?",
                         (heute, sparplan_id))
        else:
            conn.execute("UPDATE sparplaene SET aktiv = 0 WHERE id = ?", (sparplan_id,))


def sparplan_loeschen(conn, sparplan_id):
    """Löscht einen Sparplan. Schon gebuchte Käufe bleiben erhalten."""
    with conn:
        conn.execute("DELETE FROM sparplaene WHERE id = ?", (sparplan_id,))


def sparplaene(conn):
    """Alle Sparpläne mit Ticker, Name und Anzahl gebuchter Ausführungen."""
    rows = conn.execute(
        "SELECT s.*, w.ticker, w.name, w.isin, w.wkn, "
        "  (SELECT COUNT(*) FROM sparplan_ausfuehrungen a "
        "   WHERE a.sparplan_id = s.id AND a.status = 'gebucht') AS gebucht "
        "FROM sparplaene s JOIN wertpapiere w ON w.id = s.wertpapier_id "
        "ORDER BY w.name, s.id")
    return [dict(r) for r in rows]


def faellige_ausfuehrungen(conn, bis=None):
    """Termine aktiver Sparpläne bis heute, die weder gebucht noch übersprungen sind.

    Rückgabe: Liste von dicts (sparplan_id, soll_datum, wertpapier_id, ticker,
    name, betrag, gebuehren), nach Datum sortiert.
    """
    erledigt = {(r["sparplan_id"], r["soll_datum"])
                for r in conn.execute("SELECT sparplan_id, soll_datum FROM sparplan_ausfuehrungen")}
    faellig = []
    for p in sparplaene(conn):
        if not p["aktiv"]:
            continue
        for termin in sparplan_termine(p, bis):
            if (p["id"], termin.isoformat()) in erledigt:
                continue
            faellig.append({"sparplan_id": p["id"], "soll_datum": termin.isoformat(),
                            "wertpapier_id": p["wertpapier_id"], "ticker": p["ticker"],
                            "name": p["name"], "betrag": p["betrag"], "gebuehren": p["gebuehren"]})
    return sorted(faellig, key=lambda f: (f["soll_datum"], f["name"]))


def _pruefe_offen(conn, sparplan_id, soll_datum):
    if conn.execute("SELECT 1 FROM sparplaene WHERE id = ?", (sparplan_id,)).fetchone() is None:
        raise BuchungsFehler(f"Sparplan {sparplan_id} gibt es nicht.")
    if conn.execute("SELECT 1 FROM sparplan_ausfuehrungen WHERE sparplan_id = ? AND soll_datum = ?",
                    (sparplan_id, soll_datum)).fetchone():
        raise BuchungsFehler(f"Die Ausführung vom {_datum_de(soll_datum)} ist schon erledigt.")


def sparplan_ausfuehren(conn, sparplan_id, soll_datum, datum, stueck, betrag, gebuehren=0.0,
                        steuern=0.0, notiz=SPARPLAN_NOTIZ):
    """Bucht eine fällige Ausführung als Kauf. Gibt die id der Buchung zurück."""
    soll_datum = _datum_text(soll_datum)
    _pruefe_offen(conn, sparplan_id, soll_datum)
    wp = conn.execute("SELECT wertpapier_id FROM sparplaene WHERE id = ?",
                      (sparplan_id,)).fetchone()["wertpapier_id"]
    neu = _buchung_aus_eingabe(wp, KAUF, datum, betrag, stueck, gebuehren, steuern,
                               notiz=notiz)
    _pruefe_felder(neu)
    with conn:  # Buchung und Ausführung zusammen oder gar nicht
        cur = conn.execute(
            "INSERT INTO buchungen (wertpapier_id, art, datum, stueck, betrag, gebuehren, "
            "steuern, quellensteuer, notiz, erfasst) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (neu["wertpapier_id"], neu["art"], neu["datum"], neu["stueck"], neu["betrag"],
             neu["gebuehren"], neu["steuern"], neu["quellensteuer"], neu["notiz"], _jetzt()))
        conn.execute("INSERT INTO sparplan_ausfuehrungen (sparplan_id, soll_datum, status, "
                     "buchung_id, erfasst) VALUES (?, ?, ?, ?, ?)",
                     (sparplan_id, soll_datum, GEBUCHT, cur.lastrowid, _jetzt()))
    return cur.lastrowid


def sparplan_ueberspringen(conn, sparplan_id, soll_datum):
    """Markiert eine fällige Ausführung als übersprungen (z. B. schon importiert)."""
    soll_datum = _datum_text(soll_datum)
    _pruefe_offen(conn, sparplan_id, soll_datum)
    with conn:
        conn.execute("INSERT INTO sparplan_ausfuehrungen (sparplan_id, soll_datum, status, "
                     "erfasst) VALUES (?, ?, ?, ?)",
                     (sparplan_id, soll_datum, UEBERSPRUNGEN, _jetzt()))
