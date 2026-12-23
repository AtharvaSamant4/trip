-- Safe on a populated trip: inspect schema/permissions without modifying participant data.
BEGIN;
DO $$ DECLARE t text; BEGIN
    IF (SELECT count(*) FROM schema_migrations WHERE version IN ('001_initial','002_product','003_server_role','004_enrollment_collection','005_direct_search')) <> 5 THEN
        RAISE EXCEPTION 'Apply all five migrations first';
    END IF;
    IF NOT EXISTS(SELECT 1 FROM pg_extension WHERE extname='vector') THEN
        RAISE EXCEPTION 'pgvector unavailable';
    END IF;
    IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid='participants'::regclass AND contype='c' AND pg_get_constraintdef(oid) LIKE '%slot%1%8%') THEN
        RAISE EXCEPTION 'Eight-slot participant constraint is missing';
    END IF;
    IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid='media'::regclass AND contype='u' AND pg_get_constraintdef(oid) LIKE '%drive_file_id%') THEN
        RAISE EXCEPTION 'Unique Drive ID constraint is missing';
    END IF;
    IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid='participant_references'::regclass AND contype='f' AND confrelid='participants'::regclass AND confdeltype='c') THEN
        RAISE EXCEPTION 'Participant biometric cascade is missing';
    END IF;
    IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid='search_results'::regclass AND contype='f' AND confrelid='searches'::regclass AND confdeltype='c') THEN
        RAISE EXCEPTION 'Search-result cascade is missing';
    END IF;
    IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='trip_app' AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcanlogin) THEN
        RAISE EXCEPTION 'Restricted non-login server role is missing or overprivileged';
    END IF;
    FOREACH t IN ARRAY ARRAY['access_sessions','searches','trip','participants','media',
        'participant_references','face_detections','appearances','participant_media','search_results',
        'processing_jobs','download_jobs','artifacts','consent_records','audit_events'] LOOP
        IF NOT EXISTS(SELECT 1 FROM pg_tables WHERE schemaname='public' AND tablename=t AND rowsecurity) THEN
            RAISE EXCEPTION 'RLS missing for %',t;
        END IF;
        IF NOT (has_table_privilege('trip_app',format('public.%I',t),'SELECT') AND has_table_privilege('trip_app',format('public.%I',t),'INSERT') AND has_table_privilege('trip_app',format('public.%I',t),'UPDATE') AND has_table_privilege('trip_app',format('public.%I',t),'DELETE')) THEN
            RAISE EXCEPTION 'Server table grants missing for %',t;
        END IF;
        IF NOT EXISTS(SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname='server_access') THEN
            RAISE EXCEPTION 'Explicit server RLS policy missing for %',t;
        END IF;
        IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='anon') THEN
            IF has_table_privilege('anon',format('public.%I',t),'SELECT') THEN
                RAISE EXCEPTION 'Anonymous browser role must not read %',t;
            END IF;
        END IF;
    END LOOP;
END $$;
SET LOCAL ROLE trip_app;
SELECT count(*) AS accessible_migration_versions FROM schema_migrations;
RESET ROLE;
ROLLBACK;
