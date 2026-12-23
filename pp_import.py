"""Übernimmt die Buchungen aus Portfolio Performance (PP) in "Mein Depot".

Aufruf aus dem Projektverzeichnis:

    python3 pp_import.py PFAD/zur/datei.xml

Gelesen wird die PP-Datei im XML-Format (in PP: Datei > Speichern unter > XML).
Das Skript

  * führt alle Depots aus PP zu einem Depot zusammen; Umbuchungen zwischen den
    PP-Depots werden weggelassen, weil sie am Gesamtbestand nichts ändern,
  * übernimmt alle Wertpapiere mit allen ihren Käufen, Verkäufen und
    Dividenden, auch komplett verkaufte (sie erscheinen im Dashboard unter
    "Geschlossene Positionen"),
  * zeigt zuerst eine Vorschau und schreibt erst nach Bestätigung,
  * sichert vorher die Datenbank (config/depot.db.vor-import-DATUM-UHRZEIT),
  * ersetzt alle bisherigen Buchungen in "Mein Depot" durch die aus PP.
    PP ist damit die Quelle; ein erneuter Import bringt das Dashboard wieder
    auf den Stand der PP-Datei.

Kontobuchungen ohne Wertpapier (Einlagen, Entnahmen, Zinsen, Kontogebühren)
kennt das Dashboard nicht, sie werden übersprungen und am Ende aufgelistet.

Ticker: Genommen wird das Ticker-Symbol aus PP. Mit --pruefen wird jeder Ticker
bei Yahoo nachgeschlagen; passt er nicht, wird über die ISIN gesucht. Eigene
Zuordnungen stehen in config/pp_ticker.json, z. B. {"NL0000235190": "AIR.DE"}
(Schlüssel ISIN oder, ohne ISIN, der Ticker aus PP). Sie haben immer Vorrang.
Ändert man einen Ticker in "Mein Depot", wird er dort automatisch eingetragen.
"""

import argparse
import json
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import depot_db as db

ZUORDNUNG_DATEI = Path(__file__).parent / "config" / "pp_ticker.json"

# PP speichert Beträge in Hundertsteln und Stückzahlen in 10^-8
BETRAG_FAKTOR = 100
STUECK_FAKTOR = 100_000_000

_ETF_WOERTER = re.compile(r"\b(ETF|UCITS|ISHARES|ISHS|ISHSV|ISHSIV|ISHSVII|VANG|VANGUARD|XTRACKERS|"
                          r"XTR|AMUNDI|AM|LYXOR|SPDR|INVESCO|WISDOMTREE|COINSHARES|VANECK|ETC)\b")

# Einordnung der PP-Buchungsarten
_DEPOT_ZUGANG = {"BUY": db.KAUF, "DELIVERY_INBOUND": db.KAUF}
_DEPOT_ABGANG = {"SELL": db.VERKAUF, "DELIVERY_OUTBOUND": db.VERKAUF}
_UMBUCHUNG = {"TRANSFER_IN", "TRANSFER_OUT"}

_PP_ARTEN_DE = {
    "DEPOSIT": "Einlage", "REMOVAL": "Entnahme", "INTEREST": "Zinsen",
    "INTEREST_CHARGE": "Zinsbelastung", "FEES": "Gebühren", "FEES_REFUND": "Gebührenerstattung",
    "TAXES": "Steuern", "TAX_REFUND": "Steuerrückerstattung", "TRANSFER_IN": "Umbuchung (Eingang)",
    "TRANSFER_OUT": "Umbuchung (Ausgang)", "DIVIDENDS": "Dividende", "BUY": "Kauf", "SELL": "Verkauf",
    "DELIVERY_INBOUND": "Einlieferung", "DELIVERY_OUTBOUND": "Auslieferung",
}


class ImportFehler(Exception):
    """Die PP-Datei lässt sich nicht (vollständig) übernehmen."""


# ---------------------------------------------------------------------------
# PP-Datei lesen
# ---------------------------------------------------------------------------

