# Product verification — 23 December 2026

The real implementation extends commit `b4f4ec3`; the original milestone regression tests remain. These results describe work actually executed in this Cloud workspace. They do not claim a credentialed cloud deployment or recognition accuracy for the eight real participants.

| Check | Actual result |
| --- | --- |
| Complete Python suite with dedicated PostgreSQL, restricted runtime login, Redis and installed YuNet/SFace models | **32 passed, 3 skipped**, 98.91 seconds |
| Desktop and mobile Chromium Playwright suite | **8 passed**, 3.7 minutes |
| Next.js optimized production build | Passed, static routes and standalone server generated |
| TypeScript `tsc --noEmit` | Passed |
| Ruff lint and format check | Passed; 36 Python source/test files formatted |
| Frontend changed-source Prettier check | Passed |
| Python lockfile check | Passed, 77 resolved packages |
| PostgreSQL 16 / pgvector migrations 001–003 and `database/verify.sql` | Passed against the actual local database |
| Docker Compose configuration | Passed `docker compose config --quiet` |
| PostgreSQL and Redis containers | Running and healthy; actually used by integration tests |
| Built standalone frontend with real native HTTP API / PostgreSQL / Redis | Passed: readiness, same-origin proxy, access cookie, authorized session and deletion/401 |
| Production smoke script CLI | `--help` passed; credentialed deployment journey not executed |

The Python suite emits one upstream Starlette/httpx test-client deprecation warning. No tests were removed to obtain a passing result. An earlier combined browser/inference run exceeded startup timeouts on this small machine; the final suites were run separately and passed.

## What the passing tests exercise

- Argon2id access-code verification/rate limiting, origin checks, hashed session tokens, expiry, deletion and cross-session search/media/export denial.
- The actual private initialization/enrollment commands: repeatable eight-slot initialization, explicit-consent refusal, versioned granted/withdrawn records, encrypted reference staging and asynchronous enrollment jobs.
- Actual YuNet detection and SFace embeddings for two generated fictional adult identities, multiple people in one photograph, same/different-person matching, no-face and poor-quality validation. These are functional tests, not a trip-specific accuracy study.
- Actual FFmpeg sampling, timestamps, padded clips and media decoding. Whole-pipeline cases cover **MP4 and QuickTime MOV**, including a protected browser-compatible MP4 playback copy for MOV originals.
- Actual PostgreSQL vector persistence, two-person photo/video matches, appearance intervals, persisted searches, byte-exact whole originals in protected delivery and ZIPs, ranged video/playback responses, real clip encoding, withdrawal and biometric deletion.
- Checkpointed paginated Drive synchronization using controlled transport: interrupted-page recovery, serialized scans, duplicate prevention, version/MIME changes, deletion (including unseen legacy rows) and restoration/reindexing. This is not a live Google Drive API test.
- Actual restricted PostgreSQL role/RLS/grants, owner-only DDL/migration-write denial, concurrent claims, expired leases, stale-token rejection, bounded retry/backoff and exhaustion.
- Actual Redis/Celery delivery of an enrollment job and cleanup of its encrypted reference objects. This is separate from the lightweight fake-Redis regression tests.
- Browser access/consent/upload and camera-picker fallback, real-mode polling/progress, empty/failure recovery, galleries, actual HTML video seeking, selection and ZIP download events. Browser API responses are controlled; the real backend/model/worker pipelines are tested separately. Physical camera hardware is not simulated as a successful native-device test.

Fixtures contain fictional generated faces and synthetic video. No real trip participant photograph, raw participant selfie, pretrained weight or stored embedding is shipped with the source.

## Explicitly skipped or unexecuted

The three Python skips are:

1. Live Google Drive folder listing/metadata/range delivery: no test service-account credentials/folder/file IDs supplied.
2. Live private Supabase Storage put/get/delete: no test project service credentials/bucket supplied.
3. Actual operator-supplied ArcFace model inference: no separately licensed compatible weights supplied. The adapter is implemented; this result does not equate SFace testing with ArcFace-weight validation.

`tests/test_external.py`, `tests/test_arcface.py` and DEPLOYMENT.md define how to execute those checks. Real-group threshold calibration, the credentialed `scripts/production_smoke.py` journey, native iOS Safari/physical Android acceptance, provider upload/streaming limits, TLS/custom DNS and cloud backup settings require the operator's resources and consent.

Full **current API/frontend Docker image builds and complete Compose application startup remain unverified here**. The machine has a 7.9 GB root filesystem, a rootless VFS Docker driver, and only a few hundred MB free after native dependencies/builds; an earlier multi-image attempt exhausted that capacity. Configuration and actual PostgreSQL/Redis containers were verified, but are not represented as a passed full-container build. Fresh-runner CI defines the full Compose build/health/database check. Local setup recommends at least 15 GB Docker/scratch capacity.

No Render/Vercel/Supabase deployment was created. Git commits are local: GitHub authentication reports an invalid `GH_TOKEN`, and no remote repository is configured. DEPLOYMENT.md includes private-repository publication commands after authentication.
