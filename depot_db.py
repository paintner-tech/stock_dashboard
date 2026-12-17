"""Datenhaltung und Berechnungen für die Ansicht "Mein Depot" (SQLite).

Gespeichert werden nur Wertpapiere und Buchungen (Kauf, Verkauf, Dividende).
Bestände, Einstand und Gewinne werden immer aus den Buchungen berechnet.
Alle Beträge sind in EUR, so wie sie auf der Abrechnung des Brokers stehen.

Wertpapiere bleiben erhalten, auch wenn alle Stücke verkauft sind. Damit
bleiben auch ihre Dividenden und Verkaufsgewinne erhalten.

Dieses Modul kommt ohne Streamlit aus und lässt sich einzeln testen
(siehe tests/test_depot_db.py).
"""

import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

DEPOT_FILE = Path(__file__).parent / "config" / "depot.db"

KAUF = "Kauf"
VERKAUF = "Verkauf"
DIVIDENDE = "Dividende"
ARTEN = (KAUF, VERKAUF, DIVIDENDE)

# Reihenfolge innerhalb eines Tages: erst kaufen, dann verkaufen. So ist ein
# Kauf und Verkauf am selben Tag möglich, egal in welcher Reihenfolge erfasst.
_ART_REIHENFOLGE = {KAUF: 0, DIVIDENDE: 1, VERKAUF: 2}

EPS = 1e-9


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
    for nummer in range(version, SCHEMA_VERSION):
        # Schritt und neue Versionsnummer in einer Transaktion: ganz oder gar nicht
        conn.executescript("BEGIN;" + MIGRATIONEN[nummer] +
                           f";PRAGMA user_version = {nummer + 1};COMMIT;")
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
    if date.fromisoformat(b["datum"]) > date.today():
        raise BuchungsFehler("Das Datum liegt in der Zukunft.")


def _datum_de(iso):
    return date.fromisoformat(iso).strftime("%d.%m.%Y")


def _sortierschluessel(b):
    return (b["datum"], _ART_REIHENFOLGE[b["art"]], b.get("id") or 0)


def _pruefe_bestand(buchungen_eines_wertpapiers):
    """Stellt sicher, dass der Bestand zu keinem Zeitpunkt negativ wird."""
    bestand = 0.0
    for b in sorted(buchungen_eines_wertpapiers, key=_sortierschluessel):
        if b["art"] == KAUF:
            bestand += b["stueck"]
        elif b["art"] == VERKAUF:
            if b["stueck"] > bestand + EPS:
                raise BuchungsFehler(
                    f"Verkauf am {_datum_de(b['datum'])} über {b['stueck']:g} Stück, "
                    f"zu diesem Zeitpunkt sind nur {bestand:g} Stück im Bestand.")
            bestand -= b["stueck"]


def _buchung_aus_eingabe(wertpapier_id, art, datum, betrag, stueck=None, gebuehren=0.0,
                         steuern=0.0, quellensteuer=0.0, notiz=None):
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
    }


def buchung_anlegen(conn, wertpapier_id, art, datum, betrag, stueck=None, gebuehren=0.0,
                    steuern=0.0, quellensteuer=0.0, notiz=None):
    """Legt eine Buchung an und gibt ihre id zurück.

    betrag: Kauf/Verkauf = Kurswert (Stück x Kurs) in EUR ohne Gebühren und
    Steuern; Dividende = Bruttobetrag in EUR.
    stueck: bei Dividende optional (Stückzahl am Ex-Tag, nur zur Info).
    """
    neu = _buchung_aus_eingabe(wertpapier_id, art, datum, betrag, stueck, gebuehren,
                               steuern, quellensteuer, notiz)
    _pruefe_felder(neu)
    _pruefe_bestand(buchungen(conn, wertpapier_id) + [neu])
    with conn:
        cur = conn.execute(
            "INSERT INTO buchungen (wertpapier_id, art, datum, stueck, betrag, gebuehren, "
            "steuern, quellensteuer, notiz, erfasst) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (neu["wertpapier_id"], neu["art"], neu["datum"], neu["stueck"], neu["betrag"],
             neu["gebuehren"], neu["steuern"], neu["quellensteuer"], neu["notiz"], _jetzt()))
    return cur.lastrowid


def buchung_aendern(conn, buchung_id, **felder):
    """Ändert eine Buchung. Nicht übergebene Felder bleiben unverändert."""
    alt = conn.execute("SELECT * FROM buchungen WHERE id = ?", (buchung_id,)).fetchone()
    if alt is None:
        raise BuchungsFehler(f"Buchung {buchung_id} gibt es nicht.")
    werte = {k: alt[k] for k in ("wertpapier_id", "art", "datum", "betrag", "stueck",
                                 "gebuehren", "steuern", "quellensteuer", "notiz")}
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
            "gebuehren = ?, steuern = ?, quellensteuer = ?, notiz = ? WHERE id = ?",
            (neu["wertpapier_id"], neu["art"], neu["datum"], neu["stueck"], neu["betrag"],
             neu["gebuehren"], neu["steuern"], neu["quellensteuer"], neu["notiz"], buchung_id))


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

        if b["art"] == KAUF:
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
