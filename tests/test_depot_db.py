"""Tests für depot_db.py (SQLite-Datenhaltung und FIFO-Berechnung).

Aufruf aus dem Projektverzeichnis:
    python3 -m unittest discover -s tests
"""

import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import depot_db as db  # noqa: E402
from depot_db import DIVIDENDE, KAUF, VERKAUF, BuchungsFehler  # noqa: E402


class DepotTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config" / "depot.db"
        self.conn = db.connect(self.path)
        self.wp = db.wertpapier_anlegen(self.conn, "nvda", "NVIDIA  Corporation")

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def kauf(self, datum, stueck, betrag, gebuehren=0.0, steuern=0.0, wp=None):
        return db.buchung_anlegen(self.conn, wp or self.wp, KAUF, datum, betrag, stueck=stueck,
                                  gebuehren=gebuehren, steuern=steuern)

    def verkauf(self, datum, stueck, betrag, gebuehren=0.0, steuern=0.0):
        return db.buchung_anlegen(self.conn, self.wp, VERKAUF, datum, betrag, stueck=stueck,
                                  gebuehren=gebuehren, steuern=steuern)

    def position(self):
        return db.positionen_berechnen(db.buchungen(self.conn))[self.wp]


class TestSchema(DepotTestCase):
    def test_datei_und_version(self):
        self.assertTrue(self.path.exists())
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        self.assertEqual(version, db.SCHEMA_VERSION)

    def test_erneutes_oeffnen_behaelt_daten(self):
        self.kauf("2026-01-05", 10, 1000)
        self.conn.close()
        self.conn = db.connect(self.path)
        self.assertEqual(len(db.buchungen(self.conn)), 1)

    def test_migration_von_aelterer_version(self):
        """Eine DB mit Version 1 wird beim Öffnen auf den aktuellen Stand gebracht."""
        alt = Path(self.tmp.name) / "alt.db"
        conn = sqlite3.connect(alt)
        conn.executescript(db.MIGRATIONEN[0] + ";PRAGMA user_version = 1;")
        conn.execute("INSERT INTO wertpapiere (ticker, name, angelegt) VALUES ('X', 'X', 'heute')")
        conn.commit()
        conn.close()
        conn = db.connect(alt)
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
        papiere = db.wertpapiere(conn)
        self.assertEqual(len(papiere), 1)
        self.assertIn("wkn", papiere[0])   # Version 2: neue Spalte, alte Zeile bleibt
        self.assertIsNone(papiere[0]["wkn"])
        conn.close()

    def test_neuere_version_wird_abgelehnt(self):
        self.conn.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION + 1}")
        with self.assertRaises(RuntimeError):
            db.migrate(self.conn)


