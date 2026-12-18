"""Tests für depot_analyse.py (interner Zinsfuß, Performance, Drawdown).

Aufruf aus dem Projektverzeichnis:
    python3 -m unittest discover -s tests
"""

import os
import sys
import unittest
from datetime import date

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import depot_analyse as da  # noqa: E402
from depot_db import DIVIDENDE, KAUF, VERKAUF  # noqa: E402


def buchung(wp, art, datum, betrag, stueck=None, gebuehren=0.0, steuern=0.0, quellensteuer=0.0):
    return {"wertpapier_id": wp, "art": art, "datum": datum, "betrag": betrag, "stueck": stueck,
            "gebuehren": gebuehren, "steuern": steuern, "quellensteuer": quellensteuer}


class TestXirr(unittest.TestCase):
    def test_ein_jahr_zehn_prozent(self):
        zins = da.xirr([(date(2025, 1, 1), -1000), (date(2026, 1, 1), 1100)])
        self.assertAlmostEqual(zins, 0.10, places=6)

    def test_verlust(self):
        zins = da.xirr([(date(2025, 1, 1), -1000), (date(2026, 1, 1), 900)])
        self.assertAlmostEqual(zins, -0.10, places=6)

    def test_mehrere_zahlungen(self):
        fluesse = [(date(2024, 1, 1), -1000), (date(2024, 7, 1), -1000),
                   (date(2025, 1, 1), 50), (date(2026, 1, 1), 2300)]
        zins = da.xirr(fluesse)
        t0 = date(2024, 1, 1)
        barwert = sum(b / (1 + zins) ** ((d - t0).days / 365) for d, b in fluesse)
        self.assertAlmostEqual(barwert, 0, places=4)

    def test_ohne_vorzeichenwechsel(self):
        self.assertIsNone(da.xirr([(date(2025, 1, 1), -1000)]))
        self.assertIsNone(da.xirr([(date(2025, 1, 1), -1000), (date(2025, 1, 1), 1000)]))
        self.assertIsNone(da.xirr([]))

    def test_zahlungen_aus_buchungen(self):
        bs = [buchung(1, KAUF, "2025-01-01", 1000, 10, gebuehren=5),
              buchung(1, DIVIDENDE, "2025-06-01", 20, steuern=5, quellensteuer=3),
              buchung(1, VERKAUF, "2025-12-01", 500, 5, gebuehren=5, steuern=10)]
        fluesse = da.zahlungen(bs, endwert=600, stichtag=date(2026, 1, 1))
        self.assertEqual([b for _, b in fluesse], [-1005, 12, 485, 600])
        self.assertAlmostEqual(da.gesamtgewinn(bs, 600), 92)


