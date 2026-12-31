"""Tests für Hilfsfunktionen in portfolio_analysis.py (ohne Netzwerk).

Aufruf aus dem Projektverzeichnis:
    python3 -m unittest discover -s tests
"""

import os
import sys
import unittest

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import portfolio_analysis as pa  # noqa: E402


def reihe(werte, start="2026-01-05"):
    return pd.Series(werte, index=pd.bdate_range(start, periods=len(werte)), dtype=float)


class TestEditedPositions(unittest.TestCase):
    def test_ticker_aendern_und_loeschen(self):
        positions, error = pa.edited_positions([
            {"ticker": " bmw.de ", "shares": 10, "core": False, "delete": False},
            {"ticker": "EUNL.DE", "shares": 5, "core": True, "delete": True},
            {"ticker": "SAP.DE", "shares": 0, "core": False, "delete": False},
        ])
        self.assertIsNone(error)
        self.assertEqual(positions, [{"ticker": "BMW.DE", "shares": 10.0, "core": False}])

    def test_doppelter_oder_leerer_ticker(self):
        _, error = pa.edited_positions([
            {"ticker": "BMW.DE", "shares": 1, "core": False},
            {"ticker": "bmw.de", "shares": 2, "core": False},
        ])
        self.assertIn("doppelt", error)
        _, error = pa.edited_positions([{"ticker": None, "shares": 1, "core": False}])
        self.assertIn("leer", error)


class TestScaleToReference(unittest.TestCase):
    def test_start_auf_depotwert(self):
        depot = reihe([10000, 10500, 11000])
        bench = reihe([50, 55, 60])
        skaliert = pa.scale_to_reference(bench, depot)
        self.assertAlmostEqual(skaliert.iloc[0], 10000)
        self.assertAlmostEqual(skaliert.iloc[-1], 12000)   # +20 % wie der Benchmark

    def test_benchmark_beginnt_spaeter(self):
        """Startet der Benchmark einen Tag später, gilt der Depotwert dieses Tages."""
        depot = reihe([10000, 10500, 11000])
        bench = reihe([100, 110], start="2026-01-06")
        skaliert = pa.scale_to_reference(bench, depot)
        self.assertAlmostEqual(skaliert.iloc[0], 10500)
        self.assertAlmostEqual(skaliert.iloc[-1], 11550)

    def test_leere_reihen(self):
        self.assertIsNone(pa.scale_to_reference(pd.Series(dtype=float), reihe([1, 2])))
        self.assertIsNone(pa.scale_to_reference(reihe([1, 2]), None))


class TestDistanceFromHigh(unittest.TestCase):
    def test_abstand_zum_hoch(self):
        d = pa.distance_from_high(reihe([100, 120, 90, 108]))
        self.assertAlmostEqual(d["high"], 120)
        self.assertAlmostEqual(d["pct"], -10)
        self.assertEqual(d["high_date"], pd.Timestamp("2026-01-06"))

    def test_neues_hoch(self):
        self.assertAlmostEqual(pa.distance_from_high(reihe([100, 110, 130]))["pct"], 0)

    def test_leer(self):
        self.assertIsNone(pa.distance_from_high(pd.Series(dtype=float)))
        self.assertIsNone(pa.distance_from_high(None))


class TestDipStage(unittest.TestCase):
    def test_keine_stufe(self):
        self.assertEqual(pa.dip_stage(-4.0), (None, 10, 6.0))

    def test_erste_stufe_genau(self):
        self.assertEqual(pa.dip_stage(-10.0), (10, 20, 10.0))

    def test_zweite_stufe(self):
        stufe, naechste, rest = pa.dip_stage(-23.5)
        self.assertEqual((stufe, naechste), (20, 30))
        self.assertAlmostEqual(rest, 6.5)

    def test_alle_stufen(self):
        self.assertEqual(pa.dip_stage(-35.0), (30, None, None))


if __name__ == "__main__":
    unittest.main()


class TestSplitShortSeries(unittest.TestCase):
    def test_kurze_reihe_wird_abgetrennt(self):
        lang = reihe(range(1, 61))
        kurz = reihe([5.0], start="2026-03-27")
        kept, short = pa.split_short_series({"A": lang, "B": kurz})
        self.assertEqual(list(kept), ["A"])
        self.assertEqual(short, ["B"])
        # Ohne die kurze Reihe hat der gemeinsame Verlauf wieder alle Tage.
        frame, _ = pa.build_price_frame(kept)
        self.assertEqual(len(frame), 60)

    def test_eine_kurze_reihe_wuerde_den_verlauf_auf_einen_tag_schrumpfen(self):
        lang = reihe(range(1, 61))
        kurz = reihe([5.0], start=lang.index[-1].strftime("%Y-%m-%d"))
        frame, late = pa.build_price_frame({"A": lang, "B": kurz})
        self.assertEqual(len(frame), 1)
        self.assertEqual(late, ["B"])

    def test_alle_kurz_nichts_abtrennen(self):
        kept, short = pa.split_short_series({"A": reihe([1.0, 2.0]), "B": reihe([3.0])})
        self.assertEqual(sorted(kept), ["A", "B"])
        self.assertEqual(short, [])