class TestSplit(DepotTestCase):
    def setUp(self):
        super().setUp()
        self.ul = db.wertpapier_anlegen(self.conn, "UNV0.DE", "Unilever")
        db.buchung_anlegen(self.conn, self.ul, db.KAUF, "2024-01-05", 1200, stueck=30)
        db.buchung_anlegen(self.conn, self.ul, db.KAUF, "2024-02-05", 725, stueck=14.5)

    def split(self, datum="2025-12-09", alt=9, neu=8):
        return db.buchung_anlegen(self.conn, self.ul, db.SPLIT, datum, split_alt=alt, split_neu=neu)

    def position(self):
        return db.positionen_berechnen(db.buchungen(self.conn, self.ul))[self.ul]

    def test_stueck_wie_bank_einstand_bleibt(self):
        self.split()
        p = self.position()
        self.assertAlmostEqual(p["stueck"], 39.55556, places=9)
        self.assertAlmostEqual(p["einstand"], 1925)
        # Der von der Bank ausgewiesene Bestand lässt sich ganz verkaufen
        db.buchung_anlegen(self.conn, self.ul, db.VERKAUF, "2025-12-10", 2000, stueck=39.55556)
        p = self.position()
        self.assertEqual(p["stueck"], 0)
        self.assertAlmostEqual(p["realisiert"], 75)

    def test_verkauf_danach_begrenzt_und_kauf_am_selben_tag(self):
        db.buchung_anlegen(self.conn, self.ul, db.KAUF, "2025-12-09", 50, stueck=1)
        self.split()
        self.assertAlmostEqual(self.position()["stueck"], 40.55556, places=9)
        with self.assertRaises(db.BuchungsFehler):
            db.buchung_anlegen(self.conn, self.ul, db.VERKAUF, "2025-12-10", 2000, stueck=44)

    def test_ungueltig(self):
        for kw in ({"alt": 0}, {"neu": 0}, {"neu": 9}, {"datum": "2024-01-05"}):
            with self.assertRaises(db.BuchungsFehler):
                self.split(**kw)
        self.split()
        with self.assertRaises(db.BuchungsFehler):
            self.split()

    def test_aendern_und_loeschen(self):
        bid = self.split(neu=4)
        db.buchung_aendern(self.conn, bid, split_neu=8.0)
        self.assertAlmostEqual(self.position()["stueck"], 39.55556, places=9)
        db.buchung_loeschen(self.conn, bid)
        self.assertAlmostEqual(self.position()["stueck"], 44.5)
        self.split(alt=1, neu=10)
        db.buchung_anlegen(self.conn, self.ul, db.VERKAUF, "2026-01-05", 2000, stueck=400)
        with self.assertRaises(db.BuchungsFehler):  # der Verkauf braucht den Split
            db.buchung_loeschen(self.conn, next(b["id"] for b in db.buchungen(self.conn, self.ul)
                                                if b["art"] == db.SPLIT))

    def test_faktor_nach(self):
        self.split()
        alle = db.buchungen(self.conn)
        self.assertAlmostEqual(db.split_faktor_nach(alle, self.ul, "2025-12-08"), 8 / 9)
        self.assertEqual(db.split_faktor_nach(alle, self.ul, "2025-12-09"), 1)

    def test_migration_behaelt_verweise_der_sparplaene(self):
        alt = Path(self.tmp.name) / "v5.db"
        conn = sqlite3.connect(alt)
        conn.executescript("".join(m + ";" for m in db.MIGRATIONEN[:5]) + "PRAGMA user_version = 5;")
        conn.executescript("""
            INSERT INTO wertpapiere (id, ticker, name, angelegt) VALUES (1, 'X', 'X', 'heute');
            INSERT INTO buchungen (id, wertpapier_id, art, datum, stueck, betrag, erfasst)
                VALUES (7, 1, 'Kauf', '2024-01-05', 2, 100, 'heute');
            INSERT INTO sparplaene (id, wertpapier_id, betrag, tag, start, angelegt)
                VALUES (1, 1, 100, 5, '2024-01-01', 'heute');
            INSERT INTO sparplan_ausfuehrungen (sparplan_id, soll_datum, status, buchung_id, erfasst)
                VALUES (1, '2024-01-05', 'gebucht', 7, 'heute');""")
        conn.close()
        conn = db.connect(alt)
        self.assertEqual([(b["id"], b["stueck"]) for b in db.buchungen(conn)], [(7, 2.0)])
        self.assertEqual(conn.execute("SELECT buchung_id FROM sparplan_ausfuehrungen").fetchone()[0], 7)
        self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        db.buchung_loeschen(conn, 7)  # Verweis zeigt auf die neue Tabelle
        self.assertIsNone(conn.execute("SELECT buchung_id FROM sparplan_ausfuehrungen").fetchone()[0])
        conn.close()


