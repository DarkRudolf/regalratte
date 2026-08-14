SET search_path = film, public;

-- Reihen bleiben komplett im Wohnzimmer.
--
-- Marcos Regel: "Wohnzimmer UHDs + Blu-ray auffuellen um Franchise zu fuellen".
-- Also: John Wick 1 liegt nur als Blu-ray vor, 2 und 3 als UHD, dazu Ballerina
-- -- alle vier stehen zusammen im Wohnzimmer. Es waere unsinnig, Teil 1 in den
-- Keller zu verbannen und die Reihe damit auseinanderzureissen.
--
-- Bisher galt das nur fuer `franchise` (also praktisch nur Marvel). Jetzt fuer
-- jede TMDB-Reihe, von der mindestens eine Huelle als UHD im Haus ist.

CREATE OR REPLACE FUNCTION reihe_im_wohnzimmer(p_release uuid)
RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT EXISTS (
    SELECT 1
      FROM disc d
      JOIN fassung fa ON fa.disc_id = d.id
      JOIN film fi    ON fi.id = fa.film_id
     WHERE d.release_id = p_release
       AND fi.reihe_id IS NOT NULL
       -- irgendeine Huelle derselben Reihe ist UHD
       AND EXISTS (
         SELECT 1 FROM film fi2
           JOIN fassung fa2 ON fa2.film_id = fi2.id
           JOIN disc d2     ON d2.id = fa2.disc_id
          WHERE fi2.reihe_id = fi.reihe_id AND d2.medium = 'uhd')
  );
$$;

GRANT EXECUTE ON FUNCTION reihe_im_wohnzimmer(uuid) TO fs_api;

CREATE OR REPLACE FUNCTION zone_fuer_release(p_release uuid)
RETURNS text LANGUAGE plpgsql STABLE AS $$
DECLARE
  v_verpackung    verpackung_t;
  v_breite        numeric;
  v_hat_uhd       boolean;
  v_discs         int;
  v_ist_franchise boolean;
BEGIN
  SELECT r.verpackung, r.breite_mm, r.anzahl_discs,
         EXISTS (SELECT 1 FROM disc d WHERE d.release_id = r.id AND d.medium = 'uhd')
    INTO v_verpackung, v_breite, v_discs, v_hat_uhd
  FROM release r WHERE r.id = p_release;

  IF NOT FOUND THEN RETURN NULL; END IF;

  SELECT EXISTS (
    SELECT 1
      FROM disc d
      JOIN fassung fa ON fa.disc_id = d.id
      JOIN film_schlagwort fs ON fs.film_id = fa.film_id
      JOIN franchise fr ON fr.schlagwort_id = fs.schlagwort_id
     WHERE d.release_id = p_release
  ) INTO v_ist_franchise;

  -- Verpackung schlaegt alles: Steelbook, Mediabook und Box haben eigene Masse.
  IF v_verpackung = 'steelbook'                          THEN RETURN 'S1'; END IF;
  IF v_verpackung IN ('mediabook','digibook','digipak')  THEN RETURN 'M1'; END IF;
  IF v_verpackung IN ('box','schuber')                   THEN RETURN 'W2'; END IF;
  IF v_hat_uhd                                           THEN RETURN 'W1'; END IF;
  IF v_ist_franchise                                     THEN RETURN 'W1'; END IF;
  IF reihe_im_wohnzimmer(p_release)                      THEN RETURN 'W1'; END IF;
  IF v_verpackung IN ('slim','amaray','sonstige')
     AND (v_breite IS NULL OR v_breite <= 15.0)          THEN RETURN 'K1'; END IF;
  IF v_verpackung = 'doppel' OR (v_breite IS NOT NULL AND v_breite > 15.0)
                                                         THEN RETURN 'K2'; END IF;
  RETURN 'K1';
END $$;

UPDATE film.sammlung s
   SET zone_id = z.id
  FROM film.zone z
 WHERE z.nutzer_id = s.nutzer_id
   AND z.code = film.zone_fuer_release(s.release_id)
   AND (s.zone_id IS DISTINCT FROM z.id);
