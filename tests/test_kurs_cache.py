"""Tests für kurs_cache.py (gespeicherte Tageskurse), ohne Netz."""

import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import depot_db as db  # noqa: E402
import kurs_cache as kc  # noqa: E402

JETZT = datetime(2026, 3, 10, 12, 0)
TAGE = pd.bdate_range("2026-01-02", "2026-03-10")


class FakeYahoo:
    """Liefert Kurse aus einer Tabelle und merkt sich die Abrufe."""

    def __init__(self, daten, waehrungen):
        self.daten, self.waehrungen, self.abrufe = daten, waehrungen, []
        self.lock = threading.Lock()

    def __call__(self, ticker, start):
        with self.lock:
            self.abrufe.append((ticker, str(start)))
        if ticker not in self.daten:
            raise RuntimeError("unbekannt")
        s = self.daten[ticker]
        return s[s.index >= pd.Timestamp(start)], self.waehrungen.get(ticker)


class TestKursCache(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "depot.db")
        self.yahoo = FakeYahoo({
            "SAP.DE": pd.Series(range(100, 100 + len(TAGE)), index=TAGE, dtype=float),
            "AAPL": pd.Series(200.0, index=TAGE),
            "EURUSD=X": pd.Series(2.0, index=TAGE),
        }, {"SAP.DE": "EUR", "AAPL": "USD", "EURUSD=X": "USD"})

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def laden(self, bedarf, jetzt=JETZT, erzwingen=False, alter=60):
        return kc.kurse_laden(self.conn, bedarf, alter, erzwingen, holen=self.yahoo, jetzt=jetzt)

    def test_erster_abruf_und_umrechnung(self):
        kurse, fehler = self.laden({"SAP.DE": "2026-01-05", "AAPL": "2026-02-02"})
        self.assertEqual(fehler, [])
        self.assertEqual(kurse["SAP.DE"].iloc[-1], 100 + len(TAGE) - 1)
        self.assertAlmostEqual(kurse["AAPL"].iloc[-1], 100.0)  # 200 USD / 2 USD je EUR
        self.assertEqual({t for t, _ in self.yahoo.abrufe}, {"SAP.DE", "AAPL", "EURUSD=X"})

    def test_frische_kurse_kommen_aus_dem_speicher(self):
        self.laden({"SAP.DE": "2026-01-05"})
        self.yahoo.abrufe.clear()
        self.assertFalse(kc.abruf_noetig(self.conn, {"SAP.DE": "2026-01-05"}, 60, jetzt=JETZT))
        kurse, _ = self.laden({"SAP.DE": "2026-01-05"}, jetzt=JETZT + timedelta(minutes=30))
        self.assertEqual(self.yahoo.abrufe, [])
        self.assertEqual(len(kurse["SAP.DE"]), len(TAGE[TAGE >= "2026-01-05"]))

    def test_veraltet_laedt_nur_die_letzten_tage(self):
        self.laden({"SAP.DE": "2026-01-05"})
        self.yahoo.abrufe.clear()
        self.laden({"SAP.DE": "2026-01-05"}, jetzt=JETZT + timedelta(minutes=61))
        ((ticker, start),) = self.yahoo.abrufe
        self.assertEqual(start, "2026-03-03")  # letzter Kurs 10.03. minus 7 Tage

    def test_erzwingen_und_frueherer_bedarf(self):
        self.laden({"SAP.DE": "2026-02-02"})
        self.yahoo.abrufe.clear()
        self.laden({"SAP.DE": "2026-02-02"}, erzwingen=True)
        self.assertEqual(len(self.yahoo.abrufe), 1)
        self.yahoo.abrufe.clear()
        kurse, _ = self.laden({"SAP.DE": "2026-01-05"})  # weiter zurück als gespeichert
        self.assertEqual(self.yahoo.abrufe, [("SAP.DE", "2026-01-05")])
        self.assertEqual(kurse["SAP.DE"].index[0], pd.Timestamp("2026-01-05"))

    def test_split_laedt_alles_neu(self):
        self.laden({"SAP.DE": "2026-01-05"})
        # Yahoo rechnet nach einem Split die ganze Vergangenheit um
        self.yahoo.daten["SAP.DE"] = self.yahoo.daten["SAP.DE"] / 10
        kurse, _ = self.laden({"SAP.DE": "2026-01-05"}, erzwingen=True)
        self.assertAlmostEqual(kurse["SAP.DE"].iloc[0], self.yahoo.daten["SAP.DE"]["2026-01-05"])
        self.assertEqual(self.yahoo.abrufe[-1], ("SAP.DE", "2026-01-05"))

    def test_fehler_nutzt_gespeicherte_kurse(self):
        self.laden({"SAP.DE": "2026-01-05"})
        del self.yahoo.daten["SAP.DE"]
        kurse, fehler = self.laden({"SAP.DE": "2026-01-05", "XYZ": "2026-01-05"}, erzwingen=True)
        self.assertEqual(fehler, ["SAP.DE", "XYZ"])
        self.assertFalse(kurse["SAP.DE"].empty)
        self.assertIsNone(kurse["XYZ"])

    def test_statistik_veraltet_leeren(self):
        self.laden({"SAP.DE": "2026-01-05"})
        s = kc.statistik(self.conn)
        self.assertEqual(s["ticker"], 1)
        kc.als_veraltet_markieren(self.conn)
        self.assertTrue(kc.abruf_noetig(self.conn, {"SAP.DE": "2026-01-05"}, 60, jetzt=JETZT))
        kc.leeren(self.conn)
        self.assertEqual(kc.statistik(self.conn)["kurse"], 0)


if __name__ == "__main__":
    unittest.main()
