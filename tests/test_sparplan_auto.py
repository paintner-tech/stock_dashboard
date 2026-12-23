"""Tests für sparplan_auto.py (automatische Sparplan-Buchung), ohne Netz."""

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import depot_db as db  # noqa: E402
import sparplan_auto as auto  # noqa: E402

FUENF = timedelta(minutes=5)


def berlin(*args):
    return datetime(*args, tzinfo=auto.ZONE)


def balken(tag, bis="17:30", von="09:00", start=100.0):
    """5-Minuten-Kurse: start, start+1, ... Der Balken 14:55 hat ab 09:00 den Wert start+71."""
    idx = pd.date_range(f"{tag} {von}", f"{tag} {bis}", freq="5min", tz="Europe/Berlin")
    return pd.Series([start + i for i in range(len(idx))], index=idx.tz_convert("UTC"), dtype=float)


class TestAutomatik(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "depot.db")
        self.wp = db.wertpapier_anlegen(self.conn, "IUSQ.DE", "ACWI")
        self.plan = db.sparplan_anlegen(self.conn, self.wp, 300, 23, "2026-09-21", gebuehren=1)
        self.innertags, self.waehrung = balken("2026-09-23"), "EUR"
        self.tage = {"IUSQ.DE": pd.Series([90.0, 95.0], index=pd.to_datetime(["2026-09-22", "2026-09-23"]))}

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def buchen(self, jetzt):
        def holen(ticker, soll, heute):
            if isinstance(self.innertags, Exception):
                raise self.innertags
            return self.innertags, FUENF, self.waehrung

        def tage(ticker, start):
            if ticker not in self.tage:
                raise RuntimeError("kein Netz")
            return self.tage[ticker], self.waehrung if ticker == "IUSQ.DE" else "USD"
        return auto.automatisch_buchen(self.conn, jetzt, holen, tage)

    def test_vor_15_uhr_nichts(self):
        self.assertEqual(self.buchen(berlin(2026, 9, 23, 14, 59)), [])

    def test_kurs_um_15_uhr_und_nur_einmal(self):
        g, = self.buchen(berlin(2026, 9, 23, 18, 0))
        self.assertEqual((g["kurs"], g["quelle"], g["datum"]), (171.0, auto.KURS_15_UHR, "2026-09-23"))
        b, = db.buchungen(self.conn)
        self.assertEqual((b["betrag"], b["gebuehren"], b["stueck"]), (300, 1, round(300 / 171, 6)))
        self.assertIn("automatisch", b["notiz"])
        self.assertEqual(self.buchen(berlin(2026, 9, 24, 18, 0)), [])
        self.assertEqual(len(db.buchungen(self.conn)), 1)

    def test_wartet_auf_verzoegerte_kurse(self):
        self.innertags = balken("2026-09-23", bis="14:45")
        self.assertEqual(self.buchen(berlin(2026, 9, 23, 15, 5)), [])
        self.assertEqual(self.buchen(berlin(2026, 9, 23, 15, 40))[0]["kurs"], 169.0)

    def test_ohne_innertageskurs_schlusskurs_erst_am_folgetag(self):
        self.innertags = pd.Series(dtype=float)
        self.assertEqual(self.buchen(berlin(2026, 9, 23, 18, 0)), [])
        g, = self.buchen(berlin(2026, 9, 24, 9, 0))
        self.assertEqual((g["kurs"], g["quelle"], g["datum"]), (95.0, auto.SCHLUSSKURS, "2026-09-23"))

    def test_abruf_fehlgeschlagen_bleibt_faellig(self):
        self.innertags = RuntimeError("kein Netz")
        self.assertEqual(self.buchen(berlin(2026, 9, 24, 9, 0)), [])
        self.innertags, self.tage = pd.Series(dtype=float), {}
        self.assertEqual(self.buchen(berlin(2026, 9, 24, 9, 0)), [])
        self.assertEqual(len(db.faellige_ausfuehrungen(self.conn, "2026-09-24")), 1)

    def test_wochenende_naechster_handelstag(self):
        db.sparplan_aendern(self.conn, self.plan, start="2026-08-01")
        self.innertags = balken("2026-08-24")  # 23.08.2026 ist ein Sonntag
        g, = self.buchen(berlin(2026, 8, 24, 18, 0))
        self.assertEqual((g["soll_datum"], g["datum"]), ("2026-08-23", "2026-08-24"))

    def test_fremdwaehrung(self):
        self.waehrung = "USD"
        self.tage["EURUSD=X"] = pd.Series([2.0], index=pd.to_datetime(["2026-09-23"]))
        self.assertEqual(self.buchen(berlin(2026, 9, 23, 18, 0))[0]["kurs"], 85.5)

    def test_kauf_im_monat_verhindert_automatik(self):
        bid = db.buchung_anlegen(self.conn, self.wp, db.KAUF, "2026-09-02", 300, stueck=3)
        self.assertEqual(self.buchen(berlin(2026, 9, 23, 18, 0)), [])
        # Von Hand geht es weiterhin
        self.assertEqual(len(db.faellige_ausfuehrungen(self.conn, "2026-09-23")), 1)
        db.buchung_loeschen(self.conn, bid)
        db.buchung_anlegen(self.conn, self.wp, db.KAUF, "2026-08-24", 300, stueck=3)
        self.assertEqual(len(self.buchen(berlin(2026, 9, 23, 18, 0))), 1)

    def test_plan_im_monat_schon_gebucht(self):
        db.sparplan_ausfuehren(self.conn, self.plan, "2026-09-23", "2026-09-23", 3, 300)
        db.sparplan_aendern(self.conn, self.plan, tag=28)
        self.innertags = balken("2026-09-28")
        self.assertEqual(self.buchen(berlin(2026, 9, 28, 18, 0)), [])

    def test_anderer_plan_blockiert_nicht(self):
        db.sparplan_anlegen(self.conn, self.wp, 50, 23, "2026-09-21")
        self.assertEqual(len(self.buchen(berlin(2026, 9, 23, 18, 0))), 2)

    def test_ausfuehrung_im_folgemonat_blockiert_naechsten_termin_nicht(self):
        # Januar-Termin (31., Samstag) wird erst im Februar gekauft
        db.sparplan_aendern(self.conn, self.plan, tag=31, start="2026-01-01")
        db.sparplan_ausfuehren(self.conn, self.plan, "2026-01-31", "2026-02-02", 3, 300)
        self.innertags = balken("2026-03-02")
        self.assertEqual(len(self.buchen(berlin(2026, 3, 2, 18, 0))), 1)

    def test_kurs_vor_einem_split(self):
        # Kauf im Juli, Termin am 23.09., Split 1:2 am 01.10.: Der Yahoo-Kurs ist schon halbiert
        db.buchung_anlegen(self.conn, self.wp, db.KAUF, "2026-07-01", 300, stueck=3)
        db.buchung_anlegen(self.conn, self.wp, db.SPLIT, "2026-10-01", split_alt=1, split_neu=2)
        g, = self.buchen(berlin(2026, 10, 2, 18, 0))
        self.assertEqual((g["kurs"], g["stueck"]), (342.0, round(300 / 342, 6)))


if __name__ == "__main__":
    unittest.main()
