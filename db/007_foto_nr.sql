SET search_path = film, public;

-- Reihenfolge der Fotos innerhalb eines Vorgangs.
-- Bisher gab es keine: aus der Kamera aufgenommene Bilder haben KEIN EXIF
-- (sie entstehen aus einem Canvas), und foto.id ist zufaellig. Ohne Nummer
-- laesst sich ein Vorgang nicht sauber an der richtigen Stelle teilen.
ALTER TABLE foto ADD COLUMN IF NOT EXISTS nr int;

UPDATE foto f SET nr = s.rang
  FROM (SELECT id, row_number() OVER (
               PARTITION BY vorgang_id
               ORDER BY CASE rolle WHEN 'vorderseite' THEN 0 WHEN 'rueckseite' THEN 1 ELSE 2 END,
                        aufgenommen_am NULLS LAST, id) AS rang
          FROM foto) s
 WHERE s.id = f.id AND f.nr IS NULL;

CREATE INDEX IF NOT EXISTS foto_reihenfolge ON foto(vorgang_id, nr);
