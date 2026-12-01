"""
Filmsammlung — Erfassungs-API

Zweck dieser Stufe: Fotos vom Handy sicher einsammeln. Auswertung laeuft spaeter,
weil das Foto die Quelle ist und jederzeit neu ausgewertet werden kann.

Ein Vorgang = eine Disc = 1..n Fotos, die gemeinsam ausgewertet werden.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ExifTags
from psycopg_pool import ConnectionPool
from psycopg.rows import dict_row
from psycopg.types.json import Json

import aktionen
import parser
import preis
import rip
import tmdb

DSN = os.environ["DB_DSN"]
FOTO_PFAD = Path(os.environ.get("FOTO_PFAD", "/fotos"))
NUTZER = os.environ.get("NUTZER_ID", "11111111-1111-1111-1111-111111111111")
# Fotos, die weniger als so weit auseinanderliegen, gehoeren vermutlich
# zur selben Huelle. Dazwischen liegt der Griff ins Regal.
GRUPPEN_FENSTER = timedelta(seconds=int(os.environ.get("GRUPPEN_SEKUNDEN", "20")))

pool = ConnectionPool(DSN, min_size=1, max_size=8, kwargs={"row_factory": dict_row})
app = FastAPI(title="Filmsammlung", docs_url="/api/docs")

FOTO_PFAD.mkdir(parents=True, exist_ok=True)

EXIF_DATETIME = next(k for k, v in ExifTags.TAGS.items() if v == "DateTimeOriginal")


# ----------------------------------------------------------------- Helfer

def _aufnahmezeit(img: Image.Image) -> datetime | None:
    """EXIF-Aufnahmezeit, Grundlage fuer die Zeitstempel-Gruppierung."""
    try:
        exif = img.getexif()
        roh = exif.get(EXIF_DATETIME)
        if roh:
            return datetime.strptime(str(roh), "%Y:%m:%d %H:%M:%S")
    except Exception:
        pass
    return None


def _speichern(daten: bytes) -> dict:
    """Original ablegen, Masse und Schaerfe bestimmen."""
    sha = hashlib.sha256(daten).hexdigest()
    img = Image.open(io.BytesIO(daten))
    img.load()

    jetzt = datetime.now()
    ordner = FOTO_PFAD / f"{jetzt:%Y}" / f"{jetzt:%m}"
    ordner.mkdir(parents=True, exist_ok=True)
    ziel = ordner / f"{sha[:16]}.jpg"

    if not ziel.exists():
        # Als JPEG normalisieren (HEIC vom iPhone kommt so schon konvertiert an,
        # PNG-Screenshots wuerden sonst riesig liegen bleiben).
        rgb = img.convert("RGB")
        rgb.save(ziel, "JPEG", quality=92, optimize=True)

    return {
        "pfad": str(ziel.relative_to(FOTO_PFAD)),
        "sha256": sha,
        "breite": img.width,
        "hoehe": img.height,
        "aufgenommen_am": _aufnahmezeit(img),
        # Grobe Schaerfe-Warnung: sehr kleine Bilder taugen nicht fuer OCR.
        "scharf": img.width >= 1200 and img.height >= 1200,
    }


def _vorgang_anlegen(cur, modus: str, kanal: str) -> str:
    cur.execute(
        """INSERT INTO film.vorgang (nutzer_id, modus, quelle_kanal, status)
           VALUES (%s, %s, %s, 'neu') RETURNING id""",
        (NUTZER, modus, kanal),
    )
    return str(cur.fetchone()["id"])


# ---------------------------------------------------------------- Endpunkte

# ---------------------------------------------------------------- Wunschliste

BARK_URL = os.environ.get("BARK_URL", "").rstrip("/")
BARK_KEY = os.environ.get("BARK_KEY", "")


def _bark(titel: str, text: str, url: str | None = None) -> None:
    """Push aufs iPhone. Stillschweigend nichts tun, wenn nicht eingerichtet."""
    if not (BARK_URL and BARK_KEY):
        return
    import urllib.parse
    import urllib.request
    ziel = f"{BARK_URL}/{BARK_KEY}/{urllib.parse.quote(titel)}/{urllib.parse.quote(text)}"
    frage = {"group": "Filmsammlung", "level": "timeSensitive"}
    if url:
        frage["url"] = url
    try:
        urllib.request.urlopen(f"{ziel}?{urllib.parse.urlencode(frage)}", timeout=8).read()
    except Exception:
        pass


def _film_zu_titel(cur, titel: str, jahr: int | None = None) -> tuple[str | None, str]:
    """
    Freitext auf TMDB nachschlagen. Gibt (film_id, sauberer Titel).

    Eine Jahreszahl im Text wird als Jahresangabe gelesen und aus dem Titel
    entfernt: "Nosferatu 2024" trifft sonst den Untoten von 1979.
    """
    if jahr is None:
        # Nur echte Jahreszahlen. "Blade Runner 2049" ist ein Titel, kein
        # Erscheinungsjahr -- deshalb die Obergrenze bei naechstes Jahr + 2.
        obergrenze = datetime.now().year + 2
        for m in re.finditer(r"\b(19\d{2}|20\d{2})\b", titel or ""):
            wert = int(m.group(1))
            rest = (titel[:m.start()] + " " + titel[m.end():]).strip()
            # "2012" ist selbst der Titel -- wer nichts uebrig laesst, meint
            # keine Jahresangabe.
            if 1900 <= wert <= obergrenze and len(rest) >= 2:
                jahr = wert
                titel = rest
                break
    sauber = preis.titel_saeubern(titel)
    if not tmdb.verfuegbar() or len(sauber) < 3:
        return None, sauber or titel
    try:
        treffer = tmdb.suche([sauber], jahr=jahr)
    except Exception:
        return None, sauber
    if not treffer:
        return None, sauber
    d = tmdb.details(treffer["treffer"]["_id"], treffer.get("art", "movie"))
    return _film_sichern(cur, d), d["titel"]


def _preis_merken(cur, wid: str, ergebnis: dict) -> None:
    if not ergebnis.get("preis_cent"):
        return
    cur.execute(
        """INSERT INTO film.preisbeobachtung
             (wunsch_id, haendler, preis_cent, url, verfuegbar, tag)
           VALUES (%s,%s,%s,%s,%s,current_date)
           ON CONFLICT (wunsch_id, haendler, tag) WHERE wunsch_id IS NOT NULL DO UPDATE
             SET preis_cent = EXCLUDED.preis_cent, url = EXCLUDED.url,
                 verfuegbar = EXCLUDED.verfuegbar, gesehen_am = now()""",
        (wid, ergebnis["haendler"], ergebnis["preis_cent"],
         ergebnis.get("url"), ergebnis.get("verfuegbar")))


@app.post("/api/wunsch")
def wunsch_neu(link: str = Form(""), titel: str = Form(""), tmdb_id: int = Form(0),
               art: str = Form("movie"), medium: str = Form(""),
               zielpreis: str = Form(""), prioritaet: int = Form(3),
               notiz: str = Form("")):
    """
    Wunsch anlegen -- aus einem Shop-Link, einem Titel oder einer TMDB-ID.

    Ein Wunsch ist kein Release: Marco besitzt die Huelle ja nicht. Deshalb
    reicht ein Titel, und Cover plus Beschreibung kommen ueber TMDB dazu,
    sobald sich der Film zuordnen laesst.
    """
    gelesen = preis.lesen(link) if link.strip() else None
    ziel_cent = None
    if zielpreis.strip():
        ziel_cent = preis._cent(zielpreis)

    with pool.connection() as con, con.cursor() as cur:
        fid, name = None, (titel.strip() or "")
        if tmdb_id:
            d = tmdb.details(tmdb_id, art)
            fid, name = _film_sichern(cur, d), d["titel"]
        elif name:
            fid, name = _film_zu_titel(cur, name)
        elif gelesen and gelesen.get("titel"):
            fid, name = _film_zu_titel(cur, gelesen["titel"])
            # Shop-Seiten ohne sauberen Produkttitel (Kategorieseiten, Suchen)
            # liefern Muell wie "Filme online kaufen - jpc.de". Lieber ehrlich
            # kennzeichnen als so in der Liste stehen lassen.
            if not fid and len(name) > 60:
                name = name[:60].rstrip() + " …"

        if not name:
            raise HTTPException(400, "Weder Titel noch brauchbarer Link")

        cur.execute(
            """INSERT INTO film.wunsch
                 (nutzer_id, film_id, titel, medium, link, quelle,
                  zielpreis_cent, prioritaet, notiz)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (NUTZER, fid, name, medium or None, link.strip() or None,
             "link" if link.strip() else ("tmdb" if tmdb_id else "hand"),
             ziel_cent, max(1, min(5, prioritaet)), notiz.strip() or None))
        wid = str(cur.fetchone()["id"])
        if gelesen:
            _preis_merken(cur, wid, gelesen)
            # Shop-Produktbild als lokales Cover -- fuer Box-Sets die einzige
            # Quelle, weil TMDB fuer eine Box kein Poster hat. Fehler still
            # schlucken: ein fehlendes Bild darf den Wunsch nie kippen.
            if gelesen.get("bild_url"):
                try:
                    geladen = preis.bild_laden(gelesen["bild_url"])
                    if geladen:
                        roh, endung = geladen
                        rel = f"wunsch/{wid}{endung}"
                        ziel = FOTO_PFAD / rel
                        ziel.parent.mkdir(parents=True, exist_ok=True)
                        ziel.write_bytes(roh)
                        cur.execute(
                            "UPDATE film.wunsch SET foto_pfad=%s WHERE id=%s",
                            (rel, wid))
                except Exception:
                    pass

    return {"id": wid, "titel": name, "film_erkannt": bool(fid),
            "preis": (gelesen or {}).get("preis_cent"),
            "haendler": (gelesen or {}).get("haendler"),
            "hinweis": (gelesen or {}).get("fehler")}


@app.post("/api/wunsch/foto")
async def wunsch_foto(datei: UploadFile = File(...), notiz: str = Form("")):
    """
    Im Laden abfotografiert. Der Titel kommt spaeter vom Bild-Modell.

    Bewusst derselbe Ablauf wie beim Erfassen: erst speichern, dann in Ruhe
    erkennen. Im Media Markt zaehlt, dass es mit einem Griff erledigt ist.
    """
    meta = _speichern(await datei.read())
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """INSERT INTO film.wunsch (nutzer_id, titel, foto_pfad, quelle, notiz)
               VALUES (%s, %s, %s, 'foto', %s) RETURNING id""",
            (NUTZER, "wird erkannt …", meta["pfad"], notiz.strip() or None))
        wid = str(cur.fetchone()["id"])
    return {"id": wid, "foto": meta["pfad"]}


@app.get("/api/wunsch_arbeit")
def wunsch_arbeit():
    """Naechstes Wunsch-Foto fuers Bild-Modell."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT id, foto_pfad FROM film.wunsch
                WHERE quelle = 'foto' AND foto_pfad IS NOT NULL
                  AND (titel IS NULL OR titel = 'wird erkannt …')
                  AND erledigt_am IS NULL
                ORDER BY erstellt_am LIMIT 1""")
        z = cur.fetchone()
        return {"wunsch": str(z["id"]), "foto": z["foto_pfad"]} if z else {"wunsch": None}


@app.post("/api/wunsch/{wid}/erkannt")
def wunsch_erkannt(wid: str, nutzlast: dict):
    """Antwort des Bild-Modells auf ein Wunsch-Foto."""
    titel = (nutzlast.get("titel") or "").strip()
    jahr = nutzlast.get("jahr")
    with pool.connection() as con, con.cursor() as cur:
        if not titel or titel.lower() in ("unbekannt", "unknown", "?"):
            cur.execute("UPDATE film.wunsch SET titel='nicht erkannt' WHERE id=%s", (wid,))
            return {"gesetzt": False}
        fid, name = _film_zu_titel(cur, titel, jahr if isinstance(jahr, int) else None)
        cur.execute("UPDATE film.wunsch SET titel=%s, film_id=%s WHERE id=%s",
                    (name, fid, wid))
    return {"gesetzt": True, "titel": name, "film_erkannt": bool(fid)}


@app.get("/api/wunschliste")
def wunschliste():
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT * FROM film.v_wunschliste WHERE nutzer_id=%s", (NUTZER,))
        return cur.fetchall()


@app.patch("/api/wunsch/{wid}")
def wunsch_aendern(wid: str, zielpreis: str | None = None, prioritaet: int | None = None,
                   link: str | None = None, notiz: str | None = None,
                   erledigt: bool = False):
    with pool.connection() as con, con.cursor() as cur:
        if zielpreis is not None:
            cur.execute("UPDATE film.wunsch SET zielpreis_cent=%s WHERE id=%s",
                        (preis._cent(zielpreis), wid))
        if prioritaet is not None:
            cur.execute("UPDATE film.wunsch SET prioritaet=%s WHERE id=%s",
                        (max(1, min(5, prioritaet)), wid))
        if link is not None:
            cur.execute("UPDATE film.wunsch SET link=%s WHERE id=%s", (link or None, wid))
        if notiz is not None:
            cur.execute("UPDATE film.wunsch SET notiz=%s WHERE id=%s", (notiz or None, wid))
        if erledigt:
            cur.execute("UPDATE film.wunsch SET erledigt_am=now() WHERE id=%s", (wid,))
    return {"ok": True}


@app.delete("/api/wunsch/{wid}")
def wunsch_weg(wid: str):
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("DELETE FROM film.wunsch WHERE id=%s AND nutzer_id=%s", (wid, NUTZER))
    return {"geloescht": True}


@app.get("/api/wunsch/{wid}/preise")
def wunsch_preise(wid: str):
    """Preisverlauf eines Wunsches -- fuer die kleine Kurve in der Karte."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT haendler, preis_cent, url, gesehen_am
                 FROM film.preisbeobachtung WHERE wunsch_id=%s
                ORDER BY gesehen_am""", (wid,))
        return cur.fetchall()


@app.get("/api/aktionen")
def aktionen_lesen(nur_aktionen: bool = True, limit: int = 40):
    """
    Buendel-Aktionen aus den Schnaeppchen-Feeds, abgeglichen mit der Wunschliste.

    Der Markt fuer physische Medien laeuft ueber Aktionen, nicht ueber einzelne
    Preisrutsche: "3 fuer 2", "5 Blu-rays fuer 25 Euro", versandkostenfreie
    Wochenenden. Genau dann wird gekauft.
    """
    try:
        gefunden = aktionen.sammeln(nur_aktionen=nur_aktionen)[:limit]
    except Exception as e:
        return {"aktionen": [], "fehler": f"{type(e).__name__}"}

    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT * FROM film.v_wunschliste WHERE nutzer_id=%s", (NUTZER,))
        wunsch = cur.fetchall()

    for a in gefunden:
        # Passt einer meiner Wunschtitel namentlich zum Angebot?
        text = _flach(a["titel"] + " " + a["text"])
        a["treffer"] = [w["titel"] for w in wunsch
                        if w["titel"] and len(_flach(w["titel"])) >= 6
                        and _flach(w["titel"]) in text]
        # Und wenn es ein Buendel ist: welche drei nehme ich?
        a["vorschlag"] = aktionen.bundel_vorschlag(a.get("aktion") or "", wunsch)
    return {"aktionen": gefunden, "wunschliste": len(wunsch), "fehler": None}


@app.post("/api/aktionen_melden")
def aktionen_melden(limit: int = 40):
    """
    Aktionen ansehen und die lohnenden per Push melden.

    Gemeldet wird nur, was mit der Wunschliste zu tun hat -- entweder passt
    ein Titel namentlich, oder es ist ein Buendel, fuer das sich eine
    Kombination rechnet. Alles andere waere Werbung.
    """
    d = aktionen_lesen(nur_aktionen=True, limit=limit)
    gemeldet, uebersprungen = [], {"lokal": 0, "schon": 0, "zu_klein": 0}

    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT schluessel FROM film.aktion_gemeldet "
                    "WHERE gemeldet_am > now() - interval '30 days'")
        bekannt = {z["schluessel"] for z in cur.fetchall()}

    for a in d["aktionen"]:
        # Vor Ort ist nur in der Naehe interessant -- steht in der App,
        # geht aber nicht aufs Handy.
        if a.get("lokal"):
            uebersprungen["lokal"] += 1
            continue
        schluessel = re.sub(r"[^a-z0-9]", "", (a["titel"] or "").lower())[:80]
        if schluessel in bekannt:
            uebersprungen["schon"] += 1
            continue
        # Lohnt es sich? Entweder es betrifft die Wunschliste, oder es ist
        # ein echtes Buendel bzw. ein ordentlicher Rabatt.
        prozent = re.match(r"(\d+) % Rabatt", a.get("aktion") or "")
        stark = (a["treffer"] or a.get("vorschlag")
                 or "für" in (a.get("aktion") or "")
                 or (prozent and int(prozent.group(1)) >= 30))
        if not stark:
            uebersprungen["zu_klein"] += 1
            continue
        if a.get("vorschlag"):
            v = a["vorschlag"]
            text = (f"{', '.join(v['titel'])} — zahlst {v['zahlst_cent']/100:.2f} €"
                    f" statt {v['voll_cent']/100:.2f} €")
        elif a["treffer"]:
            text = "Aus deiner Liste: " + ", ".join(a["treffer"][:3])
        else:
            text = (a["titel"] or "")[:140]
        # Der Zeitraum gehoert in die Ueberschrift: "3 fuer 2" ist eine
        # Nachricht, "3 fuer 2, 3.8. bis 7.8." ist ein Termin.
        # Ohne erkannten Haendler nicht "unbekannt" in die Push schreiben.
        titel = (f"{a['haendler']}: {a['aktion']}" if a["haendler"] != "unbekannt"
                 else str(a["aktion"]))
        if a.get("zeitraum"):
            titel += f" ({a['zeitraum']})"
        _bark(titel, text, a.get("link"))
        gemeldet.append({"titel": titel, "text": text, "link": a.get("link")})
        with pool.connection() as con, con.cursor() as cur:
            cur.execute(
                """INSERT INTO film.aktion_gemeldet
                     (schluessel, titel, haendler, aktion, zeitraum, link)
                   VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                (schluessel, a["titel"], a.get("haendler"), a.get("aktion"),
                 a.get("zeitraum"), a.get("link")))
    return {"geprueft": len(d["aktionen"]), "gemeldet": len(gemeldet),
            "uebersprungen": uebersprungen, "meldungen": gemeldet}


@app.post("/api/preise_pruefen")
def preise_pruefen(wid: str = "", nur_faellige: bool = True):
    """
    Preise nachsehen und bei einem guten Kurs pushen.

    Gemeldet wird nur, was Marco wirklich weiterbringt: Zielpreis erreicht
    oder neuer Tiefstand. Sonst waere die Meldung nach drei Tagen Rauschen.
    """
    with pool.connection() as con, con.cursor() as cur:
        bedingung = "w.id = %s" if wid else (
            "w.erledigt_am IS NULL AND w.link IS NOT NULL" +
            (" AND (p.zuletzt IS NULL OR p.zuletzt < now() - interval '18 hours')"
             if nur_faellige else ""))
        cur.execute(
            f"""SELECT w.id, w.titel, w.link, w.zielpreis_cent,
                       (SELECT min(preis_cent) FROM film.preisbeobachtung b
                         WHERE b.wunsch_id = w.id) AS bisher_bester
                  FROM film.wunsch w
                  LEFT JOIN (SELECT wunsch_id, max(gesehen_am) AS zuletzt
                               FROM film.preisbeobachtung GROUP BY wunsch_id) p
                         ON p.wunsch_id = w.id
                 WHERE {bedingung}""",
            (wid,) if wid else ())
        offen = cur.fetchall()

    geprueft, meldungen = 0, []
    for w in offen:
        if not w["link"]:
            continue
        erg = preis.lesen(w["link"])
        geprueft += 1
        if not erg.get("preis_cent"):
            continue
        cent, bester = erg["preis_cent"], w["bisher_bester"]
        with pool.connection() as con, con.cursor() as cur:
            _preis_merken(cur, str(w["id"]), erg)
        grund = None
        if w["zielpreis_cent"] and cent <= w["zielpreis_cent"]:
            grund = f"Zielpreis erreicht ({cent/100:.2f} €)"
        elif bester and cent < bester:
            grund = f"Tiefstand — {cent/100:.2f} € statt {bester/100:.2f} €"
        if grund:
            meldungen.append({"titel": w["titel"], "grund": grund,
                              "preis_cent": cent, "haendler": erg["haendler"]})
            _bark(w["titel"], f"{grund} bei {erg['haendler']}", w["link"])
    return {"geprueft": geprueft, "meldungen": meldungen}


@app.post("/api/angebote_suchen")
def angebote_suchen(wid: str = ""):
    """Taeglicher Angebots-Scan: fuer jeden Wunsch auf Amazon nach UHD- und
    Blu-ray-Angeboten suchen, den NEU-Bestpreis je Medium merken und bei
    Zielpreis oder Tiefstand per Bark pushen.

    Gebrauchte Angebote fallen ueber die Buy-Box-Preislogik ohnehin raus.
    Jeder Titel ist in try/except gekapselt -- ein Aussetzer bei Amazon
    darf den Lauf nicht abbrechen.
    """
    with pool.connection() as con, con.cursor() as cur:
        if wid:
            cur.execute("SELECT id, titel, zielpreis_cent, link, quelle, foto_pfad "
                        "FROM film.wunsch WHERE id=%s", (wid,))
        else:
            cur.execute("SELECT id, titel, zielpreis_cent, link, quelle, foto_pfad "
                        "FROM film.wunsch WHERE erledigt_am IS NULL AND titel IS NOT NULL "
                        "ORDER BY prioritaet")
        wuensche = cur.fetchall()

    geprueft, gefunden, meldungen = 0, 0, []
    for w in wuensche:
        # Festgepinnter Eintrag: genau den hinterlegten Link nachpruefen,
        # NICHT frei suchen. Fuer generische Titel ("Normal", "Her"), bei
        # denen die Freitextsuche den falschen Film trifft.
        if w.get("quelle") == "fest" and w.get("link"):
            geprueft += 1
            try:
                res = preis.pin_angebote(w["link"])
            except Exception as e:
                print(f"[angebote] fest {w['titel']} Fehler: {type(e).__name__}")
                continue
            # Cover der Hauptedition nachladen, falls noch keins
            if not w.get("foto_pfad") and res.get("bild_url"):
                try:
                    g = preis.bild_laden(res["bild_url"])
                    if g:
                        roh, endung = g
                        rel = f"wunsch/{w['id']}{endung}"
                        ziel = FOTO_PFAD / rel
                        ziel.parent.mkdir(parents=True, exist_ok=True)
                        ziel.write_bytes(roh)
                        with pool.connection() as con, con.cursor() as cur:
                            cur.execute("UPDATE film.wunsch SET foto_pfad=%s WHERE id=%s",
                                        (rel, str(w["id"])))
                except Exception:
                    pass
            for fund in res.get("funde", []):
                gefunden += 1
                cent = fund["preis_cent"]
                with pool.connection() as con, con.cursor() as cur:
                    cur.execute("SELECT min(preis_cent) AS m FROM film.preisbeobachtung "
                                "WHERE wunsch_id=%s AND haendler=%s",
                                (str(w["id"]), fund["haendler"]))
                    row = cur.fetchone()
                    bester = row["m"] if row else None
                    _preis_merken(cur, str(w["id"]), fund)
                grund = None
                if w["zielpreis_cent"] and cent <= w["zielpreis_cent"]:
                    grund = f"Zielpreis erreicht: {cent/100:.2f} EUR"
                elif bester and cent < bester:
                    grund = f"Tiefstand: {cent/100:.2f} EUR statt {bester/100:.2f} EUR"
                if grund:
                    meldungen.append({"titel": w["titel"], "haendler": fund["haendler"],
                                      "grund": grund, "preis_cent": cent})
                    _bark(f"{w['titel']} ({fund['haendler']})", grund, fund["url"])
            time.sleep(1.0)
            continue
        for medium in ("UHD", "BD"):
            geprueft += 1
            try:
                funde = preis.angebote(w["titel"], medium)
            except Exception as e:
                print(f"[angebote] {w['titel']} [{medium}] Fehler: {type(e).__name__}")
                continue
            for fund in funde:
                gefunden += 1
                cent = fund["preis_cent"]
                with pool.connection() as con, con.cursor() as cur:
                    cur.execute("SELECT min(preis_cent) AS m FROM film.preisbeobachtung "
                                "WHERE wunsch_id=%s AND haendler=%s",
                                (str(w["id"]), fund["haendler"]))
                    row = cur.fetchone()
                    bester = row["m"] if row else None
                    _preis_merken(cur, str(w["id"]), fund)
                grund = None
                if w["zielpreis_cent"] and cent <= w["zielpreis_cent"]:
                    grund = f"Zielpreis erreicht: {cent/100:.2f} EUR"
                elif bester and cent < bester:
                    grund = f"Tiefstand: {cent/100:.2f} EUR statt {bester/100:.2f} EUR"
                if grund:
                    meldungen.append({"titel": w["titel"],
                                      "haendler": fund["haendler"],
                                      "grund": grund, "preis_cent": cent})
                    _bark(f"{w['titel']} ({fund['haendler']})", grund, fund["url"])
            time.sleep(1.0)
    print(f"[angebote] fertig: {geprueft} Suchen, {gefunden} Preise, "
          f"{len(meldungen)} Meldungen")
    return {"geprueft": geprueft, "gefunden": gefunden, "meldungen": meldungen}


def _naechste_uhrzeit(stunde: int) -> float:
    """Sekunden bis zur naechsten HH:00 lokaler Zeit (Container-TZ Berlin)."""
    jetzt = datetime.now()
    ziel = jetzt.replace(hour=stunde, minute=0, second=0, microsecond=0)
    if ziel <= jetzt:
        ziel += timedelta(days=1)
    return max(60.0, (ziel - jetzt).total_seconds())


def _bis_naechste_volle_stunde() -> float:
    jetzt = datetime.now()
    ziel = (jetzt.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
    return max(30.0, (ziel - jetzt).total_seconds())


def _preis_scheduler():
    """Einzelpreis-Scan (Amazon + JPC) einmal taeglich 08:00. Schwerer Lauf
    (Produktseiten laden), darum nicht oefter. In-App-Thread, kein Host-Cron,
    reboot-fest ueber restart:unless-stopped."""
    while True:
        time.sleep(_naechste_uhrzeit(8))
        try:
            print("[preis] Einzelpreis-Scan startet")
            angebote_suchen()
        except Exception as e:
            print(f"[preis] Fehler: {type(e).__name__}: {e}")


def _aktions_scheduler():
    """Aktions-Waechter stuendlich. Nur leichte RSS-Feeds, und der
    30-Tage-Doppel-Push-Schutz (film.aktion_gemeldet) sorgt dafuer, dass
    stuendlich ausschliesslich NEUE Deals pushen -- kein Spam. Start an der
    naechsten vollen Stunde, dann alle 60 Minuten."""
    time.sleep(_bis_naechste_volle_stunde())
    while True:
        try:
            print("[aktionen] stuendlicher Lauf startet")
            aktionen_melden()
        except Exception as e:
            print(f"[aktionen] Fehler: {type(e).__name__}: {e}")
        time.sleep(3600)


# --- Bilderkennung im Container (fuer alle, die eine eigene KI hinterlegen) ---
# Laeuft NUR, wenn der Anbieter nicht 'mac-cli' ist. Beim Mac-CLI-Setup macht
# der Mac-Worker die Erkennung (der klassische "Nerd-Weg", siehe Doku); dann
# idled dieser Scheduler. So braucht ein veroeffentlichter Container KEINEN Mac.

PROMPT_COVER_DEFAULT = (
    "Sieh dir diese Bilder an. Sie zeigen Vorder- und Rueckseite einer Blu-ray-, "
    "UHD- oder DVD-Huelle. Geh vom Coverbild aus, nicht von einzelnen Woertern -- "
    "Titel stehen manchmal senkrecht, brechen um, und Fortsetzungen sehen dem "
    "ersten Teil zum Verwechseln aehnlich.\n\n"
    "Enthaelt die Huelle GENAU EINEN Film, antworte mit einer einzigen Zeile:\n"
    "FILM: Titel | Jahr\n\n"
    "Ist es eine Sammelbox, Collection oder Trilogie mit mehreren Filmen, antworte so:\n"
    "BOX: Gesamttitel der Box\n"
    "FILM: Erster Titel | Jahr\n"
    "FILM: Zweiter Titel | Jahr\n"
    "(eine Zeile je enthaltenem Film)\n\n"
    "Zaehle bei einer Box die Filme auf, die wirklich drin sind. Steht die Liste "
    "nicht auf der Huelle, nimm dein Wissen ueber die Reihe zu Hilfe. Bonus-Discs "
    "und Making-ofs sind keine eigenen Filme. Eine Serienbox ist keine Sammelbox, "
    "die zaehlt als ein Eintrag.\n\n"
    "Kennst du ein Jahr nicht, schreib einen Bindestrich. Erkennst du gar nichts "
    "sicher, antworte genau: UNBEKANNT")

PROMPT_REGAL_DEFAULT = (
    "Sieh dir dieses Bild an. Es zeigt ein REGALBRETT mit Blu-ray-, UHD- oder "
    "DVD-Huellen, die mit dem RUECKEN nach vorn nebeneinander stehen.\n\n"
    "WICHTIG -- die Fach-Zahl ist FEST: Der Halter hat GENAU {faecher} gleich "
    "grosse Faecher, durch Stege getrennt. Gib IMMER alle {faecher} Zeilen aus, "
    "von FACH 1 bis FACH {faecher}, von LINKS nach RECHTS. Zaehle NICHT die "
    "Huellen -- geh Fach fuer Fach durch und schau, was in JEDEM Fach steht.\n"
    "Ein LEERES Fach erkennst du am sichtbaren SPALT ohne Ruecken. Schreib dafuer "
    "genau 'LEER'. Leere Faecher koennen ueberall sein -- am Anfang, in der Mitte "
    "oder am Ende. Verschiebe die folgenden Titel NICHT nach vorn.\n\n"
    "Format, genau {faecher} Zeilen:\n"
    "FACH 1: Titel | Jahr\nFACH 2: LEER\n... bis FACH {faecher}\n\n"
    "Kennst du das Jahr nicht, schreib einen Bindestrich. Schreib immer den "
    "VOLLEN, offiziellen Filmtitel aus, KEINE Abkuerzungen. Nutze wo moeglich "
    "exakt einen der erwarteten Titel; erfinde nichts dazu.\n\n"
    "Diese Filme stehen laut Plan ungefaehr auf diesem Brett (Reihenfolge/Anzahl "
    "kann abweichen, nur als Lesehilfe): {erwartet}")


def _vision_lesen(text: str):
    """Modell-Antwort in (titel, jahr, filme) zerlegen -- wie im Mac-Worker."""
    boxtitel, filme = None, []
    for zeile in (text or "").splitlines():
        z = zeile.strip()
        if z.upper().startswith("BOX:"):
            boxtitel = z[4:].strip()
        elif z.upper().startswith("FILM:"):
            rest = z[5:].strip()
            t, j = rest, None
            if "|" in rest:
                links, rechts = rest.rsplit("|", 1)
                t = links.strip()
                ziffern = re.sub(r"[^0-9]", "", rechts)
                j = int(ziffern) if len(ziffern) == 4 else None
            if t:
                filme.append({"titel": t, "jahr": j})
    if boxtitel and len(filme) >= 2:
        return boxtitel, None, filme
    if filme:
        return filme[0]["titel"], filme[0]["jahr"], []
    letzte = [z.strip() for z in (text or "").splitlines() if z.strip()]
    return (letzte[-1] if letzte else ""), None, []


def _regal_lesen(text: str):
    """Regal-Antwort in [{fach, titel}] zerlegen. Leere Faecher bleiben drin."""
    plaetze = []
    for zeile in (text or "").splitlines():
        m = re.match(r"(?:FACH|PLATZ)\s*(\d+)\s*[:\-]\s*(.*)", zeile.strip(), re.I)
        if not m:
            continue
        rest = m.group(2).strip()
        titel = rest.rsplit("|", 1)[0].strip() if "|" in rest else rest
        plaetze.append({"fach": int(m.group(1)), "titel": titel})
    return plaetze


def _vision_bytes(rels, n: int = 2, zweck: str = "cover"):
    """Foto-Bytes vom Volume lesen (Pfad bleibt in FOTO_PFAD eingesperrt) und fuer das
    Bildmodell verkleinern (bild.MAX_KANTE je Aufgabe)."""
    import bild
    out = []
    for rel in (rels or [])[:n]:
        if not rel:
            continue
        p = (FOTO_PFAD / rel).resolve()
        if str(p).startswith(str(FOTO_PFAD.resolve())) and p.exists():
            out.append(bild.verkleinern(p.read_bytes(), bild.MAX_KANTE[zweck]))
    return out


def _vision_einen(cfg) -> bool:
    """Ein Cover-Fall ueber die konfigurierte KI. True, wenn etwas dran war."""
    import ki
    a = _vision_arbeit()
    rid = a.get("release")
    if not rid:
        return False
    bilder = _vision_bytes(a.get("fotos") or ([a.get("foto")] if a.get("foto") else []))
    if not bilder:
        # Fotos fehlen auf dem Volume -> als versucht vermerken, sonst steht dieser
        # Fall fuer immer vorn in der Warteschlange und blockiert alle anderen.
        vision_antwort(rid, {"titel": "", "jahr": None, "filme": []})
        return True
    with pool.connection() as con, con.cursor() as cur:
        prompt = _setting(cur, "prompt_cover") or PROMPT_COVER_DEFAULT
    antwort = ki.vision(bilder, prompt, cfg)   # KiFehler faellt nach oben durch
    titel, jahr, filme = _vision_lesen(antwort)
    if not titel:
        # nichts erkannt -> als versucht vermerken, damit es nicht endlos wiederkommt
        vision_antwort(rid, {"titel": "", "jahr": None, "filme": []})
        return True
    erg = vision_antwort(rid, {"titel": titel, "jahr": jahr, "filme": filme})
    print(f"[vision] {rid[:8]} '{a.get('bisher')}' -> "
          + (f"{erg.get('titel')}" if erg.get("gesetzt") else f"offen ({erg.get('grund')})"),
          flush=True)
    return True


def _regalscan_einen(cfg) -> bool:
    """Ein Regalbrett-Scan ueber die konfigurierte KI."""
    import ki
    a = _regalscan_arbeit()
    sid = a.get("scan")
    if not sid or not a.get("foto"):
        return False
    bilder = _vision_bytes([a["foto"]], n=1, zweck="regal")
    if not bilder:
        return False
    with pool.connection() as con, con.cursor() as cur:
        vorlage = _setting(cur, "prompt_regal") or PROMPT_REGAL_DEFAULT
    prompt = (vorlage.replace("{faecher}", str(a.get("faecher") or 8))
                     .replace("{erwartet}", ", ".join(a.get("erwartet") or []) or "keine Angabe"))
    antwort = ki.vision(bilder, prompt, cfg)   # KiFehler faellt nach oben durch
    plaetze = _regal_lesen(antwort)
    if not plaetze:
        # Unlesbare Antwort: Scan abschliessen (0 Faecher), sonst geht dasselbe Foto
        # alle paar Sekunden erneut an das Modell. Neu fotografieren startet neu.
        regalscan_antwort(sid, {"plaetze": []})
        print(f"[vision] Regalscan {sid[:8]}: Antwort unlesbar, abgeschlossen", flush=True)
        return True
    erg = regalscan_antwort(sid, {"plaetze": plaetze})
    print(f"[vision] Regalscan {sid[:8]}: {len(plaetze)} Faecher -> "
          f"{erg.get('zugeordnet')} zugeordnet", flush=True)
    return True


def _vision_scheduler():
    """Bilderkennung im Container, je Aufgabe (Regalbrett, Huelle) mit eigener
    Einstellung. Steht eine Aufgabe auf 'mac-cli' oder 'keine', macht der Container
    sie nicht. Regalscan zuerst -- da wartet jemand vor dem Regal. Faellt eine Aufgabe
    aus (Netz, Schluessel, Mac schlaeft), pausiert NUR sie; die andere laeuft weiter."""
    extern = ("mac-cli", "keine")
    pause_bis = {"regal": 0.0, "cover": 0.0}
    leerlauf = 0
    while True:
        try:
            with pool.connection() as con, con.cursor() as cur:
                cfgs = {"regal": _ki_cfg(cur, "regal"), "cover": _ki_cfg(cur, "cover")}
        except Exception as e:
            print(f"[vision] Einstellungen nicht ladbar: {type(e).__name__}: {e}", flush=True)
            time.sleep(60)
            continue
        getan = False
        for zweck, schritt in (("regal", _regalscan_einen), ("cover", _vision_einen)):
            cfg = cfgs[zweck]
            if cfg["anbieter"] in extern or time.time() < pause_bis[zweck]:
                continue
            try:
                if schritt(cfg):
                    getan = True
                    break               # nach jedem Fall neu priorisieren (Regal zuerst)
            except Exception as e:      # inkl. ki.KiFehler (Netz/Auth/Modell)
                print(f"[vision] {zweck}: {type(e).__name__}: {e}", flush=True)
                pause_bis[zweck] = time.time() + 120   # kein Hammern eines kaputten Providers
        if getan:
            leerlauf = 0
            time.sleep(3)
        else:
            leerlauf += 1
            time.sleep(min(15 * max(leerlauf, 1), 120))


# --- OCR im Container (Tesseract) --------------------------------------------
# Ersetzt Apple Vision fuer alle, die keinen Mac haben. Laeuft, sobald der
# Anbieter NICHT 'mac-cli' ist -- dann liest Tesseract die Huellen direkt im
# Container, und der Textabgleich (Parser + TMDB) macht den Rest. So funktio-
# niert die Erkennung sogar GANZ OHNE KI (Anbieter 'keine').

def _tesseract(pfad: Path, sprachen: str = "deu+eng") -> dict:
    """Ein Bild durch Tesseract jagen -> {zeilen, text}, im GLEICHEN Format wie
    Apple Vision: zeilen ist eine Liste von Dicts {text, x, y, breite, hoehe}.
    Der Parser braucht hoehe/y, um den groessten Text (= Titel) auf der
    Vorderseite zu finden. TSV liefert die Bounding-Boxen mit."""
    p = subprocess.run(["tesseract", str(pfad), "stdout", "-l", sprachen, "tsv"],
                       capture_output=True, timeout=120)
    if p.returncode != 0:
        raise RuntimeError((p.stderr.decode(errors="replace") or "tesseract-Fehler")[:200])
    # TSV: level page block par line word left top width height conf text
    woerter = {}
    for row in p.stdout.decode(errors="replace").splitlines()[1:]:
        c = row.split("\t")
        if len(c) < 12 or c[0] != "5":          # nur Wort-Ebene
            continue
        wort = c[11].strip()
        if not wort:
            continue
        key = (c[2], c[3], c[4])                 # block, par, line
        try:
            links, oben, breite, hoehe = int(c[6]), int(c[7]), int(c[8]), int(c[9])
        except ValueError:
            continue
        woerter.setdefault(key, []).append((links, oben, breite, hoehe, wort))
    zeilen = []
    for ws in woerter.values():
        ws.sort(key=lambda w: w[0])              # links -> rechts
        x = min(w[0] for w in ws)
        oben = min(w[1] for w in ws)
        breite = max(w[0] + w[2] for w in ws) - x
        hoehe = max(w[3] for w in ws)
        zeilen.append({"text": " ".join(w[4] for w in ws),
                       "x": float(x), "y": float(-oben),   # y wie Vision: oben = gross
                       "breite": float(breite), "hoehe": float(hoehe)})
    zeilen.sort(key=lambda z: -z["y"])           # Leserichtung oben -> unten
    text = "\n".join(z["text"] for z in zeilen)
    return {"zeilen": zeilen, "text": text}


def _zbar(pfad: Path) -> list[str]:
    """EAN/UPC-Barcodes aus einem Bild dekodieren (zbarimg). Leere Liste, wenn
    zbar fehlt oder nichts findet. Der Strichcode ist der zuverlaessigste
    Anhaltspunkt -- er funktioniert auch dort, wo die Cover-Schrift OCR-Muell
    ergibt."""
    try:
        p = subprocess.run(["zbarimg", "--quiet", "--raw", str(pfad)],
                           capture_output=True, timeout=30)
    except FileNotFoundError:
        return []
    codes = []
    for z in p.stdout.decode(errors="replace").splitlines():
        d = re.sub(r"\D", "", z.strip())
        if len(d) in (8, 12, 13):
            codes.append(d)
    return codes


def _ean_zuordnen(cur, rid: str, titel: str, jahr) -> dict | None:
    """Per Barcode gefundenen Titel via TMDB der Huelle zuordnen. Ueberschreibt
    KEINE Box (>= 2 Filme). Gibt {titel, punkte} zurueck oder None."""
    cur.execute("""SELECT count(DISTINCT fa.film_id) AS n FROM film.disc d
                     JOIN film.fassung fa ON fa.disc_id = d.id
                    WHERE d.release_id = %s""", (rid,))
    if ((cur.fetchone() or {}).get("n") or 0) >= 2:
        return None
    try:
        treffer = tmdb.suche([titel], jahr=jahr)
    except Exception:
        return None
    if not treffer:
        return None
    d = tmdb.details(treffer["treffer"]["_id"], treffer.get("art", "movie"))
    fid = _film_sichern(cur, d)
    cur.execute("""UPDATE film.fassung fa SET film_id=%s FROM film.disc dd
                    WHERE dd.id = fa.disc_id AND dd.release_id = %s""", (fid, rid))
    cur.execute(
        """UPDATE film.release SET produkttitel=%s, quelle='cover', treffer_punkte=%s,
               anzahl_discs = greatest(1, (SELECT count(*) FROM film.disc dd
                                            WHERE dd.release_id = film.release.id))
            WHERE id=%s""", (d["titel"], treffer["punkte"], rid))
    cur.execute("""UPDATE film.sammlung SET sortierschluessel = film.sortierschluessel(%s)
                    WHERE release_id=%s AND nutzer_id=%s""", (d["titel"], rid, NUTZER))
    return {"titel": d["titel"], "punkte": treffer["punkte"]}


def _ocr_einen() -> bool:
    """Naechsten Vorgang per Tesseract lesen und ablegen. True, wenn was dran war.
    Zusaetzlich Barcode-Erkennung: liest ein zbar-EAN einen exakten Titel, schlaegt
    er die (auf Covern oft schwache) OCR-Erkennung."""
    import ean as ean_modul
    a = _arbeit()
    vid = a.get("vorgang")
    if not vid:
        return False
    fotos, dauer, eans = [], 0, []
    for f in a.get("fotos") or []:
        p = (FOTO_PFAD / f["pfad"]).resolve()
        if not (str(p).startswith(str(FOTO_PFAD.resolve())) and p.exists()):
            continue
        eans += _zbar(p)
        t0 = time.time()
        try:
            e = _tesseract(p)
        except Exception as err:
            print(f"[ocr] {f.get('rolle')}: {err}", flush=True)
            e = {"zeilen": [], "text": ""}
        dauer += int((time.time() - t0) * 1000)
        fotos.append({"rolle": f["rolle"], "pfad": f["pfad"],
                      "zeilen": e["zeilen"], "text": e["text"]})
    if not fotos:
        return False
    import asyncio
    erg = asyncio.run(ocr_ablegen(vid, {"fotos": fotos, "modell": "tesseract",
                                        "dauer_ms": dauer}))
    print(f"[ocr] {vid[:8]} -> {erg.get('titel')} (Zone {erg.get('zone')})", flush=True)

    # Barcode-Nachschlag: exakter Produkttitel per EAN, dann TMDB.
    for code in dict.fromkeys(eans):                 # Reihenfolge, ohne Dubletten
        fund = ean_modul.titel_aus_ean(code)
        if not fund:
            continue
        with pool.connection() as con, con.cursor() as cur:
            cur.execute("SELECT release_id FROM film.vorgang WHERE id=%s", (vid,))
            row = cur.fetchone()
            rid = row and row["release_id"]
            if not rid:
                break
            gesetzt = _ean_zuordnen(cur, str(rid), fund["titel"], fund.get("jahr"))
        if gesetzt:
            print(f"[ean] {vid[:8]} Barcode {code} ({fund['quelle']}) -> "
                  f"{gesetzt['titel']}", flush=True)
            break
    return True


def _ocr_scheduler():
    """Container-OCR mit Tesseract. Idle beim Mac-CLI-Setup (Apple Vision auf dem
    Mac uebernimmt), sonst arbeitet Tesseract die Vorgaenge ab."""
    leerlauf = 0
    while True:
        try:
            with pool.connection() as con, con.cursor() as cur:
                anbieter = _ki_cfg(cur, "cover")["anbieter"]
            if anbieter == "mac-cli":
                time.sleep(30)
                continue
            if _ocr_einen():
                leerlauf = 0
                time.sleep(1)
                continue
            leerlauf += 1
            time.sleep(min(10 * max(leerlauf, 1), 90))
        except Exception as e:
            print(f"[ocr] Fehler: {type(e).__name__}: {e}", flush=True)
            time.sleep(60)


def _dienste_anwenden():
    """Dienste-Einstellungen aus der DB in die Modul-Globals ziehen, damit sie
    OHNE Container-Neustart wirken. Leerer DB-Wert -> Umgebung -> bleibt Default.
    Wird beim Start und nach jedem Speichern der Einstellungen aufgerufen."""
    global BARK_URL, BARK_KEY, JELLYFIN_URL, JELLYFIN_KEY
    try:
        with pool.connection() as con, con.cursor() as cur:
            bu = _setting(cur, "bark_url"); bk = _setting(cur, "bark_key")
            ju = _setting(cur, "jellyfin_url"); jk = _setting(cur, "jellyfin_key")
            tt = _setting(cur, "tmdb_token")
    except Exception as e:
        print(f"[dienste] Einstellungen nicht ladbar: {type(e).__name__}: {e}", flush=True)
        return
    BARK_URL = (bu or "").rstrip("/"); BARK_KEY = bk or ""
    JELLYFIN_URL = (ju or "").rstrip("/"); JELLYFIN_KEY = jk or ""
    tmdb.TOKEN = (tt or "").strip()
    print(f"[dienste] angewandt: TMDB={'ja' if tmdb.TOKEN else 'nein'}, "
          f"Jellyfin={'ja' if JELLYFIN_URL else 'nein'}, "
          f"Bark={'ja' if BARK_URL else 'nein'}", flush=True)


@app.on_event("startup")
def _starte_scheduler():
    threading.Thread(target=_preis_scheduler, daemon=True,
                     name="preis-scheduler").start()
    threading.Thread(target=_aktions_scheduler, daemon=True,
                     name="aktions-scheduler").start()
    threading.Thread(target=_rip_scheduler, daemon=True,
                     name="rip-scheduler").start()
    threading.Thread(target=_vision_scheduler, daemon=True,
                     name="vision-scheduler").start()
    threading.Thread(target=_ocr_scheduler, daemon=True,
                     name="ocr-scheduler").start()
    _dienste_anwenden()
    print("[scheduler] Einzelpreise Amazon+JPC taeglich 08:00, "
          "Aktions-Waechter stuendlich, Rip-Auto-Scan taeglich 07:00, "
          "Bilderkennung + Tesseract-OCR im Container (wenn KI != mac-cli)")


@app.get("/api/status")
def status():
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT
                 (SELECT count(*) FROM film.vorgang WHERE nutzer_id=%s)                     AS vorgaenge,
                 (SELECT count(*) FROM film.foto f JOIN film.vorgang v ON v.id=f.vorgang_id
                   WHERE v.nutzer_id=%s)                                                    AS fotos,
                 (SELECT count(*) FROM film.vorgang WHERE nutzer_id=%s AND status='neu')     AS offen,
                 (SELECT count(*) FROM film.sammlung WHERE nutzer_id=%s)                     AS sammlung""",
            (NUTZER, NUTZER, NUTZER, NUTZER),
        )
        return cur.fetchone()


