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
from depot_db import DIVIDENDE, KAUF, SPLIT, VERKAUF  # noqa: E402


def buchung(wp, art, datum, betrag, stueck=None, gebuehren=0.0, steuern=0.0, quellensteuer=0.0):
    return {"wertpapier_id": wp, "art": art, "datum": datum, "betrag": betrag, "stueck": stueck,
            "gebuehren": gebuehren, "steuern": steuern, "quellensteuer": quellensteuer}


class TestSplit(unittest.TestCase):
    def test_zusammenlegung_ohne_sprung(self):
        # Kurs vor dem Split 80; Yahoo gibt ihn umgerechnet als 90 an
        tage = pd.date_range("2025-12-04", "2025-12-12", freq="B")
        kurse = {1: pd.Series(90.0, index=tage)}
        split = {**buchung(1, SPLIT, "2025-12-09", 0.0), "split_alt": 9.0, "split_neu": 8.0}
        b = [buchung(1, KAUF, "2025-12-04", 720, 9), split,
             buchung(1, KAUF, "2025-12-09", 90, 1), buchung(1, VERKAUF, "2025-12-11", 180, 2)]
        v = da.depot_verlauf(b, kurse)
        self.assertAlmostEqual(v["wert"].iloc[0], 720)
        self.assertAlmostEqual(v["wert"].loc["2025-12-09"], 810)
        self.assertAlmostEqual(v["wert"].iloc[-1], 630)
        self.assertLess(v["rendite"].abs().max(), 1e-9)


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


class TestZeitraum(unittest.TestCase):
    erster, letzter = pd.Timestamp("2020-03-10"), pd.Timestamp("2026-06-15")

    def test_max_und_ytd(self):
        self.assertEqual(da.zeitraum("Max", self.erster, self.letzter), (None, self.letzter))
        self.assertEqual(da.zeitraum("YTD", self.erster, self.letzter),
                         (pd.Timestamp("2026-01-01"), self.letzter))

    def test_jahre_zurueck(self):
        self.assertEqual(da.zeitraum("1J", self.erster, self.letzter),
                         (pd.Timestamp("2025-06-16"), self.letzter))
        self.assertEqual(da.zeitraum("5J", self.erster, self.letzter)[0], pd.Timestamp("2021-06-16"))
        self.assertIsNone(da.zeitraum("10J", self.erster, self.letzter))

    def test_kalenderjahr(self):
        self.assertEqual(da.zeitraum("2023", self.erster, self.letzter),
                         (pd.Timestamp("2023-01-01"), pd.Timestamp("2023-12-31")))
        # erstes Jahr: seit Beginn, laufendes Jahr: bis heute
        self.assertEqual(da.zeitraum(2020, self.erster, self.letzter),
                         (None, pd.Timestamp("2020-12-31")))
        self.assertEqual(da.zeitraum(2026, self.erster, self.letzter)[1], self.letzter)
        self.assertIsNone(da.zeitraum(2019, self.erster, self.letzter))

    def test_unbekannt(self):
        with self.assertRaises(ValueError):
            da.zeitraum("7W", self.erster, self.letzter)


class TestZeitraumKennzahlen(unittest.TestCase):
    """Ein Kauf zu 100, Kurs 100 -> 120 (Ende 2024) -> 90 (Mitte 2025) -> 108 (Ende 2025)."""

    def setUp(self):
        tage = pd.date_range("2024-01-01", "2025-12-31", freq="D")
        kurs = pd.Series(100.0, index=tage)
        kurs[tage >= "2024-12-31"] = 120.0
        kurs[tage >= "2025-06-30"] = 90.0
        kurs[tage >= "2025-12-31"] = 108.0
        self.buchungen = [buchung(1, KAUF, "2024-01-01", 1000.0, stueck=10)]
        self.verlauf, self.werte = da.depot_verlauf_und_werte(self.buchungen, {1: kurs},
                                                              bis=date(2025, 12, 31))

    def test_ausschnitt_beginnt_bei_100(self):
        teil = da.ausschnitt(self.verlauf, pd.Timestamp("2025-01-01"), pd.Timestamp("2025-12-31"))
        self.assertEqual(teil.index[0], pd.Timestamp("2025-01-01"))
        k = da.kennzahlen(teil)
        self.assertAlmostEqual(k["performance"], -10.0, places=6)
        self.assertAlmostEqual(k["max_drawdown"], -25.0, places=6)
        self.assertAlmostEqual(k["drawdown_aktuell"], -10.0, places=6)
        # ein volles Kalenderjahr: p.a. = Gesamt
        self.assertAlmostEqual(k["performance_pa"], -10.0, delta=0.01)
        # kürzer als ein Jahr: keine Hochrechnung
        kurz = da.ausschnitt(self.verlauf, pd.Timestamp("2025-03-01"), pd.Timestamp("2025-12-31"))
        self.assertIsNone(da.kennzahlen(kurz)["performance_pa"])
        # über alles: +8 %, Drawdown ebenfalls -25 %
        k = da.kennzahlen(da.ausschnitt(self.verlauf))
        self.assertAlmostEqual(k["performance"], 8.0, places=6)

    def test_ausschnitt_drawdown_nur_im_zeitraum(self):
        teil = da.ausschnitt(self.verlauf, pd.Timestamp("2025-07-01"), None)
        k = da.kennzahlen(teil)
        self.assertAlmostEqual(k["performance"], 20.0, places=6)
        self.assertAlmostEqual(k["max_drawdown"], 0.0, places=6)

    def test_izf_und_gewinn_im_jahr(self):
        start, ende = pd.Timestamp("2025-01-01"), pd.Timestamp("2025-12-31")
        fluesse = da.zahlungen_zeitraum(self.buchungen, self.werte[1], start, ende)
        self.assertEqual(fluesse, [(date(2024, 12, 31), -1200.0), (date(2025, 12, 31), 1080.0)])
        self.assertAlmostEqual(da.izf_zeitraum(self.buchungen, self.werte[1], start, ende), -0.10,
                               places=3)
        self.assertAlmostEqual(da.gewinn_zeitraum(self.buchungen, self.werte[1], start, ende), -120.0)
        # Depot gesamt: Gewinn 80 €
        self.assertAlmostEqual(da.gewinn_zeitraum(self.buchungen, self.verlauf["wert"]), 80.0)

    def test_buchungen_im_zeitraum(self):
        buchungen = self.buchungen + [buchung(1, VERKAUF, "2025-12-31", 540.0, stueck=5),
                                      buchung(1, DIVIDENDE, "2023-06-01", 30.0)]
        fluesse = da.zahlungen_zeitraum(buchungen, self.werte[1], pd.Timestamp("2025-01-01"),
                                        pd.Timestamp("2025-12-31"))
        self.assertIn((date(2025, 12, 31), 540.0), fluesse)
        self.assertNotIn(date(2023, 6, 1), [d for d, _ in fluesse])
