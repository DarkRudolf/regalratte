"""
Aktions-Waechter fuer Film-Schnaeppchen.

Einzelpreise beobachtet `preis.py`. Hier geht es um das, was den Markt fuer
physische Medien wirklich bewegt: Buendel-Aktionen. "3 fuer 2" bei MediaMarkt,
"3 Blu-rays fuer 10 Euro" bei Amazon, Versandkosten-frei-Wochenenden bei JPC.

Quellen sind oeffentliche RSS-Feeds von Schnaeppchen-Seiten -- kein Scraping
von Shop-Seiten, keine Zugangsdaten, nur was die Betreiber selbst ausliefern.

Reine Standardbibliothek.
"""
from __future__ import annotations

import gzip
import re
import urllib.error
import urllib.request
import zlib
from datetime import datetime, timezone

BROWSER = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

# Bewusst schmal: die beiden Gruppen-Feeds von mydealz sind schon nach Medium
# vorsortiert, der Fuchs-Feed ist breit und wird unten hart gefiltert.
QUELLEN = [
    ("mydealz Blu-ray", "https://www.mydealz.de/rss/gruppe/blu-ray", True),
    ("mydealz DVD",     "https://www.mydealz.de/rss/gruppe/dvd",     True),
    ("Schnäppchenfuchs", "https://www.schnaeppchenfuchs.com/rss",    False),
]

# Muster fuer Buendel-Aktionen. Das ist der eigentliche Zweck -- ein einzelner
# reduzierter Film faellt schon bei der Preiswache auf.
# Zwischen Anzahl und "fuer" steht oft das Medium: "5 Blu-rays fuer 25 EUR".
_WAS = r"(?:\s*(?:blu-?rays?|bluray|dvds?|uhds?|4k|filme?n?|discs?|titel|st[üu]ck))?"
_AKTIONEN = [
    (rf"(\d+){_WAS}\s*f[üu]r\s*(\d+[,.]?\d*)\s*(?:€|eur)",
     lambda m: f"{m.group(1)} für {m.group(2)} €"),
    (rf"(\d){_WAS}\s*f[üu]r\s*(\d)\b(?!\s*[,.]?\d*\s*(?:€|eur))",
     lambda m: f"{m.group(1)} für {m.group(2)}"),
    (r"(\d+)\s*%\s*(?:rabatt|auf)", lambda m: f"{m.group(1)} % Rabatt"),
    (r"\b(versandkostenfrei|keine versandkosten|ohne mbw)\b", lambda m: "versandkostenfrei"),
    (r"\b(\d+[,.]\d{2})\s*€\s*(?:pro|je)\s*(?:film|disc|blu-?ray)", lambda m: f"{m.group(1)} € je Film"),
]

# Ohne eins dieser Woerter ist es kein Film-Angebot.
_MEDIUM = re.compile(
    r"\b(blu-?ray|bluray|4k|uhd|ultra\s?hd|steelbook|mediabook|dvd|"
    r"filmreihe|collection|trilogie|box\s?set)\b", re.I)

# Klar keine Filme, tauchen in den Feeds aber staendig auf.
_NICHT = re.compile(
    r"\b(player|rekorder|recorder|rohling|laufwerk|brenner|spielekonsole|"
    r"playstation|xbox|nintendo|switch|festplatte|monitor|beamer|"
    r"soundbar|kopfh[oö]rer|handy|smartphone)\b", re.I)


# --- Online oder vor Ort? -----------------------------------------------
#
# Marcos Regel: Push nur bei Online-Angeboten. Ein 55-Prozent-Abverkauf in
# Bochum ist keine Nachricht, wenn man in Frankfurt wohnt -- in der App darf
# er stehen, aufs Handy gehoert er nicht.
#
# mydealz kennzeichnet Filialangebote im Titel: "(Lokal - MediaMarkt, NMS)".
# Das ist der verlaessliche Marker. Dazu die grossen Staedtenamen, weil viele
# Einsteller stattdessen einfach "Mediamarkt Hamburg" schreiben.

_LOKAL_MARKER = re.compile(
    r"\(\s*lokal|\[\s*lokal|\blokal\b|\bfiliale\b|\bvor ort\b|\bnur in\b|"
    r"\babholung\b|\bclick\s*&?\s*collect\b|\bmarkt\s+[A-ZÄÖÜ]", re.I)

_ONLINE_MARKER = re.compile(
    r"\bprime\b|\bamazon\b|\bversandkostenfrei\b|\bonline\b|\bjpc\b|"
    r"\bthalia\b|\bmueller\.de\b|\bshop\b|@\s*\w+|\bidealo\b|\bebay\b|"
    r"\bfnac\b|\.de\b|\.com\b|\bmbw\b", re.I)

