
SET search_path = film;

CREATE OR REPLACE VIEW film.v_wunschliste AS
WITH preise AS (
    SELECT p.id, p.release_id, p.haendler, p.preis_cent, p.url, p.gesehen_am,
           p.wunsch_id, p.verfuegbar, p.tag,
           COALESCE(p.wunsch_id, w2.id) AS zu_wunsch
      FROM preisbeobachtung p
      LEFT JOIN wunsch w2 ON w2.release_id = p.release_id AND p.wunsch_id IS NULL
), letzter AS (
    SELECT DISTINCT ON (preise.zu_wunsch) preise.zu_wunsch, preise.preis_cent,
           preise.haendler, preise.url, preise.gesehen_am
      FROM preise
     WHERE preise.zu_wunsch IS NOT NULL
     ORDER BY preise.zu_wunsch, preise.gesehen_am DESC
), tief AS (
    SELECT preise.zu_wunsch, min(preise.preis_cent) AS bestpreis,
           max(preise.preis_cent) AS hoechst, count(*) AS messungen
      FROM preise
     WHERE preise.zu_wunsch IS NOT NULL
       AND preise.gesehen_am > (now() - '1 year'::interval)
     GROUP BY preise.zu_wunsch
), verlauf AS (
    SELECT x.zu_wunsch,
           json_agg(json_build_object('cent', x.preis_cent, 'am', x.gesehen_am)
                    ORDER BY x.gesehen_am) AS punkte
      FROM ( SELECT preise.zu_wunsch, preise.preis_cent, preise.gesehen_am,
                    row_number() OVER (PARTITION BY preise.zu_wunsch
                                       ORDER BY preise.gesehen_am DESC) AS rn
               FROM preise
              WHERE preise.zu_wunsch IS NOT NULL) x
     WHERE x.rn <= 12
     GROUP BY x.zu_wunsch
), mit_medium AS (
    -- Preise mit abgeleitetem Medium aus dem Haendler-Label
    SELECT zu_wunsch, haendler, preis_cent, url, gesehen_am,
           CASE WHEN haendler ILIKE '%UHD%' OR haendler ILIKE '%4K%' THEN 'UHD'
                WHEN haendler ILIKE '%Blu-ray%' THEN 'BD' END AS medium
      FROM preise
     WHERE zu_wunsch IS NOT NULL
), je_haendler AS (
    -- neueste Messung je (Wunsch, Haendler)
    SELECT DISTINCT ON (zu_wunsch, haendler)
           zu_wunsch, haendler, preis_cent, url, medium
      FROM mit_medium
     WHERE medium IS NOT NULL
     ORDER BY zu_wunsch, haendler, gesehen_am DESC
), akt AS (
    -- guenstigster Shop je (Wunsch, Medium) im aktuellen Stand
    SELECT DISTINCT ON (zu_wunsch, medium)
           zu_wunsch, medium, preis_cent, haendler, url
      FROM je_haendler
     ORDER BY zu_wunsch, medium, preis_cent ASC
), hist AS (
    -- historischer Tiefstpreis + Messzahl je (Wunsch, Medium), letztes Jahr
    SELECT zu_wunsch, medium, min(preis_cent) AS best, count(*) AS mess
      FROM mit_medium
     WHERE medium IS NOT NULL AND gesehen_am > (now() - '1 year'::interval)
     GROUP BY zu_wunsch, medium
), mp AS (
    SELECT w2.id AS zu_wunsch,
       max(CASE WHEN a.medium='BD'  THEN a.preis_cent END) AS bd_cent,
       max(CASE WHEN a.medium='BD'  THEN a.haendler   END) AS bd_haendler,
       max(CASE WHEN a.medium='BD'  THEN a.url        END) AS bd_url,
       max(CASE WHEN a.medium='UHD' THEN a.preis_cent END) AS uhd_cent,
       max(CASE WHEN a.medium='UHD' THEN a.haendler   END) AS uhd_haendler,
       max(CASE WHEN a.medium='UHD' THEN a.url        END) AS uhd_url
      FROM wunsch w2 LEFT JOIN akt a ON a.zu_wunsch = w2.id
     GROUP BY w2.id
), hp AS (
    SELECT w2.id AS zu_wunsch,
       max(CASE WHEN h.medium='BD'  THEN h.best END) AS bd_best,
       max(CASE WHEN h.medium='BD'  THEN h.mess END) AS bd_mess,
       max(CASE WHEN h.medium='UHD' THEN h.best END) AS uhd_best,
       max(CASE WHEN h.medium='UHD' THEN h.mess END) AS uhd_mess
      FROM wunsch w2 LEFT JOIN hist h ON h.zu_wunsch = w2.id
     GROUP BY w2.id
)
SELECT w.id, w.nutzer_id, w.prioritaet, w.zielpreis_cent, w.notiz, w.link,
       w.foto_pfad, w.quelle, w.medium, w.erstellt_am,
       COALESCE(w.titel, fi.titel, r.produkttitel) AS titel,
       fi.jahr, fi.poster_pfad, fi.beschreibung, fi.tmdb_id,
       r.verpackung, r.erschienen_am,
       l.preis_cent AS aktuell_cent, l.haendler, l.url AS preis_url, l.gesehen_am,
       t.bestpreis AS bestpreis_cent, t.hoechst AS hoechstpreis_cent,
       COALESCE(t.messungen, 0::bigint) AS messungen,
       COALESCE(v.punkte, '[]'::json) AS verlauf,
       GREATEST(0, (EXTRACT(epoch FROM now() - w.erstellt_am) / 2592000::numeric)::integer) AS monate_auf_liste,
       ( SELECT array_agg(DISTINCT d.medium::text)
           FROM sammlung s JOIN disc d ON d.release_id = s.release_id
           JOIN fassung fa ON fa.disc_id = d.id
          WHERE fa.film_id = w.film_id) AS habe_medien,
       ( SELECT st.wo FROM sammlung s JOIN disc d ON d.release_id = s.release_id
           JOIN fassung fa ON fa.disc_id = d.id
           LEFT JOIN v_standort st ON st.sammlung_id = s.id
          WHERE fa.film_id = w.film_id LIMIT 1) AS habe_wo,
       mp.bd_cent, mp.bd_haendler, mp.bd_url,
       mp.uhd_cent, mp.uhd_haendler, mp.uhd_url,
       hp.bd_best AS bd_best_cent, COALESCE(hp.bd_mess, 0) AS bd_mess,
       hp.uhd_best AS uhd_best_cent, COALESCE(hp.uhd_mess, 0) AS uhd_mess,
       CASE
         WHEN mp.bd_cent IS NULL AND mp.uhd_cent IS NULL AND l.preis_cent IS NULL THEN 'kein Preis bekannt'::text
         WHEN w.zielpreis_cent IS NOT NULL
              AND (mp.bd_cent <= w.zielpreis_cent OR mp.uhd_cent <= w.zielpreis_cent)
              THEN 'kaufen — Zielpreis erreicht'::text
         WHEN (hp.bd_mess >= 3 AND mp.bd_cent <= hp.bd_best)
              OR (hp.uhd_mess >= 3 AND mp.uhd_cent <= hp.uhd_best)
              THEN 'kaufen — Tiefstand'::text
         WHEN r.erschienen_am IS NOT NULL AND r.erschienen_am > (CURRENT_DATE - '6 mons'::interval)
              THEN 'warten — fällt erfahrungsgemäß noch'::text
         ELSE 'warten'::text
       END AS rat
  FROM wunsch w
  LEFT JOIN film fi ON fi.id = w.film_id
  LEFT JOIN release r ON r.id = w.release_id
  LEFT JOIN letzter l ON l.zu_wunsch = w.id
  LEFT JOIN tief t ON t.zu_wunsch = w.id
  LEFT JOIN verlauf v ON v.zu_wunsch = w.id
  LEFT JOIN mp ON mp.zu_wunsch = w.id
  LEFT JOIN hp ON hp.zu_wunsch = w.id
 WHERE w.erledigt_am IS NULL
 ORDER BY w.prioritaet, (COALESCE(w.titel, fi.titel, r.produkttitel));
