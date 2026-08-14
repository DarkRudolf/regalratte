#!/bin/sh
# Erzeugt ein selbst-signiertes HTTPS-Zertifikat fuer Regalratte.
#
# Warum ueberhaupt HTTPS? iOS/Safari gibt die Kamera (Live-Sucher) nur in einem
# "sicheren Kontext" frei -- das ist localhost ODER HTTPS. Fuer den Zugriff vom
# iPhone brauchst du also HTTPS. Ein selbst-signiertes Zertifikat reicht, du
# installierst die kleine CA einmalig aufs Handy (siehe docs/https-iphone.md).
#
# Nutzung (IP ODER Hostname deines Servers im Heimnetz):
#   RR_HOST=192.168.1.50 sh mkcert.sh
#   RR_HOST=nas.fritz.box sh mkcert.sh
#
# Danach den tls-Dienst starten:
#   docker compose -f docker-compose.local.yml --profile https up -d
set -e

HOST="${RR_HOST:-$1}"
if [ -z "$HOST" ]; then
  echo "Bitte IP oder Hostnamen des Servers angeben:"
  echo "  RR_HOST=192.168.1.50 sh mkcert.sh"
  exit 1
fi
cd "$(dirname "$0")"

# IP oder Hostname? -> passender SubjectAltName-Eintrag.
if echo "$HOST" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$'; then
  SAN="IP:$HOST, DNS:localhost"
else
  SAN="DNS:$HOST, DNS:localhost"
fi

echo "Erzeuge Zertifikat fuer $HOST ($SAN) ..."

# Eigene kleine CA -- die darf lange gelten, sie ist kein Server-Zertifikat.
openssl req -x509 -newkey rsa:4096 -nodes -days 3650 -keyout ca.key -out ca.crt \
  -subj "/C=DE/O=Regalratte/CN=Regalratte CA" \
  -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
  -addext "keyUsage=critical,keyCertSign,cRLSign" 2>/dev/null

# Server-Zertifikat: 397 Tage, sonst weist iOS es zurueck (Apple-Limit 398).
openssl req -newkey rsa:2048 -nodes -keyout server.key -out server.csr \
  -subj "/C=DE/O=Regalratte/CN=$HOST" 2>/dev/null

cat > ext.cnf <<X
subjectAltName = $SAN
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
X

openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
  -days 397 -sha256 -out server.crt -extfile ext.cnf 2>/dev/null

cat server.crt ca.crt > fullchain.crt
rm -f server.csr ext.cnf
chmod 644 ca.crt server.crt fullchain.crt
chmod 640 server.key ca.key

echo "Fertig. Zertifikat gilt fuer:"
openssl x509 -in server.crt -noout -dates -ext subjectAltName | sed 's/^/  /'
echo
echo "Naechste Schritte:"
echo "  1) docker compose -f docker-compose.local.yml --profile https up -d"
echo "  2) am iPhone https://$HOST:5445 oeffnen und die CA installieren"
echo "     (Anleitung: docs/https-iphone.md)"
