# Regalratte

**Deine physische Film-Sammlung als durchsuchbare Datenbank — fotografieren, erkennen, einsortieren.**

Regalratte ist eine selbstgehostete Web-App (PWA) für Sammler von Blu-rays, UHDs, DVDs und Mediabooks. Du fotografierst eine Hülle, die App erkennt den Film, holt Poster und Metadaten von TMDB und sagt dir, wo im Regal er hingehört. Ein Foto vom Regalbrett genügt, um die Ist-Belegung abzugleichen. Alles läuft bei dir — keine Cloud-Pflicht, keine fremde Datensammlung.

> Läuft komplett in Docker. Bilderkennung wahlweise mit deiner eigenen KI, einem lokalen Modell oder ganz ohne KI (reiner Textabgleich).

## Screenshots

Dein Regal digital, mit Cover-Bildern und 4K/BD-Badges:

![Regal-Übersicht](docs/screenshots/01-regal-uebersicht.jpg)

Mouseover zeigt das große Cover:

![Mouseover-Cover](docs/screenshots/02-mouseover-cover.jpg)

Detailseite mit Metadaten, Tonspuren und Standort im Regal:

![Detailseite](docs/screenshots/03-detailseite.jpg)

Durchsuchbarer Katalog mit Filtern nach Genre, Medium und Jahr:

![Suche/Katalog](docs/screenshots/04-suche-katalog.jpg)

Einstellungs-Menü — keine Black-Box, KI und Dienste selbst festlegen:

![Einstellungen](docs/screenshots/05-einstellungen.jpg)

## Was es kann

- **Scannen & Erkennen** — Hülle fotografieren, Film wird automatisch erkannt (OCR + Textabgleich, optional durch ein KI-Bildmodell verfeinert).
- **Regal-Ansicht mit Covern** — dein Regal digital, mit Poster-Bildern; Mouseover zeigt das große Cover, Klick öffnet die Detailseite.
- **Detailseiten** — Poster, Beschreibung, Genres, Laufzeit, Besetzung, Regie, Standort im Regal, die ganze Filmreihe auf einen Blick.
- **Boxen & Sammlungen** — eine Box wird als ein Eintrag geführt, aber alle enthaltenen Filme einzeln aufgelöst und verlinkt.
- **Reihen-Lücken** — die App erkennt, welche Teile einer Reihe dir noch fehlen.
- **Einräum-Assistent** — beim Erfassen sagt dir die App den nächsten freien Platz mit dem wenigsten Aufwand.
- **Foto-Regal-Scan** — ein Brett fotografieren, Fach für Fach wird die Belegung abgeglichen ("Foto ist Master").
- **Verschiebe-Modus** — Filme per Drag & Drop umsortieren, Lücken einfügen, mit Rückgängig-Funktion.
- **Türme & Module verwalten** — Regale aufbauen, benennen, erweitern, neu nummerieren.
- **Wunschliste & Preisalarm** — Wunschfilme sammeln, optional Push aufs Handy wenn der Preis fällt.
- **Jellyfin-Anbindung** — hast du den Film digital, springt ein Knopf direkt in deinen Medienserver.

## Schnellstart

Voraussetzung: Docker + Docker Compose.

```bash
git clone <REPO-URL> regalratte && cd regalratte
cp .env.example .env
# .env ausfuellen: DB_PASS, API_PASS, JWT_SECRET erzeugen (siehe Datei),
# TMDB_TOKEN eintragen (kostenlos: https://www.themoviedb.org/settings/api)

docker compose -f docker-compose.local.yml up -d --build
```

Dann im Browser: **http://localhost:5444**

`localhost` gilt als sicherer Kontext, der Live-Sucher (Kamera) funktioniert also am selben Rechner ohne HTTPS.

**Zugriff vom iPhone/iPad:** iOS gibt die Kamera nur über HTTPS frei. Regalratte bringt dafür einen TLS-Dienst und ein Zertifikat mit — einmal einrichten:

```bash
RR_HOST=<deine-server-ip> sh tls/mkcert.sh
docker compose -f docker-compose.local.yml --profile https up -d
```

