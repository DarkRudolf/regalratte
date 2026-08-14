-- Filmsammlung — Sichten und Regeln
-- Marco Stankowitz, 2026-08-11

BEGIN;
SET search_path = film, public;

-- ------------------------------------------------- Zonen-Regel als Funktion
-- UHD schlaegt alles. Danach Box. Danach Dicke.
-- Rueckgabe: Zonen-Code ('W1','W2','K1','K2') oder NULL = unklar -> Nacharbeit.
CREATE OR REPLACE FUNCTION zone_fuer_release(p_release uuid)
RETURNS text LANGUAGE plpgsql STABLE AS $$
DECLARE
  v_verpackung verpackung_t;
  v_breite     numeric;
  v_hat_uhd    boolean;
BEGIN
  SELECT r.verpackung, r.breite_mm,
         EXISTS (SELECT 1 FROM disc d WHERE d.release_id = r.id AND d.medium = 'uhd')
    INTO v_verpackung, v_breite, v_hat_uhd
  FROM release r WHERE r.id = p_release;

  IF NOT FOUND THEN RETURN NULL; END IF;

  IF v_hat_uhd                                    THEN RETURN 'W1'; END IF;
  IF v_verpackung IN ('box','schuber')            THEN RETURN 'W2'; END IF;
  IF v_verpackung IN ('slim','amaray')
     AND (v_breite IS NULL OR v_breite <= 13.0)   THEN RETURN 'K1'; END IF;
  IF v_breite IS NOT NULL AND v_breite > 13.0     THEN RETURN 'K2'; END IF;
  IF v_verpackung IN ('doppel','steelbook','mediabook','digibook','digipak')
                                                  THEN RETURN 'K2'; END IF;
  RETURN NULL;   -- unklar: die App fragt nach, statt still abzulegen
END $$;

-- ----------------------------------------------- Sortierschluessel
-- Artikel strippen, Umlaute normalisieren, damit "Der Herr der Ringe"
-- unter H einsortiert und nicht unter D.
CREATE OR REPLACE FUNCTION sortierschluessel(p_titel text)
RETURNS text LANGUAGE sql IMMUTABLE AS $$
  SELECT upper(
    translate(
      regexp_replace(
        btrim(p_titel),
        '^(der|die|das|ein|eine|the|a|an|le|la|les|el|il)\s+', '', 'i'
      ),
      'ÄÖÜäöüßÀÁÂÉÈÊ', 'AOUaousAAAEEE'
    )
  )
$$;

-- ================================================================
--  DIE Sicht, wegen der das Projekt existiert:
--  Wo ist die deutsche Tonspur schlechter als das Original?
--  Liefert direkt die Themenliste fuer die Blog-Reihe "UHD im Test".
-- ================================================================
CREATE OR REPLACE VIEW v_deutsche_spur_schlechter AS
WITH spur AS (
  SELECT f.id AS fassung_id,
         f.film_id,
         t.sprache,
         t.codec,
         t.kanaele,
         t.objektbasiert,
         t.verlustfrei,
         t.quelle,
         t.strittig,
         -- grobe Rangfolge der Tonqualitaet
         (CASE WHEN t.objektbasiert THEN 100 ELSE 0 END)
       + (CASE WHEN t.verlustfrei   THEN  40 ELSE 0 END)
       + COALESCE(
           (split_part(t.kanaele,'.',1))::int * 4
           + (NULLIF(split_part(t.kanaele,'.',3),''))::int * 6, 0) AS rang
  FROM fassung f
  JOIN tonspur t ON t.fassung_id = f.id
)
SELECT
  fi.id                                 AS film_id,
  fi.titel,
  fi.jahr,
  de.codec                              AS deutsch_codec,
  de.kanaele                            AS deutsch_kanaele,
  og.codec                              AS original_codec,
  og.kanaele                            AS original_kanaele,
  og.rang - de.rang                     AS abstand,
  (de.strittig OR og.strittig)          AS strittig,
  greatest(quelle_rang(de.quelle), quelle_rang(og.quelle)) AS beleg_rang,
  (de.quelle = 'rip' AND og.quelle = 'rip')               AS durch_rip_belegt
FROM spur de
JOIN spur og  ON og.fassung_id = de.fassung_id AND og.sprache <> 'de'
JOIN film fi  ON fi.id = de.film_id
WHERE de.sprache = 'de'
  AND og.rang > de.rang
ORDER BY (og.rang - de.rang) DESC;

COMMENT ON VIEW v_deutsche_spur_schlechter IS
  'Filme, bei denen die deutsche Tonspur hinter dem Original zurueckbleibt. '
  'Quelle beachten: cover kann luegen, nur rip ist Beweis.';

