SET search_path = film, public;

-- v_suche ist bei einem `DROP VIEW v_standort CASCADE` mit untergegangen.
-- Drei Stellen brauchen sie noch: Genre-Uebersicht, Blog-Fragebogen und
-- Blog-Entwurf. Sie ist inzwischen nichts anderes als die bestaetigte
-- Teilmenge von v_suche_alle -- also genau so neu anlegen, statt die alte
-- Definition zu pflegen.
CREATE OR REPLACE VIEW v_suche AS
  SELECT * FROM v_suche_alle WHERE bestaetigt;

GRANT SELECT ON v_suche TO fs_api;
