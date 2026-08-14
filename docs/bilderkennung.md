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
| Ollama (lokal) | nur die URL zu deinem Ollama, ein vision-fähiges Modell (z. B. `qwen2.5vl`) | kostenlos |

Der Container macht die Bilderkennung dann selbst — **kein Mac, keine Fremd-Hardware.** Der Knopf **"KI-Verbindung testen"** schickt ein Testbild und meldet zurück, ob alles passt.

Technisch: `api/ki.py` kapselt alle Anbieter hinter einem Aufruf `vision(bilder, prompt, cfg)`. Ein Scheduler-Thread im Container zieht offene Fälle (Cover + Regalbretter) und lässt die konfigurierte KI drüberschauen. OCR macht weiterhin Tesseract; die KI verfeinert.

## Weg 3 — Mac + Apple Vision + Claude-CLI ("für Nerds")

Wer einen Mac und ein Claude-**Abo** hat, kann die Erkennung ohne einen einzigen API-Key laufen lassen — über die Kommandozeile statt der bezahlten API.

**Idee:** Ein Mac macht die Erkennung, der Container hält nur die Warteschlange. Der Mac pollt die fertigen API-Endpunkte (`/api/arbeit`, `/api/vision_arbeit`, `/api/regalscan_arbeit`), erledigt OCR und Vision und schickt die Ergebnisse zurück. Die Erkennung ist so sauber vom Server entkoppelt.

**Zwei Bausteine auf dem Mac:**

1. **Apple Vision fürs OCR** — ein kleines Swift-Binary (`ocrbild`), das die native macOS-Texterkennung nutzt. Schnell, offline, kostenlos.
2. **Claude Code CLI für Vision** — `claude -p "<prompt>" --allowedTools Read`. Läuft über das Abo, **kein API-Key**.

**Fallstricke:**

- Claude-CLI mit Abo funktioniert nur im **angemeldeten GUI-Benutzerkontext** (Zugangsdaten im Schlüsselbund). Über eine reine SSH-Session ohne Login scheitert es. Darum als **LaunchAgent** (nicht LaunchDaemon) laufen lassen.
- **Nur ein Prozess** darf eine Warteschlange gleichzeitig abarbeiten.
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
