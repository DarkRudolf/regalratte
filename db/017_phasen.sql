-- Phasen innerhalb eines Franchise.
--
-- Marvel zaehlt seine Filme nicht durch, sondern in Phasen. Chronologisch
-- sortiert stimmt die Reihenfolge zwar schon, aber im Regal will man sehen,
-- wo Phase 3 aufhoert und Phase 4 anfaengt. Die Zuordnung laeuft ueber das
-- Erscheinungsjahr -- eine Phase ist ein Zeitraum, kein Film-Verzeichnis.
--
-- Wo ein Jahr nicht reicht (2025 liegt teils in Phase 5, teils in Phase 6),
-- greift phase_ausnahme mit dem Filmtitel.

CREATE TABLE IF NOT EXISTS film.phase (
    id            serial PRIMARY KEY,
    schlagwort_id integer NOT NULL REFERENCES film.franchise(schlagwort_id) ON DELETE CASCADE,
    nr            integer NOT NULL,
    name          text    NOT NULL,
    von           integer NOT NULL,
    bis           integer NOT NULL,
    UNIQUE (schlagwort_id, nr),
    CHECK (bis >= von)
);

CREATE TABLE IF NOT EXISTS film.phase_ausnahme (
    phase_id integer NOT NULL REFERENCES film.phase(id) ON DELETE CASCADE,
    titel    text    NOT NULL,
    PRIMARY KEY (phase_id, titel)
);

CREATE INDEX IF NOT EXISTS phase_franchise_idx ON film.phase (schlagwort_id, von);

-- Marvel Cinematic Universe. Grenzen nach Kinostart des jeweils letzten Films
-- einer Phase: Avengers 2012, Ant-Man 2015, Far From Home 2019,
-- Wakanda Forever 2022, Thunderbolts 2025.
INSERT INTO film.phase (schlagwort_id, nr, name, von, bis)
SELECT f.schlagwort_id, p.nr, p.name, p.von, p.bis
  FROM film.franchise f
  CROSS JOIN (VALUES
      (1, 'Phase 1', 2008, 2012),
      (2, 'Phase 2', 2013, 2015),
      (3, 'Phase 3', 2016, 2019),
      (4, 'Phase 4', 2020, 2022),
      (5, 'Phase 5', 2023, 2025),
      (6, 'Phase 6', 2026, 2032)
  ) AS p(nr, name, von, bis)
 WHERE f.name ILIKE '%marvel cinematic universe%'
ON CONFLICT (schlagwort_id, nr) DO NOTHING;

-- 2025 gehoert zu beiden Phasen. Diese Titel zaehlen zu Phase 6, obwohl das
-- Jahr in den Bereich von Phase 5 faellt.
INSERT INTO film.phase_ausnahme (phase_id, titel)
SELECT p.id, t.titel
  FROM film.phase p
  JOIN film.franchise f ON f.schlagwort_id = p.schlagwort_id
  CROSS JOIN (VALUES
      ('The Fantastic 4: First Steps'),      -- so schreibt TMDB es
      ('The Fantastic Four: First Steps'),
      ('Fantastic Four: First Steps')
  ) AS t(titel)
 WHERE f.name ILIKE '%marvel cinematic universe%' AND p.nr = 6
ON CONFLICT DO NOTHING;

GRANT SELECT ON film.phase, film.phase_ausnahme TO fs_api;
GRANT USAGE, SELECT ON SEQUENCE film.phase_id_seq TO fs_api;
