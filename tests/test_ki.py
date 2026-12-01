"""Tests fuer die KI-Schicht (api/ki.py). Nur Standardbibliothek, kein Netz."""
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "api"))
import ki  # noqa: E402

BASIS = os.path.join(os.path.dirname(__file__), "..")


def lesen(*teile):
    with open(os.path.join(BASIS, *teile), encoding="utf-8") as f:
        return f.read()


def einstellungen(**werte):
    return lambda k: werte.get(k)


class Zwecke(unittest.TestCase):
    def test_cover_eigene_einstellung(self):
        c = ki.cfg_fuer("cover", einstellungen(ki_anbieter="mlx", ki_modell="x", mlx_url="http://mac:8765"))
        self.assertEqual((c["zweck"], c["anbieter"], c["modell"], c["mlx_url"]), ("cover", "mlx", "x", "http://mac:8765"))

    def test_regal_erbt_anbieter_und_modell(self):
        c = ki.cfg_fuer("regal", einstellungen(ki_anbieter="ollama", ki_modell="qwen3-vl:8b"))
        self.assertEqual((c["zweck"], c["anbieter"], c["modell"]), ("regal", "ollama", "qwen3-vl:8b"))

    def test_regal_eigener_anbieter_erbt_kein_modell(self):
        # Eigenes Regal-Modell leer -> Standard DIESES Anbieters, nicht das Cover-Modell eines anderen.
        c = ki.cfg_fuer("regal", einstellungen(ki_anbieter="mlx", ki_modell="mlx-x",
                                               ki_anbieter_regal="mac-cli"))
        self.assertEqual((c["anbieter"], c["modell"]), ("mac-cli", ""))

    def test_regal_wie_huelle_mit_eigenem_modell(self):
        c = ki.cfg_fuer("regal", einstellungen(ki_anbieter="mlx", ki_modell="cover-modell",
                                               ki_modell_regal="regal-modell"))
        self.assertEqual((c["anbieter"], c["modell"]), ("mlx", "regal-modell"))

    def test_standard_mac_cli(self):
        self.assertEqual(ki.cfg_fuer("cover", einstellungen())["anbieter"], "mac-cli")

    def test_key_je_anbieter(self):
        e = einstellungen(ki_anbieter="mlx", ki_key_mlx="m", ki_key_anthropic="a")
        self.assertEqual(ki.cfg_fuer("cover", e)["key"], "m")
        e = einstellungen(ki_anbieter="anthropic", ki_key_mlx="m", ki_key_anthropic="a")
        self.assertEqual(ki.cfg_fuer("cover", e)["key"], "a")
        self.assertEqual(ki.cfg_fuer("cover", einstellungen(ki_anbieter="ollama", ki_key_mlx="m"))["key"], "")

    def test_unbekannter_zweck(self):
        with self.assertRaises(ValueError):
            ki.cfg_fuer("irgendwas", einstellungen())

    def test_vision_ohne_zweck_abgewiesen(self):
        with self.assertRaises(ki.KiFehler):
            ki.vision([b"x"], "p", {"anbieter": "mlx"})


class Testbild(unittest.TestCase):
    def test_testbild_ist_vollstaendiges_jpeg(self):
        gesendet = []
        alt = ki.vision
        ki.vision = lambda bilder, prompt, cfg: gesendet.append(bilder[0]) or "OK"
        try:
            ki.test_verbindung({"zweck": "cover", "anbieter": "mlx"})
        finally:
            ki.vision = alt
        jpg = gesendet[0]
        self.assertTrue(jpg.startswith(b"\xff\xd8") and jpg.endswith(b"\xff\xd9"))
        self.assertIn(b"\xff\xc4", jpg)   # Huffman-Tabelle vorhanden (fehlte im alten Testbild)
        self.assertIn(b"\xff\xc0", jpg)   # Bildkopf mit Groesse


class Standards(unittest.TestCase):
    def test_lokale_standards_qwen3(self):
        self.assertEqual(ki.STANDARD_MODELL["ollama"], "qwen3-vl:8b")
        self.assertEqual(ki.STANDARD_MODELL["mlx"], "mlx-community/Qwen3-VL-8B-Instruct-4bit")

    def test_jeder_anbieter_hat_funktion(self):
        for code, _ in ki.ANBIETER:
            if code != "keine":
                self.assertIn(code, ki._ANBIETER, code)


