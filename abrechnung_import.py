"""Liest Abrechnungen der Bank (PDF) und macht daraus Buchungsvorschläge.

Aufbau, damit später weitere Banken und Buchungsarten dazukommen können:

* ``pdf_text`` holt den Text aus der PDF (pypdf).
* ``LESER`` ist eine Liste von (Bank, Buchungsart, Erkennung, Lesefunktion).
  Die erste Erkennung, die auf den Text passt, liest die Abrechnung.
* Jede Lesefunktion gibt eine ``Abrechnung`` zurück. Die Felder heißen wie in
  ``depot_db.buchung_anlegen`` (datum, stueck, betrag, gebuehren, steuern,
  quellensteuer, notiz), alle Beträge in Euro.

Bisher: ING Dividenden-/Ertragsgutschrift, Kauf (auch aus Sparplan) und Verkauf.
"""

import io
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from depot_db import DIVIDENDE, KAUF, VERKAUF


class AbrechnungsFehler(ValueError):
    """Die PDF konnte nicht gelesen werden; Text ist für den Benutzer gedacht."""


class NichtUnterstuetzt(AbrechnungsFehler):
    """Bank oder Buchungsart wird (noch) nicht unterstützt."""


@dataclass
class Abrechnung:
    bank: str
    art: str
    datum: date
    betrag: float                 # Dividende brutto bzw. Kurswert, in EUR
    isin: str | None = None
    wkn: str | None = None
    name: str | None = None
    stueck: float | None = None
    gebuehren: float = 0.0
    steuern: float = 0.0
    quellensteuer: float = 0.0
    netto: float | None = None    # Gutschrift (Kauf: Belastung) laut Abrechnung, zur Kontrolle
    notiz: str = ""
    hinweise: list[str] = field(default_factory=list)

    def buchungswerte(self):
        """Felder für depot_db.buchung_anlegen bzw. das Formular."""
        return {"datum": self.datum.isoformat(), "stueck": self.stueck, "betrag": self.betrag,
                "gebuehren": self.gebuehren, "steuern": self.steuern,
                "quellensteuer": self.quellensteuer, "notiz": self.notiz}


# ---------------------------------------------------------------------------
# Hilfen
# ---------------------------------------------------------------------------

_ZAHL = r"-?\d{1,3}(?:\.\d{3})*(?:,\d+)?"


def pdf_text(daten):
    """Text aller Seiten einer PDF (bytes oder Datei-Objekt)."""
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as exc:
        raise AbrechnungsFehler("Zum Lesen von PDFs fehlt das Paket „pypdf“. Bitte im Projektordner "
                                "„pip install -r requirements.txt“ ausführen und Streamlit neu "
                                "starten.") from exc

    if isinstance(daten, (bytes, bytearray)):
        daten = io.BytesIO(daten)
    # pypdf meldet bei den ING-Schriften fehlendes fontTools; der Text ist trotzdem korrekt
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        seiten = PdfReader(daten).pages
        return "\n".join(s.extract_text() or "" for s in seiten)
    except (PdfReadError, ValueError, OSError) as exc:
        raise AbrechnungsFehler(f"Die Datei ist keine lesbare PDF ({exc}).") from exc


def zahl(text):
    """Deutsche Zahl '1.234,56' -> 1234.56"""
    return float(text.replace(".", "").replace(",", "."))


def _datum(text):
    return datetime.strptime(text, "%d.%m.%Y").date()


def _suche(muster, text, flags=re.MULTILINE):
    return re.search(muster, text, flags)


def _pflicht(muster, text, was):
    m = _suche(muster, text)
    if not m:
        raise AbrechnungsFehler(f"In der Abrechnung wurde „{was}“ nicht gefunden.")
    return m


def _eur(x):
    return f"{x:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


# Wörter, die nichts über das Unternehmen sagen (Rechtsform, Aktiengattung)
_NAMENSZUSATZ = {"plc", "inc", "corp", "corporation", "ag", "se", "sa", "nv", "co", "kgaa", "ltd",
                 "limited", "the", "ls", "dl", "eo", "sf", "on", "registered", "shares"}