class _XStreamDatei:
    """Liest eine PP-XML-Datei und löst die XStream-Verweise auf.

    PP speichert jedes Objekt nur einmal; weitere Vorkommen sind Verweise,
    entweder als relativer Pfad (reference="../../securities/security[3]")
    oder, bei neueren Dateien, über eine id (id="12" ... reference="12").
    """

    def __init__(self, pfad):
        pfad = Path(pfad)
        with open(pfad, "rb") as f:
            anfang = f.read(64)
        if not anfang.lstrip().startswith(b"<"):
            raise ImportFehler(
                f"{pfad.name} ist keine XML-Datei. Bitte in Portfolio Performance über "
                "Datei > Speichern unter > XML speichern (ohne Verschlüsselung).")
        try:
            self.root = ET.parse(pfad).getroot()
        except ET.ParseError as exc:
            raise ImportFehler(f"{pfad.name} lässt sich nicht lesen: {exc}") from exc
        if self.root.tag != "client":
            raise ImportFehler(f"{pfad.name} ist keine Portfolio-Performance-Datei.")
        self.eltern = {kind: el for el in self.root.iter() for kind in el}
        self.ids = {el.get("id"): el for el in self.root.iter() if el.get("id") is not None}

    def aufloesen(self, el):
        ref = el.get("reference")
        if ref is None:
            return el
        if ref in self.ids:
            return self.ids[ref]
        ziel = el
        for schritt in ref.split("/"):
            if schritt == "..":
                ziel = self.eltern[ziel]
                continue
            m = re.fullmatch(r"([\w.-]+)(?:\[(\d+)\])?", schritt)
            if not m:
                raise ImportFehler(f"Unbekannter Verweis in der PP-Datei: {ref}")
            kinder = [k for k in ziel if k.tag == m.group(1)]
            ziel = kinder[int(m.group(2) or 1) - 1]
        return ziel


def _betrag(text):
    return int(text) / BETRAG_FAKTOR


def _einheiten(tx):
    """Summe der Gebühren und Steuern einer PP-Buchung (in der Buchungswährung)."""
    summe = {"FEE": 0.0, "TAX": 0.0}
    units = tx.find("units")
    for unit in (units if units is not None else []):
        typ = unit.get("type")
        if typ in summe:
            summe[typ] += _betrag(unit.find("amount").get("amount"))
    return summe["FEE"], summe["TAX"]


def pp_lesen(pfad):
    """Liest Wertpapiere und Buchungen aus einer PP-XML-Datei.

    Rückgabe: dict mit
      wertpapiere: uuid -> {name, isin, wkn, ticker}
      buchungen:   Liste von dicts (pp_art, wertpapier, datum, stueck, betrag,
                   gebuehren, steuern, depot, notiz, waehrung)
      konto:       Liste der Kontobuchungen, die nicht übernommen werden
                   (pp_art, wertpapier oder None, datum)
    """
    datei = _XStreamDatei(pfad)
    root = datei.root

    wertpapiere = {}
    for s in root.find("securities") if root.find("securities") is not None else []:
        s = datei.aufloesen(s)
        wertpapiere[s.findtext("uuid")] = {
            "name": " ".join((s.findtext("name") or "").split()),
            "isin": (s.findtext("isin") or "").strip() or None,
            "wkn": (s.findtext("wkn") or "").strip() or None,
            "ticker": (s.findtext("tickerSymbol") or "").strip() or None,
            "waehrung": s.findtext("currencyCode"),
        }

    def wertpapier_von(tx):
        s = tx.find("security")
        return datei.aufloesen(s).findtext("uuid") if s is not None else None

    buchungen = []
    gesehen = set()
    depots = [datei.aufloesen(p) for p in root.iter("portfolio")]
    for depot in depots:
        uuid = depot.findtext("uuid")
        if uuid in gesehen:
            continue
        gesehen.add(uuid)
        txs = depot.find("transactions")
        for tx in (txs if txs is not None else []):
            tx = datei.aufloesen(tx)
            gebuehren, steuern = _einheiten(tx)
            buchungen.append({
                "pp_art": tx.findtext("type"),
                "wertpapier": wertpapier_von(tx),
                "datum": tx.findtext("date")[:10],
                "stueck": int(tx.findtext("shares") or 0) / STUECK_FAKTOR,
                "betrag": _betrag(tx.findtext("amount") or 0),
                "gebuehren": gebuehren,
                "steuern": steuern,
                "depot": depot.findtext("name"),
                "notiz": (tx.findtext("note") or "").strip() or None,
                "waehrung": tx.findtext("currencyCode"),
            })

    konto = []
    gesehen = set()
    for konto_el in (datei.aufloesen(a) for a in root.iter("account")):
        uuid = konto_el.findtext("uuid")
        if uuid in gesehen:
            continue
        gesehen.add(uuid)
        txs = konto_el.find("transactions")
        for tx in (txs if txs is not None else []):
            tx = datei.aufloesen(tx)
            art = tx.findtext("type")
            if art in ("BUY", "SELL"):
                continue  # Gegenbuchung zu Kauf/Verkauf im Depot, dort schon erfasst
            if art == "DIVIDENDS":
                gebuehren, steuern = _einheiten(tx)
                netto = _betrag(tx.findtext("amount") or 0)
                buchungen.append({
                    "pp_art": art,
                    "wertpapier": wertpapier_von(tx),
                    "datum": tx.findtext("date")[:10],
                    "stueck": int(tx.findtext("shares") or 0) / STUECK_FAKTOR or None,
                    "betrag": netto + gebuehren + steuern,   # brutto
                    "gebuehren": gebuehren,
                    "steuern": steuern,
                    "depot": konto_el.findtext("name"),
                    "notiz": (tx.findtext("note") or "").strip() or None,
                    "waehrung": tx.findtext("currencyCode"),
                })
            else:
                konto.append({"pp_art": art, "wertpapier": wertpapier_von(tx),
                              "datum": tx.findtext("date")[:10]})
    return {"wertpapiere": wertpapiere, "buchungen": buchungen, "konto": konto}


