SET search_path = film, public;

-- Franchises bleiben zusammen, auch ueber das Medium hinweg.
--
-- Regel von Marco: gehoert ein Film zu einem Franchise, soll er im Wohnzimmer
-- stehen -- auch als Blu-ray. Sonst haengt Guardians 1 im Keller und die
-- Marvel-Reihe im Wohnzimmer hat ein Loch, das nie zugeht.
--
-- Reihenfolge bleibt: Verpackung schlaegt alles. Ein Steelbook aus einem
-- Franchise steht weiter bei den Steelbooks, eine Sammelbox bei den Boxen --
-- die haben andere Masse und wuerden im Modul nicht passen. Nur das normale
-- Amaray wandert hoch.

CREATE OR REPLACE FUNCTION zone_fuer_release(p_release uuid)
RETURNS text LANGUAGE plpgsql STABLE AS $$
DECLARE
  v_verpackung   verpackung_t;
  v_breite       numeric;
  v_hat_uhd      boolean;
  v_discs        int;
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

  IF v_verpackung = 'steelbook'                          THEN RETURN 'S1'; END IF;
  IF v_verpackung IN ('mediabook','digibook','digipak')  THEN RETURN 'M1'; END IF;
  IF v_verpackung IN ('box','schuber')                   THEN RETURN 'W2'; END IF;
  IF v_hat_uhd                                           THEN RETURN 'W1'; END IF;
  IF v_ist_franchise                                     THEN RETURN 'W1'; END IF;
  IF v_verpackung IN ('slim','amaray')
     AND (v_breite IS NULL OR v_breite <= 13.0)          THEN RETURN 'K1'; END IF;
  IF v_verpackung = 'doppel' OR (v_breite IS NOT NULL AND v_breite > 13.0)
                                                         THEN RETURN 'K2'; END IF;
  RETURN 'K1';
END $$;

-- Bestand nachziehen: alle Huellen neu einsortieren.
UPDATE film.sammlung s
   SET zone_id = z.id
  FROM film.zone z
 WHERE z.nutzer_id = s.nutzer_id
   AND z.code = film.zone_fuer_release(s.release_id)
   AND (s.zone_id IS DISTINCT FROM z.id);
