SET search_path = film, public;

-- Praezisierung von Marco: "Blu-ray bleibt im Keller, wenn die UHD da ist."
--
-- Die Reihen-Regel von vorhin war zu grob. Sie hat JEDE Blu-ray einer Reihe
-- nach oben geholt, sobald irgendein Teil als UHD vorlag -- auch dann, wenn
-- vom selben Film die UHD schon oben steht. Dann liegen zwei Huellen desselben
-- Films nebeneinander im Wohnzimmer und die Blu-ray ist reiner Ballast.
--
-- Richtig ist: Eine Blu-ray zieht nur hoch, wenn sie dort eine LUECKE fuellt,
-- also wenn es von genau diesem Film keine UHD gibt.

CREATE OR REPLACE FUNCTION reihe_im_wohnzimmer(p_release uuid)
RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT EXISTS (
    SELECT 1
      FROM disc d
      JOIN fassung fa ON fa.disc_id = d.id
      JOIN film fi    ON fi.id = fa.film_id
     WHERE d.release_id = p_release
       AND fi.reihe_id IS NOT NULL
       -- irgendein Teil der Reihe liegt als UHD vor
       AND EXISTS (
         SELECT 1 FROM film fi2
           JOIN fassung fa2 ON fa2.film_id = fi2.id
           JOIN disc d2     ON d2.id = fa2.disc_id
          WHERE fi2.reihe_id = fi.reihe_id AND d2.medium = 'uhd')
       -- ... aber NICHT von diesem Film selbst, sonst waere die Blu-ray
       -- nur ein Doppel und gehoert in den Keller
       AND NOT EXISTS (
         SELECT 1 FROM fassung fa3
           JOIN disc d3 ON d3.id = fa3.disc_id
          WHERE fa3.film_id = fi.id AND d3.medium = 'uhd')
  );
$$;

-- Hobbs & Shaw gehoert fuer Marco zum Fast-&-Furious-Universum. TMDB fuehrt
-- den Film als eigenstaendiges Spin-off ohne Collection -- also von Hand an
-- die Reihe haengen, samt Eintrag in der Teileliste, damit er auch in der
-- Reihen-Ansicht und bei den Luecken auftaucht.
UPDATE film fi
   SET reihe_id = 9485, reihe = 'The Fast and the Furious Filmreihe'
 WHERE fi.titel ILIKE '%Hobbs%Shaw%' AND fi.reihe_id IS NULL;

INSERT INTO reihe_teil (reihe_id, tmdb_id, titel, jahr, laufzeit, poster, reihenfolge)
SELECT 9485, fi.tmdb_id, fi.titel, fi.jahr, fi.laufzeit_tmdb, fi.poster_pfad, 99
  FROM film fi
 WHERE fi.titel ILIKE '%Hobbs%Shaw%' AND fi.tmdb_id IS NOT NULL
ON CONFLICT (reihe_id, tmdb_id) DO UPDATE
  SET titel = EXCLUDED.titel, jahr = EXCLUDED.jahr, poster = EXCLUDED.poster;

-- Zonen neu bestimmen.
UPDATE film.sammlung s
   SET zone_id = z.id
  FROM film.zone z
 WHERE z.nutzer_id = s.nutzer_id
   AND z.code = film.zone_fuer_release(s.release_id)
   AND (s.zone_id IS DISTINCT FROM z.id);

-- Dieselbe Praezisierung fuer die Franchise-Regel. Sonst blieb "Avengers:
-- Endgame" als Blu-ray oben stehen, obwohl die UHD daneben liegt -- die
-- Franchise-Regel kannte die Bedingung noch nicht.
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

  -- Gibt es von einem Film DIESER Huelle anderswo schon die UHD?
  SELECT EXISTS (
    SELECT 1 FROM disc d
      JOIN fassung fa  ON fa.disc_id = d.id
      JOIN fassung fa2 ON fa2.film_id = fa.film_id
      JOIN disc d2     ON d2.id = fa2.disc_id
     WHERE d.release_id = p_release AND d2.medium = 'uhd'
  ) INTO v_uhd_im_haus;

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
  -- Blu-ray zieht nur hoch, wenn sie dort eine Luecke fuellt.
  IF v_ist_franchise AND NOT v_uhd_im_haus               THEN RETURN 'W1'; END IF;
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