class TestWertpapiere(DepotTestCase):
    def test_isin_und_wkn_speichern(self):
        wp = db.wertpapier_anlegen(self.conn, "2gb.de", "2G Energy", "ETF",
                                   isin="de000a0hl8n9", wkn="a0hl8n")
        w = next(w for w in db.wertpapiere(self.conn) if w["id"] == wp)
        self.assertEqual((w["ticker"], w["isin"], w["wkn"]), ("2GB.DE", "DE000A0HL8N9", "A0HL8N"))

    def test_isin_wkn_werden_ergaenzt_nicht_ueberschrieben(self):
        wp = db.wertpapier_anlegen(self.conn, "SAP.DE", "SAP")
        self.assertEqual(db.wertpapier_anlegen(self.conn, "SAP.DE", "SAP", isin="DE0007164600",
                                               wkn="716460"), wp)
        self.assertEqual(db.wertpapier_anlegen(self.conn, "SAP.DE", "SAP", isin="XX0000000000",
                                               wkn=""), wp)
        w = next(w for w in db.wertpapiere(self.conn) if w["id"] == wp)
        self.assertEqual((w["isin"], w["wkn"]), ("DE0007164600", "716460"))

    def test_kennung_aendern_findet_neue_und_alte(self):
        wp = db.wertpapier_anlegen(self.conn, "UNV0.DE", "Unilever", isin="GB00B10RZP78", wkn="A0JNE2")
        self.assertIsNone(db.wertpapier_finden(self.conn, "GB00BVZK7T90", "A41NM1"))
        db.kennung_aendern(self.conn, wp, "gb00bvzk7t90", "a41nm1")
        for isin, wkn in (("GB00BVZK7T90", None), (None, "A41NM1"),
                          ("GB00B10RZP78", None), (None, "A0JNE2")):
            self.assertEqual(db.wertpapier_finden(self.conn, isin, wkn), wp)
        db.kennung_aendern(self.conn, wp, "GB00BVZK7T90", "A41NM1")  # nichts zu tun
        self.assertEqual(len(db.fruehere_kennungen(self.conn, wp)), 1)

    def test_kennung_aendern_nicht_doppelt_vergeben(self):
        a = db.wertpapier_anlegen(self.conn, "A.DE", "A", isin="DE0007164600")
        b = db.wertpapier_anlegen(self.conn, "B.DE", "B", isin="GB00B10RZP78")
        with self.assertRaises(db.BuchungsFehler):
            db.kennung_aendern(self.conn, b, "DE0007164600")
        self.assertEqual(db.wertpapier_finden(self.conn, "DE0007164600"), a)
        self.assertEqual(db.fruehere_kennungen(self.conn, b), [])

    def test_ticker_und_name_normalisiert(self):
        wp = db.wertpapiere(self.conn)[0]
        self.assertEqual(wp["ticker"], "NVDA")
        self.assertEqual(wp["name"], "NVIDIA Corporation")

    def test_doppelt_anlegen_liefert_gleiche_id(self):
        self.assertEqual(db.wertpapier_anlegen(self.conn, "NVDA", "x"), self.wp)

    def test_loeschen_mit_buchungen_verboten(self):
        self.kauf("2026-01-05", 1, 100)
        with self.assertRaises(BuchungsFehler):
            db.wertpapier_loeschen(self.conn, self.wp)

    def test_loeschen_ohne_buchungen(self):
        db.wertpapier_loeschen(self.conn, self.wp)
        self.assertEqual(db.wertpapiere(self.conn), [])


class TestTickerAendern(DepotTestCase):
    def test_ticker_aendern_behaelt_buchungen(self):
        self.kauf("2024-01-02", 1, 100)
        alt = db.ticker_aendern(self.conn, self.wp, " nvd.de ")
        self.assertEqual(alt, "NVDA")
        self.assertEqual([b["ticker"] for b in db.buchungen(self.conn)], ["NVD.DE"])

    def test_ticker_schon_vergeben(self):
        db.wertpapier_anlegen(self.conn, "AAPL", "Apple")
        with self.assertRaises(BuchungsFehler):
            db.ticker_aendern(self.conn, self.wp, "aapl")
        with self.assertRaises(BuchungsFehler):
            db.ticker_aendern(self.conn, self.wp, "  ")


