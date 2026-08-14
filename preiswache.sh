#!/bin/sh
# Taeglicher Preis-Waechter fuer die Wunschliste.
# Sieht nur nach, was seit 18 h nicht geprueft wurde, und pusht per Bark,
# wenn der Zielpreis erreicht oder ein Tiefstand da ist.
LOG=/volume1/docker/filmsammlung/preiswache.log
ERG=$(curl -s -m 300 -X POST "http://127.0.0.1:5444/api/preise_pruefen")
echo "$(date "+%F %T") $ERG" >> "$LOG"
tail -n 200 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
