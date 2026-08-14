SET search_path = film, public;

-- Ein Feld fuer das, was nur Marco ueber den Film sagen kann.
--
-- Die vier bisherigen Felder fragen nach Technik (OLED, Beamer, Ton) und dem
-- Kaufurteil. Was fehlt, ist der persoenliche Teil: warum der Film bei ihm
-- steht, woher er ihn kennt, was ihn daran stoert oder freut. Genau das
-- unterscheidet einen Testbericht von einem Datenblatt -- und genau das kann
-- kein Modell erfinden.

ALTER TABLE test ADD COLUMN IF NOT EXISTS persoenlich text;
