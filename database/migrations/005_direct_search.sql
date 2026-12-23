BEGIN;
-- 004 existed briefly for reference collection. Retire unused submissions and
-- their staged portraits, without retaining a visitor review workflow.
UPDATE artifacts SET expires_at=now()
WHERE id IN (SELECT value::uuid FROM enrollment_submissions,
    jsonb_array_elements_text(reference_ids) AS value);
DROP TABLE enrollment_submissions;
ALTER TABLE trip ADD COLUMN album_consented_at timestamptz;
ALTER TABLE trip ADD COLUMN album_revoked_at timestamptz;
ALTER TABLE trip ADD COLUMN album_consent_version text;
-- Direct search stores unnamed face features, never an enrolled identity.
ALTER TABLE face_detections ALTER COLUMN participant_id DROP NOT NULL;
CREATE INDEX ix_face_model_media ON face_detections(model_version,media_id)
WHERE batch_id IS NULL AND participant_id IS NULL;
INSERT INTO schema_migrations(version) VALUES ('005_direct_search');
COMMIT;
