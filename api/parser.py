"""
Aus OCR-Zeilen werden Felder.

Alle Muster stammen aus echten deutschen Huellen (Testreihe 2026-08-11):
Shelter, Gunpowder Milkshake, Planet Erde II, Herr der Ringe, Hobbit,
Greatest Showman, Panem, Baby Assassins, Jupiter Ascending.
"""
from __future__ import annotations

import re
import unicodedata

# --------------------------------------------------------------- EAN

def ean_pruefziffer_ok(ean: str) -> bool:
    if len(ean) != 13 or not ean.isdigit():
        return False
    s = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(ean[:12]))
    return (10 - s % 10) % 10 == int(ean[12])


def ean_reparieren(text: str) -> str | None:
    """
    Die einzelne Vorziffer links neben den Balken wird von der OCR regelmaessig
    verschluckt (Shelter: '061229 698511' statt '4061229698511').
    Ueber die Pruefziffer laesst sich genau eine Vorziffer rekonstruieren.
    """
    kandidaten: list[str] = []
    for roh in re.findall(r"[\d][\d\s]{9,20}[\d]", text):
        ziffern = re.sub(r"\D", "", roh)
        if len(ziffern) == 13 and ean_pruefziffer_ok(ziffern):
            return ziffern
        if len(ziffern) == 12:
            kandidaten.append(ziffern)
        elif len(ziffern) > 13:
            for i in range(len(ziffern) - 12):
                if ean_pruefziffer_ok(ziffern[i:i + 13]):
                    return ziffern[i:i + 13]
    for z in kandidaten:
        treffer = [str(v) + z for v in range(10) if ean_pruefziffer_ok(str(v) + z)]
        if len(treffer) == 1:
            return treffer[0]
    return None


# ------------------------------------------------------- Rechtstexte raus

# Der Dolby-Markenhinweis steht auf JEDER Huelle und bedeutet nichts.
# Ohne diesen Filter behauptet der Parser bei Shelter faelschlich Atmos.
_RECHTLICH = re.compile(
    r"trademark|licensing corporation|double-?d|all rights|kopiergesch|GEMA|"
    r"vervielf|Zuwiderhandlung|EU-Verordnung|Produktsicherheit|logos are protected",
    re.I,
)

def _nutztext(zeilen: list[str]) -> list[str]:
    return [z for z in zeilen if not _RECHTLICH.search(z)]


# --------------------------------------------------------------- Felder

_CODECS = [
    (r"dolby\s*atmos", "Dolby Atmos", True, True),
    (r"dts[\s:-]*x\b", "DTS:X", True, True),
    # Auro-3D bringt fast nur Turbine Media auf ihren Mediabooks. Objektbasiert
    # im selben Sinn wie Atmos und DTS:X, verlustfrei (liegt auf einem
    # TrueHD-Kern), deshalb dieselbe Einstufung.
    (r"auro[\s-]*3\s*d|auro[\s-]*matic|\bauro\b\s*(?:11|13|9)\.\d", "Auro-3D", True, True),
    (r"dts[- ]?hd\s*(?:ma|master\s*audio)", "DTS-HD Master Audio", False, True),
    (r"true\s*hd", "Dolby TrueHD", False, True),
    (r"dts[- ]?hd", "DTS-HD", False, True),
    (r"dolby\s*digital\s*plus|dd\+", "Dolby Digital Plus", False, False),
    (r"dolby\s*digital", "Dolby Digital", False, False),
    (r"\bpcm\b|linear\s*pcm", "LPCM", False, True),
    (r"\bdts\b", "DTS", False, False),
]

_SPRACHEN = {
    "deutsch": "de", "german": "de", "englisch": "en", "english": "en",
    "französisch": "fr", "franzosisch": "fr", "spanisch": "es", "italienisch": "it",
    "japanisch": "ja", "koreanisch": "ko", "niederländisch": "nl", "polnisch": "pl",
    "portugiesisch": "pt", "russisch": "ru", "tschechisch": "cs", "türkisch": "tr",
    "ungarisch": "hu", "schwedisch": "sv", "norwegisch": "no", "finnisch": "fi",
    "dänisch": "da", "chinesisch": "zh", "hindi": "hi", "arabisch": "ar",
}


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).strip()


