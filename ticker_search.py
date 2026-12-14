import json
import re
import urllib.parse
import urllib.request

def search_ticker_suggestions(query):
    """
    Sucht nach Ticker-Symbolen basierend auf Firmenname oder Ticker-Query.
    Nutzt die öffentliche Yahoo Finance Autocomplete API.
    """
    if not query or len(query.strip()) < 1:
        return []
    
    query = query.strip()
    url = f"https://query2.finance.yahoo.com/v1/finance/search?q={urllib.parse.quote(query)}&quotesCount=10&newsCount=0"
    
    try:
        req = urllib.request.Request(
            url, 
            headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}
        )
        with urllib.request.urlopen(req, timeout=5) as response:
            data = json.loads(response.read().decode())
            quotes = data.get('quotes', [])
            
            results = []
            for q in quotes:
                symbol = q.get('symbol')
                shortname = q.get('shortname') or q.get('longname', 'Unbekannt')
                exch = q.get('exchange', '')
                qtype = q.get('quoteType', '')
                
                # Wir filtern primär nach Aktien (EQUITY) oder ETFs, um Müll zu vermeiden
                if symbol and qtype in ['EQUITY', 'ETF']:
                    results.append({
                        "symbol": symbol,
                        "name": shortname,
                        "exchange": exch,
                        "display": f"{symbol} – {shortname} ({exch})"
                    })
            return results
    except Exception as e:
        print(f"Fehler bei Tickersuche: {e}")
        return []


# ---------------------------------------------------------------------------
# WKN und ISIN
# ---------------------------------------------------------------------------
# Yahoo kennt keine WKN. Deutsche Wertpapiere haben aber eine ISIN der Form
# DE000 + WKN + Pruefziffer, die sich ohne Internetabfrage berechnen laesst.
# Auslaendische Wertpapiere (z. B. irische ETFs) haben eine WKN, deren ISIN
# sich nicht ableiten laesst.

_ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
_WKN_RE = re.compile(r"^[A-Z0-9]{6}$")


def isin_pruefziffer(isin_ohne_pruefziffer):
    """Berechnet die Prüfziffer zu den ersten 11 Zeichen einer ISIN (Luhn-Verfahren)."""
    ziffern = "".join(str(int(c, 36)) for c in isin_ohne_pruefziffer.upper())
    summe = 0
    for i, z in enumerate(reversed(ziffern)):
        wert = int(z)
        if i % 2 == 0:  # von rechts jede zweite Ziffer verdoppeln, beginnend mit der letzten
            wert *= 2
            if wert > 9:
                wert -= 9
        summe += wert
    return str((10 - summe % 10) % 10)


def ist_isin(text):
    """True, wenn text eine formal gültige ISIN mit korrekter Prüfziffer ist."""
    text = (text or "").strip().upper()
    return bool(_ISIN_RE.match(text)) and isin_pruefziffer(text[:11]) == text[11]


def ist_wkn(text):
    """True, wenn text wie eine WKN aussieht: 6 Zeichen, Buchstaben/Ziffern, mindestens eine Ziffer.

    Die Ziffer unterscheidet WKN von Tickern wie "GOOGLE"; reine Buchstaben-WKN
    gibt es praktisch nicht.
    """
    text = (text or "").strip().upper()
    return bool(_WKN_RE.match(text)) and any(c.isdigit() for c in text)


def wkn_zu_isin(wkn):
    """Deutsche ISIN zu einer WKN: DE000 + WKN + Prüfziffer."""
    basis = "DE000" + wkn.strip().upper()
    return basis + isin_pruefziffer(basis)


def kennungen_aus_suchbegriff(text):
    """ISIN und WKN, die sich aus einem Suchbegriff ableiten lassen. Rückgabe: (isin, wkn).

    - WKN: die WKN und die daraus berechnete deutsche ISIN
    - ISIN: die ISIN; bei deutschen ISIN (DE000 + WKN) auch die WKN
    - sonst (Name, Ticker): (None, None)
    """
    text = (text or "").strip().upper()
    if ist_isin(text):
        wkn = text[5:11] if text.startswith("DE000") else None
        return text, wkn
    if ist_wkn(text):
        return wkn_zu_isin(text), text
    return None, None
