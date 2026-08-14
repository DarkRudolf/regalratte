SET search_path = film, public;

-- Steelbooks und Mediabooks stehen physisch getrennt: andere Masse, andere
-- Optik. Sie brauchen deshalb eigene Zonen, unabhaengig vom Medium.
INSERT INTO zone (nutzer_id, code, name, standort, sortierschema, hat_raster, wachstumsrichtung, ziel_fuellgrad)
VALUES
  ('11111111-1111-1111-1111-111111111111','S1','Steelbooks','Wohnzimmer','alphabetisch', false,'aufsteigend',0.85),
  ('11111111-1111-1111-1111-111111111111','M1','Mediabooks','Wohnzimmer','alphabetisch', false,'aufsteigend',0.85)
ON CONFLICT (nutzer_id, code) DO NOTHING;

-- Reihenfolge zaehlt: Verpackung schlaegt Medium. Ein UHD-Steelbook gehoert
-- zu den Steelbooks, nicht zwischen die Amarays.
CREATE OR REPLACE FUNCTION zone_fuer_release(p_release uuid)
RETURNS text LANGUAGE plpgsql STABLE AS $$
DECLARE
  v_verpackung verpackung_t;
  v_breite     numeric;
  v_hat_uhd    boolean;
  v_discs      int;
BEGIN
  SELECT r.verpackung, r.breite_mm, r.anzahl_discs,
         EXISTS (SELECT 1 FROM disc d WHERE d.release_id = r.id AND d.medium = 'uhd')
    INTO v_verpackung, v_breite, v_discs, v_hat_uhd
  FROM release r WHERE r.id = p_release;

  IF NOT FOUND THEN RETURN NULL; END IF;

  IF v_verpackung = 'steelbook'                          THEN RETURN 'S1'; END IF;
  IF v_verpackung IN ('mediabook','digibook','digipak')  THEN RETURN 'M1'; END IF;
  IF v_verpackung IN ('box','schuber')                   THEN RETURN 'W2'; END IF;
  IF v_hat_uhd                                           THEN RETURN 'W1'; END IF;
  IF v_verpackung IN ('slim','amaray')
     AND (v_breite IS NULL OR v_breite <= 13.0)          THEN RETURN 'K1'; END IF;
  IF v_verpackung = 'doppel' OR (v_breite IS NOT NULL AND v_breite > 13.0)
                                                         THEN RETURN 'K2'; END IF;
  RETURN 'K1';
END $$;
