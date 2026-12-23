# Product verification â€” 23 December 2026

This report records the current audit on the Windows workspace and Docker Desktop's Linux engine. The extraction had no Git metadata; local baseline commit `afd874b` preserves it. The implementation was extended in place. Earlier Cloud results are historical and were not treated as proof.

| Check | Actual current result |
| --- | --- |
| Fresh Python dependency installation | Passed with Python 3.12 and uv 0.13.9; updated lockfile installs Pillow 13.0.0 and cryptography 51.0.1 |
| Python lockfile validation | Passed; 77 resolved packages |
| Backend with actual PostgreSQL/pgvector, restricted runtime login, Redis/Celery, YuNet/SFace and FFmpeg | **39 passed, 3 skipped**, 175.04 seconds, including the missing-calibration follow-up |
| Native SQLite/real-model suite after dependency refresh, before the two new portability/health unit cases | **32 passed, 7 skipped**, 55.98 seconds; the extra skips were PostgreSQL and worker integrations subsequently exercised above |
| Desktop and mobile Chromium Playwright | **12 passed**, 1.8 minutes, including missing-calibration and expired-session recovery, one worker, port 3301 |
| Next.js optimized production build | Passed natively in the original audit and in the rebuilt production image for the calibration follow-up |
| Final-source TypeScript | Passed |
| Ruff lint / format | Passed; 39 Python application/test files formatted |
| Changed frontend Prettier / Git whitespace | Passed |
| Actual HEIF, AVIF and TIFF encode/decode with updated Pillow/pillow-heif | Passed for all three formats |
| npm production dependency advisory scan | 0 reported vulnerabilities |
| Python dependency advisory scan | 1 remaining upstream Pillow advisory; not suppressed; see below |
| Migrations 001â€“003 and database/verify.sql | Passed against the dedicated actual PostgreSQL test database |
| Docker Compose configuration | Passed |
| Final API and frontend Docker builds / complete Compose startup | Passed `compose build api web`, then `compose up -d --no-build --wait --wait-timeout 600` for the calibration follow-up; all six long-running services healthy; migrations exited successfully. Licensed model cache prefilled explicitly as described below |
| Actual HTTP proxy / cookie / session deletion | Passed against the actual standalone frontend and real API, including cookie, history, deletion and subsequent 401 |
| Actual browser against the running application | Passed actual code entry, real API calibration preflight, no premature upload prompt or code re-entry, check-again control, privacy and session deletion; screenshot visually inspected |
| Worker/reconciler restart health | Passed worker/reconciler restart, new reconciler heartbeat and all three worker pools responding online |
| Private source archive | Generated from committed source only; verified private environment files, weights, caches, runtime data and private-key blocks are excluded |

The backend emits one upstream Starlette/httpx test-client deprecation warning. Browser runs emit environment color-variable warnings. No tests were deleted or skipped to obtain passing results. An initial fresh SQLite run found three naive/aware timestamp comparison failures in atomic claims; those were corrected and the native suite rerun successfully.

The initial container startup failed while downloading models from the public
model host. The laptop's explicitly installed, digest-verified YuNet/SFace cache
and license files were copied into the shared model volume. Full Compose startup
then passed. This verifies an explicitly prefilled cache; successful outbound
model downloads from this Docker network are not claimed. DEPLOYMENT.md gives
the exact fallback commands. No model weights are in the image/source ZIP.

Inside the API image, actual SFace detection and FFmpeg MP4/MOV sampling and clips
also passed. Runtime UID 10001, the restricted `trip_backend` database role and
absence of owner credentials from the runtime environment were checked.

## What was exercised

