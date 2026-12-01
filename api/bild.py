"""Fotos fuer die Bilderkennung verkleinern.

Handyfotos kommen mit 12 Megapixeln. Ein Bildmodell braucht davon nur einen Bruchteil:
Cloud-Anbieter rechnen nach Bildgroesse ab, lokale Modelle (MLX, Ollama) werden mit
vollen Fotos minutenlang langsam. Gemessen (Qwen3-VL 8B, Mac mini M4): Huelle mit
1280 px rund 13 s, Regalbrett in voller Aufloesung mehrere Minuten.
"""
from __future__ import annotations

import io

MAX_KANTE = {"cover": 1600, "regal": 2048}   # Ruecken sind schmal, dort etwas mehr Aufloesung


def verkleinern(daten: bytes, max_kante: int) -> bytes:
    """JPEG/PNG-Bytes auf hoechstens max_kante Pixel (lange Seite) bringen, Ausrichtung aus
    EXIF anwenden, als JPEG zurueckgeben. Kleine Bilder bleiben unveraendert. Kann Pillow das
    Bild nicht lesen, gehen die Originalbytes zurueck (lieber langsam als gar nicht)."""
    try:
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(daten)) as roh:
            gedreht = roh.getexif().get(0x0112, 1) not in (None, 1)
            if max(roh.size) <= max_kante and roh.format == "JPEG" and not gedreht:
                return daten
            img = ImageOps.exif_transpose(roh).convert("RGB")
            img.thumbnail((max_kante, max_kante), Image.LANCZOS)
            aus = io.BytesIO()
            img.save(aus, "JPEG", quality=88)
            return aus.getvalue()
    except Exception:
        return daten
