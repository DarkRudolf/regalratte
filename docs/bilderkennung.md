# Bilderkennung im Detail

Regalratte erkennt Filme aus Fotos in zwei Schritten:

1. **OCR** — Text und Barcode von der Hülle lesen (erster grober Pass).
2. **Vision** — das Coverbild verstehen: Welcher Film ist das? Eine Box mit mehreren Filmen? Welche Titel stehen im Regalbrett von links nach rechts?

Wie diese Schritte laufen, stellst du im Einstellungs-Menü unter *Anbieter* ein.

## Weg 1 — Keine KI (Standard, kostenlos)

Zwei Signale, kein API-Key, keine laufenden Kosten:

- **Barcode (zbar):** Der EAN-Strichcode auf der Rückseite wird dekodiert und über jpc.de (deutsche Blu-ray-Abdeckung) bzw. UPCitemdb in einen Produkttitel aufgelöst — der geht dann durch die TMDB-Suche. Das ist der **zuverlässigste** Weg, weil er unabhängig von der Cover-Schrift ist.
- **OCR (Tesseract):** Liest Text von Vorder- und Rückseite (Deutsch + Englisch), der Parser bildet Titel-Kandidaten für die TMDB-Suche.

Ist ein Barcode lesbar, schlägt sein Treffer die OCR-Erkennung.

**Grenzen, ehrlich:** Reines OCR kommt mit stilisierten, glänzenden UHD/Blu-ray-Cover-Schriften schlecht klar — in einem Test mit 6 UHD-Hüllen erkannte OCR allein **0/6** korrekt. Mit Barcode-Nachschlag wurden **3/6** korrekt (genau die, deren Strichcode auf dem Foto scharf genug war). Für zuverlässige Erkennung über die ganze Sammlung lohnt Weg 2 (eigene KI) oder Weg 3 (Apple Vision). Ein gut ausgeleuchteter, gerader Barcode auf der Rückseite hilft dem No-KI-Weg am meisten.

## Weg 2 — Eigene KI (bequem, genau)

Du hinterlegst einen Anbieter und Schlüssel:

| Anbieter | Was du brauchst | Kosten |
|----------|-----------------|--------|
| Anthropic (Claude) | API-Key | pro Bild |
| OpenAI (GPT) | API-Key | pro Bild |
| Google (Gemini) | API-Key | pro Bild |
| Ollama (lokal) | nur die URL zu deinem Ollama, ein vision-fähiges Modell (Standard `qwen3-vl:8b`) | kostenlos |
| MLX-Server (lokal, Mac) | einen Apple-Silicon-Mac mit `mlx-vlm`, dessen URL (Standard-Modell `mlx-community/Qwen3-VL-8B-Instruct-4bit`) | kostenlos |

Der Container macht die Bilderkennung dann selbst — **kein Mac, keine Fremd-Hardware.** Der Knopf **"KI-Verbindung testen"** schickt ein Testbild und meldet zurück, ob alles passt.

Technisch: `api/ki.py` kapselt alle Anbieter hinter einem Aufruf `vision(bilder, prompt, cfg)`. Ein Scheduler-Thread im Container zieht offene Fälle (Cover + Regalbretter) und lässt die konfigurierte KI drüberschauen. OCR macht weiterhin Tesseract; die KI verfeinert.

### Welches lokale Modell? (gemessen)

Test im Dezember 2026 mit **100 echten, bestätigten Hüllenfotos** (Vorder- + Rückseite, Amaray, Steelbook, Mediabook), Mac mini M4 mit 16 GB, MLX 4-bit. „Richtiger Film“ heißt: Die Antwort des Modells führt über die TMDB-Suche zum richtigen Film.

| Modell | richtiger Film | Titel richtig gelesen | Zeit/Hülle | Speicher |
|---|---|---|---|---|
| **Qwen3-VL 8B** | **86 %** | 92 % | 13 s | 6,8 GB |
| Gemma 3 12B (QAT) | 73 % | 78 % | 10 s | 8,4 GB |
| Qwen2.5-VL 7B | 52 % | 92 % | 17 s | 6,6 GB |
| *Claude (Cloud, Vergleich)* | – | ~97 % | – | – |

Regalratte verkleinert die Fotos vor dem Senden (Hülle 1600 px, Regalbrett 2048 px, `api/bild.py`). Ein Regalbrett in voller Handy-Auflösung brauchte mit Qwen3-VL über 200 s, verkleinert 34 s – bei gleichem Ergebnis (2 Bretter, 16/16 Fächer richtig).

