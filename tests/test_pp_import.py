"""Tests für pp_import.py (Übernahme aus Portfolio Performance).

Aufruf aus dem Projektverzeichnis:
    python3 -m unittest discover -s tests
"""

import json
import os
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import depot_db as db  # noqa: E402
import pp_import as pp  # noqa: E402

# Nachbau einer PP-Datei im XStream-Format mit relativen Verweisen:
# zwei Depots, ein Konto, Umbuchung zwischen den Depots, ein ausverkauftes
# Wertpapier und Kontobuchungen ohne Wertpapier.
PP_XML = textwrap.dedent("""\
    <client>
      <version>70</version>
      <baseCurrency>EUR</baseCurrency>
      <securities>
        <security>
          <uuid>wp-airbus</uuid>
          <name>AIRBUS   SE</name>
          <currencyCode>EUR</currencyCode>
          <isin>NL0000235190</isin>
          <tickerSymbol>AIR.DE</tickerSymbol>
          <wkn>938914</wkn>
          <prices><price t="2024-01-02" v="1000000000"/></prices>
        </security>
        <security>
          <uuid>wp-etf</uuid>
          <name>VANG.FTSE A.-WO.U.ETF DLD</name>
          <currencyCode>EUR</currencyCode>
          <isin>IE00B3RBWM25</isin>
          <tickerSymbol>VWRL.AS</tickerSymbol>
        </security>
        <security>
          <uuid>wp-weg</uuid>
          <name>Verkauft AG</name>
          <currencyCode>EUR</currencyCode>
          <isin>DE0000000001</isin>
          <tickerSymbol>WEG.DE</tickerSymbol>
        </security>
      </securities>
      <accounts>
        <account>
          <uuid>konto</uuid>
          <name>ing</name>
          <currencyCode>EUR</currencyCode>
          <transactions>
            <account-transaction>
              <uuid>k1</uuid>
              <date>2024-01-01T00:00</date>
              <currencyCode>EUR</currencyCode>
              <amount>500000</amount>
              <shares>0</shares>
              <type>DEPOSIT</type>
            </account-transaction>
            <account-transaction>
              <uuid>k2</uuid>
              <date>2024-06-01T00:00</date>
              <currencyCode>EUR</currencyCode>
              <amount>1352</amount>
              <security reference="../../../../../securities/security"/>
              <shares>1000000000</shares>
              <units>
                <unit type="TAX"><amount currency="EUR" amount="239"/></unit>
              </units>
              <type>DIVIDENDS</type>
            </account-transaction>
            <account-transaction>
              <uuid>k3</uuid>
              <date>2024-03-01T00:00</date>
              <currencyCode>EUR</currencyCode>
              <amount>500</amount>
              <security reference="../../../../../securities/security[3]"/>
              <shares>500000000</shares>
              <type>DIVIDENDS</type>
            </account-transaction>
          </transactions>
        </account>
      </accounts>
      <portfolios>
        <portfolio>
          <uuid>depot-ing</uuid>
          <name>ING</name>
          <referenceAccount reference="../../../accounts/account"/>
          <transactions>
            <portfolio-transaction>
              <uuid>p1</uuid>
              <date>2024-01-02T00:00</date>
              <currencyCode>EUR</currencyCode>
              <amount>100599</amount>
              <security reference="../../../../../securities/security"/>
              <shares>1000000000</shares>
              <note>Sparplan</note>
              <units>
                <unit type="FEE"><amount currency="EUR" amount="599"/></unit>
              </units>
              <type>BUY</type>
            </portfolio-transaction>
            <portfolio-transaction>
              <uuid>p2</uuid>
              <date>2024-02-01T00:00</date>
              <currencyCode>EUR</currencyCode>
              <amount>50000</amount>
              <security reference="../../../../../securities/security[3]"/>
              <shares>500000000</shares>
              <type>BUY</type>
            </portfolio-transaction>
            <portfolio-transaction>
              <uuid>p3</uuid>
              <date>2024-05-01T00:00</date>
              <currencyCode>EUR</currencyCode>
              <amount>59000</amount>
              <security reference="../../../../../securities/security[3]"/>
              <shares>500000000</shares>
              <units>
                <unit type="FEE"><amount currency="EUR" amount="500"/></unit>
                <unit type="TAX"><amount currency="EUR" amount="500"/></unit>
              </units>
              <type>SELL</type>
            </portfolio-transaction>
            <portfolio-transaction>
              <uuid>p4</uuid>
              <date>2024-01-10T00:00</date>
              <currencyCode>EUR</currencyCode>
              <amount>200000</amount>
              <security reference="../../../../../securities/security[2]"/>
              <shares>2000000000</shares>
              <type>BUY</type>
            </portfolio-transaction>
            <portfolio-transaction>
              <uuid>t-out</uuid>
              <date>2024-07-01T00:00</date>
              <currencyCode>EUR</currencyCode>
              <amount>210000</amount>
              <security reference="../../../../../securities/security[2]"/>
              <shares>2000000000</shares>
              <type>TRANSFER_OUT</type>
            </portfolio-transaction>
          </transactions>
        </portfolio>
        <portfolio>
          <uuid>depot-core</uuid>
          <name>Core</name>
          <transactions>
            <portfolio-transaction>
              <uuid>t-in</uuid>
              <date>2024-07-01T00:00</date>
              <currencyCode>EUR</currencyCode>
              <amount>210000</amount>
              <security reference="../../../../../securities/security[2]"/>
              <shares>2000000000</shares>
              <type>TRANSFER_IN</type>
            </portfolio-transaction>
            <portfolio-transaction>
              <uuid>p5</uuid>
              <date>2024-08-01T00:00</date>
              <currencyCode>EUR</currencyCode>
              <amount>52000</amount>
              <security reference="../../../../../securities/security[2]"/>
              <shares>500000000</shares>
              <type>SELL</type>
            </portfolio-transaction>
          </transactions>
        </portfolio>
        <portfolio reference="../portfolio"/>
      </portfolios>
    </client>
    """)


class PPImportTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.xml = Path(self.tmp.name) / "depot.xml"
        self.xml.write_text(PP_XML, encoding="utf-8")
        self.db_pfad = Path(self.tmp.name) / "config" / "depot.db"

    def tearDown(self):
        self.tmp.cleanup()

    def daten(self, zuordnung=None):
        return pp.umsetzen(pp.pp_lesen(self.xml), zuordnung)

    def test_lesen_loest_verweise_auf(self):
        gelesen = pp.pp_lesen(self.xml)
        self.assertEqual(len(gelesen["wertpapiere"]), 3)
        self.assertEqual(gelesen["wertpapiere"]["wp-airbus"]["name"], "AIRBUS SE")
        # Doppelter Verweis auf das Depot "ING" zählt nur einmal
        self.assertEqual(sum(1 for b in gelesen["buchungen"] if b["pp_art"] != "DIVIDENDS"), 7)
        self.assertEqual([k["pp_art"] for k in gelesen["konto"]], ["DEPOSIT"])

    def test_auch_verkaufte_wertpapiere(self):
        d = self.daten()
        self.assertEqual(set(d["wertpapiere"]), {"wp-airbus", "wp-etf", "wp-weg"})
        self.assertEqual(d["wertpapiere"]["wp-weg"]["bestand"], 0)
        weg = [b["art"] for b in d["buchungen"] if b["wertpapier"] == "wp-weg"]
        self.assertEqual(weg, [db.KAUF, db.DIVIDENDE, db.VERKAUF])
        self.assertEqual(d["wertpapiere"]["wp-etf"]["bestand"], 15)
        self.assertEqual(d["wertpapiere"]["wp-etf"]["typ"], "ETF")
        self.assertEqual(d["wertpapiere"]["wp-airbus"]["typ"], "Aktie")
        self.assertEqual(d["weggelassen"]["Umbuchung zwischen PP-Depots"], 2)
        self.assertEqual(d["weggelassen"]["Kontobuchung Einlage"], 1)
        self.assertEqual(d["fehler"], [])

    def test_betraege_umrechnen(self):
        d = self.daten()
        kauf = next(b for b in d["buchungen"] if b["art"] == db.KAUF and b["wertpapier"] == "wp-airbus")
        # PP-Betrag enthält die Gebühren, das Dashboard will den Kurswert
        self.assertEqual((kauf["betrag"], kauf["gebuehren"], kauf["stueck"]), (1000.0, 5.99, 10.0))
        self.assertEqual(kauf["notiz"], "PP: ING · Sparplan")
        div = next(b for b in d["buchungen"] if b["art"] == db.DIVIDENDE
                   and b["wertpapier"] == "wp-airbus")
        # PP-Betrag ist netto, das Dashboard will brutto
        self.assertEqual((div["betrag"], div["steuern"]), (15.91, 2.39))
        verkauf = next(b for b in d["buchungen"] if b["art"] == db.VERKAUF
                       and b["wertpapier"] == "wp-etf")
        self.assertEqual((verkauf["betrag"], verkauf["notiz"]), (520.0, "PP: Core"))

    def test_negativer_bestand_wird_gemeldet(self):
        xml = PP_XML.replace("<amount>59000</amount>\n          <security reference=\"../../../../../"
                             "securities/security[3]\"/>\n          <shares>500000000</shares>",
                             "<amount>59000</amount>\n          <security reference=\"../../../../../"
                             "securities/security[3]\"/>\n          <shares>600000000</shares>")
        self.xml.write_text(xml, encoding="utf-8")
        d = self.daten()
        self.assertTrue(any("negativem Bestand" in g for g in d["weggelassen"]))
        self.assertNotIn("wp-weg", d["wertpapiere"])
        self.assertEqual(d["weggelassen"]["Wertpapier mit negativem Bestand"], 3)

    def test_zuordnung_ueber_pp_ticker(self):
        d = self.daten({"vwrl.as": "VWRL.DE"})
        self.assertEqual(d["wertpapiere"]["wp-etf"]["ticker"], "VWRL.DE")

    def test_zuordnung_merken(self):
        datei = Path(self.tmp.name) / "config" / "pp_ticker.json"
        pp.zuordnung_merken("NL0000235190", "AIR.DE", "air.pa", datei)
        pp.zuordnung_merken(None, "BMW.DE", "BMW.F", datei)
        pp.zuordnung_merken(None, "BMW.F", "BMW.DE2", datei)  # zweite Änderung biegt um
        gespeichert = json.loads(datei.read_text(encoding="utf-8"))
        self.assertEqual(gespeichert, {"NL0000235190": "AIR.PA", "BMW.DE": "BMW.DE2"})
        d = self.daten(gespeichert)
        self.assertEqual(d["wertpapiere"]["wp-airbus"]["ticker"], "AIR.PA")

    def test_zuordnung_hat_vorrang(self):
        d = self.daten({"nl0000235190": "air.pa"})
        self.assertEqual(d["wertpapiere"]["wp-airbus"]["ticker"], "AIR.PA")

    def test_fehlender_ticker_ist_fehler(self):
        self.xml.write_text(PP_XML.replace("<tickerSymbol>AIR.DE</tickerSymbol>", ""), encoding="utf-8")
        self.assertEqual(len(self.daten()["fehler"]), 1)

    def test_verkauftes_ohne_ticker_nimmt_isin(self):
        self.xml.write_text(PP_XML.replace("<tickerSymbol>WEG.DE</tickerSymbol>", ""), encoding="utf-8")
        d = self.daten()
        self.assertEqual(d["fehler"], [])
        self.assertEqual(d["wertpapiere"]["wp-weg"]["ticker"], "DE0000000001")

    def test_fremdwaehrung_ist_fehler(self):
        self.xml.write_text(PP_XML.replace("<amount>52000</amount>", "<amount>52000</amount>"
                                           ).replace("<uuid>p5</uuid>\n          <date>2024-08-01T00:00</date>\n"
                                                     "          <currencyCode>EUR</currencyCode>",
                                                     "<uuid>p5</uuid>\n          <date>2024-08-01T00:00</date>\n"
                                                     "          <currencyCode>USD</currencyCode>"),
                            encoding="utf-8")
        self.assertIn("USD", self.daten()["fehler"][0])

    def test_keine_xml_datei(self):
        self.xml.write_bytes(b"PK\x03\x04binaer")
        with self.assertRaises(pp.ImportFehler):
            pp.pp_lesen(self.xml)

    def test_schreiben_ersetzt_alte_buchungen(self):
        conn = db.connect(self.db_pfad)
        alt = db.wertpapier_anlegen(conn, "VWRL.AS", "Vanguard", typ="Aktie")
        db.buchung_anlegen(conn, alt, db.KAUF, "2020-01-01", 100, stueck=1)
        anzahl = pp.schreiben(conn, self.daten())
        self.assertEqual(anzahl, 7)
        wps = {w["ticker"]: w for w in db.wertpapiere(conn)}
        self.assertEqual(set(wps), {"AIR.DE", "VWRL.AS", "WEG.DE"})
        self.assertEqual(wps["VWRL.AS"]["typ"], "Aktie")  # Typ aus dem Dashboard bleibt
        self.assertEqual(wps["AIR.DE"]["isin"], "NL0000235190")
        pos = db.positionen_berechnen(db.buchungen(conn))
        self.assertAlmostEqual(pos[wps["VWRL.AS"]["id"]]["stueck"], 15)
        self.assertAlmostEqual(pos[wps["AIR.DE"]["id"]]["einstand"], 1005.99)
        weg = pos[wps["WEG.DE"]["id"]]
        self.assertEqual(weg["stueck"], 0)
        self.assertAlmostEqual(weg["realisiert"], 600 - 5 - 500)  # Kurswert - Gebühr - Einstand
        self.assertAlmostEqual(weg["dividenden_brutto"], 5)
        # Wiederholter Import ergibt denselben Stand
        pp.schreiben(conn, self.daten())
        self.assertEqual(len(db.buchungen(conn)), 7)
        conn.close()

    def test_schreiben_behaelt_isin_wechsel(self):
        conn = db.connect(self.db_pfad)
        pp.schreiben(conn, self.daten())
        air = db.wertpapier_finden(conn, "NL0000235190")
        db.kennung_aendern(conn, air, "GB00BVZK7T90", "A41NM1")
        for _ in range(2):  # in PP steht noch die alte ISIN
            pp.schreiben(conn, self.daten())
            w = {w["ticker"]: w for w in db.wertpapiere(conn)}["AIR.DE"]
            self.assertEqual((w["isin"], w["wkn"]), ("GB00BVZK7T90", "A41NM1"))
            self.assertEqual(db.wertpapier_finden(conn, "NL0000235190"), w["id"])
            self.assertEqual(len(db.fruehere_kennungen(conn, w["id"])), 1)
        conn.close()

    def test_zuordnung_uebertragen(self):
        pfad = Path(self.db_pfad).with_name("zuordnung.json")
        pp.zuordnung_uebertragen("ALT", "NEU", pfad)
        self.assertFalse(pfad.exists())
        pp.zuordnung_merken("ALT", "X", "X.DE", pfad)
        pp.zuordnung_uebertragen("ALT", "NEU", pfad)
        self.assertEqual(json.loads(pfad.read_text(encoding="utf-8")), {"ALT": "X.DE", "NEU": "X.DE"})

    def test_schreiben_behaelt_sparplaene(self):
        conn = db.connect(self.db_pfad)
        vwrl = db.wertpapier_anlegen(conn, "VWRL.AS", "Vanguard")
        fehlt = db.wertpapier_anlegen(conn, "NEU.DE", "Nicht in PP", isin="DE000NEU0001")
        p1 = db.sparplan_anlegen(conn, vwrl, 100, 23, "2024-01-01")
        p2 = db.sparplan_anlegen(conn, fehlt, 50, 1, "2024-01-01")
        db.sparplan_ueberspringen(conn, p1, "2024-01-23")
        pp.schreiben(conn, self.daten())
        plaene = {p["id"]: p for p in db.sparplaene(conn)}
        self.assertEqual(plaene[p1]["ticker"], "VWRL.AS")
        self.assertEqual(plaene[p2]["ticker"], "NEU.DE")  # ohne Buchungen wieder angelegt
        self.assertEqual(plaene[p2]["name"], "Nicht in PP")
        erledigt = conn.execute("SELECT COUNT(*) FROM sparplan_ausfuehrungen").fetchone()[0]
        self.assertEqual(erledigt, 1)
        self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        conn.close()

    def test_schreiben_bei_fehler_unveraendert(self):
        conn = db.connect(self.db_pfad)
        wp = db.wertpapier_anlegen(conn, "X.DE", "X")
        db.buchung_anlegen(conn, wp, db.KAUF, "2020-01-01", 100, stueck=1)
        daten = self.daten()
        daten["buchungen"].append({**daten["buchungen"][-1], "art": db.VERKAUF, "stueck": 1000.0,
                                   "datum": "2024-12-01"})
        with self.assertRaises(db.BuchungsFehler):
            pp.schreiben(conn, daten)
        self.assertEqual([b["ticker"] for b in db.buchungen(conn)], ["X.DE"])
        conn.close()

    def test_ticker_pruefen(self):
        d = self.daten()

        def suche(text):
            return {"VWRL.AS": [{"symbol": "VWRL.AS"}],
                    "NL0000235190": [{"symbol": "AIR.PA"}]}.get(text, [])

        hinweise = pp.ticker_pruefen(d["wertpapiere"], suche)
        self.assertEqual(d["wertpapiere"]["wp-airbus"]["ticker"], "AIR.PA")
        self.assertEqual(d["wertpapiere"]["wp-etf"]["ticker"], "VWRL.AS")
        self.assertEqual(len(hinweise), 1)

    def test_main_mit_sicherung(self):
        conn = db.connect(self.db_pfad)
        conn.close()
        rc = pp.main([str(self.xml), "--db", str(self.db_pfad), "--ja",
                      "--zuordnung", str(Path(self.tmp.name) / "fehlt.json")])
        self.assertEqual(rc, 0)
        self.assertEqual(len(list(self.db_pfad.parent.glob("depot.db.vor-import-*"))), 1)
        conn = db.connect(self.db_pfad)
        self.assertEqual(len(db.buchungen(conn)), 7)
        conn.close()


if __name__ == "__main__":
    unittest.main()
