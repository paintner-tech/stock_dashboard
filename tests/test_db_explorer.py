"""Tests für db_explorer.py (Datenbank-Explorer, nur lesend)."""

import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db_explorer as ex  # noqa: E402
import depot_db as db  # noqa: E402


class TestExplorer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "depot.db"
        schreib = db.connect(self.path)
        self.wp = db.wertpapier_anlegen(schreib, "GOOG", "Alphabet 100%_Test", isin="US02079K1079")
        db.wertpapier_anlegen(schreib, "SAP.DE", "SAP SE")
        db.buchung_anlegen(schreib, self.wp, db.KAUF, date(2024, 3, 1), 1500.0, stueck=10)
        db.buchung_anlegen(schreib, self.wp, db.DIVIDENDE, date(2025, 6, 1), 2.0, steuern=0.2)
        schreib.close()
        self.conn = ex.verbinden(self.path)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def anzahl_buchungen(self):
        c = db.connect(self.path)
        try:
            return c.execute("SELECT count(*) FROM buchungen").fetchone()[0]
        finally:
            c.close()

    # --- Lesen -------------------------------------------------------------

    def test_tabellen_und_statistik(self):
        self.assertIn("buchungen", ex.tabellen(self.conn))
        s = ex.statistik(self.conn, self.path)
        self.assertEqual(s["schema_version"], db.SCHEMA_VERSION)
        zeilen = dict(zip(s["tabellen"]["Tabelle"], s["tabellen"]["Zeilen"]))
        self.assertEqual(zeilen["buchungen"], 2)
        self.assertEqual(zeilen["wertpapiere"], 2)
        self.assertGreater(s["dateigroesse"], 0)

    def test_aufbau(self):
        sp = ex.spalten(self.conn, "buchungen")
        self.assertIn("quellensteuer", list(sp["Spalte"]))
        schluessel = dict(zip(sp["Spalte"], sp["Schlüssel"]))
        self.assertEqual(schluessel["id"], "Primärschlüssel")
        self.assertEqual(schluessel["wertpapier_id"], "→ wertpapiere.id")
        self.assertTrue(any(i["Index"] == "idx_buchungen_wertpapier" for i in ex.indizes(self.conn, "buchungen")))
        self.assertRegex(ex.create_sql(self.conn, "buchungen"), 'CREATE TABLE "?buchungen')

    def test_tabelle_lesen_suche_sortierung_seiten(self):
        df, gesamt = ex.tabelle_lesen(self.conn, "wertpapiere", sortierung="ticker", absteigend=True)
        self.assertEqual((gesamt, list(df["ticker"])), (2, ["SAP.DE", "GOOG"]))
        df, gesamt = ex.tabelle_lesen(self.conn, "wertpapiere", suche="us02079")
        self.assertEqual((gesamt, list(df["ticker"])), (1, ["GOOG"]))
        # % und _ werden wörtlich gesucht
        self.assertEqual(ex.tabelle_lesen(self.conn, "wertpapiere", suche="100%_")[1], 1)
        self.assertEqual(ex.tabelle_lesen(self.conn, "wertpapiere", suche="%")[1], 1)
        df, gesamt = ex.tabelle_lesen(self.conn, "wertpapiere", sortierung="id", limit=1, offset=1)
        self.assertEqual((gesamt, len(df), df["ticker"][0]), (2, 1, "SAP.DE"))

    def test_unbekannte_namen(self):
        with self.assertRaises(ex.ExplorerFehler):
            ex.tabelle_lesen(self.conn, "buchungen; DROP TABLE buchungen")
        with self.assertRaises(ex.ExplorerFehler):
            ex.tabelle_lesen(self.conn, "buchungen", sortierung="datum; DROP TABLE x")

    def test_abfrage_und_beispiele(self):
        df, gekuerzt, _ = ex.abfrage(self.conn, "SELECT ticker FROM wertpapiere ORDER BY ticker;")
        self.assertEqual((list(df["ticker"]), gekuerzt), (["GOOG", "SAP.DE"], False))
        df, gekuerzt, _ = ex.abfrage(self.conn, "SELECT * FROM kurse UNION ALL SELECT 'x','y',1 "
                                                "UNION ALL SELECT 'a','b',2", max_zeilen=1)
        self.assertEqual((len(df), gekuerzt), (1, True))
        df, _, _ = ex.abfrage(self.conn, "WITH RECURSIVE z(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM z "
                                         "WHERE n < 5) SELECT n FROM z")
        self.assertEqual(list(df["n"]), [1, 2, 3, 4, 5])
        self.assertFalse(ex.abfrage(self.conn, "PRAGMA table_info(buchungen)")[0].empty)
        df, _, _ = ex.abfrage(self.conn, "SELECT b.id, w.id FROM buchungen b JOIN wertpapiere w "
                                         "ON w.id = b.wertpapier_id")
        self.assertEqual(list(df.columns), ["id", "id_2"])
        for titel, sql in ex.BEISPIELE.items():
            with self.subTest(titel):
                ex.abfrage(self.conn, sql)

    def test_beispiel_bestand_rechnet_split(self):
        c = db.connect(self.path)
        db.buchung_anlegen(c, self.wp, db.SPLIT, date(2025, 7, 1), split_alt=9, split_neu=8)
        db.buchung_anlegen(c, self.wp, db.KAUF, date(2025, 7, 1), 100.0, stueck=1)
        c.close()
        df, _, _ = ex.abfrage(self.conn, ex.BEISPIELE["Bestand je Wertpapier (Stück)"])
        self.assertEqual(list(df["ticker"]), ["GOOG"])
        self.assertAlmostEqual(df["stueck"].iloc[0], 9.88889)

    # --- Nur lesen ---------------------------------------------------------

    def test_schreiben_wird_abgelehnt(self):
        verboten = [
            "DELETE FROM buchungen",
            "UPDATE buchungen SET betrag = 0",
            "INSERT INTO wertpapiere (ticker, name, angelegt) VALUES ('X', 'X', 'x')",
            "DROP TABLE buchungen",
            "CREATE TABLE neu (a)",
            "PRAGMA query_only = OFF",
            "PRAGMA user_version = 99",
            f"ATTACH DATABASE '{Path(self.tmp.name) / 'neu.db'}' AS neu",
            "VACUUM",
            "SELECT 1; DELETE FROM buchungen",
        ]
        for sql in verboten:
            with self.subTest(sql), self.assertRaises(ex.ExplorerFehler):
                ex.abfrage(self.conn, sql)
        self.assertEqual(self.anzahl_buchungen(), 2)
        self.assertFalse((Path(self.tmp.name) / "neu.db").exists())
        self.assertEqual(ex.abfrage(self.conn, "PRAGMA user_version")[0].iloc[0, 0], db.SCHEMA_VERSION)

    def test_leer_und_ohne_datei(self):
        with self.assertRaises(ex.ExplorerFehler):
            ex.abfrage(self.conn, "  ;  ")
        with self.assertRaises(ex.ExplorerFehler):
            ex.verbinden(Path(self.tmp.name) / "gibt_es_nicht.db")
        self.assertFalse((Path(self.tmp.name) / "gibt_es_nicht.db").exists())

    def test_zeitlimit(self):
        sql = ("WITH RECURSIVE z(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM z) "
               "SELECT count(*) FROM z")
        with self.assertRaises(ex.ExplorerFehler) as ctx:
            ex.abfrage(self.conn, sql, max_sekunden=0.2)
        self.assertIn("Abgebrochen", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
