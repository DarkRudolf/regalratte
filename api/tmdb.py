"""
TMDB-Anbindung. Liefert Poster, Beschreibung, Genre, Cast, Regie.

Barcode kennt TMDB nicht (offiziell bestaetigt), deshalb laeuft der Abgleich
ueber Titelkandidaten aus der OCR plus unscharfem Vergleich.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import urllib.parse
import urllib.request

BASIS = "https://api.themoviedb.org/3"
BILD = "https://image.tmdb.org/t/p"
TOKEN = (os.environ.get("TMDB_TOKEN") or "").strip()


class KeinToken(RuntimeError):
    pass


def _hole(pfad: str, **params) -> dict:
    if not TOKEN:
        raise KeinToken("TMDB_TOKEN ist nicht gesetzt")
    params.setdefault("language", "de-DE")
    url = f"{BASIS}{pfad}?{urllib.parse.urlencode(params)}"
    kopf = {"Accept": "application/json"}
    # Lesezugriffs-Token (v4) als Bearer, kurzer v3-Schluessel als Parameter
    if TOKEN.startswith("ey"):
        kopf["Authorization"] = f"Bearer {TOKEN}"
    else:
        url += "&api_key=" + urllib.parse.quote(TOKEN)
    req = urllib.request.Request(url, headers=kopf)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def _saeubern(titel: str) -> str:
    """Verpackungs-Beiwerk entfernen, sonst findet TMDB nichts."""
    t = titel
    t = re.sub(r"\b(4k\s*)?ultra\s*hd\b|\buhd\b|\bblu-?\s?ray\b|\bdvd\b|\bbd\b", " ", t, flags=re.I)
    t = re.sub(r"\b(limited|special|collector'?s?|premium|steelbook|mediabook|digibook|"
               r"exklusiv|edition|extended|kinofassung|director'?s\s*cut|remastered|"
               r"neuauflage|doppel|set|box)\b", " ", t, flags=re.I)
    t = re.sub(r"\(.*?\)|\[.*?\]", " ", t)
    t = re.sub(r"\b\d+\s*discs?\b", " ", t, flags=re.I)
    t = re.sub(r"[_/|]+", " ", t)
    return re.sub(r"\s{2,}", " ", t).strip(" -–—·,.")


def _aehnlich(a: str, b: str) -> float:
    n = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    return difflib.SequenceMatcher(None, n(a), n(b)).ratio()


_STOPP = {"der","die","das","und","ein","eine","einen","einem","einer","dem","den","des",
          "mit","von","für","auf","aus","sich","ist","sie","als","nach","wird","werden",
          "seine","ihre","ihren","seinen","nicht","auch","dass","aber","doch","noch","nur",
          "the","and","for","with","his","her","who","when","that","this","from"}


def _woerter(text: str) -> set[str]:
    return {w for w in re.findall(r"[A-Za-zÄÖÜäöüß]{5,}", (text or "").lower())
            if w not in _STOPP}


def _inhalt_naehe(klappentext: str, overview: str) -> float:
    """
    Wie stark ueberlappt der Klappentext von der Huelle mit der TMDB-Handlung?
    Der entscheidende Zusatzhinweis, wenn der Titel abgeschnitten ist:
    "Gunpowder" trifft sonst einen x-beliebigen Film von 2019 exakt,
    obwohl "Gunpowder Milkshake" gemeint ist.
    """
    a, b = _woerter(klappentext), _woerter(overview)
    if len(a) < 4 or len(b) < 4:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def _namen(leute: list[dict]) -> set[str]:
    return {p["name"].lower() for p in leute}


def _kandidaten_sammeln(kandidaten: list[str]) -> dict[int, dict]:
    """Titelsuche ueber Filme UND Serien -- Dokureihen wie Planet Erde II
    sind auf TMDB keine Filme und blieben sonst unauffindbar."""
    gefunden: dict[int, dict] = {}
    for kand in kandidaten[:6]:
        rein = _saeubern(kand)
        if len(rein) < 2:
            continue
        for pfad, art in (("/search/movie", "movie"), ("/search/tv", "tv")):
            try:
                tr = _hole(pfad, query=rein, include_adult="false").get("results", [])
            except KeinToken:
                raise
            except Exception:
                continue
            for f in tr[:6]:
                titel = f.get("title") or f.get("name") or ""
                orig = f.get("original_title") or f.get("original_name") or ""
                wert = max(_aehnlich(rein, titel), _aehnlich(rein, orig))
                # Ein Bruchstueck, das den Anfang trifft, ist ein guter Hinweis:
                # "Gunpowder" -> "Gunpowder Milkshake"
                if titel.lower().startswith(rein.lower()) and len(rein) >= 5:
                    wert = max(wert, 0.85)
                schluessel = (1 if art == "tv" else 0) * 10_000_000 + f["id"]
                vorher = gefunden.get(schluessel)
                if not vorher or wert > vorher["_titel"]:
                    g = dict(f); g["_titel"] = wert; g["_kand"] = rein; g["_art"] = art
                    g["_id"] = f["id"]
                    g["title"] = titel; g["release_date"] = f.get("release_date") or f.get("first_air_date")
                    gefunden[schluessel] = g
    return gefunden


def suche(kandidaten: list[str], jahr: int | None = None,
          laufzeiten: list[int] | None = None, klappentext: str = "",
          personen: list[str] | None = None) -> dict | None:
    """
    Titelkandidaten gegen TMDB pruefen und den besten Treffer bestimmen.

    Der Titel allein reicht nicht: die OCR liefert oft nur ein Fragment, und ein
    exakter Treffer auf das Fragment schlaegt sonst den richtigen Film. Deshalb
    zaehlen zusaetzlich Handlung, Laufzeit und vor allem die Besetzung.
    """
    personen = personen or []
    gefunden = _kandidaten_sammeln(kandidaten)

    # Rueckweg ueber Personen, wenn die Titelsuche nichts Brauchbares liefert
    # (Logo-Cover, zerschossene OCR wie "Gh® Stbusters").
    if personen and (not gefunden or max(f["_titel"] for f in gefunden.values()) < 0.75):
        for name in personen[:4]:
            try:
                pers = _hole("/search/person", query=name).get("results", [])
            except Exception:
                continue
            if not pers:
                continue
            try:
                werke = _hole(f"/person/{pers[0]['id']}/movie_credits").get("cast", [])
            except Exception:
                continue
            for f in werke[:40]:
                schluessel = f["id"]
                if schluessel in gefunden:
                    continue
                g = dict(f); g["_titel"] = 0.30; g["_kand"] = name; g["_art"] = "movie"
                g["_id"] = f["id"]; g["title"] = f.get("title", "")
                gefunden[schluessel] = g

    if not gefunden:
        return None

    def grundwert(f: dict) -> float:
        w = f["_titel"]
        w += min(f.get("popularity", 0) / 400, 0.10)
        w += _inhalt_naehe(klappentext, f.get("overview", "")) * 0.9
        if jahr and (f.get("release_date") or "")[:4].isdigit():
            w += 0.12 if abs(int(f["release_date"][:4]) - jahr) <= 1 else -0.15
        return w

    reihe = sorted(gefunden.values(), key=grundwert, reverse=True)[:6]

    bester, bestwert = None, -9.0
    for f in reihe:
        w = grundwert(f)
        pfad = "/tv/" if f["_art"] == "tv" else "/movie/"
        try:
            d = _hole(f"{pfad}{f['_id']}", append_to_response="credits")
        except Exception:
            d = {}
        dauer = d.get("runtime") or (d.get("episode_run_time") or [0])[0] or 0
        if laufzeiten and dauer:
            ab = min(abs(dauer - l) for l in laufzeiten)
            w += 0.45 if ab <= 3 else (0.15 if ab <= 8 else (-0.45 if ab > 20 else 0))
            f["_laufzeit"] = dauer
        # Besetzung ist der haerteste Unterscheider
        if personen:
            besetzung = _namen(d.get("credits", {}).get("cast", [])[:15]) | \
                        _namen(d.get("credits", {}).get("crew", [])[:20])
            treffer = sum(1 for n in personen if n.lower() in besetzung)
            if treffer:
                w += min(treffer * 0.55, 1.4)
                f["_personen"] = treffer
        if w > bestwert:
            bester, bestwert = f, w

    if not bester or bestwert < 0.55:
        return None
    bester.setdefault("id", bester["_id"])
    return {"treffer": bester, "punkte": round(bestwert, 3),
            "kandidat": bester.get("_kand"), "art": bester["_art"],
            "personen_treffer": bester.get("_personen", 0)}


def details(tmdb_id: int, art: str = "movie") -> dict:
    pfad = "/tv/" if art == "tv" else "/movie/"
    d = _hole(f"{pfad}{tmdb_id}", append_to_response="credits,keywords")
    rollen = {"Director": "regie", "Screenplay": "drehbuch", "Writer": "drehbuch",
              "Original Music Composer": "musik", "Director of Photography": "kamera"}
    besetzung = [
        {"tmdb_id": p["id"], "name": p["name"], "figur": p.get("character"),
         "reihenfolge": p.get("order", 999), "bild": p.get("profile_path"),
         "art": "schauspieler"}
        for p in d.get("credits", {}).get("cast", [])[:12]
    ]
    crew = [
        {"tmdb_id": p["id"], "name": p["name"], "figur": None, "reihenfolge": i,
         "bild": p.get("profile_path"), "art": rollen[p["job"]]}
        for i, p in enumerate(d.get("credits", {}).get("crew", []))
        if p.get("job") in rollen
    ][:10]
    if art == "tv":
        for s in d.get("created_by", [])[:3]:
            crew.append({"tmdb_id": s["id"], "name": s["name"], "figur": None,
                         "reihenfolge": 0, "bild": s.get("profile_path"), "art": "regie"})

    datum = d.get("release_date") or d.get("first_air_date") or ""
    return {
        "tmdb_id": d["id"],
        "imdb_id": d.get("imdb_id"),
        "titel": d.get("title") or d.get("name"),
        "originaltitel": d.get("original_title") or d.get("original_name"),
        "jahr": int(datum[:4]) if datum[:4].isdigit() else None,
        "beschreibung": d.get("overview"),
        "genres": [g["name"] for g in d.get("genres", [])],
        "laufzeit_tmdb": d.get("runtime") or (d.get("episode_run_time") or [None])[0],
        "poster_pfad": f"{BILD}/w780{d['poster_path']}" if d.get("poster_path") else None,
        "backdrop_pfad": f"{BILD}/w1280{d['backdrop_path']}" if d.get("backdrop_path") else None,
        "tmdb_wertung": round(d.get("vote_average") or 0, 1) or None,
        "reihe": (d.get("belongs_to_collection") or {}).get("name"),
        "_collection_id": (d.get("belongs_to_collection") or {}).get("id"),
        "_schlagworte": [{"id": k["id"], "name": k["name"]}
                         for k in (d.get("keywords", {}).get("keywords")
                                   or d.get("keywords", {}).get("results") or [])],
        "personen": besetzung + crew,
    }


def reihe_teile(collection_id: int) -> list[dict]:
    """
    Alle Filme einer TMDB-Filmreihe, nach Erscheinung sortiert.
    Grundlage fuer die Aufteilung von Boxsets: die Huelle nennt mehrere
    Laufzeiten, die Reihe liefert die zugehoerigen Filme.
    """
    try:
        d = _hole(f"/collection/{collection_id}")
    except Exception:
        return []
    teile = []
    for f in d.get("parts", []):
        try:
            voll = _hole(f"/movie/{f['id']}")
        except Exception:
            continue
        # Poster mitnehmen: die Reihen-Ansicht in der Detailkarte zeigt sonst
        # nur schwarze Kacheln. TMDB liefert nur den Pfad, die Basis-URL
        # muss dran.
        pfad = f.get("poster_path") or voll.get("poster_path")
        teile.append({"tmdb_id": f["id"], "titel": f.get("title"),
                      "jahr": (f.get("release_date") or "")[:4],
                      "poster": f"{BILD}/w342{pfad}" if pfad else None,
                      # Unveroeffentlichte Teile melden Laufzeit 0 -- das verletzt die
                      # Plausibilitaetspruefung in der Datenbank.
                      "laufzeit": voll.get("runtime") or None})
    return sorted(teile, key=lambda t: t["jahr"] or "9999")


def verfuegbar() -> bool:
    return bool(TOKEN)


# Schlagworte, die kein Franchise beschreiben, sondern eine Eigenschaft.
GENERISCH = {
    "superhero", "based on comic", "based on novel or book", "sequel", "prequel",
    "duringcreditsstinger", "aftercreditsstinger", "woman director", "remake",
    "dystopia", "based on video game", "3d", "imax", "based on true story",
    "violence", "martial arts", "time travel", "post-apocalyptic future",
    "masked superhero", "superhero team", "anti hero", "based on young adult novel",
}


# Ein Franchise erkennt man am Namen, nicht an der Groesse: "monster" hat
# auch 60 Filme, ist aber ein Thema. TMDB benennt Franchise-Schlagworte
# entweder mit "universe"/"verse" oder als feststehenden Reihennamen.
_FRANCHISE_MUSTER = re.compile(r"universe|[a-z]verse\b|saga|franchise", re.I)
_FRANCHISE_NAMEN = {
    "star wars", "james bond", "middle earth", "wizarding world", "harry potter",
    "star trek", "jurassic park", "x-men", "transformers", "fast and furious",
    "mission impossible", "john wick", "planet of the apes", "godzilla", "king kong",
    "the terminator", "die hard", "rocky", "indiana jones", "ghostbusters",
    "back to the future", "the matrix", "pirates of the caribbean", "despicable me",
    "toy story", "shrek", "ice age", "kung fu panda", "how to train your dragon",
    "the hunger games", "twilight", "divergent", "resident evil", "underworld",
    "the purge", "saw", "scream", "halloween", "final destination", "predator",
}


def ist_franchise(name: str) -> bool:
    n = name.lower().strip()
    if n in GENERISCH:
        return False
    return bool(_FRANCHISE_MUSTER.search(n)) or any(f in n for f in _FRANCHISE_NAMEN)





def franchise_filme(schlagwort_id: int, hoechstens: int = 120) -> list[dict]:
    """
    Alle Filme zu einem Franchise-Schlagwort. Kurzfilme und Beiwerk fliegen
    raus -- das MCU-Schlagwort haengt auch an Making-ofs wie "I Am Iron Man".
    """
    aus, seite = [], 1
    while seite <= 6:
        try:
            d = _hole("/discover/movie", with_keywords=str(schlagwort_id),
                      sort_by="primary_release_date.asc", page=seite,
                      # Kurzfilme raus -- am MCU-Schlagwort haengen auch die
                      # "Marvel One-Shots" und Making-ofs.
                      **{"vote_count.gte": "50", "with_runtime.gte": "70"})
        except Exception:
            break
        for f in d.get("results", []):
            aus.append({"tmdb_id": f["id"], "titel": f.get("title"),
                        "jahr": int((f.get("release_date") or "0000")[:4] or 0) or None,
                        "poster": f"{BILD}/w185{f['poster_path']}" if f.get("poster_path") else None,
                        "beliebtheit": round(f.get("popularity") or 0, 1)})
        if seite >= (d.get("total_pages") or 1) or len(aus) >= hoechstens:
            break
        seite += 1
    return aus[:hoechstens]


def _flach(t: str) -> str:
    t = (t or "").lower()
    for a, b in (("ä","a"),("ö","o"),("ü","u"),("ß","ss"),("é","e"),("è","e"),("á","a")):
        t = t.replace(a, b)
    return re.sub(r"[^a-z0-9]", "", t)


def titel_erwaehnt(titel: str, text: str) -> bool:
    """
    Steht dieser Filmtitel im Huellentext?

    Der staerkste Hinweis auf ein Boxset: die Rueckseite zaehlt ihre Filme
    namentlich auf ("MEN IN BLACK / MEN IN BLACK II / MEN IN BLACK 3").
    Verglichen wird ohne Satzzeichen und Umlaute, weil die OCR beides
    unzuverlaessig liefert. Untertitel nach dem Bindestrich werden ignoriert,
    deutsche Huellen kuerzen sie oft weg.
    """
    # Zeilenweise vergleichen: eine Box listet ihre Filme als eigene Zeile,
    # eine Fortsetzung erwaehnt den Vorgaenger mitten im Satz ("Nach den
    # Ereignissen von Terminator ..."). Nur der Listeneintrag zaehlt.
    zeilen = [(_flach(z), len(_flach(z))) for z in (text or "").split("\n")]
    teile = re.split(r"\s*[-–:]\s+", titel or "", maxsplit=1)
    # Bewusst OHNE den Teil vor dem Trenner: "Men in Black" wuerde sonst auch
    # "Men in Black: International" als enthalten melden.
    kandidaten = {titel}
    if len(teile) > 1 and len(teile[1]) >= 8:
        # Der Untertitel ist bei Fortsetzungen das Unterscheidende
        # ("Die Gefaehrten", "Die zwei Tuerme") und steht auf Boxen oft
        # allein, ohne den Reihennamen davor.
        kandidaten.add(teile[1])
    # Fuehrende Artikel weglassen -- Huellen kuerzen sie regelmaessig weg
    for k in list(kandidaten):
        ohne = re.sub(r"^(der|die|das|the)\s+", "", k or "", flags=re.I)
        kandidaten.add(ohne)
    for kandidat in kandidaten:
        k = _flach(kandidat)
        if len(k) < 6:
            continue
        for z, laenge in zeilen:
            # Die Zeile muss im Wesentlichen aus dem Titel bestehen,
            # nicht ihn nur irgendwo enthalten.
            if k in z and laenge <= len(k) * 1.8 + 12:
                return True
    return False