def _namensteile(name):
    woerter = re.findall(r"\w+", str(name or "").replace(".", "").lower())
    return {w for w in woerter if w not in _NAMENSZUSATZ and not w.isdigit()}


def wertpapier_vorschlagen(papiere, name):
    """Schlägt zu einem Namen aus der Abrechnung ein Wertpapier aus dem Depot vor.

    Für den Fall, dass sich ISIN und WKN geändert haben. Die Wörter des kürzeren
    Namens müssen alle im längeren vorkommen. Rückgabe: id, oder None, wenn
    nichts oder mehr als ein Wertpapier passt.
    """
    gesucht = _namensteile(name)
    treffer = []
    for w in papiere:
        teile = _namensteile(w["name"])
        if teile and gesucht and (teile <= gesucht or gesucht <= teile):
            treffer.append(w["id"])
    return treffer[0] if len(treffer) == 1 else None


# ---------------------------------------------------------------------------
# ING
# ---------------------------------------------------------------------------

def _ist_ing(text):
    return "ING-DiBa" in text or "www.ing.de" in text


def _ing_wertpapier(text):
    """ISIN, WKN und Name aus dem Kopf der Abrechnung."""
    m = _pflicht(r"ISIN \(WKN\)\s+([A-Z]{2}[A-Z0-9]{9}\d)\s+\(([A-Z0-9]{6})\)", text, "ISIN (WKN)")
    name = _suche(r"^Wertpapierbezeichnung\s+(.+)$", text)
    return m.group(1), m.group(2), name.group(1).strip() if name else None


def _ing_steuern(text):
    """Summe von Kapitalertragsteuer, Solidaritätszuschlag und Kirchensteuer in EUR."""
    summe = 0.0
    for wort in ("Kapitalertragsteuer", "Solidaritätszuschlag", "Kirchensteuer"):
        for m in re.finditer(rf"^{wort}\b.*?EUR\s+({_ZAHL})\s*$", text, re.MULTILINE):
            summe += zahl(m.group(1))
    return round(summe, 2)


def _ing_dividende(text):
    isin, wkn, name = _ing_wertpapier(text)
    hinweise = []

    stueck = _suche(rf"^Nominale\s+({_ZAHL})\s+Stück", text)
    stueck = zahl(stueck.group(1)) if stueck else None

    # Buchungsdatum = Zahltag (Gutschrift), sonst Valuta
    m = _suche(r"^Zahltag\s+(\d{2}\.\d{2}\.\d{4})", text) or _suche(r"^Valuta\s+(\d{2}\.\d{2}\.\d{4})", text)
    if not m:
        raise AbrechnungsFehler("In der Abrechnung wurde kein Zahltag gefunden.")
    datum = _datum(m.group(1))

    m = _pflicht(rf"^Gesamtbetrag zu Ihren (Gunsten|Lasten)\s+EUR\s+({_ZAHL})", text,
                 "Gesamtbetrag zu Ihren Gunsten")
    netto = zahl(m.group(2)) * (1 if m.group(1) == "Gunsten" else -1)

    brutto_m = _pflicht(rf"^Brutto\s+([A-Z]{{3}})\s+({_ZAHL})", text, "Brutto")
    waehrung, brutto_fw = brutto_m.group(1), zahl(brutto_m.group(2))
    devisen = _suche(rf"^Umg\. z\. Dev\.-Kurs \(({_ZAHL})\)\s+EUR\s+({_ZAHL})", text)

    # Quellensteuer: "QuSt 15,00 % (EUR 0,31) USD 0,33" oder "QuSt 15,00 % EUR 0,33"
    qst = 0.0
    m = _suche(rf"^QuSt\b.*?\(EUR\s+({_ZAHL})\)", text)
    if m:
        qst = zahl(m.group(1))
    else:
        m = _suche(rf"^QuSt\b.*?([A-Z]{{3}})\s+({_ZAHL})\s*$", text)
        if m and m.group(1) == "EUR":
            qst = zahl(m.group(2))
        elif m and devisen:
            qst = round(zahl(m.group(2)) / zahl(devisen.group(1)), 2)
    steuern = _ing_steuern(text)

    # Brutto in Euro: bei Fremdwährung der umgerechnete Betrag nach Quellensteuer plus
    # Quellensteuer in Euro. So passt es auf den Cent zur Gutschrift der Bank.
    if waehrung == "EUR":
        brutto = brutto_fw
    elif devisen:
        brutto = round(zahl(devisen.group(2)) + qst, 2)
        hinweise.append(f"Brutto {brutto_m.group(2)} {waehrung} zum Devisenkurs {devisen.group(1)} "
                        "in Euro umgerechnet.")
    else:
        raise AbrechnungsFehler(f"Brutto ist in {waehrung}, aber es wurde kein Devisenkurs gefunden.")

    # Was zwischen Brutto und Gutschrift sonst noch fehlt, sind Gebühren (z. B. fremde Spesen)
    rest = round(brutto - qst - steuern - netto, 2)
    gebuehren = 0.0
    if rest > 0.005:
        gebuehren = rest
        hinweise.append(f"Differenz von {_eur(rest)} zur Gutschrift als Gebühren übernommen.")
    elif rest < -0.005:
        hinweise.append(f"Brutto minus Abzüge ist {_eur(-rest)} kleiner als die Gutschrift. "
                        "Bitte Beträge prüfen.")

    abr_datum = _suche(r"^Datum:\s+(\d{2}\.\d{2}\.\d{4})", text)
    notiz = "Import ING-Abrechnung" + (f" vom {abr_datum.group(1)}" if abr_datum else "")
    return Abrechnung(bank="ING", art=DIVIDENDE, datum=datum, betrag=round(brutto, 2), isin=isin,
                      wkn=wkn, name=name, stueck=stueck, gebuehren=gebuehren, steuern=steuern,
                      quellensteuer=round(qst, 2), netto=netto, notiz=notiz, hinweise=hinweise)


