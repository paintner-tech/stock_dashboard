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


if __name__ == "__main__":
    unittest.main()
