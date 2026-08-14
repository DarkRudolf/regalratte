-- Filmsammlung — Schema
-- Marco Stankowitz, 2026-08-11
-- Postgres 16+
--
-- Aufbau in vier Ebenen, weil 6 von 9 Stichproben Mehrfach-Discs waren:
--   release -> disc -> fassung -> tonspur
-- Ein Steelbook ist ein eigenes `release`, das dieselben `disc`/`fassung`
-- referenziert wie die Standard-Edition (Feld release.geerbt_von).

BEGIN;

CREATE SCHEMA IF NOT EXISTS film;
SET search_path = film, public;

CREATE EXTENSION IF NOT EXISTS pgcrypto;   -- gen_random_uuid
CREATE EXTENSION IF NOT EXISTS pg_trgm;    -- unscharfe Titelsuche

-- ---------------------------------------------------------------- Typen

-- Herkunft eines Wertes. Reihenfolge = Vertrauen, siehe quelle_rang().
CREATE TYPE quelle_t AS ENUM (
  'api',        -- aus dem Produktstring geraten
  'scrape',     -- bluray-disc.de / OFDb
  'geerbt',     -- von der Standard-Edition uebernommen (Steelbook usw.)
  'cover',      -- Vision-Auswertung der Rueckseite -- kann luegen
  'bestaetigt', -- vom Nutzer geprueft
  'manuell',    -- vom Nutzer eingetippt
  'rip'         -- ffprobe auf der echten Disc -- unschlagbar
);

CREATE TYPE medium_t     AS ENUM ('uhd','bd','dvd','cd','bonus');
CREATE TYPE verpackung_t AS ENUM (
  'slim','amaray','doppel','steelbook','mediabook','digibook',
  'digipak','schuber','box','sonstige'
);
CREATE TYPE vorgang_status_t AS ENUM (
  'neu','hochgeladen','ausgewertet','pruefen','bestaetigt','verworfen'
);
CREATE TYPE foto_rolle_t AS ENUM (
  'vorderseite','rueckseite','innenseite','disc','booklet','barcode','sonstige'
);
CREATE TYPE mitwirkung_t AS ENUM ('schauspieler','regie','drehbuch','musik','kamera');

-- Vertrauens-Rang. Hoeher gewinnt bei Konflikten.
CREATE FUNCTION quelle_rang(q quelle_t) RETURNS int LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE q
    WHEN 'rip'        THEN 60
    WHEN 'manuell'    THEN 50
    WHEN 'bestaetigt' THEN 40
    WHEN 'cover'      THEN 30
    WHEN 'geerbt'     THEN 20
    WHEN 'scrape'     THEN 15
    WHEN 'api'        THEN 10
  END
$$;

-- ---------------------------------------------------------------- Nutzer

CREATE TABLE nutzer (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kennung     text NOT NULL UNIQUE,          -- Login / Telegram-ID / Mail
  name        text NOT NULL,
  erstellt_am timestamptz NOT NULL DEFAULT now()
);

-- ------------------------------------------------------- Stammdaten Film

CREATE TABLE person (
  id       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tmdb_id  int UNIQUE,
  name     text NOT NULL,
  bild_pfad text
);
CREATE INDEX person_name_trgm ON person USING gin (name gin_trgm_ops);

