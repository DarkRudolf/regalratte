"""
Preis und Titel aus einer Shop-Seite lesen.

Kein Scraper je Haendler -- das bricht bei jedem Relaunch. Stattdessen die
Wege, die praktisch jeder Shop von sich aus anbietet, weil Google sie liest:

  1. JSON-LD (`<script type="application/ld+json">`) mit schema.org/Offer
  2. Open-Graph- und itemprop-Meta-Tags (`og:price:amount`, `product:price`)
  3. Als letzte Stufe ein Preis-Muster im sichtbaren Text

Reine Standardbibliothek. Laeuft im API-Container, der `network_mode: host`
nutzt und damit ueberhaupt erst ins Netz kommt.
"""
from __future__ import annotations

import gzip
from html import unescape
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

BROWSER = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

# Domain -> Anzeigename. Nur fuer die Optik, unbekannte Shops gehen auch.
HAENDLER = {
    "amazon": "Amazon", "mediamarkt": "MediaMarkt", "saturn": "Saturn",
    "turbine-shop": "Turbine", "turbine-medien": "Turbine",
    "jpc": "JPC", "mueller": "Müller", "thalia": "Thalia",
    "ebay": "eBay", "otto": "Otto", "buecher": "Bücher.de",
    "capelight": "Capelight", "ofdb": "OFDb", "alphamovies": "AlphaMovies",
}


def haendler_aus(url: str) -> str:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    for teil, name in HAENDLER.items():
        if teil in host:
            return name
    return host.replace("www.", "") or "unbekannt"


def _sicher_url(url: str) -> str:
    """Nicht-ASCII in einer geteilten URL prozent-kodieren.

    Shop-Links vom Handy tragen oft rohe Sonderzeichen im Query
    (Amazons __mk_de_DE=... mit Fantasie-Unicode, Umlaute im Slug). urllib
    kann eine URL mit rohen Nicht-ASCII-Bytes nicht senden -> UnicodeEncodeError.
    Bestehende %-Escapes bleiben unangetastet, weil % in safe steht.
    """
    t = urllib.parse.urlsplit(url)
    pfad = urllib.parse.quote(t.path, safe="/%")
    query = urllib.parse.quote(t.query, safe="=&%+/:,?@")
    return urllib.parse.urlunsplit((t.scheme, t.netloc, pfad, query, ""))


