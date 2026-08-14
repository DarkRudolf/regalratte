SET search_path = film, public;

-- Gedaechtnis fuer gemeldete Aktionen.
--
-- Der Waechter laeuft zweimal taeglich. Ohne Gedaechtnis kaeme dieselbe
-- "30 % bei JPC bis Samstag" viermal aufs Handy, und nach dem zweiten Mal
-- wischt man Push-Nachrichten grundsaetzlich weg. Eine Aktion wird genau
-- einmal gemeldet.

CREATE TABLE IF NOT EXISTS aktion_gemeldet (
    schluessel  text PRIMARY KEY,
    titel       text NOT NULL,
    haendler    text,
    aktion      text,
    zeitraum    text,
    link        text,
    gemeldet_am timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS aktion_gemeldet_zeit ON aktion_gemeldet (gemeldet_am DESC);

GRANT SELECT, INSERT, DELETE ON aktion_gemeldet TO fs_api;
