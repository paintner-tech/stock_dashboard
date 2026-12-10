"""Tests für die tagesgenaue EUR-Umrechnung in fx.py.

Aufruf aus dem Projektverzeichnis:
    python3 -m unittest discover -s tests
"""

import os
import sys
import unittest

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fx import convert_hist_to_eur, daily_rates_for_index, normalize_currency  # noqa: E402


def fx_series(values, start="2026-03-02"):
    """Wechselkurse wie von Yahoo: Mitternacht London, nur Werktage."""
    index = pd.bdate_range(start, periods=len(values), tz="Europe/London")
    return pd.Series(values, index=index, dtype="float64")


class TestNormalizeCurrency(unittest.TestCase):
    def test_hauptwaehrung(self):
        self.assertEqual(normalize_currency("usd"), ("USD", 1.0))

    def test_pence(self):
        self.assertEqual(normalize_currency("GBp"), ("GBP", 100.0))

    def test_fehlend(self):
        self.assertEqual(normalize_currency(None), (None, 1.0))
        self.assertEqual(normalize_currency(""), (None, 1.0))


class TestDailyRates(unittest.TestCase):
    def test_tageskurs_je_handelstag(self):
        fx = fx_series([1.10, 1.20, 1.30])  # Mo, Di, Mi
        idx = pd.DatetimeIndex(["2026-03-02", "2026-03-03", "2026-03-04"]).tz_localize("America/New_York")
        rates = daily_rates_for_index(idx, fx)
        self.assertEqual(list(rates), [1.10, 1.20, 1.30])
        self.assertTrue(rates.index.equals(idx))

    def test_intraday_gleicher_tag(self):
        fx = fx_series([1.10, 1.20])
        idx = pd.DatetimeIndex(["2026-03-03 09:30", "2026-03-03 15:55"]).tz_localize("America/New_York")
        self.assertEqual(list(daily_rates_for_index(idx, fx)), [1.20, 1.20])

    def test_luecke_nimmt_letzten_kurs(self):
        fx = fx_series([1.10, 1.20])  # Mo, Di; Mittwoch fehlt
        idx = pd.DatetimeIndex(["2026-03-04"]).tz_localize("Europe/Berlin")
        self.assertEqual(list(daily_rates_for_index(idx, fx)), [1.20])

    def test_vor_erstem_kurs(self):
        fx = fx_series([1.10, 1.20])
        idx = pd.DatetimeIndex(["2026-02-27"]).tz_localize("America/New_York")
        self.assertEqual(list(daily_rates_for_index(idx, fx)), [1.10])

    def test_unsortierter_index_bleibt_in_reihenfolge(self):
        fx = fx_series([1.10, 1.20, 1.30])
        idx = pd.DatetimeIndex(["2026-03-04", "2026-03-02"]).tz_localize("America/New_York")
        self.assertEqual(list(daily_rates_for_index(idx, fx)), [1.30, 1.10])

    def test_unterschiedliche_zeitaufloesung(self):
        fx = fx_series([1.10, 1.20])
        fx.index = fx.index.as_unit("s")
        idx = pd.DatetimeIndex(["2026-03-03 10:00"]).tz_localize("America/New_York").as_unit("us")
        self.assertEqual(list(daily_rates_for_index(idx, fx)), [1.20])

    def test_keine_kurse(self):
        with self.assertRaises(ValueError):
            daily_rates_for_index(pd.DatetimeIndex(["2026-03-02"]), pd.Series(dtype="float64"))


class TestConvert(unittest.TestCase):
    def test_umrechnung_mit_tageskurs(self):
        fx = fx_series([1.00, 1.25])
        idx = pd.DatetimeIndex(["2026-03-02", "2026-03-03"]).tz_localize("America/New_York")
        hist = pd.DataFrame({"Open": [100.0, 100.0], "Close": [100.0, 125.0], "Volume": [5, 6]}, index=idx)
        eur, _ = convert_hist_to_eur(hist, fx)
        self.assertEqual(list(eur["Close"]), [100.0, 100.0])  # USD-Gewinn durch Dollarschwaeche aufgezehrt
        self.assertEqual(list(eur["Open"]), [100.0, 80.0])
        self.assertEqual(list(eur["Volume"]), [5, 6])
        self.assertEqual(list(hist["Close"]), [100.0, 125.0])  # Original unveraendert

    def test_pence(self):
        fx = fx_series([0.80])
        idx = pd.DatetimeIndex(["2026-03-02"]).tz_localize("Europe/London")
        hist = pd.DataFrame({"Close": [400.0]}, index=idx)  # 400 Pence = 4 GBP
        eur, _ = convert_hist_to_eur(hist, fx, divisor=100.0)
        self.assertAlmostEqual(eur["Close"].iloc[0], 5.0)


if __name__ == "__main__":
    unittest.main()
