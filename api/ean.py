"""
EAN/Barcode -> Filmtitel.

Fuer den Weg ohne KI: der Strichcode auf der Rueckseite gibt einen exakten
Produkttreffer, egal wie kunstvoll das Cover ist (Tesseract scheitert an
stilisierten Cover-Schriften). Der gefundene Produkttitel geht danach durch
die normale TMDB-Suche.

Quellen, in dieser Reihenfolge:
  1. jpc.de   -- deutscher Medienhaendler, sehr gute Blu-ray/UHD-Abdeckung.
  2. UPCitemdb -- international, ohne API-Key (Trial), als Rueckfall.

Nur Standardbibliothek.
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15) AppleWebKit/605.1.15"

# Verpackungs- und Medien-Beiwerk, das kein Teil des Filmtitels ist.
_BEIWERK = re.compile(
    r"\b(4K|UHD|Ultra\s*HD|Blu-?ray|BluRay|BD|DVD|Steelbook|Mediabook|Digibook|"
    r"Limited|Special|Collector'?s|Edition|Collection|Box(?:set)?|Disc[s]?|Import|"
    r"Region\s*(?:free|[AB012]+)|de-?version|Regio[^,)]*|"
    r"und\s+\d+\s+Blu-?ray|\d+\s+(?:Ultra\s*HD|Blu-?ray|Disc[s]?))\b",
    re.I)


def _http(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode(errors="replace")


def _jahr(text: str) -> int | None:
    m = re.search(r"\((\d{4})\)", text)
    if m and 1900 < int(m.group(1)) < 2100:
        return int(m.group(1))
    return None


def _saeubern(roh: str) -> str:
    """Produkttitel auf den nackten Filmtitel eindampfen."""
    t = re.split(r"\s*[–\-]\s*jpc\.de", roh, flags=re.I)[0]   # jpc-Suffix
    t = re.sub(r"\([^)]*\)", " ", t)                          # Klammerzusaetze
    t = _BEIWERK.sub(" ", t)
    t = re.sub(r"\s{2,}", " ", t)
    return t.strip(" -–—:·,&")


def _via_jpc(ean: str) -> dict | None:
    try:
        html = _http(f"https://www.jpc.de/s/{urllib.parse.quote(ean)}")
    except Exception:
        return None
    m = re.search(r"<title>(.*?)</title>", html, re.I | re.S)
    if not m:
        return None
    roh = re.sub(r"\s+", " ", m.group(1)).strip()
    # Keine Produktseite -> verwerfen. Bei keinem Treffer echot jpc die EAN in
    # den Titel ("<ean> – alle Buecher, CDs und Diverse – jpc.de") bzw. zeigt
    # eine Kategorie-Liste. Ein echtes Produkt traegt weder die EAN noch diese
    # Sammel-Phrasen im Titel.
    if ean in roh or re.search(r"alle B\wcher|CDs und Diverse|suchergebnis|treffer", roh, re.I):
        return None
    titel = _saeubern(roh)
    if len(titel) < 2:
        return None
    return {"titel": titel, "jahr": _jahr(roh), "quelle": "jpc"}


def _via_upcitemdb(ean: str) -> dict | None:
    try:
        d = json.loads(_http(
            f"https://api.upcitemdb.com/prod/trial/lookup?upc={urllib.parse.quote(ean)}"))
    except Exception:
        return None
    items = d.get("items") or []
    if not items:
        return None
    roh = (items[0].get("title") or "").strip()
    titel = _saeubern(roh)
    if len(titel) < 2:
        return None
    return {"titel": titel, "jahr": _jahr(roh), "quelle": "upcitemdb"}


def titel_aus_ean(ean: str) -> dict | None:
    """EAN -> {titel, jahr, quelle} oder None. jpc zuerst, dann UPCitemdb."""
    ean = re.sub(r"\D", "", ean or "")
    if len(ean) not in (8, 12, 13):
        return None
    return _via_jpc(ean) or _via_upcitemdb(ean)


if __name__ == "__main__":
    import sys
    for e in sys.argv[1:]:
        print(e, "->", titel_aus_ean(e))
