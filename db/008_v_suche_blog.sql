SET search_path = film, public;
DROP VIEW IF EXISTS v_suche CASCADE;

-- Wie 005, zusaetzlich blog_status fuer die Trefferkarte
CREATE VIEW v_suche AS
SELECT s.id AS sammlung_id, s.nutzer_id,
       (SELECT te.status FROM test te WHERE te.sammlung_id = s.id) AS blog_status,
       r.id AS release_id, r.ean, r.produkttitel, r.verpackung, r.label,
       fi.id AS film_id, fi.titel, fi.jahr, fi.genres, fi.poster_pfad,
       fi.beschreibung, fi.reihe, fi.tmdb_wertung,
       d.medium, fa.laufzeit_min, fa.aufloesung, fa.seitenverhaeltnis, fa.hdr,
       st.wo, st.zone, st.halter, st.fach, st.turm, st.ebene,
       nb.davor, nb.danach,
       (SELECT string_agg(p.name, ', ' ORDER BY m.reihenfolge)
          FROM mitwirkung m JOIN person p ON p.id = m.person_id
         WHERE m.film_id = fi.id AND m.art = 'regie') AS regie,
       (SELECT string_agg(p.name, ', ' ORDER BY m.reihenfolge)
          FROM mitwirkung m JOIN person p ON p.id = m.person_id
         WHERE m.film_id = fi.id AND m.art = 'schauspieler' AND m.reihenfolge < 5) AS besetzung,
       (SELECT string_agg(t.sprache || coalesce(' ' || t.codec, ' ?')
                          || coalesce(' ' || t.kanaele, ''), ' · ')
          FROM tonspur t WHERE t.fassung_id = fa.id) AS ton,
       (SELECT bool_or(t.strittig) FROM tonspur t WHERE t.fassung_id = fa.id) AS ton_strittig
  FROM sammlung s
  JOIN release r  ON r.id = s.release_id
  LEFT JOIN disc d    ON d.release_id = r.id AND d.nr = 1
  LEFT JOIN fassung fa ON fa.disc_id = d.id
  LEFT JOIN film fi   ON fi.id = fa.film_id
  LEFT JOIN v_standort st ON st.sammlung_id = s.id
  LEFT JOIN v_nachbarn nb ON nb.sammlung_id = s.id;
