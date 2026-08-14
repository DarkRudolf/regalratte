SET search_path = film, public;

-- Reihen-Kennung von TMDB mitfuehren. Der Name allein reicht nicht, um
-- fehlende Teile zu bestimmen -- dafuer braucht es die Collection-ID.
ALTER TABLE film ADD COLUMN IF NOT EXISTS reihe_id int;
CREATE INDEX IF NOT EXISTS film_reihe ON film(reihe_id);

-- Zwischenspeicher fuer die Teile einer Reihe. Spart Abrufe und macht die
-- Luecken-Ansicht auch ohne Netz benutzbar.
CREATE TABLE IF NOT EXISTS reihe_teil (
  reihe_id   int  NOT NULL,
  tmdb_id    int  NOT NULL,
  titel      text NOT NULL,
  jahr       int,
  laufzeit   int,
  poster     text,
  reihenfolge int,
  geholt_am  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (reihe_id, tmdb_id)
);

CREATE TABLE IF NOT EXISTS reihe (
  id     int PRIMARY KEY,
  name   text NOT NULL,
  poster text
);

-- Was fehlt in welcher Reihe?
CREATE OR REPLACE VIEW v_luecken AS
WITH meine AS (
  SELECT DISTINCT fi.reihe_id, fi.tmdb_id, s.nutzer_id
    FROM sammlung s
    JOIN release r  ON r.id = s.release_id
    JOIN disc d     ON d.release_id = r.id
    JOIN fassung fa ON fa.disc_id = d.id
    JOIN film fi    ON fi.id = fa.film_id
   WHERE fi.reihe_id IS NOT NULL
)
SELECT rt.reihe_id,
       coalesce(re.name, 'Reihe ' || rt.reihe_id) AS reihe,
       rt.tmdb_id, rt.titel, rt.jahr, rt.poster, rt.reihenfolge,
       m.nutzer_id,
       (rt.tmdb_id IN (SELECT tmdb_id FROM meine m2
                        WHERE m2.reihe_id = rt.reihe_id AND m2.nutzer_id = m.nutzer_id)) AS habe_ich
  FROM reihe_teil rt
  JOIN (SELECT DISTINCT reihe_id, nutzer_id FROM meine) m ON m.reihe_id = rt.reihe_id
  LEFT JOIN reihe re ON re.id = rt.reihe_id
 ORDER BY reihe, rt.reihenfolge, rt.jahr;