class TestVerlauf(unittest.TestCase):
    def setUp(self):
        self.tage = pd.bdate_range("2026-01-05", periods=6)
        # Kurs: 10, 11, 12, 9, 10, 12
        self.kurse = {1: pd.Series([10.0, 11, 12, 9, 10, 12], index=self.tage)}

    def test_zukauf_veraendert_performance_nicht(self):
        bs = [buchung(1, KAUF, "2026-01-05", 100, 10),
              buchung(1, KAUF, "2026-01-07", 1100, 100)]   # großer Zukauf zum Vortageskurs
        v = da.depot_verlauf(bs, self.kurse)
        self.assertAlmostEqual(v["wert"].iloc[-1], 110 * 12)
        self.assertAlmostEqual(v["investiert"].iloc[-1], 1200)
        # Performance entspricht der Kursentwicklung: 10 -> 12 = +20 %
        self.assertAlmostEqual(v["index"].iloc[-1], 120, places=6)
        k = da.kennzahlen(v)
        self.assertAlmostEqual(k["performance"], 20, places=6)
        self.assertAlmostEqual(k["max_drawdown"], (9 / 12 - 1) * 100, places=6)
        self.assertEqual(k["max_drawdown_von"], self.tage[2])
        self.assertEqual(k["max_drawdown_bis"], self.tage[3])
        self.assertAlmostEqual(k["drawdown_aktuell"], 0, places=6)

    def test_verkauf_und_dividende(self):
        bs = [buchung(1, KAUF, "2026-01-05", 100, 10),
              buchung(1, DIVIDENDE, "2026-01-06", 10),          # 10 € netto, Kurs 11
              buchung(1, VERKAUF, "2026-01-08", 45, 5)]          # Hälfte zum Schlusskurs 9
        v = da.depot_verlauf(bs, self.kurse)
        self.assertAlmostEqual(v["wert"].iloc[-1], 5 * 12)
        # Tag 2: (110 + 10 Dividende) / 100 -> +20 %
        self.assertAlmostEqual(v["rendite"].iloc[1], 0.20)
        # Verkauf zum Schlusskurs verändert die Tagesrendite nicht: 120 -> 90
        self.assertAlmostEqual(v["rendite"].iloc[3], 90 / 120 - 1)
        self.assertAlmostEqual(v["investiert"].iloc[-1], 55)

    def test_verlust_am_ersten_tag_zaehlt_im_drawdown(self):
        # Kauf zu 12 €, Schlusskurs 10 €: schon am ersten Tag -16,7 %
        v = da.depot_verlauf([buchung(1, KAUF, "2026-01-05", 120, 10)], self.kurse)
        k = da.kennzahlen(v)
        self.assertAlmostEqual(v["drawdown"].iloc[0], (10 / 12 - 1) * 100)
        self.assertAlmostEqual(k["max_drawdown"], (9 / 12 - 1) * 100)
        self.assertAlmostEqual(k["drawdown_aktuell"], 0)

    def test_wertpapier_ohne_kurse_wird_ignoriert(self):
        bs = [buchung(1, KAUF, "2026-01-05", 100, 10), buchung(2, KAUF, "2026-01-05", 500, 1)]
        v = da.depot_verlauf(bs, {**self.kurse, 2: None})
        self.assertAlmostEqual(v["wert"].iloc[0], 100)

    def test_leer(self):
        self.assertTrue(da.depot_verlauf([], self.kurse).empty)
        self.assertIsNone(da.kennzahlen(pd.DataFrame())["performance"])

    def test_rendite_pro_jahr_und_phasen(self):
        tage = pd.to_datetime(["2025-12-30", "2025-12-31", "2026-01-02", "2026-01-05", "2026-01-06"])
        kurse = {1: pd.Series([10.0, 11, 8.8, 9.9, 11.5], index=tage)}
        v = da.depot_verlauf([buchung(1, KAUF, "2025-12-30", 100, 10)], kurse)
        jahre = da.rendite_pro_jahr(v)
        self.assertAlmostEqual(jahre[2025], 10)
        self.assertAlmostEqual(jahre[2026], (11.5 / 11 - 1) * 100)
        phasen = da.drawdown_phasen(v)
        self.assertEqual(len(phasen), 1)
        self.assertAlmostEqual(phasen[0]["drawdown"], -20)
        self.assertEqual(phasen[0]["erholt"], tage[-1])


class TestHilfen(unittest.TestCase):
    def test_naechster_handelstag(self):
        self.assertEqual(da.naechster_handelstag(date(2026, 5, 23)), date(2026, 5, 25))  # Samstag
        self.assertEqual(da.naechster_handelstag(date(2026, 6, 23)), date(2026, 6, 23))  # Dienstag

    def test_kurs_am(self):
        kurse = pd.Series([10.0, 11.0], index=pd.to_datetime(["2026-05-22", "2026-05-25"]))
        self.assertEqual(da.kurs_am(kurse, date(2026, 5, 23)), (date(2026, 5, 25), 11.0))
        self.assertEqual(da.kurs_am(kurse, date(2026, 5, 26)), (date(2026, 5, 25), 11.0))
        self.assertEqual(da.kurs_am(None, date(2026, 5, 26)), (None, None))


if __name__ == "__main__":
    unittest.main()
