"""Datenbank-Explorer: liest config/depot.db, ändert nie etwas.

Nur-Lesen ist dreifach abgesichert:
1. Die Datei wird schreibgeschützt geöffnet (URI mode=ro).
2. PRAGMA query_only = ON.
3. Ein SQLite-Autorisierer erlaubt nur Lesen (SELECT, Lesen von Spalten,
   Funktionen, WITH RECURSIVE und PRAGMAs ohne Wert). ATTACH, Schreiben und
   das Setzen von PRAGMAs werden abgelehnt.

Die Oberfläche steht in db_explorer_ansicht.py.
"""

import sqlite3
import time
from pathlib import Path

import pandas as pd

from depot_db import DEPOT_FILE


class ExplorerFehler(ValueError):
    """Fehler mit Text für den Benutzer."""


# Kurze Erklärung je Tabelle für die Übersicht
BESCHREIBUNG = {
    "wertpapiere": "Aktien und ETFs mit Ticker, Name, ISIN und WKN",
    "buchungen": "Käufe, Verkäufe, Dividenden und Splits mit Beträgen in Euro",
    "sparplaene": "Sparpläne mit Rate, Ausführungstag und Intervall",
    "sparplan_ausfuehrungen": "Gebuchte oder übersprungene Termine der Sparpläne",
    "fruehere_kennungen": "Frühere ISIN und WKN nach einem Wechsel",
    "einstellungen": "Einstellungen, die vom Standard abweichen",
    "kurse": "Gespeicherte Tagesschlusskurse je Ticker",
    "kurs_abrufe": "Wann die Kurse je Ticker zuletzt geholt wurden",
}

BEISPIELE = {
    "Buchungen mit Wertpapier (neueste zuerst)": """\
SELECT b.id, b.datum, b.art, w.name, w.ticker, b.stueck, b.betrag,
       b.gebuehren, b.steuern, b.quellensteuer, b.notiz
  FROM buchungen b
  JOIN wertpapiere w ON w.id = b.wertpapier_id
 ORDER BY b.datum DESC, b.id DESC""",
    "Dividenden netto pro Jahr": """\
SELECT substr(datum, 1, 4) AS jahr,
       round(sum(betrag), 2) AS brutto,
       round(sum(quellensteuer), 2) AS quellensteuer,
       round(sum(steuern), 2) AS steuern,
       round(sum(betrag - gebuehren - steuern - quellensteuer), 2) AS netto
  FROM buchungen
 WHERE art = 'Dividende'
 GROUP BY jahr
 ORDER BY jahr""",
    "Bestand je Wertpapier (Stück)": """\
-- Buchungen der Reihe nach durchrechnen, weil ein Split den Bestand bis dahin umrechnet
WITH RECURSIVE b AS (
  SELECT *, row_number() OVER (PARTITION BY wertpapier_id ORDER BY datum,
         CASE art WHEN 'Split' THEN 0 WHEN 'Kauf' THEN 1 ELSE 2 END, id) AS nr
    FROM buchungen
), stand(wp, nr, stueck) AS (
  SELECT DISTINCT wertpapier_id, 0, 0.0 FROM buchungen
  UNION ALL
  SELECT s.wp, b.nr, CASE b.art WHEN 'Kauf' THEN s.stueck + b.stueck
                                WHEN 'Verkauf' THEN s.stueck - b.stueck
                                WHEN 'Split' THEN round(s.stueck * b.split_neu / b.split_alt, 5)
                                ELSE s.stueck END
    FROM stand s JOIN b ON b.wertpapier_id = s.wp AND b.nr = s.nr + 1
)
SELECT w.name, w.ticker, s.stueck
  FROM stand s
  JOIN wertpapiere w ON w.id = s.wp
 WHERE s.nr = (SELECT max(nr) FROM stand x WHERE x.wp = s.wp)
   AND round(s.stueck, 6) <> 0
 ORDER BY w.name""",
    "Anzahl Buchungen je Art und Jahr": """\
SELECT substr(datum, 1, 4) AS jahr, art, count(*) AS anzahl
  FROM buchungen
 GROUP BY jahr, art
 ORDER BY jahr DESC, art""",
    "Kurse: Zeitraum und Anzahl je Ticker": """\
SELECT ticker, min(datum) AS von, max(datum) AS bis, count(*) AS tage
  FROM kurse
 GROUP BY ticker
 ORDER BY ticker""",
    "Wertpapiere ohne Buchungen": """\
SELECT w.*
  FROM wertpapiere w
 WHERE NOT EXISTS (SELECT 1 FROM buchungen b WHERE b.wertpapier_id = w.id)""",
}