- Shared-code hashing and rate limits; origin checks; expiring hashed sessions; session-owned history, media and exports; cross-session denial and deletion.
- Eight-slot initialization, administrative consent records and encrypted asynchronous enrollment staging. New coverage withdraws consent during staging and checks that a late uploader cannot queue stale consent.
- Actual YuNet detection and SFace recognition with generated fictional identities, multiple-face/quality rejection, normalized matching, and actual PostgreSQL vector storage. These are functional checks, not accuracy calibration for real participants.
- Real FFmpeg sampling, MP4/MOV indexing, compatible playback, appearance intervals, protected whole originals/ranges, byte-exact ZIP entries and clips, using controlled Drive transport. This is explicitly not a live Google provider test.
- New regression coverage verifies model IDs across Windows/Linux JSON formatting, process-generation health heartbeats, thumbnail cleanup during long video processing, session-revoked derivative streams, suffix ranges and HEAD, publication checks after cached validation, and recovery after a committed result exhausts its final lease attempt.
- The missing-calibration follow-up verifies authenticated session preflight, rejection before staging/job creation, and a configured zero threshold being distinct from an absent value. The browser explains unfinished setup before requesting references; only HTTP 401 errors offer code re-entry. Recognition remains blocked until the operator calibrates with consenting examples.
- Actual restricted role/RLS/grants and DDL/migration-write denial; concurrent claims, stale tokens, lease recovery, retry backoff and exhaustion; actual Redis/Celery delivery and encrypted-upload deletion.
- Desktop/mobile browser consent/upload/progress, camera-picker fallback, failures/empty results, video seeking, selection, downloads and deletion. The automated browser suite uses controlled API responses. The separate live local check above uses the actual HTTP frontend/API.

## Explicit skips and remaining acceptance

The final backend skips are exactly:

1. Live Google Drive folder listing/metadata/range delivery: dedicated test credentials/folder/file IDs absent.
2. Live private Supabase Storage put/get/delete: dedicated project credentials/bucket absent.
3. Licensed operator-supplied ArcFace inference: compatible separately licensed weights absent. SFace does not validate ArcFace.

No real participant enrollment/consent, group threshold calibration, credentialed production-smoke journey, native iOS Safari/physical Android camera check, provider limits/TLS/DNS/backup policy or cloud deployment is claimed. No provider credentials were requested in chat. Deployment configuration and opt-in tests remain in DEPLOYMENT.md.

The Python advisory scan still reports [CVE-2026-137940](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9) for Pillow 13.0.0. The application does not use the affected ImageMath operations. The indicated 13.1.0 fix returned 404 on PyPI at verification time. See [audit.md](audit.md); the scan is not described as clean.

## Reproduce

Install from the lockfiles and follow DEPLOYMENT.md for a dedicated migrated `*_test` database, restricted test login, Redis test DB and explicitly installed model manifest. Set the documented `TEST_*` variables privately, then run:

```powershell
python -m uv sync --project apps/api --frozen --python 3.12
apps/api/.venv/Scripts/python.exe -m pytest -q -rs apps/api/tests
apps/api/.venv/Scripts/ruff.exe check apps/api/app apps/api/tests
apps/api/.venv/Scripts/ruff.exe format --check apps/api/app apps/api/tests
cd apps/web
npm ci
npm run build
npm run typecheck
npx playwright install chromium
$env:PLAYWRIGHT_PORT='3301'
npm test -- --workers=1
```

This machine's ignored private configuration selects frontend port **3300**, API
**8302**, PostgreSQL **55432** and Redis **56379** to coexist with unrelated stacks.
The source defaults remain 3000/8002/5432/6379. Local access configuration and the
generated access-code file are excluded from the source ZIP. Use your own private
code, provider credentials and consent/calibration procedure before real use.

```powershell
docker --context desktop-linux compose up -d --build --wait --wait-timeout 1200
docker --context desktop-linux compose ps
docker --context desktop-linux compose exec -T api python -m app.cli status
docker --context desktop-linux compose logs -f api worker beat
docker --context desktop-linux compose down # Preserve all volumes.
```

Local frontend: http://localhost:3300. API readiness:
http://localhost:8302/health/ready. The generated local access code is only in
ignored `.local-validation/access-code.txt`. The trip has eight **unconsented**
slots and no imported originals. Real media search requires private Drive
configuration, consenting enrollment and threshold calibration.

Container restarts were checked without an active real-media job. Durable
in-flight recovery/fencing was exercised through PostgreSQL integration tests;
hard-killing a production worker during a long real video remains an operator
acceptance check. Source is published to the operator-supplied
[AtharvaSamant4/trip repository](https://github.com/AtharvaSamant4/trip), on `main`.
This publishes application source only; no cloud deployment was performed.