@app.post("/api/vorgang")
def vorgang_neu(modus: str = Form("standard"), kanal: str = Form("app")):
    with pool.connection() as con, con.cursor() as cur:
        return {"id": _vorgang_anlegen(cur, modus, kanal)}


@app.post("/api/vorgang/{vid}/foto")
async def foto_hochladen(vid: str, datei: UploadFile = File(...), rolle: str = Form("sonstige")):
    daten = await datei.read()
    if not daten:
        raise HTTPException(400, "leere Datei")
    meta = _speichern(daten)

    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT 1 FROM film.vorgang WHERE id=%s", (vid,))
        if not cur.fetchone():
            raise HTTPException(404, "Vorgang unbekannt")
        cur.execute(
            """INSERT INTO film.foto
                 (vorgang_id, pfad, rolle, aufgenommen_am, breite, hoehe, sha256, scharf, nr)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,
                       (SELECT coalesce(max(nr),0)+1 FROM film.foto WHERE vorgang_id=%s))
               ON CONFLICT (vorgang_id, sha256) DO NOTHING
               RETURNING id""",
            (vid, meta["pfad"], rolle, meta["aufgenommen_am"],
             meta["breite"], meta["hoehe"], meta["sha256"], meta["scharf"], vid),
        )
        zeile = cur.fetchone()
        cur.execute("SELECT count(*) AS n FROM film.foto WHERE vorgang_id=%s", (vid,))
        n = cur.fetchone()["n"]

    return {"gespeichert": zeile is not None, "doppelt": zeile is None,
            "fotos_im_vorgang": n, **{k: meta[k] for k in ("breite", "hoehe", "scharf")}}


@app.post("/api/vorgang/{vid}/fertig")
def vorgang_fertig(vid: str):
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM film.foto WHERE vorgang_id=%s", (vid,))
        n = cur.fetchone()["n"]
        if n == 0:
            cur.execute("DELETE FROM film.vorgang WHERE id=%s", (vid,))
            return {"verworfen": True, "grund": "keine Fotos"}
        cur.execute(
            "UPDATE film.vorgang SET status='hochgeladen' WHERE id=%s AND status='neu'", (vid,)
        )
        return {"ok": True, "fotos": n}


@app.post("/api/stapel")
async def stapel(dateien: list[UploadFile] = File(...), kanal: str = Form("kurzbefehl")):
    """
    Mehrere Fotos auf einmal, z. B. aus der Fotos-App geteilt.
    Gruppierung nach EXIF-Zeitstempel: alles innerhalb von GRUPPEN_FENSTER
    ist vermutlich dieselbe Huelle. Die App zeigt das Ergebnis zum Korrigieren.
    """
    eingang = []
    for d in dateien:
        roh = await d.read()
        if roh:
            eingang.append(_speichern(roh))

    if not eingang:
        raise HTTPException(400, "keine verwertbaren Bilder")

    # Ohne EXIF bleibt die Reihenfolge des Uploads
    eingang.sort(key=lambda m: m["aufgenommen_am"] or datetime.min)

    gruppen: list[list[dict]] = []
    for m in eingang:
        t = m["aufgenommen_am"]
        if gruppen and t and gruppen[-1][-1]["aufgenommen_am"] and \
           t - gruppen[-1][-1]["aufgenommen_am"] <= GRUPPEN_FENSTER:
            gruppen[-1].append(m)
        else:
            gruppen.append([m])

    ids = []
    with pool.connection() as con, con.cursor() as cur:
        for g in gruppen:
            vid = _vorgang_anlegen(cur, "ausfuehrlich", kanal)
            for i, m in enumerate(g):
                rolle = "vorderseite" if i == 0 and len(g) > 1 else \
                        ("rueckseite" if i == 1 else "sonstige")
                cur.execute(
                    """INSERT INTO film.foto
                         (vorgang_id, pfad, rolle, aufgenommen_am, breite, hoehe, sha256, scharf)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (vorgang_id, sha256) DO NOTHING""",
                    (vid, m["pfad"], rolle, m["aufgenommen_am"],
                     m["breite"], m["hoehe"], m["sha256"], m["scharf"]),
                )
            cur.execute("UPDATE film.vorgang SET status='hochgeladen' WHERE id=%s", (vid,))
            ids.append(vid)

    unscharf = sum(1 for m in eingang if not m["scharf"])
    ohne_zeit = sum(1 for m in eingang if not m["aufgenommen_am"])
    return {"fotos": len(eingang), "vorgaenge": len(ids), "ids": ids,
            "unscharf": unscharf, "ohne_zeitstempel": ohne_zeit}


def _teilen(cur, vid: str, ab: int, kopf: dict) -> tuple[str, int]:
    """Fotos ab Position `ab` in einen neuen Vorgang umhaengen."""
    cur.execute("SELECT id, nr FROM film.foto WHERE vorgang_id=%s ORDER BY nr", (vid,))
    fotos = cur.fetchall()
    if ab < 2 or ab > len(fotos):
        raise HTTPException(400, f"Trennstelle muss zwischen 2 und {len(fotos)} liegen")

    cur.execute(
        """INSERT INTO film.vorgang (nutzer_id, modus, quelle_kanal, status)
           VALUES (%s,%s,%s,'hochgeladen') RETURNING id""",
        (NUTZER, kopf["modus"], kopf["quelle_kanal"]))
    neu = str(cur.fetchone()["id"])

    def rolle_fuer(i: int) -> str:
        return "vorderseite" if i == 1 else ("rueckseite" if i == 2 else "sonstige")

    for i, f in enumerate(fotos[ab - 1:], start=1):
        cur.execute("UPDATE film.foto SET vorgang_id=%s, nr=%s, rolle=%s WHERE id=%s",
                    (neu, i, rolle_fuer(i), f["id"]))
    for i, f in enumerate(fotos[:ab - 1], start=1):
        cur.execute("UPDATE film.foto SET nr=%s, rolle=%s WHERE id=%s",
                    (i, rolle_fuer(i), f["id"]))

    _zuruecksetzen(cur, vid)
    cur.execute("UPDATE film.vorgang SET status='hochgeladen' WHERE id=%s", (neu,))
    return neu, len(fotos)


def _zuruecksetzen(cur, vid: str) -> None:
    """Vorgang in den Zustand vor der Auswertung bringen."""
    cur.execute("SELECT release_id FROM film.vorgang WHERE id=%s", (vid,))
    z = cur.fetchone()
    if z and z["release_id"]:
        # Reihenfolge beachten: sammlung sperrt das Release (ON DELETE RESTRICT)
        cur.execute("DELETE FROM film.sammlung WHERE release_id=%s AND nutzer_id=%s",
                    (z["release_id"], NUTZER))
        cur.execute("DELETE FROM film.release WHERE id=%s", (z["release_id"],))
    cur.execute("DELETE FROM film.auswertung WHERE vorgang_id=%s", (vid,))
    cur.execute(
        """UPDATE film.vorgang SET status='hochgeladen', release_id=NULL,
                                   ean_erkannt=NULL, hinweis=NULL, bestaetigt_am=NULL
            WHERE id=%s""", (vid,))


@app.post("/api/vorgang/{vid}/teilen")
def teilen(vid: str, ab: int):
    """
    Vorgang an Foto `ab` aufspalten -- fuer den Fall, dass beim Erfassen
    einmal 'Fertig' vergessen wurde und zwei Filme in einem Vorgang landeten.
    Beide Teile werden neu ausgewertet.
    """
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT modus, quelle_kanal FROM film.vorgang WHERE id=%s AND nutzer_id=%s",
                    (vid, NUTZER))
        alt = cur.fetchone()
        if not alt:
            raise HTTPException(404, "Vorgang unbekannt")
        neu, n = _teilen(cur, vid, ab, alt)
    return {"alt": vid, "neu": neu, "fotos_alt": ab - 1, "fotos_neu": n - ab + 1}


@app.post("/api/vorgang/{vid}/vereinen")
def vereinen(vid: str, mit: str):
    """
    Zwei Vorgaenge zusammenlegen -- fuer den umgekehrten Fehler: einmal zu
    frueh auf 'Fertig' getippt. Die Fotos von `mit` haengen sich hinten an.
    """
    if vid == mit:
        raise HTTPException(400, "gleicher Vorgang")
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT id FROM film.vorgang WHERE id IN (%s,%s) AND nutzer_id=%s",
                    (vid, mit, NUTZER))
        if len(cur.fetchall()) != 2:
            raise HTTPException(404, "Vorgang unbekannt")

        cur.execute("SELECT coalesce(max(nr),0) AS n FROM film.foto WHERE vorgang_id=%s", (vid,))
        weiter = cur.fetchone()["n"]
        cur.execute("SELECT id FROM film.foto WHERE vorgang_id=%s ORDER BY nr", (mit,))
        for i, f in enumerate(cur.fetchall(), start=weiter + 1):
            cur.execute("UPDATE film.foto SET vorgang_id=%s, nr=%s, rolle='sonstige' WHERE id=%s",
                        (vid, i, f["id"]))

        _zuruecksetzen(cur, mit)
        cur.execute("DELETE FROM film.vorgang WHERE id=%s", (mit,))
        _zuruecksetzen(cur, vid)
        cur.execute("SELECT count(*) AS n FROM film.foto WHERE vorgang_id=%s", (vid,))
        n = cur.fetchone()["n"]
    return {"vorgang": vid, "fotos": n}


@app.get("/api/vorgang/{vid}/fotos")
def vorgang_fotos(vid: str):
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            "SELECT id, nr, rolle, pfad FROM film.foto WHERE vorgang_id=%s ORDER BY nr", (vid,))
        return cur.fetchall()


@app.get("/api/warteschlange")
def warteschlange(limit: int = 100):
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT v.id, v.status, v.modus, v.hinweis, v.quelle_kanal, v.ean_erkannt,
                      v.erstellt_am, count(f.id) AS fotos,
                      bool_and(COALESCE(f.scharf,true)) AS alles_scharf,
                      (SELECT pfad FROM film.foto f2 WHERE f2.vorgang_id=v.id
                        ORDER BY f2.nr LIMIT 1) AS erstes_foto,
                      r.produkttitel AS titel
                 FROM film.vorgang v
                 LEFT JOIN film.foto f ON f.vorgang_id = v.id
                 LEFT JOIN film.release r ON r.id = v.release_id
                WHERE v.nutzer_id = %s
                GROUP BY v.id, r.produkttitel ORDER BY v.erstellt_am DESC LIMIT %s""",
            (NUTZER, limit),
        )
        return cur.fetchall()


@app.delete("/api/vorgang/{vid}")
def vorgang_loeschen(vid: str):
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("DELETE FROM film.vorgang WHERE id=%s AND nutzer_id=%s", (vid, NUTZER))
        return {"geloescht": cur.rowcount}


@app.get("/fotos/{pfad:path}")
def foto_ausliefern(pfad: str):
    ziel = (FOTO_PFAD / pfad).resolve()
    if not str(ziel).startswith(str(FOTO_PFAD.resolve())) or not ziel.exists():
        raise HTTPException(404)
    return FileResponse(ziel)


# --------------------------------------------------- Auswertung (Worker)

@app.get("/api/arbeit")
def arbeit():
    """Fuer den Mac-Worker -- nur, wenn diese Aufgabe auf 'mac-cli' steht."""
    if not _mac_worker_zustaendig("cover"):
        return {"vorgang": None}
    return _arbeit()


def _arbeit():
    """Naechster Vorgang, der noch keine Auswertung hat. Fuer den OCR-Worker."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT v.id FROM film.vorgang v
                WHERE v.status = 'hochgeladen'
                  AND NOT EXISTS (SELECT 1 FROM film.auswertung a WHERE a.vorgang_id = v.id)
                ORDER BY v.erstellt_am LIMIT 1"""
        )
        z = cur.fetchone()
        if not z:
            return {"vorgang": None}
        cur.execute(
            "SELECT id, pfad, rolle, breite, hoehe FROM film.foto WHERE vorgang_id=%s ORDER BY rolle",
            (z["id"],),
        )
        return {"vorgang": str(z["id"]), "fotos": cur.fetchall()}


def _reihe_sichern(cur, reihe_id: int, name: str | None, erzwingen: bool = False) -> None:
    """Teile einer Filmreihe zwischenspeichern -- Grundlage der Luecken-Ansicht."""
    cur.execute("SELECT count(*) AS n FROM film.reihe_teil WHERE reihe_id=%s", (reihe_id,))
    if cur.fetchone()["n"] and not erzwingen:
        return
    try:
        teile = tmdb.reihe_teile(reihe_id)
    except Exception:
        return
    cur.execute(
        "INSERT INTO film.reihe (id, name) VALUES (%s,%s) ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name",
        (reihe_id, name or f"Reihe {reihe_id}"))
    for i, t in enumerate(teile, start=1):
        cur.execute(
            """INSERT INTO film.reihe_teil (reihe_id, tmdb_id, titel, jahr, laufzeit, poster, reihenfolge)
               VALUES (%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (reihe_id, tmdb_id) DO UPDATE
                 SET titel=EXCLUDED.titel, jahr=EXCLUDED.jahr, laufzeit=EXCLUDED.laufzeit,
                     poster=EXCLUDED.poster, reihenfolge=EXCLUDED.reihenfolge""",
            (reihe_id, t["tmdb_id"], t["titel"],
             int(t["jahr"]) if str(t.get("jahr") or "").isdigit() else None,
             t.get("laufzeit"), t.get("poster"), i))


def _film_sichern(cur, d: dict) -> str:
    cur.execute(
        """INSERT INTO film.film (tmdb_id, imdb_id, titel, originaltitel, jahr, beschreibung,
                                  genres, laufzeit_tmdb, poster_pfad, backdrop_pfad,
                                  tmdb_wertung, reihe, aktualisiert)
           VALUES (%(tmdb_id)s,%(imdb_id)s,%(titel)s,%(originaltitel)s,%(jahr)s,%(beschreibung)s,
                   %(genres)s,%(laufzeit_tmdb)s,%(poster_pfad)s,%(backdrop_pfad)s,
                   %(tmdb_wertung)s,%(reihe)s, now())
           ON CONFLICT (tmdb_id) DO UPDATE SET
             titel=EXCLUDED.titel, beschreibung=EXCLUDED.beschreibung,
             genres=EXCLUDED.genres, poster_pfad=EXCLUDED.poster_pfad,
             backdrop_pfad=EXCLUDED.backdrop_pfad, reihe=EXCLUDED.reihe, aktualisiert=now()
           RETURNING id""",
        {k: d.get(k) for k in ("tmdb_id", "imdb_id", "titel", "originaltitel", "jahr",
                               "beschreibung", "genres", "laufzeit_tmdb", "poster_pfad",
                               "backdrop_pfad", "tmdb_wertung", "reihe")},
    )
    fid = cur.fetchone()["id"]
    if d.get("_collection_id"):
        cur.execute("UPDATE film.film SET reihe_id=%s WHERE id=%s", (d["_collection_id"], fid))
        _reihe_sichern(cur, d["_collection_id"], d.get("reihe"))
    for k in d.get("_schlagworte", []):
        cur.execute(
            """INSERT INTO film.film_schlagwort (film_id, schlagwort_id, name)
               VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""", (fid, k["id"], k["name"]))
    for p in d.get("personen", []):
        cur.execute(
            """INSERT INTO film.person (tmdb_id, name, bild_pfad) VALUES (%s,%s,%s)
               ON CONFLICT (tmdb_id) DO UPDATE SET name=EXCLUDED.name RETURNING id""",
            (p["tmdb_id"], p["name"], p.get("bild")),
        )
        pid = cur.fetchone()["id"]
        cur.execute(
            """INSERT INTO film.mitwirkung (film_id, person_id, art, figur, reihenfolge)
               VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (fid, pid, p["art"], p.get("figur"), p.get("reihenfolge", 999)),
        )
    return str(fid)


