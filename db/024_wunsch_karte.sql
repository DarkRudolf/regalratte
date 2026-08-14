SET search_path = film, public;

-- Die Wunschkarte aus dem Handy-Entwurf braucht drei Dinge mehr:
--   1. den Preisverlauf als kleine Balkenreihe
--   2. was ich von dem Film schon habe (Medium + Regalplatz)
--   3. wie lange er schon auf der Liste steht -- "steht seit 14 Monaten"

DROP VIEW IF EXISTS v_wunschliste;
CREATE VIEW v_wunschliste AS
WITH preise AS (
  SELECT p.*, coalesce(p.wunsch_id, w2.id) AS zu_wunsch
    FROM preisbeobachtung p
    LEFT JOIN wunsch w2 ON w2.release_id = p.release_id AND p.wunsch_id IS NULL
), letzter AS (
  SELECT DISTINCT ON (zu_wunsch) zu_wunsch, preis_cent, haendler, url, gesehen_am
    FROM preise WHERE zu_wunsch IS NOT NULL
   ORDER BY zu_wunsch, gesehen_am DESC
), tief AS (
  SELECT zu_wunsch, min(preis_cent) AS bestpreis, max(preis_cent) AS hoechst,
         count(*) AS messungen
    FROM preise
   WHERE zu_wunsch IS NOT NULL AND gesehen_am > now() - interval '1 year'
   GROUP BY zu_wunsch
), verlauf AS (
  -- Die letzten zwoelf Messungen, aelteste zuerst -- das ist die Balkenreihe.
  SELECT zu_wunsch, json_agg(json_build_object('cent', preis_cent, 'am', gesehen_am)
                             ORDER BY gesehen_am) AS punkte
    FROM (SELECT zu_wunsch, preis_cent, gesehen_am,
                 row_number() OVER (PARTITION BY zu_wunsch ORDER BY gesehen_am DESC) AS rn
            FROM preise WHERE zu_wunsch IS NOT NULL) x
   WHERE rn <= 12 GROUP BY zu_wunsch
)
SELECT w.id, w.nutzer_id, w.prioritaet, w.zielpreis_cent, w.notiz,
       w.link, w.foto_pfad, w.quelle, w.medium, w.erstellt_am,
       coalesce(w.titel, fi.titel, r.produkttitel) AS titel,
       fi.jahr, fi.poster_pfad, fi.beschreibung, fi.tmdb_id,
       r.verpackung, r.erschienen_am,
       l.preis_cent AS aktuell_cent, l.haendler, l.url AS preis_url, l.gesehen_am,
       t.bestpreis AS bestpreis_cent, t.hoechst AS hoechstpreis_cent,
       coalesce(t.messungen, 0) AS messungen,
       coalesce(v.punkte, '[]'::json) AS verlauf,
       -- Wie lange steht er schon auf der Liste?
       greatest(0, (extract(epoch FROM now() - w.erstellt_am) / 2592000)::int) AS monate_auf_liste,
       -- Habe ich den Film schon? Wenn ja: in welchen Medien und wo.
       (SELECT array_agg(DISTINCT d.medium::text)
          FROM sammlung s JOIN disc d ON d.release_id = s.release_id
          JOIN fassung fa ON fa.disc_id = d.id
         WHERE fa.film_id = w.film_id) AS habe_medien,
       (SELECT st.wo FROM sammlung s
          JOIN disc d ON d.release_id = s.release_id
          JOIN fassung fa ON fa.disc_id = d.id
          LEFT JOIN v_standort st ON st.sammlung_id = s.id
         WHERE fa.film_id = w.film_id LIMIT 1) AS habe_wo,
       CASE
         WHEN l.preis_cent IS NULL THEN 'kein Preis bekannt'
         WHEN w.zielpreis_cent IS NOT NULL AND l.preis_cent <= w.zielpreis_cent
           THEN 'kaufen — Zielpreis erreicht'
         WHEN t.bestpreis IS NOT NULL AND t.messungen >= 3 AND l.preis_cent <= t.bestpreis
           THEN 'kaufen — Tiefstand'
         WHEN r.erschienen_am IS NOT NULL AND r.erschienen_am > current_date - interval '6 months'
           THEN 'warten — fällt erfahrungsgemäß noch'
         ELSE 'warten'
       END AS rat
  FROM wunsch w
  LEFT JOIN film fi     ON fi.id = w.film_id
  LEFT JOIN release r   ON r.id = w.release_id
  LEFT JOIN letzter l   ON l.zu_wunsch = w.id
  LEFT JOIN tief t      ON t.zu_wunsch = w.id
  LEFT JOIN verlauf v   ON v.zu_wunsch = w.id
 WHERE w.erledigt_am IS NULL
 ORDER BY w.prioritaet, coalesce(w.titel, fi.titel, r.produkttitel);

GRANT SELECT ON v_wunschliste TO fs_api;
