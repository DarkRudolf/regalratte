-- Filmsammlung — 037: Regal-Umbau + Einstellungen (nachgezogen 2026-08-14)
-- Diese Tabellen entstanden waehrend der Entwicklung ad-hoc und fehlten in
-- der Migrationskette. Ohne sie crasht eine frische Installation bei den
-- Regal- und Einstellungs-Funktionen. DDL 1:1 aus der laufenden DB gezogen.
SET search_path = film, public;

--
--



SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: einstellung; Type: TABLE; Schema: film; Owner: -
--

CREATE TABLE film.einstellung (
    nutzer_id uuid NOT NULL,
    schluessel text NOT NULL,
    wert text,
    geheim boolean DEFAULT false NOT NULL
);


--
-- Name: regal_override; Type: TABLE; Schema: film; Owner: -
--

CREATE TABLE film.regal_override (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    nutzer_id uuid NOT NULL,
    zone_id uuid,
    turm integer,
    ebene integer,
    fach integer NOT NULL,
    release_id uuid,
    label text,
    leer boolean DEFAULT false NOT NULL,
    erstellt_am timestamp with time zone DEFAULT now(),
    bild text,
    einschub boolean DEFAULT false NOT NULL
);


--
-- Name: regal_scan; Type: TABLE; Schema: film; Owner: -
--

CREATE TABLE film.regal_scan (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    nutzer_id uuid NOT NULL,
    zone_id uuid,
    turm integer,
    ebene integer,
    foto_pfad text NOT NULL,
    status text DEFAULT 'offen'::text NOT NULL,
    antwort_roh jsonb,
    erstellt_am timestamp with time zone DEFAULT now(),
    erkannt_am timestamp with time zone
);


--
-- Name: regal_scan_platz; Type: TABLE; Schema: film; Owner: -
--

CREATE TABLE film.regal_scan_platz (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    scan_id uuid,
    fach integer NOT NULL,
    titel_erkannt text,
    release_id uuid,
    score real
);


--
-- Name: regal_turm; Type: TABLE; Schema: film; Owner: -
--

CREATE TABLE film.regal_turm (
    nutzer_id uuid NOT NULL,
    zone_id uuid NOT NULL,
    turm integer NOT NULL,
    name text
);


--
-- Name: regal_undo; Type: TABLE; Schema: film; Owner: -
--

CREATE TABLE film.regal_undo (
    id bigint NOT NULL,
    nutzer_id uuid NOT NULL,
    zone_id uuid,
    turm integer,
    ebene integer,
    snapshot jsonb NOT NULL,
    erstellt_am timestamp with time zone DEFAULT now()
);


--
-- Name: regal_undo_id_seq; Type: SEQUENCE; Schema: film; Owner: -
--

CREATE SEQUENCE film.regal_undo_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: regal_undo_id_seq; Type: SEQUENCE OWNED BY; Schema: film; Owner: -
--

ALTER SEQUENCE film.regal_undo_id_seq OWNED BY film.regal_undo.id;


--
-- Name: reihe_luecke; Type: TABLE; Schema: film; Owner: -
--

CREATE TABLE film.reihe_luecke (
    reihe_id integer NOT NULL
);


--
-- Name: regal_undo id; Type: DEFAULT; Schema: film; Owner: -
--

ALTER TABLE ONLY film.regal_undo ALTER COLUMN id SET DEFAULT nextval('film.regal_undo_id_seq'::regclass);


--
-- Name: einstellung einstellung_pkey; Type: CONSTRAINT; Schema: film; Owner: -
--

ALTER TABLE ONLY film.einstellung
    ADD CONSTRAINT einstellung_pkey PRIMARY KEY (nutzer_id, schluessel);


--
-- Name: regal_override regal_override_nutzer_id_zone_id_turm_ebene_fach_key; Type: CONSTRAINT; Schema: film; Owner: -
--

ALTER TABLE ONLY film.regal_override
    ADD CONSTRAINT regal_override_nutzer_id_zone_id_turm_ebene_fach_key UNIQUE (nutzer_id, zone_id, turm, ebene, fach);


--
-- Name: regal_override regal_override_pkey; Type: CONSTRAINT; Schema: film; Owner: -
--