def _verarbeiten(cur, vid: str, felder: dict) -> dict:
    """Parser-Ergebnis in Katalog-Zeilen giessen. Idempotent ueber den EAN."""
    # Von Hand zugeordnete Filme nicht wieder ueberschreiben. Ohne EAN wuerde
    # jede Neuauswertung sonst ein zweites Release anlegen und die Korrektur
    # verwerfen -- genau das ist beim Avengers-Steelbook passiert.
    cur.execute(
        """SELECT r.id, r.produkttitel FROM film.vorgang v
             JOIN film.release r ON r.id = v.release_id
            WHERE v.id = %s AND r.quelle = 'manuell'""", (vid,))
    fest = cur.fetchone()
    if fest:
        cur.execute("SELECT film.zone_fuer_release(%s) AS z", (fest["id"],))
        zone = cur.fetchone()["z"]
        # Auch handgesetzte Vorgaenge muessen bestaetigbar bleiben, sonst
        # fehlen sie in der Sammlung und tauchen in keiner Auswertung auf.
        cur.execute(
            """UPDATE film.vorgang SET status='pruefen', hinweis='von Hand gesetzt'
                WHERE id=%s AND status <> 'bestaetigt'""", (vid,))
        return {"release_id": str(fest["id"]), "film_id": None,
                "zone": zone, "titel": fest["produkttitel"],
                "hinweise": ["von Hand gesetzt, unveraendert"], "tmdb_punkte": None}

    hinweise: list[str] = []
    film_id, treffer, sammlung_id = None, None, None

    if tmdb.verfuegbar():
        try:
            treffer = tmdb.suche(
                felder.get("titel_kandidaten") or [],
                laufzeiten=felder.get("laufzeiten") or
                           ([felder["laufzeit_min"]] if felder.get("laufzeit_min") else None),
                klappentext=felder.get("klappentext") or "",
                personen=felder.get("personen") or [])
            if treffer:
                d = tmdb.details(treffer["treffer"]["_id"], treffer.get("art", "movie"))
                film_id = _film_sichern(cur, d)
                sammlung_id = d.get("_collection_id")
            else:
                hinweise.append("Film nicht sicher zugeordnet")
        except Exception as e:
            hinweise.append(f"TMDB nicht erreichbar ({type(e).__name__})")
    else:
        hinweise.append("TMDB-Token fehlt")

    titel = (treffer["treffer"]["title"] if treffer
             else (felder.get("titel_kandidaten") or ["Unbekannt"])[0])

    # Bestehendes Release des Vorgangs weiterverwenden. Ohne das legt jede
    # Neuauswertung fuer EAN-lose Discs ein zweites Release an -- die Sammlung
    # war dadurch von 45 auf 69 Eintraege gewachsen.
    cur.execute("SELECT release_id FROM film.vorgang WHERE id=%s", (vid,))
    bestand = cur.fetchone()
    rid = str(bestand["release_id"]) if bestand and bestand["release_id"] else None

    # Verpackung aus dem Aufdruck. Nur setzen, solange die Huelle noch auf der
    # Vorgabe 'amaray' steht -- was Marco in der Kontrolle von Hand gesetzt hat,
    # bleibt unangetastet. Steht der Wert schon anders, gewinnt die Handarbeit.
    verp = parser.verpackung(felder.get("volltext") or "")
    # Der Schalter im Erfassen-Bild schlaegt den Aufdruck. Marco stellt ihn um,
    # wenn er ein ganzes Brett Mediabooks abarbeitet -- bei Turbine ist die
    # Rueckseite oft leer, da steht schlicht nichts zum Lesen drauf.
    cur.execute("SELECT modus FROM film.vorgang WHERE id=%s", (vid,))
    m = (cur.fetchone() or {}).get("modus")
    if m in ("mediabook", "steelbook", "digipak", "digibook", "box", "schuber"):
        verp = m

    if rid:
        cur.execute(
            """UPDATE film.release SET ean=coalesce(%s, ean), produkttitel=%s,
                                       label=coalesce(%s, label),
                                       regionalcode=coalesce(%s, regionalcode)
                WHERE id=%s""",
            (felder.get("ean"), titel, felder.get("label"), felder.get("regionalcode"), rid))
        if verp:
            cur.execute(
                """UPDATE film.release
                      SET verpackung = %s::film.verpackung_t,
                          breite_mm = (SELECT breite_mm FROM film.verpackung_masse
                                        WHERE verpackung = %s::film.verpackung_t)
                    WHERE id = %s AND verpackung = 'amaray'""", (verp, verp, rid))
        # Alte Auswertungs-Zeilen wegraeumen, sonst verdoppeln sich die Discs
        cur.execute(
            """DELETE FROM film.disc d USING film.fassung fa
                WHERE fa.disc_id = d.id AND d.release_id = %s AND fa.quelle <> 'rip'""", (rid,))
        cur.execute("DELETE FROM film.disc WHERE release_id=%s", (rid,))
        cur.execute("DELETE FROM film.extra WHERE release_id=%s", (rid,))
    elif felder.get("ean"):
        cur.execute(
            """INSERT INTO film.release (ean, produkttitel, verpackung, label, regionalcode,
                                         anzahl_discs, quelle, erfasst_von)
               VALUES (%s,%s,%s::film.verpackung_t,%s,%s,1,'cover',%s)
               ON CONFLICT (ean) DO UPDATE SET produkttitel=EXCLUDED.produkttitel
               RETURNING id""",
            (felder.get("ean"), titel, verp or "amaray", felder.get("label"),
             felder.get("regionalcode"), NUTZER))
        rid = str(cur.fetchone()["id"])
    else:
        cur.execute(
            """INSERT INTO film.release (produkttitel, verpackung, label, regionalcode,
                                         anzahl_discs, quelle, erfasst_von)
               VALUES (%s,%s::film.verpackung_t,%s,%s,1,'cover',%s) RETURNING id""",
            (titel, verp or "amaray", felder.get("label"),
             felder.get("regionalcode"), NUTZER))
        rid = str(cur.fetchone()["id"])

    if verp:
        cur.execute(
            """UPDATE film.release r SET breite_mm = m.breite_mm
                 FROM film.verpackung_masse m
                WHERE m.verpackung = r.verpackung AND r.id = %s
                  AND r.breite_mm IS NULL""", (rid,))

    cur.execute("SELECT count(*) AS n FROM film.disc WHERE release_id=%s", (rid,))
    keine_discs = cur.fetchone()["n"] == 0

    # ---- Boxset: mehrere Laufzeiten + eine TMDB-Filmreihe = mehrere Filme ----
    zeiten = felder.get("laufzeiten") or []
    anzahl = felder.get("filmanzahl")
    # Zwei Laufzeiten reichen NICHT: Rueckseiten nennen oft die Bonus-Laufzeit
    # neben dem Film (R.E.D. hatte 57 und 111 Min und wurde zur Reihe aufgeblasen).
    # Also entweder eine ausdrueckliche Stueckzahl auf der Huelle oder mindestens
    # drei verschiedene Laufzeiten.
    volltext = felder.get("volltext") or ""
    if keine_discs and sammlung_id:
        teile = tmdb.reihe_teile(sammlung_id)
        passend = []

        # 1. Bester Hinweis: die Huelle nennt ihre Filme beim Namen.
        #    Zwei genannte Teile reichen NICHT allein -- bei Fortsetzungen
        #    bricht der Titel oft um, und die Zeile "TERMINATOR" trifft dann
        #    den ersten Teil, obwohl "Terminator 2" gemeint ist. Ab drei
        #    Nennungen ist es eindeutig, bei zwei braucht es die Stueckzahl.
        genannt = [t for t in teile if tmdb.titel_erwaehnt(t["titel"], volltext)]
        if len(genannt) >= 3 or (len(genannt) == 2 and (anzahl or 0) >= 2):
            passend = genannt

        # 2. Nennt die Huelle ausdruecklich MEHR Filme, als namentlich zu
        #    finden waren, gilt die Zahl -- die OCR verschluckt regelmaessig
        #    einzelne Titel (Hobbit: 2 gelesen, "Alle 3 Kinofilme" gedruckt).
        if (anzahl or 0) > len(passend):
            veroeffentlicht = [t for t in teile if t.get("jahr")]
            if len(veroeffentlicht) >= anzahl:
                passend = veroeffentlicht[:anzahl]

        # 3. Sonst ueber die Laufzeiten -- drei oder mehr, zwei koennen
        #    Bonusmaterial sein (R.E.D.: 57 und 111 Minuten).
        if len(passend) < 2 and len(zeiten) >= 3:
            passend = [t for t in teile if t["laufzeit"]
                       and any(abs(t["laufzeit"] - z) <= 6 for z in zeiten)]

        # Gleicher Film darf nicht zweimal in dieselbe Huelle
        gesehen_ids, eindeutig = set(), []
        for t in passend:
            if t["tmdb_id"] not in gesehen_ids:
                gesehen_ids.add(t["tmdb_id"]); eindeutig.append(t)
        passend = eindeutig

        if len(passend) > 1:
            for i, t in enumerate(passend, start=1):
                tfid = _film_sichern(cur, tmdb.details(t["tmdb_id"]))
                cur.execute(
                    "INSERT INTO film.disc (release_id, nr, medium) VALUES (%s,%s,%s) RETURNING id",
                    (rid, i, felder.get("medium", "bd")))
                did = cur.fetchone()["id"]
                cur.execute(
                    """INSERT INTO film.fassung (disc_id, film_id, bezeichnung, laufzeit_min,
                                                 aufloesung, seitenverhaeltnis, hdr, quelle)
                       VALUES (%s,%s,'Kinofassung',%s,%s,%s,%s,'cover')""",
                    (did, tfid, t.get("laufzeit") or None, felder.get("aufloesung"),
                     felder.get("seitenverhaeltnis"), felder.get("hdr") or []))
            # Name der Reihe verwenden, nicht den ersten Teil -- sonst heisst
            # die Jurassic-Box nach einem noch unveroeffentlichten Nachfolger.
            reihenname = (d.get("reihe") if isinstance(d, dict) else None) \
                         or (passend[0].get("titel") or titel).split(" - ")[0] + " — Reihe"
            cur.execute("UPDATE film.release SET anzahl_discs=%s, produkttitel=%s WHERE id=%s",
                        (len(passend), reihenname, rid))
            keine_discs = False
            hinweise.append(f"Boxset aufgeteilt: {len(passend)} Filme")

    if keine_discs:
        cur.execute(
            "INSERT INTO film.disc (release_id, nr, medium) VALUES (%s,1,%s) RETURNING id",
            (rid, felder.get("medium", "bd")),
        )
        did = cur.fetchone()["id"]
        cur.execute(
            """INSERT INTO film.fassung (disc_id, film_id, bezeichnung, laufzeit_min,
                                         aufloesung, seitenverhaeltnis, hdr, quelle)
               VALUES (%s,%s,'Kinofassung',%s,%s,%s,%s,'cover') RETURNING id""",
            (did, film_id, felder.get("laufzeit_min"), felder.get("aufloesung"),
             felder.get("seitenverhaeltnis"), felder.get("hdr") or []),
        )
        fa = cur.fetchone()["id"]
        for t in felder.get("tonspuren", []):
            cur.execute(
                """INSERT INTO film.tonspur (fassung_id, sprache, codec, kanaele, objektbasiert,
                                             verlustfrei, quelle, strittig, notiz)
                   VALUES (%s,%s,%s,%s,%s,%s,'cover',%s,%s)""",
                (fa, t["sprache"], t.get("codec"), t.get("kanaele"),
                 bool(t.get("objektbasiert")), t.get("verlustfrei"),
                 bool(t.get("strittig")), t.get("notiz")),
            )
        for u in felder.get("untertitel", []):
            cur.execute(
                "INSERT INTO film.untertitel (fassung_id, sprache, art) VALUES (%s,%s,%s)",
                (fa, u["sprache"], u["art"]),
            )
        for b in felder.get("bonus", []):
            cur.execute("INSERT INTO film.extra (release_id, bezeichnung) VALUES (%s,%s)", (rid, b))

    cur.execute("SELECT film.zone_fuer_release(%s) AS z", (rid,))
    zone = cur.fetchone()["z"]
    if not zone:
        hinweise.append("Zone unklar")
    if felder.get("ton_strittig"):
        hinweise.append("Tonspur-Zuordnung strittig")
    if not felder.get("ean"):
        hinweise.append("kein EAN lesbar")
    if not felder.get("laufzeit_min"):
        hinweise.append("keine Laufzeit gefunden")
    if len(felder.get("laufzeiten") or []) > 1 and not any(h.startswith("Boxset aufgeteilt") for h in hinweise):
        hinweise.append(f"Boxset — {len(felder['laufzeiten'])} Filme erkannt, Aufteilung offen")

    cur.execute(
        """UPDATE film.release SET treffer_punkte=%s,
               anzahl_discs = GREATEST((SELECT count(*) FROM film.disc d
                                         WHERE d.release_id = film.release.id), 1)
            WHERE id=%s""",
        (treffer["punkte"] if treffer else None, rid))
    cur.execute(
        """UPDATE film.vorgang SET status='pruefen', release_id=%s, ean_erkannt=%s, hinweis=%s
            WHERE id=%s""",
        (rid, felder.get("ean"), " · ".join(hinweise) or None, vid),
    )
    return {"release_id": rid, "film_id": film_id, "zone": zone,
            "titel": titel, "hinweise": hinweise,
            "tmdb_punkte": treffer["punkte"] if treffer else None}


@app.post("/api/vorgang/{vid}/ocr")
async def ocr_ablegen(vid: str, nutzlast: dict):
    """Der Worker liefert rohe OCR-Zeilen. Geparst und zugeordnet wird hier."""
    fotos = nutzlast.get("fotos") or []
    # Zwei Discs in einem Vorgang? Haeufigster Bedienfehler: "Fertig" vergessen.
    ab = parser.teilung_erkennen(fotos)

    with pool.connection() as con, con.cursor() as cur:
        teile: list[tuple[str, list[dict]]] = [(vid, fotos)]
        if ab:
            cur.execute("SELECT modus, quelle_kanal FROM film.vorgang WHERE id=%s", (vid,))
            kopf = cur.fetchone()
            if kopf:
                neu, _ = _teilen(cur, vid, ab, kopf)
                teile = [(vid, fotos[:ab - 1]), (neu, fotos[ab - 1:])]

        ergebnisse = []
        for tvid, tf in teile:
            felder = parser.auswerten(tf)
            cur.execute(
                """INSERT INTO film.auswertung (vorgang_id, modell, ocr_roh, strukturiert, dauer_ms)
                   VALUES (%s,%s,%s,%s,%s)""",
                (tvid, nutzlast.get("modell", "apple-vision"),
                 Json({**nutzlast, "fotos": tf}), Json(felder), nutzlast.get("dauer_ms")))
            erg = _verarbeiten(cur, tvid, felder)
            if ab:
                erg["hinweise"].append("automatisch in 2 Discs geteilt")
                cur.execute(
                    """UPDATE film.vorgang SET hinweis = %s WHERE id = %s""",
                    (" · ".join(erg["hinweise"]), tvid))
            ergebnisse.append({"felder": felder, **erg})

    if ab:
        return {"geteilt_ab": ab, "teile": ergebnisse, **ergebnisse[0]}
    return ergebnisse[0]


@app.post("/api/neu_auswerten")
def neu_auswerten():
    """Alles noch einmal durch Parser und TMDB schicken -- etwa nach einem Token."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT DISTINCT ON (vorgang_id) vorgang_id, ocr_roh
                 FROM film.auswertung ORDER BY vorgang_id, erstellt_am DESC"""
        )
        aufgaben = cur.fetchall()
        ergebnisse = []
        for a in aufgaben:
            felder = parser.auswerten((a["ocr_roh"] or {}).get("fotos") or [])
            ergebnisse.append(_verarbeiten(cur, str(a["vorgang_id"]), felder))
    return {"erneuert": len(ergebnisse), "ergebnisse": ergebnisse}


@app.get("/api/vorschlag/{vid}")
def vorschlag(vid: str):
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT v.id, v.status, v.hinweis, v.ean_erkannt, a.strukturiert,
                      r.id AS release_id, r.produkttitel, r.label, r.regionalcode,
                      film.zone_fuer_release(r.id) AS zone
                 FROM film.vorgang v
                 LEFT JOIN film.auswertung a ON a.vorgang_id = v.id
                 LEFT JOIN film.release r ON r.id = v.release_id
                WHERE v.id = %s ORDER BY a.erstellt_am DESC LIMIT 1""",
            (vid,),
        )
        z = cur.fetchone()
        if not z:
            raise HTTPException(404)
        if z["release_id"]:
            cur.execute(
                """SELECT fi.titel, fi.jahr, fi.beschreibung, fi.genres, fi.poster_pfad,
                          fa.laufzeit_min, fa.aufloesung, fa.seitenverhaeltnis, fa.hdr,
                          d.medium
                     FROM film.disc d
                     JOIN film.fassung fa ON fa.disc_id = d.id
                     LEFT JOIN film.film fi ON fi.id = fa.film_id
                    WHERE d.release_id = %s""",
                (z["release_id"],),
            )
            z["fassungen"] = cur.fetchall()
        return z


# ------------------------------------------------ Sammlung und Suche

@app.post("/api/vorgang/{vid}/bestaetigen")
def bestaetigen(vid: str):
    """Aus einem geprueften Vorgang wird ein Sammlungseintrag."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT release_id FROM film.vorgang WHERE id=%s AND nutzer_id=%s",
                    (vid, NUTZER))
        z = cur.fetchone()
        if not z or not z["release_id"]:
            raise HTTPException(400, "Vorgang hat kein Release")
        rid = z["release_id"]

        cur.execute("SELECT film.zone_fuer_release(%s) AS z", (rid,))
        code = cur.fetchone()["z"]
        cur.execute("SELECT id FROM film.zone WHERE nutzer_id=%s AND code=%s", (NUTZER, code))
        zone = cur.fetchone()
        cur.execute(
            """INSERT INTO film.sammlung (nutzer_id, release_id, zone_id, sortierschluessel)
               SELECT %s, %s, %s, film.sortierschluessel(
                        coalesce((SELECT fi.titel FROM film.disc d
                                    JOIN film.fassung fa ON fa.disc_id=d.id
                                    JOIN film.film fi ON fi.id=fa.film_id
                                   WHERE d.release_id=r.id LIMIT 1), r.produkttitel))
                 FROM film.release r WHERE r.id=%s
               ON CONFLICT (nutzer_id, release_id) DO UPDATE
                 SET zone_id=EXCLUDED.zone_id, sortierschluessel=EXCLUDED.sortierschluessel
               RETURNING id""",
            (NUTZER, rid, zone["id"] if zone else None, rid),
        )
        sid = cur.fetchone()["id"]
        cur.execute("UPDATE film.vorgang SET status='bestaetigt', bestaetigt_am=now() WHERE id=%s",
                    (vid,))
        cur.execute("SELECT wo, zone, fach FROM film.v_standort WHERE sammlung_id=%s", (sid,))
        ort = cur.fetchone() or {}
        cur.execute("SELECT davor, danach FROM film.v_nachbarn WHERE sammlung_id=%s", (sid,))
        nb = cur.fetchone() or {}
        # Plan-basierter Einraeum-Hinweis (gleiche Quelle wie das Regal-Home).
        einraeum = _einraeum_info(cur, rid)
    return {"sammlung_id": str(sid), **ort, **nb, "einraeum": einraeum}


@app.get("/api/schnellpruefung")
def schnellpruefung(limit: int = 400):
    """
    Alles Unbestaetigte am Stueck, mit Foto -- zum Durchtippen.

    Nach dem Bilddurchlauf stimmen die Titel meistens. Was bleibt, ist die
    Verpackung: die entscheidet die Zone und laesst sich am Foto in einer
    Sekunde erkennen, waehrend sie aus dem Aufdruck oft gar nicht hervorgeht.
    Deshalb eine Ansicht, die nur danach fragt.
    """
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT v.id AS vorgang_id, r.id AS release_id, r.produkttitel,
                      r.verpackung::text, r.vision_antwort,
                      film.filme_in_huelle(r.id) AS filme,
                      film.zone_fuer_release(r.id) AS zone,
                      (SELECT fi.jahr FROM film.disc d
                         JOIN film.fassung fa ON fa.disc_id=d.id
                         JOIN film.film fi ON fi.id=fa.film_id
                        WHERE d.release_id=r.id ORDER BY d.nr LIMIT 1) AS jahr,
                      (SELECT string_agg(fi.titel, ' · ' ORDER BY fi.jahr)
                         FROM film.disc d
                         JOIN film.fassung fa ON fa.disc_id=d.id
                         JOIN film.film fi ON fi.id=fa.film_id
                        WHERE d.release_id=r.id) AS enthalten,
                      (SELECT f.pfad FROM film.foto f
                        WHERE f.vorgang_id=v.id ORDER BY f.nr LIMIT 1) AS foto,
                      (SELECT f.pfad FROM film.foto f
                        WHERE f.vorgang_id=v.id ORDER BY f.nr DESC LIMIT 1) AS foto_hinten,
                      (SELECT d.medium::text FROM film.disc d
                        WHERE d.release_id=r.id ORDER BY d.nr LIMIT 1) AS medium
                 FROM film.vorgang v
                 JOIN film.release r ON r.id = v.release_id
                 LEFT JOIN film.sammlung s ON s.release_id = r.id
                WHERE v.nutzer_id = %s AND s.release_id IS NULL
                  AND v.status <> 'bestaetigt'
                ORDER BY film.sortierschluessel(r.produkttitel)
                LIMIT %s""", (NUTZER, limit))
        return cur.fetchall()


@app.post("/api/schnellpruefung/{vid}")
def schnell_erledigt(vid: str, verpackung: str = "amaray", medium: str | None = None):
    """
    Ein Tipp: Verpackung setzen, Zone neu bestimmen, Huelle uebernehmen.

    Sagt Marco "Box", die Huelle hat aber nur einen Film, dann fehlt die
    Aufteilung noch. Statt ihn tippen zu lassen, geht sie zurueck ans
    Bild-Modell -- mit dem Auftrag, die enthaltenen Filme aufzuzaehlen.
    """
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT release_id FROM film.vorgang WHERE id=%s AND nutzer_id=%s",
                    (vid, NUTZER))
        z = cur.fetchone()
        if not z or not z["release_id"]:
            raise HTTPException(400, "Vorgang hat kein Release")
        rid = str(z["release_id"])

        cur.execute(
            """UPDATE film.release
                  SET verpackung = %s::film.verpackung_t,
                      breite_mm = (SELECT breite_mm FROM film.verpackung_masse
                                    WHERE verpackung = %s::film.verpackung_t)
                WHERE id = %s""", (verpackung, verpackung, rid))
        if medium:
            cur.execute("UPDATE film.disc SET medium=%s::film.medium_t WHERE release_id=%s",
                        (medium, rid))

        cur.execute("SELECT film.filme_in_huelle(%s) AS n", (rid,))
        filme = cur.fetchone()["n"] or 0
        box_offen = verpackung in ("box", "schuber") and filme < 2
        if box_offen:
            cur.execute("UPDATE film.release SET vision_versuch=NULL WHERE id=%s", (rid,))

    erg = bestaetigen(vid)
    return {**erg, "box_offen": box_offen, "filme": filme}


@app.post("/api/release/{rid}/reihe")
def reihe_setzen(rid: str, collection_id: int, anzahl: int | None = None):
    """
    Ganze Filmreihe auf eine Huelle legen -- fuer Sammelboxen, die selbst kein
    Film sind ("Asterix - Die grosse Edition" mit 20 Blu-rays). Je Teil eine
    Disc, unveroeffentlichte Teile bleiben aussen vor.
    """
    teile = [t for t in tmdb.reihe_teile(collection_id) if t.get("jahr")]
    # Manche Editionen enthalten nur die aelteren Teile einer Reihe
    # (Asterix "Die grosse Edition": 7 von 10 Zeichentrickfilmen).
    if anzahl and 0 < anzahl < len(teile):
        teile = teile[:anzahl]
    if not teile:
        raise HTTPException(404, "Reihe ohne veroeffentlichte Teile")
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT medium FROM film.disc WHERE release_id=%s ORDER BY nr LIMIT 1", (rid,))
        z = cur.fetchone()
        medium = (z or {}).get("medium") or "bd"
        cur.execute("DELETE FROM film.disc WHERE release_id=%s", (rid,))
        for i, t in enumerate(teile, start=1):
            fid = _film_sichern(cur, tmdb.details(t["tmdb_id"]))
            cur.execute("INSERT INTO film.disc (release_id, nr, medium) VALUES (%s,%s,%s) RETURNING id",
                        (rid, i, medium))
            did = cur.fetchone()["id"]
            cur.execute(
                """INSERT INTO film.fassung (disc_id, film_id, bezeichnung, laufzeit_min, quelle)
                   VALUES (%s,%s,'Kinofassung',%s,'manuell')""",
                (did, fid, t.get("laufzeit") or None))
        cur.execute("SELECT name FROM film.reihe WHERE id=%s", (collection_id,))
        r = cur.fetchone()
        name = (r or {}).get("name") or f"Reihe {collection_id}"
        cur.execute(
            "UPDATE film.release SET produkttitel=%s, anzahl_discs=%s, quelle='manuell' WHERE id=%s",
            (name, len(teile), rid))
        cur.execute(
            """UPDATE film.sammlung SET sortierschluessel = film.sortierschluessel(%s)
                WHERE release_id=%s AND nutzer_id=%s""", (name, rid, NUTZER))
    return {"titel": name, "filme": len(teile)}


@app.get("/api/tmdb_reihen")
def tmdb_reihen(q: str):
    """Filmreihen suchen -- fuer die Handkorrektur von Sammelboxen."""
    if not tmdb.verfuegbar():
        raise HTTPException(503, "TMDB-Token fehlt")
    try:
        d = tmdb._hole("/search/collection", query=q)
    except Exception as e:
        raise HTTPException(502, str(e))
    return [{"collection_id": c["id"], "name": c.get("name"),
             "poster": f"{tmdb.BILD}/w185{c['poster_path']}" if c.get("poster_path") else None}
            for c in d.get("results", [])[:8]]


@app.get("/api/tmdb_suche")
def tmdb_suche(q: str):
    """
    Freie TMDB-Suche fuer die Handkorrektur -- Filme UND Serien.

    Mehrteiler wie "Ken Follett: Die Tore der Welt" sind auf TMDB Serien.
    Ohne die TV-Suche waren sie von Hand schlicht nicht auffindbar.
    """
    if not tmdb.verfuegbar():
        raise HTTPException(503, "TMDB-Token fehlt")
    aus = []
    for pfad, art in (("/search/movie", "movie"), ("/search/tv", "tv")):
        try:
            tr = tmdb._hole(pfad, query=q, include_adult="false").get("results", [])
        except Exception:
            continue
        for f in tr[:8]:
            datum = f.get("release_date") or f.get("first_air_date") or ""
            aus.append({
                "tmdb_id": f["id"], "art": art,
                "titel": f.get("title") or f.get("name"),
                "originaltitel": f.get("original_title") or f.get("original_name"),
                "jahr": datum[:4],
                "poster": f"{tmdb.BILD}/w185{f['poster_path']}" if f.get("poster_path") else None,
                "beliebtheit": f.get("popularity") or 0,
                "beschreibung": (f.get("overview") or "")[:180]})
    return sorted(aus, key=lambda x: -x["beliebtheit"])[:14]


@app.post("/api/release/{rid}/film")
def film_setzen(rid: str, tmdb_id: int, ergaenzen: bool = False, art: str = "movie"):
    """
    Film einer Disc von Hand zuordnen.

    Noetig bei Huellen ohne brauchbaren Text -- Steelbooks tragen oft nur ein
    Logo (Avengers: Endgame) und geben der Erkennung schlicht nichts.
    """
    with pool.connection() as con, con.cursor() as cur:
        fid = _film_sichern(cur, tmdb.details(tmdb_id, art))
        cur.execute("SELECT titel FROM film.film WHERE id=%s", (fid,))
        titel = cur.fetchone()["titel"]

        if ergaenzen:
            # Mediabooks und Doppelsets tragen zwei Filme auf einer Huelle
            # (Baby Assassins 1+2). Dann kommt eine weitere Disc dazu,
            # statt die vorhandene zu ueberschreiben.
            cur.execute(
                "SELECT coalesce(max(nr),0)+1 AS n FROM film.disc WHERE release_id=%s", (rid,))
            nr = cur.fetchone()["n"]
            cur.execute("SELECT medium FROM film.disc WHERE release_id=%s ORDER BY nr LIMIT 1",
                        (rid,))
            z = cur.fetchone()
            cur.execute("INSERT INTO film.disc (release_id, nr, medium) VALUES (%s,%s,%s) RETURNING id",
                        (rid, nr, (z or {}).get("medium", "bd")))
            did = cur.fetchone()["id"]
            cur.execute(
                """INSERT INTO film.fassung (disc_id, film_id, bezeichnung, laufzeit_min, quelle)
                   VALUES (%s,%s,'Kinofassung',
                           (SELECT laufzeit_tmdb FROM film.film WHERE id=%s),'manuell')""",
                (did, fid, fid))
            cur.execute(
                """SELECT string_agg(DISTINCT fi.titel, ' + ' ORDER BY fi.titel) AS t,
                          count(DISTINCT fi.id) AS n
                     FROM film.disc d JOIN film.fassung fa ON fa.disc_id=d.id
                     JOIN film.film fi ON fi.id=fa.film_id WHERE d.release_id=%s""", (rid,))
            g = cur.fetchone()
            titel = g["t"] or titel
            cur.execute(
                "UPDATE film.release SET produkttitel=%s, anzahl_discs=%s, quelle='manuell' WHERE id=%s",
                (titel, g["n"], rid))
        else:
            cur.execute(
                """UPDATE film.fassung fa SET film_id=%s
                     FROM film.disc d WHERE d.id = fa.disc_id AND d.release_id = %s""",
                (fid, rid))
            cur.execute("UPDATE film.release SET produkttitel=%s, quelle='manuell' WHERE id=%s",
                        (titel, rid))
        # Sortierschluessel nachziehen, sonst steht die Disc am falschen Platz
        cur.execute(
            """UPDATE film.sammlung SET sortierschluessel = film.sortierschluessel(%s)
                WHERE release_id=%s AND nutzer_id=%s""", (titel, rid, NUTZER))
        cur.execute("""UPDATE film.vorgang SET hinweis = NULL
                        WHERE release_id=%s AND hinweis IS NOT NULL""", (rid,))
    return {"release_id": rid, "titel": titel}


@app.post("/api/box_anlegen")
def box_anlegen(nutzlast: dict):
    """Eine Box (mehrere Filme) manuell anlegen: TMDB-Details holen, Release +
    Discs/Fassungen + Sammlungseintrag erzeugen, optional im Regal an einen
    Platz pinnen (mit eigenem Cover). Fuer Boxen ohne Barcode/Scan."""
    titel = (nutzlast.get("titel") or "").strip()
    tmdb_ids = nutzlast.get("tmdb_ids") or []
    medium = nutzlast.get("medium") or "uhd"
    zone = nutzlast.get("zone")
    if not titel or not tmdb_ids:
        raise HTTPException(400, "titel und tmdb_ids noetig")
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """INSERT INTO film.release (produkttitel, verpackung, anzahl_discs, quelle)
               VALUES (%s,'box'::film.verpackung_t,%s,'manuell') RETURNING id""",
            (titel, len(tmdb_ids)))
        rid = cur.fetchone()["id"]
        for i, tid in enumerate(tmdb_ids, start=1):
            fid = _film_sichern(cur, tmdb.details(int(tid)))
            cur.execute(
                "INSERT INTO film.disc (release_id, nr, medium) VALUES (%s,%s,%s::film.medium_t) RETURNING id",
                (rid, i, medium))
            did = cur.fetchone()["id"]
            cur.execute(
                """INSERT INTO film.fassung (disc_id, film_id, bezeichnung, laufzeit_min, quelle)
                   VALUES (%s,%s,'Kinofassung',(SELECT laufzeit_tmdb FROM film.film WHERE id=%s),'manuell')""",
                (did, fid, fid))
        if zone:
            cur.execute("SELECT id FROM film.zone WHERE nutzer_id=%s AND code=%s", (NUTZER, zone))
        else:
            cur.execute("SELECT film.zone_fuer_release(%s) AS z", (rid,))
            cur.execute("SELECT id FROM film.zone WHERE nutzer_id=%s AND code=%s",
                        (NUTZER, cur.fetchone()["z"]))
        zr = cur.fetchone()
        zid = zr["id"] if zr else None
        cur.execute(
            """INSERT INTO film.sammlung (nutzer_id, release_id, zone_id, sortierschluessel)
               VALUES (%s,%s,%s, film.sortierschluessel(%s))
               ON CONFLICT (nutzer_id, release_id) DO UPDATE SET zone_id=EXCLUDED.zone_id""",
            (NUTZER, rid, zid, titel))
        turm = nutzlast.get("turm"); ebene = nutzlast.get("ebene"); fach = nutzlast.get("fach")
        bild = (nutzlast.get("bild") or "").strip() or None
        if zid and turm is not None and ebene is not None and fach is not None:
            _undo_push(cur, zid, turm, ebene)
            cur.execute(
                """INSERT INTO film.regal_override
                       (nutzer_id, zone_id, turm, ebene, fach, release_id, bild, einschub)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,false)
                   ON CONFLICT (nutzer_id, zone_id, turm, ebene, fach)
                   DO UPDATE SET release_id=EXCLUDED.release_id, label=NULL, leer=false,
                                 bild=EXCLUDED.bild, einschub=false""",
                (NUTZER, zid, turm, ebene, fach, rid, bild))
        cur.execute(
            """SELECT fa.film_id::text AS fid FROM film.disc d
                 JOIN film.fassung fa ON fa.disc_id=d.id WHERE d.release_id=%s ORDER BY d.nr LIMIT 1""",
            (rid,))
        fid0 = cur.fetchone()["fid"]
    return {"ok": True, "release_id": str(rid), "film_id": fid0}


@app.post("/api/fach_film")
def fach_film(nutzlast: dict):
    """Einen EINZELNEN Film aus TMDB neu in die Sammlung holen und direkt an
    einen Regalplatz setzen. Fuer den Fall, dass ein Regal-Scan einen Film
    erkennt, den es in der Sammlung noch gar nicht gibt -- so kann der Nutzer
    ihn selbst nachtragen, ohne die Huelle erst zu scannen."""
    tmdb_id = nutzlast.get("tmdb_id")
    if not tmdb_id:
        raise HTTPException(400, "tmdb_id noetig")
    art = nutzlast.get("art") or "movie"
    medium = nutzlast.get("medium") or "bd"
    verp = nutzlast.get("verpackung") or "amaray"
    zone = nutzlast.get("zone")
    turm = nutzlast.get("turm"); ebene = nutzlast.get("ebene"); fach = nutzlast.get("fach")
    with pool.connection() as con, con.cursor() as cur:
        d = tmdb.details(int(tmdb_id), art)
        fid = _film_sichern(cur, d)
        titel = d["titel"]
        cur.execute(
            """INSERT INTO film.release (produkttitel, verpackung, anzahl_discs, quelle)
               VALUES (%s,%s::film.verpackung_t,1,'manuell') RETURNING id""", (titel, verp))
        rid = cur.fetchone()["id"]
        cur.execute(
            "INSERT INTO film.disc (release_id, nr, medium) VALUES (%s,1,%s::film.medium_t) RETURNING id",
            (rid, medium))
        did = cur.fetchone()["id"]
        cur.execute(
            """INSERT INTO film.fassung (disc_id, film_id, bezeichnung, laufzeit_min, quelle)
               VALUES (%s,%s,'Kinofassung',(SELECT laufzeit_tmdb FROM film.film WHERE id=%s),'manuell')""",
            (did, fid, fid))
        if zone:
            cur.execute("SELECT id FROM film.zone WHERE nutzer_id=%s AND code=%s", (NUTZER, zone))
        else:
            cur.execute("SELECT film.zone_fuer_release(%s) AS z", (rid,))
            cur.execute("SELECT id FROM film.zone WHERE nutzer_id=%s AND code=%s",
                        (NUTZER, cur.fetchone()["z"]))
        zr = cur.fetchone(); zid = zr["id"] if zr else None
        cur.execute(
            """INSERT INTO film.sammlung (nutzer_id, release_id, zone_id, sortierschluessel)
               VALUES (%s,%s,%s, film.sortierschluessel(%s))
               ON CONFLICT (nutzer_id, release_id) DO UPDATE SET zone_id=EXCLUDED.zone_id""",
            (NUTZER, rid, zid, titel))
        if zid and turm is not None and ebene is not None and fach is not None:
            _undo_push(cur, zid, int(turm), int(ebene))
            cur.execute(
                """INSERT INTO film.regal_override
                       (nutzer_id, zone_id, turm, ebene, fach, release_id, einschub)
                   VALUES (%s,%s,%s,%s,%s,%s,false)
                   ON CONFLICT (nutzer_id, zone_id, turm, ebene, fach)
                   DO UPDATE SET release_id=EXCLUDED.release_id, label=NULL, leer=false, einschub=false""",
                (NUTZER, zid, int(turm), int(ebene), int(fach), rid))
    return {"ok": True, "release_id": str(rid), "titel": titel}


@app.get("/api/release/{rid}/fotos")
def release_fotos(rid: str):
    """Die Fotos zu einer Disc -- damit man beim Korrigieren die Huelle sieht."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT f.id, f.nr, f.rolle, f.pfad
                 FROM film.foto f JOIN film.vorgang v ON v.id = f.vorgang_id
                WHERE v.release_id = %s ORDER BY f.nr""", (rid,))
        return cur.fetchall()


# Muss VOR /api/sammlung/{sid} stehen -- sonst faengt der Platzhalter
# den Pfad "uebersicht" ab und die Route stirbt im UUID-Parser.
@app.get("/api/sammlung/uebersicht")
def uebersicht():
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT * FROM film.v_zone_belegung WHERE nutzer_id=%s ORDER BY code", (NUTZER,))
        zonen = cur.fetchall()
        cur.execute(
            """SELECT unnest(genres) AS genre, count(*) AS n
                 FROM film.v_suche WHERE nutzer_id=%s AND genres IS NOT NULL
                GROUP BY 1 ORDER BY n DESC LIMIT 8""", (NUTZER,))
        genres = cur.fetchall()
        cur.execute("SELECT count(*) AS n FROM film.sammlung WHERE nutzer_id=%s", (NUTZER,))
        return {"zonen": zonen, "genres": genres, "gesamt": cur.fetchone()["n"]}


@app.get("/api/sammlung/{sid}")
def sammlung_eintrag(sid: str):
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT * FROM film.v_suche WHERE sammlung_id=%s", (sid,))
        z = cur.fetchone()
        if not z:
            raise HTTPException(404)
        cur.execute("SELECT * FROM film.test WHERE sammlung_id=%s", (sid,))
        z["test"] = cur.fetchone()
        return z


@app.post("/api/sammlung/{sid}/test")
def test_speichern(sid: str, daten: dict):
    """Antworten aus dem Blog-Fragebogen sichern."""
    felder = ("oled_text", "beamer_text", "ton_text", "urteil", "persoenlich")
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """INSERT INTO film.test (sammlung_id, oled_text, beamer_text, ton_text,
                                      urteil, persoenlich, status, getestet_am)
               VALUES (%s,%s,%s,%s,%s,%s,%s, current_date)
               ON CONFLICT (sammlung_id) DO UPDATE SET
                 oled_text=EXCLUDED.oled_text, beamer_text=EXCLUDED.beamer_text,
                 ton_text=EXCLUDED.ton_text, urteil=EXCLUDED.urteil,
                 persoenlich=EXCLUDED.persoenlich,
                 status=EXCLUDED.status, getestet_am=current_date
               RETURNING id""",
            (sid, *(daten.get(f) for f in felder), daten.get("status", "entwurf")))
        return {"id": str(cur.fetchone()["id"])}


@app.get("/api/sammlung/{sid}/blogentwurf")
def blogentwurf(sid: str):
    """
    Erzeugt einen Artikelentwurf im Aufbau der Reihe "UHD im Test".

    Die technischen Absaetze kommen aus den erfassten Daten, die subjektiven
    aus dem Fragebogen. Kein erfundener Text -- was nicht belegt ist, steht
    als offene Frage drin.
    """
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT * FROM film.v_suche WHERE sammlung_id=%s", (sid,))
        f = cur.fetchone()
        if not f:
            raise HTTPException(404)
        cur.execute("SELECT * FROM film.test WHERE sammlung_id=%s", (sid,))
        t = cur.fetchone() or {}
        cur.execute(
            """SELECT t.sprache, t.codec, t.kanaele, t.objektbasiert, t.strittig, t.quelle
                 FROM film.tonspur t
                 JOIN film.fassung fa ON fa.id = t.fassung_id
                 JOIN film.disc d ON d.id = fa.disc_id
                WHERE d.release_id = %s ORDER BY t.sprache""", (f["release_id"],))
        spuren = cur.fetchall()

    de = [s for s in spuren if s["sprache"] == "de"]
    og = [s for s in spuren if s["sprache"] != "de"]
    def beschreib(s):
        return " ".join(x for x in [s["codec"] or "Codec unbekannt", s["kanaele"]] if x)

    z = []
    z.append(f"# {f['titel']} ({f['jahr']})\n")
    if f.get("regie"):
        z.append(f"*Regie {f['regie']}* · {', '.join(f.get('genres') or [])}\n")
    z.append("## Der Film in drei Sätzen\n")
    z.append((f.get("beschreibung") or "").strip() or "_noch schreiben_")
    z.append("\n_(eigenen Eindruck ergänzen, nicht die Handlung nacherzählen)_\n")

    z.append("## Bild am OLED\n")
    bild = " · ".join(x for x in [f.get("aufloesung"), f.get("seitenverhaeltnis"),
                                  ", ".join(f.get("hdr") or [])] if x)
    z.append(f"Scheibe liefert {bild or 'Format unbekannt'}.\n")
    z.append((t.get("oled_text") or "_noch schreiben_") + "\n")

    z.append("## Bild auf der Leinwand\n")
    z.append((t.get("beamer_text") or "_noch schreiben_") + "\n")

    z.append("## Ton deutsch gegen Original\n")
    if de or og:
        for s in og:
            z.append(f"- Original ({s['sprache']}): **{beschreib(s)}**")
        for s in de:
            z.append(f"- Deutsch: **{beschreib(s)}**")
        if any(s["strittig"] for s in spuren):
            z.append("\n> Die Hülle nennt Sprachen und Codec getrennt — welche Spur "
                     "objektbasiert ist, klärt nur der Rip. Vor Veröffentlichung prüfen.")
        elif de and og and de[0].get("objektbasiert") is False and og[0].get("objektbasiert"):
            z.append("\n> **Die deutsche Spur bleibt hinter dem Original zurück.**")
    else:
        z.append("_Tonspuren noch nicht erfasst_")
    z.append("\n" + (t.get("ton_text") or "_noch schreiben_") + "\n")

    z.append("## Ausstattung und Label\n")
    z.append(" · ".join(x for x in [f.get("label"), f.get("verpackung"),
                                    f.get("ean") and f"EAN {f['ean']}"] if x) or "_ergänzen_")
    z.append("\n## Scheibe oder Streaming?\n")
    z.append(t.get("urteil") or "_noch schreiben_")
    z.append(f"\n---\nSteht bei mir in {f.get('wo') or 'noch nicht einsortiert'}.")

    return {"titel": f["titel"], "markdown": "\n".join(z)}


@app.post("/api/sammlung/{sid}/blog_start")
def blog_start(sid: str):
    """
    Artikel in Auftrag geben.

    Der Entwurfsgenerator lieferte bisher nur ein Geruest mit Platzhaltern --
    den Text musste Marco selbst schreiben. Jetzt uebernimmt das der Mac mini
    (dort laeuft Claude im angemeldeten Benutzerkontext), und danach geht der
    fertige Text durch die n8n-Pipeline fuer Bild, Podcast und Tags.
    """
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT sammlung_id FROM film.v_suche WHERE sammlung_id=%s", (sid,))
        if not cur.fetchone():
            raise HTTPException(404, "Eintrag unbekannt")
        cur.execute(
            """INSERT INTO film.test (sammlung_id, status, gestartet_am)
               VALUES (%s, 'schreiben', now())
               ON CONFLICT (sammlung_id) DO UPDATE
                 SET status='schreiben', gestartet_am=now(), fehler=NULL
               RETURNING id""", (sid,))
        return {"id": str(cur.fetchone()["id"]), "status": "schreiben"}


@app.get("/api/blog_arbeit")
def blog_arbeit():
    """
    Naechster Blog-Auftrag fuer den Mac mini -- mit allen Fakten zum Film.

    Bewusst alles mitgeben, was belegt ist: Tonspuren, Bildformat, Ausstattung,
    Regalplatz, Reihe. Der Schreiber soll nichts erfinden muessen.
    """
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT t.sammlung_id, t.oled_text, t.beamer_text, t.ton_text,
                      t.urteil, t.persoenlich
                 FROM film.test t WHERE t.status = 'schreiben'
                ORDER BY t.gestartet_am LIMIT 1""")
        auftrag = cur.fetchone()
        if not auftrag:
            return {"auftrag": None}
        sid = str(auftrag["sammlung_id"])
        cur.execute("SELECT * FROM film.v_suche WHERE sammlung_id=%s", (sid,))
        f = cur.fetchone()
        cur.execute(
            """SELECT t.sprache, t.codec, t.kanaele, t.objektbasiert, t.verlustfrei,
                      t.strittig
                 FROM film.tonspur t
                 JOIN film.fassung fa ON fa.id = t.fassung_id
                 JOIN film.disc d ON d.id = fa.disc_id
                WHERE d.release_id = %s ORDER BY t.sprache""", (f["release_id"],))
        spuren = cur.fetchall()
        cur.execute(
            """SELECT titel, jahr, habe_ich FROM film.v_luecken
                WHERE reihe_id = (SELECT reihe_id FROM film.film WHERE id=%s)
                ORDER BY jahr""", (f["film_id"],))
        reihe = cur.fetchall()
    return {"auftrag": sid, "film": f, "tonspuren": spuren, "reihe": reihe,
            "fragebogen": {k: auftrag[k] for k in
                           ("persoenlich", "oled_text", "beamer_text",
                            "ton_text", "urteil")}}