def laufzeit(text: str) -> int | None:
    for muster in (
        r"(?:laufzeit|filml[äa]nge|spielfilm|hauptfilm)[^0-9]{0,40}?(\d{2,4})\s*min",
        r"ca\.?\s*(\d{2,4})\s*min",
        r"(\d{2,4})\s*min(?:uten)?\b",
    ):
        m = re.search(muster, text, re.I)
        if m:
            w = int(m.group(1))
            if 20 <= w <= 1200:
                return w
    return None


def bild(text: str) -> dict:
    erg: dict = {}
    m = re.search(r"(\d[.,]\d{1,2})\s*[:x]\s*1", text)
    if m:
        erg["seitenverhaeltnis"] = m.group(1).replace(",", ".") + ":1"
    m = re.search(r"\b(2160|1080|720|576|480)\s*[/]?\s*(?:24)?\s*([pi])\b", text, re.I)
    if m:
        erg["aufloesung"] = f"{m.group(1)}{m.group(2).lower()}"
    hdr = []
    if re.search(r"dolby\s*vision", text, re.I):  hdr.append("Dolby Vision")
    if re.search(r"hdr\s*10\s*\+|hdr10\+", text, re.I): hdr.append("HDR10+")
    elif re.search(r"hdr\s*10|hdr10", text, re.I):      hdr.append("HDR10")
    elif re.search(r"\bhdr\b", text, re.I):             hdr.append("HDR")
    if hdr:
        erg["hdr"] = hdr
    return erg


def medium(text: str) -> str:
    if re.search(r"ultra\s*hd|4k\s*uhd|\buhd\b|2160p", text, re.I):
        return "uhd"
    if re.search(r"blu-?\s?ray", text, re.I):
        return "bd"
    if re.search(r"\bdvd\b", text, re.I):
        return "dvd"
    return "bd"


def fsk(text: str) -> int | None:
    m = re.search(r"fsk\s*(?:ab\s*)?(\d{1,2})", text, re.I)
    if m and int(m.group(1)) in (0, 6, 12, 16, 18):
        return int(m.group(1))
    if re.search(r"ohne\s*altersbeschr", text, re.I):
        return 0
    return None


def regionalcode(text: str) -> str | None:
    # Kein \s verwenden -- das frisst den Zeilenumbruch und zieht das erste
    # A/B/C der Folgezeile mit hinein (aus "ABC\nBONUSMATERIAL" wurde "ABCB").
    m = re.search(r"regionalcode[ \t]*:?[ \t]*((?:[ABC][ \t]*[/,]?[ \t]*){1,3}|frei|free)", text, re.I)
    if m:
        w = "".join(sorted(set(re.sub(r"[^ABCabc]", "", m.group(1)).upper())))
        return w or "frei"
    return None


def untertitel(zeilen: list[str]) -> list[dict]:
    roh = _wert_nach_marke(zeilen, r"untertitel")
    if not roh:
        return []
    roh = roh.split("/")[0]
    out, gesehen = [], set()
    for teil in re.split(r"[,;]", roh):
        t = teil.strip().lower()
        art = "sdh" if re.search(r"hörgesch|horgesch|sdh|gehörlos", t) else "normal"
        for name, code in _SPRACHEN.items():
            if t.startswith(name) and (code, art) not in gesehen:
                gesehen.add((code, art))
                out.append({"sprache": code, "art": art})
                break
    return out