# ---------------------------------------------------------------------------
# Umsetzen in Dashboard-Buchungen
# ---------------------------------------------------------------------------

def bestaende(buchungen):
    """Gesamtbestand je Wertpapier über alle PP-Depots."""
    bestand = defaultdict(float)
    for b in buchungen:
        if b["pp_art"] in _DEPOT_ZUGANG or b["pp_art"] == "TRANSFER_IN":
            bestand[b["wertpapier"]] += b["stueck"]
        elif b["pp_art"] in _DEPOT_ABGANG or b["pp_art"] == "TRANSFER_OUT":
            bestand[b["wertpapier"]] -= b["stueck"]
    return dict(bestand)


def umsetzen(pp, zuordnung=None):
    """Macht aus den PP-Daten Dashboard-Buchungen.

    Rückgabe: dict mit
      wertpapiere: uuid -> {ticker, name, isin, wkn, typ, bestand}
                   (Bestand > 0 und komplett verkaufte mit Buchungen)
      buchungen:   Liste für depot_db.buchung_anlegen (mit Schlüssel "wertpapier")
      weggelassen: Counter mit Gründen
      fehler:      Liste von Meldungen, die einen Import verhindern
    """
    zuordnung = {k.upper(): v for k, v in (zuordnung or {}).items()}
    bestand = bestaende(pp["buchungen"])
    weggelassen = Counter()
    fehler = []

    mit_buchungen = {b["wertpapier"] for b in pp["buchungen"] if b["pp_art"] not in _UMBUCHUNG}
    behalten = {}
    for uuid, wp in pp["wertpapiere"].items():
        stueck = bestand.get(uuid, 0.0)
        if stueck < -db.EPS:
            weggelassen[f"Wertpapier mit negativem Bestand in PP: {wp['name']} "
                        f"({stueck:g} Stück), bitte in PP prüfen"] += 1
            continue
        if uuid not in mit_buchungen:
            continue
        verkauft = stueck <= db.EPS
        ticker = (zuordnung.get((wp["isin"] or "").upper())
                  or zuordnung.get((wp["ticker"] or "").upper()) or wp["ticker"])
        if not ticker and verkauft:
            # Ohne Bestand braucht es keinen Kurs; die ISIN reicht als Kennung
            ticker = wp["isin"] or wp["name"][:20]
        if not ticker:
            fehler.append(f"Kein Ticker für {wp['name']} (ISIN {wp['isin'] or '-'}). "
                          f"Bitte in {ZUORDNUNG_DATEI.name} eintragen.")
            continue
        behalten[uuid] = {**wp, "ticker": ticker.upper(), "bestand": 0.0 if verkauft else stueck,
                          "typ": "ETF" if _ETF_WOERTER.search(wp["name"].upper()) else "Aktie"}

    ergebnis = []
    for b in pp["buchungen"]:
        art = b["pp_art"]
        if art in _UMBUCHUNG:
            weggelassen["Umbuchung zwischen PP-Depots"] += 1
            if b["gebuehren"] or b["steuern"]:
                weggelassen["davon mit Gebühren/Steuern (nicht übernommen)"] += 1
            continue
        if b["wertpapier"] not in behalten:
            weggelassen["Wertpapier mit negativem Bestand"] += 1
            continue
        if b["waehrung"] != "EUR":
            fehler.append(f"{_PP_ARTEN_DE.get(art, art)} vom {b['datum']} "
                          f"({behalten[b['wertpapier']]['name']}) ist in {b['waehrung']}, "
                          "das Dashboard rechnet nur in EUR.")
            continue
        notiz = "PP: " + b["depot"] + (f" · {b['notiz']}" if b["notiz"] else "")
        if art in _DEPOT_ZUGANG:
            # PP: Betrag = Kurswert + Gebühren + Steuern
            kurswert = b["betrag"] - b["gebuehren"] - b["steuern"]
            dash_art = _DEPOT_ZUGANG[art]
        elif art in _DEPOT_ABGANG:
            # PP: Betrag = Kurswert - Gebühren - Steuern
            kurswert = b["betrag"] + b["gebuehren"] + b["steuern"]
            dash_art = _DEPOT_ABGANG[art]
        elif art == "DIVIDENDS":
            kurswert = b["betrag"]
            dash_art = db.DIVIDENDE
        else:
            weggelassen[f"Unbekannte Buchungsart {art}"] += 1
            continue
        ergebnis.append({
            "wertpapier": b["wertpapier"], "art": dash_art, "datum": b["datum"],
            "stueck": b["stueck"] or None, "betrag": round(kurswert, 2),
            "gebuehren": round(b["gebuehren"], 2), "steuern": round(b["steuern"], 2),
            "quellensteuer": 0.0, "notiz": notiz,
        })

    for k in pp["konto"]:
        name = _PP_ARTEN_DE.get(k["pp_art"], k["pp_art"])
        weggelassen[f"Kontobuchung {name}"] += 1

    ergebnis.sort(key=lambda b: (b["datum"], db._ART_REIHENFOLGE[b["art"]]))
    return {"wertpapiere": behalten, "buchungen": ergebnis, "weggelassen": weggelassen,
            "fehler": fehler}