@app.post("/api/sammlung/{sid}/blogtext")
def blogtext_ablegen(sid: str, nutzlast: dict):
    """Fertiger Artikel vom Mac mini. Danach ist n8n dran."""
    md = (nutzlast.get("markdown") or "").strip()
    if len(md) < 400:
        with pool.connection() as con, con.cursor() as cur:
            cur.execute("UPDATE film.test SET status='fehler', fehler=%s WHERE sammlung_id=%s",
                        (f"Text zu kurz ({len(md)} Zeichen)", sid))
        raise HTTPException(400, "Text zu kurz")
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """UPDATE film.test SET markdown=%s, status='text_da', fehler=NULL
                WHERE sammlung_id=%s RETURNING id""", (md, sid))
        if not cur.fetchone():
            raise HTTPException(404)
    return {"gespeichert": True, "zeichen": len(md)}


@app.post("/api/sammlung/{sid}/blog_fertig")
def blog_fertig(sid: str, nutzlast: dict):
    """Rueckmeldung nach dem n8n-Lauf: WordPress-Entwurf steht."""
    with pool.connection() as con, con.cursor() as cur:
        if nutzlast.get("fehler"):
            cur.execute("UPDATE film.test SET status='fehler', fehler=%s WHERE sammlung_id=%s",
                        (str(nutzlast["fehler"])[:400], sid))
            return {"status": "fehler"}
        cur.execute(
            """UPDATE film.test SET status='entwurf', fertig_am=now(),
                   wp_post_id=%s, wp_bild_id=%s, wp_audio_id=%s, blog_url=%s, fehler=NULL
                WHERE sammlung_id=%s""",
            (nutzlast.get("post_id"), nutzlast.get("bild_id"), nutzlast.get("audio_id"),
             nutzlast.get("url"), sid))
    return {"status": "entwurf"}


@app.get("/api/sammlung/{sid}/blogmarkdown")
def blogmarkdown(sid: str):
    """Der geschriebene Artikel im Rohtext -- fuer die Pipeline und zum Lesen."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT markdown, status FROM film.test WHERE sammlung_id=%s", (sid,))
        z = cur.fetchone()
        if not z or not z["markdown"]:
            raise HTTPException(404, "noch kein Text")
        return {"markdown": z["markdown"], "status": z["status"]}


@app.get("/api/blog_stand")
def blog_stand():
    """Alle Blog-Aufträge mit ihrem Stand."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT t.sammlung_id, t.status, t.fehler, t.wp_post_id, t.blog_url,
                      t.gestartet_am, t.fertig_am, length(t.markdown) AS zeichen,
                      v.titel, v.jahr, v.poster_pfad
                 FROM film.test t
                 JOIN film.v_suche v ON v.sammlung_id = t.sammlung_id
                ORDER BY t.gestartet_am DESC NULLS LAST""")
        return cur.fetchall()


@app.get("/api/release/{rid}/fotos_alt")
def _alt(rid: str):
    return release_fotos(rid)


@app.post("/api/schlagworte_auffrischen")
def schlagworte_auffrischen():
    """Schlagworte fuer alle bereits erfassten Filme nachtragen."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT id, tmdb_id FROM film.film WHERE tmdb_id IS NOT NULL")
        filme = cur.fetchall()
        n = 0
        for f in filme:
            try:
                d = tmdb.details(f["tmdb_id"])
            except Exception:
                continue
            for k in d.get("_schlagworte", []):
                cur.execute(
                    """INSERT INTO film.film_schlagwort (film_id, schlagwort_id, name)
                       VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""",
                    (f["id"], k["id"], k["name"]))
            n += 1
    return {"filme": n}


@app.post("/api/franchises_auffrischen")
def franchises_auffrischen():
    """
    Franchises aus den eigenen Daten ableiten: ein Schlagwort, das mindestens
    zwei Filme der Sammlung teilen, sinnvoll gross ist und nichts Generisches
    beschreibt. So findet sich das MCU von selbst, ohne feste Liste.
    """
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT fs.schlagwort_id, fs.name, count(DISTINCT fi.id) AS n
                 FROM film.film_schlagwort fs
                 JOIN film.film fi ON fi.id = fs.film_id
                 JOIN film.fassung fa ON fa.film_id = fi.id
                 JOIN film.disc d ON d.id = fa.disc_id
                 JOIN film.sammlung s ON s.release_id = d.release_id AND s.nutzer_id = %s
                GROUP BY fs.schlagwort_id, fs.name
               HAVING count(DISTINCT fi.id) >= 2
                ORDER BY n DESC""", (NUTZER,))
        kandidaten = [k for k in cur.fetchall() if tmdb.ist_franchise(k["name"])]

        angelegt = []
        for k in kandidaten[:12]:
            filme = tmdb.franchise_filme(k["schlagwort_id"])
            # Zu klein ist keine Reihe, zu gross ist ein Genre
            if not (2 <= len(filme) <= 120):
                continue
            cur.execute(
                """INSERT INTO film.franchise (schlagwort_id, name, anzahl, geholt_am)
                   VALUES (%s,%s,%s, now())
                   ON CONFLICT (schlagwort_id) DO UPDATE
                     SET name=EXCLUDED.name, anzahl=EXCLUDED.anzahl, geholt_am=now()""",
                (k["schlagwort_id"], k["name"], len(filme)))
            for f in filme:
                cur.execute(
                    """INSERT INTO film.franchise_teil
                         (schlagwort_id, tmdb_id, titel, jahr, poster, beliebtheit)
                       VALUES (%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (schlagwort_id, tmdb_id) DO UPDATE
                         SET titel=EXCLUDED.titel, jahr=EXCLUDED.jahr,
                             poster=EXCLUDED.poster, beliebtheit=EXCLUDED.beliebtheit""",
                    (k["schlagwort_id"], f["tmdb_id"], f["titel"], f["jahr"],
                     f["poster"], f["beliebtheit"]))
            angelegt.append({"name": k["name"], "filme": len(filme), "meine": k["n"]})
    return {"franchises": angelegt}


@app.get("/api/franchise_luecken")
def franchise_luecken():
    jetzt = datetime.now().year
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT schlagwort_id, franchise, tmdb_id, titel, jahr, poster, habe_ich
                 FROM film.v_franchise_luecken WHERE nutzer_id=%s""", (NUTZER,))
        zeilen = cur.fetchall()
    gruppen: dict[int, dict] = {}
    for z in zeilen:
        g = gruppen.setdefault(z["schlagwort_id"],
                               {"franchise": z["franchise"], "teile": [],
                                "habe": 0, "fehlt": 0, "kommt": 0})
        z["kommt_noch"] = (not z["habe_ich"]) and (z["jahr"] is None or z["jahr"] > jetzt)
        g["teile"].append(z)
        if z["habe_ich"]:      g["habe"] += 1
        elif z["kommt_noch"]:  g["kommt"] += 1
        else:                  g["fehlt"] += 1
    return sorted((g for g in gruppen.values() if g["habe"] >= 2 and g["fehlt"]),
                  key=lambda g: -g["habe"])


@app.get("/api/pruefen")
def pruefen(limit: int = 60):
    """Die unsichersten Zuordnungen zuerst -- als Arbeitsliste."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT * FROM film.v_pruefen
                WHERE nutzer_id=%s AND verdacht > 0
                ORDER BY verdacht DESC, titel LIMIT %s""", (NUTZER, limit))
        return cur.fetchall()


@app.get("/api/vision_arbeit")
def vision_arbeit():
    """Fuer den Mac-Worker -- nur, wenn diese Aufgabe auf 'mac-cli' steht."""
    if not _mac_worker_zustaendig("cover"):
        return {"release": None}
    return _vision_arbeit()


def _vision_arbeit():
    """
    Naechster Fall fuers Bild-Modell.

    Frueher lief das nur ab Verdachtswert 26, also bei rund 15 Prozent der
    Discs. Die Texterkennung war aber auch dort schlecht, wo sie sich sicher
    gab -- ein sauber gelesener Fragmenttitel trifft eben zuverlaessig den
    falschen Film. Deshalb geht jetzt jede Huelle einmal durchs Bild-Modell,
    schlimmster Verdacht zuerst. `vision_versuch` ist die Warteschlange.

    Unbestaetigte Huellen aus der Pruefliste kommen zuerst dran -- dort sitzen
    die harten Faelle, an denen die Texterkennung schon aufgegeben hat.
    """
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT r.id AS release_id, r.produkttitel AS titel,
                      coalesce(
                        (SELECT f.pfad FROM film.foto f
                           JOIN film.vorgang v ON v.id = f.vorgang_id
                          WHERE v.release_id = r.id AND f.rolle = 'vorderseite'
                          ORDER BY f.nr LIMIT 1),
                        (SELECT f.pfad FROM film.foto f
                           JOIN film.vorgang v ON v.id = f.vorgang_id
                          WHERE v.release_id = r.id ORDER BY f.nr LIMIT 1)) AS vorderseite,
                      (SELECT array_agg(f.pfad ORDER BY f.nr) FROM film.foto f
                         JOIN film.vorgang v ON v.id = f.vorgang_id
                        WHERE v.release_id = r.id) AS alle_fotos,
                      coalesce(p.verdacht, 0) AS verdacht
                 FROM film.release r
                 LEFT JOIN film.sammlung s ON s.release_id = r.id
                 LEFT JOIN film.v_pruefen p ON p.release_id = r.id
                WHERE r.vision_versuch IS NULL
                  AND EXISTS (SELECT 1 FROM film.vorgang v WHERE v.release_id = r.id)
                ORDER BY (s.release_id IS NULL) DESC,
                         coalesce(p.verdacht, 0) DESC, r.produkttitel LIMIT 1""")
        z = cur.fetchone()
        if not z:
            return {"release": None}
        return {"release": str(z["release_id"]), "bisher": z["titel"],
                "foto": z["vorderseite"],
                "fotos": (z["alle_fotos"] or [])[:3],
                "verdacht": z["verdacht"]}


@app.post("/api/release/{rid}/vision")
def vision_antwort(rid: str, nutzlast: dict):
    """
    Antwort des Bild-Modells verwerten: Titel -> TMDB -> zuordnen.
    Schlaegt die Suche fehl, bleibt der Fall in der Pruefliste.
    """
    titel = (nutzlast.get("titel") or "").strip()
    jahr = nutzlast.get("jahr")
    try:
        jahr = int(jahr) if jahr and 1900 < int(jahr) < 2100 else None
    except (TypeError, ValueError):
        jahr = None
    with pool.connection() as con, con.cursor() as cur:
        # Zustand VOR dem Vermerk lesen: eine Huelle auf 'manuell', an der noch
        # nie eine Bildantwort hing, hat Marco selbst gesetzt. Die bleibt.
        cur.execute("SELECT quelle::text AS q, vision_antwort FROM film.release WHERE id=%s",
                    (rid,))
        vorher = cur.fetchone()
        cur.execute("UPDATE film.release SET vision_versuch=now(), vision_antwort=%s WHERE id=%s",
                    (titel[:200] or None, rid))
        if vorher and vorher["q"] == "manuell" and vorher["vision_antwort"] is None:
            return {"gesetzt": False, "grund": "von Hand gesetzt, bleibt"}
        if not titel or titel.lower() in ("unbekannt", "unknown", "?"):
            return {"gesetzt": False, "grund": "Modell konnte nichts erkennen"}

        # Sammelbox: das Modell hat die enthaltenen Filme aufgezaehlt. Das ist
        # der Weg, der bei "Daniel Craig Collection" oder "Werner 1-5" ueber-
        # haupt erst funktioniert -- auf der Huelle steht die Filmliste oft nicht.
        gemeldet = nutzlast.get("filme") or []
        if len(gemeldet) >= 2:
            erg = _box_setzen(cur, rid, titel, gemeldet)
            if erg:
                return erg

        # Eine Box darf NIE durch eine Einzelfilm-Antwort ersetzt werden.
        # Genau das ist passiert: aus der Fast-&-Furious-Box mit fuenf Filmen
        # wurde "Hobbs & Shaw", aus der Panem-Box "Catching Fire". Das Modell
        # sieht auf dem Cover einen Film gross abgebildet und nennt den. Eine
        # bestehende Aufteilung wiegt schwerer als ein einzelner Titel.
        cur.execute(
            """SELECT count(DISTINCT fa.film_id) AS n FROM film.disc d
                 JOIN film.fassung fa ON fa.disc_id = d.id
                WHERE d.release_id = %s""", (rid,))
        bisher = (cur.fetchone() or {}).get("n") or 0
        if bisher >= 2:
            return {"gesetzt": False,
                    "grund": f"Huelle hat schon {bisher} Filme — "
                             f"ein Einzeltitel ersetzt keine Box"}

        try:
            treffer = tmdb.suche([titel], jahr=jahr)
        except Exception as e:
            return {"gesetzt": False, "grund": f"TMDB: {type(e).__name__}"}
        if not treffer:
            return {"gesetzt": False, "grund": f"kein TMDB-Treffer für '{titel}'"}

        d = tmdb.details(treffer["treffer"]["_id"], treffer.get("art", "movie"))
        fid = _film_sichern(cur, d)
        cur.execute(
            """UPDATE film.fassung fa SET film_id=%s
                 FROM film.disc dd WHERE dd.id = fa.disc_id AND dd.release_id = %s""",
            (fid, rid))
        # anzahl_discs mitziehen. Bleibt der alte Wert stehen, gilt die Huelle
        # in v_suche weiter als Box ("in der Box … Disc 1") -- Hobbs & Shaw
        # stand mit 5 Discs drin, weil die Texterkennung dort faelschlich ein
        # Boxset gesehen hatte.
        cur.execute(
            """UPDATE film.release SET produkttitel=%s, quelle='manuell', treffer_punkte=%s,
                   anzahl_discs = greatest(1, (SELECT count(*) FROM film.disc dd
                                                WHERE dd.release_id = film.release.id))
                WHERE id=%s""",
            (d["titel"], treffer["punkte"], rid))
        cur.execute(
            """UPDATE film.sammlung SET sortierschluessel = film.sortierschluessel(%s)
                WHERE release_id=%s AND nutzer_id=%s""", (d["titel"], rid, NUTZER))
    return {"gesetzt": True, "titel": d["titel"], "punkte": treffer["punkte"],
            "modell_sagte": titel}


def _box_setzen(cur, rid: str, boxtitel: str, gemeldet: list) -> dict | None:
    """
    Die vom Bild-Modell genannten Filme einer Box zuordnen.

    Jeder Titel geht einzeln durch TMDB -- mit Jahr, wenn das Modell eines
    genannt hat. Erst wenn mindestens zwei sicher aufgeloest sind, wird die
    Huelle umgebaut. Sonst bliebe von einer Box am Ende ein einzelner Film
    uebrig, und das waere schlechter als vorher.
    """
    aufgeloest, gesehen = [], set()
    # Deckel grosszuegig: die Bud-Spencer-Mega-Box hat 20 Filme, bei 12 waren
    # acht davon stillschweigend unter den Tisch gefallen.
    for e in gemeldet[:40]:
        t = (e.get("titel") or "").strip() if isinstance(e, dict) else str(e).strip()
        j = e.get("jahr") if isinstance(e, dict) else None
        if len(t) < 2:
            continue
        # TMDB findet "Der Herr der Ringe - Die Rueckkehr des Koenigs" nicht,
        # "Die Rueckkehr des Koenigs" dagegen sofort. Deshalb den Untertitel
        # als zweiten Kandidaten mitgeben -- deutsche Titel haengen ihn fast
        # immer hinter einen Strich oder Doppelpunkt.
        # NUR der Untertitel als Rueckfall, nie der Teil davor: "Der Herr der
        # Ringe" allein trifft den ersten Film, "Star Wars: Episode V" wuerde
        # zu "Krieg der Sterne". Der vordere Teil ist der Reihenname.
        kandidaten = [t]
        teile = re.split(r"\s*[-–—:]\s+", t, maxsplit=1)
        if len(teile) > 1 and len(teile[1]) >= 5:
            kandidaten.append(teile[1])
        try:
            tr = tmdb.suche(kandidaten, jahr=j)
        except Exception:
            continue
        if not tr:
            continue
        d = tmdb.details(tr["treffer"]["_id"], tr.get("art", "movie"))
        if d.get("tmdb_id") in gesehen:
            continue
        gesehen.add(d.get("tmdb_id"))
        aufgeloest.append(d)

    if len(aufgeloest) < 2:
        return None

    # Steht schon dasselbe drin, nichts anfassen -- sonst verliert eine gute
    # Aufteilung bei jedem Durchlauf ihre Tonspuren.
    cur.execute(
        """SELECT array_agg(DISTINCT fi.tmdb_id) AS ids FROM film.disc d
             JOIN film.fassung fa ON fa.disc_id = d.id
             JOIN film.film fi ON fi.id = fa.film_id
            WHERE d.release_id = %s""", (rid,))
    bestand = set((cur.fetchone() or {}).get("ids") or [])
    if bestand == gesehen:
        return {"gesetzt": False, "grund": f"Box stimmt schon ({len(aufgeloest)} Filme)"}

    cur.execute("SELECT medium::text AS m FROM film.disc WHERE release_id=%s ORDER BY nr LIMIT 1",
                (rid,))
    medium = (cur.fetchone() or {}).get("m") or "bd"
    cur.execute("DELETE FROM film.disc WHERE release_id=%s", (rid,))
    for i, d in enumerate(sorted(aufgeloest, key=lambda x: x.get("jahr") or 9999), start=1):
        fid = _film_sichern(cur, d)
        cur.execute("INSERT INTO film.disc (release_id, nr, medium) VALUES (%s,%s,%s) RETURNING id",
                    (rid, i, medium))
        did = cur.fetchone()["id"]
        cur.execute(
            """INSERT INTO film.fassung (disc_id, film_id, bezeichnung, laufzeit_min, quelle)
               VALUES (%s,%s,'Kinofassung',%s,'cover')""",
            (did, fid, d.get("laufzeit") or None))

    cur.execute("UPDATE film.release SET anzahl_discs=%s, produkttitel=%s, quelle='manuell' WHERE id=%s",
                (len(aufgeloest), boxtitel, rid))
    cur.execute(
        """UPDATE film.sammlung SET sortierschluessel = film.sortierschluessel(%s)
            WHERE release_id=%s""", (boxtitel, rid))
    return {"gesetzt": True, "box": True, "titel": boxtitel,
            "filme": [d["titel"] for d in aufgeloest]}


@app.post("/api/vision_neu")
def vision_neu(auch_bestaetigte: bool = False, schon_gesehene: bool = False):
    """
    Alle Huellen erneut durchs Bild-Modell schicken.

    Marcos Befund nach dem Keller-Stapel: die Texterkennung ist zu schlecht,
    auch dort wo sie sicher wirkte. Also einmal alles ansehen lassen.
    Von Hand korrigierte Huellen bleiben aussen vor -- die erkennt man daran,
    dass sie auf 'manuell' stehen, ohne dass je eine Bildantwort kam.
    """
    with pool.connection() as con, con.cursor() as cur:
        # Standard: nur Huellen, die das Modell noch nie gesehen hat.
        # Ein zweiter Blick auf einen bereits gesetzten Eintrag kann ihn
        # verschlechtern -- die Dune-UHD wurde bei einem Wiederholungslauf
        # zur "Herr der Ringe Trilogie" umgedeutet. Einmal hinsehen reicht.
        bedingung = "vision_antwort IS NULL"
        if schon_gesehene:
            bedingung = "true"
        schutz = "" if auch_bestaetigte else \
            " AND NOT (quelle = 'manuell' AND vision_antwort IS NULL)"
        cur.execute(f"UPDATE film.release SET vision_versuch = NULL "
                    f"WHERE ({bedingung}){schutz}")
        offen = cur.rowcount
        cur.execute("""SELECT count(*) AS n FROM film.release r
                       WHERE r.vision_versuch IS NULL
                         AND EXISTS (SELECT 1 FROM film.vorgang v WHERE v.release_id=r.id)""")
        warten = cur.fetchone()["n"]
    return {"zurueckgesetzt": offen, "in_warteschlange": warten}


@app.get("/api/vision_widerspruch")
def vision_widerspruch():
    """
    Wo das Bild-Modell einer Handkorrektur widerspricht.

    Der Schutz fuer Handkorrekturen ist richtig, verdeckt aber Fehler: Power
    Rangers stand als "Der Film" drin, das Modell erkannte die Serie -- und
    wurde stillschweigend uebergangen. Deshalb landen solche Faelle hier,
    statt zu verschwinden.
    """
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT r.id AS release_id, r.produkttitel, r.vision_antwort,
                      (SELECT f.pfad FROM film.foto f
                         JOIN film.vorgang v ON v.id = f.vorgang_id
                        WHERE v.release_id = r.id ORDER BY f.nr LIMIT 1) AS foto
                 FROM film.release r
                 JOIN film.sammlung s ON s.release_id = r.id AND s.nutzer_id = %s
                WHERE r.quelle = 'manuell' AND r.vision_antwort IS NOT NULL
                  AND lower(film.sortierschluessel(r.vision_antwort))
                   <> lower(film.sortierschluessel(r.produkttitel))
                ORDER BY r.produkttitel""", (NUTZER,))
        zeilen = cur.fetchall()
    # Satzzeichen sind kein Widerspruch. "John Wick: Kapitel 3" gegen
    # "John Wick Kapitel 3" ist derselbe Film, ebenso Halbgeviertstrich gegen
    # Bindestrich. Und Kurzformen auch nicht: "Cosmic Sin" gegen
    # "Cosmic Sin - Invasion im All" meint dasselbe.
    def flach(t: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", (t or "").lower()
                      .replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
                      .replace("ß", "ss"))

    def echt(z):
        a, b = flach(z["vision_antwort"]), flach(z["produkttitel"])
        return bool(a) and bool(b) and a not in b and b not in a
    return [z for z in zeilen if echt(z)]


@app.get("/api/vision_stand")
def vision_stand():
    """Fortschritt des Bild-Durchlaufs."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT count(*) AS gesamt,
                      count(*) FILTER (WHERE r.vision_versuch IS NULL) AS offen,
                      count(*) FILTER (WHERE r.vision_antwort IS NOT NULL) AS beantwortet,
                      count(*) FILTER (WHERE s.release_id IS NULL) AS aus_pruefliste
                 FROM film.release r
                 LEFT JOIN film.sammlung s ON s.release_id = r.id
                WHERE EXISTS (SELECT 1 FROM film.vorgang v WHERE v.release_id = r.id)""")
        return cur.fetchone()


@app.get("/api/box_verdacht")
def box_verdacht():
    """
    Huellen, die vermutlich mehrere Filme enthalten, aber nur als einer
    erfasst sind.

    Greift auch dann, wenn der TMDB-Treffer keine Filmreihe hat -- genau
    daran scheiterte die Maze-Runner-Box: "Trilogie" und drei Laufzeiten
    standen auf der Huelle, der zugeordnete Film kannte aber keine Reihe.
    """
    import re as _re
    boxwoerter = _re.compile(
        r"trilogie|quadrologie|quadrilogie|tetralogie|collection|komplettbox|"
        r"gesamtedition|die grosse edition|die große edition|alle\s+\d+\s+film|"
        r"\d+\s*[-–]?\s*movie|doppelbox|double feature|box[- ]?set", _re.I)

    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT DISTINCT ON (r.id)
                      r.id AS release_id, r.produkttitel, r.anzahl_discs,
                      a.strukturiert, s.id AS sammlung_id,
                      (SELECT f.pfad FROM film.foto f WHERE f.vorgang_id = v.id
                        ORDER BY f.nr LIMIT 1) AS erstes_foto
                 FROM film.release r
                 JOIN film.vorgang v ON v.release_id = r.id
                 JOIN film.auswertung a ON a.vorgang_id = v.id
                 JOIN film.sammlung s ON s.release_id = r.id AND s.nutzer_id = %s
                WHERE r.anzahl_discs <= 1
                ORDER BY r.id, a.erstellt_am DESC""", (NUTZER,))
        aus = []
        for z in cur.fetchall():
            f = z["strukturiert"] or {}
            zeiten = f.get("laufzeiten") or []
            anzahl = f.get("filmanzahl")
            text = f.get("volltext") or ""
            gruende = []
            if (anzahl or 0) > 1:
                gruende.append(f"Hülle nennt {anzahl} Filme")
            if len(zeiten) >= 3:
                gruende.append(f"{len(zeiten)} verschiedene Laufzeiten")
            m = boxwoerter.search(text)
            if m:
                gruende.append(f"„{m.group(0)}“ auf der Hülle")
            if not gruende:
                continue
            aus.append({"release_id": str(z["release_id"]),
                        "sammlung_id": str(z["sammlung_id"]),
                        "titel": z["produkttitel"], "erstes_foto": z["erstes_foto"],
                        "gruende": gruende, "gewicht": len(gruende)})
    return sorted(aus, key=lambda x: -x["gewicht"])


@app.get("/api/dubletten")
def dubletten():
    """
    Derselbe Film in zwei verschiedenen Huellen.

    Kann echt sein (Blu-ray und UHD nebeneinander) oder ein Doppel-Scan --
    das entscheidet nur der Besitzer. Boxen bleiben aussen vor: dass ein Film
    zusaetzlich einzeln vorliegt, ist Sammlerrealitaet und kein Fehler.
    """
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """WITH einzeln AS (
                 SELECT fi.id AS film_id, fi.titel, fi.jahr, r.id AS release_id,
                        r.produkttitel, r.ean, d.medium, r.erfasst_am,
                        (SELECT f.pfad FROM film.foto f JOIN film.vorgang v ON v.id=f.vorgang_id
                          WHERE v.release_id = r.id ORDER BY f.nr LIMIT 1) AS foto
                   FROM film.sammlung s
                   JOIN film.release r ON r.id = s.release_id
                   JOIN film.disc d ON d.release_id = r.id
                   JOIN film.fassung fa ON fa.disc_id = d.id
                   JOIN film.film fi ON fi.id = fa.film_id
                  WHERE s.nutzer_id = %s AND r.anzahl_discs = 1
                    AND NOT EXISTS (SELECT 1 FROM film.dublette_ok o
                                     WHERE o.nutzer_id = s.nutzer_id AND o.film_id = fi.id))
               SELECT * FROM einzeln
                WHERE film_id IN (SELECT film_id FROM einzeln
                                   GROUP BY film_id HAVING count(DISTINCT release_id) > 1)
                ORDER BY titel, erfasst_am""", (NUTZER,))
        zeilen = cur.fetchall()
    gruppen: dict[str, dict] = {}
    for z in zeilen:
        g = gruppen.setdefault(str(z["film_id"]),
                               {"titel": z["titel"], "jahr": z["jahr"], "exemplare": []})
        g["exemplare"].append({"release_id": str(z["release_id"]), "medium": z["medium"],
                               "ean": z["ean"], "foto": z["foto"],
                               "produkttitel": z["produkttitel"]})
    for fid, g in gruppen.items():
        medien = {e["medium"] for e in g["exemplare"]}
        g["gleiches_medium"] = len(medien) == 1
        g["film_id"] = fid
    return sorted(gruppen.values(), key=lambda g: (not g["gleiches_medium"], g["titel"]))


@app.post("/api/dubletten/{film_id}/behalten")
def dublette_behalten(film_id: str, notiz: str = ""):
    """Beide Ausgaben sind gewollt -- nicht mehr nachfragen."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """INSERT INTO film.dublette_ok (nutzer_id, film_id, notiz)
               VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""",
            (NUTZER, film_id, notiz or None))
    return {"ok": True}


@app.delete("/api/release/{rid}")
def release_verwerfen(rid: str):
    """Doppelt erfasste Huelle samt Fotos entfernen."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT id FROM film.vorgang WHERE release_id=%s", (rid,))
        vorgaenge = [str(z["id"]) for z in cur.fetchall()]
        cur.execute("DELETE FROM film.sammlung WHERE release_id=%s AND nutzer_id=%s", (rid, NUTZER))
        cur.execute("DELETE FROM film.release WHERE id=%s", (rid,))
        for v in vorgaenge:
            cur.execute("DELETE FROM film.vorgang WHERE id=%s", (v,))
    return {"geloescht": rid, "vorgaenge": len(vorgaenge)}


