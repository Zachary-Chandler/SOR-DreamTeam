-- Schemas the app and the pipeline WRITE to. Safe to run any number of times. Callers hold
-- advisory lock 7262001 while running it, so API workers starting together don't collide.
--
-- They live outside `sor` and `cleaned`, which every refresh drops and rebuilds, so nothing
-- here is lost on a refresh. Applied automatically by the API at startup and by the pipeline
-- scripts that write to it (refresh.py, embed_faces.py, apply_removals.py, ...):
--     psql sor -f docs/database/app_schema.sql
--
-- No views onto `cleaned` here: the transform drops and recreates that schema, which would
-- drop any view that depends on it.
--
-- Removal notices: apply_removals.py deletes every row keyed on a removed person's dps_nbr
-- from photo_check.result, facematch.face, facematch.candidate, user_data.entry and history.*. The
-- audit log keeps its entries (who did what, when), which may include DPS numbers.

-- R2 / R10: one row per pipeline run (refresh, removal notice, photo check, face embedding).
CREATE SCHEMA IF NOT EXISTS ops;
CREATE TABLE IF NOT EXISTS ops.run (
  run_id bigserial PRIMARY KEY,
  job text NOT NULL,                      -- refresh | removal_notice | photo_check | embed_faces | ...
  started_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz,
  outcome text NOT NULL DEFAULT 'running',  -- running | ok | warning | error | skipped
  source text,                            -- export zip, notice file, ...
  summary text,
  details jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS run_started_idx ON ops.run (started_at DESC);

-- R2: per-person fingerprint of the last loaded export, to diff the next one against.
CREATE TABLE IF NOT EXISTS ops.person_hash (
  dps_nbr text PRIMARY KEY,
  row_hash text NOT NULL,
  photo_date timestamp,
  seen_run_id bigint
);
-- R2: what changed in each refresh, one row per person added, changed or dropped.
CREATE TABLE IF NOT EXISTS ops.change (
  run_id bigint NOT NULL,
  dps_nbr text NOT NULL,
  change text NOT NULL CHECK (change IN ('added', 'changed', 'dropped')),
  photo_changed boolean NOT NULL DEFAULT false,
  PRIMARY KEY (run_id, dps_nbr)
);

-- R6: what each export showed, accumulated across refreshes by refresh.py. DPS ships only each
-- person's current address and latest event; these keep the earlier ones for the detail view.
CREATE SCHEMA IF NOT EXISTS history;
CREATE TABLE IF NOT EXISTS history.address (
  dps_nbr text NOT NULL,
  address_key text NOT NULL,              -- md5 of the address fields, so the same address is one row
  street text, city text, state text, zip text, county text,
  first_seen timestamptz NOT NULL DEFAULT now(),
  last_seen timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (dps_nbr, address_key)
);
CREATE TABLE IF NOT EXISTS history.event (
  dps_nbr text NOT NULL,
  eventid text NOT NULL,
  event_date timestamp,
  event_type text,
  agency_ori text,
  address_status text,
  first_seen timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (dps_nbr, eventid)
);

-- R11: named users with roles, so the audit log records who did what.
CREATE SCHEMA IF NOT EXISTS app;
CREATE TABLE IF NOT EXISTS app.user_account (
  username text PRIMARY KEY,
  role text NOT NULL CHECK (role IN ('analyst', 'reviewer', 'admin')),
  key_hash text NOT NULL UNIQUE,          -- sha256 of the API key; the key itself is never stored
  created_at timestamptz NOT NULL DEFAULT now(),
  disabled boolean NOT NULL DEFAULT false
);

-- R11: append-only log of every API call and pipeline action.
CREATE SCHEMA IF NOT EXISTS audit;
CREATE TABLE IF NOT EXISTS audit.event (
  event_id bigserial PRIMARY KEY,
  at timestamptz NOT NULL DEFAULT now(),
  actor text NOT NULL,
  role text,
  action text NOT NULL,                   -- search | view | match_request | match_error | review | entry_add | ...
  target text,
  outcome text NOT NULL DEFAULT 'ok',     -- ok | error | denied
  detail jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS event_at_idx ON audit.event (at);
CREATE INDEX IF NOT EXISTS event_actor_idx ON audit.event (actor, at);
CREATE OR REPLACE FUNCTION audit.no_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'audit.event is append-only';
END $$;
CREATE OR REPLACE TRIGGER event_append_only BEFORE UPDATE OR DELETE ON audit.event
  FOR EACH ROW EXECUTE FUNCTION audit.no_change();

-- R1: data users add themselves. Kept apart from the DPS data so a refresh never touches it.
CREATE SCHEMA IF NOT EXISTS user_data;
CREATE TABLE IF NOT EXISTS user_data.entry (
  entry_id bigserial PRIMARY KEY,
  dps_nbr text,                           -- the registrant it is about; NULL for someone not in the registry
  subject_name text,                      -- for entries about someone not in the registry
  entry_type text NOT NULL CHECK (entry_type IN ('note', 'sighting', 'address', 'report')),
  body text NOT NULL,
  created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS entry_dps_idx ON user_data.entry (dps_nbr);

-- F5-F10, R7-R9: face embeddings, match requests, candidates and reviewer decisions.
CREATE SCHEMA IF NOT EXISTS facematch;
CREATE TABLE IF NOT EXISTS facematch.face (
  dps_nbr text PRIMARY KEY,
  status text NOT NULL,                   -- ok | no_face | fetch_failed
  detail text,
  embedding real[],                       -- unit-length vector; NULL unless status = ok
  model text,
  photo_date timestamp,                   -- photo date from the export when this was embedded
  embedded_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS facematch.request (
  request_id bigserial PRIMARY KEY,
  at timestamptz NOT NULL DEFAULT now(),
  actor text NOT NULL,
  source text NOT NULL CHECK (source IN ('photo', 'license', 'cctv')),
  camera text,                            -- CCTV camera name
  note text,
  image bytea,                            -- the submitted image or CCTV frame (JPEG), for the reviewer
  status text NOT NULL,                   -- candidates | no_candidates | no_face | error
  faces_found integer,
  latency_ms integer,
  model text,
  error text
);
CREATE INDEX IF NOT EXISTS request_at_idx ON facematch.request (at);
CREATE TABLE IF NOT EXISTS facematch.candidate (
  candidate_id bigserial PRIMARY KEY,
  request_id bigint NOT NULL REFERENCES facematch.request ON DELETE CASCADE,
  rank integer NOT NULL,
  dps_nbr text NOT NULL,
  score real NOT NULL,                    -- cosine similarity, see docs/FACE_MATCH.md
  review_status text NOT NULL DEFAULT 'pending'
    CHECK (review_status IN ('pending', 'confirmed', 'rejected', 'below_threshold')),
  reviewed_by text,
  reviewed_at timestamptz,
  review_note text
);
CREATE INDEX IF NOT EXISTS candidate_pending_idx ON facematch.candidate (review_status) WHERE review_status = 'pending';
CREATE INDEX IF NOT EXISTS candidate_dps_idx ON facematch.candidate (dps_nbr);
