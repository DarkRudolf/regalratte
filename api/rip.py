"""
Rip analysieren (ffprobe): Tonspuren + Bild (Auflösung, HDR, Laufzeit).

Die genaueste und rechtlich saubere Quelle -- es steht im Header der eigenen
Datei, nicht in einer Datenbank. Ein einziger ffprobe-Aufruf je Datei.
"""
from __future__ import annotations

import json
import os
import re
import subprocess

_LANG = {
    "ger": "de", "deu": "de", "de": "de", "german": "de",
    "eng": "en", "en": "en", "english": "en",
    "spa": "es", "es": "es", "fra": "fr", "fre": "fr", "fr": "fr",
    "ita": "it", "it": "it", "jpn": "ja", "ja": "ja",
    "hun": "hu", "hu": "hu", "rus": "ru", "ru": "ru",
    "nld": "nl", "dut": "nl", "nl": "nl", "pol": "pl", "pl": "pl",
    "por": "pt", "pt": "pt", "ces": "cs", "cze": "cs",
    "kor": "ko", "ko": "ko", "zho": "zh", "chi": "zh",
    "tur": "tr", "ara": "ar", "und": "und",
}


def _sprache(tags):
    raw = (tags.get("language") or "").strip().lower()
    return _LANG.get(raw, raw or "und")


def _kanaele(st):
    lay = (st.get("channel_layout") or "").lower()
    fest = {"mono": "1.0", "stereo": "2.0", "5.1": "5.1", "5.1(side)": "5.1",
            "6.1": "6.1", "7.1": "7.1", "7.1(wide)": "7.1", "7.1(wide-side)": "7.1"}
    if lay in fest:
        return fest[lay]
    n = st.get("channels")
    if not n:
        return None
    return {1: "1.0", 2: "2.0", 6: "5.1", 8: "7.1"}.get(n, f"{n}.0")


def _codec(st):
    c = (st.get("codec_name") or "").lower()
    prof = st.get("profile") or ""
    if c == "truehd":
        return "Dolby TrueHD", True
    if c == "eac3":
        return "Dolby Digital Plus", False
    if c == "ac3":
        return "Dolby Digital", False
    if c == "dts":
        if "MA" in prof:
            return "DTS-HD MA", True
        if "HRA" in prof or "HD HR" in prof:
            return "DTS-HD HR", False
        if "X" in prof:
            return "DTS:X", True
        return "DTS", False
    if c == "flac":
        return "FLAC", True
    if c.startswith("pcm"):
        return "PCM", True
    if c == "aac":
        return "AAC", False
    if c == "opus":
        return "Opus", False
    return (c.upper() or "?"), False


def _objektbasiert(st):
    blob = " ".join([st.get("profile") or "",
                     (st.get("tags") or {}).get("title") or ""]).lower()
    return any(k in blob for k in ("atmos", "dts:x", "dts-x", "dtsx", "auro"))


def _aufloesung(h):
    return {2160: "2160p", 1440: "1440p", 1080: "1080p", 720: "720p",
            576: "576p", 480: "480p"}.get(h) or (f"{h}p" if h else None)


def _hdr(v):
    ct = (v.get("color_transfer") or "").lower()
    s = set()
    if ct == "smpte2084":
        s.add("HDR10")
    elif ct in ("arib-std-b67",):
        s.add("HLG")
    for sd in v.get("side_data_list") or []:
        t = (sd.get("side_data_type") or "").lower()
        if "dolby vision" in t or "dovi" in t:
            s.add("Dolby Vision")
        if "2094" in t or "hdr10+" in t or ("dynamic" in t and "metadata" in t):
            s.add("HDR10+")
    return [x for x in ("HDR10", "HDR10+", "Dolby Vision", "HLG") if x in s]


def _ut_art(st):
    disp = st.get("disposition") or {}
    title = ((st.get("tags") or {}).get("title") or "").lower()
    if disp.get("hearing_impaired") or "sdh" in title or "hoergesch" in title \
       or "hörgesch" in title or "gehörlos" in title:
        return "sdh"
    if disp.get("forced") or "forced" in title or "erzwungen" in title:
        return "forced"
    return "normal"