def _franchise_anzeige(name: str) -> str:
    """
    Franchise-Namen kommen als TMDB-Schlagwort herein, also klein geschrieben:
    "marvel cinematic universe (mcu)". Im Plan soll das lesbar stehen.
    Klammer-Kuerzel bleiben gross, alles andere bekommt Grossbuchstaben vorn.
    """
    worte = []
    for w in (name or "").split():
        kern = w.strip("()")
        if w.startswith("(") and len(kern) <= 5:
            worte.append(w.replace(kern, kern.upper()))
        else:
            worte.append(w[:1].upper() + w[1:])
    return " ".join(worte)


def _phasen_setzen(cur, block: dict) -> None:
    """
    Jedem Eintrag eines Franchise-Blocks seine Phase geben.

    Zuordnung ueber das Erscheinungsjahr. Wo ein Jahr in zwei Phasen faellt --
    2025 ist bei Marvel halb Phase 5, halb Phase 6 -- schlaegt der Titel in
    phase_ausnahme das Jahr.
    """
    cur.execute(
        """SELECT p.id, p.nr, p.name, p.von, p.bis,
                  coalesce(array_agg(lower(a.titel)) FILTER (WHERE a.titel IS NOT NULL),
                           '{}') AS ausnahmen
             FROM film.phase p
             JOIN film.franchise f ON f.schlagwort_id = p.schlagwort_id
             LEFT JOIN film.phase_ausnahme a ON a.phase_id = p.id
            WHERE f.name = %s
            GROUP BY p.id, p.nr, p.name, p.von, p.bis
            ORDER BY p.nr""", (block["franchise"],))
    phasen = cur.fetchall()
    if not phasen:
        return
    for e in block["eintraege"]:
        titel = (e["titel"] or "").lower()
        treffer = next((p for p in phasen if titel in (p["ausnahmen"] or [])), None)
        if treffer is None and e["jahr"]:
            treffer = next((p for p in phasen if p["von"] <= e["jahr"] <= p["bis"]), None)
        if treffer:
            e["phase_nr"], e["phase"] = treffer["nr"], treffer["name"]


def _plan_bauen(cur, zone_code: str, gruppierung: str, luecken: bool,
                frei: int = 0, blockluft: int = 1, alle_faecher: bool = False) -> dict:
    """
    Sortierplan bauen.

    Grundgedanke: sortiert werden nicht einzelne Filme, sondern BLOECKE.
    Ein Einzelfilm ist ein Block aus einem Teil, eine Reihe ein Block aus
    mehreren. Bloecke stehen alphabetisch nach Namen, eine Reihe laeuft
    chronologisch. Das ist keine Einstellung, sondern die Regel.
    """
    cur.execute("SELECT id, name, standort, hat_raster FROM film.zone WHERE nutzer_id=%s AND code=%s",
                (NUTZER, zone_code))
    zone = cur.fetchone()
    if not zone:
        raise HTTPException(404, f"Zone {zone_code} unbekannt")

    cur.execute(
        """SELECT s.id AS sammlung_id, r.id AS release_id, r.produkttitel, r.anzahl_discs,
                  d.nr AS disc_nr, d.medium,
                  fi.id AS film_id, fi.titel, fi.jahr, fi.reihe_id, fi.reihe,
                  (SELECT fs.name FROM film.film_schlagwort fs
                     JOIN film.franchise fr ON fr.schlagwort_id = fs.schlagwort_id
                    WHERE fs.film_id = fi.id LIMIT 1) AS franchise
             FROM film.sammlung s
             JOIN film.release r ON r.id = s.release_id
             LEFT JOIN film.disc d ON d.release_id = r.id
             LEFT JOIN film.fassung fa ON fa.disc_id = d.id
             LEFT JOIN film.film fi ON fi.id = fa.film_id
            WHERE s.nutzer_id = %s AND s.zone_id = %s""", (NUTZER, zone["id"]))
    zeilen = cur.fetchall()

    # Zuerst auf HUELLEN buendeln. Eine Huelle belegt genau einen Platz im
    # Regal -- egal ob eine Disc drin liegt, drei Discs desselben Films
    # (UHD + Blu-ray + Bonus) oder eine Box mit fuenf Filmen. Ohne das zaehlt
    # der Plan Discs statt Faechern und verlangt zu viele Halter.
    huellen: dict[str, dict] = {}
    for z in zeilen:
        rid = str(z["release_id"])
        h = huellen.setdefault(rid, {"produkttitel": z["produkttitel"], "medium": None,
                                     "filme": {}, "reihen": {}, "franchises": set(),
                                     "beispiel": z})
        if z["medium"] == "uhd" or h["medium"] is None:
            h["medium"] = z["medium"] or h["medium"]
        if z["film_id"]:
            h["filme"].setdefault(str(z["film_id"]),
                                  {"titel": z["titel"], "jahr": z["jahr"]})
            if z["reihe_id"]:
                h["reihen"][z["reihe_id"]] = z["reihe"]   # int, fuer ANY(...)
            if z["franchise"]:
                h["franchises"].add(z["franchise"])

    bloecke: dict[str, dict] = {}
    for rid, h in huellen.items():
        filme = sorted(h["filme"].values(), key=lambda f: (f["jahr"] or 9999, f["titel"] or ""))
        ist_box = len(filme) > 1
        titel = (h["produkttitel"] if ist_box
                 else (filme[0]["titel"] if filme else h["produkttitel"]))
        jahr = filme[0]["jahr"] if filme else None

        # Blockzuordnung. Wichtig ist die Reihenfolge: steht "auch ganze
        # Franchises", gewinnt das FRANCHISE ueber die Reihe -- sonst haette
        # Guardians of the Galaxy seinen eigenen Block und stuende nicht bei
        # Marvel. Eine Box gehoert zur Reihe, wenn alle ihre Filme aus
        # derselben Reihe stammen; gemischte Boxen stehen fuer sich.
        reihe_id, reihe_name = None, None
        if gruppierung != "keine" and len(h["reihen"]) == 1:
            reihe_id, reihe_name = next(iter(h["reihen"].items()))
        franchise = None
        if gruppierung == "reihe_und_franchise" and len(h["franchises"]) == 1:
            franchise = next(iter(h["franchises"]))
            k, name = f"fr:{franchise}", _franchise_anzeige(franchise)
        elif reihe_id:
            k, name = f"reihe:{reihe_id}", reihe_name
        else:
            k, name = f"huelle:{rid}", titel

        b = bloecke.setdefault(k, {"name": name, "eintraege": [], "reihen": set(),
                                   "franchise": franchise})
        # Ein Franchise-Block sammelt mehrere Reihen ein -- fuer die Luecken
        # muessen sie alle bekannt bleiben.
        b["reihen"].update(h["reihen"].keys())
        b["eintraege"].append({
            "titel": titel, "jahr": jahr, "medium": h["medium"],
            "release_id": rid,
            "huelle": h["produkttitel"], "in_box": ist_box,
            "enthaelt": [f["titel"] for f in filme] if ist_box else [],
            "phase": None, "phase_nr": None, "disc_nr": None, "fehlt": False})

    # Fehlende Teile einer Reihe als Platzhalter, damit beim Nachkauf
    # nicht alles verschoben werden muss.
    # Opt-in je Reihe: einzelne Reihen bekommen diese Platzhalter auch dann,
    # wenn global luecken=False. Marco pflegt das per Hand ueber
    # film.reihe_luecke (z. B. Deadpool: Platz fuer den fehlenden Teil 1).
    # to_regclass gibt NULL statt Fehler, wenn die Tabelle fehlt -- so wird
    # die laufende Transaktion nicht vergiftet.
    cur.execute("SELECT to_regclass('film.reihe_luecke') AS t")
    if cur.fetchone()["t"]:
        cur.execute("SELECT reihe_id FROM film.reihe_luecke")
        luecke_reihen = {r["reihe_id"] for r in cur.fetchall()}
    else:
        luecke_reihen = set()
    if luecken or luecke_reihen:
        for b in bloecke.values():
            if not b["reihen"]:
                continue
            if not (luecken or (set(b["reihen"]) & luecke_reihen)):
                continue
            cur.execute(
                """SELECT titel, jahr FROM film.reihe_teil
                    WHERE reihe_id = ANY(%s) AND jahr IS NOT NULL AND jahr <= %s
                    ORDER BY jahr""",
                (list(b["reihen"]), datetime.now().year))
            habe = {(t or "").lower() for e in b["eintraege"]
                    for t in ([e["titel"]] + (e.get("enthaelt") or []))}
            for t in cur.fetchall():
                if (t["titel"] or "").lower() not in habe:
                    habe.add((t["titel"] or "").lower())
                    b["eintraege"].append({"titel": t["titel"], "jahr": t["jahr"],
                                           "medium": None, "huelle": None,
                                           "in_box": False, "enthaelt": [],
                                           "release_id": None,
                                           "phase": None, "phase_nr": None,
                                           "disc_nr": None, "fehlt": True})

    def schluessel(text: str) -> str:
        import re as _re
        t = _re.sub(r"^(der|die|das|ein|eine|the|a|an)\s+", "", (text or "").strip(), flags=_re.I)
        return t.upper().translate(str.maketrans("ÄÖÜäöüß", "AOUaous"))

    # Franchises laufen in Phasen, nicht nur nach Jahr. Marvel zaehlt so, und
    # im Regal will man sehen wo Phase 3 aufhoert. Chronologisch stimmt die
    # Reihenfolge meist ohnehin -- die Phase liefert die Beschriftung und
    # entscheidet dort, wo ein Jahr in zwei Phasen faellt (2025).
    for b in bloecke.values():
        if b.get("franchise"):
            _phasen_setzen(cur, b)

    # Feste Regel, keine Wahl mehr: eine Reihe laeuft chronologisch, sonst
    # stuende "Die Rueckkehr des Koenigs" vor den "Gefaehrten". Zwischen den
    # Bloecken zaehlt der Name -- also stehen Einzelfilme alphabetisch.
    for b in bloecke.values():
        b["eintraege"].sort(key=lambda e: (e.get("phase_nr") or 0,
                                           e["jahr"] or 9999, e["titel"] or ""))
        b["sortkey"] = schluessel(b["name"])
        b["ist_reihe"] = len(b["eintraege"]) > 1

    geordnet = sorted(bloecke.values(), key=lambda b: b["sortkey"])

    cur.execute(
        """SELECT nr, bauart, kapazitaet, turm, ebene, etikett FROM film.halter
            WHERE zone_id=%s ORDER BY coalesce(turm,0), coalesce(ebene,0), nr""", (zone["id"],))
    halter = cur.fetchall()

    # Erst die Reihenfolge, dann die Plaetze -- getrennt, weil pro Halter
    # bewusst Luft bleiben soll ("2 frei"). Sonst muesste beim naechsten
    # Zugang die ganze Zone durchgeschoben werden.
    posten = []
    for b in geordnet:
        for e in b["eintraege"]:
            posten.append({"block": b["name"], "ist_reihe": b["ist_reihe"], **e})
        # Nach jeder Reihe ein Platz Luft: der naechste Teil kommt bestimmt,
        # und dann soll nicht das halbe Regal weiterruecken. Einzelfilme
        # bekommen keine Luft -- sonst waere das halbe Regal Luecke.
        for _ in range(blockluft if b["ist_reihe"] else 0):
            posten.append({"block": b["name"], "ist_reihe": True, "titel": None,
                           "jahr": None, "medium": None, "huelle": None,
                           "release_id": None,
                           "in_box": False, "enthaelt": [], "phase": None,
                           "phase_nr": None, "disc_nr": None, "fehlt": False,
                           "luft": True})

    # Bauart der Zone. Zonen ohne erfasste Halter bekommen die Vorgabe des
    # jeweiligen Bauteils: Wohnzimmer-Module fassen 8 Filme und brauchen
    # 20,4 h Druckzeit, Keller-Halter 10 Faecher bei 3,5 h.
    if halter:
        je_modul = max(h["kapazitaet"] for h in halter)
        bauart = halter[0]["bauart"]
    elif zone["standort"] == "Keller":
        je_modul, bauart = 10, "parametric-10"
    else:
        je_modul, bauart = 8, "stackable-8"
    druck_je_modul = 3.5 if str(bauart).startswith("parametric") else 20.4
    nutzbar_je_modul = max(1, je_modul - max(0, frei))

    # Der Plan hoert nicht am letzten gedruckten Halter auf. Alles bekommt
    # einen Platz, notfalls in einem Halter der noch nicht existiert -- Marco
    # druckt nach und nach nach. "ohne Platz" hilft ihm nicht weiter.
    def gedachter_halter(j: int) -> dict:
        """j-ter Halter nach dem letzten vorhandenen, im gleichen Schema."""
        if mit_turm:
            lauf = letzte_ebene + j
            return {"nr": letzte_nr + j + 1, "kapazitaet": je_modul, "bauart": bauart,
                    "turm": letzter_turm + lauf // ebenen_pro_turm,
                    "ebene": lauf % ebenen_pro_turm + 1, "neu": True}
        return {"nr": letzte_nr + j + 1, "kapazitaet": je_modul, "bauart": bauart,
                "turm": None, "ebene": letzte_nr + j + 1, "neu": True}

    mit_turm = bool(halter and halter[0]["turm"])
    letzte_nr = max((h["nr"] for h in halter), default=0)
    if mit_turm:
        ebenen_pro_turm = max(h["ebene"] for h in halter)
        letzter_turm = max(h["turm"] for h in halter)
        letzte_ebene = max(h["ebene"] for h in halter if h["turm"] == letzter_turm)

    plan, i, pos, gedacht = [], 0, 0, 0
    reihenfolge = [dict(h, neu=False) for h in halter]
    while True:
        for h in reihenfolge:
            nutzbar = max(1, h["kapazitaet"] - max(0, frei))
            for fach in range(1, h["kapazitaet"] + 1):
                ort = (f"Turm {h['turm']} · Ebene {h['ebene']} · Platz {fach}"
                       if h["turm"] else f"Halter {h['nr']} · Fach {fach}")
                if fach > nutzbar:
                    plan.append({"pos": None, "ort": ort, "neu": h["neu"], "block": None,
                                 "ist_reihe": False, "titel": None, "jahr": None,
                                 "medium": None, "huelle": None, "in_box": False,
                                 "enthaelt": [], "phase": None, "phase_nr": None,
                                 "release_id": None,
                                 "disc_nr": None, "fehlt": False, "reserve": True})
                    continue
                if i >= len(posten):
                    # Filme alle -- leere Faecher eines DEFINIERTEN Halters nur
                    # zeigen, wenn gewuenscht (Regal-Home: physische Struktur).
                    if alle_faecher and not h["neu"]:
                        plan.append({"pos": None, "ort": ort, "neu": h["neu"], "block": None,
                                     "ist_reihe": False, "titel": None, "jahr": None,
                                     "medium": None, "huelle": None, "in_box": False,
                                     "enthaelt": [], "phase": None, "phase_nr": None,
                                     "release_id": None,
                                     "disc_nr": None, "fehlt": False, "reserve": True})
                    continue
                pos += 1
                plan.append({"pos": pos, "ort": ort, "neu": h["neu"],
                             "reserve": False, **posten[i]})
                i += 1
        if i >= len(posten):
            break
        # noch was uebrig -- naechsten Halter dazudenken und weiterlegen
        reihenfolge = [gedachter_halter(gedacht)]
        gedacht += 1

    module_vorhanden = len(halter)
    module_noetig = module_vorhanden + gedacht
    module_fehlen = gedacht
    # Marco baut die Halter zu Tuermen -- im Wohnzimmer drei Ebenen je Turm.
    # In Tuermen zu rechnen ist naeher an der Realitaet als in Einzelhaltern.
    # Drei Ebenen je Turm -- so baut Marco sie im Wohnzimmer und jetzt auch
    # im Keller. Zonen ohne erfasste Halter erben dieselbe Bauweise.
    ebenen_je_turm = ebenen_pro_turm if mit_turm else 3
    tuerme_noetig = (-(-module_noetig // ebenen_je_turm)) if ebenen_je_turm else 0
    tuerme_vorhanden = (len({(h["turm"], ) for h in halter if h["turm"]})
                        if mit_turm else 0)
    noetig = sum(1 for e in plan if not e.get("reserve"))   # Huellen + Leerplaetze

    return {"zone": zone_code, "zone_name": zone["name"], "standort": zone["standort"],
            "raster": bool(zone["hat_raster"]),
            "bauart": bauart, "je_modul": je_modul, "nutzbar_je_modul": nutzbar_je_modul,
            "module_vorhanden": module_vorhanden, "module_noetig": module_noetig,
            "ebenen_je_turm": ebenen_je_turm,
            "tuerme_noetig": tuerme_noetig, "tuerme_vorhanden": tuerme_vorhanden,
            "module_fehlen": module_fehlen,
            "druckzeit_h": round(module_fehlen * druck_je_modul, 1),
            "gruppierung": gruppierung, "luecken": luecken,
            "frei_pro_halter": frei, "blockluft": blockluft,
            "luft_plaetze": sum(1 for e in plan if e.get("luft")),
            "plaetze_gesamt": module_noetig * je_modul,
            "plaetze_vorhanden": module_vorhanden * je_modul,
            "plaetze_nutzbar": module_noetig * nutzbar_je_modul,
            "eintraege": plan,
            "huellen": sum(1 for e in plan
                           if not e.get("reserve") and not e["fehlt"] and not e.get("luft")),
            "filme": sum(max(1, len(e.get("enthaelt") or []))
                         for e in plan if not e.get("reserve") and not e["fehlt"]
                         and not e.get("luft")),
            "boxen": sum(1 for e in plan if e.get("in_box")),
            "freigelassen": sum(1 for e in plan if not e.get("reserve") and e["fehlt"]),
            "reserve": sum(1 for e in plan if e.get("reserve"))}


def _einraeum_info(cur, release_id: str) -> dict | None:
    """
    Sagt, wo ein Film einzuraeumen ist -- ueber denselben Plan wie das
    Regal-Home (_plan_bauen), nicht ueber v_standort. Zwei Angaben:
      * die SOLL-Position laut Plan (dort gehoert der Film hin),
      * die naechste freie Ablage (Luft/Reserve) drumherum, damit Marco mit
        moeglichst wenig Aufwand einraeumen kann statt das halbe Regal zu
        verschieben ("Luecken nutzen").
    Gibt None zurueck, wenn keine Zone bestimmbar ist.
    """
    # Zuerst die TATSAECHLICHE Zone aus der Sammlung -- Marco raeumt Steelbooks
    # spontan woanders ein (S1 wurde z. B. nach W1 gemergt), da liegt der Film
    # dann nicht mehr dort, wo die Verpackung ihn hinschickt. Nur wenn der Film
    # noch gar nicht platziert ist, entscheidet die Verpackung (zone_fuer_release).
    cur.execute(
        """SELECT z.code FROM film.sammlung s JOIN film.zone z ON z.id = s.zone_id
            WHERE s.release_id = %s AND s.nutzer_id = %s AND s.zone_id IS NOT NULL
            LIMIT 1""", (release_id, NUTZER))
    row = cur.fetchone()
    zone_code = row["code"] if row else None
    if not zone_code:
        cur.execute("SELECT film.zone_fuer_release(%s) AS z", (release_id,))
        row = cur.fetchone()
        zone_code = row["z"] if row else None
    if not zone_code:
        return None
    plan = _plan_bauen(cur, zone_code, "reihe_und_franchise", False, 0, 0)
    e = plan["eintraege"]
    idx = next((i for i, x in enumerate(e)
                if str(x.get("release_id")) == str(release_id)), None)
    if idx is None:
        # Film noch nicht in der Sammlung dieser Zone -- kein Platz berechenbar.
        return {"zone": zone_code, "zone_name": plan["zone_name"], "gefunden": False}

    def echter_film(x: dict) -> bool:
        return bool(x.get("titel")) and not x.get("fehlt") \
            and not x.get("luft") and not x.get("reserve")

    def nachbar(step: int):
        j = idx + step
        while 0 <= j < len(e):
            if echter_film(e[j]):
                return e[j]["titel"]
            j += step
        return None

    ziel = e[idx]
    # naechste freie Ablage: Blockluft oder Reserve, aber KEIN fuer einen
    # fehlenden Reihenteil reservierter Platz (der gehoert einem anderen Film).
    luecke, best = None, None
    for j, x in enumerate(e):
        if (x.get("luft") or x.get("reserve")) and not x.get("fehlt"):
            d = abs(j - idx)
            if best is None or d < best:
                best, luecke = d, x
    # Landet der Film selbst auf einer vorher freien Reihen-Luft? Dann kostet
    # das Einraeumen nichts. Sonst zeigt die Entfernung, wie weit die
    # Verschiebe-Welle laeuft.
    return {
        "zone": zone_code, "zone_name": plan["zone_name"], "gefunden": True,
        "ort": ziel["ort"], "block": ziel.get("block"),
        "ist_reihe": bool(ziel.get("ist_reihe")),
        "vor": nachbar(-1), "nach": nachbar(1),
        "luecke_ort": (luecke["ort"] if luecke else None),
        "luecke_entfernung": best,
    }


@app.get("/api/einraeum/{release_id}")
def einraeum(release_id: str):
    """Wo raeume ich diesen Film ein? Fuer die Karte im Erfassen-Tab."""
    with pool.connection() as con, con.cursor() as cur:
        info = _einraeum_info(cur, release_id)
    if info is None:
        raise HTTPException(404, "Keine Zone fuer dieses Release bestimmbar")
    return info


# --------------------------------------------------------------------------
# Regal-Foto-Scan: ein Brett fotografieren -> echte (Ist-)Belegung.
# Gleiche Bauart wie die Cover-Vision: Foto ablegen, das Bild-Modell auf dem
# Mac mini pollt und liefert die Rueckentitel von oben nach unten zurueck.
# --------------------------------------------------------------------------

MATCH_SCHWELLE = 0.6


def _match_kandidaten(cur, zone_id, titel: str):
    """Erkannten Rueckentitel gegen die Sammlung DIESER Zone ranken.
    Rueckgabe: [(release_id, score 0..1, feinwert)] absteigend, UNGEFILTERT --
    die Schwelle setzt der Aufrufer (der Beinahe-Treffer ist als Diagnose
    wertvoll). Der feinwert ist der Wert NUR auf dem Rohtitel und dient als
    Stichentscheid, wenn zwei Releases denselben score erreichen.

    Verglichen wird gegen ZWEI Schluessel je Kandidat:
      * film.sortierschluessel -- wirft fuehrende Artikel weg. Fuers Einsortieren
        ins Regal richtig, als Matching-Schluessel aber eine Falle: "The Suicide
        Squad" und "Suicide Squad" werden dort beide zu "SUICIDE SQUAD".
      * der rohe Titel (nur Grossschreibung + Akzente weg) -- genau der haelt
        solche Paare auseinander.
    Gewertet wird der hoehere der beiden Werte."""
    import difflib
    import unicodedata

    def _roh(s):
        s = unicodedata.normalize("NFKD", (s or "").strip().upper())
        return "".join(c for c in s if not unicodedata.combining(c))

    titel = (titel or "").strip()
    if not titel:
        return []
    cur.execute("SELECT film.sortierschluessel(%s) AS s", (titel,))
    row = cur.fetchone()
    ziel = ((row["s"] if row else "") or "").strip()
    ziel_roh = _roh(titel)
    if not ziel and not ziel_roh:
        return []
    # Auf dem Ruecken steht bei einer Box der BOXTITEL, nicht der erste
    # enthaltene Film. Darum werden beide Namen als Kandidat gefuehrt --
    # sonst muss sich "Transformers Trilogie" gegen "Transformers" messen.
    cur.execute(
        """SELECT r.id AS rid,
                  film.sortierschluessel(t.titel) AS norm, t.titel AS roh,
                  film.sortierschluessel(r.produkttitel) AS norm_p,
                  r.produkttitel AS roh_p
             FROM film.sammlung s
             JOIN film.release r ON r.id = s.release_id
             JOIN LATERAL (SELECT coalesce(
                      (SELECT fi.titel FROM film.disc d
                         JOIN film.fassung fa ON fa.disc_id=d.id
                         JOIN film.film fi ON fi.id=fa.film_id
                        WHERE d.release_id=r.id LIMIT 1), r.produkttitel) AS titel) t ON true
            WHERE s.nutzer_id=%s AND s.zone_id=%s""", (NUTZER, zone_id))

    def _wert(a, b):
        if not a or not b:
            return 0.0
        sc = difflib.SequenceMatcher(None, a, b).ratio()
        if a == b:
            return 1.0
        if b.startswith(a) or a.startswith(b):
            return max(sc, 0.9)
        if a in b or b in a:
            return max(sc, 0.8)
        return sc

    beste = {}
    for c in cur.fetchall():
        # Der Sortierschluessel allein kann zwei verschiedene Filme auf denselben
        # Wert heben ("The Suicide Squad" / "Suicide Squad" -> beide 1.0). Darum
        # wird der Rohtitel-Wert mitgefuehrt und entscheidet den Gleichstand.
        fein = max(_wert(ziel_roh, _roh(c["roh"])),
                   _wert(ziel_roh, _roh(c["roh_p"])))
        sc = max(_wert(ziel, (c["norm"] or "").strip()),
                 _wert(ziel, (c["norm_p"] or "").strip()), fein)
        rid = str(c["rid"])
        if (sc, fein) > beste.get(rid, (0.0, 0.0)):
            beste[rid] = (sc, fein)
    return sorted(((rid, round(sc, 3), round(fein, 3))
                   for rid, (sc, fein) in beste.items()),
                  key=lambda x: (-x[1], -x[2]))


def _match_release(cur, zone_id, titel: str):
    """Bester Einzeltreffer. Rueckgabe (release_id | None, score | None) --
    ohne Treffer kommt der Beinahe-Wert zurueck, damit man im Nachhinein
    sieht, wie knapp es war."""
    kand = _match_kandidaten(cur, zone_id, titel)
    if kand and kand[0][1] >= MATCH_SCHWELLE:
        return kand[0][0], kand[0][1]
    return None, (kand[0][1] if kand else None)


def _halter_filter(ort: str, turm, ebene) -> bool:
    """Gehoert ein Plan-Ort zu diesem Halter (Turm/Ebene)?"""
    if turm is not None and f"Turm {turm} " not in (ort or ""):
        return False
    if ebene is not None and f"Ebene {ebene} " not in (ort or ""):
        return False
    return True


@app.post("/api/regalscan")
async def regalscan_anlegen(zone: str = Form(...), turm: int | None = Form(None),
                            ebene: int | None = Form(None),
                            datei: UploadFile = File(...)):
    """Foto eines Regalbretts einreichen. Landet in der Warteschlange fuers
    Bild-Modell, das die Rueckentitel liest."""
    daten = await datei.read()
    meta = _speichern(daten)
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT id FROM film.zone WHERE nutzer_id=%s AND code=%s", (NUTZER, zone))
        z = cur.fetchone()
        if not z:
            raise HTTPException(404, f"Zone {zone} unbekannt")
        cur.execute(
            """INSERT INTO film.regal_scan (nutzer_id, zone_id, turm, ebene, foto_pfad)
               VALUES (%s,%s,%s,%s,%s) RETURNING id""",
            (NUTZER, z["id"], turm, ebene, meta["pfad"]))
        sid = cur.fetchone()["id"]
    return {"id": str(sid), "foto": meta["pfad"], "scharf": meta["scharf"]}


@app.get("/api/regalscan_arbeit")
def regalscan_arbeit():
    """Fuer den Mac-Worker -- nur, wenn diese Aufgabe auf 'mac-cli' steht."""
    if not _mac_worker_zustaendig("regal"):
        return {"scan": None}
    return _regalscan_arbeit()


def _regalscan_arbeit():
    """Naechster offener Regal-Scan fuers Bild-Modell -- mit den laut Plan
    erwarteten Titeln als Hilfestellung fuer die Erkennung."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT rs.id, rs.foto_pfad, rs.turm, rs.ebene,
                      z.code AS zone, z.name AS zone_name, z.standort
                 FROM film.regal_scan rs JOIN film.zone z ON z.id = rs.zone_id
                WHERE rs.status='offen' ORDER BY rs.erstellt_am LIMIT 1""")
        s = cur.fetchone()
        if not s:
            return {"scan": None}
        # Feste Fach-Zahl des Halters -- die KI soll NICHT frei zaehlen.
        cur.execute(
            """SELECT h.kapazitaet FROM film.halter h JOIN film.zone z ON z.id=h.zone_id
                WHERE z.code=%s AND h.turm IS NOT DISTINCT FROM %s
                  AND h.ebene IS NOT DISTINCT FROM %s LIMIT 1""",
            (s["zone"], s["turm"], s["ebene"]))
        kap = cur.fetchone()
        faecher = (kap["kapazitaet"] if kap else None) or (10 if s["standort"] == "Keller" else 8)
        erwartet = []
        try:
            plan = _plan_bauen(cur, s["zone"], "reihe_und_franchise", False, 0, 0)
            for e in plan["eintraege"]:
                if (e.get("titel") and not e.get("fehlt")
                        and not e.get("reserve") and not e.get("luft")
                        and _halter_filter(e.get("ort"), s["turm"], s["ebene"])):
                    erwartet.append(e["titel"])
        except Exception:
            pass
        return {"scan": str(s["id"]), "foto": s["foto_pfad"],
                "zone": s["zone"], "zone_name": s["zone_name"],
                "turm": s["turm"], "ebene": s["ebene"],
                "faecher": faecher, "erwartet": erwartet}


@app.post("/api/regalscan/{sid}/antwort")
def regalscan_antwort(sid: str, nutzlast: dict):
    """Antwort des Bild-Modells: eine Liste {fach, titel} von oben nach unten.
    Jeder Titel wird gegen die Sammlung dieser Zone gematcht."""
    plaetze = nutzlast.get("plaetze") or []
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT zone_id FROM film.regal_scan WHERE id=%s", (sid,))
        s = cur.fetchone()
        if not s:
            raise HTTPException(404, "Scan unbekannt")
        cur.execute("DELETE FROM film.regal_scan_platz WHERE scan_id=%s", (sid,))

        # 1) Je Fach die Kandidaten ranken, noch nichts festlegen.
        zeilen = []
        for p in plaetze:
            fach = p.get("fach")
            titel = (p.get("titel") or "").strip()
            if fach is None:
                continue
            kand = ([] if not titel or titel.upper() in ("LEER", "FREI", "-", "—")
                    else _match_kandidaten(cur, s["zone_id"], titel))
            zeilen.append({"fach": fach, "titel": titel, "kand": kand})

        # 2) Zuordnen GIERIG nach Sicherheit, nicht nach Fachnummer -- und ein
        #    Release darf im selben Halter nur EINMAL landen. Ohne das schnappt
        #    ein unsicherer Rueckentitel den Treffer eines sicheren weg: "Top Gun"
        #    ist Praefix von "Top Gun: Maverick" UND von "Top Gun - Sie fuerchten
        #    weder Tod noch Teufel", beide 0.9, und es gewann schlicht die Zeile,
        #    die Postgres zuerst lieferte. So bekommt erst der eindeutige Treffer
        #    sein Fach, der mehrdeutige nimmt danach, was uebrig ist.
        angebote = sorted(
            ((z["fach"], rid, sc, fein) for z in zeilen for rid, sc, fein in z["kand"]
             if sc >= MATCH_SCHWELLE),
            key=lambda x: (-x[2], -x[3], x[0]))
        fest, vergeben = {}, set()
        for fach, rid, sc, _fein in angebote:
            if fach in fest or rid in vergeben:
                continue
            fest[fach] = (rid, sc)
            vergeben.add(rid)

        zugeordnet = 0
        for z in zeilen:
            rid, score = fest.get(z["fach"], (None, None))
            if rid:
                zugeordnet += 1
            elif z["kand"]:
                score = z["kand"][0][1]   # Beinahe-Treffer als Diagnose behalten
            cur.execute(
                """INSERT INTO film.regal_scan_platz
                       (scan_id, fach, titel_erkannt, release_id, score)
                   VALUES (%s,%s,%s,%s,%s)""",
                (sid, z["fach"], z["titel"] or None, rid, score))
        cur.execute(
            "UPDATE film.regal_scan SET status='erkannt', erkannt_am=now(), antwort_roh=%s WHERE id=%s",
            (Json(nutzlast), sid))
    return {"ok": True, "plaetze": len(plaetze), "zugeordnet": zugeordnet}


@app.get("/api/regalscan/{sid}")
def regalscan_zeigen(sid: str):
    """Ergebnis eines Scans: Ist (aus dem Foto) neben Soll (aus dem Plan)."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT rs.id, rs.turm, rs.ebene, rs.status, rs.foto_pfad,
                      z.code AS zone, z.name AS zone_name
                 FROM film.regal_scan rs JOIN film.zone z ON z.id = rs.zone_id
                WHERE rs.id=%s""", (sid,))
        s = cur.fetchone()
        if not s:
            raise HTTPException(404, "Scan unbekannt")
        cur.execute(
            """SELECT p.fach, p.titel_erkannt, p.score, p.release_id::text AS release_id,
                      coalesce(
                        (SELECT fi.titel FROM film.disc d
                           JOIN film.fassung fa ON fa.disc_id=d.id
                           JOIN film.film fi ON fi.id=fa.film_id
                          WHERE d.release_id=p.release_id LIMIT 1),
                        (SELECT produkttitel FROM film.release WHERE id=p.release_id)) AS match_titel
                 FROM film.regal_scan_platz p
                WHERE p.scan_id=%s ORDER BY p.fach""", (sid,))
        ist = cur.fetchall()
        soll = []
        try:
            plan = _plan_bauen(cur, s["zone"], "reihe_und_franchise", False, 0, 0)
            for e in plan["eintraege"]:
                if not _halter_filter(e.get("ort"), s["turm"], s["ebene"]):
                    continue
                m = re.search(r"Platz (\d+)", e.get("ort") or "")
                soll.append({"fach": int(m.group(1)) if m else None,
                             "titel": e.get("titel"),
                             "leer": bool(e.get("reserve") or e.get("luft")
                                          or e.get("fehlt") or not e.get("titel"))})
        except Exception:
            pass
    return {"id": str(s["id"]), "zone": s["zone"], "zone_name": s["zone_name"],
            "turm": s["turm"], "ebene": s["ebene"], "status": s["status"],
            "foto": s["foto_pfad"], "ist": ist, "soll": soll}


