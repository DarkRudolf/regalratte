SET search_path = film, public;

-- Der Plan ist die Autoritaet, nicht die Ableitung in SQL.
--
-- Bis hierher rechnete `v_standort` die Position selbst aus: Huellen der Reihe
-- nach durch die Halter zaehlen. Der Einraeumplan kennt aber zusaetzlich die
-- Luft nach Reihen und die freigehaltenen Reservefaecher -- und kam damit auf
-- andere Plaetze. Zwei Rechnungen, zwei Antworten, und die Karte widersprach
-- dem Ausdruck.
--
-- Loesung: "Sortierung uebernehmen" schreibt die Position mit. Wo sie steht,
-- gilt sie; sonst faellt v_standort auf die alte Berechnung zurueck (z.B. fuer
-- frisch bestaetigte Huellen, bevor der Plan wieder lief).

ALTER TABLE sammlung
  ADD COLUMN IF NOT EXISTS platz_turm  integer,
  ADD COLUMN IF NOT EXISTS platz_ebene integer,
  ADD COLUMN IF NOT EXISTS platz_fach  integer,
  ADD COLUMN IF NOT EXISTS platz_wo    text,
  ADD COLUMN IF NOT EXISTS platz_nr_fest integer;

DROP VIEW IF EXISTS v_standort CASCADE;
CREATE VIEW v_standort AS
WITH rang AS (
  SELECT s.id AS sammlung_id, s.nutzer_id, s.zone_id,
         s.platz_turm, s.platz_ebene, s.platz_fach, s.platz_wo, s.platz_nr_fest,
         coalesce(s.sortierschluessel, sortierschluessel(r.produkttitel)) AS schluessel,
         row_number() OVER (PARTITION BY s.zone_id
             ORDER BY coalesce(s.sortierschluessel, sortierschluessel(r.produkttitel)))
           AS lauf_nr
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
  SELECT z.id AS zone_id,
         coalesce(max(h.kapazitaet), 8) AS je_halter,
         coalesce(max(h.ebene), 3)      AS ebenen,
         coalesce(max(h.turm), 0)       AS tuerme,
         coalesce(max(h.nr), 0)         AS letzte_nr,
         coalesce(sum(h.kapazitaet), 0) AS plaetze
    FROM zone z LEFT JOIN halter h ON h.zone_id = z.id
   GROUP BY z.id
)
SELECT ra.sammlung_id, ra.nutzer_id, ra.zone_id,
       coalesce(ra.platz_nr_fest, ra.lauf_nr) AS platz_nr,
       ra.schluessel,
       z.code AS zone, z.name AS zone_name, z.standort, z.hat_raster,
       coalesce(hl.nr, zm.letzte_nr + ((ra.lauf_nr - zm.plaetze - 1) / zm.je_halter + 1)::int)
         AS halter_nr,
       hl.etikett AS halter,
       coalesce(ra.platz_turm, hl.turm) AS turm,
       coalesce(ra.platz_ebene, hl.ebene) AS ebene,
       coalesce(ra.platz_fach, (ra.lauf_nr - hl.ab)::int,
                ((ra.lauf_nr - zm.plaetze - 1) % zm.je_halter + 1)::int) AS fach,
       coalesce(hl.kapazitaet, zm.je_halter) AS kapazitaet,
       z.hat_raster AND hl.id IS NULL AND ra.platz_nr_fest IS NULL
         AND ra.lauf_nr > zm.plaetze AS noch_drucken,
       coalesce(
         ra.platz_wo,
         CASE
           WHEN NOT z.hat_raster THEN
             z.standort || ' · ' || z.name || ' · Platz ' || ra.lauf_nr
           ELSE
             z.standort || ' · Turm '
             || coalesce(hl.turm, zm.tuerme + ((ra.lauf_nr - zm.plaetze - 1)
                  / (zm.je_halter * zm.ebenen))::int + 1)
             || ' · Ebene '
             || coalesce(hl.ebene, ((ra.lauf_nr - zm.plaetze - 1) / zm.je_halter)::int % zm.ebenen + 1)
             || ' · Platz '
             || coalesce((ra.lauf_nr - hl.ab)::int,
                         ((ra.lauf_nr - zm.plaetze - 1) % zm.je_halter + 1)::int)
         END) AS wo
  FROM rang ra
  JOIN zone z ON z.id = ra.zone_id
  JOIN zonenmass zm ON zm.zone_id = ra.zone_id
  LEFT JOIN halter_lauf hl ON hl.zone_id = ra.zone_id
       AND ra.lauf_nr > hl.ab AND ra.lauf_nr <= hl.bis;

GRANT SELECT ON v_standort TO fs_api;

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
