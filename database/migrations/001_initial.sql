-- Apply once, in lexical order, to an empty PostgreSQL database (Supabase compatible).
-- SQL migrations are the production source of truth; never use ORM create_all in production.
BEGIN;
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE schema_migrations (
    version text PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE access_sessions (
    id uuid PRIMARY KEY,
    token_hash varchar(64) NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    CHECK (expires_at > created_at)
);
CREATE INDEX ix_access_sessions_expires_at ON access_sessions(expires_at);

CREATE TABLE searches (
    id uuid PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES access_sessions(id) ON DELETE CASCADE,
    consent_version varchar(40) NOT NULL,
    reference_count integer NOT NULL CHECK (reference_count BETWEEN 1 AND 3),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_searches_session_id ON searches(session_id);

-- Exactly one trip; no organization/tenant/account concepts.
CREATE TABLE trip (
    id boolean PRIMARY KEY DEFAULT true CHECK (id),
    name text NOT NULL,
    drive_folder_id text,
    recognition_model text NOT NULL DEFAULT 'arcface-pending-review',
    frame_interval_seconds numeric NOT NULL DEFAULT 2 CHECK (frame_interval_seconds > 0)
);
INSERT INTO trip(name) VALUES ('Trip Memories');

-- Eight slots enforce a maximum of eight participants without accounts.
CREATE TABLE participants (
    id uuid PRIMARY KEY,
    slot smallint NOT NULL UNIQUE CHECK (slot BETWEEN 1 AND 8),
    display_name text NOT NULL,
    consent_version text NOT NULL,
    consented_at timestamptz NOT NULL,
    revoked_at timestamptz
);

CREATE TABLE media (
    id uuid PRIMARY KEY,
    drive_file_id text NOT NULL UNIQUE,
    filename text NOT NULL,
    mime_type text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('photo', 'video')),
    byte_size bigint CHECK (byte_size >= 0),
    drive_version text NOT NULL,
    checksum text,
    taken_at timestamptz,
    duration_seconds numeric CHECK (duration_seconds >= 0),
    width integer CHECK (width > 0),
    height integer CHECK (height > 0),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','processing','ready','failed')),
    indexed_version text,
    indexed_model text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- Multiple references per consented participant, no raw reference photo required.
CREATE TABLE participant_references (
    id uuid PRIMARY KEY,
    participant_id uuid NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    embedding vector(512) NOT NULL,
    model_version text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Every detected face can have an embedding; group photos keep independent face rows.
-- Do not index unconsented people: the future adapter must discard unmatched embeddings.
CREATE TABLE face_detections (
    id uuid PRIMARY KEY,
    media_id uuid NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    participant_id uuid NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    embedding vector(512) NOT NULL,
    model_version text NOT NULL,
    timestamp_ms bigint CHECK (timestamp_ms >= 0),
    box jsonb NOT NULL CHECK (jsonb_typeof(box) = 'array' AND jsonb_array_length(box) = 4),
    detection_score real NOT NULL CHECK (detection_score BETWEEN 0 AND 1),
    frame_index bigint CHECK (frame_index >= 0)
);
CREATE INDEX ix_faces_media ON face_detections(media_id);
CREATE INDEX ix_faces_participant ON face_detections(participant_id);
-- Exact vector search is adequate for one small trip. Evaluate HNSW only with real scale.

CREATE TABLE appearances (
    id uuid PRIMARY KEY,
    media_id uuid NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    participant_id uuid NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    start_ms bigint NOT NULL CHECK (start_ms >= 0),
    end_ms bigint NOT NULL CHECK (end_ms >= start_ms),
    similarity real NOT NULL CHECK (similarity BETWEEN -1 AND 1),
    UNIQUE(media_id, participant_id, start_ms, end_ms)
);

CREATE TABLE search_results (
    search_id uuid NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
    media_id uuid NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    similarity real NOT NULL CHECK (similarity BETWEEN -1 AND 1),
    matching_timestamps_ms bigint[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (search_id, media_id)
);

CREATE TABLE processing_jobs (
    id uuid PRIMARY KEY,
    media_id uuid NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    source_version text NOT NULL,
    pipeline_version text NOT NULL,
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','running','succeeded','failed')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    lease_until timestamptz,
    last_error_code text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(media_id, source_version, pipeline_version)
);

CREATE TABLE download_jobs (
    id uuid PRIMARY KEY,
    search_id uuid NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('zip', 'clip')),
    media_ids uuid[] NOT NULL,
    clip_start_ms bigint CHECK (clip_start_ms >= 0),
    clip_end_ms bigint CHECK (clip_end_ms > clip_start_ms),
    status text NOT NULL CHECK (status IN ('pending','running','ready','failed','expired')),
    artifact_path text,
    expires_at timestamptz NOT NULL,
    CHECK (kind <> 'clip' OR (clip_start_ms IS NOT NULL AND clip_end_ms IS NOT NULL))
);

-- No browser/anon database access. Backend connects using a dedicated server role.
-- RLS without browser policies denies access through Supabase's public Data API.
DO $$ DECLARE t text; BEGIN
    FOREACH t IN ARRAY ARRAY[
        'access_sessions','searches','trip','participants','media','participant_references',
        'face_detections','appearances','search_results','processing_jobs','download_jobs',
        'schema_migrations'
    ] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('REVOKE ALL ON TABLE %I FROM PUBLIC', t);
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
            EXECUTE format('REVOKE ALL ON TABLE %I FROM anon, authenticated', t);
        END IF;
    END LOOP;
END $$;
INSERT INTO schema_migrations(version) VALUES ('001_initial');
COMMIT;
