SET search_path = film, public;

-- Nur EINE Huelle je Film zieht ins Wohnzimmer.
--
-- Marco besitzt Avatar 1 zweimal als Blu-ray (zwei Ausgaben, zwei EANs).
-- Beide haben die Luecke in der Avatar-Reihe gefuellt und standen nebeneinander
-- im Wohnzimmer. Gebraucht wird dort aber genau ein Exemplar -- das zweite ist
-- ein Doppel und gehoert in den Keller, wie jede andere Zweitfassung auch.
--
-- Ausgewaehlt wird deterministisch die Huelle mit der kleinsten id. Welche es
-- ist, ist gleichgueltig; wichtig ist, dass es bei jedem Durchlauf dieselbe
-- bleibt, sonst wandern die beiden bei jeder Neuberechnung hin und her.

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
       -- von diesem Film selbst gibt es keine UHD
       AND NOT EXISTS (
         SELECT 1 FROM fassung fa3
           JOIN disc d3 ON d3.id = fa3.disc_id
          WHERE fa3.film_id = fi.id AND d3.medium = 'uhd')
       -- und diese Huelle ist die erste ihrer Art fuer diesen Film
       AND p_release = (
         -- min() gibt es fuer uuid nicht, deshalb ueber Text.
         SELECT min(d4.release_id::text)::uuid
           FROM fassung fa4
           JOIN disc d4 ON d4.id = fa4.disc_id
          WHERE fa4.film_id = fi.id)
  );
$$;

UPDATE film.sammlung s
   SET zone_id = z.id
  FROM film.zone z
 WHERE z.nutzer_id = s.nutzer_id
   AND z.code = film.zone_fuer_release(s.release_id)
   AND (s.zone_id IS DISTINCT FROM z.id);
