SET search_path = film, public;

DROP VIEW IF EXISTS v_zone_belegung CASCADE;
-- Vorher wurden halter und sammlung gemeinsam gejoint -> kartesisches Produkt.
-- Bei 3 Filmen und 9 Haltern kam "27 von 216 Plaetzen" heraus statt "3 von 72".
CREATE OR REPLACE VIEW v_zone_belegung AS
SELECT z.id AS zone_id, z.nutzer_id, z.code, z.name, z.standort, z.hat_raster,
       (SELECT count(*)                   FROM halter h WHERE h.zone_id = z.id) AS halter,
       (SELECT coalesce(sum(kapazitaet),0) FROM halter h WHERE h.zone_id = z.id) AS plaetze,
       (SELECT count(*)                   FROM sammlung s WHERE s.zone_id = z.id) AS belegt,
       CASE WHEN (SELECT coalesce(sum(kapazitaet),0) FROM halter h WHERE h.zone_id = z.id) = 0
            THEN NULL
            ELSE round((SELECT count(*) FROM sammlung s WHERE s.zone_id = z.id)::numeric
                       / (SELECT sum(kapazitaet) FROM halter h WHERE h.zone_id = z.id), 3)
       END AS fuellgrad,
       z.ziel_fuellgrad
  FROM zone z;

UPDATE zone SET name = 'Übergröße' WHERE code = 'K2';