def zuordnung_merken(isin, alter_ticker, neuer_ticker, pfad=ZUORDNUNG_DATEI):
    """Merkt sich einen im Dashboard geänderten Ticker für künftige Importe.

    Schlüssel ist die ISIN, ohne ISIN der alte Ticker (so wie er aus PP kommt).
    Zeigt schon ein Eintrag auf den alten Ticker, wird er umgebogen, damit auch
    eine zweite Änderung beim nächsten Import ankommt.
    """
    pfad = Path(pfad)
    daten = json.loads(pfad.read_text(encoding="utf-8")) if pfad.exists() else {}
    alter_ticker = (alter_ticker or "").upper()
    neuer_ticker = neuer_ticker.upper()
    umgebogen = False
    for schluessel, wert in daten.items():
        if str(wert).upper() == alter_ticker:
            daten[schluessel] = neuer_ticker
            umgebogen = True
    if isin:
        daten[isin.upper()] = neuer_ticker
    elif not umgebogen:
        daten[alter_ticker] = neuer_ticker
    pfad.parent.mkdir(parents=True, exist_ok=True)
    pfad.write_text(json.dumps(daten, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
                    encoding="utf-8")


def zuordnung_uebertragen(alte_isin, neue_isin, pfad=ZUORDNUNG_DATEI):
    """Übernimmt nach einem ISIN-Wechsel eine vorhandene Ticker-Zuordnung für die neue ISIN.

    Der alte Eintrag bleibt, weil in PP noch die alte ISIN stehen kann.
    """
    pfad = Path(pfad)
    if not alte_isin or not pfad.exists():
        return
    daten = json.loads(pfad.read_text(encoding="utf-8"))
    ticker = {k.upper(): v for k, v in daten.items()}.get(alte_isin.upper())
    if not ticker or neue_isin.upper() in daten:
        return
    daten[neue_isin.upper()] = ticker
    pfad.write_text(json.dumps(daten, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
                    encoding="utf-8")


def ticker_pruefen(wertpapiere, suche=None):
    """Schlägt die Ticker bei Yahoo nach und korrigiert sie über die ISIN.

    suche: Funktion wie ticker_search.search_ticker_suggestions (für Tests austauschbar).
    Rückgabe: Liste von Hinweisen für die Ausgabe.
    """
    if suche is None:
        from ticker_search import search_ticker_suggestions as suche
    hinweise = []
    for wp in wertpapiere.values():
        if wp["bestand"] <= db.EPS:
            continue  # verkauft: kein Kurs nötig
        treffer = suche(wp["ticker"])
        if any(t["symbol"].upper() == wp["ticker"] for t in treffer):
            continue
        per_isin = suche(wp["isin"]) if wp["isin"] else []
        if per_isin:
            neu = per_isin[0]["symbol"].upper()
            hinweise.append(f"{wp['name']}: Ticker {wp['ticker']} bei Yahoo nicht gefunden, "
                            f"nehme {neu} (über ISIN {wp['isin']}).")
            wp["ticker"] = neu
        else:
            hinweise.append(f"{wp['name']}: Ticker {wp['ticker']} bei Yahoo nicht gefunden, auch "
                            f"nicht über die ISIN. Bitte in {ZUORDNUNG_DATEI.name} eintragen.")
    return hinweise


# ---------------------------------------------------------------------------
# Schreiben
# ---------------------------------------------------------------------------

def schreiben(conn, daten):
    """Ersetzt alle Buchungen und Wertpapiere in conn durch die importierten.

    Läuft in einer Transaktion: bei einem Fehler bleibt die Datenbank unverändert.
    Der Typ (Aktie/ETF) eines schon vorhandenen Tickers bleibt erhalten.
    """
    alte_papiere = {w["id"]: w for w in db.wertpapiere(conn)}
    alte_typen = {w["ticker"]: w["typ"] for w in alte_papiere.values()}
    kennungen = {i: db.fruehere_kennungen(conn, i) for i in alte_papiere}
    plaene = [(p["id"], p["wertpapier_id"]) for p in db.sparplaene(conn)]
    conn.execute("BEGIN")
    try:
        # Sparpläne zeigen auf Wertpapiere: Fremdschlüssel erst beim COMMIT prüfen,
        # die Sparpläne werden unten wieder dem passenden Wertpapier zugeordnet.
        conn.execute("PRAGMA defer_foreign_keys = ON")
        conn.execute("DELETE FROM buchungen")
        conn.execute("DELETE FROM wertpapiere")
        ids = {}
        jetzt = datetime.now().isoformat(timespec="seconds")
        for uuid, wp in daten["wertpapiere"].items():
            # Zwei PP-Wertpapiere mit gleichem Ticker landen beim selben Wertpapier
            row = conn.execute("SELECT id FROM wertpapiere WHERE ticker = ?",
                               (wp["ticker"],)).fetchone()
            if row:
                ids[uuid] = row["id"]
                continue
            cur = conn.execute(
                "INSERT INTO wertpapiere (ticker, name, typ, isin, wkn, angelegt) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (wp["ticker"], wp["name"], alte_typen.get(wp["ticker"], wp["typ"]),
                 wp["isin"], wp["wkn"], jetzt))
            ids[uuid] = cur.lastrowid
        neue = []
        for b in daten["buchungen"]:
            eingabe = db._buchung_aus_eingabe(ids[b["wertpapier"]], b["art"], b["datum"],
                                              b["betrag"], b["stueck"], b["gebuehren"],
                                              b["steuern"], b["quellensteuer"], b["notiz"])
            db._pruefe_felder(eingabe)
            neue.append(eingabe)
        je_wp = defaultdict(list)
        for b in neue:
            je_wp[b["wertpapier_id"]].append(b)
        for liste in je_wp.values():
            db._pruefe_bestand(liste)
        conn.executemany(
            "INSERT INTO buchungen (wertpapier_id, art, datum, stueck, betrag, gebuehren, "
            "steuern, quellensteuer, notiz, erfasst) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(b["wertpapier_id"], b["art"], b["datum"], b["stueck"], b["betrag"], b["gebuehren"],
              b["steuern"], b["quellensteuer"], b["notiz"], jetzt) for b in neue])
        for alt_id, fruehere in kennungen.items():
            if fruehere:
                _kennungen_uebernehmen(conn, alte_papiere[alt_id], fruehere)
        for plan_id, alt_id in plaene:
            _sparplan_zuordnen(conn, plan_id, alte_papiere[alt_id], jetzt)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return len(neue)