def tonspuren(zeilen: list[str]) -> tuple[list[dict], bool]:
    """
    Liefert Tonspuren und ein Kennzeichen, ob die Sprachzuordnung unklar ist.

    Der wichtigste Fall aus der Testreihe: die Huelle nennt Sprachen und Codecs
    in getrennten Feldern ("Ton: Deutsch, Englisch" + irgendwo "Dolby Atmos").
    Dann laesst sich NICHT sagen, welche Sprache welchen Codec bekommt.
    Das wird als strittig markiert statt geraten. Klaert nur der Rip.
    """
    text = "\n".join(zeilen)
    spuren: list[dict] = []
    strittig = False

    # Fall 1: Sprache und Codec stehen in derselben Zeile
    for z in zeilen:
        gefunden_sprachen = [(n, c) for n, c in _SPRACHEN.items() if re.search(rf"\b{n}\b", z, re.I)]
        gefunden_codecs = [(bez, obj, vl) for pat, bez, obj, vl in _CODECS if re.search(pat, z, re.I)]
        if not gefunden_sprachen or not gefunden_codecs:
            continue
        if len(gefunden_sprachen) == 1 or len(gefunden_sprachen) == len(gefunden_codecs):
            for i, (_, code) in enumerate(gefunden_sprachen):
                bez, obj, vl = gefunden_codecs[min(i, len(gefunden_codecs) - 1)]
                kan = re.search(r"\b(\d\.\d(?:\.\d)?)\b", z)
                spuren.append({"sprache": code, "codec": bez, "kanaele": kan.group(1) if kan else None,
                               "objektbasiert": obj, "verlustfrei": vl, "strittig": False})
        else:
            strittig = True

    if spuren:
        # doppelte Sprache+Codec entfernen
        eind, gesehen = [], set()
        for s in spuren:
            k = (s["sprache"], s["codec"])
            if k not in gesehen:
                gesehen.add(k); eind.append(s)
        return eind, strittig

    # Fall 2: nur eine Sprachliste, Codec getrennt oder gar nicht
    m = re.search(r"\bton\s*:?\s*([^\n/]{3,120})", text, re.I)
    if m:
        codecs = [(bez, obj, vl) for pat, bez, obj, vl in _CODECS if re.search(pat, text, re.I)]
        for teil in re.split(r"[,;]", m.group(1)):
            t = teil.strip().lower()
            for name, code in _SPRACHEN.items():
                if t.startswith(name):
                    spuren.append({"sprache": code,
                                   "codec": codecs[0][0] if len(codecs) == 1 else None,
                                   "kanaele": None,
                                   "objektbasiert": codecs[0][1] if len(codecs) == 1 else False,
                                   "verlustfrei": codecs[0][2] if len(codecs) == 1 else None,
                                   "strittig": len(codecs) != 1,
                                   "notiz": None if len(codecs) == 1
                                            else "Hülle nennt Sprachen und Codec getrennt"})
                    break
        if any(s["strittig"] for s in spuren):
            strittig = True
    return spuren, strittig


def _wert_nach_marke(zeilen: list[str], marke: str) -> str | None:
    """
    Wert hinter einem Etikett holen. Die OCR trennt Etikett und Wert oft in
    zwei Beobachtungen ("BONUSMATERIAL:" / "Interviews, Featurette, ...") und
    die Zeilenreihenfolge entspricht nicht der Leserichtung. Deshalb erst in
    derselben Zeile suchen, dann erst in der folgenden.
    """
    for i, z in enumerate(zeilen):
        m = re.search(rf"{marke}[ \t]*:?[ \t]*(.*)", z, re.I)
        if not m:
            continue
        rest = m.group(1).strip(" :-–")
        if len(rest) >= 4:
            return rest
        if i + 1 < len(zeilen) and len(zeilen[i + 1].strip()) >= 4:
            return zeilen[i + 1].strip()
    return None


_BONUSWORT = re.compile(
    r"trailer|featurette|interview|making[- ]of|audiokommentar|wendecover|booklet|"
    r"geschnittene\s*szenen|deleted|entfallene|bildergalerie|galerie|hinter\s*den\s*kulissen|"
    r"b-?roll|storyboard|musikvideo|dokumentation", re.I)


def _bonus_zerlegen(roh: str) -> list[str]:
    teile = [t.strip(" .·-") for t in re.split(r"[,;·]|\s{3,}", roh)]
    schlecht = re.compile(r"fsk|regionalcode|laufzeit|untertitel|min\.|©|gmbh|www\.|"
                          r"präsent|prasent|zusammenarbeit|produzent|casting|musik von", re.I)
    return [t for t in teile if 2 < len(t) < 60 and not schlecht.search(t)][:12]


