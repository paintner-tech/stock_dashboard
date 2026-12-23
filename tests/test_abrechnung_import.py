"""Tests für abrechnung_import.py (PDF-Abrechnungen der Bank lesen).

Aufruf aus dem Projektverzeichnis:
    python3 -m unittest discover -s tests
"""

import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import abrechnung_import as ai  # noqa: E402
from depot_db import DIVIDENDE, KAUF, VERKAUF  # noqa: E402

FUSS = ("ING-DiBa AG · Theodor-Heuss-Allee 2 · 60486 Frankfurt am Main\n"
        "Internet: www.ing.de · BIC: INGDDEFFXXX\n")

# Aufbau wie eine echte ING-Dividendengutschrift (Text, wie pypdf ihn liefert), anonymisiert
ING_USD = """ING-DiBa AG · 60628 Frankfurt am Main
Max Mustermann
Depotinhaber: Max Mustermann
Direkt-Depot Nr.: 1234567890
Datum: 18.12.2026
Seite: 1 von 2
Dividendengutschrift
ISIN (WKN) US02079K1079 (A14Y6H)
Wertpapierbezeichnung Alphabet Inc.
Reg. Shs Cap.Stk Cl. C DL-,001
Nominale 10,00 Stück
Zins-/Dividendensatz 0,22 USD
Ex-Tag 07.12.2026
Zahltag 14.12.2026
Brutto USD 2,20
QuSt 15,00 % (EUR 0,31) USD 0,33
Zwischensumme USD 1,87
Umg. z. Dev.-Kurs (1,074452) EUR 1,74
Kapitalertragsteuer 24,51 % EUR 0,20
Kirchensteuer 8,00 % EUR 0,01
Solidaritätszuschlag 5,50 % EUR 0,01
Gesamtbetrag zu Ihren Gunsten EUR 1,52
Abrechnungs-IBAN DE00 0000 0000 0000 0000 00
Valuta 14.12.2026
""" + FUSS + """Seite: 2 von 2
ISIN (WKN) US02079K1079 (A14Y6H)
KapSt-pflichtiger Kapitalertrag 2,05 EUR
"""

ING_EUR = """ING-DiBa AG · 60628 Frankfurt am Main
Datum: 20.05.2026
Dividendengutschrift
ISIN (WKN) DE0007164600 (716460)
Wertpapierbezeichnung SAP SE
Inhaber-Aktien o.N.
Nominale 1.250,00 Stück
Zahltag 19.05.2026
Brutto EUR 2.937,50
Kapitalertragsteuer 25,00 % EUR 734,38
Solidaritätszuschlag 5,50 % EUR 40,39
Gesamtbetrag zu Ihren Gunsten EUR 2.162,73
Valuta 19.05.2026
""" + FUSS

ING_ETF_OHNE_STEUER = """ING-DiBa AG
Datum: 02.07.2026
Ausschüttung
ISIN (WKN) IE00B3RBWM25 (A1JX52)
Wertpapierbezeichnung Vanguard FTSE All-World U.ETF
Nominale 12,345 Stück
Zahltag 01.07.2026
Brutto USD 10,00
Umg. z. Dev.-Kurs (1,100000) EUR 9,09
Gesamtbetrag zu Ihren Gunsten EUR 9,09
""" + FUSS


ING_GBP = """ING-DiBa AG
Datum: 18.12.2026
Dividendengutschrift
ISIN (WKN) GB00BVZK7T90 (A41NM1)
Wertpapierbezeichnung Unilever PLC
Registered Shares LS-,035
Nominale 39,55556 Stück
Zins-/Dividendensatz 0,3907 GBP
Ex-Tag 12.11.2026
Zahltag 18.12.2026
Brutto GBP 15,45
Zwischensumme GBP 15,45
Umg. z. Dev.-Kurs (0,839699) EUR 18,40
Kapitalertragsteuer 24,51 % EUR 4,51
Kirchensteuer 8,00 % EUR 0,36
Solidaritätszuschlag 5,50 % EUR 0,24
Gesamtbetrag zu Ihren Gunsten EUR 13,29
""" + FUSS


# Kauf und Verkauf: Aufbau nach den Bezeichnungen der ING, Werte erfunden
ING_KAUF = """ING-DiBa AG · 60628 Frankfurt am Main
Datum: 12.03.2026
Wertpapierabrechnung Kauf
Ordernummer 12345678.001
ISIN (WKN) DE0007164600 (716460)
Wertpapierbezeichnung SAP SE
Inhaber-Aktien o.N.
Nominale Stück 12,00
Kurs EUR 100,50
Handelsplatz Direkthandel
Ausführungstag / -zeit 11.03.2026 um 16:17:32 Uhr
Kurswert EUR 1.206,00
Provision EUR 7,92
Handelsplatzgebühr EUR 1,99
Endbetrag zu Ihren Lasten EUR 1.215,91
Valuta 13.03.2026
""" + FUSS

