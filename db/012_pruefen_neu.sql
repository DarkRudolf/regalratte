SET search_path = film, public;

-- Neu gewichtet: entscheidend ist die Trefferguete von TMDB. Ein fehlender
-- EAN oder eine fehlende Laufzeit sind Datenloecher, keine Fehlzuordnung --
-- vorher landeten dadurch korrekt erkannte Filme wie The Batman in der Liste.
CREATE OR REPLACE VIEW v_pruefen AS
SELECT s.id AS sammlung_id, s.nutzer_id, r.id AS release_id,
       coalesce(fi.titel, r.produkttitel) AS titel, fi.jahr, fi.poster_pfad,
       r.produkttitel AS erkannt, r.ean, r.quelle, r.treffer_punkte,
       d.medium, fa.laufzeit_min, v.hinweis,
       (SELECT f.pfad FROM foto f WHERE f.vorgang_id = v.id ORDER BY f.nr LIMIT 1) AS erstes_foto,
       ( CASE WHEN r.quelle = 'manuell' THEN -100 ELSE 0 END
       + CASE WHEN fi.id IS NULL THEN 60 ELSE 0 END
       + CASE WHEN r.treffer_punkte IS NULL THEN 25
              WHEN r.treffer_punkte < 0.90 THEN 40
              WHEN r.treffer_punkte < 1.20 THEN 18
              WHEN r.treffer_punkte < 1.50 THEN 6
              ELSE 0 END
       + CASE WHEN length(coalesce(fi.titel, r.produkttitel)) < 7 THEN 12 ELSE 0 END
       + CASE WHEN fi.jahr IS NULL THEN 8 ELSE 0 END
       ) AS verdacht
  FROM sammlung s
  JOIN release r ON r.id = s.release_id
  LEFT JOIN vorgang v ON v.release_id = r.id
  LEFT JOIN disc d ON d.release_id = r.id AND d.nr = 1
  LEFT JOIN fassung fa ON fa.disc_id = d.id
  LEFT JOIN film fi ON fi.id = fa.film_id;