def _ing_handel(text, art):
    """Kauf oder Verkauf. Gebühren sind immer die Differenz zum Endbetrag.

    So stimmt die Belastung bzw. Gutschrift auf den Cent, egal wie die einzelnen
    Entgelte (Provision, Handelsplatz, Rabatt, Börsensteuer) heißen.
    """
    isin, wkn, name = _ing_wertpapier(text)
    hinweise = []

    m = _pflicht(rf"^Nominale\s+(?:Stück\s+({_ZAHL})|({_ZAHL})\s+Stück)\s*$", text, "Nominale (Stück)")
    stueck = zahl(m.group(1) or m.group(2))

    m = _pflicht(r"^(?:Ausführungstag|Schlusstag)\b.*?(\d{2}\.\d{2}\.\d{4})", text, "Ausführungstag")
    datum = _datum(m.group(1))

    m = _pflicht(rf"^(?:Endbetrag|Gesamtbetrag) zu Ihren (Gunsten|Lasten)\s+EUR\s+({_ZAHL})\s*$", text,
                 "Endbetrag zu Ihren Gunsten/Lasten")
    endbetrag = zahl(m.group(2)) * (1 if (m.group(1) == "Lasten") == (art == KAUF) else -1)

    m = _pflicht(rf"^Kurswert\s+([A-Z]{{3}})\s+({_ZAHL})\s*$", text, "Kurswert")
    waehrung, kurswert = m.group(1), zahl(m.group(2))
    if waehrung != "EUR":
        devisen = _suche(rf"^Umg\. z\. Dev\.-Kurs \(({_ZAHL})\)\s+EUR\s+({_ZAHL})\s*$", text)
        if not devisen:
            raise AbrechnungsFehler(f"Der Kurswert ist in {waehrung}, aber es wurde kein "
                                    "Devisenkurs gefunden.")
        hinweise.append(f"Kurswert {m.group(2)} {waehrung} zum Devisenkurs {devisen.group(1)} "
                        "in Euro umgerechnet.")
        kurswert = zahl(devisen.group(2))
    else:
        # Gegenprobe, falls eine Zeile anders aufgebaut ist als erwartet
        k = _suche(rf"^Kurs\s+(?:EUR\s+({_ZAHL})|({_ZAHL})\s+EUR)\s*$", text)
        if k and abs(stueck * zahl(k.group(1) or k.group(2)) - kurswert) > max(0.05, kurswert * 0.005):
            hinweise.append("Stück × Kurs passt nicht zum Kurswert. Bitte Stückzahl und Beträge prüfen.")

    steuern = _ing_steuern(text) if art == VERKAUF else 0.0
    rest = round(endbetrag - kurswert if art == KAUF else kurswert - steuern - endbetrag, 2)
    gebuehren = 0.0
    if rest > 0.005:
        gebuehren = rest
        hinweise.append(f"Gebühren {_eur(rest)} = Differenz zwischen Kurswert und Endbetrag"
                        + (" (nach Steuern)." if steuern else "."))
    elif rest < -0.005 and art == KAUF:
        # Rabatt höher als die Gebühren: Gebühren können nicht negativ sein
        hinweise.append(f"Die Belastung ist {_eur(-rest)} kleiner als der Kurswert (Rabatt). "
                        "Als Kurswert wurde die Belastung übernommen.")
        kurswert = endbetrag
    elif rest < -0.005:
        hinweise.append(f"Kurswert minus Steuern ist {_eur(-rest)} kleiner als die Gutschrift. "
                        "Bitte Beträge prüfen.")

    abr_datum = _suche(r"^Datum:\s+(\d{2}\.\d{2}\.\d{4})", text)
    notiz = "Import ING-Abrechnung" + (f" vom {abr_datum.group(1)}" if abr_datum else "")
    return Abrechnung(bank="ING", art=art, datum=datum, betrag=round(kurswert, 2), isin=isin,
                      wkn=wkn, name=name, stueck=stueck, gebuehren=gebuehren, steuern=steuern,
                      netto=endbetrag, notiz=notiz, hinweise=hinweise)


