-- Filmsammlung — Grunddaten fuer Marco
-- Zonen und Halter nach dem Ist-Zustand vom 2026-08-11.
-- Halterzahlen sind Platzhalter und werden beim Ersteinrichten korrigiert.

BEGIN;
SET search_path = film, public;

INSERT INTO nutzer (id, kennung, name)
VALUES ('11111111-1111-1111-1111-111111111111', 'sammler', 'Meine Sammlung')
ON CONFLICT (kennung) DO NOTHING;

INSERT INTO zone (nutzer_id, code, name, standort, sortierschema, hat_raster, wachstumsrichtung, ziel_fuellgrad)
VALUES
  ('11111111-1111-1111-1111-111111111111','W1','UHD',        'Wohnzimmer','alphabetisch', true,  'aufsteigend', 0.75),
  ('11111111-1111-1111-1111-111111111111','W2','Boxen',      'Wohnzimmer','alphabetisch', false, 'aufsteigend', 0.90),
  ('11111111-1111-1111-1111-111111111111','K1','Blu-ray',    'Keller',    'alphabetisch', true,  'aufsteigend', 0.80),
  ('11111111-1111-1111-1111-111111111111','K2','Uebergroesse','Keller',   'alphabetisch', false, 'aufsteigend', 0.90)
ON CONFLICT (nutzer_id, code) DO NOTHING;

-- Keller: parametrischer Halter, 10 Faecher a 13 mm, nach oben erweiterbar.
-- WICHTIG: Alphabet laeuft von unten nach oben, weil oben angebaut wird.
DO $$
DECLARE v_zone uuid; i int; v_halter uuid; j int;
BEGIN
  SELECT id INTO v_zone FROM zone
   WHERE code='K1' AND nutzer_id='11111111-1111-1111-1111-111111111111';

  FOR i IN 1..4 LOOP                                   -- 4 Halter als Start
    INSERT INTO halter (zone_id, nr, bauart, kapazitaet, fachbreite_mm, ebene, etikett)
    VALUES (v_zone, i, 'parametric-10', 10, 13.0, i, 'K1-' || i)
    ON CONFLICT (zone_id, nr) DO NOTHING
    RETURNING id INTO v_halter;

    IF v_halter IS NOT NULL THEN
      FOR j IN 1..10 LOOP
        INSERT INTO platz (halter_id, nr, breite_mm) VALUES (v_halter, j, 13.0);
      END LOOP;
    END IF;
  END LOOP;
END $$;

-- Wohnzimmer: stapelbare Module, 8 Filme je Modul, Turm x Ebene.
DO $$
DECLARE v_zone uuid; t int; e int; v_nr int := 0; v_halter uuid; j int;
BEGIN
  SELECT id INTO v_zone FROM zone
   WHERE code='W1' AND nutzer_id='11111111-1111-1111-1111-111111111111';

  FOR t IN 1..3 LOOP                                   -- 3 Tuerme
    FOR e IN 1..3 LOOP                                 -- je 3 Ebenen
      v_nr := v_nr + 1;
      INSERT INTO halter (zone_id, nr, bauart, kapazitaet, turm, ebene, etikett)
      VALUES (v_zone, v_nr, 'stackable-8', 8, t, e, 'W1-T' || t || 'E' || e)
      ON CONFLICT (zone_id, nr) DO NOTHING
      RETURNING id INTO v_halter;

      IF v_halter IS NOT NULL THEN
        FOR j IN 1..8 LOOP
          INSERT INTO platz (halter_id, nr) VALUES (v_halter, j);
        END LOOP;
      END IF;
    END LOOP;
  END LOOP;
END $$;

-- Referenzbreiten je Verpackungsart (fuer die Passt-Pruefung).
CREATE TABLE IF NOT EXISTS verpackung_masse (
  verpackung verpackung_t PRIMARY KEY,
  breite_mm  numeric(5,1) NOT NULL,
  bemerkung  text
);
INSERT INTO verpackung_masse (verpackung, breite_mm, bemerkung) VALUES
  ('slim',      11.0, 'Viva Elite slim'),
  ('amaray',    14.0, 'Standard Blu-ray-Huelle -- passt NICHT in 13-mm-Faecher'),
  ('doppel',    25.0, 'Amaray fuer 2+ Discs'),
  ('steelbook', 15.0, 'Metall, Masse variieren'),
  ('mediabook', 26.0, 'buchartig, deutlich dicker und hoeher'),
  ('digibook',  24.0, NULL),
  ('digipak',   16.0, NULL),
  ('schuber',   45.0, 'sehr variabel -- einmal messen'),
  ('box',       60.0, 'sehr variabel -- einmal messen'),
  ('sonstige',  14.0, NULL)
ON CONFLICT (verpackung) DO NOTHING;

COMMIT;
