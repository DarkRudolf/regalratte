-- Standort wird BERECHNET, nicht fest vergeben.
--
-- Grund: solange die Sammlung waechst, wuerde jede feste Platzzuweisung beim
-- naechsten Neuzugang veralten. Die Position ergibt sich aus dem Rang in der
-- Sortierung und den Kapazitaeten der Halter -- sie stimmt damit immer.

BEGIN;
SET search_path = film, public;

CREATE OR REPLACE VIEW v_standort AS
WITH rang AS (
  SELECT s.id AS sammlung_id, s.nutzer_id, s.zone_id,
         coalesce(s.sortierschluessel, sortierschluessel(r.produkttitel)) AS schluessel,
         row_number() OVER (
           PARTITION BY s.zone_id
           ORDER BY coalesce(s.sortierschluessel, sortierschluessel(r.produkttitel))
         ) AS platz_nr
    FROM sammlung s
    JOIN release r ON r.id = s.release_id
), halter_lauf AS (
  SELECT h.id, h.zone_id, h.nr, h.bauart, h.kapazitaet, h.turm, h.ebene, h.etikett,
         -- Wachstumsrichtung: Ebene 1 unten faengt an, oben wird angebaut
         sum(h.kapazitaet) OVER (
           PARTITION BY h.zone_id ORDER BY coalesce(h.turm,0), coalesce(h.ebene,0), h.nr
           ROWS UNBOUNDED PRECEDING
         ) AS bis,
         coalesce(sum(h.kapazitaet) OVER (
           PARTITION BY h.zone_id ORDER BY coalesce(h.turm,0), coalesce(h.ebene,0), h.nr
           ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
         ), 0) AS ab
    FROM halter h
)
SELECT ra.sammlung_id, ra.nutzer_id, ra.zone_id, ra.platz_nr, ra.schluessel,
       z.code AS zone, z.name AS zone_name, z.standort, z.hat_raster,
       hl.nr AS halter_nr, hl.etikett AS halter, hl.turm, hl.ebene,
       (ra.platz_nr - hl.ab)::int AS fach,
       hl.kapazitaet,
       CASE
         WHEN NOT z.hat_raster THEN z.standort || ' · ' || z.name
         WHEN hl.id IS NULL    THEN z.standort || ' · kein Platz mehr frei'
         WHEN hl.turm IS NOT NULL
              THEN z.standort || ' · Turm ' || hl.turm || ' · Ebene ' || hl.ebene
                   || ' · Platz ' || (ra.platz_nr - hl.ab)
         ELSE z.standort || ' · Halter ' || hl.nr || ' · Fach ' || (ra.platz_nr - hl.ab)
       END AS wo
  FROM rang ra
  JOIN zone z ON z.id = ra.zone_id
  LEFT JOIN halter_lauf hl ON hl.zone_id = ra.zone_id
       AND ra.platz_nr > hl.ab AND ra.platz_nr <= hl.bis;

COMMENT ON VIEW v_standort IS
  'Regalplatz aus Sortierrang und Halterkapazitaeten berechnet. Waechst die '
  'Sammlung, verschieben sich die Plaetze automatisch mit.';

-- Nachbarn: die Antwort beim Einsortieren ist ein Nachbar, keine Nummer.
CREATE OR REPLACE VIEW v_nachbarn AS
SELECT st.sammlung_id,
       lag(r.produkttitel)  OVER (PARTITION BY st.zone_id ORDER BY st.platz_nr) AS davor,
       lead(r.produkttitel) OVER (PARTITION BY st.zone_id ORDER BY st.platz_nr) AS danach
  FROM v_standort st
  JOIN sammlung s ON s.id = st.sammlung_id
  JOIN release  r ON r.id = s.release_id;

-- Suchsicht: ein Film, alles Wichtige, plus wo er steht.
CREATE OR REPLACE VIEW v_suche AS
SELECT s.id AS sammlung_id, s.nutzer_id,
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

COMMIT;