@app.get("/api/regal_suche")
def regal_suche(q: str):
    """Filme aus der eigenen Sammlung suchen -- fuer den Bearbeitungsmodus."""
    q = (q or "").strip()
    if len(q) < 2:
        return {"treffer": []}
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT r.id::text AS release_id, t.titel, z.code AS zone
                 FROM film.sammlung s
                 JOIN film.release r ON r.id = s.release_id
                 LEFT JOIN film.zone z ON z.id = s.zone_id
                 JOIN LATERAL (SELECT coalesce(
                         (SELECT fi.titel FROM film.disc d
                            JOIN film.fassung fa ON fa.disc_id=d.id
                            JOIN film.film fi ON fi.id=fa.film_id
                           WHERE d.release_id=r.id LIMIT 1), r.produkttitel) AS titel) t ON true
                WHERE s.nutzer_id = %s AND t.titel ILIKE %s
                ORDER BY t.titel LIMIT 20""", (NUTZER, f"%{q}%"))
        return {"treffer": cur.fetchall()}


def _undo_push(cur, zone_id, turm, ebene):
    """Sicherheitsnetz: vor jeder Aenderung den aktuellen Override-Stand des
    Halters als Snapshot ablegen. Nur die letzten 30 je Nutzer behalten."""
    cur.execute(
        """SELECT fach, release_id::text AS release_id, label, leer, bild, einschub
             FROM film.regal_override
            WHERE nutzer_id=%s AND zone_id=%s
              AND turm IS NOT DISTINCT FROM %s AND ebene IS NOT DISTINCT FROM %s
            ORDER BY fach""", (NUTZER, zone_id, turm, ebene))
    snap = cur.fetchall()
    cur.execute(
        """INSERT INTO film.regal_undo (nutzer_id, zone_id, turm, ebene, snapshot)
           VALUES (%s,%s,%s,%s,%s)""", (NUTZER, zone_id, turm, ebene, Json(snap)))
    cur.execute(
        """DELETE FROM film.regal_undo WHERE nutzer_id=%s AND id NOT IN (
             SELECT id FROM film.regal_undo WHERE nutzer_id=%s ORDER BY id DESC LIMIT 30)""",
        (NUTZER, NUTZER))


@app.post("/api/regal_undo")
def regal_undo():
    """Letzte Regal-Aenderung (Verschieben/Einsetzen/Luecke/Leeren) rueckgaengig
    machen: den letzten Snapshot des betroffenen Halters wiederherstellen."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT id, zone_id, turm, ebene, snapshot FROM film.regal_undo
                WHERE nutzer_id=%s ORDER BY id DESC LIMIT 1""", (NUTZER,))
        u = cur.fetchone()
        if not u:
            return {"ok": False, "grund": "nichts rueckgaengig zu machen", "rest": 0}
        cur.execute(
            """DELETE FROM film.regal_override
                WHERE nutzer_id=%s AND zone_id=%s
                  AND turm IS NOT DISTINCT FROM %s AND ebene IS NOT DISTINCT FROM %s""",
            (NUTZER, u["zone_id"], u["turm"], u["ebene"]))
        for s in (u["snapshot"] or []):
            cur.execute(
                """INSERT INTO film.regal_override
                       (nutzer_id, zone_id, turm, ebene, fach, release_id, label, leer, bild, einschub)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (NUTZER, u["zone_id"], u["turm"], u["ebene"], s.get("fach"),
                 s.get("release_id"), s.get("label"), bool(s.get("leer")),
                 s.get("bild"), bool(s.get("einschub"))))
        cur.execute("DELETE FROM film.regal_undo WHERE id=%s", (u["id"],))
        cur.execute("SELECT count(*) AS n FROM film.regal_undo WHERE nutzer_id=%s", (NUTZER,))
        rest = cur.fetchone()["n"]
    return {"ok": True, "rest": rest}


@app.post("/api/regal_slot")
def regal_slot(nutzlast: dict):
    """Bearbeitungsmodus: einen Platz von Hand setzen. Override gewinnt ueber
    Plan UND Scan (fuer kleine Aenderungen ohne neues Foto).
    aktion: 'film' (release_id) | 'reservierung' (label) | 'leer' |
            'zuruecksetzen' (Override loeschen -> zurueck zu Scan/Plan)."""
    zone = nutzlast.get("zone")
    fach = nutzlast.get("fach")
    turm = nutzlast.get("turm")
    ebene = nutzlast.get("ebene")
    aktion = nutzlast.get("aktion")
    if not zone or fach is None:
        raise HTTPException(400, "zone und fach noetig")
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT id FROM film.zone WHERE nutzer_id=%s AND code=%s", (NUTZER, zone))
        z = cur.fetchone()
        if not z:
            raise HTTPException(404, f"Zone {zone} unbekannt")
        _undo_push(cur, z["id"], turm, ebene)
        if aktion == "zuruecksetzen":
            cur.execute(
                """DELETE FROM film.regal_override
                    WHERE nutzer_id=%s AND zone_id=%s
                      AND turm IS NOT DISTINCT FROM %s
                      AND ebene IS NOT DISTINCT FROM %s AND fach=%s""",
                (NUTZER, z["id"], turm, ebene, fach))
            return {"ok": True, "aktion": "zuruecksetzen"}
        rid = nutzlast.get("release_id") if aktion == "film" else None
        label = ((nutzlast.get("label") or "").strip()
                 if aktion in ("reservierung", "eintrag") else None)
        bild = (nutzlast.get("bild") or "").strip() or None if aktion == "eintrag" else None
        leer = (aktion == "leer")
        if aktion == "film" and not rid:
            raise HTTPException(400, "release_id noetig")
        if aktion in ("reservierung", "eintrag") and not label:
            raise HTTPException(400, "label noetig")
        einschub = (aktion == "reservierung")
        cur.execute(
            """INSERT INTO film.regal_override
                   (nutzer_id, zone_id, turm, ebene, fach, release_id, label, leer, bild, einschub)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (nutzer_id, zone_id, turm, ebene, fach)
               DO UPDATE SET release_id=EXCLUDED.release_id, label=EXCLUDED.label,
                             leer=EXCLUDED.leer, bild=EXCLUDED.bild,
                             einschub=EXCLUDED.einschub, erstellt_am=now()""",
            (NUTZER, z["id"], turm, ebene, fach, rid, label, leer, bild, einschub))
    return {"ok": True, "aktion": aktion}


@app.post("/api/regal_halter")
def regal_halter(nutzlast: dict):
    """Verschiebe-Modus: die komplette Belegung eines Halters neu setzen (als
    absolute Overrides). Das Frontend hat schon umsortiert/eingeschoben und
    schickt die finale Reihenfolge. faecher=[{fach, art, release_id?, label?, bild?}],
    art = film|eintrag|reservierung|leer."""
    zone = nutzlast.get("zone")
    turm = nutzlast.get("turm")
    ebene = nutzlast.get("ebene")
    faecher = nutzlast.get("faecher") or []
    if not zone or turm is None or ebene is None:
        raise HTTPException(400, "zone/turm/ebene noetig")
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT id FROM film.zone WHERE nutzer_id=%s AND code=%s", (NUTZER, zone))
        z = cur.fetchone()
        if not z:
            raise HTTPException(404, f"Zone {zone} unbekannt")
        _undo_push(cur, z["id"], turm, ebene)
        # Halter komplett neu belegen -> alte Overrides dieses Halters weg.
        cur.execute("""DELETE FROM film.regal_override
                        WHERE nutzer_id=%s AND zone_id=%s AND turm=%s AND ebene=%s""",
                    (NUTZER, z["id"], turm, ebene))
        n = 0
        for f in faecher:
            fach = f.get("fach")
            art = f.get("art")
            if fach is None or art == "auto":
                continue   # 'auto' = kein Override, faellt auf Scan/Plan zurueck
            rid = f.get("release_id") if art == "film" else None
            label = (f.get("label") or None) if art in ("reservierung", "eintrag") else None
            bild = (f.get("bild") or None) if art == "eintrag" else None
            leer = (art == "leer")
            if art == "film" and not rid:
                continue
            cur.execute(
                """INSERT INTO film.regal_override
                       (nutzer_id, zone_id, turm, ebene, fach, release_id, label, leer, bild, einschub)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,false)""",
                (NUTZER, z["id"], turm, ebene, fach, rid, label, leer, bild))
            n += 1
    return {"ok": True, "faecher": n}


def _zone_bauart(cur, zone_id, standort):
    cur.execute("""SELECT max(kapazitaet) AS kap, (array_agg(bauart))[1] AS bauart
                     FROM film.halter WHERE zone_id=%s""", (zone_id,))
    m = cur.fetchone() or {}
    kap = (m.get("kap")) or (10 if standort == "Keller" else 8)
    bauart = (m.get("bauart")) or ("parametric-10" if standort == "Keller" else "stackable-8")
    return kap, bauart


@app.post("/api/turm_anlegen")
def turm_anlegen(zone: str, module: int = 3, anzahl: int = 1):
    """Turm(-Reihe) am Ende einer Zone anlegen. `module` Ebenen je Turm (frei
    waehlbar, nicht auf 3 begrenzt), `anzahl` = wie viele Tuerme auf einmal."""
    module = max(1, min(module, 20))
    anzahl = max(1, min(anzahl, 50))
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT id, standort FROM film.zone WHERE nutzer_id=%s AND code=%s", (NUTZER, zone))
        z = cur.fetchone()
        if not z:
            raise HTTPException(404, f"Zone {zone} unbekannt")
        cur.execute("SELECT coalesce(max(turm),0) AS t, coalesce(max(nr),0) AS n FROM film.halter WHERE zone_id=%s", (z["id"],))
        m = cur.fetchone()
        turm, nr = (m["t"] or 0), (m["n"] or 0)
        kap, bauart = _zone_bauart(cur, z["id"], z["standort"])
        erster = turm + 1
        for _ in range(anzahl):
            turm += 1
            for eb in range(1, module + 1):
                nr += 1
                cur.execute("""INSERT INTO film.halter (zone_id, nr, bauart, kapazitaet, turm, ebene)
                               VALUES (%s,%s,%s,%s,%s,%s)""", (z["id"], nr, bauart, kap, turm, eb))
    return {"ok": True, "erster_turm": erster, "tuerme": anzahl, "module": module}


