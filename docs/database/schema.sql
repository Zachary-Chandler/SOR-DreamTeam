--
-- PostgreSQL database dump
--

\restrict vGoRKqiqpkXBgcpeBElh5KYBsgiGO0u7F1sIA7s2ThnQG9NwCzUouSbtrzx2wkd

-- Dumped from database version 18.6
-- Dumped by pg_dump version 18.6

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: cleaned; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA cleaned;


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: address; Type: TABLE; Schema: cleaned; Owner: -
--

CREATE TABLE cleaned.address (
    addressid text NOT NULL,
    ind_idn text,
    snu_nbr text,
    sna_txt text,
    sud_cod text,
    sud_nbr text,
    cty_txt text,
    plc_cod text,
    zip_txt text,
    cou_cod text,
    lat_nbr text,
    lon_nbr text
);


--
-- Name: individual; Type: TABLE; Schema: cleaned; Owner: -
--

CREATE TABLE cleaned.individual (
    ind_idn text NOT NULL,
    dps_nbr text
);


--
-- Name: name; Type: TABLE; Schema: cleaned; Owner: -
--

CREATE TABLE cleaned.name (
    nam_idn text NOT NULL,
    per_idn text,
    typ_cod text,
    nam_txt text,
    lna_txt text,
    fna_txt text
);


--
-- Name: person; Type: TABLE; Schema: cleaned; Owner: -
--

CREATE TABLE cleaned.person (
    ind_idn text,
    per_idn text NOT NULL,
    sex_cod text,
    rac_cod text,
    hgt_qty text,
    wgt_qty text,
    hai_cod text,
    eye_cod text,
    eth_cod text
);


--
-- Name: individual_search; Type: VIEW; Schema: cleaned; Owner: -
--

CREATE VIEW cleaned.individual_search AS
 SELECT i.ind_idn,
    i.dps_nbr,
    p.per_idn,
    n.nam_idn,
    n.nam_txt,
    n.fna_txt,
    n.lna_txt,
    p.sex_cod,
    p.rac_cod,
    p.hgt_qty,
    p.wgt_qty
   FROM ((cleaned.individual i
     LEFT JOIN cleaned.person p ON ((i.ind_idn = p.ind_idn)))
     LEFT JOIN cleaned.name n ON ((p.per_idn = n.per_idn)));


--
-- Name: offense; Type: TABLE; Schema: cleaned; Owner: -
--

CREATE TABLE cleaned.offense (
    ind_idn text,
    offenseid text,
    coo_cod text,
    coj_cod text,
    joo_cod text,
    off_cod text,
    ver_nbr text,
    goc_cod text,
    dis_flg text,
    ost_cod text,
    cpr_cod text,
    cdd_dte timestamp without time zone,
    aov_nbr text,
    sov_cod text,
    cpr_val text,
    offense_record_id bigint NOT NULL
);


--
-- Name: offense_offense_record_id_seq; Type: SEQUENCE; Schema: cleaned; Owner: -
--

ALTER TABLE cleaned.offense ALTER COLUMN offense_record_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME cleaned.offense_offense_record_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: offense_summary; Type: VIEW; Schema: cleaned; Owner: -
--

CREATE VIEW cleaned.offense_summary AS
 SELECT ind_idn,
    count(*) AS total_offense_records,
    count(DISTINCT offenseid) AS unique_offenses,
    min(cdd_dte) AS earliest_offense_date,
    max(cdd_dte) AS latest_offense_date
   FROM cleaned.offense
  GROUP BY ind_idn;


--
-- Name: search_results; Type: VIEW; Schema: cleaned; Owner: -
--

CREATE VIEW cleaned.search_results AS
 SELECT s.ind_idn,
    s.dps_nbr,
    s.per_idn,
    s.nam_idn,
    s.nam_txt,
    s.fna_txt,
    s.lna_txt,
    s.sex_cod,
    s.rac_cod,
    s.hgt_qty,
    s.wgt_qty,
    COALESCE(o.total_offense_records, (0)::bigint) AS total_offense_records,
    COALESCE(o.unique_offenses, (0)::bigint) AS unique_offenses,
    o.earliest_offense_date,
    o.latest_offense_date
   FROM (cleaned.individual_search s
     LEFT JOIN cleaned.offense_summary o ON ((s.ind_idn = o.ind_idn)));


