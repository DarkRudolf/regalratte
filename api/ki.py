"""
KI-Provider-Abstraktion fuer Regalratte.

Ein einziger Einstieg: vision(bilder, prompt, cfg) -> Text. Egal ob Anthropic,
OpenAI, Google Gemini, ein lokales Ollama-Modell oder das Claude-CLI auf einem
Mac -- der Aufrufer sieht immer nur Bilder rein, Text raus.

Nur Standardbibliothek (urllib), damit das Modul ohne Extra-Abhaengigkeiten in
den api-Container passt. Der Container laeuft mit network_mode: host und kommt
darum direkt ins Internet.

cfg ist ein dict, so wie es aus den Einstellungen kommt (siehe cfg_fuer):
    {
      "zweck":     "cover" | "regal",
      "anbieter":  "anthropic" | "openai" | "google" | "ollama" | "mlx" | "mac-cli" | "keine",
      "modell":    "" (leer = sinnvoller Standard je Anbieter),
      "key":       "sk-..." (bei mac-cli/ollama egal, bei mlx optional),
      "ollama_url":"http://127.0.0.1:11434",
      "mlx_url":   "http://<mac>:8765",
    }

Jede KI-Aufgabe hat ihre EIGENE Einstellung (KI_ZWECKE) -- keine Black-Box:
welches Modell wofuer laeuft, steht im Einstellungs-Menue.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import urllib.request
from pathlib import Path

# Sinnvolle Standard-Modelle, wenn in den Einstellungen keins gesetzt ist.
# Lokale Standards gemessen an 100 echten Huellenfotos (Dez. 2026, Mac mini M4,
# 16 GB): Qwen3-VL-8B 86 % richtige Filme, Gemma 3 12B 73 %, Qwen2.5-VL-7B 52 %.
# Details: docs/bilderkennung.md.
STANDARD_MODELL = {
    "anthropic": "claude-sonnet-4-5",
    "openai": "gpt-4o",
    "google": "gemini-2.0-flash",
    "ollama": "qwen3-vl:8b",
    "mlx": "mlx-community/Qwen3-VL-8B-Instruct-4bit",
}

ANBIETER = [
    ("keine", "Keine KI (nur OCR + Textabgleich)"),
    ("mac-cli", "Mac-CLI (Claude-Abo auf dem Mac)"),
    ("anthropic", "Anthropic API (Claude)"),
    ("openai", "OpenAI API (GPT)"),
    ("google", "Google Gemini API"),
    ("ollama", "Ollama (lokal, kostenlos)"),
    ("mlx", "MLX-Server auf einem Mac (lokal, kostenlos)"),
]

# Aufgabe -> (Einstellung Anbieter, Einstellung Modell, Beschreibung).
# Leerer Regal-Anbieter heisst: wie beim Cover.
KI_ZWECKE = {
    "cover": ("ki_anbieter", "ki_modell", "Huelle erkennen (Cover-Fotos)"),
    "regal": ("ki_anbieter_regal", "ki_modell_regal", "Regalbrett lesen (Ruecken-Foto)"),
}

_KEY_FELD = {"anthropic": "ki_key_anthropic", "openai": "ki_key_openai",
             "google": "ki_key_google", "mlx": "ki_key_mlx"}


def cfg_fuer(zweck: str, einstellung) -> dict:
    """Provider-Konfiguration fuer eine Aufgabe bauen.

    einstellung(schluessel) -> Wert oder None (DB, sonst .env, sonst Default).
    Eine Aufgabe ohne eigenen Anbieter erbt Anbieter UND Modell vom Cover."""
    if zweck not in KI_ZWECKE:
        raise ValueError(f"unbekannter KI-Zweck: {zweck!r}")
    a_feld, m_feld, _ = KI_ZWECKE[zweck]
    anbieter = (einstellung(a_feld) or "").strip()
    modell = (einstellung(m_feld) or "").strip()
    if not anbieter and zweck != "cover":
        # "wie Huelle": Anbieter erben; ein eigenes Modell fuer diese Aufgabe gilt trotzdem.
        a_feld, m_feld, _ = KI_ZWECKE["cover"]
        anbieter = (einstellung(a_feld) or "").strip()
        modell = modell or (einstellung(m_feld) or "").strip()
    anbieter = anbieter or "mac-cli"
    key_feld = _KEY_FELD.get(anbieter)
    return {
        "zweck": zweck,
        "anbieter": anbieter,
        "modell": modell,
        "key": (einstellung(key_feld) or "") if key_feld else "",
        "ollama_url": einstellung("ollama_url") or "http://127.0.0.1:11434",
        "mlx_url": einstellung("mlx_url") or "http://127.0.0.1:8765",
    }


class KiFehler(RuntimeError):
    """Sauber gefasster Fehler, damit der Aufrufer eine lesbare Meldung hat."""


def _post(url: str, daten: dict, header: dict, timeout: int = 240) -> dict:
    roh = json.dumps(daten).encode()
    req = urllib.request.Request(url, data=roh, headers=header, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        leib = e.read().decode(errors="replace")[:500]
        raise KiFehler(f"HTTP {e.code}: {leib}") from None
    except Exception as e:  # noqa: BLE001
        raise KiFehler(f"{type(e).__name__}: {e}") from None


def _modell(cfg: dict) -> str:
    return (cfg.get("modell") or "").strip() or STANDARD_MODELL.get(cfg.get("anbieter"), "")


def _b64(bilder: list[bytes]) -> list[str]:
    return [base64.b64encode(b).decode() for b in bilder]


# --- die einzelnen Anbieter -------------------------------------------------

def _anthropic(bilder: list[bytes], prompt: str, cfg: dict) -> str:
    key = (cfg.get("key") or "").strip()
    if not key:
        raise KiFehler("Kein Anthropic-API-Key in den Einstellungen hinterlegt.")
    inhalt = [{"type": "image",
               "source": {"type": "base64", "media_type": "image/jpeg", "data": b}}
              for b in _b64(bilder)]
    inhalt.append({"type": "text", "text": prompt})
    antw = _post(
        "https://api.anthropic.com/v1/messages",
        {"model": _modell(cfg), "max_tokens": 1024,
         "messages": [{"role": "user", "content": inhalt}]},
        {"x-api-key": key, "anthropic-version": "2023-06-01",
         "content-type": "application/json"})
    teile = antw.get("content") or []
    return "".join(t.get("text", "") for t in teile if t.get("type") == "text").strip()


def _openai(bilder: list[bytes], prompt: str, cfg: dict) -> str:
    key = (cfg.get("key") or "").strip()
    if not key:
        raise KiFehler("Kein OpenAI-API-Key in den Einstellungen hinterlegt.")
    inhalt = [{"type": "image_url",
               "image_url": {"url": f"data:image/jpeg;base64,{b}"}}
              for b in _b64(bilder)]
    inhalt.append({"type": "text", "text": prompt})
    antw = _post(
        "https://api.openai.com/v1/chat/completions",
        {"model": _modell(cfg), "max_tokens": 1024,
         "messages": [{"role": "user", "content": inhalt}]},
        {"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    wahl = (antw.get("choices") or [{}])[0]
    return (wahl.get("message", {}).get("content") or "").strip()


def _google(bilder: list[bytes], prompt: str, cfg: dict) -> str:
    key = (cfg.get("key") or "").strip()
    if not key:
        raise KiFehler("Kein Google-API-Key in den Einstellungen hinterlegt.")
    teile = [{"inline_data": {"mime_type": "image/jpeg", "data": b}}
             for b in _b64(bilder)]
    teile.append({"text": prompt})
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{_modell(cfg)}:generateContent?key={key}")
    antw = _post(url, {"contents": [{"parts": teile}]},
                 {"Content-Type": "application/json"})
    kand = (antw.get("candidates") or [{}])[0]
    stuecke = kand.get("content", {}).get("parts") or []
    return "".join(s.get("text", "") for s in stuecke).strip()


def _ollama(bilder: list[bytes], prompt: str, cfg: dict) -> str:
    basis = (cfg.get("ollama_url") or "http://127.0.0.1:11434").rstrip("/")
    antw = _post(
        f"{basis}/api/chat",
        {"model": _modell(cfg), "stream": False,
         "messages": [{"role": "user", "content": prompt, "images": _b64(bilder)}]},
        {"Content-Type": "application/json"})
    return (antw.get("message", {}).get("content") or "").strip()


def _mlx(bilder: list[bytes], prompt: str, cfg: dict) -> str:
    """MLX-Server auf einem Apple-Silicon-Mac (`python -m mlx_vlm.server`),
    OpenAI-kompatible Schnittstelle. Das Modell laedt der Server beim ersten
    Aufruf selbst; ein optionaler Schluessel schuetzt den Port im LAN."""
    basis = (cfg.get("mlx_url") or "http://127.0.0.1:8765").rstrip("/")
    inhalt = [{"type": "text", "text": prompt}]
    inhalt += [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b}"}}
               for b in _b64(bilder)]
    header = {"Content-Type": "application/json"}
    key = (cfg.get("key") or "").strip()
    if key:
        header["Authorization"] = f"Bearer {key}"
    antw = _post(
        f"{basis}/v1/chat/completions",
        {"model": _modell(cfg), "max_tokens": 1024, "temperature": 0,
         "messages": [{"role": "user", "content": inhalt}]},
        header, timeout=600)   # erster Aufruf laedt das Modell (~6 GB)
    wahl = (antw.get("choices") or [{}])[0]
    return (wahl.get("message", {}).get("content") or "").strip()


def _mac_cli(bilder: list[bytes], prompt: str, cfg: dict) -> str:
    """Claude Code CLI auf einem Mac. Funktioniert nur dort, wo das Binary liegt
    und ein angemeldeter Benutzerkontext existiert -- im Container nicht."""
    claude = os.path.expanduser(cfg.get("cli_pfad") or "~/.local/bin/claude")
    if not Path(claude).exists():
        raise KiFehler("Claude-CLI nicht gefunden -- Mac-CLI laeuft nur auf dem Mac "
                       "mit installiertem Claude Code, nicht im Container.")
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        pfade = []
        for nr, b in enumerate(bilder):
            p = Path(tmp) / f"bild{nr}.jpg"
            p.write_bytes(b)
            pfade.append(str(p))
        frage = prompt.replace("{pfade}", " und ".join(pfade))
        frage = frage.replace("{pfad}", pfade[0] if pfade else "")
        p = subprocess.run([claude, "-p", frage, "--allowedTools", "Read"],
                           capture_output=True, timeout=300)
        if p.returncode != 0:
            raise KiFehler(p.stderr.decode()[:300])
        return p.stdout.decode().strip()


_ANBIETER = {
    "anthropic": _anthropic,
    "openai": _openai,
    "google": _google,
    "ollama": _ollama,
    "mlx": _mlx,
    "mac-cli": _mac_cli,
}


def vision(bilder: list[bytes], prompt: str, cfg: dict) -> str:
    """Ein oder mehrere Bilder + ein Prompt -> Antworttext des Modells.

    bilder: rohe JPEG-Bytes. cfg: siehe Modulkopf.
    """
    if cfg.get("zweck") not in KI_ZWECKE:
        # Keine Black-Box: jeder KI-Aufruf nennt seine Aufgabe und damit seine Einstellung.
        raise KiFehler(f"KI-Aufruf ohne bekannten Zweck ({cfg.get('zweck')!r}) -- cfg_fuer() benutzen.")
    anbieter = (cfg.get("anbieter") or "mac-cli").strip()
    fn = _ANBIETER.get(anbieter)
    if not fn:
        raise KiFehler(f"Unbekannter KI-Anbieter '{anbieter}'.")
    if not bilder:
        raise KiFehler("Keine Bilder uebergeben.")
    return fn(bilder, prompt, cfg)


def test_verbindung(cfg: dict) -> dict:
    """Kleiner Rauchtest fuer die Einstellungen: 16x16-JPEG + Mini-Prompt.
    Gibt {ok, modell, antwort} oder {ok:False, fehler} zurueck."""
    # 16x16 weisses JPEG (vollstaendig, mit Huffman-Tabellen). Das alte 1x1-Stueck war
    # unvollstaendig; Pillow im MLX-Server lehnte es mit 'broken data stream' ab.
    winzig = base64.b64decode(
        "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABALDA4MChAODQ4SERATGCgaGBYWGDEjJR0oOjM9"
        "PDkzODdASFxOQERXRTc4UG1RV19iZ2hnPk1xeXBkeFxlZ2P/2wBDARESEhgVGC8aGi9jQjhC"
        "Y2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2P/wAAR"
        "CAAQABADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAA"
        "AgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkK"
        "FhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWG"
        "h4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl"
        "5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREA"
        "AgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYk"
        "NOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOE"
        "hYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk"
        "5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD0CiiigD//2Q==")
    try:
        antw = vision([winzig], "Antworte mit dem einzelnen Wort: OK", cfg)
        return {"ok": True, "modell": _modell(cfg), "antwort": antw[:200]}
    except KiFehler as e:
        return {"ok": False, "fehler": str(e)}