def _kennungen_uebernehmen(conn, alt, fruehere):
    """Behält einen im Dashboard bestätigten ISIN-Wechsel nach dem Import bei.

    In PP kann noch die alte ISIN stehen; dann gilt weiter die neue aus dem Dashboard.
    """
    alte_isins = {k["isin"] for k in fruehere if k["isin"]}
    row = conn.execute("SELECT id, isin FROM wertpapiere WHERE ticker = ?", (alt["ticker"],)).fetchone()
    for isin in [alt["isin"], *alte_isins]:
        row = row or conn.execute("SELECT id, isin FROM wertpapiere WHERE isin = ?", (isin,)).fetchone()
    if row is None:
        return
    vergeben = conn.execute("SELECT 1 FROM wertpapiere WHERE isin = ? AND id <> ?",
                            (alt["isin"], row["id"])).fetchone()
    if (not row["isin"] or row["isin"] in alte_isins) and not vergeben:
        conn.execute("UPDATE wertpapiere SET isin = ?, wkn = ? WHERE id = ?",
                     (alt["isin"], alt["wkn"], row["id"]))
    conn.executemany("INSERT INTO fruehere_kennungen (wertpapier_id, isin, wkn, geaendert) "
                     "VALUES (?, ?, ?, ?)",
                     [(row["id"], k["isin"], k["wkn"], k["geaendert"]) for k in fruehere])