@app.get("/api/regal_empfehlung")
def regal_empfehlung(zone: str, module_je_turm: int = 3):
    """Empfehlung: wie viele Tuerme/Module fuer die Filme dieser Zone."""
    module_je_turm = max(1, min(module_je_turm, 20))
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT id, standort, name FROM film.zone WHERE nutzer_id=%s AND code=%s", (NUTZER, zone))
        z = cur.fetchone()
        if not z:
            raise HTTPException(404, f"Zone {zone} unbekannt")
        kap, _ = _zone_bauart(cur, z["id"], z["standort"])
        cur.execute("SELECT count(*) AS n FROM film.sammlung WHERE nutzer_id=%s AND zone_id=%s", (NUTZER, z["id"]))
        filme = cur.fetchone()["n"] or 0
        cur.execute("""SELECT count(DISTINCT turm) AS t, count(*) AS m
                         FROM film.halter WHERE zone_id=%s""", (z["id"],))
        v = cur.fetchone()
    module_noetig = -(-filme // kap) if filme else 0     # ceil
    tuerme_noetig = -(-module_noetig // module_je_turm) if module_noetig else 0
    return {"zone": zone, "zone_name": z["name"], "filme": filme, "kapazitaet": kap,
            "module_je_turm": module_je_turm, "module_noetig": module_noetig,
            "tuerme_empfohlen": tuerme_noetig,
            "tuerme_vorhanden": v["t"] or 0, "module_vorhanden": v["m"] or 0}


@app.post("/api/modul_anlegen")
def modul_anlegen(zone: str, turm: int):
    """Ein Modul (Ebene) zu einem Turm hinzufuegen (naechste freie Ebene)."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT id, standort FROM film.zone WHERE nutzer_id=%s AND code=%s", (NUTZER, zone))
        z = cur.fetchone()
        if not z:
            raise HTTPException(404, f"Zone {zone} unbekannt")
        cur.execute("SELECT coalesce(max(ebene),0) AS e FROM film.halter WHERE zone_id=%s AND turm=%s", (z["id"], turm))
        ebene = (cur.fetchone()["e"] or 0) + 1
        cur.execute("SELECT coalesce(max(nr),0) AS n FROM film.halter WHERE zone_id=%s", (z["id"],))
        nr = (cur.fetchone()["n"] or 0) + 1
        kap, bauart = _zone_bauart(cur, z["id"], z["standort"])
        cur.execute("""INSERT INTO film.halter (zone_id, nr, bauart, kapazitaet, turm, ebene)
                       VALUES (%s,%s,%s,%s,%s,%s)""", (z["id"], nr, bauart, kap, turm, ebene))
    return {"ok": True, "turm": turm, "ebene": ebene}


def _renumber_tuerme(cur, zone_id):
    """Turm-Nummern einer Zone lueckenlos machen (1,2,3,...). Aktualisiert
    halter + alle Referenzen (Overrides, Scans, Turm-Namen) konsistent.
    Aufsteigend nach alter Nummer -> neu <= alt, Zielplatz immer frei."""
    cur.execute("SELECT DISTINCT turm FROM film.halter WHERE zone_id=%s AND turm IS NOT NULL ORDER BY turm",
                (zone_id,))
    turms = [r["turm"] for r in cur.fetchall()]
    neu = 0
    for alt in turms:
        neu += 1
        if alt == neu:
            continue
        cur.execute("UPDATE film.halter SET turm=%s WHERE zone_id=%s AND turm=%s", (neu, zone_id, alt))
        cur.execute("UPDATE film.regal_override SET turm=%s WHERE nutzer_id=%s AND zone_id=%s AND turm=%s",
                    (neu, NUTZER, zone_id, alt))
        cur.execute("UPDATE film.regal_scan SET turm=%s WHERE nutzer_id=%s AND zone_id=%s AND turm=%s",
                    (neu, NUTZER, zone_id, alt))
        cur.execute("UPDATE film.regal_turm SET turm=%s WHERE nutzer_id=%s AND zone_id=%s AND turm=%s",
                    (neu, NUTZER, zone_id, alt))


@app.post("/api/turm_entfernen")
def turm_entfernen(zone: str, turm: int):
    """Ganzen Turm entfernen. Filme werden NICHT geloescht -- sie ruecken nach
    (Scan/Overrides dieses Turms werden aufgeloest, Filme fliessen in den Plan).
    Danach werden die Turm-Nummern lueckenlos gemacht."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT id FROM film.zone WHERE nutzer_id=%s AND code=%s", (NUTZER, zone))
        z = cur.fetchone()
        if not z:
            raise HTTPException(404, f"Zone {zone} unbekannt")
        cur.execute("DELETE FROM film.regal_scan WHERE nutzer_id=%s AND zone_id=%s AND turm=%s",
                    (NUTZER, z["id"], turm))
        cur.execute("DELETE FROM film.regal_override WHERE nutzer_id=%s AND zone_id=%s AND turm=%s",
                    (NUTZER, z["id"], turm))
        cur.execute("DELETE FROM film.regal_turm WHERE nutzer_id=%s AND zone_id=%s AND turm=%s",
                    (NUTZER, z["id"], turm))
        cur.execute("DELETE FROM film.halter WHERE zone_id=%s AND turm=%s", (z["id"], turm))
        _renumber_tuerme(cur, z["id"])
    return {"ok": True, "turm": turm}


@app.post("/api/modul_entfernen")
def modul_entfernen(zone: str, turm: int, ebene: int | None = None):
    """Ein Modul (Ebene) entfernen -- ohne `ebene` die oberste. Filme ruecken nach."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT id FROM film.zone WHERE nutzer_id=%s AND code=%s", (NUTZER, zone))
        z = cur.fetchone()
        if not z:
            raise HTTPException(404, f"Zone {zone} unbekannt")
        if ebene is None:
            cur.execute("SELECT max(ebene) AS e FROM film.halter WHERE zone_id=%s AND turm=%s",
                        (z["id"], turm))
            ebene = (cur.fetchone() or {}).get("e")
            if ebene is None:
                raise HTTPException(404, "Kein Modul zum Entfernen")
        cur.execute("DELETE FROM film.regal_scan WHERE nutzer_id=%s AND zone_id=%s AND turm=%s AND ebene=%s",
                    (NUTZER, z["id"], turm, ebene))
        cur.execute("DELETE FROM film.regal_override WHERE nutzer_id=%s AND zone_id=%s AND turm=%s AND ebene=%s",
                    (NUTZER, z["id"], turm, ebene))
        cur.execute("DELETE FROM film.halter WHERE zone_id=%s AND turm=%s AND ebene=%s",
                    (z["id"], turm, ebene))
    return {"ok": True, "turm": turm, "ebene": ebene}


@app.post("/api/turm_name")
def turm_name(nutzlast: dict):
    """Turm benennen. Leerer Name = zuruecksetzen auf 'Turm N'."""
    zone = nutzlast.get("zone")
    turm = nutzlast.get("turm")
    name = (nutzlast.get("name") or "").strip()
    if not zone or turm is None:
        raise HTTPException(400, "zone und turm noetig")
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT id FROM film.zone WHERE nutzer_id=%s AND code=%s", (NUTZER, zone))
        z = cur.fetchone()
        if not z:
            raise HTTPException(404, f"Zone {zone} unbekannt")
        if name:
            cur.execute("""INSERT INTO film.regal_turm (nutzer_id, zone_id, turm, name)
                           VALUES (%s,%s,%s,%s)
                           ON CONFLICT (nutzer_id, zone_id, turm) DO UPDATE SET name=EXCLUDED.name""",
                        (NUTZER, z["id"], turm, name))
        else:
            cur.execute("DELETE FROM film.regal_turm WHERE nutzer_id=%s AND zone_id=%s AND turm=%s",
                        (NUTZER, z["id"], turm))
    return {"ok": True, "name": name or None}


# --------------------------------------------------------------------------
# Einstellungen (Config-in-DB, Phase 1 der Veröffentlichung). Werte kommen aus
# der DB, sonst aus der Umgebung (.env), sonst Default. Secrets werden nie im
# Klartext ausgegeben (nur "gesetzt: ja/nein").
# --------------------------------------------------------------------------
EINSTELLUNGEN = [
    # (schluessel, default, geheim)
    ("ki_anbieter", "mac-cli", False),
    ("ki_modell", "", False),
    ("ki_anbieter_regal", "", False),     # leer = wie Cover
    ("ki_modell_regal", "", False),
    ("ki_key_anthropic", "", True),
    ("ki_key_openai", "", True),
    ("ki_key_google", "", True),
    ("ollama_url", "http://127.0.0.1:11434", False),
    ("mlx_url", "http://127.0.0.1:8765", False),
    ("ki_key_mlx", "", True),             # optional, wenn der MLX-Server --api-key nutzt
    ("ocr_weg", "tesseract", False),
    ("prompt_cover", "", False),
    ("prompt_regal", "", False),
    ("prompt_box", "", False),
    ("tmdb_token", "", True),
    ("jellyfin_url", "", False),
    ("jellyfin_key", "", True),
    ("bark_url", "", False),
    ("bark_key", "", True),
    ("preis_aktiv", "true", False),
    ("modul_link", "", False),
]
_EINST_GEHEIM = {k for k, _, g in EINSTELLUNGEN if g}
_EINST_DEFAULT = {k: d for k, d, _ in EINSTELLUNGEN}


def _setting(cur, key, default=None):
    """Wert einer Einstellung: DB > Umgebung (GROSSSCHREIBUNG) > Default."""
    cur.execute("SELECT wert FROM film.einstellung WHERE nutzer_id=%s AND schluessel=%s", (NUTZER, key))
    r = cur.fetchone()
    if r and r["wert"] not in (None, ""):
        return r["wert"]
    env = os.environ.get(key.upper())
    if env:
        return env
    return default if default is not None else _EINST_DEFAULT.get(key)


@app.get("/api/einstellungen")
def einstellungen_lesen():
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT schluessel, wert FROM film.einstellung WHERE nutzer_id=%s", (NUTZER,))
        db = {r["schluessel"]: r["wert"] for r in cur.fetchall()}
    out = {}
    for k, d, g in EINSTELLUNGEN:
        v, env = db.get(k), os.environ.get(k.upper())
        if g:
            out[k] = {"gesetzt": bool((v not in (None, "")) or env), "geheim": True}
        else:
            out[k] = v if v not in (None, "") else (env or d)
    return out


@app.post("/api/einstellungen")
def einstellungen_schreiben(nutzlast: dict):
    with pool.connection() as con, con.cursor() as cur:
        for k, v in (nutzlast or {}).items():
            if k not in _EINST_DEFAULT:
                continue
            geheim = k in _EINST_GEHEIM
            # Secret leer/Platzhalter = unveraendert lassen (nicht ueberschreiben)
            if geheim and (v is None or v == "" or v == "••••"):
                continue
            cur.execute(
                """INSERT INTO film.einstellung (nutzer_id, schluessel, wert, geheim)
                   VALUES (%s,%s,%s,%s)
                   ON CONFLICT (nutzer_id, schluessel) DO UPDATE SET wert=EXCLUDED.wert, geheim=EXCLUDED.geheim""",
                (NUTZER, k, (v if v != "" else None), geheim))
    _dienste_anwenden()   # TMDB/Jellyfin/Bark sofort ohne Neustart uebernehmen
    return {"ok": True}


def _ki_cfg(cur, zweck):
    """Provider-Konfiguration fuer EINE Aufgabe (ki.KI_ZWECKE) aus den Einstellungen.
    Jede Aufgabe hat ihre eigene Einstellung -- keine Black-Box."""
    import ki
    return ki.cfg_fuer(zweck, lambda k: _setting(cur, k))


def _mac_worker_zustaendig(zweck) -> bool:
    """Der Mac-Worker (Apple Vision + Claude-CLI) arbeitet nur, wenn die Aufgabe auf
    'mac-cli' steht. Sonst erledigt der Container sie -- beide gleichzeitig wuerden
    sich dieselben Faelle wegschnappen."""
    with pool.connection() as con, con.cursor() as cur:
        return _ki_cfg(cur, zweck)["anbieter"] == "mac-cli"


@app.get("/api/ki_uebersicht")
def ki_uebersicht():
    """Welche KI macht was: Aufgabe -> Einstellung -> wirksamer Anbieter/Modell."""
    import ki
    with pool.connection() as con, con.cursor() as cur:
        aus = []
        for zweck, (a_feld, m_feld, text) in ki.KI_ZWECKE.items():
            c = _ki_cfg(cur, zweck)
            aus.append({"zweck": zweck, "aufgabe": text,
                        "einstellung": [a_feld, m_feld],
                        "anbieter": c["anbieter"],
                        "modell": c["modell"] or ki.STANDARD_MODELL.get(c["anbieter"], ""),
                        "standard": not c["modell"]})
    # Aufgaben, die (noch) nur der externe Mac-Worker kann -- sichtbar, aber nicht umstellbar.
    for aufgabe in ("Wunschliste: Foto erkennen", "Blog: Text schreiben"):
        aus.append({"zweck": None, "aufgabe": aufgabe, "einstellung": [],
                    "anbieter": "mac-cli", "modell": "Claude-CLI auf dem Mac", "standard": False,
                    "nur_mac_worker": True})
    return aus


@app.get("/api/ki_anbieter")
def ki_anbieter_liste():
    """Auswahl fuer das Einstellungs-Menue: (code, label) je Anbieter."""
    import ki
    return {"anbieter": [{"code": c, "label": l} for c, l in ki.ANBIETER],
            "standard_modell": ki.STANDARD_MODELL}


@app.post("/api/ki_test")
def ki_test():
    """Rauchtest fuer die aktuell gespeicherte KI-Konfiguration.
    Schickt ein 1x1-Testbild an das Modell und meldet ok/Fehler zurueck."""
    import ki
    with pool.connection() as con, con.cursor() as cur:
        cfgs = [_ki_cfg(cur, z) for z in ki.KI_ZWECKE]
    ergebnisse, gesehen = [], set()
    for cfg in cfgs:
        schluessel = (cfg["anbieter"], cfg["modell"], cfg["mlx_url"], cfg["ollama_url"])
        if cfg["anbieter"] == "mac-cli":
            ergebnisse.append({"ok": True, "zweck": cfg["zweck"], "anbieter": "mac-cli", "modell": "",
                               "antwort": "läuft über den externen Mac-Worker, im Container nicht prüfbar"})
            continue
        if cfg["anbieter"] == "keine" or schluessel in gesehen:
            continue
        gesehen.add(schluessel)
        e = ki.test_verbindung(cfg)
        e["anbieter"], e["zweck"] = cfg["anbieter"], cfg["zweck"]
        ergebnisse.append(e)
    if not ergebnisse:
        return {"ok": True, "anbieter": "keine", "modell": "", "antwort": "keine KI eingestellt", "tests": []}
    # erstes Ergebnis oben (Kompatibilitaet zur alten Anzeige), alle in "tests"
    return {**ergebnisse[0], "ok": all(e["ok"] for e in ergebnisse), "tests": ergebnisse}


@app.post("/api/halter_anlegen")
def halter_anlegen(zone: str, anzahl: int = 0, bis_es_reicht: bool = True,
                   gruppierung: str = "reihe", luecken: bool = False,
                   blockluft: int = 1, frei: int = 0):
    """
    Halter als gedruckt eintragen.

    Der Plan rechnet ueber den Bestand hinaus, aber solange die neuen Halter
    nicht erfasst sind, steht ueberall "noch drucken". Wer gedruckt hat (oder
    fest damit plant), traegt sie hiermit nach -- im Schema der Zone, also im
    Wohnzimmer und Keller als Tuerme zu drei Ebenen.

    Ohne `anzahl` werden genau so viele angelegt, wie der Plan braucht.
    """
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT id, name, standort, hat_raster FROM film.zone "
                    "WHERE nutzer_id=%s AND code=%s", (NUTZER, zone))
        z = cur.fetchone()
        if not z:
            raise HTTPException(404, f"Zone {zone} unbekannt")

        plan = _plan_bauen(cur, zone, gruppierung, luecken, frei, blockluft)
        fehlen = anzahl or (plan["module_fehlen"] if bis_es_reicht else 0)
        if fehlen <= 0:
            return {"angelegt": 0, "grund": "reicht schon"}

        cur.execute("""SELECT coalesce(max(nr),0) AS nr,
                              coalesce(max(turm),0) AS turm,
                              max(ebene) FILTER (WHERE turm = (SELECT max(turm)
                                FROM film.halter WHERE zone_id=%s)) AS letzte_ebene,
                              coalesce(max(kapazitaet), 8) AS kap,
                              coalesce(max(ebene), 3) AS ebenen,
                              coalesce(max(bauart), 'stackable-8') AS bauart
                         FROM film.halter WHERE zone_id=%s""", (z["id"], z["id"]))
        m = cur.fetchone()
        nr, ebenen, kap = m["nr"], m["ebenen"] or 3, m["kap"] or 8
        turm, ebene = m["turm"] or 0, m["letzte_ebene"] or 0
        bauart = m["bauart"] or "stackable-8"

        angelegt = []
        for _ in range(fehlen):
            nr += 1
            if z["hat_raster"]:
                ebene += 1
                if ebene > ebenen or turm == 0:
                    turm, ebene = (turm or 0) + 1, 1
                cur.execute(
                    """INSERT INTO film.halter (zone_id, nr, bauart, kapazitaet, turm, ebene)
                       VALUES (%s,%s,%s,%s,%s,%s)""",
                    (z["id"], nr, bauart, kap, turm, ebene))
                angelegt.append(f"Turm {turm} · Ebene {ebene}")
            else:
                cur.execute(
                    """INSERT INTO film.halter (zone_id, nr, bauart, kapazitaet, ebene)
                       VALUES (%s,%s,%s,%s,%s)""",
                    (z["id"], nr, bauart, kap, nr))
                angelegt.append(f"Halter {nr}")
    return {"angelegt": len(angelegt), "zone": zone, "kapazitaet": kap,
            "neu": angelegt}


@app.post("/api/sortierung_anwenden")
def sortierung_anwenden(gruppierung: str = "reihe", luecken: bool = False,
                        blockluft: int = 1, frei: int = 0):
    """
    Die eingestellte Sortierung auf die ganze Sammlung schreiben.

    Bis hierher gab es zwei Wahrheiten: der Einraeumplan sortierte nach
    Bloecken und chronologisch, die Web-Ansicht stumpf alphabetisch nach
    Produkttitel. Deshalb stand "Fast & Furious 10" dort vor "Fast & Furious 9"
    -- als Text ist 1 kleiner als 9. Jetzt bekommt jede Huelle den Rang aus
    dem Plan als Sortierschluessel; Standort, Nachbarn, Suche und Cover-Wand
    folgen damit automatisch derselben Ordnung.
    """
    geschrieben = 0
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT code FROM film.zone WHERE nutzer_id=%s ORDER BY code", (NUTZER,))
        zonen = [z["code"] for z in cur.fetchall()]
        for code in zonen:
            try:
                # Dieselben Parameter wie in der Vorschau -- sonst weichen
                # gespeicherte Position und Ausdruck voneinander ab.
                plan = _plan_bauen(cur, code, gruppierung, luecken, frei, blockluft)
            except HTTPException:
                continue
            # Erst alles zuruecksetzen, sonst behalten Huellen, die aus der
            # Zone gewandert sind, ihren alten Platz.
            cur.execute(
                """UPDATE film.sammlung s SET platz_turm=NULL, platz_ebene=NULL,
                       platz_fach=NULL, platz_wo=NULL, platz_nr_fest=NULL
                     FROM film.zone z
                    WHERE z.id = s.zone_id AND z.code = %s AND s.nutzer_id = %s""",
                (code, NUTZER))
            rang = 0
            for e in plan["eintraege"]:
                if e.get("reserve") or e.get("luft") or e["fehlt"] or not e.get("release_id"):
                    continue
                rang += 1
                # Position aus dem Plan mitschreiben -- der Plan kennt Luft und
                # Reserve, die reine SQL-Ableitung nicht. Ohne das widerspricht
                # die Detailkarte dem Ausdruck.
                turm = ebene = fach = None
                if plan["raster"]:
                    ort = e.get("ort") or ""
                    m = re.search(r"Turm (\d+) · Ebene (\d+) · Platz (\d+)", ort)
                    if m:
                        turm, ebene, fach = (int(m.group(1)), int(m.group(2)),
                                             int(m.group(3)))
                    wo = (plan["standort"] + " · " + ort) if ort else None
                else:
                    # Box-Regal: keine Halter, nur eine laufende Nummer -- genau
                    # die, nach der der Ausdruck die Boxen durchnummeriert.
                    fach = rang
                    wo = f'{plan["standort"]} · {plan["zone_name"]} · Platz {rang}'
                cur.execute(
                    """UPDATE film.sammlung SET sortierschluessel = %s,
                           platz_turm = %s, platz_ebene = %s, platz_fach = %s,
                           platz_wo = %s, platz_nr_fest = %s
                        WHERE release_id = %s AND nutzer_id = %s""",
                    (f"{rang:05d}", turm, ebene, fach, wo,
                     e.get("pos"), e["release_id"], NUTZER))
                geschrieben += cur.rowcount
    return {"zonen": len(zonen), "huellen": geschrieben, "frei": frei,
            "gruppierung": gruppierung, "blockluft": blockluft, "luecken": luecken}


@app.get("/api/sortierplan")
def sortierplan(zone: str = "W1", gruppierung: str = "reihe",
                luecken: bool = False, frei: int = 0, blockluft: int = 1):
    with pool.connection() as con, con.cursor() as cur:
        return _plan_bauen(cur, zone, gruppierung, luecken, frei, blockluft)


@app.get("/plan", response_class=HTMLResponse)
def plan_seite(zone: str = "W1", gruppierung: str = "reihe",
               luecken: bool = False, frei: int = 0, blockluft: int = 1):
    """
    Druckfertiger Einraeumplan. Bewusst als HTML statt PDF -- der Browser
    macht daraus mit "Drucken -> Als PDF sichern" ein sauberes Dokument,
    ganz ohne zusaetzliche Bibliothek auf dem Server.
    """
    with pool.connection() as con, con.cursor() as cur:
        d = _plan_bauen(cur, zone, gruppierung, luecken, frei, blockluft)

    zeilen, letzter_ort = [], None
    for e in d["eintraege"]:
        kopf = (e["ort"] or "").rsplit(" · ", 1)[0]
        if not d["raster"]:
            kopf = None
        if kopf != letzter_ort:
            letzter_ort = kopf
            if kopf:
                marker = ' <span class="drucken">noch drucken</span>' if e.get("neu") else ""
                zeilen.append(f'<tr class="abschnitt{" neu" if e.get("neu") else ""}">'
                              f'<td colspan="4">{kopf}{marker}</td></tr>')
        fach = (e.get("pos") if not d["raster"] else
                (e["ort"] or "").rsplit(" · ", 1)[-1].replace("Platz ", "").replace("Fach ", ""))
        if e.get("reserve"):
            zeilen.append(f'<tr class="reserve"><td class="nr">{fach}</td>'
                          f'<td class="t">— frei lassen —</td><td></td><td></td></tr>')
            continue
        if e.get("luft"):
            zeilen.append(f'<tr class="reserve"><td class="nr">{fach}</td>'
                          f'<td class="t">— Luft für den nächsten Teil von '
                          f'{e["block"]} —</td><td></td><td></td></tr>')
            continue
        klasse = "fehlt" if e["fehlt"] else ""
        medium = "—" if e["fehlt"] else (e["medium"] or "").upper()
        box = (f'<br><span class="box">Box mit {len(e["enthaelt"])} Filmen: '
               f'{" · ".join(e["enthaelt"])}</span>') if e.get("in_box") else ""
        marke = e["block"] + (f' · {e["phase"]}' if e.get("phase") else "")
        reihe = f' <span class="reihe">{marke}</span>' if e["ist_reihe"] and not e.get("in_box") else ""
        zeilen.append(
            f'<tr class="{klasse}"><td class="nr">{fach}</td>'
            f'<td class="t">{e["titel"] or ""}{reihe}{box}</td>'
            f'<td class="j">{e["jahr"] or ""}</td><td class="m">{medium}</td></tr>')

    heute = datetime.now().strftime("%d.%m.%Y")
    # Boxen stehen im Regal, nicht in Haltern -- dort waere eine Turmzahl
    # schlicht falsch. Zonen ohne Raster bekommen deshalb eine eigene Kopfzeile.
    if d["raster"]:
        kopfzahl = (f'<b class="gross">Du brauchst {d["module_noetig"]} Halter</b>'
                    + (f' = {d["tuerme_noetig"]} Türme à {d["ebenen_je_turm"]}'
                       if d["tuerme_noetig"] else ""))
    else:
        kopfzahl = (f'<b class="gross">{d["huellen"]} Stück zum Ausstellen</b>'
                    f'<br>im Regal, nicht im Halter')
    noetig = d["huellen"] + d["freigelassen"] + d.get("luft_plaetze", 0)
    warn = (f'<p class="warn"><b>{d["module_fehlen"]} davon musst du noch drucken</b> '
            f'(rund {d["druckzeit_h"]:.0f} h). Unten mit „noch drucken" markiert — '
            f'räum so weit ein, wie du gedruckt hast.</p>'
            ) if (d["module_fehlen"] and d["raster"]) else ""

    return f"""<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<title>Einräumplan {d['zone_name']}</title>
<style>
@page {{ size: A4; margin: 14mm 12mm; }}
* {{ box-sizing: border-box; }}
body {{ font-family: -apple-system, Helvetica, Arial, sans-serif; font-size: 9.5pt;
        color: #111; margin: 0; }}
h1 {{ font-size: 17pt; margin: 0 0 2mm; }}
.kopf {{ display: flex; justify-content: space-between; align-items: flex-end;
         border-bottom: 1.5pt solid #111; padding-bottom: 2mm; margin-bottom: 4mm; }}
.meta {{ font-size: 8pt; color: #555; text-align: right; line-height: 1.5; }}
.meta .gross {{ display: block; font-size: 12pt; color: #111; margin-top: 2mm; }}
.warn {{ background: #FDE8E2; border-left: 3pt solid #C0442A; padding: 2mm 3mm;
         font-size: 8.5pt; margin: 0 0 4mm; }}
table {{ width: 100%; border-collapse: collapse; }}
td {{ padding: 1.1mm 1.5mm; border-bottom: 0.3pt solid #DDD; vertical-align: top; }}
tr.abschnitt td {{ background: #EFEFEF; font-weight: 700; font-size: 8.5pt;
                   letter-spacing: .04em; border-bottom: 0.8pt solid #999;
                   padding-top: 2.5mm; }}
tr.fehlt td {{ color: #999; }}
tr.reserve td {{ color: #BBB; font-style: italic; }}
tr.abschnitt.neu td {{ background: #FFF4E0; border-bottom-color: #C08A2A; }}
.drucken {{ font-weight: 400; font-size: 7.5pt; color: #B07000;
            letter-spacing: 0; text-transform: none; }}
tr.fehlt .t::before {{ content: "○ "; }}
td.nr {{ width: 8mm; text-align: right; color: #777; font-variant-numeric: tabular-nums; }}
td.j {{ width: 12mm; color: #666; font-variant-numeric: tabular-nums; }}
td.m {{ width: 14mm; font-size: 8pt; color: #555; }}
.reihe {{ font-size: 7.5pt; color: #888; }}
.reihe::before {{ content: "· "; }}
.box {{ font-size: 7.5pt; color: #B07000; }}
.legende {{ margin-top: 5mm; font-size: 8pt; color: #555;
            border-top: 0.5pt solid #CCC; padding-top: 2mm; }}
@media screen {{ body {{ max-width: 190mm; margin: 8mm auto; padding: 0 6mm; }} }}
</style></head><body>
<div class="kopf">
  <div><h1>Einräumplan · {d['standort']}</h1>
    <div style="font-size:9pt;color:#555">{d['zone']} — {d['zone_name']}</div></div>
  <div class="meta">{heute}<br>
    {d['huellen']} Hüllen mit {d['filme']} Filmen<br>
    {kopfzahl}</div>
</div>
{warn}
<table>{''.join(zeilen)}</table>
<div class="legende">
  <b>Halter:</b> {d['module_noetig']} nötig, {d['module_vorhanden']} vorhanden
  {f"— <b>{d['module_fehlen']} nachdrucken</b> (rund {d['druckzeit_h']:.0f} h Druckzeit)" if d['module_fehlen'] else "— reicht aus"}.<br>
  <b>Sortierung:</b> Einzelfilme alphabetisch nach Titel, Reihen und Franchises
  alphabetisch nach Reihennamen — <b>innerhalb</b> einer Reihe aber chronologisch
  nach Erscheinungsjahr, nicht nach Titel.<br>
  Eine <b>Hülle</b> ist ein Platz — auch eine Box mit mehreren Filmen und auch
  eine Hülle mit UHD, Blu-ray und Bonus-Disc darin.<br>
  ○ freigelassen für einen fehlenden Teil der Reihe — Platz bleibt leer, damit
  beim Nachkauf nichts verschoben werden muss.
</div>
</body></html>"""


@app.get("/api/kontrolle")
def kontrolle(limit: int = 400, offset: int = 0, nur: str = ""):
    """Alle Huellen zum Durchsehen: Medium und Verpackung pruefen."""
    zusatz = ""
    if nur == "unklar":
        zusatz = " AND (r.verpackung = 'amaray' OR r.breite_mm IS NULL)"
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            f"""SELECT r.id AS release_id, r.produkttitel, r.verpackung::text, r.ean,
                       r.anzahl_discs, film.zone_fuer_release(r.id) AS zone,
                       (SELECT string_agg(DISTINCT d.medium::text, '+' ORDER BY d.medium::text)
                          FROM film.disc d WHERE d.release_id = r.id) AS medien,
                       (SELECT d.medium::text FROM film.disc d
                         WHERE d.release_id = r.id ORDER BY d.nr LIMIT 1) AS medium,
                       (SELECT fi.poster_pfad FROM film.disc d
                          JOIN film.fassung fa ON fa.disc_id = d.id
                          JOIN film.film fi ON fi.id = fa.film_id
                         WHERE d.release_id = r.id ORDER BY d.nr LIMIT 1) AS poster,
                       (SELECT f.pfad FROM film.foto f JOIN film.vorgang v ON v.id = f.vorgang_id
                         WHERE v.release_id = r.id ORDER BY f.nr LIMIT 1) AS foto
                  FROM film.sammlung s JOIN film.release r ON r.id = s.release_id
                 WHERE s.nutzer_id = %s{zusatz}
                 ORDER BY film.sortierschluessel(r.produkttitel)
                 LIMIT %s OFFSET %s""", (NUTZER, limit, offset))
        return cur.fetchall()


@app.patch("/api/release/{rid}/eigenschaften")
def eigenschaften(rid: str, verpackung: str | None = None, medium: str | None = None):
    """
    Verpackung und Medium von Hand richtigstellen.

    Beides bestimmt die Zone: Steelbooks und Mediabooks stehen getrennt,
    UHD im Wohnzimmer, Blu-ray im Keller. Die Zone wird danach neu bestimmt.
    """
    with pool.connection() as con, con.cursor() as cur:
        if verpackung:
            cur.execute(
                """UPDATE film.release SET verpackung = %s::film.verpackung_t,
                       breite_mm = (SELECT breite_mm FROM film.verpackung_masse
                                     WHERE verpackung = %s::film.verpackung_t)
                    WHERE id = %s""", (verpackung, verpackung, rid))
        if medium:
            cur.execute("UPDATE film.disc SET medium = %s::film.medium_t WHERE release_id = %s",
                        (medium, rid))
        cur.execute("SELECT film.zone_fuer_release(%s) AS z", (rid,))
        code = cur.fetchone()["z"]
        cur.execute("SELECT id FROM film.zone WHERE nutzer_id=%s AND code=%s", (NUTZER, code))
        z = cur.fetchone()
        if z:
            cur.execute("UPDATE film.sammlung SET zone_id=%s WHERE release_id=%s AND nutzer_id=%s",
                        (z["id"], rid, NUTZER))
    return {"zone": code}


@app.get("/api/luecken")
def luecken():
    """Welche Teile einer Reihe fehlen in der Sammlung?"""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT reihe_id, reihe, tmdb_id, titel, jahr, poster, reihenfolge, habe_ich
                 FROM film.v_luecken WHERE nutzer_id=%s""", (NUTZER,))
        zeilen = cur.fetchall()
    jetzt = datetime.now().year
    reihen: dict[int, dict] = {}
    for z in zeilen:
        r = reihen.setdefault(z["reihe_id"], {"reihe_id": z["reihe_id"], "reihe": z["reihe"],
                                             "teile": [], "habe": 0, "fehlt": 0, "kommt": 0})
        # Noch nicht erschienene Teile sind keine Luecke, sondern Vorfreude.
        z["kommt_noch"] = (not z["habe_ich"]) and (z["jahr"] is None or z["jahr"] > jetzt)
        r["teile"].append(z)
        if z["habe_ich"]:
            r["habe"] += 1
        elif z["kommt_noch"]:
            r["kommt"] += 1
        else:
            r["fehlt"] += 1
    return sorted((r for r in reihen.values() if r["fehlt"]),
                  key=lambda r: (-r["fehlt"], -r["habe"], r["reihe"]))


@app.post("/api/luecken_zur_wunschliste")
def luecken_zur_wunschliste(reihe_id: int | None = None, mindest_anteil: float = 0.0,
                            nur_erschienen: bool = True, prioritaet: int | None = None):
    """
    Fehlende Teile einer Reihe auf die Wunschliste setzen.

    Ohne Filter kaeme die halbe Filmgeschichte auf die Liste -- bei James Bond
    allein 21 Titel. Deshalb zwei Bremsen:

    - `mindest_anteil`: nur Reihen, von denen schon genug dasteht. 0.5 heisst,
      mindestens die Haelfte muss vorhanden sein. Wer zwei von 25 Bond-Filmen
      hat, will nicht die restlichen 23 auf der Liste haben.
    - `nur_erschienen`: noch nicht veroeffentlichte Teile sind keine Luecke,
      sondern Vorfreude. Die kann man nicht kaufen.

    Die Prioritaet richtet sich nach der Vollstaendigkeit: Wo nur noch ein
    Teil fehlt, ist er wichtiger als bei einer halb angefangenen Reihe.
    """
    jetzt = datetime.now().year
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT reihe_id, reihe, tmdb_id, titel, jahr, poster, habe_ich
                 FROM film.v_luecken WHERE nutzer_id = %s""" +
            (" AND reihe_id = %s" if reihe_id else ""),
            (NUTZER, reihe_id) if reihe_id else (NUTZER,))
        zeilen = cur.fetchall()

        # Nach Reihe buendeln, um den Anteil zu kennen
        reihen: dict = {}
        for z in zeilen:
            r = reihen.setdefault(z["reihe_id"], {"name": z["reihe"], "teile": []})
            r["teile"].append(z)

        cur.execute("""SELECT film_id, titel FROM film.wunsch
                        WHERE nutzer_id=%s AND erledigt_am IS NULL""", (NUTZER,))
        schon = cur.fetchall()
        schon_ids = {str(x["film_id"]) for x in schon if x["film_id"]}
        schon_titel = {(x["titel"] or "").lower() for x in schon}

        angelegt, uebersprungen = [], {"anteil": 0, "unveroeffentlicht": 0, "doppelt": 0}
        for rid, r in reihen.items():
            habe = sum(1 for t in r["teile"] if t["habe_ich"])
            anteil = habe / max(1, len(r["teile"]))
            if anteil < mindest_anteil:
                uebersprungen["anteil"] += sum(1 for t in r["teile"] if not t["habe_ich"])
                continue
            # Je vollstaendiger die Reihe, desto wichtiger der fehlende Teil.
            prio = prioritaet or (1 if anteil >= 0.8 else 2 if anteil >= 0.5 else 3)
            for t in r["teile"]:
                if t["habe_ich"]:
                    continue
                if nur_erschienen and (t["jahr"] is None or t["jahr"] > jetzt):
                    uebersprungen["unveroeffentlicht"] += 1
                    continue
                if (t["titel"] or "").lower() in schon_titel:
                    uebersprungen["doppelt"] += 1
                    continue
                fid = None
                if t["tmdb_id"]:
                    try:
                        fid = _film_sichern(cur, tmdb.details(t["tmdb_id"]))
                    except Exception:
                        fid = None
                if fid and str(fid) in schon_ids:
                    uebersprungen["doppelt"] += 1
                    continue
                cur.execute(
                    """INSERT INTO film.wunsch
                         (nutzer_id, film_id, titel, quelle, prioritaet, notiz)
                       VALUES (%s,%s,%s,'luecke',%s,%s) RETURNING id""",
                    (NUTZER, fid, t["titel"], prio,
                     f"fehlt in {r['name']} — {habe} von {len(r['teile'])} vorhanden"))
                angelegt.append({"titel": t["titel"], "jahr": t["jahr"],
                                 "reihe": r["name"], "prioritaet": prio})
                schon_titel.add((t["titel"] or "").lower())

    return {"angelegt": len(angelegt), "uebersprungen": uebersprungen,
            "filme": sorted(angelegt, key=lambda x: (x["prioritaet"], x["reihe"]))}


@app.post("/api/reihen_auffrischen")
def reihen_auffrischen():
    """Reihen aller vorhandenen Filme nachladen -- auch rueckwirkend."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT DISTINCT reihe_id, reihe FROM film.film WHERE reihe_id IS NOT NULL")
        vorhanden = cur.fetchall()
        for r in vorhanden:
            _reihe_sichern(cur, r["reihe_id"], r["reihe"], erzwingen=True)
        # Filme, die vor der Umstellung ohne reihe_id gespeichert wurden
        cur.execute("SELECT id, tmdb_id FROM film.film WHERE reihe_id IS NULL AND tmdb_id IS NOT NULL")
        offen = cur.fetchall()
        nachgetragen = 0
        for f in offen:
            try:
                d = tmdb.details(f["tmdb_id"])
            except Exception:
                continue
            if d.get("_collection_id"):
                cur.execute("UPDATE film.film SET reihe_id=%s, reihe=%s WHERE id=%s",
                            (d["_collection_id"], d.get("reihe"), f["id"]))
                _reihe_sichern(cur, d["_collection_id"], d.get("reihe"))
                nachgetragen += 1
    return {"reihen": len(vorhanden), "nachgetragen": nachgetragen}


@app.get("/api/person")
def person_filme(name: str):
    """Alle Filme einer Person in der Sammlung."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT DISTINCT vs.*, m.art, m.figur
                 FROM film.v_suche_alle vs
                 JOIN film.mitwirkung m ON m.film_id = vs.film_id
                 JOIN film.person p ON p.id = m.person_id
                WHERE vs.nutzer_id = %s AND p.name ILIKE %s
                ORDER BY vs.jahr NULLS LAST""",
            (NUTZER, name.strip()))
        return cur.fetchall()


JELLYFIN_PFAD = Path(os.environ.get("JELLYFIN_PFAD", "/jellyfin"))


def _jf_titel(ordner: str) -> tuple[str, int | None]:
    """
    Ordnernamen eines Rips in Titel und Jahr zerlegen.

    Die Namen kommen vom Disc-Label, nicht von einem Menschen:
    "AVENGERS_ENDGAME", "16049423_ROCKY_BALBOA_F2", "BAD_BOYS_1995",
    "2F2F_G51". Unterstriche werden Leerzeichen, fuehrende Auftragsnummern und
    Disc-Kennungen am Ende fallen weg.
    """
    t = ordner.strip()
    t = re.sub(r"^\d{6,}[_ -]+", "", t)                  # 16049423_ROCKY…
    t = re.sub(r"[._]+", " ", t)
    t = re.sub(r"\s*\((\d{4})\)\s*$", r" \1", t)
    jahr = None
    m = re.search(r"\b(19\d{2}|20\d{2})\b\s*$", t)
    if m:
        jahr = int(m.group(1))
        t = t[:m.start()].strip()
    t = re.sub(r"\b(F\d|G\d+|D\d|DISC ?\d|CD\d|4K|UHD|BD|BLURAY|BLU RAY|"
               r"REMUX|EXTENDED|UNRATED|DC|SE|1080P|2160P)\b", " ", t, flags=re.I)
    return re.sub(r"\s{2,}", " ", t).strip(" -_"), jahr


def _flach(t: str) -> str:
    t = (t or "").lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss"), ("&", "und")):
        t = t.replace(a, b)
    t = re.sub(r"^(der|die|das|the|a|an)\s+", "", t)
    return re.sub(r"[^a-z0-9]+", "", t)


JELLYFIN_URL = os.environ.get("JELLYFIN_URL", "").rstrip("/")
JELLYFIN_KEY = os.environ.get("JELLYFIN_KEY", "")


def _jellyfin_filme() -> list[dict]:
    """
    Filme aus Jellyfin holen -- samt TMDB-ID, und die macht den Abgleich exakt.

    Der Server steht auf dem Mac mini, nicht auf der Synology: dort laeuft eine
    zweite Instanz, die hier nicht gemeint ist. Nur lesend.
    """
    if not (JELLYFIN_URL and JELLYFIN_KEY):
        return []
    import urllib.parse
    import urllib.request
    frage = urllib.parse.urlencode({
        "IncludeItemTypes": "Movie", "Recursive": "true",
        "Fields": "ProviderIds,ProductionYear,Path", "Limit": "5000",
    })
    req = urllib.request.Request(
        f"{JELLYFIN_URL}/Items?{frage}",
        headers={"Authorization": f'MediaBrowser Token="{JELLYFIN_KEY}"'})
    with urllib.request.urlopen(req, timeout=60) as r:
        daten = json.loads(r.read().decode("utf-8"))
    aus = []
    for i in daten.get("Items", []):
        roh = (i.get("ProviderIds") or {}).get("Tmdb")
        aus.append({
            "titel": i.get("Name") or "?",
            "jahr": i.get("ProductionYear"),
            "tmdb_id": int(roh) if str(roh or "").isdigit() else None,
            "pfad": i.get("Path") or "",
            "schluessel": _flach(i.get("Name") or ""),
        })
    return aus


@app.get("/api/jellyfin")
def jellyfin_abgleich():
    """
    Rips gegen Sammlung. Zeigt, was noch eingelesen werden muss.

    Bewusst ueber die Ordnernamen statt ueber die Jellyfin-API: fuer die
    braeuchte es einen API-Schluessel, und lesend reicht das Dateisystem
    voellig. Der Medienserver wird dabei nicht angefasst.
    """
    fehler = None
    try:
        rips = _jellyfin_filme()
    except Exception as e:
        rips, fehler = [], f"Jellyfin nicht erreichbar ({type(e).__name__})"

    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT DISTINCT fi.id, fi.titel, fi.originaltitel, fi.jahr,
                      fi.poster_pfad, fi.tmdb_id,
                      bool_or(s.id IS NOT NULL) AS bestaetigt,
                      bool_or(d.medium = 'uhd') AS hat_uhd
                 FROM film.film fi
                 JOIN film.fassung fa ON fa.film_id = fi.id
                 JOIN film.disc d ON d.id = fa.disc_id
                 JOIN film.release r ON r.id = d.release_id
                 LEFT JOIN film.sammlung s ON s.release_id = r.id
                GROUP BY fi.id, fi.titel, fi.originaltitel, fi.jahr,
                         fi.poster_pfad, fi.tmdb_id""")
        meine = cur.fetchall()

    nach_schluessel: dict[str, list] = {}
    for f in meine:
        for name in (f["titel"], f["originaltitel"]):
            if name:
                nach_schluessel.setdefault(_flach(name), []).append(f)

    nach_tmdb = {f["tmdb_id"]: f for f in meine if f["tmdb_id"]}
    getroffen, nur_rip = set(), []
    for rip in rips:
        # 1. TMDB-ID -- eindeutig, deckt praktisch alles ab
        treffer = nach_tmdb.get(rip.get("tmdb_id")) if rip.get("tmdb_id") else None
        if treffer:
            getroffen.add(str(treffer["id"]))
            rip["film_id"] = str(treffer["id"])
            continue
        # 2. Rueckweg ueber den Titel fuer Eintraege ohne ID
        kandidaten = nach_schluessel.get(rip["schluessel"], [])
        if not kandidaten:
            # Rip-Namen sind oft gekuerzt ("2 FAST 2 FURIOUS" vs "2 Fast 2 Furious")
            # Nur als Anfang, nicht irgendwo mittendrin: "ALIEN" darf nicht
            # "ALIENS VS PREDATOR" treffen, "HERRDERRINGE" aber schon die
            # "HERRDERRINGEDIEGEFAEHRTEN".
            rs = rip["schluessel"]
            kandidaten = [f for k, gruppe in nach_schluessel.items()
                          for f in gruppe
                          if len(rs) >= 8 and len(k) >= 8
                          and (k.startswith(rs) or rs.startswith(k))]
        if kandidaten:
            getroffen.add(str(kandidaten[0]["id"]))
            rip["film_id"] = str(kandidaten[0]["id"])
            rip["treffer"] = kandidaten[0]["titel"]
        else:
            nur_rip.append(rip)

    nicht_gerippt = [
        {"film_id": str(f["id"]), "titel": f["titel"], "jahr": f["jahr"],
         "poster_pfad": f["poster_pfad"], "hat_uhd": f["hat_uhd"],
         "bestaetigt": f["bestaetigt"]}
        for f in meine if str(f["id"]) not in getroffen]
    nicht_gerippt.sort(key=lambda x: (x["titel"] or "").upper())

    # Kryptische Disc-Labels ("2F2F", "BALR") lassen sich nicht zuordnen --
    # ehrlich ausweisen statt sie unter "fehlt" zu mischen.
    ohne_id = [r for r in rips if not r.get("tmdb_id")]
    return {
        "rips": len(rips),
        "ohne_tmdb_id": len(ohne_id),
        "in_beiden": len(getroffen),
        "nicht_gerippt": nicht_gerippt,
        "nur_auf_platte": sorted(nur_rip, key=lambda x: x["titel"] or "")[:300],
        "raetselhaft": [],
        "quelle": JELLYFIN_URL or "kein Server hinterlegt",
        "pfad_da": bool(rips),
        "fehler": fehler,
    }


@app.get("/api/filmwand")
def filmwand(sortierung: str = "titel", nur: str = ""):
    """
    Alle Filme als Cover-Wand. Ein Eintrag je FILM, nicht je Huelle --
    wer "Der Herr der Ringe" sucht, will drei Kacheln sehen, nicht eine Box.

    Bewusst schmal gehalten: Poster, Titel, Jahr, Ort. Alles Weitere holt die
    Detailansicht nach, sonst schleppt die Startseite 434 Beschreibungen mit.
    """
    ordnung: dict = {}
    filter_ = {
        "uhd":       " AND d.medium = 'uhd'",
        "bd":        " AND d.medium = 'bd'",
        "box":       " AND film.filme_in_huelle(r.id) > 1",
        "ungeprueft": " AND s.id IS NULL",
    }.get(nur, "")

    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            f"""SELECT DISTINCT ON (coalesce(fi.id::text, r.id::text))
                       fi.id AS film_id, r.id AS release_id,
                       coalesce(fi.titel, r.produkttitel) AS titel,
                       fi.jahr, fi.poster_pfad, fi.tmdb_wertung, fi.genres,
                       d.medium::text, r.verpackung::text,
                       s.id IS NOT NULL AS bestaetigt,
                       film.filme_in_huelle(r.id) > 1 AS in_box,
                       st.wo
                  FROM film.release r
                  LEFT JOIN film.sammlung s ON s.release_id = r.id
                  LEFT JOIN film.disc d     ON d.release_id = r.id
                  LEFT JOIN film.fassung fa ON fa.disc_id = d.id
                  LEFT JOIN film.film fi    ON fi.id = fa.film_id
                  LEFT JOIN film.v_standort st ON st.sammlung_id = s.id
                 WHERE EXISTS (SELECT 1 FROM film.vorgang v WHERE v.release_id = r.id)
                       {filter_}
                 ORDER BY coalesce(fi.id::text, r.id::text), d.nr""")
        zeilen = cur.fetchall()
        if sortierung == "regal":
            # Reihenfolge wie im Regal: Zone, dann Platznummer. Das ist
            # genau die Ordnung, die "Sortierung übernehmen" geschrieben hat.
            cur.execute(
                """SELECT s.release_id, z.code, st.platz_nr
                     FROM film.sammlung s
                     JOIN film.zone z ON z.id = s.zone_id
                     LEFT JOIN film.v_standort st ON st.sammlung_id = s.id
                    WHERE s.nutzer_id = %s""", (NUTZER,))
            ordnung = {str(x["release_id"]): (x["code"], x["platz_nr"] or 0)
                       for x in cur.fetchall()}
    if sortierung == "regal":
        zeilen.sort(key=lambda x: ordnung.get(str(x["release_id"]), ("ZZ", 9999)))
        return zeilen
    schluessel = {
        "jahr": lambda x: (-(x["jahr"] or 0), x["titel"] or ""),
        "wertung": lambda x: (-(float(x["tmdb_wertung"] or 0)), x["titel"] or ""),
    }.get(sortierung, lambda x: (x["titel"] or "").upper()
          .translate(str.maketrans("ÄÖÜ", "AOU")))
    return sorted(zeilen, key=schluessel)


_JF = {"id": None, "index": None, "ts": 0.0}


def _jellyfin_index():
    """Index {tmdb/imdb -> Jellyfin-ItemId}, 5 Min gecacht. AnyProviderIdEquals
    filtert in dieser Jellyfin-Version nicht, also einmal alle Filme holen und
    selbst zuordnen (wie der Rip-Abgleich)."""
    if _JF["index"] is not None and (time.time() - _JF["ts"]) < 300:
        return _JF["index"]
    import urllib.parse
    import urllib.request
    frage = urllib.parse.urlencode({"IncludeItemTypes": "Movie", "Recursive": "true",
                                    "Fields": "ProviderIds", "Limit": "10000"})
    req = urllib.request.Request(
        f"{JELLYFIN_URL}/Items?{frage}",
        headers={"Authorization": f'MediaBrowser Token="{JELLYFIN_KEY}"'})
    with urllib.request.urlopen(req, timeout=20) as r:
        items = json.loads(r.read().decode()).get("Items", [])
    idx = {"tmdb": {}, "imdb": {}}
    for i in items:
        pid = i.get("ProviderIds") or {}
        t, im = pid.get("Tmdb"), pid.get("Imdb")
        if t and str(t) not in idx["tmdb"]:
            idx["tmdb"][str(t)] = i.get("Id")
        if im and im not in idx["imdb"]:
            idx["imdb"][im] = i.get("Id")
    _JF["index"], _JF["ts"] = idx, time.time()
    return idx


def _jellyfin_url_fuer(tmdb_id, imdb_id=None):
    """Jellyfin-Web-Link zur Film-Detailseite (dort dann Play). None, wenn der
    Film nicht in Jellyfin liegt oder der Server nicht erreichbar ist."""
    if not (JELLYFIN_URL and JELLYFIN_KEY) or not (tmdb_id or imdb_id):
        return None
    import urllib.request
    try:
        if not _JF["id"]:
            with urllib.request.urlopen(f"{JELLYFIN_URL}/System/Info/Public", timeout=5) as r:
                _JF["id"] = json.loads(r.read().decode()).get("Id")
        idx = _jellyfin_index()
        iid = (idx["tmdb"].get(str(tmdb_id)) if tmdb_id else None) \
            or (idx["imdb"].get(imdb_id) if imdb_id else None)
        if not iid:
            return None
        sid = _JF["id"] or ""
        return f"{JELLYFIN_URL}/web/#/details?id={iid}" + (f"&serverId={sid}" if sid else "")
    except Exception:
        return None


@app.get("/api/box/{rid}")
def box_detail(rid: str):
    """Detailseite einer Box: Boxtitel, Platz, Cover und ALLE enthaltenen
    Filme mit Infos (Jahr, Regie, Genres, Beschreibung, Laufzeit, Poster)."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT r.produkttitel, r.verpackung::text AS verpackung,
                      (SELECT d.medium::text FROM film.disc d WHERE d.release_id=r.id
                        ORDER BY (d.medium='uhd') DESC LIMIT 1) AS medium
                 FROM film.release r WHERE r.id=%s""", (rid,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Box unbekannt")
        cur.execute("SELECT bild FROM film.regal_override WHERE nutzer_id=%s AND release_id=%s AND bild IS NOT NULL LIMIT 1",
                    (NUTZER, rid))
        bc = cur.fetchone()
        cover = bc["bild"] if bc else None
        wo, zone = _regal_position(cur, rid)
        cur.execute(
            """SELECT DISTINCT fi.id::text AS id, fi.titel, fi.jahr, fi.poster_pfad,
                      fi.beschreibung, fi.genres, fi.laufzeit_tmdb,
                      (SELECT string_agg(p.name, ', ' ORDER BY m.reihenfolge)
                         FROM film.mitwirkung m JOIN film.person p ON p.id=m.person_id
                        WHERE m.film_id=fi.id AND m.art='regie') AS regie
                 FROM film.disc d JOIN film.fassung fa ON fa.disc_id=d.id
                 JOIN film.film fi ON fi.id=fa.film_id
                WHERE d.release_id=%s ORDER BY fi.jahr""", (rid,))
        filme = cur.fetchall()
    return {"titel": r["produkttitel"], "medium": r["medium"], "verpackung": r["verpackung"],
            "wo": wo, "zone": zone, "cover": cover, "filme": filme}


@app.get("/api/film/{fid}/jellyfin")
def film_jellyfin(fid: str):
    """Jellyfin-Web-Link zum Abspielen -- vom Knopf auf der Detailseite geholt,
    damit ein langsamer/abwesender Jellyfin die Detailseite nicht ausbremst."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT tmdb_id, imdb_id FROM film.film WHERE id=%s", (fid,))
        f = cur.fetchone()
    if not f:
        raise HTTPException(404, "Film unbekannt")
    return {"url": _jellyfin_url_fuer(f.get("tmdb_id"), f.get("imdb_id"))}


def _regal_position(cur, release_id, plan_cache=None):
    """Position eines Releases GENAU wie im Regal-Home: Override > Scan >
    gepackter Plan. Gibt (wo, zone_code) oder (None, None). plan_cache spart
    doppelte _plan_bauen-Laeufe bei mehreren Huellen."""
    if not release_id:
        return (None, None)
    cur.execute(
        """SELECT z.standort, z.code, o.turm, o.ebene, o.fach
             FROM film.regal_override o JOIN film.zone z ON z.id=o.zone_id
            WHERE o.nutzer_id=%s AND o.release_id=%s AND o.turm IS NOT NULL LIMIT 1""",
        (NUTZER, release_id))
    r = cur.fetchone()
    if not r:
        cur.execute(
            """SELECT z.standort, z.code, rs.turm, rs.ebene, p.fach
                 FROM film.regal_scan_platz p JOIN film.regal_scan rs ON rs.id=p.scan_id
                 JOIN film.zone z ON z.id=rs.zone_id
                WHERE p.release_id=%s AND rs.status='erkannt' AND rs.turm IS NOT NULL
                ORDER BY rs.erkannt_am DESC LIMIT 1""", (release_id,))
        r = cur.fetchone()
    if r:
        return (f"{r['standort']} · Turm {r['turm']} · Ebene {r['ebene']} · Platz {r['fach']}", r["code"])
    # gepackter Plan der Zone
    cur.execute("""SELECT z.code FROM film.sammlung s JOIN film.zone z ON z.id=s.zone_id
                    WHERE s.release_id=%s AND s.nutzer_id=%s AND s.zone_id IS NOT NULL LIMIT 1""",
                (release_id, NUTZER))
    zr = cur.fetchone()
    if not zr:
        return (None, None)
    zone = zr["code"]
    plan = plan_cache.get(zone) if plan_cache is not None else None
    if plan is None:
        try:
            plan = _plan_bauen(cur, zone, "reihe_und_franchise", False, 0, 0)
        except Exception:
            return (None, zone)
        if plan_cache is not None:
            plan_cache[zone] = plan
    for e in plan.get("eintraege", []):
        if e.get("release_id") and str(e["release_id"]) == str(release_id):
            return (f"{plan['standort']} · {e.get('ort')}", zone)
    return (None, zone)


@app.get("/api/film/{fid}")
def film_detail(fid: str, release: str | None = None):
    """Alles zu einem Film: Huellen, Tonspuren, Platz im Regal, Besetzung.
    `release` = fuehrende Huelle (die im Regal angeklickte), damit Format/Platz
    zur geklickten Scheibe passen (Filme koennen in mehreren Huellen liegen)."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute(
            """SELECT fi.*, (SELECT string_agg(p.name, ', ' ORDER BY m.reihenfolge)
                               FROM film.mitwirkung m JOIN film.person p ON p.id=m.person_id
                              WHERE m.film_id=fi.id AND m.art='regie') AS regie,
                      (SELECT string_agg(p.name, ', ' ORDER BY m.reihenfolge)
                         FROM film.mitwirkung m JOIN film.person p ON p.id=m.person_id
                        WHERE m.film_id=fi.id AND m.art='schauspieler'
                          AND m.reihenfolge < 10) AS besetzung
                 FROM film.film fi WHERE fi.id = %s""", (fid,))
        f = cur.fetchone()
        if not f:
            raise HTTPException(404, "Film unbekannt")

        cur.execute(
            """SELECT r.id AS release_id, r.produkttitel, r.verpackung::text, r.ean,
                      r.label, r.anzahl_discs, d.nr AS disc_nr, d.medium::text,
                      fa.id AS fassung_id, fa.laufzeit_min, fa.aufloesung, fa.hdr,
                      s.id IS NOT NULL AS bestaetigt,
                      st.wo, st.zone, nb.davor, nb.danach,
                      film.filme_in_huelle(r.id) AS filme_in_huelle,
                      (SELECT string_agg(t.sprache || coalesce(' ' || t.codec,'')
                                         || coalesce(' ' || t.kanaele,''), ' · ')
                         FROM film.tonspur t WHERE t.fassung_id = fa.id) AS ton,
                      (SELECT f2.pfad FROM film.foto f2
                         JOIN film.vorgang v ON v.id = f2.vorgang_id
                        WHERE v.release_id = r.id ORDER BY f2.nr LIMIT 1) AS foto,
                      -- Alles, was die Karte im Entwurf zeigt:
                      (SELECT string_agg(u.sprache || coalesce(' (' || u.art || ')',''), ', ')
                         FROM film.untertitel u WHERE u.fassung_id = fa.id) AS untertitel,
                      (SELECT count(*) FROM film.extra e WHERE e.release_id = r.id) AS extras_n,
                      (SELECT string_agg(e.bezeichnung, ', ')
                         FROM film.extra e WHERE e.release_id = r.id) AS extras,
                      (SELECT count(*) FROM film.foto f3
                         JOIN film.vorgang v2 ON v2.id = f3.vorgang_id
                        WHERE v2.release_id = r.id) AS fotos_n,
                      (SELECT string_agg(DISTINCT f4.rolle::text, ', ')
                         FROM film.foto f4 JOIN film.vorgang v3 ON v3.id = f4.vorgang_id
                        WHERE v3.release_id = r.id) AS foto_rollen,
                      (SELECT min(v4.erstellt_am) FROM film.vorgang v4
                        WHERE v4.release_id = r.id) AS erfasst_am,
                      (SELECT a.modell FROM film.auswertung a
                         JOIN film.vorgang v5 ON v5.id = a.vorgang_id
                        WHERE v5.release_id = r.id ORDER BY a.erstellt_am DESC LIMIT 1) AS modell,
                      r.quelle::text AS quelle,
                      (SELECT json_agg(json_build_object(
                                'sprache', t2.sprache, 'codec', t2.codec,
                                'kanaele', t2.kanaele, 'objektbasiert', t2.objektbasiert,
                                'verlustfrei', t2.verlustfrei, 'strittig', t2.strittig,
                                'notiz', t2.notiz, 'quelle', t2.quelle::text)
                              ORDER BY t2.sprache)
                         FROM film.tonspur t2 WHERE t2.fassung_id = fa.id) AS tonspuren,
                      (SELECT b.belegt FROM film.v_zone_belegung b
                        WHERE b.zone_id = (SELECT zone_id FROM film.sammlung s2
                                            WHERE s2.release_id = r.id)) AS zone_belegt,
                      (SELECT b.plaetze FROM film.v_zone_belegung b
                        WHERE b.zone_id = (SELECT zone_id FROM film.sammlung s2
                                            WHERE s2.release_id = r.id)) AS zone_plaetze
                 FROM film.fassung fa
                 JOIN film.disc d ON d.id = fa.disc_id
                 JOIN film.release r ON r.id = d.release_id
                 LEFT JOIN film.sammlung s ON s.release_id = r.id
                 LEFT JOIN film.v_standort st ON st.sammlung_id = s.id
                 LEFT JOIN film.v_nachbarn nb ON nb.sammlung_id = s.id
                WHERE fa.film_id = %s
                ORDER BY d.medium DESC, d.nr""", (fid,))
        huellen = cur.fetchall()

        # Platz GENAU wie im Regal-Home (Override > Scan > gepackter Plan) statt
        # der alten v_standort-Felder -- sonst weicht der Detail-Platz vom Regal ab.
        _pc = {}
        for h in huellen:
            wo, zone = _regal_position(cur, h["release_id"], _pc)
            if wo:
                h["wo"] = wo
                if zone:
                    h["zone"] = zone

        # Die im Regal angeklickte Huelle nach vorne holen -- ein Film kann in
        # mehreren Huellen liegen (verschiedene Zonen/Editionen).
        if release:
            huellen.sort(key=lambda h: str(h.get("release_id")) != str(release))

        cur.execute(
            """SELECT l.titel, l.jahr, l.poster, l.habe_ich,
                      (SELECT fi.id::text FROM film.film fi
                        WHERE fi.tmdb_id = l.tmdb_id LIMIT 1) AS film_id
                 FROM film.v_luecken l
                WHERE l.reihe_id = %s ORDER BY l.jahr""", (f["reihe_id"],)) if f.get("reihe_id") else None
        reihe = cur.fetchall() if f.get("reihe_id") else []

        # Sitzt der Film in einer BOX (Huelle mit mehreren Filmen)? Dann alle
        # Filme dieser Box liefern -- fuer die Trilogie-/Box-Ansicht im Detail.
        cur.execute(
            """SELECT DISTINCT fi.id::text AS id, fi.titel, fi.jahr,
                      fi.poster_pfad, fi.beschreibung
                 FROM film.release r
                 JOIN film.disc d ON d.release_id = r.id
                 JOIN film.fassung fa ON fa.disc_id = d.id
                 JOIN film.film fi ON fi.id = fa.film_id
                WHERE r.id IN (SELECT d2.release_id FROM film.disc d2
                                 JOIN film.fassung fa2 ON fa2.disc_id = d2.id
                                WHERE fa2.film_id = %s)
                  AND film.filme_in_huelle(r.id) > 1
                ORDER BY fi.jahr""", (fid,))
        box_filme = cur.fetchall()
    return {"film": f, "huellen": huellen, "reihe": reihe, "box_filme": box_filme}


@app.get("/api/suche")
def suche(q: str = "", limit: int = 40):
    """Titel, Originaltitel, Regie, Besetzung, Genre, Reihe und EAN."""
    with pool.connection() as con, con.cursor() as cur:
        # Gesucht wird ueber ALLES, was gescannt wurde. Marco hat Twister
        # fotografiert -- fuer ihn ist der Film da, auch wenn die Huelle noch
        # in der Pruefliste haengt. Bestaetigte zuerst, der Rest gekennzeichnet.
        if not q.strip():
            cur.execute(
                """SELECT * FROM film.v_suche_alle WHERE nutzer_id=%s
                    ORDER BY bestaetigt DESC, titel NULLS LAST LIMIT %s""",
                (NUTZER, limit),
            )
        else:
            m = f"%{q.strip()}%"
            cur.execute(
                """SELECT * FROM film.v_suche_alle
                    WHERE nutzer_id = %(u)s AND (
                          titel ILIKE %(m)s OR produkttitel ILIKE %(m)s
                       OR regie ILIKE %(m)s OR besetzung ILIKE %(m)s
                       OR reihe ILIKE %(m)s OR ean = %(q)s
                       OR array_to_string(genres, ' ') ILIKE %(m)s
                       OR EXISTS (SELECT 1 FROM film.mitwirkung mi
                                    JOIN film.person pe ON pe.id = mi.person_id
                                   WHERE mi.film_id = v_suche_alle.film_id
                                     AND pe.name ILIKE %(m)s))
                    ORDER BY bestaetigt DESC, titel NULLS LAST LIMIT %(l)s""",
                {"u": NUTZER, "m": m, "q": q.strip(), "l": limit},
            )
        return cur.fetchall()


@app.get("/cert.crt")
def zertifikat():
    """Zum Installieren aufs iPhone -- danach erlaubt iOS den Live-Sucher."""
    # Installiert wird die CA, nicht das Server-Zertifikat.
    p = Path("/tls/ca.crt")
    if not p.exists():
        raise HTTPException(404, "kein Zertifikat hinterlegt")
    return FileResponse(p, media_type="application/x-x509-ca-cert",
                        filename="Filmsammlung-CA.crt")


@app.get("/wer")
def wer(request: Request):
    """Diagnose: sagt dem Handy, mit welcher Adresse es hier ankommt."""
    return {
        "deine_ip": request.headers.get("x-real-ip") or (request.client.host if request.client else "?"),
        "server": request.url.hostname,
        "protokoll": request.url.scheme,
        "ok": True,
    }


@app.get("/gesund")
def gesund():
    try:
        with pool.connection() as con, con.cursor() as cur:
            cur.execute("SELECT 1")
        return {"ok": True}
    except Exception as e:
        return JSONResponse({"ok": False, "fehler": str(e)}, status_code=503)


_AUFL = {"uhd": "2160p", "bd": "1080p", "dvd": "576p"}


def _rip_anwenden(cur, fid, medium, rip_med, info):
    """Rip-Ergebnis in DB schreiben. Aufloesung kommt aus dem MEDIUM (eine
    UHD-Scheibe ist 2160p, egal was gerippt wurde). HDR nur uebernehmen, wenn
    der Rip vom selben Medium stammt -- ein Blu-ray-Ersatzrip darf einer
    UHD-Fassung kein SDR aufdruecken."""
    fid = str(fid)
    cur.execute("DELETE FROM film.tonspur WHERE fassung_id = %s", (fid,))
    for sp in info["tonspuren"]:
        cur.execute("""INSERT INTO film.tonspur
             (fassung_id, sprache, codec, kanaele, objektbasiert, verlustfrei, quelle, notiz)
           VALUES (%s,%s,%s,%s,%s,%s,'rip',%s)""",
            (fid, sp["sprache"], sp["codec"], sp["kanaele"],
             sp["objektbasiert"], sp["verlustfrei"], sp["notiz"]))
    cur.execute("DELETE FROM film.untertitel WHERE fassung_id = %s", (fid,))
    for u in info["untertitel"]:
        cur.execute("INSERT INTO film.untertitel (fassung_id, sprache, art)"
                    " VALUES (%s,%s,%s)", (fid, u["sprache"], u["art"]))
    aufl = _AUFL.get(medium) or info["aufloesung"]
    if rip_med == medium:
        cur.execute("""UPDATE film.fassung SET aufloesung=%s, hdr=%s,
                         laufzeit_min=COALESCE(%s, laufzeit_min), quelle='rip'
                        WHERE id=%s""", (aufl, info["hdr"], info["laufzeit_min"], fid))
    else:
        cur.execute("""UPDATE film.fassung SET aufloesung=%s,
                         laufzeit_min=COALESCE(%s, laufzeit_min), quelle='rip'
                        WHERE id=%s""", (aufl, info["laufzeit_min"], fid))


# PWA zuletzt einhaengen, damit /api/* Vorrang hat
@app.post("/api/fassung/{fid}/rip")
def rip_einlesen(fid: str):
    """Eine Fassung aus dem Rip einlesen: Ton, Untertitel, HDR, Laufzeit.
    Aufloesung kommt aus dem Medium (UHD=2160p, BD=1080p), nicht aus der
    Datei -- so zeigt eine UHD-Scheibe nie faelschlich 1080p."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("""SELECT fi.titel, fi.originaltitel, d.medium
                         FROM film.fassung fa
                         JOIN film.film fi ON fi.id = fa.film_id
                         JOIN film.disc d ON d.id = fa.disc_id
                        WHERE fa.id = %s""", (fid,))
        row = cur.fetchone()
    if not row:
        raise HTTPException(404, "Fassung unbekannt")
    treffer = rip.finde_rip(str(JELLYFIN_PFAD),
                            [row["titel"], row["originaltitel"]], _flach, row["medium"])
    if not treffer:
        raise HTTPException(404, f"Kein Rip fuer \u201e{row['titel']}\u201c gefunden")
    mkv, rip_med = treffer
    info = rip.analyse(mkv)
    with pool.connection() as con, con.cursor() as cur:
        _rip_anwenden(cur, fid, row["medium"], rip_med, info)
    import os as _os
    return {"datei": _os.path.basename(mkv), "medium_rip": rip_med,
            "aufloesung": _AUFL.get(row["medium"]), "hdr": info["hdr"],
            "anzahl": len(info["tonspuren"]), "spuren": info["tonspuren"],
            "untertitel": info["untertitel"]}


@app.post("/api/rips_einlesen")
def rips_einlesen(nur_fehlende: bool = True):
    """Alle Fassungen mit Rip einlesen. nur_fehlende=True ueberspringt die,
    die schon Rip-Tonspuren haben."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("""SELECT fa.id, fi.titel, fi.originaltitel, d.medium,
                              bool_or(t.quelle = 'rip') AS hat_rip
                         FROM film.fassung fa
                         JOIN film.film fi ON fi.id = fa.film_id
                         JOIN film.disc d ON d.id = fa.disc_id
                         LEFT JOIN film.tonspur t ON t.fassung_id = fa.id
                        GROUP BY fa.id, fi.titel, fi.originaltitel, d.medium""")
        fassungen = cur.fetchall()
    gefuellt, uebersprungen, kein_rip = [], 0, []
    for f in fassungen:
        if nur_fehlende and f["hat_rip"]:
            uebersprungen += 1
            continue
        treffer = rip.finde_rip(str(JELLYFIN_PFAD),
                                [f["titel"], f["originaltitel"]], _flach, f["medium"])
        if not treffer:
            kein_rip.append(f["titel"])
            continue
        mkv, rip_med = treffer
        try:
            info = rip.analyse(mkv)
        except Exception as e:
            print(f"[rip] {f['titel']}: {type(e).__name__}")
            continue
        with pool.connection() as con, con.cursor() as cur:
            _rip_anwenden(cur, f["id"], f["medium"], rip_med, info)
        gefuellt.append(f["titel"])
    return {"gefuellt": gefuellt, "anzahl_gefuellt": len(gefuellt),
            "uebersprungen": uebersprungen, "kein_rip": kein_rip}


@app.post("/api/release/{rid}/rip")
def rip_release(rid: str):
    """Alle Fassungen eines Releases einlesen (Knopf auf der Detailkarte)."""
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("""SELECT fa.id, fi.titel, fi.originaltitel, d.medium
                         FROM film.fassung fa
                         JOIN film.film fi ON fi.id = fa.film_id
                         JOIN film.disc d ON d.id = fa.disc_id
                        WHERE d.release_id = %s""", (rid,))
        fassungen = cur.fetchall()
    if not fassungen:
        raise HTTPException(404, "Release ohne Fassung")
    gefunden = []
    for f in fassungen:
        treffer = rip.finde_rip(str(JELLYFIN_PFAD),
                                [f["titel"], f["originaltitel"]], _flach, f["medium"])
        if not treffer:
            continue
        mkv, rip_med = treffer
        info = rip.analyse(mkv)
        with pool.connection() as con, con.cursor() as cur:
            _rip_anwenden(cur, f["id"], f["medium"], rip_med, info)
        gefunden.append({"medium": f["medium"], "medium_rip": rip_med,
                         "aufloesung": _AUFL.get(f["medium"]),
                         "spuren": len(info["tonspuren"])})
    return {"gefunden": len(gefunden), "fassungen": gefunden}


def _rip_scheduler():
    """Naechtlicher Auto-Scan (Marco 2026-08-13): 07:00 alle Fassungen mit
    Rip einlesen, die noch keine Rip-Daten haben. Faengt neu gerippte oder
    neu katalogisierte Filme automatisch ein -- der Knopf auf der Karte ist
    nur der manuelle Fallback."""
    while True:
        time.sleep(_naechste_uhrzeit(7))
        try:
            print("[rip] naechtlicher Auto-Scan startet")
            r = rips_einlesen(nur_fehlende=True)
            print(f"[rip] Auto-Scan fertig: {r['anzahl_gefuellt']} gefuellt")
        except Exception as e:
            print(f"[rip] Auto-Scan-Fehler: {type(e).__name__}: {e}")


@app.get("/api/regal")
def regal():
    """Physisches Regal. Grundlage ist der gepackte Plan (_plan_bauen), ABER:
    fuer jeden Halter MIT Foto (film.regal_scan) ist der Scan der Master -- er
    zeigt, was wirklich drinsteht. Die uebrigen (nicht gepinnten) Filme fliessen
    um die gescannten Halter herum. Plan/PDF ist nur Sortierhilfe."""
    import re as _re
    prio = {"W1": 0, "S1": 1, "M1": 2, "W2": 3, "K1": 4, "K2": 5}
    with pool.connection() as con, con.cursor() as cur:
        cur.execute("SELECT id::text AS zid, code, name, standort FROM film.zone WHERE nutzer_id=%s", (NUTZER,))
        zmeta = sorted(cur.fetchall(), key=lambda z: prio.get(z["code"], 99))
        cur.execute("""SELECT DISTINCT ON (d.release_id) d.release_id, fa.film_id
                         FROM film.disc d JOIN film.fassung fa ON fa.disc_id = d.id
                        WHERE fa.film_id IS NOT NULL
                        ORDER BY d.release_id, fa.id""")
        relfilm = {str(r["release_id"]): str(r["film_id"]) for r in cur.fetchall()}
        # Regal-Thumbnails KLEIN halten: die ~380 Kacheln luden bisher w780-Poster
        # (je ~3-4 MB dekodiert) → Safari killt die Seite wegen Speicher. w154
        # reicht fuers 20px-Thumbnail (Hover holt sich eine groessere Variante).
        def _klein(url):
            return _re.sub(r"/t/p/(w\d+|original)/", "/t/p/w154/", url) if url and "/t/p/" in url else url
        cur.execute("SELECT id, poster_pfad FROM film.film WHERE poster_pfad IS NOT NULL")
        filmposter = {str(r["id"]): _klein(r["poster_pfad"]) for r in cur.fetchall()}
        # Globale Titel-/Jahr-/Medium-Info je Release (ZONENUEBERGREIFEND) --
        # noetig, damit ein aus einer anderen Zone GEPINNTER Film (Override) im
        # Regal korrekt mit Titel/Cover erscheint statt als "leer".
        cur.execute(
            """SELECT r.id::text AS rid,
                      coalesce((SELECT fi.titel FROM film.disc d
                                  JOIN film.fassung fa ON fa.disc_id=d.id
                                  JOIN film.film fi ON fi.id=fa.film_id
                                 WHERE d.release_id=r.id LIMIT 1), r.produkttitel) AS titel,
                      (SELECT fi.jahr FROM film.disc d
                         JOIN film.fassung fa ON fa.disc_id=d.id
                         JOIN film.film fi ON fi.id=fa.film_id
                        WHERE d.release_id=r.id LIMIT 1) AS jahr,
                      (SELECT d.medium FROM film.disc d WHERE d.release_id=r.id
                        ORDER BY (d.medium='uhd') DESC LIMIT 1) AS medium
                 FROM film.sammlung s JOIN film.release r ON r.id=s.release_id
                WHERE s.nutzer_id=%s""", (NUTZER,))
        relinfo = {r["rid"]: r for r in cur.fetchall()}
        cur.execute(
            """SELECT DISTINCT ON (v.release_id) v.release_id, f.pfad
                 FROM film.foto f JOIN film.vorgang v ON v.id = f.vorgang_id
                WHERE v.release_id IS NOT NULL
                ORDER BY v.release_id, (f.rolle = 'vorderseite') DESC, f.nr""")
        relfoto = {str(r["release_id"]): r["pfad"] for r in cur.fetchall()}

        # Scans: je (Zone, Turm, Ebene) der neueste -- Master fuer diesen Halter.
        cur.execute("""SELECT DISTINCT ON (zone_id, turm, ebene)
                              id::text AS sid, zone_id::text AS zid, turm, ebene
                         FROM film.regal_scan
                        WHERE status='erkannt' AND turm IS NOT NULL AND ebene IS NOT NULL
                        ORDER BY zone_id, turm, ebene, erkannt_am DESC""")
        scanrows = cur.fetchall()
        scancell = {(s["zid"], s["turm"], s["ebene"]): s["sid"] for s in scanrows}
        scanplatz, pinned = {}, set()
        if scanrows:
            cur.execute("""SELECT scan_id::text AS sid, fach, titel_erkannt,
                                  release_id::text AS rid
                             FROM film.regal_scan_platz
                            WHERE scan_id = ANY(%s)""", ([s["sid"] for s in scanrows],))
            for p in cur.fetchall():
                scanplatz.setdefault(p["sid"], {})[p["fach"]] = p
                if p["rid"]:
                    pinned.add(p["rid"])

        # Manuelle Overrides (Bearbeitungsmodus) -- gewinnen ueber Scan UND Plan.
        cur.execute("""SELECT zone_id::text AS zid, turm, ebene, fach,
                              release_id::text AS rid, label, leer, bild, einschub
                         FROM film.regal_override WHERE nutzer_id=%s""", (NUTZER,))
        override = {}
        for o in cur.fetchall():
            override[(o["zid"], o["turm"], o["ebene"], o["fach"])] = o
            if o["rid"]:
                pinned.add(o["rid"])

        def _fmt(med):
            med = (med or "").lower()
            return "uhd" if ("uhd" in med or med == "u") else ("bd" if "bd" in med else ("dvd" if "dvd" in med else ""))

        def _slot_film(e, fach):
            rid = str(e.get("release_id")) if e.get("release_id") else None
            fid = relfilm.get(rid) if rid else None
            bild = (filmposter.get(fid) if fid else None) or (("/fotos/" + relfoto[rid]) if rid and rid in relfoto else None)
            return {"fach": fach, "titel": e.get("titel"), "jahr": e.get("jahr"),
                    "format": _fmt(e.get("medium")), "release_id": rid,
                    "film_id": fid, "bild": bild, "box": bool(e.get("in_box"))}

        def _slot_gap(e, fach):
            return {"fach": fach, "reserve": True,
                    "luft": bool(e.get("block")) or bool(e.get("fehlt")),
                    "block": (e.get("titel") if e.get("fehlt") else None) or e.get("block")}

        def _slot_pin(rid, fach, info):
            if rid in info:
                return {**info[rid], "fach": fach}
            fid = relfilm.get(rid)
            bild = (filmposter.get(fid) if fid else None) or (("/fotos/" + relfoto[rid]) if rid in relfoto else None)
            ri = relinfo.get(rid)   # zonenuebergreifender Fallback (z. B. gepinnter W2-Film in W1)
            return {"fach": fach,
                    "titel": ri["titel"] if ri else None,
                    "jahr": ri["jahr"] if ri else None,
                    "format": _fmt(ri["medium"]) if ri else "",
                    "release_id": rid, "film_id": fid, "bild": bild, "box": False}

        def _slot_ovr(o, fach, info):
            if o["rid"]:
                slot = _slot_pin(o["rid"], fach, info)
                if o.get("bild"):
                    slot["bild"] = o["bild"]   # eigenes Cover (z. B. Box-Packshot)
                return slot
            if o.get("bild") and o["label"]:
                # Manueller Eintrag mit Cover (z. B. Box ohne Katalog-Release).
                return {"fach": fach, "titel": o["label"], "jahr": None, "format": "",
                        "release_id": None, "film_id": None, "bild": o["bild"], "box": True}
            if o["label"]:
                return {"fach": fach, "reserve": True, "luft": True, "block": o["label"]}
            return {"fach": fach, "reserve": True}   # leer

        # Individuelle Turm-Namen (Bearbeitungsmodus)
        cur.execute("""SELECT z.code AS zone, tn.turm, tn.name
                         FROM film.regal_turm tn JOIN film.zone z ON z.id=tn.zone_id
                        WHERE tn.nutzer_id=%s""", (NUTZER,))
        turmname = {(r["zone"], r["turm"]): r["name"] for r in cur.fetchall()}

        # Hoechster WIRKLICH definierter Turm je Zone -- Grenze zwischen
        # "steht so im Wohnzimmer" und "hat sich der Plan dazugedacht".
        # Zonen ohne Halter (z. B. W2) haben keine Grenze und bleiben ungefiltert.
        cur.execute("""SELECT zone_id::text AS zid, max(coalesce(turm, 1)) AS maxturm
                         FROM film.halter GROUP BY zone_id""")
        turm_max = {r["zid"]: r["maxturm"] for r in cur.fetchall()}

        zonen = []
        for zm in zmeta:
            zid = zm["zid"]
            try:
                # alle_faecher=True: auch leere/neue definierte Halter zeigen,
                # damit hinzugefuegte Tuerme/Module sichtbar sind.
                d = _plan_bauen(cur, zm["code"], "reihe_und_franchise", False, 0, 0, True)
            except Exception as ex:
                print(f"[regal] {zm['code']}: {type(ex).__name__}: {ex}")
                continue
            cells, stream = [], []
            for i, e in enumerate(d.get("eintraege", [])):
                ort = e.get("ort") or ""
                m = _re.match(r"Turm (\d+) . Ebene (\d+) . Platz (\d+)", ort)
                if m:
                    cell = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
                else:
                    # Zonen ohne Turm ("Halter N . Fach P") -> Turm 1, Ebene=Halter.
                    m2 = _re.match(r"Halter (\d+) . Fach (\d+)", ort)
                    cell = ((1, int(m2.group(1)), int(m2.group(2))) if m2
                            else (1, 1, e.get("pos") or (i + 1)))
                cells.append(cell)
                stream.append(e)
            info = {str(e["release_id"]): _slot_film(e, None)
                    for e in stream if e.get("release_id")}

            belegt, order = {}, []
            def _put(t, ek, slot):
                if t not in belegt:
                    belegt[t] = {}; order.append(t)
                belegt[t].setdefault(ek, []).append(slot)

            scanned_here = {(t, ek) for (z, t, ek) in scancell if z == zid}

            # 1) Gescannte Halter direkt aus dem Foto (Master). Ein Halter hat
            #    eine FESTE Fach-Zahl -- die KI zaehlt unzuverlaessig (mal 6,
            #    mal 9), also rendern wir immer genau kap Faecher und fuellen
            #    aus dem Scan. Manuelle Overrides gewinnen pro Platz.
            kap = d.get("je_modul") or 8
            LEERWORTE = {"leer", "frei", "-", "—", ""}
            for (t, ek) in scanned_here:
                sp = scanplatz.get(scancell[(zid, t, ek)], {})
                # Basis: kap Slots aus dem Scan
                slots = []
                for fk in range(1, kap + 1):
                    p = sp.get(fk)
                    tit = ((p["titel_erkannt"] if p else "") or "").strip()
                    if p and p["rid"]:
                        slots.append(_slot_pin(p["rid"], fk, info))
                    elif tit and tit.lower() not in LEERWORTE:
                        slots.append({"fach": fk, "titel": p["titel_erkannt"], "format": "",
                                      "release_id": None, "film_id": None, "bild": None,
                                      "box": False, "unsicher": True})
                    else:
                        slots.append({"fach": fk, "reserve": True})
                ovs = {f: override[(zid, t, ek, f)] for (z, tt, ee, f) in override
                       if z == zid and tt == t and ee == ek}
                # a) Absolut ersetzen (fester Platz): Film, Leer, Cover-Eintrag und
                #    Label-Reservierungen OHNE Einschub-Flag (z. B. aus dem
                #    Verschiebe-Modus, wo die Reihenfolge schon fix ist).
                for f, o in ovs.items():
                    einschub = bool(o["label"]) and not o["rid"] and not o["leer"] \
                        and not o.get("bild") and bool(o.get("einschub"))
                    if not einschub and 1 <= f <= len(slots):
                        slots[f - 1] = _slot_ovr(o, f, info)
                # b) NUR echte Einschub-Reservierungen schieben den Rest weiter;
                #    ein leerer Platz am Ende faengt es auf.
                inserts = sorted([(f, o) for f, o in ovs.items()
                                  if o["label"] and not o["rid"] and not o["leer"]
                                  and not o.get("bild") and o.get("einschub")],
                                 key=lambda x: x[0])
                for f, o in inserts:
                    idx = max(0, min(f - 1, len(slots)))
                    slots.insert(idx, {"reserve": True, "luft": True, "block": o["label"]})
                    drop = next((j for j in range(len(slots) - 1, idx, -1)
                                 if slots[j].get("reserve")), len(slots) - 1)
                    slots.pop(drop)
                for i2, s in enumerate(slots[:kap], start=1):
                    s = {**s, "fach": i2}
                    _put(t, ek, s)

            # 2) Rest (nicht gepinnte Filme + Luecken) in die NICHT gescannten
            #    Zellen -- Overrides gewinnen auch hier pro Platz.
            rest = [e for e in stream
                    if not (e.get("release_id") and str(e["release_id"]) in pinned)]
            ri = 0
            for cell in cells:
                if cell is None:
                    continue
                t, ek, fk = cell
                if (t, ek) in scanned_here:
                    continue
                ov = override.get((zid, t, ek, fk))
                if ov:
                    _put(t, ek, _slot_ovr(ov, fk, info)); continue
                if ri >= len(rest):
                    _put(t, ek, {"fach": fk, "reserve": True}); continue
                e = rest[ri]; ri += 1
                if e.get("reserve") or e.get("fehlt") or not e.get("titel"):
                    _put(t, ek, _slot_gap(e, fk))
                else:
                    _put(t, ek, _slot_film(e, fk))
            # Ueberlauf: mehr Rest als freie Zellen (gescannte Halter mit Leerplaetzen).
            if ri < len(rest) and order:
                lt = max(order); le = max(belegt[lt])
                lf = max((s["fach"] for s in belegt[lt][le]), default=0)
                while ri < len(rest):
                    lf += 1
                    if lf > 8:
                        lf = 1; le += 1
                    if le > 3:
                        le = 1; lt += 1
                    e = rest[ri]; ri += 1
                    if e.get("reserve") or e.get("fehlt") or not e.get("titel"):
                        _put(lt, le, _slot_gap(e, lf))
                    else:
                        _put(lt, le, _slot_film(e, lf))

            # Der Plan kennt die Scans nicht und legt sich fuer seine eigene
            # Packung notfalls zusaetzliche Tuerme zurecht. Sind die am Ende
            # KOMPLETT leer und liegen hinter dem letzten wirklich definierten
            # Turm, sind es reine Vorschlaege -- die gehoeren nicht ins Regal,
            # sonst stehen da Geister-Tuerme, die es nicht gibt. Ein
            # vorgeschlagener Turm MIT Inhalt bleibt sichtbar: der zeigt an,
            # dass die Sammlung nicht mehr ins Regal passt.
            # "Leer" heisst: keine einzige Huelle. Reine Platzhalter (Reihen-
            # luecken, Block-Marker) zaehlen NICHT als Inhalt -- ein einzelner
            # herausgeschobener Lueckenmarker darf keinen ganzen Geister-Turm
            # am Leben halten.
            def _leer(t):
                return not any(s.get("titel") or s.get("release_id")
                               for ek in belegt[t] for s in belegt[t][ek])

            grenze = turm_max.get(zid)
            sichtbar = [t for t in sorted(order)
                        if grenze is None or t <= grenze or not _leer(t)]
            tlist = [{"turm": t, "name": turmname.get((zm["code"], t)),
                      "ebenen": [
                        {"ebene": ek, "faecher": sorted(belegt[t][ek], key=lambda s: s["fach"])}
                        for ek in sorted(belegt[t])]} for t in sichtbar]
            zonen.append({"code": zm["code"], "name": zm["name"],
                          "standort": zm["standort"], "tuerme": tlist})
    return {"zonen": zonen}


app.mount("/", StaticFiles(directory="static", html=True), name="pwa")