MAX_ZEILEN = 10_000          # höchstens so viele Zeilen zeigt eine eigene Abfrage
MAX_SEKUNDEN = 10            # danach wird eine Abfrage abgebrochen

_ERLAUBT = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
            sqlite3.SQLITE_RECURSIVE}


# PRAGMAs, deren Argument nur sagt, was gelesen wird (Tabellen- oder Indexname)
_PRAGMA_MIT_ARGUMENT = {"table_info", "table_xinfo", "index_list", "index_info", "index_xinfo",
                        "foreign_key_list"}


def _autorisierer(aktion, arg1, arg2, _db, _ausloeser):
    if aktion in _ERLAUBT:
        return sqlite3.SQLITE_OK
    if aktion == sqlite3.SQLITE_PRAGMA:
        name = (arg1 or "").lower()
        # PRAGMA ohne Wert liest nur (z. B. PRAGMA user_version); mit Wert nur aus der Liste
        if (arg2 is None and name != "query_only") or name in _PRAGMA_MIT_ARGUMENT:
            return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def verbinden(path=DEPOT_FILE):
    """Öffnet die Datenbank nur lesend. Fehler, wenn es sie noch nicht gibt."""
    path = Path(path)
    if not path.exists():
        raise ExplorerFehler(f"Die Datenbank {path.name} gibt es noch nicht. Sie entsteht beim "
                             "ersten Öffnen von „Mein Depot“.")
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, check_same_thread=False)
    conn.execute("PRAGMA query_only = ON")
    conn.set_authorizer(_autorisierer)
    return conn


def _name(text):
    """SQL-Bezeichner in Anführungszeichen."""
    return '"' + str(text).replace('"', '""') + '"'


def tabellen(conn):
    """Namen aller eigenen Tabellen, alphabetisch."""
    return [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
        "ORDER BY name")]


def _pruefe_tabelle(conn, tabelle):
    if tabelle not in tabellen(conn):
        raise ExplorerFehler(f"Unbekannte Tabelle „{tabelle}“.")


def zeilen_anzahl(conn, tabelle):
    _pruefe_tabelle(conn, tabelle)
    return conn.execute(f"SELECT count(*) FROM {_name(tabelle)}").fetchone()[0]


def statistik(conn, path=DEPOT_FILE):
    """Kennzahlen der Datenbank und eine Zeile je Tabelle."""
    liste = []
    for t in tabellen(conn):
        liste.append({"Tabelle": t, "Zeilen": zeilen_anzahl(conn, t), "Spalten": len(spalten(conn, t)),
                      "Indizes": len(indizes(conn, t)), "Inhalt": BESCHREIBUNG.get(t, "")})
    seiten = conn.execute("PRAGMA page_count").fetchone()[0]
    seitengroesse = conn.execute("PRAGMA page_size").fetchone()[0]
    frei = conn.execute("PRAGMA freelist_count").fetchone()[0]
    return {
        "dateigroesse": Path(path).stat().st_size,
        "schema_version": conn.execute("PRAGMA user_version").fetchone()[0],
        "sqlite_version": sqlite3.sqlite_version,
        "seiten": seiten, "seitengroesse": seitengroesse, "frei": frei * seitengroesse,
        "tabellen": pd.DataFrame(liste),
    }


def spalten(conn, tabelle):
    """Spalten einer Tabelle als DataFrame."""
    _pruefe_tabelle(conn, tabelle)
    rows = conn.execute(f"PRAGMA table_info({_name(tabelle)})").fetchall()
    fremd = {r[3]: f"{r[2]}.{r[4]}" for r in conn.execute(f"PRAGMA foreign_key_list({_name(tabelle)})")}
    return pd.DataFrame([{
        "Spalte": r[1], "Typ": r[2] or "", "Pflicht": bool(r[3]),
        "Standard": "" if r[4] is None else str(r[4]),
        "Schlüssel": "Primärschlüssel" if r[5] else ("→ " + fremd[r[1]] if r[1] in fremd else ""),
    } for r in rows])