def personen(zeilen: list[str], text_hinten: str) -> list[str]:
    """
    Namen aus dem Billing-Block ziehen.

    Der staerkste Beleg, wenn der Titel nur bruchstueckhaft erkannt wurde:
    "Gunpowder" trifft einen Film von 2019 exakt -- aber nur "Gunpowder
    Milkshake" hat Karen Gillan und Lena Headey in der Besetzung.
    """
    quelle = [z for z in zeilen
              if re.search(r"regie|produzent|casting|musik|kamera|drehbuch|präsent|prasent|"
                           r"mit\b|starring|und\b", z, re.I)] or [text_hinten]
    namen: list[str] = []
    for z in quelle:
        # Zwei bis drei aufeinanderfolgende Woerter in Grossschreibung
        for m in re.finditer(r"\b([A-ZÄÖÜ][A-ZÄÖÜa-zäöüß'’-]{2,})\s+"
                             r"([A-ZÄÖÜ][A-ZÄÖÜa-zäöüß'’-]{2,})"
                             r"(?:\s+([A-ZÄÖÜ][A-ZÄÖÜa-zäöüß'’-]{2,}))?\b", z):
            n = " ".join(t for t in m.groups() if t).title()
            if _FORMATWORT.search(n) or _RECHTLICH.search(n):
                continue
            if re.search(r"regie|produzent|casting|musik|kamera|drehbuch|präsent|prasent|"
                         r"zusammenarbeit|film|pictures|entertainment|studios|media|verleih",
                         n, re.I):
                continue
            if 5 <= len(n) <= 34:
                namen.append(n)
    eind, gesehen = [], set()
    for n in namen:
        k = n.lower()
        if k not in gesehen:
            gesehen.add(k); eind.append(n)
    return eind[:14]


def klappentext(zeilen: list[str]) -> str:
    """
    Die Handlungsbeschreibung von der Rueckseite. Dient als zweiter Beleg beim
    TMDB-Abgleich, wenn der Titel nur bruchstueckhaft erkannt wurde.
    Erkennungsmerkmal: lange Zeilen mit normaler Gross-/Kleinschreibung.
    """
    satz = [z for z in zeilen
            if len(z) > 28
            and sum(c.islower() for c in z) > sum(c.isupper() for c in z) * 2
            and not _RECHTLICH.search(z)
            and not re.search(r"laufzeit|untertitel|bonus|tonformat|bildformat|regionalcode",
                              z, re.I)]
    return " ".join(satz)[:1200]


def bonus(zeilen: list[str]) -> list[str]:
    roh = _wert_nach_marke(zeilen, r"bonus(?:material)?")
    aus = _bonus_zerlegen(roh) if roh else []
    if aus:
        return aus
    # Etikett und Wert stehen auf echten Huellen oft weit auseinander, und die
    # OCR-Reihenfolge entspricht nicht der Leserichtung. Dann ueber Stichworte.
    treffer = [z for z in zeilen if len(_BONUSWORT.findall(z)) >= 2 and len(z) < 200]
    return _bonus_zerlegen(max(treffer, key=len)) if treffer else []


_LABELS = ["TOBIS", "LEONINE", "Warner", "Universal", "Sony", "Paramount", "Disney",
           "Studiocanal", "Constantin", "Capelight", "Turbine", "Plaion", "Koch Films",
           "polyband", "Busch Media", "Alive", "Splendid", "Pandastorm", "Eurovideo",
           "Wild Bunch", "MGM", "Lionsgate", "Arthaus", "Twentieth Century", "Fox"]


_VERPACKUNG = [
    (r"steel\s*book|steelbook", "steelbook"),
    (r"media\s*book|mediabook", "mediabook"),
    (r"digi\s*book|digibook", "digibook"),
    (r"digi\s*pak|digipack|digipak", "digipak"),
    (r"schuber|slipcase|slip\s*cover", "schuber"),
    (r"amaray", "amaray"),
]


def verpackung(text: str) -> str | None:
    """
    Verpackungsart aus dem Aufdruck lesen.

    Mediabooks und Steelbooks schreiben das fast immer auf die Ruecken- oder
    Seitenlasche -- Turbine Media, Capelight und Plaion bewerben es sogar. Das
    entscheidet die Zone, weil Verpackung bei uns das Medium schlaegt.
    Steelbook zuerst: "Limited Steelbook Edition im Schuber" ist ein Steelbook.
    """
    t = (text or "").lower()
    for muster, art in _VERPACKUNG:
        if re.search(muster, t):
            return art
    return None


def label(text: str) -> str | None:
    for l in _LABELS:
        if re.search(rf"\b{re.escape(l)}\b", text, re.I):
            return l
    return None


# Logos, Format- und Verpackungsangaben sind nie der Filmtitel.
# Als Suche, nicht als Volltreffer -- die OCR verstuemmelt Badges gern
# ("14K Ultrahd)™" statt "4K ULTRA HD").
_FORMATWORT = re.compile(
    r"ultra\s?hd|\b4k\b|\bhdr\b|dolby|\bdts\b|atmos|truehd|blu-?\s?ray|\bdvd\b|hevc|"
    r"\bsdh\b|\bfsk\b|master\s*audio|\bdiscs?\b|complete\s+collection|spielfilm|"
    r"widescreen|www\.|gmbh|©|™", re.I)
