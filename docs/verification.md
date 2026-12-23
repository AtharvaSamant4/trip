# Product verification â€” 23 December 2026

## Whole-source coverage and false-match correction

An independent recursive audit found **12 folders and 4,515 original media files**: **3,434 photographs and 1,081 videos**, approximately **74.26 GiB**. The earlier 4,510 count omitted five DNG photographs classified as generic binary files. Source discovery now normalizes DNG MIME types for both adapters, and real LibRaw decoding is installed through the frozen dependency lock. All five actual source DNGs decoded and completed real worker indexing. The deployed `python -m app.cli audit-source` subsequently reported **0 missing, 0 stale inventory IDs, 0 errors, complete=true**. Discovery checkpoints now carry a schema version; an older checkpoint restarts from the root before it can publish deletions, and a changed root is fenced both on resume and before publication. The live audit after worker restart again covered all 12 folders with zero differences. Inventory completeness does not mean face processing is finished.

The reported incorrect photograph had a stored cosine score of **0.4293**, above the old 0.363 pair-verification baseline. The direct SFace application default is now **0.5**, enforced for existing gallery/original/ZIP authorization as well as new queries. This rejects that stored score, but is **not trip-calibrated**, can exclude valid matches and does not establish general recognition accuracy. The visitor's retired selfie/query vector was not recovered or reused.

Face preprocessing now assesses original-pixel face size, aligns from original pixels, normalizes blur measurement and merges two bounded detector scales. Video sampling preserves ordinary 4K detail. A new actual FFmpeg/model regression initially exposed a missing second face caused by resolution-dependent blur rejection; it passes after the correction. The changed pipeline automatically schedules a full reprocess. Discovery has a separate pool; photo/video dispatch is interleaved and concurrent video claims reserve photo capacity while photos wait. The local index pool uses three slots after checking Docker resource headroom. Private maintenance repaired the five verified missing source records and queued genuine index jobs; no fabricated recognition results were inserted.

| Final check | Actual result |
| --- | --- |
| Frozen Python dependency installation | Passed native frozen sync; clean Docker virtualenv installed **70 runtime packages**, including rawpy 0.26.1 |
| Final backend suite: restricted PostgreSQL/pgvector, Redis/Celery, installed YuNet/SFace, real FFmpeg/MP4/MOV | **63 passed, 3 skipped**, **525.96 seconds** |
| Desktop/mobile Chromium | **14 passed**, **3.3 minutes**, including the separate photo/video preparation counters |
| Old discovery-checkpoint and changed-source regression | **3 passed** within the complete backend suite; a stale checkpoint re-scans, and source changes cannot publish deletion state |
| Ruff, TypeScript and Git whitespace | Passed |
| Production API/frontend images and full Compose startup | Passed; six long-running services healthy, migration service exited successfully; existing volumes retained |
| Populated trip schema and restricted grants | Read-only `database/verify.sql` and migration 001–005 assertions passed |
| Actual public Drive coverage | Both native and deployed-container audits traversed all **12 folders**, found **4,515 media**, and reported zero inventory differences/errors |
| Actual source photo journey | HTTP/Next proxy + real models + PostgreSQL + Celery search, JPEG preview, original **206** range, unchanged individual bytes, async ZIP byte equality, cross-session **404** and deletion **401** passed; final measured prepared-file query took **5.02 seconds**, returning four matches |
| Actual browser journey | Automatic session, one-image consent, real matching gallery, decoded source photo viewer and session deletion passed at phone viewport; final-image run **3.73 seconds** from submission to gallery (earlier run 2.87 seconds) |
| Actual RAW processing | All five original DNGs decoded and were published by real index jobs; attempts to derive accepted single-face query crops from these particular files did not succeed, so positive person retrieval on these RAW samples is not claimed |
| Recovery and fairness | Main ledger recovered after controlled worker restarts; no new-pipeline terminal failures at observation. A real PostgreSQL concurrent-claim test verifies video deferral preserves photo capacity and does not spend retry attempts |

The full album is still processing in the background; the final live count after restart was **310 searchable photos and 26 searchable videos**, with **11 DNG records ready** and no current-pipeline terminal failures. This report does **not** claim all 4,515 files are searchable. Live photo/video counters use the corrected pipeline and will rise as preparation finishes. A fresh selfie is needed to include newly prepared files. The live positive check used a temporary reference derived from a consented source photograph; it verifies plumbing and source consistency, not independent visitor-selfie accuracy. Source-video identity accuracy, physical iOS/Android camera behavior and complete-album latency remain unverified. The three skips are separately licensed ArcFace weights, credentialed private Drive and private Supabase resources. Public-link Drive checks are real and do not validate those credentialed integrations. No cloud deployment is claimed.

The following sections are historical verification records, superseded where noted above.

## Open, one-selfie flow follow-up