_ING_DIVIDENDE = re.compile(r"^(Dividendengutschrift|Ertragsgutschrift|Ausschüttung|Zinsgutschrift)\b",
                            re.MULTILINE)

# (Bank, Buchungsart, Erkennung(text) -> bool, Lesefunktion(text) -> Abrechnung)
LESER = [
    ("ING", DIVIDENDE, lambda t: _ist_ing(t) and bool(_ING_DIVIDENDE.search(t)), _ing_dividende),
    ("ING", KAUF, lambda t: _ist_ing(t) and bool(re.search(r"^Wertpapierabrechnung\s+Kauf\b", t, re.M)),
     lambda t: _ing_handel(t, KAUF)),
    ("ING", VERKAUF, lambda t: _ist_ing(t) and bool(re.search(r"^Wertpapierabrechnung\s+Verkauf\b", t, re.M)),
     lambda t: _ing_handel(t, VERKAUF)),
]


def abrechnung_lesen(text, art=None):
    """Erkennt Bank und Buchungsart und liest die Abrechnung.

    art: erwartete Buchungsart (z. B. DIVIDENDE). Passt die PDF nicht dazu,
    gibt es einen Fehler mit verständlichem Text.
    """
    for bank, leser_art, erkennt, lesen in LESER:
        if erkennt(text):
            if art and leser_art != art:
                raise AbrechnungsFehler(f"Das ist eine {leser_art}-Abrechnung der {bank}, "
                                        f"gewählt ist aber „{art}“.")
            return lesen(text)
    if _ist_ing(text):
        raise NichtUnterstuetzt("Diese ING-Abrechnung wurde nicht erkannt. Unterstützt werden "
                                "bisher Käufe, Verkäufe, Dividenden- und Ertragsgutschriften.")
    if not text.strip():
        raise AbrechnungsFehler("Die PDF enthält keinen Text (eingescannt?). Sie kann nicht gelesen werden.")
    raise NichtUnterstuetzt("Abrechnungen dieser Bank werden noch nicht unterstützt. Bisher: ING.")


def pdf_lesen(daten, art=None):
    """PDF (bytes oder Datei-Objekt) -> Abrechnung."""
    return abrechnung_lesen(pdf_text(daten), art=art)