ALTER TABLE ONLY film.regal_override
    ADD CONSTRAINT regal_override_pkey PRIMARY KEY (id);


--
-- Name: regal_scan regal_scan_pkey; Type: CONSTRAINT; Schema: film; Owner: -
--

ALTER TABLE ONLY film.regal_scan
    ADD CONSTRAINT regal_scan_pkey PRIMARY KEY (id);


--
-- Name: regal_scan_platz regal_scan_platz_pkey; Type: CONSTRAINT; Schema: film; Owner: -
--

ALTER TABLE ONLY film.regal_scan_platz
    ADD CONSTRAINT regal_scan_platz_pkey PRIMARY KEY (id);


--
-- Name: regal_turm regal_turm_pkey; Type: CONSTRAINT; Schema: film; Owner: -
--

ALTER TABLE ONLY film.regal_turm
    ADD CONSTRAINT regal_turm_pkey PRIMARY KEY (nutzer_id, zone_id, turm);


--
-- Name: regal_undo regal_undo_pkey; Type: CONSTRAINT; Schema: film; Owner: -
--

ALTER TABLE ONLY film.regal_undo
    ADD CONSTRAINT regal_undo_pkey PRIMARY KEY (id);


--
-- Name: reihe_luecke reihe_luecke_pkey; Type: CONSTRAINT; Schema: film; Owner: -
--

ALTER TABLE ONLY film.reihe_luecke
    ADD CONSTRAINT reihe_luecke_pkey PRIMARY KEY (reihe_id);


--
-- Name: regal_scan_platz_scan_idx; Type: INDEX; Schema: film; Owner: -
--

CREATE INDEX regal_scan_platz_scan_idx ON film.regal_scan_platz USING btree (scan_id);


--
-- Name: regal_scan_status_idx; Type: INDEX; Schema: film; Owner: -
--

CREATE INDEX regal_scan_status_idx ON film.regal_scan USING btree (status);


--
-- Name: regal_undo_nutzer_idx; Type: INDEX; Schema: film; Owner: -
--

CREATE INDEX regal_undo_nutzer_idx ON film.regal_undo USING btree (nutzer_id, id DESC);


--
-- Name: regal_override regal_override_release_id_fkey; Type: FK CONSTRAINT; Schema: film; Owner: -
--

ALTER TABLE ONLY film.regal_override
    ADD CONSTRAINT regal_override_release_id_fkey FOREIGN KEY (release_id) REFERENCES film.release(id);


--
-- Name: regal_override regal_override_zone_id_fkey; Type: FK CONSTRAINT; Schema: film; Owner: -
--

ALTER TABLE ONLY film.regal_override
    ADD CONSTRAINT regal_override_zone_id_fkey FOREIGN KEY (zone_id) REFERENCES film.zone(id);


--
-- Name: regal_scan_platz regal_scan_platz_release_id_fkey; Type: FK CONSTRAINT; Schema: film; Owner: -
--

ALTER TABLE ONLY film.regal_scan_platz
    ADD CONSTRAINT regal_scan_platz_release_id_fkey FOREIGN KEY (release_id) REFERENCES film.release(id);


--
-- Name: regal_scan_platz regal_scan_platz_scan_id_fkey; Type: FK CONSTRAINT; Schema: film; Owner: -
--

ALTER TABLE ONLY film.regal_scan_platz
    ADD CONSTRAINT regal_scan_platz_scan_id_fkey FOREIGN KEY (scan_id) REFERENCES film.regal_scan(id) ON DELETE CASCADE;


--
-- Name: regal_scan regal_scan_zone_id_fkey; Type: FK CONSTRAINT; Schema: film; Owner: -
--

ALTER TABLE ONLY film.regal_scan
    ADD CONSTRAINT regal_scan_zone_id_fkey FOREIGN KEY (zone_id) REFERENCES film.zone(id);


--
-- Name: regal_turm regal_turm_zone_id_fkey; Type: FK CONSTRAINT; Schema: film; Owner: -
--

ALTER TABLE ONLY film.regal_turm
    ADD CONSTRAINT regal_turm_zone_id_fkey FOREIGN KEY (zone_id) REFERENCES film.zone(id);


--
--


