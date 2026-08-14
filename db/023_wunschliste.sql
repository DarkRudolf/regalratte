SET search_path = film, public;

-- Wunschliste scharf schalten.
--
-- Tabelle und View gibt es seit dem ersten Entwurf, benutzt wurden sie nie.
-- Zwei Dinge fehlten:
--
-- 1. Ein Wunsch braucht kein Release. Marco fotografiert im Media Markt eine
--    Huelle, die er NICHT besitzt -- dafuer ein Release anzulegen waere falsch,
--    das ist die Sammlung. Also darf ein Wunsch auch nur aus Titel, Foto und
--    Link bestehen.
-- 2. Preise hingen am Release. Sie muessen am Wunsch haengen, sonst kann ein
--    Wunsch ohne Release keinen Preis haben.

ALTER TABLE wunsch
  ADD COLUMN IF NOT EXISTS titel      text,
  ADD COLUMN IF NOT EXISTS medium     medium_t,
  ADD COLUMN IF NOT EXISTS foto_pfad  text,
  ADD COLUMN IF NOT EXISTS link       text,
  ADD COLUMN IF NOT EXISTS quelle     text NOT NULL DEFAULT 'hand';

-- Der alte Zwang "film_id ODER release_id" faellt: ein Titel reicht.
ALTER TABLE wunsch DROP CONSTRAINT IF EXISTS wunsch_hat_ziel;
ALTER TABLE wunsch ADD CONSTRAINT wunsch_hat_ziel
  CHECK (film_id IS NOT NULL OR release_id IS NOT NULL
         OR (titel IS NOT NULL AND length(titel) > 1));

ALTER TABLE preisbeobachtung
  ADD COLUMN IF NOT EXISTS wunsch_id uuid REFERENCES wunsch(id) ON DELETE CASCADE,
  ADD COLUMN IF NOT EXISTS verfuegbar boolean,
  ALTER COLUMN release_id DROP NOT NULL;

ALTER TABLE preisbeobachtung DROP CONSTRAINT IF EXISTS preis_hat_ziel;
ALTER TABLE preisbeobachtung ADD CONSTRAINT preis_hat_ziel
  CHECK (release_id IS NOT NULL OR wunsch_id IS NOT NULL);

CREATE INDEX IF NOT EXISTS preis_wunsch_zeit
  ON preisbeobachtung (wunsch_id, gesehen_am DESC);

-- Ein Haendler je Wunsch soll nicht doppelt am selben Tag stehen.
-- gesehen_am::date ist nicht IMMUTABLE (haengt an der Zeitzone), taugt also
-- nicht fuer einen Index. Stattdessen ein eigenes Datumsfeld.
ALTER TABLE preisbeobachtung
  ADD COLUMN IF NOT EXISTS tag date NOT NULL DEFAULT current_date;
CREATE UNIQUE INDEX IF NOT EXISTS preis_taeglich
  ON preisbeobachtung (wunsch_id, haendler, tag)
  WHERE wunsch_id IS NOT NULL;

-- Neue Sicht: Preise ueber wunsch_id ODER release_id, Bestpreis und Rat.
-- CREATE OR REPLACE kann Spalten nicht umbenennen -- die alte Sicht muss weg.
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
  SELECT zu_wunsch, min(preis_cent) AS bestpreis, count(*) AS messungen
    FROM preise
   WHERE zu_wunsch IS NOT NULL AND gesehen_am > now() - interval '1 year'
   GROUP BY zu_wunsch
)
SELECT w.id, w.nutzer_id, w.prioritaet, w.zielpreis_cent, w.notiz,
       w.link, w.foto_pfad, w.quelle, w.medium, w.erstellt_am,
       coalesce(w.titel, fi.titel, r.produkttitel) AS titel,
       fi.jahr, fi.poster_pfad, fi.beschreibung, fi.tmdb_id,
       r.verpackung, r.erschienen_am,
       l.preis_cent AS aktuell_cent, l.haendler, l.url AS preis_url, l.gesehen_am,
       t.bestpreis AS bestpreis_cent, coalesce(t.messungen, 0) AS messungen,
       -- Habe ich den Film schon? Dann ist es hoechstens ein Formatwechsel.
       EXISTS (SELECT 1 FROM sammlung s
                 JOIN disc d  ON d.release_id = s.release_id
                 JOIN fassung fa ON fa.disc_id = d.id
                WHERE fa.film_id = w.film_id) AS habe_ich_schon,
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
 WHERE w.erledigt_am IS NULL
 ORDER BY w.prioritaet, coalesce(w.titel, fi.titel, r.produkttitel);

GRANT SELECT, INSERT, UPDATE, DELETE ON wunsch, preisbeobachtung TO fs_api;
GRANT SELECT ON v_wunschliste TO fs_api;