_LABELWORT = re.compile(
    r"^\W*(warner|universal|sony|paramount|disney|fox|leonine|tobis|studiocanal|mgm|"
    r"lionsgate|constantin|polyband|premium|edition|bonus|extras?|marvel(\s*studios)?|"
    r"legendary|pixar|dreamworks|amblin|das ultimative filmerlebnis)\W*$", re.I)
# "Ein Film von Guy Ritchie" ist kein Titel
_KEINTITEL = re.compile(r"^\W*(ein\s+film\s+von|a\s+film\s+by|von\s+dem\s+regisseur|"
                        r"vom\s+regisseur|nach\s+dem\s+roman|power-?\s?up)\b|"
                        r"laufzeit|\d+\s*min|untertitel|bonusmaterial|technische", re.I)


def _titel_ok(t: str) -> bool:
    if not (2 <= len(t) <= 45):
        return False
    if _FORMATWORT.search(t) or _LABELWORT.match(t) or _KEINTITEL.search(t):
        return False
    if re.search(r"[!?]|bestform|kult|meisterwerk|spannend|packend|sehenswert|"
                 r"^\W*(oscar|golden\s*globe|emmy|bafta|preisträger|prämiert|"
                 r"nominiert|gewinner)\W*$", t, re.I):
        return False
    return bool(re.search(r"[A-Za-zÄÖÜäöü]{2}", t))


def _vorderseite_titel(zeilen: list[dict]) -> list[str]:
    """
    Titel brechen auf Covern um ("GREATEST" / "SHOWMAN"). Zusammensetzen aber
    nur, wenn die Zeilen wirklich zusammengehoeren: gleiche Schriftgroesse und
    direkt untereinander. Sonst klebt der Schauspielername am Titel
    ("Jason Statham Shelter").
    """
    brauchbar = [z for z in zeilen if _titel_ok(_norm(z["text"])) and z.get("hoehe")]
    if not brauchbar:
        return []
    brauchbar.sort(key=lambda z: -z["hoehe"])
    kopf = brauchbar[0]
    h = kopf["hoehe"]

    block = [kopf]
    for z in brauchbar[1:]:
        if not (0.82 * h <= z["hoehe"] <= 1.22 * h):     # deutlich andere Groesse
            continue
        # senkrechter Abstand zum bisherigen Block hoechstens gut eine Zeilenhoehe
        if min(abs(z.get("y", 0) - b.get("y", 0)) for b in block) <= 1.9 * h:
            block.append(z)
    block.sort(key=lambda z: -z.get("y", 0))             # Leserichtung

    aus = []
    if len(block) > 1:
        aus.append(" ".join(_norm(z["text"]) for z in block[:3]))
    aus.append(_norm(kopf["text"]))
    aus += [_norm(z["text"]) for z in brauchbar[1:3]]
    return aus


def laufzeiten(text: str) -> list[int]:
    """Alle plausiblen Laufzeiten -- mehrere bedeuten Boxset."""
    gefunden = {int(m) for m in re.findall(r"(?:ca\.?\s*)?(\d{2,3})\s*min", text, re.I)
                if 40 <= int(m) <= 400}
    return sorted(gefunden)


def _grossfolgen(text: str) -> list[str]:
    """
    Zusammenhaengende Grossbuchstaben-Folgen als Titelkandidaten.

    Auf der Rueckseite steht der Titel oft ausgeschrieben im Bonusmaterial
    ("Das Making-of von DER SUPER MARIO BROS. FILM"), waehrend die Vorderseite
    ihn im Logo auf vier verschieden grosse Zeilen verteilt und die OCR nur
    Bruchstuecke liefert.
    """
    aus = []
    for m in re.finditer(r"\b((?:[A-ZÄÖÜ][A-ZÄÖÜ0-9.'’-]{1,}[ ]+){1,5}"
                         r"[A-ZÄÖÜ][A-ZÄÖÜ0-9.'’-]{1,})\b", text):
        t = _norm(m.group(1)).strip(" .-")
        if 6 <= len(t) <= 45 and _titel_ok(t):
            aus.append(t.title())
    return aus