--
-- Name: address address_pk; Type: CONSTRAINT; Schema: cleaned; Owner: -
--

ALTER TABLE ONLY cleaned.address
    ADD CONSTRAINT address_pk PRIMARY KEY (addressid);


--
-- Name: individual individual_pk; Type: CONSTRAINT; Schema: cleaned; Owner: -
--

ALTER TABLE ONLY cleaned.individual
    ADD CONSTRAINT individual_pk PRIMARY KEY (ind_idn);


--
-- Name: name name_pk; Type: CONSTRAINT; Schema: cleaned; Owner: -
--

ALTER TABLE ONLY cleaned.name
    ADD CONSTRAINT name_pk PRIMARY KEY (nam_idn);


--
-- Name: offense offense_record_pk; Type: CONSTRAINT; Schema: cleaned; Owner: -
--

ALTER TABLE ONLY cleaned.offense
    ADD CONSTRAINT offense_record_pk PRIMARY KEY (offense_record_id);


--
-- Name: person person_pk; Type: CONSTRAINT; Schema: cleaned; Owner: -
--

ALTER TABLE ONLY cleaned.person
    ADD CONSTRAINT person_pk PRIMARY KEY (per_idn);


--
-- Name: idx_address_ind_idn; Type: INDEX; Schema: cleaned; Owner: -
--

CREATE INDEX idx_address_ind_idn ON cleaned.address USING btree (ind_idn);


--
-- Name: idx_name_per_idn; Type: INDEX; Schema: cleaned; Owner: -
--

CREATE INDEX idx_name_per_idn ON cleaned.name USING btree (per_idn);


--
-- Name: idx_offense_cdd_dte; Type: INDEX; Schema: cleaned; Owner: -
--

CREATE INDEX idx_offense_cdd_dte ON cleaned.offense USING btree (cdd_dte);


--
-- Name: idx_offense_ind_idn; Type: INDEX; Schema: cleaned; Owner: -
--

CREATE INDEX idx_offense_ind_idn ON cleaned.offense USING btree (ind_idn);


--
-- Name: idx_person_ind_idn; Type: INDEX; Schema: cleaned; Owner: -
--

CREATE INDEX idx_person_ind_idn ON cleaned.person USING btree (ind_idn);


--
-- Name: address address_individual_fk; Type: FK CONSTRAINT; Schema: cleaned; Owner: -
--

ALTER TABLE ONLY cleaned.address
    ADD CONSTRAINT address_individual_fk FOREIGN KEY (ind_idn) REFERENCES cleaned.individual(ind_idn);


--
-- Name: name name_person_fk; Type: FK CONSTRAINT; Schema: cleaned; Owner: -
--

ALTER TABLE ONLY cleaned.name
    ADD CONSTRAINT name_person_fk FOREIGN KEY (per_idn) REFERENCES cleaned.person(per_idn);


--
-- Name: offense offense_individual_fk; Type: FK CONSTRAINT; Schema: cleaned; Owner: -
--

ALTER TABLE ONLY cleaned.offense
    ADD CONSTRAINT offense_individual_fk FOREIGN KEY (ind_idn) REFERENCES cleaned.individual(ind_idn);


--
-- Name: person person_individual_fk; Type: FK CONSTRAINT; Schema: cleaned; Owner: -
--

ALTER TABLE ONLY cleaned.person
    ADD CONSTRAINT person_individual_fk FOREIGN KEY (ind_idn) REFERENCES cleaned.individual(ind_idn);


--
-- Tables below were added by hand to match the DPS table layout
-- (Documentation/Layout.pdf inside the export zip). See docs/database/LAYOUT.md.
--
-- Their foreign keys are DEFERRABLE INITIALLY DEFERRED: apply_removals.py deletes a
-- person's rows table by table in one transaction, and deferred keys are checked only
-- at COMMIT, so the order it deletes in doesn't matter.
--