CREATE TABLE film (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tmdb_id        int UNIQUE,
  imdb_id        text,
  titel          text NOT NULL,
  originaltitel  text,
  jahr           int,
  beschreibung   text,
  genres         text[] NOT NULL DEFAULT '{}',
  laufzeit_tmdb  int,
  -- Poster kommt von TMDB (Kino-Look), NICHT aus dem Erfassungsfoto.
  -- Das Foto bleibt nur Beleg, siehe Tabelle foto.
  poster_pfad    text,
  backdrop_pfad  text,
  tmdb_wertung   numeric(3,1),
  reihe          text,                       -- Franchise, z.B. 'Mittelerde'
  aktualisiert   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX film_titel_trgm ON film USING gin (titel gin_trgm_ops);
CREATE INDEX film_genres     ON film USING gin (genres);

CREATE TABLE mitwirkung (
  film_id     uuid NOT NULL REFERENCES film(id) ON DELETE CASCADE,
  person_id   uuid NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  art         mitwirkung_t NOT NULL,
  figur       text,
  reihenfolge int NOT NULL DEFAULT 999,
  PRIMARY KEY (film_id, person_id, art)
);
CREATE INDEX mitwirkung_person ON mitwirkung(person_id);

-- ------------------------------------------------------------- Produkt

-- Das Ding, das du kaufst und ins Regal stellst.
CREATE TABLE release (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  ean            text UNIQUE,                -- NULL erlaubt: Steelbook ohne Aufdruck
  produkttitel   text NOT NULL,
  verpackung     verpackung_t NOT NULL DEFAULT 'amaray',
  edition        text,                       -- 'Limited', '4K Ultra HD Premium', ...
  label          text,
  erschienen_am  date,
  regionalcode   text,
  anzahl_discs   int NOT NULL DEFAULT 1,
  breite_mm      numeric(5,1),               -- fuer die Fach-Passt-Pruefung
  -- Steelbook & Co: Inhalt der Standard-Edition uebernehmen statt neu erfassen
  geerbt_von     uuid REFERENCES release(id) ON DELETE SET NULL,
  quelle         quelle_t NOT NULL DEFAULT 'cover',
  erfasst_von    uuid REFERENCES nutzer(id) ON DELETE SET NULL,
  erfasst_am     timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT release_discs_plausibel CHECK (anzahl_discs BETWEEN 1 AND 40)
);
CREATE INDEX release_titel_trgm ON release USING gin (produkttitel gin_trgm_ops);

-- Eine physische Scheibe im Produkt.
CREATE TABLE disc (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  release_id uuid NOT NULL REFERENCES release(id) ON DELETE CASCADE,
  nr         int NOT NULL,                   -- 'DISC 1', 'DISC 2'
  medium     medium_t NOT NULL,
  disc_typ   text,                           -- 'BD-66', 'BD-50', ...
  rolle      text NOT NULL DEFAULT 'film',   -- film | bonus
  UNIQUE (release_id, nr)
);

-- Film in einer bestimmten Schnittfassung auf einer Disc.
-- Herr der Ringe Extended und Kinofassung sind zwei Zeilen.
CREATE TABLE fassung (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  disc_id           uuid NOT NULL REFERENCES disc(id) ON DELETE CASCADE,
  film_id           uuid REFERENCES film(id) ON DELETE SET NULL,
  bezeichnung       text NOT NULL DEFAULT 'Kinofassung',
  laufzeit_min      int,
  aufloesung        text,                    -- '2160p', '1080p'
  seitenverhaeltnis text,                    -- '2.40:1'
  hdr               text[] NOT NULL DEFAULT '{}',  -- {'HDR10','Dolby Vision'}
  quelle            quelle_t NOT NULL DEFAULT 'cover',
  CONSTRAINT fassung_laufzeit_plausibel CHECK (laufzeit_min IS NULL OR laufzeit_min BETWEEN 1 AND 1200)
);
CREATE INDEX fassung_film ON fassung(film_id);

CREATE TABLE tonspur (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  fassung_id    uuid NOT NULL REFERENCES fassung(id) ON DELETE CASCADE,
  sprache       text NOT NULL,               -- ISO 639-1: 'de', 'en', 'ja'
  codec         text,                        -- 'Dolby Atmos', 'DTS-HD MA', 'Dolby Digital'
  kanaele       text,                        -- '5.1', '7.1', '7.1.4'
  objektbasiert boolean NOT NULL DEFAULT false,  -- Atmos / DTS:X
  verlustfrei   boolean,
  quelle        quelle_t NOT NULL DEFAULT 'cover',
  -- true = Cover sagt etwas, das nicht eindeutig einer Sprache zuzuordnen ist
  -- (Fall Gunpowder Milkshake: "Dolby Atmos" ohne Sprachangabe)
  strittig      boolean NOT NULL DEFAULT false,
  notiz         text
);
CREATE INDEX tonspur_fassung ON tonspur(fassung_id);
CREATE INDEX tonspur_sprache ON tonspur(sprache);

CREATE TABLE untertitel (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  fassung_id uuid NOT NULL REFERENCES fassung(id) ON DELETE CASCADE,
  sprache    text NOT NULL,
  art        text NOT NULL DEFAULT 'normal'  -- normal | sdh | forced
);

CREATE TABLE extra (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  release_id  uuid NOT NULL REFERENCES release(id) ON DELETE CASCADE,
  bezeichnung text NOT NULL,
  minuten     int
);

-- ------------------------------------------------------------ Erfassung

-- Ein Vorgang = eine Disc = 1..n Fotos, die gemeinsam ausgewertet werden.
CREATE TABLE vorgang (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  nutzer_id     uuid NOT NULL REFERENCES nutzer(id) ON DELETE CASCADE,
  modus         text NOT NULL DEFAULT 'standard',   -- schnell | standard | ausfuehrlich
  status        vorgang_status_t NOT NULL DEFAULT 'neu',
  ean_erkannt   text,
  release_id    uuid REFERENCES release(id) ON DELETE SET NULL,
  -- Klartext, warum der Vorgang liegen bleibt: "Rueckseite unscharf",
  -- "kein Titel auf der Rueckseite", "2 Filme -- welcher zuerst?"
  hinweis       text,
  quelle_kanal  text NOT NULL DEFAULT 'app',        -- app | telegram | kurzbefehl
  erstellt_am   timestamptz NOT NULL DEFAULT now(),
  bestaetigt_am timestamptz
);
CREATE INDEX vorgang_offen ON vorgang(nutzer_id, status) WHERE status <> 'bestaetigt';

CREATE TABLE foto (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  vorgang_id     uuid NOT NULL REFERENCES vorgang(id) ON DELETE CASCADE,
  pfad           text NOT NULL,
  rolle          foto_rolle_t NOT NULL DEFAULT 'sonstige',
  aufgenommen_am timestamptz,                -- aus EXIF, fuer die Zeitstempel-Gruppierung
  breite         int,
  hoehe          int,
  sha256         text,
  scharf         boolean,
  UNIQUE (vorgang_id, sha256)
);
CREATE INDEX foto_zeit ON foto(aufgenommen_am);

CREATE TABLE auswertung (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  vorgang_id   uuid NOT NULL REFERENCES vorgang(id) ON DELETE CASCADE,
  modell       text NOT NULL,                -- 'apple-vision+llm', 'claude-vision'
  ocr_roh      jsonb,                        -- Text MIT Bounding Boxes (Layout noetig!)
  strukturiert jsonb,                        -- geparste Felder vor der Bestaetigung
  dauer_ms     int,
  erstellt_am  timestamptz NOT NULL DEFAULT now()
);

-- --------------------------------------------------------------- Physik

CREATE TABLE zone (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  nutzer_id         uuid NOT NULL REFERENCES nutzer(id) ON DELETE CASCADE,
  code              text NOT NULL,           -- 'W1','W2','K1','K2'
  name              text NOT NULL,
  standort          text NOT NULL,           -- 'Keller','Wohnzimmer'
  sortierschema     text NOT NULL DEFAULT 'alphabetisch',
  hat_raster        boolean NOT NULL DEFAULT true,
  -- Wachstumsrichtung MUSS der Sortierrichtung entsprechen, sonst
  -- erzwingt jeder Anbau ein komplettes Umraeumen.
  wachstumsrichtung text NOT NULL DEFAULT 'aufsteigend',
  ziel_fuellgrad    numeric(3,2) NOT NULL DEFAULT 0.80,
  UNIQUE (nutzer_id, code)
);

CREATE TABLE halter (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  zone_id      uuid NOT NULL REFERENCES zone(id) ON DELETE CASCADE,
  nr           int NOT NULL,
  bauart       text NOT NULL,                -- 'parametric-10','stackable-8'
  kapazitaet   int NOT NULL,                 -- pro Halter, NICHT pro Bauart
  fachbreite_mm numeric(5,1),                -- 13.0 im Keller -> harte Grenze
  turm         int,
  ebene        int,
  etikett      text,                         -- aufgedruckte Nummer / QR-Kennung
  UNIQUE (zone_id, nr)
);

CREATE TABLE platz (
  id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  halter_id uuid NOT NULL REFERENCES halter(id) ON DELETE CASCADE,
  nr        int NOT NULL,
  breite_mm numeric(5,1),                    -- kann je Fach abweichen (parametrisch!)
  UNIQUE (halter_id, nr)
);

-- --------------------------------------------------------------- Besitz

CREATE TABLE sammlung (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  nutzer_id        uuid NOT NULL REFERENCES nutzer(id) ON DELETE CASCADE,
  release_id       uuid NOT NULL REFERENCES release(id) ON DELETE RESTRICT,
  zone_id          uuid REFERENCES zone(id) ON DELETE SET NULL,
  platz_id         uuid UNIQUE REFERENCES platz(id) ON DELETE SET NULL,
  -- fuer Zonen ohne Raster (Boxen, Uebergroessen): nur Reihenfolge
  reihenfolge      numeric,
  sortierschluessel text,                    -- normalisiert, Artikel gestrippt
  gekauft_am       date,
  preis_cent       int,
  haendler         text,
  zustand          text,
  gesehen_am       date,
  bewertung        int CHECK (bewertung BETWEEN 1 AND 10),
  notiz            text,
  rip_pfad         text,                     -- MKV auf der Syno, Quelle fuer ffprobe
  erfasst_am       timestamptz NOT NULL DEFAULT now(),
  -- Dubletten sind erlaubt (Box + Steelbook desselben Films),
  -- aber nicht dasselbe Release zweimal beim selben Nutzer.
  UNIQUE (nutzer_id, release_id)
);
CREATE INDEX sammlung_nutzer ON sammlung(nutzer_id);
CREATE INDEX sammlung_zone   ON sammlung(zone_id, reihenfolge);

-- Marcos Blog-Reihe "UHD im Test" haengt direkt an der Sammlung.
CREATE TABLE test (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  sammlung_id  uuid NOT NULL UNIQUE REFERENCES sammlung(id) ON DELETE CASCADE,
  oled_text    text,
  beamer_text  text,
  ton_text     text,
  urteil       text,                         -- 'Scheibe' | 'Streaming reicht'
  status       text NOT NULL DEFAULT 'offen',-- offen | entwurf | veroeffentlicht
  blog_url     text,
  getestet_am  date
);

-- --------------------------------------------------------------- Wunsch

CREATE TABLE wunsch (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  nutzer_id     uuid NOT NULL REFERENCES nutzer(id) ON DELETE CASCADE,
  film_id       uuid REFERENCES film(id) ON DELETE CASCADE,
  release_id    uuid REFERENCES release(id) ON DELETE SET NULL,
  zielpreis_cent int,
  prioritaet    int NOT NULL DEFAULT 3 CHECK (prioritaet BETWEEN 1 AND 5),
  notiz         text,
  erstellt_am   timestamptz NOT NULL DEFAULT now(),
  erledigt_am   timestamptz,
  CONSTRAINT wunsch_hat_ziel CHECK (film_id IS NOT NULL OR release_id IS NOT NULL)
);

CREATE TABLE preisbeobachtung (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  release_id uuid NOT NULL REFERENCES release(id) ON DELETE CASCADE,
  haendler   text NOT NULL,
  preis_cent int NOT NULL,
  url        text,
  gesehen_am timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX preis_release_zeit ON preisbeobachtung(release_id, gesehen_am DESC);

COMMIT;
