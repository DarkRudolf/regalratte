SET search_path = film, public;

-- Der Blog-Knopf soll den Artikel wirklich schreiben, nicht nur ein Geruest
-- mit "_noch schreiben_" ausspucken -- und danach durch die n8n-Pipeline
-- laufen, die Beitragsbild, Podcast und Tags erzeugt.
--
-- Ablauf in Stufen, sichtbar in `status`:
--   offen      Fragebogen ausgefuellt, sonst nichts
--   schreiben  wartet auf den Mac mini (Claude verfasst den Text)
--   text_da    Markdown liegt vor, wartet auf n8n
--   pipeline   n8n laeuft
--   entwurf    WordPress-Entwurf steht, Marco liest gegen
--   fehler     irgendwo haengengeblieben, `fehler` sagt wo

ALTER TABLE test
  ADD COLUMN IF NOT EXISTS markdown    text,
  ADD COLUMN IF NOT EXISTS wp_post_id  integer,
  ADD COLUMN IF NOT EXISTS wp_bild_id  integer,
  ADD COLUMN IF NOT EXISTS wp_audio_id integer,
  ADD COLUMN IF NOT EXISTS fehler      text,
  ADD COLUMN IF NOT EXISTS gestartet_am timestamptz,
  ADD COLUMN IF NOT EXISTS fertig_am    timestamptz;

CREATE INDEX IF NOT EXISTS test_status ON test (status);

GRANT SELECT, INSERT, UPDATE ON test TO fs_api;
