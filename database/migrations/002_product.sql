BEGIN;
-- Invalidate synthetic milestone searches: their IDs must never become real-media grants.
DELETE FROM access_sessions;
ALTER TABLE trip ADD COLUMN consent_epoch integer NOT NULL DEFAULT 0;
ALTER TABLE trip ADD COLUMN sync_generation text;
ALTER TABLE trip ALTER COLUMN frame_interval_seconds SET DEFAULT 0.5;
ALTER TABLE participants ALTER COLUMN consented_at DROP NOT NULL;
ALTER TABLE participants ADD COLUMN enrollment_status text NOT NULL DEFAULT 'unconsented'
    CHECK(enrollment_status IN ('unconsented','pending','ready','failed','withdrawn'));
ALTER TABLE participants ADD COLUMN centroid vector(512);
ALTER TABLE participants ADD COLUMN model_version text;
ALTER TABLE participants ADD COLUMN enrollment_job_id uuid;
ALTER TABLE participants ADD COLUMN created_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE participants ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now();
CREATE TABLE consent_records (
    id uuid PRIMARY KEY,
    participant_id uuid REFERENCES participants(id) ON DELETE SET NULL,
    action text NOT NULL CHECK(action IN ('granted','withdrawn','deleted')),
    notice_version text NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE searches ADD COLUMN status text NOT NULL DEFAULT 'pending';
ALTER TABLE searches ADD COLUMN participant_id uuid REFERENCES participants(id) ON DELETE SET NULL;
ALTER TABLE searches ADD COLUMN epoch integer NOT NULL DEFAULT 0;
ALTER TABLE searches ADD COLUMN error_code text;
ALTER TABLE searches ADD COLUMN error_message text;
ALTER TABLE media ADD COLUMN modified_at timestamptz;
ALTER TABLE media ADD COLUMN indexed_epoch integer;
ALTER TABLE media ADD COLUMN deleted_at timestamptz;
ALTER TABLE media ADD COLUMN seen_generation text;
ALTER TABLE media ADD COLUMN thumbnail_id uuid;
ALTER TABLE media ADD COLUMN playback_id uuid;
CREATE INDEX ix_media_status ON media(status) WHERE deleted_at IS NULL;
CREATE INDEX ix_media_epoch ON media(indexed_epoch);
CREATE INDEX ix_references_participant ON participant_references(participant_id);
CREATE INDEX ix_appearances_lookup ON appearances(participant_id, media_id, start_ms);
ALTER TABLE face_detections ADD COLUMN batch_id uuid;
CREATE INDEX ix_faces_batch ON face_detections(batch_id);
CREATE TABLE participant_media (
    participant_id uuid NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    media_id uuid NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    similarity real NOT NULL CHECK(similarity BETWEEN -1 AND 1),
    pipeline_version text NOT NULL,
    PRIMARY KEY(participant_id,media_id)
);
ALTER TABLE search_results ALTER COLUMN matching_timestamps_ms DROP DEFAULT;
ALTER TABLE search_results ALTER COLUMN matching_timestamps_ms TYPE jsonb
    USING to_jsonb(matching_timestamps_ms);
ALTER TABLE search_results ALTER COLUMN matching_timestamps_ms SET DEFAULT '[]';
ALTER TABLE processing_jobs ALTER COLUMN media_id DROP NOT NULL;
ALTER TABLE processing_jobs ADD COLUMN kind text NOT NULL DEFAULT 'index';
ALTER TABLE processing_jobs ADD COLUMN dedup_key text;
UPDATE processing_jobs SET dedup_key = id::text;
ALTER TABLE processing_jobs ALTER COLUMN dedup_key SET NOT NULL;
ALTER TABLE processing_jobs ADD CONSTRAINT jobs_dedup_unique UNIQUE(dedup_key);
ALTER TABLE processing_jobs ADD COLUMN payload jsonb NOT NULL DEFAULT '{}';
ALTER TABLE processing_jobs ADD COLUMN lease_token text;
ALTER TABLE processing_jobs ADD COLUMN available_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE processing_jobs ADD COLUMN dispatched_at timestamptz;
ALTER TABLE processing_jobs ADD COLUMN progress integer NOT NULL DEFAULT 0 CHECK(progress >= 0);
ALTER TABLE processing_jobs ADD COLUMN total integer NOT NULL DEFAULT 0 CHECK(total >= 0);
ALTER TABLE processing_jobs ADD COLUMN error_message text;
ALTER TABLE processing_jobs ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now();
CREATE INDEX ix_jobs_dispatch ON processing_jobs(status,available_at,dispatched_at);
CREATE INDEX ix_jobs_lease ON processing_jobs(lease_until) WHERE status = 'running';
CREATE TABLE artifacts (
    id uuid PRIMARY KEY,
    object_key text NOT NULL UNIQUE,
    kind text NOT NULL,
    session_id uuid REFERENCES access_sessions(id) ON DELETE SET NULL,
    participant_id uuid REFERENCES participants(id) ON DELETE SET NULL,
    media_id uuid REFERENCES media(id) ON DELETE SET NULL,
    ready boolean NOT NULL DEFAULT false,
    encrypted boolean NOT NULL DEFAULT false,
    byte_size bigint CHECK(byte_size >= 0),
    mime_type text NOT NULL DEFAULT 'application/octet-stream',
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_artifacts_expiry ON artifacts(expires_at);
CREATE INDEX ix_artifacts_session ON artifacts(session_id);
CREATE INDEX ix_artifacts_participant ON artifacts(participant_id);
CREATE INDEX ix_artifacts_media ON artifacts(media_id);
ALTER TABLE media ADD CONSTRAINT media_thumbnail_fk FOREIGN KEY(thumbnail_id) REFERENCES artifacts(id) ON DELETE SET NULL;
ALTER TABLE media ADD CONSTRAINT media_playback_fk FOREIGN KEY(playback_id) REFERENCES artifacts(id) ON DELETE SET NULL;
ALTER TABLE download_jobs ALTER COLUMN media_ids TYPE jsonb USING to_jsonb(media_ids);
ALTER TABLE download_jobs ADD COLUMN artifact_id uuid REFERENCES artifacts(id) ON DELETE SET NULL;
ALTER TABLE download_jobs ADD COLUMN job_id uuid REFERENCES processing_jobs(id) ON DELETE SET NULL;
CREATE INDEX ix_downloads_search ON download_jobs(search_id);
CREATE TABLE audit_events (
    id uuid PRIMARY KEY,
    action text NOT NULL,
    subject_id text,
    created_at timestamptz NOT NULL DEFAULT now()
);
-- No approximate vector index: eight participants and at most forty reference vectors.
-- Exact normalized cosine matching avoids approximation errors at this scale.
INSERT INTO schema_migrations(version) VALUES ('002_product');
COMMIT;
