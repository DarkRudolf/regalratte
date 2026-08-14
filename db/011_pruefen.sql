SET search_path = film, public;

-- Trefferguete mitschreiben, damit sich die unsicheren Zuordnungen
-- gezielt nacharbeiten lassen statt sie zu suchen.
ALTER TABLE release ADD COLUMN IF NOT EXISTS treffer_punkte numeric;

CREATE OR REPLACE VIEW v_pruefen AS
SELECT s.id AS sammlung_id, s.nutzer_id, r.id AS release_id,
       coalesce(fi.titel, r.produkttitel) AS titel, fi.jahr, fi.poster_pfad,
       r.produkttitel AS erkannt, r.ean, r.quelle, r.treffer_punkte,
       d.medium, fa.laufzeit_min,
       v.hinweis,
       (SELECT f.pfad FROM foto f WHERE f.vorgang_id = v.id ORDER BY f.nr LIMIT 1) AS erstes_foto,
       -- Je hoeher, desto verdaechtiger
       ( CASE WHEN r.quelle = 'manuell' THEN -100 ELSE 0 END
       + CASE WHEN fi.id IS NULL THEN 60 ELSE 0 END
       + CASE WHEN r.treffer_punkte IS NULL THEN 12
              WHEN r.treffer_punkte < 1.0 THEN 30
              WHEN r.treffer_punkte < 1.4 THEN 14 ELSE 0 END
       + CASE WHEN r.ean IS NULL THEN 8 ELSE 0 END
       + CASE WHEN fa.laufzeit_min IS NULL THEN 10 ELSE 0 END
       + CASE WHEN length(coalesce(fi.titel, r.produkttitel)) < 7 THEN 12 ELSE 0 END
       ) AS verdacht
  FROM sammlung s
  JOIN release r ON r.id = s.release_id
  LEFT JOIN vorgang v ON v.release_id = r.id
  LEFT JOIN disc d ON d.release_id = r.id AND d.nr = 1
  LEFT JOIN fassung fa ON fa.disc_id = d.id
  LEFT JOIN film fi ON fi.id = fa.film_id;
