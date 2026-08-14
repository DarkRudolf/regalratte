SET search_path = film, public;

-- Luecken ueber ALLES Gescannte rechnen, nicht nur ueber das bestaetigte Regal.
--
-- Der Befund: "Star Wars — habe 2, fehlt 7", obwohl die Complete Saga mit
-- sechs Filmen erfasst ist. Sie haengt nur in der Pruefliste, und `v_luecken`
-- baut auf `sammlung` auf. Dasselbe bei Transformers (Trilogie-Box da) und
-- Fast & Furious (8er-Box da). Solange 266 von 470 Huellen unbestaetigt sind,
-- ist die Luecken-Liste damit systematisch falsch.
--
-- Neu: `habe_ich` zaehlt jede gescannte Huelle. Zusaetzlich sagt
-- `bestaetigt`, ob sie schon im Regal steht -- so bleibt der Unterschied
-- sichtbar, ohne dass die Liste luegt.

CREATE OR REPLACE VIEW v_luecken AS
WITH meine AS (
  SELECT DISTINCT fi.reihe_id, fi.tmdb_id,
         coalesce(s.nutzer_id, r.erfasst_von) AS nutzer_id,
         bool_or(s.id IS NOT NULL) OVER (PARTITION BY fi.tmdb_id) AS bestaetigt
    FROM release r
    JOIN disc d      ON d.release_id = r.id
    JOIN fassung fa  ON fa.disc_id = d.id
    JOIN film fi     ON fi.id = fa.film_id
    LEFT JOIN sammlung s ON s.release_id = r.id
   WHERE fi.reihe_id IS NOT NULL
     AND EXISTS (SELECT 1 FROM vorgang v WHERE v.release_id = r.id)
)
SELECT rt.reihe_id,
       coalesce(re.name, 'Reihe ' || rt.reihe_id) AS reihe,
       rt.tmdb_id, rt.titel, rt.jahr, rt.poster, rt.reihenfolge,
       m.nutzer_id,
       rt.tmdb_id IN (SELECT m2.tmdb_id FROM meine m2
                       WHERE m2.reihe_id = rt.reihe_id
                         AND m2.nutzer_id = m.nutzer_id) AS habe_ich,
       rt.tmdb_id IN (SELECT m2.tmdb_id FROM meine m2
                       WHERE m2.reihe_id = rt.reihe_id
                         AND m2.nutzer_id = m.nutzer_id
                         AND m2.bestaetigt) AS im_regal
  FROM reihe_teil rt
  JOIN (SELECT DISTINCT reihe_id, nutzer_id FROM meine) m ON m.reihe_id = rt.reihe_id
  LEFT JOIN reihe re ON re.id = rt.reihe_id
 ORDER BY coalesce(re.name, 'Reihe ' || rt.reihe_id), rt.reihenfolge, rt.jahr;

GRANT SELECT ON v_luecken TO fs_api;