-- ----------------------------------------------- Belegung je Zone
CREATE OR REPLACE VIEW v_zone_belegung AS
SELECT z.id AS zone_id, z.nutzer_id, z.code, z.name, z.standort,
       count(DISTINCT h.id)                       AS halter,
       COALESCE(sum(h.kapazitaet), 0)             AS plaetze,
       count(s.id)                                AS belegt,
       CASE WHEN COALESCE(sum(h.kapazitaet),0) = 0 THEN NULL
            ELSE round(count(s.id)::numeric / sum(h.kapazitaet), 3) END AS fuellgrad,
       z.ziel_fuellgrad
FROM zone z
LEFT JOIN halter   h ON h.zone_id = z.id
LEFT JOIN sammlung s ON s.zone_id = z.id
GROUP BY z.id;

-- ----------------------------------------------- Nachbarn beim Einsortieren
-- Antwort ist ein Nachbar, keine Nummer.
CREATE OR REPLACE FUNCTION nachbarn_in_zone(p_zone uuid, p_schluessel text)
RETURNS TABLE (davor text, danach text) LANGUAGE sql STABLE AS $$
  SELECT
    (SELECT r.produkttitel FROM sammlung s JOIN release r ON r.id = s.release_id
      WHERE s.zone_id = p_zone AND s.sortierschluessel < p_schluessel
      ORDER BY s.sortierschluessel DESC LIMIT 1),
    (SELECT r.produkttitel FROM sammlung s JOIN release r ON r.id = s.release_id
      WHERE s.zone_id = p_zone AND s.sortierschluessel > p_schluessel
      ORDER BY s.sortierschluessel ASC LIMIT 1)
$$;

-- ----------------------------------------------- Offene Vorgaenge
CREATE OR REPLACE VIEW v_warteschlange AS
SELECT v.id, v.nutzer_id, v.status, v.hinweis, v.modus, v.quelle_kanal,
       v.ean_erkannt, v.erstellt_am,
       count(f.id)                                   AS fotos,
       bool_or(f.rolle = 'vorderseite')              AS hat_vorderseite,
       bool_or(f.rolle = 'rueckseite')               AS hat_rueckseite,
       bool_and(COALESCE(f.scharf, true))            AS alles_scharf
FROM vorgang v
LEFT JOIN foto f ON f.vorgang_id = v.id
WHERE v.status <> 'bestaetigt'
GROUP BY v.id
ORDER BY v.erstellt_am;

-- ----------------------------------------------- Wunschliste mit Rat
-- Kein Scraper noetig: Erscheinungsdatum + gesammelte Historie reichen.
CREATE OR REPLACE VIEW v_wunschliste AS
WITH letzter AS (
  SELECT DISTINCT ON (release_id) release_id, preis_cent, haendler, gesehen_am
  FROM preisbeobachtung ORDER BY release_id, gesehen_am DESC
), tief AS (
  SELECT release_id, min(preis_cent) AS bestpreis
  FROM preisbeobachtung
  WHERE gesehen_am > now() - interval '12 months'
  GROUP BY release_id
)
SELECT w.id, w.nutzer_id, w.prioritaet, w.zielpreis_cent,
       COALESCE(fi.titel, r.produkttitel)  AS titel,
       fi.poster_pfad,
       r.verpackung, r.erschienen_am,
       l.preis_cent  AS aktuell_cent,
       l.haendler,
       t.bestpreis   AS bestpreis_cent,
       CASE
         WHEN l.preis_cent IS NULL THEN 'kein Preis bekannt'
         WHEN w.zielpreis_cent IS NOT NULL AND l.preis_cent <= w.zielpreis_cent
              THEN 'kaufen'
         WHEN r.erschienen_am IS NOT NULL
              AND r.erschienen_am > current_date - interval '6 months'
              THEN 'warten -- faellt erfahrungsgemaess noch'
         WHEN t.bestpreis IS NOT NULL AND l.preis_cent <= t.bestpreis
              THEN 'kaufen -- Tiefstand'
         ELSE 'warten'
       END AS rat
FROM wunsch w
LEFT JOIN film    fi ON fi.id = w.film_id
LEFT JOIN release r  ON r.id  = w.release_id
LEFT JOIN letzter l  ON l.release_id = w.release_id
LEFT JOIN tief    t  ON t.release_id = w.release_id
WHERE w.erledigt_am IS NULL
ORDER BY w.prioritaet, titel;

-- ----------------------------------------------- Artikel-Warteschlange Blog
CREATE OR REPLACE VIEW v_blog_offen AS
SELECT s.id AS sammlung_id, s.nutzer_id, fi.titel, fi.jahr, fi.poster_pfad,
       s.gesehen_am, r.produkttitel
FROM sammlung s
JOIN release r  ON r.id = s.release_id
JOIN disc    d  ON d.release_id = r.id AND d.medium = 'uhd'
JOIN fassung fa ON fa.disc_id = d.id
JOIN film    fi ON fi.id = fa.film_id
LEFT JOIN test t ON t.sammlung_id = s.id
WHERE t.id IS NULL OR t.status = 'offen'
GROUP BY s.id, fi.titel, fi.jahr, fi.poster_pfad, r.produkttitel;

COMMIT;
