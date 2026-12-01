"""Tests fuer api/bild.py. Brauchen Pillow (im Container vorhanden); ohne Pillow werden sie
uebersprungen -- dann mit einem Python mit Pillow laufen lassen (siehe CLAUDE.md)."""
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "api"))
import bild  # noqa: E402

try:
    from PIL import Image
except ImportError:          # pragma: no cover
    Image = None


def jpeg(breite, hoehe, exif_orientierung=None):
    img = Image.new("RGB", (breite, hoehe), (200, 30, 30))
    aus = io.BytesIO()
    if exif_orientierung:
        exif = Image.Exif()
        exif[0x0112] = exif_orientierung
        img.save(aus, "JPEG", exif=exif)
    else:
        img.save(aus, "JPEG")
    return aus.getvalue()


@unittest.skipUnless(Image, "Pillow fehlt")
class Verkleinern(unittest.TestCase):
    def test_gross_wird_verkleinert(self):
        neu = bild.verkleinern(jpeg(4032, 3024), 2048)
        with Image.open(io.BytesIO(neu)) as b:
            self.assertEqual(max(b.size), 2048)
            self.assertEqual(b.format, "JPEG")

    def test_klein_bleibt_unveraendert(self):
        roh = jpeg(800, 600)
        self.assertEqual(bild.verkleinern(roh, 1600), roh)

    def test_exif_drehung_angewendet(self):
        # Orientierung 6 = 90 Grad gedreht: Querformat-Pixel, Hochformat-Foto
        neu = bild.verkleinern(jpeg(4000, 3000, exif_orientierung=6), 1600)
        with Image.open(io.BytesIO(neu)) as b:
            self.assertGreater(b.size[1], b.size[0])

    def test_kaputte_daten_gehen_unveraendert_zurueck(self):
        self.assertEqual(bild.verkleinern(b"kein bild", 1600), b"kein bild")


class Grenzen(unittest.TestCase):
    def test_jede_ki_aufgabe_hat_grenze(self):
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "api"))
        import ki
        self.assertEqual(set(bild.MAX_KANTE), set(ki.KI_ZWECKE))


if __name__ == "__main__":
    unittest.main()