def titel_kandidaten(zeilen_vorn: list[dict], text_hinten: str) -> list[str]:
    """
    Zwei Wege, absteigend nach Verlaesslichkeit:
      1. Der Billing-Block auf der Rueckseite nennt den Titel in Anfuehrungszeichen
         (Shelter: JASON STATHAM "SHELTER" BODHI RAE BREATHNACH ...)
      2. Der groesste Text auf der Vorderseite -- OCR verstuemmelt stilisierte
         Cover-Schriften aber gern, deshalb nur als Zweitkandidat.
    """
    # (Text, Herkunft) -- die Vorderseite traegt den Titel per Definition
    aus: list[tuple[str, str]] = [(t, "vorn") for t in _vorderseite_titel(zeilen_vorn)]

    # Grossbuchstaben-Folgen aus dem Fliesstext -- rettet Titel, die vorne
    # nur als Logo stehen (Super Mario Bros.)
    for t in _grossfolgen(text_hinten)[:6]:
        aus.append((t, "grossfolge"))

    # Billing-Block der Rueckseite: Titel steht in Anfuehrungszeichen
    for m in re.finditer(r"[\"„»“]([A-ZÄÖÜ0-9][^\"„»“”«]{1,45})[\"“”«»]", text_hinten):
        k = _norm(m.group(1))
        if _titel_ok(k) and not _RECHTLICH.search(k):
            aus.append((k, "zitat"))

    # Der Billing-Block nennt Schauspieler und Stab. Wer dort ungequotet steht,
    # ist ein Name, kein Titel ("Channing Tatum Mila Kunis").
    stab = "\n".join(
        z for z in text_hinten.split("\n")
        if re.search(r"regie|produzent|casting|musik|kamera|drehbuch|präsent|prasent|"
                     r"in zusammenarbeit|ausführende|ausfuhrende|mit\b", z, re.I)
    )
    zitiert = {re.sub(r"\W+", "", m.group(1)).lower()
               for m in re.finditer(r"[\"„»“]([^\"„»“”«]{2,45})[\"“”«»]", text_hinten)}

    eind: list[tuple[str, str]] = []
    gesehen: set[str] = set()
    for t, quelle in aus:
        if not _titel_ok(t):
            continue
        woerter = [w.lower() for w in re.findall(r"\w+", t)]
        # Zusammengesetzte Bloecke mit Wortdopplung sind Klebefehler
        # ("Jason St Atham Jason Statham Shelter")
        if len(woerter) != len(set(woerter)):
            continue
        t = t.title() if t.isupper() else t
        k = re.sub(r"\W+", "", t).lower()
        if k and k not in gesehen:
            gesehen.add(k); eind.append((t, quelle))

    def rang(e: tuple[str, str]) -> tuple:
        t, quelle = e
        punkte = min(len(t.split()), 4) * 2 + len(t) / 20
        if quelle == "vorn":
            punkte += 6                      # Vorderseite = der Titel
        if re.sub(r"\W+", "", t).lower() in zitiert and len(t) >= 4:
            punkte += 5                      # in Anfuehrungszeichen genannt
        if stab and re.search(re.escape(t), stab, re.I):
            punkte -= 9                      # steht im Stab -> Personenname
        return (-punkte, t)

    eind.sort(key=rang)
    return [t for t, _ in eind][:8]


# --------------------------------------------------------------- Gesamt