def _holen(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(_sicher_url(url), headers={
        "User-Agent": BROWSER,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "de-DE,de;q=0.9",
        "Accept-Encoding": "gzip, deflate",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        roh = r.read()
        kodierung = (r.headers.get("Content-Encoding") or "").lower()
    if kodierung == "gzip":
        roh = gzip.decompress(roh)
    elif kodierung == "deflate":
        roh = zlib.decompress(roh, -zlib.MAX_WBITS)
    return roh.decode("utf-8", "replace")


def _cent(wert) -> int | None:
    """'19,99' / '19.99' / 1999 -> 1999 Cent."""
    if wert is None:
        return None
    if isinstance(wert, (int, float)):
        return int(round(float(wert) * 100))
    t = str(wert).strip().replace("\xa0", " ")
    t = re.sub(r"[^\d,.]", "", t)
    if not t:
        return None
    # Deutsches Format: Punkt ist Tausender, Komma ist Dezimal.
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".")
    elif "," in t:
        t = t.replace(",", ".")
    try:
        cent = int(round(float(t) * 100))
    except ValueError:
        return None
    # Ein Film unter 50 Cent oder ueber 1000 Euro ist kein Filmpreis.
    return cent if 50 <= cent <= 100_000 else None


def _aus_jsonld(html: str) -> tuple[int | None, str | None, bool | None]:
    """schema.org-Daten einsammeln. Der zuverlaessigste Weg."""
    preis = titel = verfuegbar = None
    for block in re.findall(
            r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            daten = json.loads(block.strip())
        except Exception:
            continue
        stapel = [daten]
        while stapel:
            k = stapel.pop()
            if isinstance(k, list):
                stapel.extend(k)
                continue
            if not isinstance(k, dict):
                continue
            stapel.extend(v for v in k.values() if isinstance(v, (dict, list)))
            if titel is None and k.get("@type") in ("Product", "Movie") and k.get("name"):
                titel = str(k["name"])[:200]
            if "price" in k and preis is None:
                preis = _cent(k.get("price"))
            if "lowPrice" in k and preis is None:
                preis = _cent(k.get("lowPrice"))
            if "availability" in k and verfuegbar is None:
                verfuegbar = "InStock" in str(k["availability"])
    return preis, titel, verfuegbar


_METAS = [
    r'<meta[^>]+(?:property|name|itemprop)=["\'](?:og:price:amount|product:price:amount|price)["\'][^>]+content=["\']([^"\']+)',
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name|itemprop)=["\'](?:og:price:amount|product:price:amount|price)["\']',
    r'itemprop=["\']price["\'][^>]*content=["\']([^"\']+)',
]


def _aus_meta(html: str) -> int | None:
    for muster in _METAS:
        m = re.search(muster, html, re.I)
        if m:
            c = _cent(m.group(1))
            if c:
                return c
    return None


# Amazons "Buy Box" -- der zu zahlende NEUPREIS, in dieser Reihenfolge am
# zuverlaessigsten. Bewusst NICHT der globale Minimal-Scan: der greift bei
# Amazon sonst ein Gebraucht-/Marketplace-Angebot ab ("nur neue Filme").
_AMZ_PREIS = [
    r'id=["\']priceToPay["\'].*?a-offscreen["\']>\s*([0-9.,]+)',
    r'class=["\'][^"\']*priceToPay[^"\']*["\'].*?a-offscreen["\']>\s*([0-9.,]+)',
    r'id=["\']corePriceDisplay_desktop_feature_div["\'].*?a-offscreen["\']>\s*([0-9.,]+)',
    r'id=["\']corePrice_feature_div["\'].*?a-offscreen["\']>\s*([0-9.,]+)',
    r'id=["\']apex_desktop["\'].*?a-offscreen["\']>\s*([0-9.,]+)',
]


def _preis_amazon(html: str) -> int | None:
    for muster in _AMZ_PREIS:
        m = re.search(muster, html, re.S | re.I)
        if m:
            c = _cent(m.group(1))
            if c:
                return c
    return None


def _aus_text(html: str) -> int | None:
    """
    Letzte Stufe: der niedrigste plausible Euro-Betrag auf der Seite.

    Bewusst der niedrigste und nicht der erste -- Shops zeigen oben gern den
    durchgestrichenen UVP. Versandkosten liegen unter 50 Cent-Schwelle bzw.
    sind so klein, dass sie ueber die Untergrenze rausfallen.
    """
    text = re.sub(r'<(script|style)[^>]*>.*?</\1>', ' ', html, flags=re.S | re.I)
    text = re.sub(r'<[^>]+>', ' ', text)
    treffer = re.findall(r'(\d{1,3}(?:\.\d{3})*,\d{2})\s*(?:€|EUR)', text)
    treffer += re.findall(r'(?:€|EUR)\s*(\d{1,3}(?:\.\d{3})*,\d{2})', text)
    cents = [c for c in (_cent(t) for t in treffer) if c and c >= 300]
    return min(cents) if cents else None


def _titel_amazon(html: str) -> str | None:
    """Amazons kanonischer Produkttitel (`id="productTitle"`).

    Zuverlaessiger als <title>, weil dort der echte Editionsname steht
    ("Iron Man - Trilogie [Blu-ray] (Collector\'s Edition)") ohne
    ": Amazon.de: ..."-Suffix. Auf Nicht-Amazon-Seiten greift die id nicht.
    """
    m = re.search(r'id=["\']productTitle["\'][^>]*>(.*?)<', html, re.S | re.I)
    if m:
        return unescape(re.sub(r'\s+', ' ', m.group(1)).strip())[:200] or None
    return None


def _titel_aus_html(html: str) -> str | None:
    m = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)', html, re.I)
    if m:
        return unescape(m.group(1).strip())[:200]
    m = re.search(r'<title[^>]*>(.*?)</title>', html, re.S | re.I)
    if m:
        t = unescape(re.sub(r'\s+', ' ', m.group(1)).strip())
        # Seiten-Suffix nur an | oder – (En-Dash) abtrennen, NICHT am
        # normalen Bindestrich -- der steht mitten in Titeln
        # ("Spider-Man", "Iron Man - Trilogie").
        return re.split(r'\s+[|–]\s+', t)[0][:200] or None
    return None


def _bild_aus(html: str) -> str | None:
    """Produktbild-URL einer Shop-Seite. og:image, sonst Amazons Bild-JSON
    (hiRes/large). Gerade fuer Box-Sets die einzige Coverquelle -- TMDB hat
    fuer eine Box kein Poster."""
    m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)', html, re.I)
    if m:
        return m.group(1).strip()
    for muster in (r'"hiRes":"(https:[^"]+?\.jpg)"',
                   r'data-old-hires=["\'](https:[^"\']+?\.jpg)',
                   r'"large":"(https:[^"]+?\.jpg)"',
                   r'id=["\']landingImage["\'][^>]+src=["\'](https:[^"\']+?\.jpg)'):
        m = re.search(muster, html, re.I)
        if m:
            return m.group(1).replace("\\/", "/")
    return None


def bild_laden(url: str, timeout: int = 20) -> tuple[bytes, str] | None:
    """Bild-Bytes + Dateiendung laden. None bei jedem Fehler -- ein
    fehlendes Cover darf den Wunsch nie verhindern. 8-MB-Deckel."""
    try:
        req = urllib.request.Request(_sicher_url(url), headers={"User-Agent": BROWSER})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            typ = (r.headers.get("Content-Type") or "").lower()
            roh = r.read(8_000_000)
    except Exception:
        return None
    if not roh:
        return None
    endung = ".png" if "png" in typ else ".webp" if "webp" in typ else ".jpg"
    return roh, endung


def lesen(url: str) -> dict:
    """
    Eine Produktseite auswerten.

    Gibt immer ein Ergebnis zurueck, auch wenn nichts zu holen war -- der
    Aufrufer soll den Wunsch trotzdem anlegen koennen. `fehler` sagt warum.
    """
    ergebnis = {"url": url, "haendler": haendler_aus(url), "preis_cent": None,
                "titel": None, "verfuegbar": None, "bild_url": None, "fehler": None}
    try:
        html = _holen(url)
    except urllib.error.HTTPError as e:
        ergebnis["fehler"] = f"HTTP {e.code}"
        return ergebnis
    except Exception as e:
        ergebnis["fehler"] = f"{type(e).__name__}"
        return ergebnis

    preis, titel, verfuegbar = _aus_jsonld(html)
    ist_amazon = "amazon." in (urllib.parse.urlparse(url).hostname or "").lower()
    if ist_amazon:
        # Buy-Box (neu) schlaegt alles andere; kein Gebraucht-Preis.
        ap = _preis_amazon(html)
        if ap is not None:
            preis = ap
    if preis is None:
        preis = _aus_meta(html)
    if preis is None and not ist_amazon:
        # Der Minimal-Textscan wuerde bei Amazon Gebraucht-Angebote greifen.
        preis = _aus_text(html)
    ergebnis["preis_cent"] = preis
    ergebnis["titel"] = titel or _titel_amazon(html) or _titel_aus_html(html)
    ergebnis["bild_url"] = _bild_aus(html)
    ergebnis["verfuegbar"] = verfuegbar
    if preis is None:
        ergebnis["fehler"] = "kein Preis gefunden"
    return ergebnis


def titel_saeubern(titel: str) -> str:
    """
    Shop-Titel auf den Filmtitel eindampfen, damit TMDB etwas findet.

    "Der Herr der Ringe - Die Gefährten (4K Ultra HD) (+ Blu-ray) - Amazon.de"
    -> "Der Herr der Ringe - Die Gefährten"
    """
    t = titel or ""
    t = re.sub(r'\s*[\(\[][^)\]]*[\)\]]', ' ', t)          # Klammern raus
    t = re.split(r'\s*[|–]\s*|\s+-\s+(?:jetzt|kaufen|bei)\b', t, flags=re.I)[0]
    t = re.sub(r'\b(4K|UHD|Ultra\s*HD|Blu-?ray|BluRay|DVD|Steelbook|Mediabook|'
               r'Limited|Edition|Collector\'?s|Import|inkl\.|NEU|OVP|Disc)\b', ' ', t, flags=re.I)
    t = re.sub(r'[,;]\s*$', '', re.sub(r'\s{2,}', ' ', t)).strip(" -–—,")
    return t[:120]



# --------------------------------------------------------------------------
# Angebots-Suche: fuer einen Titel das beste NEU-Angebot je Medium finden.
# Amazon-Suche -> passende Treffer -> Buy-Box-Neupreis von der Produktseite.
# Bewusst je Medium getrennt, damit UHD- und Blu-ray-Preis nebeneinander
# stehen. Fragiles Terrain (Amazon-Markup aendert sich) -- jeder Schritt
# faellt bei Fehler still auf "nichts gefunden" zurueck, nie ein Crash.
# --------------------------------------------------------------------------

_SUCH_STOP = {
    "der", "die", "das", "the", "ein", "eine", "und", "and", "of",
    "4k", "uhd", "ultra", "hd", "blu", "ray", "bluray", "blu-ray", "dvd",
    "edition", "collectors", "collector", "steelbook", "mediabook", "digibook",
    "limited", "import", "deutsch", "german", "set", "disc",
}


def _such_kandidaten(html: str) -> list[tuple[str, str]]:
    """(ASIN, Titel) je Amazon-Suchtreffer, in Trefferreihenfolge."""
    out: list[tuple[str, str]] = []
    for chunk in re.split(r'data-asin="', html)[1:]:
        m = re.match(r'(B0[0-9A-Z]{8})"', chunk)
        if not m:
            continue
        t = re.search(r'<h2[^>]*aria-label="([^"]+)"', chunk[:6000])
        if not t:
            continue
        paar = (m.group(1), unescape(t.group(1)).strip())
        if paar not in out:
            out.append(paar)
    return out


def _medium_passt(titel: str, medium: str) -> bool:
    isuhd = bool(re.search(r'4k|ultra\s*hd|uhd', titel, re.I))
    isbd = bool(re.search(r'blu-?ray', titel, re.I))
    if medium == "UHD":
        return isuhd
    return isbd and not isuhd


def _titel_passt(film: str, treffer: str) -> bool:
    norm = lambda x: re.sub(r'[^a-z0-9 ]', ' ', x.lower())
    toks = [w for w in norm(film).split() if len(w) > 2 and w not in _SUCH_STOP]
    if not toks:
        return True
    ziel = norm(treffer)
    return sum(1 for w in toks if w in ziel) >= max(1, len(toks) // 2)


def _amazon_such(titel: str, medium: str, max_kandidaten: int = 3,
                 pause: float = 1.5) -> dict | None:
    """Bestes NEU-Angebot fuer Titel+Medium auf Amazon.de.

    medium: "UHD" oder "BD". Gibt None zurueck, wenn nichts Passendes
    gefunden wurde -- gebrauchte Angebote werden ueber _preis_amazon
    ohnehin nie erfasst.
    """
    kern = titel_saeubern(titel) or titel
    frage = kern + (" 4K UHD" if medium == "UHD" else " Blu-ray")
    try:
        suchseite = _holen("https://www.amazon.de/s?k=" + urllib.parse.quote(frage))
    except Exception:
        return None

    kand = [(a, t) for a, t in _such_kandidaten(suchseite)
            if _medium_passt(t, medium) and _titel_passt(kern, t)]

    label = f"Amazon \u00b7 {'4K UHD' if medium == 'UHD' else 'Blu-ray'}"
    bestes = None
    for asin, t in kand[:max_kandidaten]:
        produkt = f"https://www.amazon.de/dp/{asin}/"
        try:
            ph = _holen(produkt)
        except Exception:
            continue
        cent = _preis_amazon(ph)
        if pause:
            time.sleep(pause)
        if not cent:
            continue
        if bestes is None or cent < bestes["preis_cent"]:
            bestes = {"preis_cent": cent, "url": produkt, "titel": t,
                      "asin": asin, "haendler": label, "verfuegbar": True}
    return bestes



def _jpc_kandidaten(html: str) -> list[str]:
    """Produkt-Detail-Links einer JPC-Suchseite, in Trefferreihenfolge."""
    links = re.findall(r'href="(/jpcng/[a-z]+/detail/-/art/[^"]+)"', html)
    return list(dict.fromkeys(links))


def _jpc_such(titel: str, medium: str, max_fetch: int = 5,
              pause: float = 1.5) -> dict | None:
    """Bestes NEU-Angebot fuer Titel+Medium bei JPC.de.

    JPC-Produktseiten liefern Titel und Neupreis sauber ueber JSON-LD, also
    reicht lesen(). Gefiltert wird nach Medium (Titel enthaelt 4K/UHD bzw.
    Blu-ray) und Titel-Ueberlappung.
    """
    kern = titel_saeubern(titel) or titel
    frage = kern + (" 4K UHD" if medium == "UHD" else " Blu-ray")
    try:
        suchseite = _holen("https://www.jpc.de/s/" + urllib.parse.quote(frage))
    except Exception:
        return None

    label = f"JPC \u00b7 {'4K UHD' if medium == 'UHD' else 'Blu-ray'}"
    bestes = None
    for link in _jpc_kandidaten(suchseite)[:max_fetch]:
        produkt = "https://www.jpc.de" + link
        r = lesen(produkt)
        if pause:
            time.sleep(pause)
        t = r.get("titel") or ""
        if not r.get("preis_cent"):
            continue
        if not (_titel_passt(kern, t) and _medium_passt(t, medium)):
            continue
        cent = r["preis_cent"]
        if bestes is None or cent < bestes["preis_cent"]:
            bestes = {"preis_cent": cent, "url": produkt, "titel": t,
                      "haendler": label, "verfuegbar": r.get("verfuegbar"),
                      "bild_url": r.get("bild_url")}
    return bestes


def angebote(titel: str, medium: str) -> list[dict]:
    """Bestes NEU-Angebot je Shop fuer Titel+Medium. Aktuell Amazon + JPC.

    MediaMarkt, Saturn, Mueller, idealo blocken Bot-Zugriffe (Captcha/403),
    darum bewusst nicht dabei -- der Aktions-Waechter deckt diese Haendler
    ueber die Deal-Feeds ab. Jede Quelle ist gekapselt: faellt eine aus,
    liefern die anderen trotzdem.
    """
    aus = []
    for quelle in (_amazon_such, _jpc_such):
        try:
            fund = quelle(titel, medium)
        except Exception:
            fund = None
        if fund:
            aus.append(fund)
    return aus



def _amazon_formate(html: str) -> list[tuple[str, str]]:
    """Andere Format-Editionen (ASIN, Medium) aus den tmm-Swatches einer
    Amazon-Produktseite. Medium: "UHD" / "BD". DVD wird ignoriert."""
    out = []
    for asin, label in re.findall(
            r'/dp/(B0[0-9A-Z]{8})[^"]*"[^>]*>\s*(?:<[^>]+>\s*)*'
            r'(4K UHD|Ultra HD|Blu-?ray|DVD)', html, re.I):
        lab = label.lower()
        if "4k" in lab or "ultra" in lab:
            med = "UHD"
        elif "blu" in lab:
            med = "BD"
        else:
            continue
        if (asin, med) not in out:
            out.append((asin, med))
    return out


def _pin_label(med: str) -> str:
    return "Amazon \u00b7 4K UHD" if med == "UHD" else "Amazon \u00b7 Blu-ray"


def _med_aus_titel(t: str) -> str | None:
    if re.search(r"4k|ultra\s*hd|uhd", t or "", re.I):
        return "UHD"
    if re.search(r"blu-?ray", t or "", re.I):
        return "BD"
    return None


def pin_angebote(link: str, pause: float = 1.2) -> dict:
    """Fuer einen festgepinnten Amazon-Link: Preis dieser Edition UND der
    Schwester-Formate (Blu-ray/UHD ueber die tmm-Swatches). So bekommt auch
    ein gepinntes Produkt getrennte UHD- und Blu-ray-Preise.

    Rueckgabe: {"funde": [ {preis_cent,url,titel,haendler,verfuegbar} ... ],
                "bild_url": <Cover der Hauptedition>}
    """
    try:
        html = _holen(link)
    except Exception:
        return {"funde": [], "bild_url": None}

    funde = []
    haupt_med = _med_aus_titel(_titel_amazon(html) or "")
    haupt_preis = _preis_amazon(html)
    if haupt_preis and haupt_med:
        funde.append({"preis_cent": haupt_preis, "url": link,
                      "titel": _titel_amazon(html) or "",
                      "haendler": _pin_label(haupt_med), "verfuegbar": True})

    gesehen = {haupt_med}
    for asin, med in _amazon_formate(html):
        if med in gesehen:
            continue
        gesehen.add(med)
        u = f"https://www.amazon.de/dp/{asin}/"
        r = lesen(u)
        time.sleep(pause)
        if r.get("preis_cent"):
            funde.append({"preis_cent": r["preis_cent"], "url": u,
                          "titel": r.get("titel") or "", "haendler": _pin_label(med),
                          "verfuegbar": r.get("verfuegbar")})
    return {"funde": funde, "bild_url": _bild_aus(html)}