class TestBuchungen(DepotTestCase):
    def test_verkauf_ueber_bestand_abgelehnt(self):
        self.kauf("2026-01-05", 10, 1000)
        with self.assertRaises(BuchungsFehler):
            self.verkauf("2026-02-01", 11, 1500)

    def test_verkauf_vor_kauf_abgelehnt(self):
        self.kauf("2026-03-01", 10, 1000)
        with self.assertRaises(BuchungsFehler):
            self.verkauf("2026-02-01", 5, 600)

    def test_kauf_und_verkauf_am_selben_tag(self):
        self.kauf("2026-03-01", 10, 1000)
        self.verkauf("2026-03-01", 10, 1100)
        self.assertEqual(self.position()["stueck"], 0.0)

    def test_kauf_loeschen_der_verkauf_deckt_abgelehnt(self):
        k = self.kauf("2026-01-05", 10, 1000)
        self.verkauf("2026-02-01", 10, 1200)
        with self.assertRaises(BuchungsFehler):
            db.buchung_loeschen(self.conn, k)

    def test_aendern_prueft_bestand(self):
        self.kauf("2026-01-05", 10, 1000)
        v = self.verkauf("2026-02-01", 5, 600)
        with self.assertRaises(BuchungsFehler):
            db.buchung_aendern(self.conn, v, stueck=20)
        db.buchung_aendern(self.conn, v, stueck=8, betrag=960)
        self.assertAlmostEqual(self.position()["stueck"], 2.0)

    def test_zukunft_abgelehnt(self):
        with self.assertRaises(BuchungsFehler):
            self.kauf(date.today() + timedelta(days=1), 1, 100)

    def test_dividende_abzuege_hoeher_als_brutto(self):
        self.kauf("2026-01-05", 10, 1000)
        with self.assertRaises(BuchungsFehler):
            db.buchung_anlegen(self.conn, self.wp, DIVIDENDE, "2026-03-01", 10, steuern=8,
                               quellensteuer=3)

    def test_negativer_betrag_abgelehnt(self):
        with self.assertRaises(BuchungsFehler):
            self.kauf("2026-01-05", 10, -1)

    def test_bruchstuecke(self):
        self.kauf("2026-01-05", 0.123456, 25)
        self.assertAlmostEqual(self.position()["stueck"], 0.123456)


class TestFIFO(DepotTestCase):
    def test_einstand_mit_nebenkosten(self):
        self.kauf("2026-01-05", 10, 1000, gebuehren=5)
        p = self.position()
        self.assertEqual(p["stueck"], 10)
        self.assertAlmostEqual(p["einstand"], 1005)

    def test_fifo_teilverkauf(self):
        self.kauf("2026-01-05", 10, 1000)   # 100 je Stück
        self.kauf("2026-02-05", 10, 2000)   # 200 je Stück
        self.verkauf("2026-03-05", 15, 3000, gebuehren=10)
        p = self.position()
        # verkauft: 10 x 100 + 5 x 200 = 2000 Einstand; Erlös 3000 - 10 = 2990
        self.assertAlmostEqual(p["realisiert"], 990)
        self.assertAlmostEqual(p["stueck"], 5)
        self.assertAlmostEqual(p["einstand"], 1000)

    def test_steuern_beim_verkauf_getrennt(self):
        self.kauf("2026-01-05", 10, 1000)
        self.verkauf("2026-03-05", 10, 1500, steuern=131.88)
        p = self.position()
        self.assertAlmostEqual(p["realisiert"], 500)
        self.assertAlmostEqual(p["steuern"], 131.88)

    def test_dividenden_bleiben_nach_komplettverkauf(self):
        self.kauf("2026-01-05", 10, 1000)
        db.buchung_anlegen(self.conn, self.wp, DIVIDENDE, "2026-02-01", 20, stueck=10,
                           quellensteuer=3, steuern=2.5)
        self.verkauf("2026-03-05", 10, 1100)
        p = self.position()
        self.assertEqual(p["stueck"], 0.0)
        self.assertEqual(p["einstand"], 0.0)
        self.assertAlmostEqual(p["dividenden_brutto"], 20)
        self.assertAlmostEqual(p["dividenden_netto"], 14.5)
        self.assertAlmostEqual(p["quellensteuer"], 3)
        self.assertEqual(len(db.wertpapiere(self.conn)), 1)

    def test_mehrere_wertpapiere_getrennt(self):
        sap = db.wertpapier_anlegen(self.conn, "SAP.DE", "SAP")
        self.kauf("2026-01-05", 10, 1000)
        self.kauf("2026-01-05", 2, 400, wp=sap)
        pos = db.positionen_berechnen(db.buchungen(self.conn))
        self.assertEqual(pos[self.wp]["stueck"], 10)
        self.assertEqual(pos[sap]["stueck"], 2)