The default application now creates anonymous sessions automatically and compares one consented selfie directly with the unnamed, prepared album index. No visitor code, enrollment, reference collection or administrator review is required. Code commit: `15347f9`. The previous enrolled mode remains an explicit compatibility option. Current startup instructions are in [direct-flow.md](direct-flow.md).

| Check | Actual follow-up result |
| --- | --- |
| Frozen Python installation | Passed; fresh API image virtualenv installed 69 runtime packages with `uv sync --frozen --no-dev` |
| Fresh frontend installation | Passed `npm ci --no-audit` (53 installed packages); an earlier fresh `npm ci --ignore-scripts` audit reported 0 vulnerabilities |
| Full backend suite with real PostgreSQL/pgvector, restricted role, Redis/Celery, licensed YuNet/SFace and FFmpeg | **50 passed, 3 skipped**, 431.48 seconds, before the final decoder-safety addition |
| Final-source focused checks after decoder restrictions and group-withdrawal/restart changes | **10 passed, 44 deselected**, 73.25 seconds; direct matching, group/video hits, isolation, source-replacement publication race, consent/withdrawal/restart fencing, bounded queue dispatch, real MP4/MOV pipelines in both modes, and external-playlist rejection. These overlap the full suite and are not additive independent tests |
| Desktop/mobile Chromium | **14 passed**, 2.0 minutes, including automatic sessions, one-selfie consent, persistent partial-result labeling, photo/video viewer/seek, selected ZIP, failures and deletion |
| TypeScript, Ruff, formatting and Git whitespace | Passed; final explanatory copy change also typechecked and built |
| Complete Docker builds and Compose startup | Passed final API and frontend image builds and complete `compose up -d --wait --wait-timeout 600`; six long-running services healthy; migration service exited successfully |
| Actual PostgreSQL migrations/permissions | Migrations 001–005 and `database/verify.sql` passed on the populated trip database; review table absent; unnamed face column nullable; restricted role/RLS retained |
| Worker/reconciler recovery | Stopped only this application's worker/reconciler, removed 5,784 stale broker messages, retained the PostgreSQL ledger and restarted. Pending work was redispatched and real indexing continued; queues are now bounded per pool |
| Actual public Google Drive source | Recursive metadata import completed without credentials: **4,510 files (3,429 photographs, 1,081 videos)**, including nested folders and pages over 50 entries. At final verification **353 files were ready** and indexing continued; no claim that the full album is ready |
| Actual Drive-backed photo journey | Same-source positive reference produced real matches through HTTP/Next proxy + PostgreSQL + Celery; JPEG preview, original 206 range, unchanged individual download, asynchronous ZIP byte equality, cross-session 404 and post-deletion 401 passed. Repeated successfully against the final running images: **3.11 s**, 42 matches in prepared files |
| Actual browser against running app | Phone viewport, automatic anonymous session, consent checkbox, one-image upload, real matching gallery, decoded actual photo viewer and deletion passed; **5.28 seconds** from submit to gallery in an independent run. A run alongside several other queries took 12.40 seconds |
| Measured final warm HTTP search latency | **2.05 s, 3.33 s, 1.14 s**, with 172 ready files at measurement. An earlier cold query before the queue fix took 28.64 s. These are local measurements, not a full-album or concurrency latency guarantee |
| Actual source videos | Five small real Drive videos processed successfully; four needed playback copies. None produced qualifying face observations, so no live positive video-recognition result is claimed for these samples. Positive video matches/timestamps/clips and ZIPs were exercised with fictional faces, real models/FFmpeg and controlled Drive transport |

The positive live reference was derived temporarily from a consented source photograph to verify routing/index consistency. It was not an independently captured visitor selfie and does not establish recognition accuracy for the eight friends. No synthetic gallery result was inserted into the production album. Real source video samples without qualifying faces were not replaced with fabricated positives. Temporary local check portraits are excluded from source archives and removed after verification.

The three skips are separately licensed ArcFace weights, credentialed private Drive integration and private Supabase Storage integration. Public anonymous Drive was exercised independently; it does not validate private credentials or Supabase. Native iOS Safari/physical Android camera checks, independently captured selfie accuracy, full album preparation and internet deployment remain unverified. The running app has an honest partial-preparation banner and preserves the search-time ready-file count/completeness even after indexing progresses.

Local web: **http://localhost:3300**; same-network phone URL: **http://192.168.0.113:3300**; API readiness: **http://localhost:8302/health/ready**. LAN binding is enabled only for web; database, Redis and API remain loopback-bound. Physical phone reachability/firewall configuration has not been certified. The source folder was already shared publicly by its owner; the application did not change sharing. No cloud deployment was performed.

## Earlier enrolled-mode audit (historical results)

This earlier report records the Windows workspace audit and Docker Desktop's Linux engine. The extraction had no Git metadata; local baseline commit `afd874b` preserves it. The implementation was extended in place. Earlier Cloud results were historical and were not treated as proof.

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