Dann am iPhone `https://<deine-server-ip>:5445` öffnen und das Zertifikat installieren. Die vollständige Anleitung (inkl. des oft vergessenen Schritts „Zertifikat-Vertrauen aktivieren"): **[docs/https-iphone.md](docs/https-iphone.md)**.

> Die Synology-Variante `docker-compose.yml` nutzt `network_mode: host` und ist auf diese NAS zugeschnitten. Für alle anderen ist `docker-compose.local.yml` der richtige Weg.

## Bilderkennung — drei Wege

Im **Einstellungs-Menü** (Reiter *Pflege*) wählst du, wie erkannt wird:

1. **Keine KI** — Barcode-Decoder (zbar, EAN → jpc.de/UPCitemdb) plus OCR (Tesseract) und Textabgleich gegen TMDB. Kostenlos, kein Schlüssel nötig. Ein lesbarer Rückseiten-Barcode liefert den zuverlässigsten Treffer; reines OCR ist bei stilisierten Covern schwächer.
2. **Eigene KI** — Anthropic (Claude), OpenAI (GPT), Google (Gemini), ein lokales **Ollama**-Modell oder ein **MLX-Server auf einem Apple-Silicon-Mac** (z. B. ein Mac mini, der eh rumsteht). Du hinterlegst deinen API-Key bzw. nur die URL, der Container macht die Bilderkennung selbst. Ein Knopf **"KI-Verbindung testen"** prüft die Einrichtung.

   **Empfehlung lokal bei 16 GB RAM: Qwen3-VL 8B** — als MLX (`mlx-community/Qwen3-VL-8B-Instruct-4bit`) oder Ollama (`qwen3-vl:8b`). Im Test mit 100 echten Hüllenfotos (Mac mini M4, 16 GB) erkannte es **86 von 100** Filmen richtig, bei rund 13 s pro Hülle und 6,8 GB Speicher. Zum Vergleich: Gemma 3 12B 73, Qwen2.5-VL 7B 52. Details in `docs/bilderkennung.md`.
3. **Mac-CLI (für Nerds)** — wer einen Mac und ein Claude-Abo hat, kann Apple Vision (OCR) + die Claude Code CLI als externen Worker nutzen und spart die API-Kosten. Details in `docs/bilderkennung.md`.

Die Prompts sind im Einstellungs-Menü frei anpassbar. **Hülle erkennen** und **Regalbrett lesen** haben je eine eigene Einstellung für Anbieter und Modell, eine Übersicht zeigt, welche KI was macht.

## Konfiguration

Alles Wichtige steht im **Einstellungs-Menü** — KI-Zugang, Prompts, TMDB-Token, Jellyfin, Bark-Push, Preis-Scan, Link zu den Regal-Modulen. Secrets werden maskiert gespeichert und nie im Klartext zurückgegeben. Basis-Werte können auch über die `.env` gesetzt werden; das Menü hat Vorrang.

## 3D-Druck-Module

Die Regal-Module zum Selberdrucken (MakerWorld):
**<https://makerworld.com/de/models/1504584-stackable-bluray-dvd-case-shelves>**

Stapelbare Blu-ray/DVD-Regal-Module — 8 Fächer je Modul, Türme frei stapelbar.
(Den Link kannst du auch im Einstellungs-Menü hinterlegen, dann taucht er in der App auf.)

## Lizenzen

- **Programmcode:** GNU AGPL-3.0 — siehe [`LICENSE`](LICENSE). Wer eine geänderte Version öffentlich als Dienst betreibt, muss den Quellcode offenlegen.
- **3D-Druck-Modelle (STL):** CC BY-NC 4.0 — siehe [`STL-LICENSE.md`](STL-LICENSE.md). Namensnennung, nicht kommerziell.

## Datenquelle / Attribution

Diese Anwendung nutzt die **TMDB-API**, ist aber von TMDB weder unterstützt noch zertifiziert.

> This product uses the TMDB API but is not endorsed or certified by TMDB.

Poster, Beschreibungen und Metadaten stammen von [The Movie Database (TMDB)](https://www.themoviedb.org/). Du brauchst einen eigenen (kostenlosen) TMDB-API-Token.
