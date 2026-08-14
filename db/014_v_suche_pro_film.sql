SET search_path = film, public;
DROP VIEW IF EXISTS v_suche CASCADE;

-- Eine Zeile je FILM, nicht je Huelle. Boxsets tauchen dadurch mit allen
-- Teilen einzeln auf -- vorher zeigte die Suche nur Disc 1 einer 5er-Box.
-- Der Standort bleibt der der Huelle: UHD im Wohnzimmer, Blu-ray im Keller.
CREATE VIEW v_suche AS
SELECT s.id AS sammlung_id, s.nutzer_id, fa.id AS fassung_id,
       (SELECT te.status FROM test te WHERE te.sammlung_id = s.id) AS blog_status,
       r.id AS release_id, r.ean, r.produkttitel, r.verpackung, r.label,
       r.anzahl_discs,
       (r.anzahl_discs > 1) AS in_box,
       CASE WHEN r.anzahl_discs > 1 THEN r.produkttitel END AS box_titel,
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
         WHERE m.film_id = fi.id AND m.art = 'schauspieler' AND m.reihenfolge < 5) AS besetzung,
       (SELECT string_agg(t.sprache || coalesce(' ' || t.codec, ' ?')
                          || coalesce(' ' || t.kanaele, ''), ' · ')
          FROM tonspur t WHERE t.fassung_id = fa.id) AS ton,
       (SELECT bool_or(t.strittig) FROM tonspur t WHERE t.fassung_id = fa.id) AS ton_strittig
  FROM sammlung s
  JOIN release r ON r.id = s.release_id
  LEFT JOIN disc d ON d.release_id = r.id
  LEFT JOIN fassung fa ON fa.disc_id = d.id
  LEFT JOIN film fi ON fi.id = fa.film_id
  LEFT JOIN v_standort st ON st.sammlung_id = s.id
  LEFT JOIN v_nachbarn nb ON nb.sammlung_id = s.id;