def _sparplan_zuordnen(conn, plan_id, alt, jetzt):
    """Hängt einen Sparplan nach dem Import an das Wertpapier mit gleichem Ticker
    (oder gleicher ISIN). Fehlt es im Import, wird es ohne Buchungen neu angelegt."""
    row = conn.execute("SELECT id FROM wertpapiere WHERE ticker = ?", (alt["ticker"],)).fetchone()
    if row is None and alt.get("isin"):
        row = conn.execute("SELECT id FROM wertpapiere WHERE isin = ?", (alt["isin"],)).fetchone()
    if row is not None:
        wp_id = row["id"]
    else:
        wp_id = conn.execute(
            "INSERT INTO wertpapiere (ticker, name, typ, isin, wkn, angelegt) VALUES (?, ?, ?, ?, ?, ?)",
            (alt["ticker"], alt["name"], alt["typ"], alt.get("isin"), alt.get("wkn"), jetzt)).lastrowid
    conn.execute("UPDATE sparplaene SET wertpapier_id = ? WHERE id = ?", (wp_id, plan_id))


def sichern(db_pfad):
    """Kopiert die Datenbank neben sich. Gibt den Pfad der Kopie zurück (oder None)."""
    db_pfad = Path(db_pfad)
    if not db_pfad.exists():
        return None
    ziel = db_pfad.with_name(f"{db_pfad.name}.vor-import-{datetime.now():%Y%m%d-%H%M%S}")
    shutil.copy2(db_pfad, ziel)
    return ziel


# ---------------------------------------------------------------------------
# Kommandozeile
# ---------------------------------------------------------------------------