ING_SPARPLAN = """ING-DiBa AG
Datum: 03.02.2026
Wertpapierabrechnung
Kauf aus Sparplan
ISIN (WKN) IE00B3RBWM25 (A1JX52)
Wertpapierbezeichnung Vanguard FTSE All-World U.ETF
Nominale 0,34567 Stück
Kurs 144,65 EUR
Ausführungstag 02.02.2026
Kurswert EUR 50,00
Endbetrag zu Ihren Lasten EUR 50,00
""" + FUSS

ING_VERKAUF = """ING-DiBa AG
Datum: 10.06.2026
Wertpapierabrechnung Verkauf
ISIN (WKN) DE0007164600 (716460)
Wertpapierbezeichnung SAP SE
Nominale Stück 10,00
Kurs EUR 150,00
Ausführungstag / -zeit 09.06.2026 um 09:04:11 Uhr
Kurswert EUR 1.500,00
Provision EUR 8,65
Kapitalertragsteuer 24,51 % EUR 100,00
Kirchensteuer 8,00 % EUR 8,00
Solidaritätszuschlag 5,50 % EUR 5,50
Endbetrag zu Ihren Gunsten EUR 1.377,85
""" + FUSS


class TestZahl(unittest.TestCase):
    def test_deutsche_zahlen(self):
        self.assertEqual(ai.zahl("1.234,56"), 1234.56)
        self.assertEqual(ai.zahl("0,22"), 0.22)
        self.assertEqual(ai.zahl("-0,31"), -0.31)
        self.assertEqual(ai.zahl("12"), 12.0)


class TestIngDividende(unittest.TestCase):
    def test_usd_dividende_mit_quellensteuer(self):
        a = ai.abrechnung_lesen(ING_USD, art=DIVIDENDE)
        self.assertEqual((a.bank, a.art), ("ING", DIVIDENDE))
        self.assertEqual((a.isin, a.wkn, a.name), ("US02079K1079", "A14Y6H", "Alphabet Inc."))
        self.assertEqual(a.datum, date(2026, 12, 14))  # Zahltag, nicht Abrechnungsdatum
        self.assertEqual(a.stueck, 10.0)
        self.assertAlmostEqual(a.betrag, 2.05)
        self.assertAlmostEqual(a.quellensteuer, 0.31)
        self.assertAlmostEqual(a.steuern, 0.22)
        self.assertEqual(a.gebuehren, 0.0)
        self.assertAlmostEqual(a.netto, 1.52)
        self.assertAlmostEqual(a.betrag - a.quellensteuer - a.steuern - a.gebuehren, a.netto)
        self.assertIn("18.12.2026", a.notiz)
        self.assertTrue(any("1,074452" in h for h in a.hinweise))

    def test_eur_dividende_mit_tausenderpunkt(self):
        a = ai.abrechnung_lesen(ING_EUR)
        self.assertEqual(a.isin, "DE0007164600")
        self.assertEqual(a.stueck, 1250.0)
        self.assertAlmostEqual(a.betrag, 2937.50)
        self.assertAlmostEqual(a.steuern, 774.77)
        self.assertEqual(a.quellensteuer, 0.0)
        self.assertAlmostEqual(a.netto, 2162.73)
        self.assertEqual(a.gebuehren, 0.0)

    def test_etf_ausschuettung_ohne_steuern(self):
        a = ai.abrechnung_lesen(ING_ETF_OHNE_STEUER)
        self.assertEqual(a.stueck, 12.345)
        self.assertAlmostEqual(a.betrag, 9.09)
        self.assertEqual((a.steuern, a.quellensteuer, a.gebuehren), (0.0, 0.0, 0.0))

    def test_gbp_dividende_mit_kirchensteuer(self):
        a = ai.abrechnung_lesen(ING_GBP)
        self.assertEqual((a.isin, a.wkn, a.name), ("GB00BVZK7T90", "A41NM1", "Unilever PLC"))
        self.assertAlmostEqual(a.stueck, 39.55556)
        self.assertAlmostEqual(a.betrag, 18.40)
        self.assertAlmostEqual(a.steuern, 5.11)
        self.assertEqual((a.quellensteuer, a.gebuehren), (0.0, 0.0))
        self.assertAlmostEqual(a.netto, 13.29)

    def test_differenz_wird_gebuehr(self):
        text = ING_EUR.replace("EUR 2.162,73", "EUR 2.160,73")
        a = ai.abrechnung_lesen(text)
        self.assertAlmostEqual(a.gebuehren, 2.0)
        self.assertTrue(a.hinweise)

    def test_buchungswerte(self):
        w = ai.abrechnung_lesen(ING_USD).buchungswerte()
        self.assertEqual(w["datum"], "2026-12-14")
        self.assertEqual(set(w), {"datum", "stueck", "betrag", "gebuehren", "steuern",
                                  "quellensteuer", "notiz"})


