SET search_path = film, public;
-- Merken, ob und wann der Bildblick schon versucht wurde -- sonst laeuft der
-- Worker im Kreis, wenn ein Cover partout nicht erkennbar ist.
ALTER TABLE release ADD COLUMN IF NOT EXISTS vision_versuch timestamptz;
ALTER TABLE release ADD COLUMN IF NOT EXISTS vision_antwort text;