**Empfehlung bei 16 GB RAM: Qwen3-VL 8B.** Gemma 3 „übersetzt“ gern selbst Titel („Jungle Cruise“ → „Dschungel-Cruising“), Qwen2.5-VL liest die Titel gut, nennt aber oft falsche Jahre. Die Zahlen wurden mit MLX gemessen; Ollama nutzt dasselbe Modell (andere Quantisierung), die Ergebnisse sollten ähnlich sein, sind aber nicht nachgemessen.

### MLX-Server auf dem Mac einrichten

Der Container läuft unter Linux und kann MLX nicht selbst ausführen. Stattdessen läuft auf einem Apple-Silicon-Mac der Server von `mlx-vlm`, Regalratte spricht ihn über das LAN an (OpenAI-kompatible Schnittstelle).

```bash
# einmalig: eigene Python-Umgebung mit mlx-vlm
uv venv --python 3.12 ~/mlx-server/.venv
uv pip install --python ~/mlx-server/.venv/bin/python mlx-vlm

# starten (lädt das Modell beim ersten Aufruf, ~6 GB)
~/mlx-server/.venv/bin/python -m mlx_vlm.server --host 0.0.0.0 --port 8765 --api-key <eigener-schlüssel>
```

Dann im Einstellungs-Menü: Anbieter **MLX-Server auf einem Mac**, URL `http://<mac>:8765`, Schlüssel wie oben. Das Modell bleibt nach dem ersten Aufruf im Speicher; `POST /unload` gibt ihn wieder frei — praktisch per Zeitplan, wenn der Mac nebenher anderes tut. Am besten als LaunchAgent starten, damit der Server nach einem Neustart wieder da ist.

## Weg 3 — Mac + Apple Vision + Claude-CLI ("für Nerds")

Wer einen Mac und ein Claude-**Abo** hat, kann die Erkennung ohne einen einzigen API-Key laufen lassen — über die Kommandozeile statt der bezahlten API.

**Idee:** Ein Mac macht die Erkennung, der Container hält nur die Warteschlange. Der Mac pollt die fertigen API-Endpunkte (`/api/arbeit`, `/api/vision_arbeit`, `/api/regalscan_arbeit`), erledigt OCR und Vision und schickt die Ergebnisse zurück. Die Erkennung ist so sauber vom Server entkoppelt.

**Zwei Bausteine auf dem Mac:**

1. **Apple Vision fürs OCR** — ein kleines Swift-Binary (`ocrbild`), das die native macOS-Texterkennung nutzt. Schnell, offline, kostenlos.
2. **Claude Code CLI für Vision** — `claude -p "<prompt>" --allowedTools Read`. Läuft über das Abo, **kein API-Key**.

**Fallstricke:**

- Claude-CLI mit Abo funktioniert nur im **angemeldeten GUI-Benutzerkontext** (Zugangsdaten im Schlüsselbund). Über eine reine SSH-Session ohne Login scheitert es. Darum als **LaunchAgent** (nicht LaunchDaemon) laufen lassen.
- **Nur ein Prozess** darf eine Warteschlange gleichzeitig abarbeiten. Regalratte sorgt selbst dafür: Die Worker-Endpunkte liefern nur Arbeit, solange die jeweilige Aufgabe auf *Mac-CLI* steht. Stellst du um, übernimmt der Container, und der Mac-Worker läuft leer.
- Der Mac muss den Container erreichen (gleiches LAN oder Tunnel), Umgebung `FS_API=http://<host>:5444`.

Setup-Skizze:

```
~/filmsammlung/
  ocrbild          # kompiliertes Swift-Binary (Apple Vision)
  ocrbild.swift    # Quelle
  ocr_worker.py    # Poll-Schleife: holt Arbeit, OCR + Claude-CLI, schickt Ergebnis
```

Dieser Weg ist mehr Bastelei, spart aber die API-Kosten komplett. Für alle anderen sind Weg 1 und 2 der bequeme Standard.

## Prompts anpassen

Cover-, Regal- und Box-Prompt sind im Einstellungs-Menü frei editierbar (leer = eingebauter Standard). So kannst du die Erkennung auf deine Sammlung trimmen, ohne Code anzufassen.