def indizes(conn, tabelle):
    """Indizes einer Tabelle: Name, eindeutig, Spalten."""
    _pruefe_tabelle(conn, tabelle)
    ergebnis = []
    for r in conn.execute(f"PRAGMA index_list({_name(tabelle)})").fetchall():
        name, eindeutig, herkunft = r[1], bool(r[2]), r[3]
        cols = [c[2] for c in conn.execute(f"PRAGMA index_info({_name(name)})")]
        art = {"pk": "Primärschlüssel", "u": "UNIQUE-Bedingung", "c": "CREATE INDEX"}.get(herkunft, herkunft)
        ergebnis.append({"Index": name, "Eindeutig": eindeutig, "Spalten": ", ".join(cols), "Herkunft": art})
    return ergebnis


def create_sql(conn, tabelle):
    """CREATE-Anweisungen der Tabelle und ihrer Indizes."""
    _pruefe_tabelle(conn, tabelle)
    rows = conn.execute("SELECT sql FROM sqlite_master WHERE tbl_name = ? AND sql IS NOT NULL "
                        "ORDER BY type DESC, name", (tabelle,)).fetchall()
    return ";\n\n".join(r[0].strip() for r in rows) + ";"


def tabelle_lesen(conn, tabelle, suche="", sortierung=None, absteigend=False, limit=100, offset=0):
    """Eine Seite einer Tabelle. Rückgabe: (DataFrame, Anzahl Treffer insgesamt).

    suche: Text, der in irgendeiner Spalte vorkommen muss (Groß/klein egal).
    sortierung: Spaltenname oder None (dann nach rowid bzw. Primärschlüssel).
    """
    namen = list(spalten(conn, tabelle)["Spalte"])
    where, params = "", []
    if suche.strip():
        where = " WHERE " + " OR ".join(f"CAST({_name(s)} AS TEXT) LIKE ? ESCAPE '\\'" for s in namen)
        muster = "%" + suche.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        params = [muster] * len(namen)
    order = ""
    if sortierung:
        if sortierung not in namen:
            raise ExplorerFehler(f"Unbekannte Spalte „{sortierung}“.")
        order = f" ORDER BY {_name(sortierung)} {'DESC' if absteigend else 'ASC'}"
    gesamt = conn.execute(f"SELECT count(*) FROM {_name(tabelle)}{where}", params).fetchone()[0]
    df = pd.read_sql_query(f"SELECT * FROM {_name(tabelle)}{where}{order} LIMIT ? OFFSET ?",
                           conn, params=[*params, int(limit), int(offset)])
    return df, gesamt


def abfrage(conn, sql, max_zeilen=MAX_ZEILEN, max_sekunden=MAX_SEKUNDEN):
    """Führt eine lesende SQL-Abfrage aus.

    Rückgabe: (DataFrame, gekürzt, Sekunden). gekürzt ist True, wenn es mehr
    als max_zeilen Zeilen gab.
    """
    sql = sql.strip().rstrip(";").strip()
    if not sql:
        raise ExplorerFehler("Bitte eine SQL-Abfrage eingeben.")
    start = time.monotonic()
    conn.set_progress_handler(lambda: int(time.monotonic() - start > max_sekunden), 10_000)
    try:
        cur = conn.execute(sql)
        if cur.description is None:
            raise ExplorerFehler("Die Anweisung liefert keine Zeilen. Hier sind nur Abfragen erlaubt.")
        namen = [d[0] for d in cur.description]
        zeilen = cur.fetchmany(max_zeilen + 1)
    except sqlite3.Error as exc:
        text = str(exc)
        if "one statement at a time" in text:
            text = "Bitte nur eine Anweisung auf einmal ausführen."
        elif "interrupted" in text:
            text = f"Abgebrochen nach {max_sekunden} Sekunden. Bitte die Abfrage einschränken."
        elif "not authorized" in text or "readonly" in text or "query_only" in text:
            text = "Nicht erlaubt: Der Explorer kann nur lesen (SELECT, WITH, PRAGMA ohne Wert)."
        raise ExplorerFehler(text) from exc
    finally:
        conn.set_progress_handler(None, 0)
    gekuerzt = len(zeilen) > max_zeilen
    # Doppelte Spaltennamen (z. B. bei JOIN mit *) eindeutig machen
    gesehen, eindeutig = {}, []
    for n in namen:
        gesehen[n] = gesehen.get(n, 0) + 1
        eindeutig.append(n if gesehen[n] == 1 else f"{n}_{gesehen[n]}")
    df = pd.DataFrame(zeilen[:max_zeilen], columns=eindeutig)
    return df, gekuerzt, time.monotonic() - start
