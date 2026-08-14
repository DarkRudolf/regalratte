SET search_path = film, public;

-- 1. "Kein Platz mehr frei" verschwindet.
--
-- Der Satz war eine Sackgasse: Marco druckt die Halter nach und nach nach,
-- also muss die Sammlung ueber den heutigen Bestand hinaus geplant werden --
-- genau wie der Einraeumplan das seit heute Morgen tut. Positionen jenseits
-- des letzten gedruckten Halters werden im selben Schema weitergezaehlt.

-- v_nachbarn und v_suche_alle haengen an v_standort, deshalb CASCADE und
-- danach neu anlegen. Reihenfolge zaehlt.
DROP VIEW IF EXISTS v_standort CASCADE;
CREATE VIEW v_standort AS
WITH rang AS (
  SELECT s.id AS sammlung_id, s.nutzer_id, s.zone_id,
         coalesce(s.sortierschluessel, sortierschluessel(r.produkttitel)) AS schluessel,
         row_number() OVER (PARTITION BY s.zone_id
             ORDER BY coalesce(s.sortierschluessel, sortierschluessel(r.produkttitel)))
           AS platz_nr
    FROM sammlung s JOIN release r ON r.id = s.release_id
), halter_lauf AS (
  SELECT h.*,
         sum(h.kapazitaet) OVER (PARTITION BY h.zone_id
             ORDER BY coalesce(h.turm,0), coalesce(h.ebene,0), h.nr
             ROWS UNBOUNDED PRECEDING) AS bis,
         coalesce(sum(h.kapazitaet) OVER (PARTITION BY h.zone_id
             ORDER BY coalesce(h.turm,0), coalesce(h.ebene,0), h.nr
             ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS ab
    FROM halter h
), zonenmass AS (
  -- Bauart der Zone: Kapazitaet je Halter und Ebenen je Turm. Ohne erfassten
  -- Halter gilt die Vorgabe 8 Faecher, 3 Ebenen.
  SELECT z.id AS zone_id,
         coalesce(max(h.kapazitaet), 8) AS je_halter,
         coalesce(max(h.ebene), 3)      AS ebenen,
         coalesce(max(h.turm), 0)       AS tuerme,
         coalesce(max(h.nr), 0)         AS letzte_nr,
         coalesce(sum(h.kapazitaet), 0) AS plaetze
    FROM zone z LEFT JOIN halter h ON h.zone_id = z.id
   GROUP BY z.id
)
SELECT ra.sammlung_id, ra.nutzer_id, ra.zone_id, ra.platz_nr, ra.schluessel,
       z.code AS zone, z.name AS zone_name, z.standort, z.hat_raster,
       coalesce(hl.nr, zm.letzte_nr + ((ra.platz_nr - zm.plaetze - 1) / zm.je_halter + 1)::int)
         AS halter_nr,
       hl.etikett AS halter,
       -- Ueber den Bestand hinaus im selben Schema weiterzaehlen
       coalesce(hl.turm, CASE WHEN z.hat_raster THEN
           zm.tuerme + ((ra.platz_nr - zm.plaetze - 1) / (zm.je_halter * zm.ebenen))::int + 1
         END) AS turm,
       coalesce(hl.ebene, CASE WHEN z.hat_raster THEN
           ((ra.platz_nr - zm.plaetze - 1) / zm.je_halter)::int % zm.ebenen + 1
         END) AS ebene,
       coalesce((ra.platz_nr - hl.ab)::int,
                ((ra.platz_nr - zm.plaetze - 1) % zm.je_halter + 1)::int) AS fach,
       coalesce(hl.kapazitaet, zm.je_halter) AS kapazitaet,
       hl.id IS NULL AND ra.platz_nr > zm.plaetze AS noch_drucken,
       CASE
         WHEN NOT z.hat_raster THEN z.standort || ' · ' || z.name
         WHEN z.hat_raster AND coalesce(hl.turm, 1) IS NOT NULL THEN
           z.standort || ' · Turm '
           || coalesce(hl.turm, zm.tuerme + ((ra.platz_nr - zm.plaetze - 1)
                / (zm.je_halter * zm.ebenen))::int + 1)
           || ' · Ebene '
           || coalesce(hl.ebene, ((ra.platz_nr - zm.plaetze - 1) / zm.je_halter)::int % zm.ebenen + 1)
           || ' · Platz '
           || coalesce((ra.platz_nr - hl.ab)::int,
                       ((ra.platz_nr - zm.plaetze - 1) % zm.je_halter + 1)::int)
         ELSE z.standort || ' · Halter '
           || coalesce(hl.nr, zm.letzte_nr + ((ra.platz_nr - zm.plaetze - 1) / zm.je_halter + 1)::int)
           || ' · Fach '
           || coalesce((ra.platz_nr - hl.ab)::int,
                       ((ra.platz_nr - zm.plaetze - 1) % zm.je_halter + 1)::int)
       END AS wo
  FROM rang ra
  JOIN zone z ON z.id = ra.zone_id
  JOIN zonenmass zm ON zm.zone_id = ra.zone_id
  LEFT JOIN halter_lauf hl ON hl.zone_id = ra.zone_id
       AND ra.platz_nr > hl.ab AND ra.platz_nr <= hl.bis;

GRANT SELECT ON v_standort TO fs_api;

-- Die abhaengigen Sichten wieder aufbauen (das CASCADE oben hat sie mitgenommen).
CREATE VIEW v_nachbarn AS
SELECT st.sammlung_id,
       lag(r.produkttitel)  OVER (PARTITION BY st.zone_id ORDER BY st.platz_nr) AS davor,
       lead(r.produkttitel) OVER (PARTITION BY st.zone_id ORDER BY st.platz_nr) AS danach
  FROM v_standort st
  JOIN sammlung s ON s.id = st.sammlung_id
  JOIN release  r ON r.id = s.release_id;

GRANT SELECT ON v_nachbarn TO fs_api;

CREATE VIEW v_suche_alle AS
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



-- 2. Der Keller bekommt dieselben Halter wie das Wohnzimmer.
--
-- Bisher: 4 Stueck "parametric-10" mit 10 Faechern, flach durchnummeriert.
-- Neu: dasselbe Stapelmodul mit 8 Faechern, in Tuermen zu 3 Ebenen.
-- Die vier vorhandenen entsprechen einem Turm plus einer Ebene.
UPDATE zone SET hat_raster = true WHERE code = 'K1';

UPDATE halter h
   SET bauart = 'stackable-8', kapazitaet = 8,
       turm  = ((h.nr - 1) / 3) + 1,
       ebene = ((h.nr - 1) % 3) + 1
 WHERE h.zone_id = (SELECT id FROM zone WHERE code = 'K1')
   AND h.bauart <> 'stackable-8';