class Mlx(unittest.TestCase):
    def setUp(self):
        self.gesendet = []
        self._post_alt = ki._post

        def fake_post(url, daten, header, timeout=240):
            self.gesendet.append((url, daten, header, timeout))
            return {"choices": [{"message": {"content": " FILM: Godzilla | 2014 "}}]}
        ki._post = fake_post

    def tearDown(self):
        ki._post = self._post_alt

    def cfg(self, **extra):
        return {"zweck": "cover", "anbieter": "mlx", "modell": "", "mlx_url": "http://mac:8765/", **extra}

    def test_anfrage_openai_format(self):
        antwort = ki.vision([b"\xff\xd8bild1", b"\xff\xd8bild2"], "Welcher Film?", self.cfg())
        self.assertEqual(antwort, "FILM: Godzilla | 2014")
        url, daten, header, timeout = self.gesendet[0]
        self.assertEqual(url, "http://mac:8765/v1/chat/completions")
        self.assertEqual(daten["model"], ki.STANDARD_MODELL["mlx"])
        self.assertEqual(daten["temperature"], 0)
        teile = daten["messages"][0]["content"]
        self.assertEqual(teile[0], {"type": "text", "text": "Welcher Film?"})
        self.assertEqual(len([t for t in teile if t["type"] == "image_url"]), 2)
        self.assertTrue(teile[1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
        self.assertNotIn("Authorization", header)
        self.assertGreaterEqual(timeout, 300)       # erster Aufruf laedt das Modell

    def test_schluessel_als_bearer(self):
        ki.vision([b"x"], "p", self.cfg(key="geheim"))
        self.assertEqual(self.gesendet[0][2]["Authorization"], "Bearer geheim")

    def test_eigenes_modell(self):
        ki.vision([b"x"], "p", self.cfg(modell="mlx-community/gemma-3-12b-it-qat-4bit"))
        self.assertEqual(self.gesendet[0][1]["model"], "mlx-community/gemma-3-12b-it-qat-4bit")


class KeineBlackbox(unittest.TestCase):
    """Jeder KI-Aufruf in main.py muss seine Aufgabe nennen."""

    def setUp(self):
        self.main = lesen("api", "main.py")

    def test_ki_cfg_immer_mit_bekanntem_zweck(self):
        aufrufe = re.findall(r"_ki_cfg\(cur,\s*([^)]+)\)", self.main)
        self.assertTrue(aufrufe)
        for arg in aufrufe:
            arg = arg.strip()
            if arg.startswith(("'", '"')):
                self.assertIn(arg.strip("'\""), ki.KI_ZWECKE, arg)
            else:
                self.assertIn(arg, ("zweck", "z"), f"_ki_cfg mit unklarem Zweck: {arg}")
        self.assertIsNone(re.search(r"_ki_cfg\(cur\)", self.main), "_ki_cfg ohne Zweck")

    def test_ki_vision_nur_mit_cfg(self):
        for arg in re.findall(r"ki\.vision\(([^)]*)\)", self.main):
            self.assertRegex(arg, r",\s*cfg\s*$", f"ki.vision ohne Zweck-cfg: {arg}")

    def test_jeder_zweck_ist_einstellung(self):
        for a_feld, m_feld, _ in ki.KI_ZWECKE.values():
            for feld in (a_feld, m_feld):
                self.assertIn(f'("{feld}",', self.main, f"{feld} fehlt in EINSTELLUNGEN")

    def test_worker_routen_pruefen_zustaendigkeit(self):
        for route, zweck in (("/api/arbeit", "cover"), ("/api/vision_arbeit", "cover"),
                             ("/api/regalscan_arbeit", "regal")):
            block = self.main.split(f'@app.get("{route}")', 1)[1][:400]
            self.assertIn(f'_mac_worker_zustaendig("{zweck}")', block, route)

    def test_container_nutzt_interne_warteschlangen(self):
        # Der Container darf nicht die abgesicherten Worker-Routen rufen, sonst arbeitet er nie.
        for fn, intern in (("_vision_einen", "_vision_arbeit()"), ("_regalscan_einen", "_regalscan_arbeit()"),
                           ("_ocr_einen", "_arbeit()")):
            koerper = self.main.split(f"def {fn}(", 1)[1].split("\ndef ", 1)[0]
            self.assertIn(f"a = {intern}", koerper, fn)

    def test_scheduler_trennt_aufgaben(self):
        koerper = self.main.split("def _vision_scheduler(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('pause_bis[zweck]', koerper)       # Ausfall einer Aufgabe pausiert nur sie
        self.assertIn('_ki_cfg(cur, "regal")', koerper)
        self.assertIn('_ki_cfg(cur, "cover")', koerper)

    def test_dockerfile_kopiert_alle_module(self):
        # Am 01.12. fehlte das neue Modul bild.py im Image -> ModuleNotFoundError im Container.
        docker = lesen("api", "Dockerfile")
        if "COPY *.py" in docker:
            return
        for name in os.listdir(os.path.join(BASIS, "api")):
            if name.endswith(".py"):
                self.assertIn(name, docker, f"{name} fehlt im Dockerfile")

    def test_ui_kennt_alle_anbieter_und_felder(self):
        js = lesen("api", "static", "suche.js")
        for code, _ in ki.ANBIETER:
            self.assertIn(f"['{code}',", js, code)
        for feld in ("ki_anbieter_regal", "ki_modell_regal", "mlx_url", "ki_key_mlx"):
            self.assertIn(f"'{feld}'", js, feld)


if __name__ == "__main__":
    unittest.main()
