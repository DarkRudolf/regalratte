SET search_path = film, public;

-- Eine Huelle mit mehreren Filmen ist eine Box -- auch wenn "amaray" dransteht.
--
-- Der Plan wollte den Herrn der Ringe (3 Filme) und Die Tribute von Panem
-- (4 Filme) in ein 13-mm-Fach im Wohnzimmer stellen. Beide standen als
-- `amaray` in der Datenbank, weil die Verpackung nie korrigiert wurde -- die
-- Zonenregel schaut aber genau darauf.
--
-- Verlaesslicher als das Etikett ist die Zahl der enthaltenen Filme: Wer drei
-- Filme in einer Huelle hat, hat keine Standard-Amaray in der Hand. Mediabooks,
-- Digipaks und Steelbooks bleiben ausgenommen -- die haben ihre eigene Zone und
-- passen dort auch mit zwei Filmen hinein (Baby Assassins 1+2).

CREATE OR REPLACE FUNCTION zone_fuer_release(p_release uuid)
RETURNS text LANGUAGE plpgsql STABLE AS $$
DECLARE
  v_verpackung    verpackung_t;
  v_breite        numeric;
  v_hat_uhd       boolean;
  v_filme         int;
  v_ist_franchise boolean;
  v_uhd_im_haus   boolean;
BEGIN
  SELECT r.verpackung, r.breite_mm,
         EXISTS (SELECT 1 FROM disc d WHERE d.release_id = r.id AND d.medium = 'uhd')
    INTO v_verpackung, v_breite, v_hat_uhd
  FROM release r WHERE r.id = p_release;

  IF NOT FOUND THEN RETURN NULL; END IF;

  v_filme := filme_in_huelle(p_release);

  SELECT EXISTS (
    SELECT 1 FROM disc d
      JOIN fassung fa  ON fa.disc_id = d.id
      JOIN fassung fa2 ON fa2.film_id = fa.film_id
      JOIN disc d2     ON d2.id = fa2.disc_id
     WHERE d.release_id = p_release AND d2.medium = 'uhd'
  ) INTO v_uhd_im_haus;

  SELECT EXISTS (
    SELECT 1 FROM disc d
      JOIN fassung fa ON fa.disc_id = d.id
      JOIN film_schlagwort fs ON fs.film_id = fa.film_id
      JOIN franchise fr ON fr.schlagwort_id = fs.schlagwort_id
     WHERE d.release_id = p_release
  ) INTO v_ist_franchise;

  IF v_verpackung = 'steelbook'                          THEN RETURN 'S1'; END IF;
  IF v_verpackung IN ('mediabook','digibook','digipak')  THEN RETURN 'M1'; END IF;
  IF v_verpackung IN ('box','schuber')                   THEN RETURN 'W2'; END IF;
  -- Mehrere Filme in einer Huelle: Box, egal was auf dem Etikett steht.
  IF v_filme > 1                                         THEN RETURN 'W2'; END IF;
  IF v_hat_uhd                                           THEN RETURN 'W1'; END IF;
  IF v_ist_franchise AND NOT v_uhd_im_haus
     AND erste_huelle_fuer_film(p_release)               THEN RETURN 'W1'; END IF;
  IF reihe_im_wohnzimmer(p_release)                      THEN RETURN 'W1'; END IF;
  IF v_verpackung IN ('slim','amaray','sonstige')
     AND (v_breite IS NULL OR v_breite <= 15.0)          THEN RETURN 'K1'; END IF;
  IF v_verpackung = 'doppel' OR (v_breite IS NOT NULL AND v_breite > 15.0)
                                                         THEN RETURN 'K2'; END IF;
  RETURN 'K1';
END $$;

-- Bumblebee gehoert fuer Marco zu Transformers. TMDB fuehrt ihn als Spin-off
-- ohne Collection -- wie bei Hobbs & Shaw von Hand anhaengen.
UPDATE film fi SET reihe_id = 8650, reihe = 'Transformers Filmreihe'
 WHERE fi.titel ILIKE 'Bumblebee%' AND fi.reihe_id IS NULL;

INSERT INTO reihe_teil (reihe_id, tmdb_id, titel, jahr, laufzeit, poster, reihenfolge)
SELECT 8650, fi.tmdb_id, fi.titel, fi.jahr, fi.laufzeit_tmdb, fi.poster_pfad, 99
  FROM film fi WHERE fi.titel ILIKE 'Bumblebee%' AND fi.tmdb_id IS NOT NULL
ON CONFLICT (reihe_id, tmdb_id) DO UPDATE
  SET titel = EXCLUDED.titel, jahr = EXCLUDED.jahr, poster = EXCLUDED.poster;

UPDATE film.sammlung s
   SET zone_id = z.id
  FROM film.zone z
 WHERE z.nutzer_id = s.nutzer_id
   AND z.code = film.zone_fuer_release(s.release_id)
   AND (s.zone_id IS DISTINCT FROM z.id);