class TestIngHandel(unittest.TestCase):
    def test_kauf(self):
        a = ai.abrechnung_lesen(ING_KAUF, art=KAUF)
        self.assertEqual((a.art, a.isin, a.wkn, a.name), (KAUF, "DE0007164600", "716460", "SAP SE"))
        self.assertEqual(a.datum, date(2026, 3, 11))  # Ausführung, nicht Valuta
        self.assertEqual((a.stueck, a.betrag, a.steuern), (12.0, 1206.0, 0.0))
        self.assertAlmostEqual(a.gebuehren, 9.91)
        self.assertAlmostEqual(a.betrag + a.gebuehren, a.netto)
        self.assertFalse(any("prüfen" in h for h in a.hinweise))

    def test_sparplan_mit_bruchstuecken(self):
        a = ai.abrechnung_lesen(ING_SPARPLAN, art=KAUF)
        self.assertEqual((a.stueck, a.betrag, a.gebuehren), (0.34567, 50.0, 0.0))
        self.assertEqual(a.hinweise, [])

    def test_verkauf_mit_steuern(self):
        a = ai.abrechnung_lesen(ING_VERKAUF, art=VERKAUF)
        self.assertEqual((a.datum, a.stueck, a.betrag), (date(2026, 6, 9), 10.0, 1500.0))
        self.assertAlmostEqual(a.steuern, 113.50)
        self.assertAlmostEqual(a.gebuehren, 8.65)
        self.assertAlmostEqual(a.betrag - a.gebuehren - a.steuern, a.netto)

    def test_kauf_in_fremdwaehrung(self):
        text = ING_KAUF.replace("Kurs EUR 100,50", "Kurs USD 110,55").replace(
            "Kurswert EUR 1.206,00", "Kurswert USD 1.326,60\nUmg. z. Dev.-Kurs (1,100000) EUR 1.206,00")
        a = ai.abrechnung_lesen(text)
        self.assertAlmostEqual(a.betrag, 1206.0)
        self.assertAlmostEqual(a.gebuehren, 9.91)
        self.assertTrue(any("1,100000" in h for h in a.hinweise))

    def test_kauf_mit_rabatt(self):
        text = ING_SPARPLAN.replace("Lasten EUR 50,00", "Lasten EUR 49,50")
        a = ai.abrechnung_lesen(text)
        self.assertEqual((a.betrag, a.gebuehren), (49.5, 0.0))
        self.assertTrue(any("Rabatt" in h for h in a.hinweise))

    def test_unstimmige_werte_geben_hinweis(self):
        a = ai.abrechnung_lesen(ING_KAUF.replace("Stück 12,00", "Stück 2,00"))
        self.assertTrue(any("Stückzahl" in h for h in a.hinweise))
        a = ai.abrechnung_lesen(ING_VERKAUF.replace("1.377,85", "1.400,00"))
        self.assertEqual(a.gebuehren, 0.0)
        self.assertTrue(any("prüfen" in h for h in a.hinweise))


class TestVorschlag(unittest.TestCase):
    PAPIERE = [{"id": 1, "name": "UNILEVER PLC LS-,031111"},
               {"id": 2, "name": "Vanguard FTSE All-World U.ETF"},
               {"id": 3, "name": "Alphabet Inc. Class A"}, {"id": 4, "name": "Alphabet Inc. Class C"}]

    def test_vorschlag_nur_wenn_eindeutig(self):
        self.assertEqual(ai.wertpapier_vorschlagen(self.PAPIERE, "Unilever PLC"), 1)
        self.assertIsNone(ai.wertpapier_vorschlagen(self.PAPIERE, "Vanguard FTSE Japan U.ETF"))
        self.assertIsNone(ai.wertpapier_vorschlagen(self.PAPIERE, "Alphabet Inc."))
        self.assertIsNone(ai.wertpapier_vorschlagen(self.PAPIERE, None))


class TestErkennung(unittest.TestCase):
    def test_falsche_buchungsart(self):
        with self.assertRaises(ai.AbrechnungsFehler) as ctx:
            ai.abrechnung_lesen(ING_USD, art=KAUF)
        self.assertIn("Dividende", str(ctx.exception))

    def test_kauf_und_verkauf_nicht_verwechseln(self):
        with self.assertRaises(ai.AbrechnungsFehler) as ctx:
            ai.abrechnung_lesen(ING_VERKAUF, art=KAUF)
        self.assertIn("Verkauf", str(ctx.exception))

    def test_unvollstaendiger_kauf(self):
        with self.assertRaises(ai.AbrechnungsFehler):
            ai.abrechnung_lesen("ING-DiBa AG\nWertpapierabrechnung Kauf\n" + FUSS)

    def test_andere_bank(self):
        with self.assertRaises(ai.NichtUnterstuetzt):
            ai.abrechnung_lesen("Musterbank AG\nDividendengutschrift\n")

    def test_leerer_text(self):
        with self.assertRaises(ai.AbrechnungsFehler):
            ai.abrechnung_lesen("   ")

    def test_keine_pdf(self):
        with self.assertRaises(ai.AbrechnungsFehler):
            ai.pdf_lesen(b"kein pdf")


if __name__ == "__main__":
    unittest.main()