class TestErtraegeUndKosten(DepotTestCase):
    def setUp(self):
        super().setUp()
        self.sap = db.wertpapier_anlegen(self.conn, "SAP.DE", "SAP")
        self.kauf("2024-01-05", 10, 1000, gebuehren=5)
        db.buchung_anlegen(self.conn, self.wp, DIVIDENDE, "2024-05-02", 20, quellensteuer=3,
                           steuern=2.5)
        self.kauf("2024-06-01", 4, 600, wp=self.sap)
        db.buchung_anlegen(self.conn, self.sap, DIVIDENDE, "2025-05-10", 8, steuern=2,
                           gebuehren=0.5)
        self.verkauf("2025-07-01", 10, 1500, gebuehren=7, steuern=131.88)
        self.alle = db.buchungen(self.conn)

    def test_nach_jahr(self):
        e = db.ertraege_und_kosten(self.alle)
        self.assertEqual(sorted(e), [2024, 2025])
        self.assertAlmostEqual(e[2024]["dividenden_brutto"], 20)
        self.assertAlmostEqual(e[2024]["steuern_dividenden"], 5.5)
        self.assertAlmostEqual(e[2024]["dividenden_netto"], 14.5)
        self.assertAlmostEqual(e[2024]["gebuehren_handel"], 5)
        self.assertAlmostEqual(e[2025]["gebuehren_dividenden"], 0.5)
        self.assertAlmostEqual(e[2025]["dividenden_netto"], 5.5)
        self.assertAlmostEqual(e[2025]["gebuehren_handel"], 7)
        self.assertAlmostEqual(e[2025]["steuern_handel"], 131.88)

    def test_nach_wertpapier_und_monat_eines_jahres(self):
        e = db.ertraege_und_kosten(self.alle, "wertpapier", jahr=2025)
        self.assertAlmostEqual(e[self.sap]["dividenden_brutto"], 8)
        self.assertAlmostEqual(e[self.wp]["dividenden_brutto"], 0)
        self.assertAlmostEqual(e[self.wp]["steuern_handel"], 131.88)
        m = db.ertraege_und_kosten(self.alle, "monat", jahr=2024)
        self.assertEqual(sorted(m), [1, 5, 6])
        self.assertAlmostEqual(m[5]["dividenden_brutto"], 20)


if __name__ == "__main__":
    unittest.main()


class TestDividendeAufteilen(unittest.TestCase):
    def test_netto_ergibt_steuern(self):
        self.assertEqual(db.dividende_aufteilen(100, netto=60, quellensteuer=15), (60.0, 25.0))

    def test_steuern_ergeben_netto(self):
        self.assertEqual(db.dividende_aufteilen(100, steuern=21.1, quellensteuer=15, gebuehren=1),
                         (62.9, 21.1))

    def test_netto_zu_hoch_ergibt_keine_negativen_steuern(self):
        self.assertEqual(db.dividende_aufteilen(100, netto=120), (120.0, 0.0))


