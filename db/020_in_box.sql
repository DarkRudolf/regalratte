SET search_path = film, public;

-- "In einer Box" heisst: mehrere FILME in einer Huelle. Nicht: mehrere Discs.
--
-- Bisher stand `anzahl_discs > 1` dahinter. Damit galt jede Huelle mit
-- UHD + Blu-ray + Bonus-Disc als Box, und die Suchkarte behauptete
-- "in der Box Fast & Furious - Hobbs & Shaw · Disc 1" fuer einen einzelnen
-- Film. Massgeblich ist die Zahl der verschiedenen Filme.

CREATE OR REPLACE FUNCTION filme_in_huelle(p_release uuid)
RETURNS integer LANGUAGE sql STABLE AS $$
  SELECT count(DISTINCT fa.film_id)::int
    FROM disc d JOIN fassung fa ON fa.disc_id = d.id
   WHERE d.release_id = p_release;
$$;

GRANT EXECUTE ON FUNCTION filme_in_huelle(uuid) TO fs_api;

CREATE OR REPLACE VIEW v_suche_alle AS
SELECT s.id                                   AS sammlung_id,
       s.id IS NOT NULL                       AS bestaetigt,
       coalesce(s.nutzer_id, r.erfasst_von)   AS nutzer_id,
       fa.id                                  AS fassung_id,
       (SELECT te.status FROM test te WHERE te.sammlung_id = s.id) AS blog_status,
       r.id AS release_id, r.ean, r.produkttitel, r.verpackung, r.label,
       r.anzahl_discs,
       filme_in_huelle(r.id) > 1 AS in_box,
       CASE WHEN filme_in_huelle(r.id) > 1 THEN r.produkttitel END AS box_titel,
       d.nr AS disc_nr,
       fi.id AS film_id, fi.titel, fi.jahr, fi.genres, fi.poster_pfad,
       fi.beschreibung, fi.reihe, fi.tmdb_wertung,
       d.medium, fa.laufzeit_min, fa.aufloesung, fa.seitenverhaeltnis, fa.hdr,
       st.wo, st.zone, st.halter, st.fach, st.turm, st.ebene, st.standort,
       nb.davor, nb.danach,
       (SELECT string_agg(p.name, ', ' ORDER BY m.reihenfolge)
          FROM mitwirkung m JOIN person p ON p.id = m.person_id
         WHERE m.film_id = fi.id AND m.art = 'regie') AS regie,
       (SELECT string_agg(p.name, ', ' ORDER BY m.reihenfolge)
          FROM mitwirkung m JOIN person p ON p.id = m.person_id
         WHERE m.film_id = fi.id AND m.art = 'schauspieler'
           AND m.reihenfolge < 5) AS besetzung,
       (SELECT string_agg(t.sprache || coalesce(' ' || t.codec, ' ?')
                          || coalesce(' ' || t.kanaele, ''), ' · ')
          FROM tonspur t WHERE t.fassung_id = fa.id) AS ton,
       (SELECT bool_or(t.strittig) FROM tonspur t WHERE t.fassung_id = fa.id) AS ton_strittig
  FROM release r
  LEFT JOIN sammlung s   ON s.release_id = r.id
  LEFT JOIN disc d       ON d.release_id = r.id
  LEFT JOIN fassung fa   ON fa.disc_id = d.id
  LEFT JOIN film fi      ON fi.id = fa.film_id
  LEFT JOIN v_standort st ON st.sammlung_id = s.id
  LEFT JOIN v_nachbarn nb ON nb.sammlung_id = s.id
 WHERE EXISTS (SELECT 1 FROM vorgang v WHERE v.release_id = r.id);

GRANT SELECT ON v_suche_alle TO fs_api;

-- Ueberzaehlige Disc-Zeilen: mehrere Discs, alle auf denselben Film, ohne
-- eigene Tonspuren. Das sind Reste aus faelschlich erkannten Boxsets
-- (Hobbs & Shaw hatte fuenf davon). Eine reicht.
DELETE FROM disc d
 WHERE d.id IN (
   SELECT x.id FROM (
     SELECT d2.id,
            row_number() OVER (PARTITION BY d2.release_id, fa.film_id ORDER BY d2.nr) AS rn
       FROM disc d2
       JOIN fassung fa ON fa.disc_id = d2.id
      WHERE NOT EXISTS (SELECT 1 FROM tonspur t WHERE t.fassung_id = fa.id)
        AND (SELECT count(DISTINCT fa2.film_id) FROM disc d3
               JOIN fassung fa2 ON fa2.disc_id = d3.id
              WHERE d3.release_id = d2.release_id) = 1
   ) x WHERE x.rn > 1);

UPDATE release r
   SET anzahl_discs = greatest(1, (SELECT count(*) FROM disc d WHERE d.release_id = r.id));
