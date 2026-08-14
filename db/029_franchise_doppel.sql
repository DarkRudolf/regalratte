SET search_path = film, public;

-- Dieselbe "nur eine Huelle"-Regel fuer Franchises.
--
-- Guardians of the Galaxy lag zweimal als Blu-ray im Wohnzimmer: Die Reihen-
-- Regel haette das zweite Exemplar in den Keller geschickt, die Franchise-Regel
-- (Marvel) kannte die Bedingung aber nicht und hat beide oben gehalten.

CREATE OR REPLACE FUNCTION erste_huelle_fuer_film(p_release uuid)
RETURNS boolean LANGUAGE sql STABLE AS $$
  -- Ist diese Huelle fuer JEDEN ihrer Filme die erste? Bei Boxen zaehlt,
  -- dass sie fuer mindestens einen Film die erste ist -- sonst wanderte eine
  -- Box in den Keller, nur weil ein Film daraus einzeln frueher erfasst wurde.
  SELECT EXISTS (
    SELECT 1
      FROM disc d
      JOIN fassung fa ON fa.disc_id = d.id
     WHERE d.release_id = p_release
       AND p_release = (SELECT min(d2.release_id::text)::uuid
                          FROM fassung fa2 JOIN disc d2 ON d2.id = fa2.disc_id
                         WHERE fa2.film_id = fa.film_id)
  );
$$;

GRANT EXECUTE ON FUNCTION erste_huelle_fuer_film(uuid) TO fs_api;

CREATE OR REPLACE FUNCTION zone_fuer_release(p_release uuid)
RETURNS text LANGUAGE plpgsql STABLE AS $$
DECLARE
  v_verpackung    verpackung_t;
  v_breite        numeric;
  v_hat_uhd       boolean;
  v_discs         int;
  v_ist_franchise boolean;
  v_uhd_im_haus   boolean;
BEGIN
  SELECT r.verpackung, r.breite_mm, r.anzahl_discs,
         EXISTS (SELECT 1 FROM disc d WHERE d.release_id = r.id AND d.medium = 'uhd')
    INTO v_verpackung, v_breite, v_discs, v_hat_uhd
  FROM release r WHERE r.id = p_release;

  IF NOT FOUND THEN RETURN NULL; END IF;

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
  IF v_hat_uhd                                           THEN RETURN 'W1'; END IF;
  -- Blu-ray zieht nur hoch, wenn sie dort eine Luecke fuellt UND das erste
  -- Exemplar ihres Films ist.
  IF v_ist_franchise AND NOT v_uhd_im_haus
     AND erste_huelle_fuer_film(p_release)               THEN RETURN 'W1'; END IF;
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
