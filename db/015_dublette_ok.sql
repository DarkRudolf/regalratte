SET search_path = film, public;
-- Bewusst doppelt gehaltene Filme (Blu-ray UND UHD) einmal abnicken,
-- damit sie nicht bei jedem Aufruf wieder in der Dublettenliste stehen.
CREATE TABLE IF NOT EXISTS dublette_ok (
  nutzer_id uuid NOT NULL REFERENCES nutzer(id) ON DELETE CASCADE,
  film_id   uuid NOT NULL REFERENCES film(id) ON DELETE CASCADE,
  notiz     text,
  seit      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (nutzer_id, film_id)
);
