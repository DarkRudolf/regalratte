#!/bin/bash
# Filmsammlung — Rollen und Zugriffsschutz.
# Laeuft als Init-Schritt der DB. Das Passwort der API-Rolle kommt aus der
# Umgebung ($API_PASS), NICHT hartkodiert -- so landet kein Secret im Repo.
#
# Stufe 1-3 (Einzelnutzer, intern): eine Rolle fs_api, voller Zugriff.
# Stufe 4 (mehrere Sammler): RLS-Policies aktivieren (siehe unten).
set -e

: "${API_PASS:?API_PASS ist nicht gesetzt -- in der .env eintragen}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<EOSQL
SET search_path = film, public;

DO \$\$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fs_api') THEN
    EXECUTE format('CREATE ROLE fs_api LOGIN PASSWORD %L', '${API_PASS}');
  END IF;
END \$\$;

GRANT USAGE ON SCHEMA film TO fs_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA film TO fs_api;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA film TO fs_api;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA film TO fs_api;
ALTER DEFAULT PRIVILEGES IN SCHEMA film
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO fs_api;

-- search_path persistent setzen, damit Funktionen die Typen im Schema film
-- (z. B. verpackung_t) ohne Qualifizierung finden. Ohne das schlaegt die
-- Auswertung fehl. Gilt fuer alle Verbindungen zu dieser Datenbank.
ALTER DATABASE ${POSTGRES_DB} SET search_path = film, public;
ALTER ROLE fs_api SET search_path = film, public;
ALTER DEFAULT PRIVILEGES IN SCHEMA film
  GRANT USAGE, SELECT ON SEQUENCES TO fs_api;
ALTER DEFAULT PRIVILEGES IN SCHEMA film
  GRANT EXECUTE ON FUNCTIONS TO fs_api;
EOSQL

# --------------------------------------------------------------------
# Ab Stufe 4 (mehrere Sammler) einschalten. Vorher nur Ballast.
# Der Katalog (film/release/disc/...) bleibt bewusst OHNE RLS -- jeder Scan
# soll allen zugutekommen. Geschuetzt wird nur, was privat ist.
# --------------------------------------------------------------------
# ALTER TABLE sammlung ENABLE ROW LEVEL SECURITY; ... (siehe Doku)