_STAEDTE = (
    "berlin hamburg münchen muenchen köln koeln frankfurt stuttgart düsseldorf "
    "duesseldorf leipzig dortmund essen bremen dresden hannover nürnberg nuernberg "
    "duisburg bochum wuppertal bielefeld bonn münster muenster karlsruhe mannheim "
    "augsburg wiesbaden mönchengladbach moenchengladbach gelsenkirchen aachen "
    "braunschweig chemnitz kiel halle magdeburg freiburg krefeld lübeck luebeck "
    "oberhausen erfurt mainz rostock kassel hagen hamm saarbrücken saarbruecken "
    "mülheim muelheim potsdam ludwigshafen oldenburg leverkusen osnabrück "
    "osnabrueck solingen heidelberg herne neuss darmstadt paderborn regensburg "
    "ingolstadt würzburg wuerzburg fürth fuerth wolfsburg offenbach ulm heilbronn "
    "pforzheim göttingen goettingen bottrop trier recklinghausen reutlingen "
    "bremerhaven koblenz bergisch siegen jena hildesheim salzgitter cottbus "
    "kaiserslautern gütersloh guetersloh schwerin witten gera iserlohn "
    "zwickau düren dueren esslingen ratingen lünen luenen villingen konstanz "
    "worms marl velbert minden dessau neumünster neumuenster norderstedt delmenhorst"
).split()
_STADT = re.compile(r"\b(" + "|".join(_STAEDTE) + r")\b", re.I)


def ist_lokal(titel: str, text: str = "") -> bool:
    """Filialangebot statt Online-Deal?"""
    volltext = f"{titel} {text}"
    if _LOKAL_MARKER.search(volltext):
        return True
    # Stadtname ohne klaren Online-Hinweis: sehr wahrscheinlich eine Filiale.
    return bool(_STADT.search(titel) and not _ONLINE_MARKER.search(volltext))


