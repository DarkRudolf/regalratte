SET search_path = film, public;

-- Franchises sind auf TMDB keine "Collection", sondern Schlagworte.
-- Das MCU etwa haengt an keyword 180547 mit 82 Filmen.
CREATE TABLE IF NOT EXISTS film_schlagwort (
  film_id      uuid NOT NULL REFERENCES film(id) ON DELETE CASCADE,
  schlagwort_id int NOT NULL,
  name         text NOT NULL,
  PRIMARY KEY (film_id, schlagwort_id)
);
CREATE INDEX IF NOT EXISTS film_schlagwort_id ON film_schlagwort(schlagwort_id);

CREATE TABLE IF NOT EXISTS franchise (
  schlagwort_id int PRIMARY KEY,
  name          text NOT NULL,
  anzahl        int,
  geholt_am     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS franchise_teil (
  schlagwort_id int  NOT NULL REFERENCES franchise(schlagwort_id) ON DELETE CASCADE,
  tmdb_id       int  NOT NULL,
  titel         text NOT NULL,
  jahr          int,
  poster        text,
  beliebtheit   numeric,
  PRIMARY KEY (schlagwort_id, tmdb_id)
);

CREATE OR REPLACE VIEW v_franchise_luecken AS
WITH meine AS (
  SELECT DISTINCT fs.schlagwort_id, fi.tmdb_id, s.nutzer_id
    FROM sammlung s
    JOIN release r  ON r.id = s.release_id
    JOIN disc d     ON d.release_id = r.id
    JOIN fassung fa ON fa.disc_id = d.id
    JOIN film fi    ON fi.id = fa.film_id
    JOIN film_schlagwort fs ON fs.film_id = fi.id
)
SELECT ft.schlagwort_id, f.name AS franchise, ft.tmdb_id, ft.titel, ft.jahr, ft.poster,
       m.nutzer_id,
       (ft.tmdb_id IN (SELECT tmdb_id FROM meine m2
                        WHERE m2.schlagwort_id = ft.schlagwort_id
                          AND m2.nutzer_id = m.nutzer_id)) AS habe_ich
  FROM franchise_teil ft
  JOIN franchise f ON f.schlagwort_id = ft.schlagwort_id
  JOIN (SELECT DISTINCT schlagwort_id, nutzer_id FROM meine) m
       ON m.schlagwort_id = ft.schlagwort_id
 ORDER BY f.name, ft.jahr NULLS LAST;