def vorschau(daten, alt_buchungen, alt_wertpapiere):
    alle = sorted(daten["wertpapiere"].values(), key=lambda w: w["name"].lower())
    zeilen = ["", "Wertpapiere im Bestand:"]
    for wp in (w for w in alle if w["bestand"] > db.EPS):
        stueck = f"{wp['bestand']:.4f}".replace(".", ",")
        zeilen.append(f"  {wp['name'][:40]:<40} {wp['ticker']:<12} {wp['typ']:<6} {stueck:>12} Stück")
    verkauft = [w for w in alle if w["bestand"] <= db.EPS]
    if verkauft:
        zeilen += ["", f"Komplett verkauft ({len(verkauft)}, mit Käufen, Verkäufen und Dividenden):"]
        zeilen += [f"  {wp['name'][:40]:<40} {wp['ticker']:<12}" for wp in verkauft]
    arten = Counter(b["art"] for b in daten["buchungen"])
    zeilen += ["", f"Zu übernehmen: {len(daten['buchungen'])} Buchungen "
               f"({arten[db.KAUF]} Käufe, {arten[db.VERKAUF]} Verkäufe, "
               f"{arten[db.DIVIDENDE]} Dividenden) für {len(daten['wertpapiere'])} Wertpapiere."]
    if daten["weggelassen"]:
        zeilen.append("Weggelassen:")
        for grund, anzahl in sorted(daten["weggelassen"].items()):
            zeilen.append(f"  {anzahl:>5} × {grund}")
    zeilen.append(f"Ersetzt werden: {alt_buchungen} bisherige Buchungen und "
                  f"{alt_wertpapiere} Wertpapiere in „Mein Depot“.")
    return "\n".join(zeilen)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Übernimmt Buchungen aus Portfolio Performance (XML) in „Mein Depot“.")
    parser.add_argument("datei", help="PP-Datei im XML-Format")
    parser.add_argument("--db", default=str(db.DEPOT_FILE), help="Depot-Datenbank (Standard: %(default)s)")
    parser.add_argument("--zuordnung", default=str(ZUORDNUNG_DATEI),
                        help="JSON-Datei ISIN -> Ticker (Standard: %(default)s)")
    parser.add_argument("--pruefen", action="store_true",
                        help="Ticker bei Yahoo nachschlagen und notfalls über die ISIN korrigieren")
    parser.add_argument("--ja", action="store_true", help="ohne Rückfrage schreiben")
    args = parser.parse_args(argv)

    try:
        zuordnung = {}
        if Path(args.zuordnung).exists():
            zuordnung = json.loads(Path(args.zuordnung).read_text(encoding="utf-8"))
        pp = pp_lesen(args.datei)
        daten = umsetzen(pp, zuordnung)
        if args.pruefen:
            for hinweis in ticker_pruefen(daten["wertpapiere"]):
                print("Hinweis:", hinweis)
        if daten["fehler"]:
            print("Import nicht möglich:")
            for f in daten["fehler"]:
                print("  -", f)
            return 1

        # Probelauf in einer leeren Datenbank im Speicher: prüft alle Buchungen
        probe = db.connect(":memory:")
        schreiben(probe, daten)
        probe.close()

        conn = db.connect(args.db)
        alt_b = conn.execute("SELECT COUNT(*) FROM buchungen").fetchone()[0]
        alt_w = conn.execute("SELECT COUNT(*) FROM wertpapiere").fetchone()[0]
        print(vorschau(daten, alt_b, alt_w))
        if not args.ja:
            antwort = input("\nJetzt übernehmen? [j/N] ").strip().lower()
            if antwort not in ("j", "ja", "y", "yes"):
                print("Abgebrochen, nichts geändert.")
                return 0
        conn.close()
        kopie = sichern(args.db)
        if kopie:
            print(f"Sicherung: {kopie}")
        conn = db.connect(args.db)
        anzahl = schreiben(conn, daten)
        conn.close()
        print(f"Fertig: {anzahl} Buchungen übernommen.")
        return 0
    except (ImportFehler, db.BuchungsFehler, json.JSONDecodeError, OSError) as exc:
        print(f"Fehler: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
