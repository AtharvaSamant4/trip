BEGIN;
CREATE TABLE enrollment_submissions (
    id uuid PRIMARY KEY,
    session_id uuid NOT NULL UNIQUE REFERENCES access_sessions(id) ON DELETE CASCADE,
    display_name varchar(80) NOT NULL,
    reference_ids jsonb NOT NULL,
    consent_version text NOT NULL DEFAULT 'enrollment-v1',
    epoch integer NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','failed')),
    error_message text,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);
CREATE INDEX ix_enrollment_submissions_expires_at ON enrollment_submissions(expires_at);
ALTER TABLE enrollment_submissions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON enrollment_submissions FROM PUBLIC;
GRANT SELECT,INSERT,UPDATE,DELETE ON enrollment_submissions TO trip_app;
CREATE POLICY server_access ON enrollment_submissions TO trip_app USING(true) WITH CHECK(true);
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='anon') THEN
        REVOKE ALL ON enrollment_submissions FROM anon;
    END IF;
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='authenticated') THEN
        REVOKE ALL ON enrollment_submissions FROM authenticated;
    END IF;
END $$;
INSERT INTO schema_migrations(version) VALUES ('004_enrollment_collection');
COMMIT;
