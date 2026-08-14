# Kamera am iPhone: HTTPS + Zertifikat einrichten

Der Live-Sucher (durchgehend fotografieren, ohne dass iOS jedes Mal nachfragt) braucht Zugriff auf die Kamera. **Safari/iOS geben die Kamera nur in einem „sicheren Kontext" frei** — das ist `localhost` oder **HTTPS**. Vom iPhone aus heißt das: du brauchst HTTPS.

Regalratte bringt dafür alles mit: einen nginx-TLS-Abschluss (Port 5445) und ein selbst-signiertes Zertifikat, das du einmalig aufs iPhone installierst. Danach läuft der Live-Sucher dauerhaft.

> Ohne diese Einrichtung funktioniert die App trotzdem — der Auslöser macht dann Einzelfotos, iOS fragt aber bei jedem Foto nach. Für „Dauerfeuer" beim Erfassen lohnt sich das Setup.

## Schritt 1 — Zertifikat für deinen Server erzeugen

Auf dem Rechner/NAS, wo Regalratte läuft, im Projektordner. Gib die **IP oder den Hostnamen deines Servers im Heimnetz** an (die Adresse, unter der du die App vom Handy erreichst):

```bash
RR_HOST=192.168.1.50 sh tls/mkcert.sh
```

Das legt in `tls/` eine kleine eigene CA plus ein Server-Zertifikat an (gültig 397 Tage — das ist Apples Maximum, länger akzeptiert iOS nicht).

## Schritt 2 — HTTPS-Dienst starten

```bash
docker compose -f docker-compose.local.yml --profile https up -d
```

Jetzt lauscht zusätzlich Port **5445** mit HTTPS und reicht an die App weiter.

## Schritt 3 — Zertifikat aufs iPhone

1. Am iPhone in **Safari** (nicht Chrome!) öffnen: `https://192.168.1.50:5445`
2. Safari warnt vor dem Zertifikat — das ist normal (es ist ja selbst-signiert). In der App-Ecke unten steht ein Link **„Zertifikat laden"**, oder direkt: `https://192.168.1.50:5445/cert.crt`
3. iOS meldet **„Profil wurde geladen"**. Öffne **Einstellungen** — ganz oben erscheint **„Profil geladen"** → antippen → oben rechts **Installieren** (Gerätecode eingeben, nochmal Installieren).

## Schritt 4 — Der entscheidende Schritt: volles Vertrauen aktivieren

Das ist der Schritt, den fast alle vergessen — ohne ihn bleibt das Zertifikat wirkungslos:

**Einstellungen → Allgemein → Info → ganz unten „Zertifikatsvertrauenseinstellungen"**
→ dort den Schalter für **„Regalratte CA"** einschalten → bestätigen.

## Schritt 5 — Fertig

Safari neu laden unter `https://192.168.1.50:5445`. Beim ersten Kamerazugriff einmal **„Erlauben"** tippen — der Live-Sucher läuft.

Optional: Über das Teilen-Menü **„Zum Home-Bildschirm"** hinzufügen — dann startet Regalratte wie eine echte App im Vollbild.

## Wenn etwas klemmt

- **Kamera wird abgelehnt:** In Safari das **aA** in der Adresszeile → Website-Einstellungen → Kamera → **Erlauben**. Als Home-Bildschirm-App: einmal löschen und neu ablegen.
- **„Nicht sicher" bleibt / Kamera geht nicht:** Schritt 4 (Vertrauen aktivieren) wurde übersprungen oder gilt für den falschen CA-Namen.
- **Nach ~13 Monaten:** Das Server-Zertifikat läuft ab (iOS-Limit). Einfach `sh tls/mkcert.sh` erneut ausführen und den TLS-Dienst neu starten — die bereits installierte CA bleibt gültig, du musst am iPhone nichts neu machen.
- **Adresse prüfen:** `https://<server>:5445/wer` zeigt, mit welcher IP und welchem Protokoll dein Handy ankommt.