CREATE TABLE cleaned.birth_date (
    dob_idn text NOT NULL,
    per_idn text,
    typ_cod text,
    dob_dte timestamp without time zone,
    CONSTRAINT birth_date_pk PRIMARY KEY (dob_idn),
    CONSTRAINT birth_date_person_fk FOREIGN KEY (per_idn) REFERENCES cleaned.person(per_idn) DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE cleaned.individual_sor (
    ind_idn text NOT NULL,
    dps_nbr text,
    rsk_cod text,
    ssz_cod text,
    swd_cod text,
    ert_cod text,
    erd_dte timestamp without time zone,
    vrp_cod text,
    CONSTRAINT individual_sor_pk PRIMARY KEY (ind_idn),
    CONSTRAINT individual_sor_individual_fk FOREIGN KEY (ind_idn) REFERENCES cleaned.individual(ind_idn) DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE cleaned.photo (
    photoid text NOT NULL,
    ind_idn text,
    pos_dte timestamp without time zone,
    CONSTRAINT photo_pk PRIMARY KEY (photoid),
    CONSTRAINT photo_individual_fk FOREIGN KEY (ind_idn) REFERENCES cleaned.individual(ind_idn) DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE cleaned.registration_event (
    eventid text NOT NULL,
    ind_idn text,
    evm_cod text,
    evt_dte timestamp without time zone,
    evo_nbr text,
    ori_txt text,
    CONSTRAINT registration_event_pk PRIMARY KEY (eventid),
    CONSTRAINT registration_event_individual_sor_fk FOREIGN KEY (ind_idn) REFERENCES cleaned.individual_sor(ind_idn) DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE cleaned.address_event (
    addresseventid text NOT NULL,
    eventid text,
    ind_idn text,
    pdv_cod text,
    addressid text,
    CONSTRAINT address_event_pk PRIMARY KEY (addresseventid),
    CONSTRAINT address_event_registration_event_fk FOREIGN KEY (eventid) REFERENCES cleaned.registration_event(eventid) DEFERRABLE INITIALLY DEFERRED,
    CONSTRAINT address_event_address_fk FOREIGN KEY (addressid) REFERENCES cleaned.address(addressid) DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE cleaned.institute (
    instituteid text NOT NULL,
    ins_cod text,
    ins_txt text,
    CONSTRAINT institute_pk PRIMARY KEY (instituteid)
);

CREATE TABLE cleaned.institute_campus (
    campusid text NOT NULL,
    instituteid text,
    cam_txt text,
    CONSTRAINT institute_campus_pk PRIMARY KEY (campusid),
    CONSTRAINT institute_campus_institute_fk FOREIGN KEY (instituteid) REFERENCES cleaned.institute(instituteid) DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE cleaned.education (
    educationid text NOT NULL,
    ind_idn text,
    campusid text,
    emp_flg text,
    stu_flg text,
    uin_txt text,
    ucm_txt text,
    uct_txt text,
    CONSTRAINT education_pk PRIMARY KEY (educationid),
    CONSTRAINT education_individual_fk FOREIGN KEY (ind_idn) REFERENCES cleaned.individual(ind_idn) DEFERRABLE INITIALLY DEFERRED,
    CONSTRAINT education_institute_campus_fk FOREIGN KEY (campusid) REFERENCES cleaned.institute_campus(campusid) DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE cleaned.education_event (
    educationeventid text NOT NULL,
    eventid text,
    ind_idn text,
    pdv_cod text,
    educationid text,
    CONSTRAINT education_event_pk PRIMARY KEY (educationeventid),
    CONSTRAINT education_event_registration_event_fk FOREIGN KEY (eventid) REFERENCES cleaned.registration_event(eventid) DEFERRABLE INITIALLY DEFERRED,
    CONSTRAINT education_event_education_fk FOREIGN KEY (educationid) REFERENCES cleaned.education(educationid) DEFERRABLE INITIALLY DEFERRED
);

-- License and occupation tables: in the layout, but the current DPS export ships no data
-- for them (only their format files). transform_to_cleaned.py fills them if `sor` ever has
-- the source tables. The real link from license to issuer goes through two more DPS tables
-- (OccupationalLicenseLicenses, OccupationalLicenseCategories), so there is no direct key.
CREATE TABLE cleaned.license_issuers (
    occupationallicenseissuersid text NOT NULL,
    oli_txt text,
    CONSTRAINT license_issuers_pk PRIMARY KEY (occupationallicenseissuersid)
);

CREATE TABLE cleaned.license (
    licenseid text NOT NULL,
    ind_idn text,
    occupationallicenselicensesid text,
    CONSTRAINT license_pk PRIMARY KEY (licenseid),
    CONSTRAINT license_individual_fk FOREIGN KEY (ind_idn) REFERENCES cleaned.individual(ind_idn) DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE cleaned.license_event (
    licenseeventid text NOT NULL,
    eventid text,
    ind_idn text,
    pdv_cod text,
    licenseid text,
    CONSTRAINT license_event_pk PRIMARY KEY (licenseeventid),
    CONSTRAINT license_event_registration_event_fk FOREIGN KEY (eventid) REFERENCES cleaned.registration_event(eventid) DEFERRABLE INITIALLY DEFERRED,
    CONSTRAINT license_event_license_fk FOREIGN KEY (licenseid) REFERENCES cleaned.license(licenseid) DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE cleaned.occupation (
    occupationid text NOT NULL,
    ind_idn text,
    emp_txt text,
    snu_nbr text,
    sna_txt text,
    cty_txt text,
    sta_cod text,
    zip_txt text,
    occ_txt text,
    occ_cod text,
    CONSTRAINT occupation_pk PRIMARY KEY (occupationid),
    CONSTRAINT occupation_individual_fk FOREIGN KEY (ind_idn) REFERENCES cleaned.individual(ind_idn) DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE cleaned.occupation_event (
    occupationeventid text NOT NULL,
    eventid text,
    ind_idn text,
    pdv_cod text,
    occupationid text,
    CONSTRAINT occupation_event_pk PRIMARY KEY (occupationeventid),
    CONSTRAINT occupation_event_registration_event_fk FOREIGN KEY (eventid) REFERENCES cleaned.registration_event(eventid) DEFERRABLE INITIALLY DEFERRED,
    CONSTRAINT occupation_event_occupation_fk FOREIGN KEY (occupationid) REFERENCES cleaned.occupation(occupationid) DEFERRABLE INITIALLY DEFERRED
);

-- Offense code lookup. The raw table has exact duplicate rows and some null code parts,
-- so it gets a surrogate key like cleaned.offense. A few offenses use codes that are not
-- in this table, so there is no foreign key from offense; join on the five code columns.
CREATE TABLE cleaned.off_code_sor (
    off_code_record_id bigint GENERATED ALWAYS AS IDENTITY,
    coo_cod text,
    coj_cod text,
    joo_cod text,
    off_cod text,
    ver_nbr text,
    len_txt text,
    sts_cod text,
    cit_txt text,
    begindate timestamp without time zone,
    enddate timestamp without time zone,
    CONSTRAINT off_code_sor_pk PRIMARY KEY (off_code_record_id)
);

-- Code lookup tables (literals for the *_COD fields).
CREATE TABLE cleaned.table_codes (
    schemaname text NOT NULL,
    tbl_cod text NOT NULL,
    col_cod text NOT NULL,
    val_cod text NOT NULL,
    val_txt text,
    fkref text,
    CONSTRAINT table_codes_pk PRIMARY KEY (schemaname, tbl_cod, col_cod, val_cod)
);

CREATE TABLE cleaned.tbl (
    tbl_idn text NOT NULL,
    tbl_cod text,
    tbl_txt text,
    inq_txt text,
    upd_txt text,
    batch_id text,
    CONSTRAINT tbl_pk PRIMARY KEY (tbl_idn)
);

CREATE TABLE cleaned.col (
    col_idn text NOT NULL,
    tbl_idn text,
    col_cod text,
    col_txt text,
    batch_id text,
    CONSTRAINT col_pk PRIMARY KEY (col_idn),
    CONSTRAINT col_tbl_fk FOREIGN KEY (tbl_idn) REFERENCES cleaned.tbl(tbl_idn) DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE cleaned.val (
    val_idn text NOT NULL,
    col_idn text,
    val_cod text,
    val_txt text,
    act_cod text,
    lng_txt text,
    app_cod text,
    batch_id text,
    CONSTRAINT val_pk PRIMARY KEY (val_idn),
    CONSTRAINT val_col_fk FOREIGN KEY (col_idn) REFERENCES cleaned.col(col_idn) DEFERRABLE INITIALLY DEFERRED
);

-- Some VAL_RELN rows point at VAL entries DPS no longer ships, so no foreign keys here;
-- lookup rows are kept as-is rather than dropped.
CREATE TABLE cleaned.val_reln (
    vlr_idn text NOT NULL,
    val_idn text,
    var_idn text,
    cmb_cod text,
    batch_id text,
    CONSTRAINT val_reln_pk PRIMARY KEY (vlr_idn)
);

-- NCIC place codes. place_code_types is in the layout but not in the export, so it stays
-- empty and place_codes has no foreign key to it.
CREATE TABLE cleaned.place_code_types (
    plt_cod text NOT NULL,
    plt_txt text,
    CONSTRAINT place_code_types_pk PRIMARY KEY (plt_cod)
);

CREATE TABLE cleaned.place_codes (
    plt_cod text NOT NULL,
    plc_cod text NOT NULL,
    plc_txt text,
    CONSTRAINT place_codes_pk PRIMARY KEY (plt_cod, plc_cod)
);

CREATE INDEX idx_birth_date_per_idn ON cleaned.birth_date USING btree (per_idn);
CREATE INDEX idx_photo_ind_idn ON cleaned.photo USING btree (ind_idn);
CREATE INDEX idx_registration_event_ind_idn ON cleaned.registration_event USING btree (ind_idn);
CREATE INDEX idx_address_event_eventid ON cleaned.address_event USING btree (eventid);
CREATE INDEX idx_address_event_addressid ON cleaned.address_event USING btree (addressid);
CREATE INDEX idx_address_event_ind_idn ON cleaned.address_event USING btree (ind_idn);
CREATE INDEX idx_education_ind_idn ON cleaned.education USING btree (ind_idn);
CREATE INDEX idx_education_event_eventid ON cleaned.education_event USING btree (eventid);
CREATE INDEX idx_education_event_ind_idn ON cleaned.education_event USING btree (ind_idn);
CREATE INDEX idx_license_ind_idn ON cleaned.license USING btree (ind_idn);
CREATE INDEX idx_license_event_ind_idn ON cleaned.license_event USING btree (ind_idn);
CREATE INDEX idx_occupation_ind_idn ON cleaned.occupation USING btree (ind_idn);
CREATE INDEX idx_occupation_event_ind_idn ON cleaned.occupation_event USING btree (ind_idn);
CREATE INDEX idx_off_code_sor_code ON cleaned.off_code_sor USING btree (coo_cod, coj_cod, joo_cod, off_cod, ver_nbr);

-- Photos are not stored. DPS serves each registrant's current photo from its public site,
-- keyed by DPS number, so the app puts photo_url in an <img> tag and the browser loads it
-- from DPS. has_photo comes from the export; DPS returns 404 when there is no photo.
-- See docs/database/PHOTOS.md.
CREATE VIEW cleaned.individual_photo AS
 SELECT i.ind_idn,
    i.dps_nbr,
    ('https://sor.dps.texas.gov/Search/Rapsheet/CurrentPhoto?sid='::text || lpad(btrim(i.dps_nbr), 8, '0'::text)) AS photo_url,
    (EXISTS ( SELECT 1
           FROM cleaned.photo p
          WHERE (p.ind_idn = i.ind_idn))) AS has_photo,
    ( SELECT max(p.pos_dte) AS max
           FROM cleaned.photo p
          WHERE (p.ind_idn = i.ind_idn)) AS latest_photo_date
   FROM cleaned.individual i;


-- ---------------------------------------------------------------------------------------
-- Readable views (R5, R6): codes resolved to the literals DPS ships in its code tables, so
-- analysts never join offense, place or code tables by hand. The app reads these.
-- ---------------------------------------------------------------------------------------

-- Every code label in one place, filled by transform_to_cleaned.py from TableCodes and the
-- CCH code tables (TBL/COL/VAL). tbl/col are upper-cased because DPS mixes "Offense" and
-- "OFFENSE". A table, not a view, so the lookups below are index hits.
CREATE TABLE cleaned.code_label (
    tbl text NOT NULL,
    col text NOT NULL,
    val_cod text NOT NULL,
    label text,
    CONSTRAINT code_label_pk PRIMARY KEY (tbl, col, val_cod)
);

-- Place names (US states, countries, provinces), one per code; filled by the transform.
CREATE TABLE cleaned.place_label (
    plc_cod text NOT NULL,
    plc_txt text,
    CONSTRAINT place_label_pk PRIMARY KEY (plc_cod)
);

-- R5: offense history with description, citation, status and jurisdiction.
CREATE VIEW cleaned.offense_detail AS
 SELECT o.offense_record_id, o.ind_idn, o.cdd_dte AS offense_date,
    o.off_cod, ocs.len_txt AS offense_description, ocs.cit_txt AS citation,
    o.ost_cod, ost.label AS status,
    o.coo_cod, cat.label AS offense_category,
    o.coj_cod, loc.label AS offense_location,
    o.joo_cod, jur.plc_txt AS jurisdiction,
    o.dis_flg, o.aov_nbr AS victim_age
   FROM cleaned.offense o
     LEFT JOIN LATERAL ( SELECT c.len_txt, c.cit_txt FROM cleaned.off_code_sor c
          WHERE c.coo_cod = o.coo_cod AND c.coj_cod = o.coj_cod AND c.joo_cod = o.joo_cod
            AND c.off_cod = o.off_cod AND c.ver_nbr = o.ver_nbr
          ORDER BY c.off_code_record_id LIMIT 1) ocs ON true
     LEFT JOIN cleaned.code_label ost ON ost.tbl = 'OFFENSE' AND ost.col = 'OST_COD' AND ost.val_cod = o.ost_cod
     LEFT JOIN cleaned.code_label cat ON cat.tbl = 'OFFENSE' AND cat.col = 'COO_COD' AND cat.val_cod = o.coo_cod
     LEFT JOIN cleaned.code_label loc ON loc.tbl = 'OFFENSE' AND loc.col = 'COJ_COD' AND loc.val_cod = o.coj_cod
     LEFT JOIN cleaned.place_label jur ON jur.plc_cod = o.joo_cod;

-- R5/R6: one row per person: physical description, birth date and risk level resolved.
CREATE VIEW cleaned.person_detail AS
 SELECT i.ind_idn, lpad(btrim(i.dps_nbr), 8, '0') AS dps_nbr,
    p.sex_cod, sex.label AS sex, p.rac_cod, rac.label AS race, p.eth_cod, eth.label AS ethnicity,
    p.hai_cod, hai.label AS hair, p.eye_cod, eye.label AS eyes,
    CASE WHEN p.hgt_qty ~ '^[0-9]{3}$' THEN substr(p.hgt_qty, 1, 1) || chr(39) || substr(p.hgt_qty, 2) || chr(34)
         ELSE p.hgt_qty END AS height,
    p.wgt_qty AS weight_lbs,
    ( SELECT min(b.dob_dte)::date FROM cleaned.birth_date b WHERE b.per_idn = p.per_idn AND b.typ_cod = 'B') AS birth_date,
    s.rsk_cod, rsk.label AS risk_level
   FROM cleaned.individual i
     LEFT JOIN LATERAL ( SELECT pp.* FROM cleaned.person pp WHERE pp.ind_idn = i.ind_idn ORDER BY pp.per_idn LIMIT 1) p ON true
     LEFT JOIN cleaned.individual_sor s ON s.ind_idn = i.ind_idn
     LEFT JOIN cleaned.code_label sex ON sex.tbl = 'PERSON' AND sex.col = 'SEX_COD' AND sex.val_cod = p.sex_cod
     LEFT JOIN cleaned.code_label rac ON rac.tbl = 'PERSON' AND rac.col = 'RAC_COD' AND rac.val_cod = p.rac_cod
     LEFT JOIN cleaned.code_label eth ON eth.tbl = 'PERSON' AND eth.col = 'ETH_COD' AND eth.val_cod = p.eth_cod
     LEFT JOIN cleaned.code_label hai ON hai.tbl = 'PERSON' AND hai.col = 'HAI_COD' AND hai.val_cod = p.hai_cod
     LEFT JOIN cleaned.code_label eye ON eye.tbl = 'PERSON' AND eye.col = 'EYE_COD' AND eye.val_cod = p.eye_cod
     LEFT JOIN cleaned.code_label rsk ON rsk.tbl = 'INDV' AND rsk.col = 'RSK_COD' AND rsk.val_cod = s.rsk_cod;

-- R6: registration/verification events with the address status at that event. The export
-- carries each person's latest event; refresh.py keeps earlier ones in history.event.
CREATE VIEW cleaned.event_timeline AS
 SELECT r.ind_idn, r.eventid, r.evt_dte AS event_date, r.evm_cod,
    CASE r.evm_cod WHEN 'REG' THEN 'Registration' WHEN 'VER' THEN 'Verification'
                   ELSE coalesce(evm.label, r.evm_cod) END AS event_type,
    r.ori_txt AS agency_ori,
    ae.pdv_cod, pdv.label AS address_status, ae.addressid
   FROM cleaned.registration_event r
     LEFT JOIN cleaned.code_label evm ON evm.tbl = 'REGISTRATIONEVENT' AND evm.col = 'EVM_COD' AND evm.val_cod = r.evm_cod
     LEFT JOIN cleaned.address_event ae ON ae.eventid = r.eventid
     LEFT JOIN cleaned.code_label pdv ON pdv.tbl = 'ADDRESSEVENT' AND pdv.col = 'PDV_COD' AND pdv.val_cod = ae.pdv_cod;

-- R6: addresses with state and county names. The export carries each person's current
-- address; refresh.py keeps earlier ones in history.address.
CREATE VIEW cleaned.address_detail AS
 SELECT a.ind_idn, a.addressid,
    nullif(concat_ws(' ', nullif(btrim(a.snu_nbr), ''), nullif(btrim(a.sna_txt), ''),
                     nullif(btrim(a.sud_cod), ''), nullif(btrim(a.sud_nbr), '')), '') AS street,
    nullif(btrim(a.cty_txt), '') AS city, a.plc_cod AS state_cod, st.plc_txt AS state,
    nullif(btrim(a.zip_txt), '') AS zip, a.cou_cod, cou.label AS county,
    ( SELECT max(r.evt_dte) FROM cleaned.address_event ae JOIN cleaned.registration_event r ON r.eventid = ae.eventid
       WHERE ae.addressid = a.addressid) AS last_event_date
   FROM cleaned.address a
     LEFT JOIN cleaned.place_label st ON st.plc_cod = a.plc_cod
     LEFT JOIN cleaned.code_label cou ON cou.tbl = 'ADDRESS' AND cou.col = 'COU_TXT' AND cou.val_cod = a.cou_cod;

--
-- PostgreSQL database dump complete
--

\unrestrict vGoRKqiqpkXBgcpeBElh5KYBsgiGO0u7F1sIA7s2ThnQG9NwCzUouSbtrzx2wkd