def auswerten(fotos: list[dict]) -> dict:
    """
    fotos: [{rolle, zeilen: [{text, hoehe, ...}], text}]
    """
    vorn = [f for f in fotos if f.get("rolle") == "vorderseite"]
    # Steelbooks tragen aussen oft nur Artwork -- dann ist die Disc oder die
    # Innenseite die einzige Textquelle. Sonst bleiben die Kandidaten leer.
    if sum(len(f.get("zeilen") or []) for f in vorn) < 4:
        vorn = fotos
    hinten = [f for f in fotos if f.get("rolle") != "vorderseite"] or fotos

    alle_zeilen = [z["text"] for f in fotos for z in f.get("zeilen", [])]
    nutz = _nutztext(alle_zeilen)
    text_alles = "\n".join(alle_zeilen)
    text_nutz = "\n".join(nutz)
    text_hinten = "\n".join(z["text"] for f in hinten for z in f.get("zeilen", []))

    spuren, strittig = tonspuren(nutz)

    return {
        "ean": ean_reparieren(text_alles),
        "titel_kandidaten": titel_kandidaten(
            [z for f in vorn for z in f.get("zeilen", [])], text_hinten),
        "laufzeit_min": laufzeit(text_nutz),
        "medium": medium(text_alles),
        "fsk": fsk(text_alles),
        "regionalcode": regionalcode(text_alles),
        "label": label(text_alles),
        "bonus": bonus(nutz),
        "untertitel": untertitel(nutz),
        "tonspuren": spuren,
        "ton_strittig": strittig,
        # Mehrere verschiedene Laufzeiten heisst Boxset -- die Felder oben
        # beschreiben dann nur den ersten Film und muessen aufgeteilt werden.
        "laufzeiten": laufzeiten(text_nutz),
        "filmanzahl": filmanzahl(text_alles),
        "volltext": text_alles[:6000],
        # Nur die Zeilen in Grossschrift. Boxen listen ihre Filme dort auf,
        # waehrend eine Fortsetzung ihren Vorgaenger im Fliesstext erwaehnt
        # ("Nach den Ereignissen von Terminator ...") -- das ist keine Box.
        "volltext_gross": "\n".join(
            z for z in alle_zeilen
            if sum(c.isupper() for c in z) >= max(3, sum(c.islower() for c in z)))[:6000],
        "klappentext": klappentext(nutz),
        "personen": personen(nutz, text_hinten),
        **bild(text_nutz),
    }


# --------------------------------------------------- Zwei Discs in einem Vorgang

def filmanzahl(text: str) -> int | None:
    """
    Anzahl der Filme, wie sie auf der Huelle steht.

    Boxsets nennen sie oft ausdruecklich ("5 - MOVIE COLLECTION", "ALLE 5
    FILME"), waehrend Laufzeiten fehlen koennen -- die Jurassic-World-Box hat
    genau das Problem und wurde deshalb als ein einzelner Film erfasst.
    """
    for muster in (r"(\d{1,2})\s*[-–]?\s*movie[- ]collection",
                   r"alle\s+(\d{1,2})\s+filme",
                   r"(\d{1,2})\s*filme\s+auf",
                   r"(\d{1,2})\s*[-–]?\s*film[- ]collection",
                   r"komplettbox.{0,20}?(\d{1,2})\s*film",
                   r"alle\s+(\d{1,2})\s+kinofilme",
                   r"(\d{1,2})\s*(?:filme|movies)\s*(?:auf|in|inkl)",
                   r"komplette?\s+(\d{1,2})er?[- ]box"):
        m = re.search(muster, text, re.I)
        if m and 2 <= int(m.group(1)) <= 12:
            return int(m.group(1))
    # Wortformen ohne Ziffer
    for wort, n in (("quadrologie", 4), ("quadrilogie", 4), ("tetralogie", 4),
                    ("trilogie", 3), ("doppelbox", 2), ("double feature", 2)):
        if re.search(rf"\b{wort}\b", text, re.I):
            return n
    for muster in (r"$^",):
        m = re.search(muster, text, re.I)
        if m and 2 <= int(m.group(1)) <= 12:
            return int(m.group(1))
    return None


def teilung_erkennen(fotos: list[dict]) -> int | None:
    """
    Erkennt, ob in einem Vorgang zwei Discs stecken -- der haeufigste
    Bedienfehler: einmal "Fertig" vergessen.

    Signal ist die Textmenge. Rueckseiten tragen den kompletten technischen
    Block und liefern viel Text, Vorderseiten fast nichts. Bei "vorn, hinten,
    vorn, hinten" bricht die Zeilenzahl in der Mitte scharf ein.

    Bewusst nur die Mitte pruefen: Boxsets haben ebenfalls kurze Zusatzfotos,
    aber nicht als saubere Haelfte (Panem: 9/47/3/7/11/36 -> keine Teilung).

    Rueckgabe: Fotonummer (1-basiert), ab der die zweite Disc beginnt.
    """
    n = len(fotos)
    if n < 4 or n % 2 != 0:
        return None
    zeilen = [len(f.get("zeilen") or []) for f in fotos]
    i = n // 2                      # 0-basiert: erstes Foto der zweiten Haelfte
    vorne, davor = zeilen[i], zeilen[i - 1]
    if vorne <= 25 and davor >= 25 and davor >= 2 * vorne:
        return i + 1
    return None
