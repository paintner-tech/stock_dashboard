"""Tests für die Rechenfunktionen in comparison.py.

Aufruf aus dem Projektverzeichnis:
    python3 -m unittest discover -s tests
"""

import math
import os
import sys
import unittest

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from comparison import (  # noqa: E402
    FILTER_ALL, FILTER_FLOP, FILTER_TOP,
    annualized_volatility_pct, build_ranking_table, compute_metrics,
    filter_top_flop, max_drawdown_pct, normalize_to_100, periods_per_year,
    total_return_pct,
)


def daily(values, start="2026-01-05"):
    index = pd.bdate_range(start, periods=len(values))
    return pd.Series(values, index=index, dtype="float64")


class TestNormalize(unittest.TestCase):
    def test_startwert_100(self):
        norm = normalize_to_100(daily([50, 55, 25]))
        self.assertEqual(list(norm.round(6)), [100.0, 110.0, 50.0])

    def test_ignoriert_fehlende_und_nullwerte(self):
        norm = normalize_to_100(daily([float("nan"), 0, 20, 30]))
        self.assertEqual(list(norm), [100.0, 150.0])

    def test_leere_reihe(self):
        self.assertTrue(normalize_to_100(pd.Series(dtype="float64")).empty)


class TestKennzahlen(unittest.TestCase):
    def test_rendite(self):
        self.assertAlmostEqual(total_return_pct(daily([100, 90, 120])), 20.0)
        self.assertIsNone(total_return_pct(daily([100])))

    def test_max_drawdown(self):
        # Hoch 120, danach Tief 60 -> -50 %
        self.assertAlmostEqual(max_drawdown_pct(daily([100, 120, 90, 60, 130])), -50.0)

    def test_max_drawdown_steigende_reihe(self):
        self.assertAlmostEqual(max_drawdown_pct(daily([1, 2, 3])), 0.0)

    def test_volatilitaet_tagesdaten(self):
        close = daily([100, 110, 99, 108.9])
        returns = close.pct_change().dropna()
        expected = returns.std() * math.sqrt(252) * 100
        self.assertAlmostEqual(annualized_volatility_pct(close), expected)

    def test_volatilitaet_konstant_null(self):
        self.assertAlmostEqual(annualized_volatility_pct(daily([10, 10, 10, 10])), 0.0)

    def test_balken_pro_jahr_intraday(self):
        index = pd.date_range("2026-01-05 09:00", periods=16, freq="h")
        index = index[(index.hour >= 9) & (index.hour < 17)]  # 8 Balken je Tag
        self.assertAlmostEqual(periods_per_year(index), 252 * 8)

    def test_abstand_benchmark(self):
        m = compute_metrics(daily([100, 125]), benchmark_return=10.0)
        self.assertAlmostEqual(m["return"], 25.0)
        self.assertAlmostEqual(m["vs_benchmark"], 15.0)

    def test_abstand_ohne_benchmark(self):
        self.assertIsNone(compute_metrics(daily([100, 125]))["vs_benchmark"])


class TestTopFlop(unittest.TestCase):
    RETURNS = {"A": 5.0, "B": -10.0, "C": 30.0, "D": None, "E": 0.0}

    def test_alle_sortiert_ohne_fehlwerte(self):
        self.assertEqual(filter_top_flop(self.RETURNS, FILTER_ALL, 2), ["C", "A", "E", "B"])

    def test_top(self):
        self.assertEqual(filter_top_flop(self.RETURNS, FILTER_TOP, 2), ["C", "A"])

    def test_flop(self):
        self.assertEqual(filter_top_flop(self.RETURNS, FILTER_FLOP, 2), ["B", "E"])

    def test_n_groesser_als_anzahl(self):
        self.assertEqual(len(filter_top_flop(self.RETURNS, FILTER_TOP, 50)), 4)


class TestRangliste(unittest.TestCase):
    def test_sortierung_und_rang(self):
        rows = [
            {"ticker": "A", "name": "Alpha", "return": 5.0, "volatility": 20.0,
             "max_drawdown": -3.0, "vs_benchmark": 1.0},
            {"ticker": "B", "name": "Beta", "return": 12.0, "volatility": 30.0,
             "max_drawdown": -8.0, "vs_benchmark": 8.0},
        ]
        df = build_ranking_table(rows)
        self.assertEqual(list(df["Ticker"]), ["B", "A"])
        self.assertEqual(list(df["Rang"]), [1, 2])

    def test_leer(self):
        self.assertTrue(build_ranking_table([]).empty)

    def test_anteil_und_benchmark_name(self):
        rows = [{"ticker": "A", "name": "Alpha", "weight": 60.0, "return": 5.0, "volatility": 20.0,
                 "max_drawdown": -3.0, "vs_benchmark": 1.0}]
        df = build_ranking_table(rows, benchmark_name="DAX")
        self.assertIn("Anteil %", df.columns)
        self.assertIn("Abstand DAX (pp)", df.columns)
        self.assertEqual(df["Anteil %"].iloc[0], 60.0)

    def test_ohne_anteil_keine_spalte(self):
        rows = [{"ticker": "A", "name": "Alpha", "return": 5.0, "volatility": 20.0,
                 "max_drawdown": -3.0, "vs_benchmark": 1.0}]
        df = build_ranking_table(rows)
        self.assertNotIn("Anteil %", df.columns)
        self.assertIn("Abstand MSCI World (pp)", df.columns)


if __name__ == "__main__":
    unittest.main()