def analyse(mkv: str) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "quiet", "-print_format", "json",
         "-show_format", "-show_streams", mkv],
        capture_output=True, text=True, timeout=180)
    daten = json.loads(out.stdout or "{}")
    streams = daten.get("streams", [])

    tonspuren = []
    for st in streams:
        if st.get("codec_type") != "audio":
            continue
        tags = st.get("tags") or {}
        codec, verlustfrei = _codec(st)
        tonspuren.append({
            "sprache": _sprache(tags), "codec": codec, "kanaele": _kanaele(st),
            "verlustfrei": verlustfrei, "objektbasiert": _objektbasiert(st),
            "notiz": tags.get("title") or None,
        })

    vids = [s for s in streams if s.get("codec_type") == "video"
            and (s.get("disposition") or {}).get("attached_pic", 0) != 1]
    v = max(vids, key=lambda s: (s.get("width") or 0)) if vids else None
    aufloesung = _aufloesung(v.get("height") or 0) if v else None
    hdr = _hdr(v) if v else []

    untertitel, gesehen = [], set()
    for st in streams:
        if st.get("codec_type") != "subtitle":
            continue
        tags = st.get("tags") or {}
        eintrag = (_sprache(tags), _ut_art(st))
        if eintrag not in gesehen:
            gesehen.add(eintrag)
            untertitel.append({"sprache": eintrag[0], "art": eintrag[1]})

    dur = (daten.get("format") or {}).get("duration")
    laufzeit = None
    try:
        m = int(round(float(dur) / 60)) if dur else None
        if m and 1 <= m <= 1200:
            laufzeit = m
    except Exception:
        pass

    return {"tonspuren": tonspuren, "untertitel": untertitel,
            "aufloesung": aufloesung, "hdr": hdr, "laufzeit_min": laufzeit}


def _ordner_titel(name: str) -> str:
    """Disc-Label-Ordnernamen bereinigen: fuehrende Auftragsnummer,
    Disc-/Qualitaets-Kennungen und Jahres-Suffix (mit/ohne Klammern) weg."""
    t = re.sub(r"^\d{6,}[_ -]+", "", name.strip())
    t = re.sub(r"[._]+", " ", t)
    t = re.sub(r"\s*\((\d{4})\)\s*$", "", t)
    t = re.sub(r"[\s]+\d{4}$", "", t)
    t = re.sub(r"\b(F\d|G\d+|D\d|DISC ?\d|CD\d|4K|UHD|BD|BLURAY|BLU RAY|"
               r"REMUX|EXTENDED|UNRATED|DC|SE|1080P|2160P|TITLE\d+)\b", " ", t, flags=re.I)
    return re.sub(r"\s{2,}", " ", t).strip(" -_")


def finde_rip(basis, namen, flach, medium=None):
    """Rip finden. `namen`: Liste von Kandidaten (Titel + Originaltitel).
    Sucht zuerst in der Bibliothek des eigenen Mediums, dann als Ersatz in
    den anderen (damit der Knopf auch was findet, wenn z. B. eine UHD nur als
    Blu-ray gerippt ist). Gibt (pfad, medium_des_rips) zurueck oder None."""
    if isinstance(namen, str):
        namen = [namen]
    ziele = {z for z in (flach(n) for n in namen if n) if z}
    if not ziele:
        return None
    LIB_MED = {"UHD": "uhd", "Blu-ray": "bd", "DVD": "dvd"}
    if medium == "uhd":
        libs = ["UHD", "Blu-ray", "DVD"]
    elif medium == "dvd":
        libs = ["DVD", "Blu-ray", "UHD"]
    else:
        libs = ["Blu-ray", "UHD", "DVD"]

    def passt(k):
        for z in ziele:
            if k == z:
                return True
            if len(k) >= 6 and len(z) >= 6 and (k.startswith(z) or z.startswith(k)):
                return True
        return False

    for lib in libs:
        p = os.path.join(basis, lib)
        if not os.path.isdir(p):
            continue
        for name in os.listdir(p):
            ordner = os.path.join(p, name)
            if not os.path.isdir(ordner):
                continue
            if passt(flach(_ordner_titel(name))):
                mkvs = [os.path.join(ordner, f) for f in os.listdir(ordner)
                        if f.lower().endswith((".mkv", ".m2ts", ".mp4"))]
                if mkvs:
                    return max(mkvs, key=lambda f: os.path.getsize(f)), LIB_MED[lib]
    return None
