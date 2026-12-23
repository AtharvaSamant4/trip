BEGIN;
DO $$ BEGIN
    IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='trip_app') THEN
        CREATE ROLE trip_app NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
    END IF;
END $$;
GRANT USAGE ON SCHEMA public TO trip_app;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM pg_namespace WHERE nspname='extensions') THEN
        GRANT USAGE ON SCHEMA extensions TO trip_app;
    END IF;
END $$;
REVOKE CREATE ON SCHEMA public FROM PUBLIC, trip_app;
-- RLS is a database/browser boundary. API ownership checks provide session isolation.
-- Only dedicated server login(s) inherit this non-login group role; never anon/authenticated.
DO $$ DECLARE t text; BEGIN
    FOREACH t IN ARRAY ARRAY[
        'access_sessions','searches','trip','participants','media','participant_references',
        'face_detections','appearances','search_results','processing_jobs','download_jobs',
        'consent_records','participant_media','artifacts','audit_events'
    ] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
        EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',t);
        EXECUTE format('GRANT SELECT,INSERT,UPDATE,DELETE ON %I TO trip_app',t);
        EXECUTE format('CREATE POLICY server_access ON %I TO trip_app USING(true) WITH CHECK(true)',t);
        IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='anon') THEN
            EXECUTE format('REVOKE ALL ON %I FROM anon',t);
        END IF;
        IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='authenticated') THEN
            EXECUTE format('REVOKE ALL ON %I FROM authenticated',t);
        END IF;
    END LOOP;
END $$;
GRANT SELECT ON schema_migrations TO trip_app;
CREATE POLICY server_read ON schema_migrations FOR SELECT TO trip_app USING(true);
INSERT INTO schema_migrations(version) VALUES ('003_server_role');
COMMIT;
