"""Tests für die WKN-/ISIN-Hilfsfunktionen in ticker_search.py (ohne Netzwerk).

Aufruf aus dem Projektverzeichnis:
    python3 -m unittest discover -s tests
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ticker_search import (isin_pruefziffer, ist_isin, ist_wkn, kennungen_aus_suchbegriff,  # noqa: E402
                           wkn_zu_isin)


class TestWknIsin(unittest.TestCase):
    def test_wkn_zu_isin_echte_beispiele(self):
        self.assertEqual(wkn_zu_isin("A0HL8N"), "DE000A0HL8N9")   # 2G Energy
        self.assertEqual(wkn_zu_isin("716460"), "DE0007164600")   # SAP
        self.assertEqual(wkn_zu_isin("BASF11"), "DE000BASF111")   # BASF
        self.assertEqual(wkn_zu_isin(" a0hl8n "), "DE000A0HL8N9") # Kleinschreibung, Leerzeichen

    def test_pruefziffer_auslaendische_isin(self):
        self.assertEqual(isin_pruefziffer("IE00B4L5Y98"), "3")    # iShares Core MSCI World
        self.assertEqual(isin_pruefziffer("US037833100"), "5")    # Apple

    def test_ist_isin(self):
        self.assertTrue(ist_isin("DE000A0HL8N9"))
        self.assertTrue(ist_isin("ie00b4l5y983"))
        self.assertFalse(ist_isin("IE00B4L5Y984"))  # falsche Prüfziffer
        self.assertFalse(ist_isin("A0HL8N"))

    def test_ist_wkn(self):
        self.assertTrue(ist_wkn("A0HL8N"))
        self.assertTrue(ist_wkn("716460"))
        self.assertFalse(ist_wkn("GOOGLE"))  # nur Buchstaben: eher Ticker
        self.assertFalse(ist_wkn("NVDA"))
        self.assertFalse(ist_wkn("DE000A0HL8N9"))


class TestKennungenAusSuchbegriff(unittest.TestCase):
    def test_wkn(self):
        self.assertEqual(kennungen_aus_suchbegriff(" a0hl8n "), ("DE000A0HL8N9", "A0HL8N"))

    def test_deutsche_isin(self):
        self.assertEqual(kennungen_aus_suchbegriff("DE000A0HL8N9"), ("DE000A0HL8N9", "A0HL8N"))

    def test_auslaendische_isin(self):
        self.assertEqual(kennungen_aus_suchbegriff("IE00B4L5Y983"), ("IE00B4L5Y983", None))

    def test_name_oder_ticker(self):
        self.assertEqual(kennungen_aus_suchbegriff("Apple"), (None, None))
        self.assertEqual(kennungen_aus_suchbegriff("AAPL"), (None, None))
        self.assertEqual(kennungen_aus_suchbegriff("DE000A0HL8N0"), (None, None))  # falsche Prüfziffer


if __name__ == "__main__":
    unittest.main()