def _holen(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={
        "User-Agent": BROWSER,
        "Accept": "application/rss+xml, application/xml, text/xml, */*",
        "Accept-Language": "de-DE,de;q=0.9",
        "Accept-Encoding": "gzip, deflate",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        roh = r.read()
        kod = (r.headers.get("Content-Encoding") or "").lower()
    if kod == "gzip":
        roh = gzip.decompress(roh)
    elif kod == "deflate":
        roh = zlib.decompress(roh, -zlib.MAX_WBITS)
    return roh.decode("utf-8", "replace")


def _text(roh: str) -> str:
    """CDATA aufloesen, Tags und Entities rauswerfen."""
    t = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", roh or "", flags=re.S)
    t = re.sub(r"<[^>]+>", " ", t)
    for a, b in (("&amp;", "&"), ("&quot;", '"'), ("&#039;", "'"),
                 ("&lt;", "<"), ("&gt;", ">"), ("&nbsp;", " ")):
        t = t.replace(a, b)
    return re.sub(r"\s{2,}", " ", t).strip()


def _eintraege(xml: str) -> list[dict]:
    aus = []
    for stueck in re.findall(r"<item>(.*?)</item>", xml, re.S | re.I):
        def feld(name):
            m = re.search(rf"<{name}[^>]*>(.*?)</{name}>", stueck, re.S | re.I)
            return _text(m.group(1)) if m else ""
        titel = feld("title")
        if not titel:
            continue
        aus.append({"titel": titel, "link": feld("link"),
                    "text": feld("description")[:600], "datum": feld("pubDate")})
    return aus


def _aktion_erkennen(text: str) -> str | None:
    for muster, bau in _AKTIONEN:
        m = re.search(muster, text, re.I)
        if m:
            return bau(m)
    return None


# Laufzeit einer Aktion. Das ist die wichtigste Zusatzinfo ueberhaupt:
# "3 fuer 2 bei MediaMarkt" ist eine Nachricht, "3 fuer 2 bis Samstag" ist ein
# Termin. Ohne Zeitraum weiss man nicht, ob man losfahren muss oder Zeit hat.
_MONAT = ("januar februar märz maerz april mai juni juli august september "
          "oktober november dezember").split()

_ZEITRAUM = [
    # 03.08. - 07.08.  |  3.8.-7.8.2026
    (r"(\d{1,2})\.\s*(\d{1,2})\.?\s*(?:\d{2,4})?\s*(?:bis|-|–|—|/)\s*"
     r"(\d{1,2})\.\s*(\d{1,2})\.?\s*(\d{2,4})?",
     lambda m: f"{int(m.group(1))}.{int(m.group(2))}. bis {int(m.group(3))}.{int(m.group(4))}."),
    # 3. - 7. August   |  3.-7.8.
    (r"(\d{1,2})\.\s*(?:bis|-|–|—)\s*(\d{1,2})\.\s*(\d{1,2})\.",
     lambda m: f"{int(m.group(1))}. bis {int(m.group(2))}.{int(m.group(3))}."),
    (r"(\d{1,2})\.\s*(?:bis|-|–|—)\s*(\d{1,2})\.\s*(" + "|".join(_MONAT) + r")",
     lambda m: f"{int(m.group(1))}. bis {int(m.group(2))}. {m.group(3).capitalize()}"),
    # nur bis Sonntag  |  bis 15.08.
    (r"\bbis\s+(\d{1,2})\.\s*(\d{1,2})\.?", lambda m: f"bis {int(m.group(1))}.{int(m.group(2))}."),
    (r"\bbis\s+(montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)\b",
     lambda m: f"bis {m.group(1).capitalize()}"),
    (r"\b(nur\s+(?:heute|morgen|dieses\s+wochenende|am\s+wochenende))\b",
     lambda m: m.group(1).lower()),
    (r"\b(heute|morgen)\s+(?:nur|allein)\b", lambda m: f"nur {m.group(1).lower()}"),
]


def _zeitraum(text: str) -> str | None:
    for muster, bau in _ZEITRAUM:
        m = re.search(muster, text, re.I)
        if m:
            try:
                return bau(m)
            except Exception:
                continue
    return None


def _haendler(titel: str, link: str) -> str:
    quelle = f"{titel} {link}".lower()
    for teil, name in (("amazon", "Amazon"), ("mediamarkt", "MediaMarkt"),
                       ("media-markt", "MediaMarkt"), ("saturn", "Saturn"),
                       ("jpc", "JPC"), ("mueller", "Müller"), ("müller", "Müller"),
                       ("thalia", "Thalia"), ("turbine", "Turbine"),
                       ("otto", "Otto"), ("ebay", "eBay"),
                       ("alphamovies", "AlphaMovies"), ("mediadealer", "Media-Dealer")):
        if teil in quelle:
            return name
    return "unbekannt"


def sammeln(nur_aktionen: bool = True) -> list[dict]:
    """
    Alle Quellen abklappern und auf Film-Angebote eindampfen.

    `nur_aktionen` laesst nur Buendel- und Rabattaktionen durch. Einzelne
    reduzierte Filme meldet schon die Preiswache -- die hier doppelt zu
    melden waere nur Rauschen.
    """
    treffer, gesehen = [], set()
    for name, url, vorsortiert in QUELLEN:
        try:
            xml = _holen(url)
        except Exception:
            continue
        for e in _eintraege(xml):
            volltext = f"{e['titel']} {e['text']}"
            if _NICHT.search(e["titel"]):
                continue
            # Der breite Feed braucht den Medium-Filter, die Gruppen-Feeds nicht.
            if not vorsortiert and not _MEDIUM.search(volltext):
                continue
            aktion = _aktion_erkennen(volltext)
            if nur_aktionen and not aktion:
                continue
            schluessel = re.sub(r"[^a-z0-9]", "", e["titel"].lower())[:60]
            if schluessel in gesehen:
                continue
            gesehen.add(schluessel)
            treffer.append({
                "quelle": name, "titel": e["titel"], "link": e["link"],
                "text": e["text"], "aktion": aktion,
                "zeitraum": _zeitraum(volltext),
                "lokal": ist_lokal(e["titel"], e["text"]),
                "haendler": _haendler(e["titel"], e["link"]),
                "gefunden_am": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            })
    return treffer


def bundel_vorschlag(aktion: str, kandidaten: list[dict]) -> dict | None:
    """
    Bei "3 fuer 2" die beste Dreierkombination aus der Wunschliste.

    Der Kniff: Der guenstigste Artikel ist geschenkt. Also will man drei
    moeglichst GLEICH TEURE Titel buendeln -- wer einen 8-Euro-Film mit einer
    30-Euro-Neuheit mischt, verschenkt die 8 Euro statt der 30.
    """
    m = re.match(r"(\d)\s*für\s*(\d)$", aktion or "")
    if not m:
        return None
    nimm, zahle = int(m.group(1)), int(m.group(2))
    gratis = nimm - zahle
    mit_preis = sorted((k for k in kandidaten if k.get("aktuell_cent")),
                       key=lambda k: -k["aktuell_cent"])
    if len(mit_preis) < nimm or gratis < 1:
        return None

    # Teuerste zuerst durchprobieren: das Fenster mit der kleinsten Spanne
    # zwischen teuerstem und guenstigstem Titel holt am meisten raus.
    bestes, bester_wert = None, -1
    for i in range(len(mit_preis) - nimm + 1):
        fenster = mit_preis[i:i + nimm]
        geschenkt = sum(x["aktuell_cent"] for x in fenster[-gratis:])
        if geschenkt > bester_wert:
            bester_wert, bestes = geschenkt, fenster
    if not bestes:
        return None
    voll = sum(x["aktuell_cent"] for x in bestes)
    return {"titel": [x["titel"] for x in bestes],
            "voll_cent": voll, "zahlst_cent": voll - bester_wert,
            "sparst_cent": bester_wert}
