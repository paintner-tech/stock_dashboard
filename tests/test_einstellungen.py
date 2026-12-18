"""Tests für einstellungen.py (Einstellungen in der Datenbank)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import depot_db as db  # noqa: E402
import einstellungen as einst  # noqa: E402


class TestEinstellungen(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "depot.db")

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_standard_und_speichern(self):
        self.assertEqual(einst.lesen(self.conn, "kurse_max_alter_minuten"), 60)
        self.assertEqual(einst.speichern(self.conn, "kurse_max_alter_minuten", "15"), 15)
        self.assertEqual(einst.lesen(self.conn, "kurse_max_alter_minuten"), 15)
        self.assertEqual(einst.alle(self.conn)["kurse_max_alter_minuten"], 15)

    def test_standardwert_wird_nicht_gespeichert(self):
        einst.speichern(self.conn, "kurse_max_alter_minuten", 15)
        einst.speichern(self.conn, "kurse_max_alter_minuten", 60)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM einstellungen").fetchone()[0], 0)

    def test_grenzen_und_unbekannt(self):
        with self.assertRaises(einst.EinstellungsFehler):
            einst.speichern(self.conn, "kurse_max_alter_minuten", 0)
        with self.assertRaises(einst.EinstellungsFehler):
            einst.speichern(self.conn, "kurse_max_alter_minuten", "abc")
        with self.assertRaises(einst.EinstellungsFehler):
            einst.lesen(self.conn, "gibt_es_nicht")

    def test_ungueltig_gespeichert_ergibt_standard(self):
        self.conn.execute("INSERT INTO einstellungen VALUES ('kurse_max_alter_minuten', '99999', 'x')")
        self.assertEqual(einst.lesen(self.conn, "kurse_max_alter_minuten"), 60)


if __name__ == "__main__":
    unittest.main()