class TestSparplaene(DepotTestCase):
    def test_termine_monatlich_am_23(self):
        p = {"tag": 23, "intervall": 1, "start": "2026-01-24", "ende": None, "aktiv": 1}
        termine = db.sparplan_termine(p, "2026-04-30")
        self.assertEqual([t.isoformat() for t in termine], ["2026-02-23", "2026-03-23", "2026-04-23"])

    def test_termine_am_31_und_vierteljaehrlich(self):
        p = {"tag": 31, "intervall": 3, "start": "2026-01-01", "ende": "2026-12-31", "aktiv": 1}
        termine = db.sparplan_termine(p, "2027-12-31")
        self.assertEqual([t.isoformat() for t in termine],
                         ["2026-01-31", "2026-04-30", "2026-07-31", "2026-10-31"])

    def test_start_am_ausfuehrungstag_zaehlt(self):
        p = {"tag": 1, "intervall": 1, "start": "2026-03-01", "ende": None, "aktiv": 1}
        self.assertEqual(db.sparplan_termine(p, "2026-03-01")[0].isoformat(), "2026-03-01")
        self.assertEqual(db.naechster_termin(p, "2026-03-01").isoformat(), "2026-04-01")

    def test_faellig_buchen_und_ueberspringen(self):
        heute = date.today()
        start = heute - timedelta(days=70)
        pid = db.sparplan_anlegen(self.conn, self.wp, 100, start.day, start, gebuehren=1)
        faellig = db.faellige_ausfuehrungen(self.conn)
        self.assertGreaterEqual(len(faellig), 2)
        self.assertEqual(faellig[0]["soll_datum"], start.isoformat())
        erste, zweite = faellig[0], faellig[1]
        bid = db.sparplan_ausfuehren(self.conn, pid, erste["soll_datum"], erste["soll_datum"],
                                     stueck=0.5, betrag=100, gebuehren=1)
        b = db.buchungen(self.conn)[0]
        self.assertEqual((b["id"], b["art"], b["notiz"]), (bid, KAUF, db.SPARPLAN_NOTIZ))
        self.assertAlmostEqual(self.position()["einstand"], 101)
        db.sparplan_ueberspringen(self.conn, pid, zweite["soll_datum"])
        rest = [f["soll_datum"] for f in db.faellige_ausfuehrungen(self.conn)]
        self.assertNotIn(erste["soll_datum"], rest)
        self.assertNotIn(zweite["soll_datum"], rest)
        self.assertEqual(db.sparplaene(self.conn)[0]["gebucht"], 1)
        with self.assertRaises(BuchungsFehler):
            db.sparplan_ausfuehren(self.conn, pid, erste["soll_datum"], erste["soll_datum"],
                                   stueck=1, betrag=100)

    def test_fehlerhafte_buchung_wird_nicht_als_erledigt_markiert(self):
        pid = db.sparplan_anlegen(self.conn, self.wp, 100, 1, date.today() - timedelta(days=40))
        soll = db.faellige_ausfuehrungen(self.conn)[0]["soll_datum"]
        with self.assertRaises(BuchungsFehler):
            db.sparplan_ausfuehren(self.conn, pid, soll, soll, stueck=0, betrag=100)
        self.assertEqual(db.faellige_ausfuehrungen(self.conn)[0]["soll_datum"], soll)
        self.assertEqual(db.buchungen(self.conn), [])

    def test_pausieren_und_fortsetzen(self):
        heute = date.today()
        pid = db.sparplan_anlegen(self.conn, self.wp, 100, 1, heute - timedelta(days=100))
        db.sparplan_aktiv_setzen(self.conn, pid, False)
        self.assertEqual(db.faellige_ausfuehrungen(self.conn), [])
        db.sparplan_aktiv_setzen(self.conn, pid, True)
        # Termine aus der Pause werden nicht nachgeholt
        self.assertTrue(all(f["soll_datum"] >= heute.isoformat()
                            for f in db.faellige_ausfuehrungen(self.conn)))
        self.assertEqual(db.sparplaene(self.conn)[0]["start"], heute.isoformat())

    def test_aendern_und_pruefen(self):
        pid = db.sparplan_anlegen(self.conn, self.wp, 100, 23, "2026-01-01")
        db.sparplan_aendern(self.conn, pid, betrag=150, tag=1)
        p = db.sparplaene(self.conn)[0]
        self.assertEqual((p["betrag"], p["tag"]), (150, 1))
        with self.assertRaises(BuchungsFehler):
            db.sparplan_aendern(self.conn, pid, betrag=0)
        with self.assertRaises(BuchungsFehler):
            db.sparplan_anlegen(self.conn, self.wp, 100, 32, "2026-01-01")
        with self.assertRaises(BuchungsFehler):
            db.sparplan_anlegen(self.conn, self.wp, 100, 1, "2026-01-01", ende="2025-01-01")

    def test_loeschen_behaelt_buchungen_und_schuetzt_wertpapier(self):
        pid = db.sparplan_anlegen(self.conn, self.wp, 100, 1, date.today() - timedelta(days=40))
        soll = db.faellige_ausfuehrungen(self.conn)[0]["soll_datum"]
        db.sparplan_ausfuehren(self.conn, pid, soll, soll, stueck=1, betrag=100)
        anderes = db.wertpapier_anlegen(self.conn, "X", "X")
        db.sparplan_anlegen(self.conn, anderes, 10, 1, "2026-01-01")
        with self.assertRaises(BuchungsFehler):
            db.wertpapier_loeschen(self.conn, anderes)
        db.sparplan_loeschen(self.conn, pid)
        self.assertEqual(len(db.buchungen(self.conn)), 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sparplan_ausfuehrungen")
                         .fetchone()[0], 0)
