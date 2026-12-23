# Trip Memories

**Default visitor flow: open → consent → one selfie → matching photos/videos → individual originals or ZIP. No login, code, enrollment, or administrator review.**

Start with **[the current automatic selfie-search guide](docs/direct-flow.md)**. It covers public-link or private Drive sources, nested folders, automatic indexing, phone access, downloads, consent/deletion and deployment. Initial album preparation takes time; only prepared media can be searched quickly, and partial results are labeled.

The existing Next.js/FastAPI/PostgreSQL/Redis/Celery architecture is preserved. Direct mode indexes unnamed features from the consented album and uses each visitor's transient selfie as the query. The sections below describe the **legacy enrolled mode** (`RECOGNITION_MODE=enrolled`, `OPEN_ACCESS=false`); their code/enrollment/calibration steps are not required for default SFace direct search.

## Legacy enrolled-mode reference

A private photo and video album for **one trip and eight consenting friends**. Enter the shared code, submit a selfie, find matching original photographs and video appearances, then download originals, selected ZIPs, or supplementary clips. No visitor accounts, subscriptions, public admin panel, or R2.

This repository contains the real application. Production uses local CPU face inference, Google Drive, PostgreSQL/pgvector, Redis/Celery, and private artifact storage. Synthetic result routes are available **only in explicit test mode** to preserve the original milestone regression tests; production configuration rejects them.

## Start here

- [DEPLOYMENT.md](DEPLOYMENT.md): exact local and production commands, credentials, dashboards, DNS and upgrades.
- [MODEL_LICENSES.md](MODEL_LICENSES.md): explicit model installation, licensing and threshold calibration.
- [PRIVACY.md](PRIVACY.md): consent notice, retention, withdrawal and deletion.
- [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md): genuine external/resource/verification limits.
- [Verification report](docs/verification.md): exact tests actually executed.
- [Architecture](docs/architecture.md): implementation, queue isolation, role/RLS and storage boundaries.

## Local quick start

Prerequisites: Docker Engine/Desktop with Compose v2, Python 3.12+, [uv](https://docs.astral.sh/uv/), and about 15 GB free Docker/scratch space. Node 22+ is needed only for native frontend development/tests. Original files remain in your private Google Drive folder.

```sh
# Clone the source repository, or extract the source ZIP instead.
git clone https://github.com/AtharvaSamant4/trip.git trip-memories
cd trip-memories
uv sync --project apps/api --frozen
# Read MODEL_LICENSES.md and obtain consent before submitting any reference images.
uv run --project apps/api python scripts/configure_local.py \
  --backend sface --accept-model-license --drive-credentials /private/path/service-account.json
# If upgrading Milestone 1, use --upgrade to retain your existing local database credentials.
docker compose up --build --wait --wait-timeout 600
```

The setup script prompts privately for your shared code, stores only an Argon2id hash, generates an encryption key and restricted database password, and writes a private `.env`. Keep your PostgreSQL owner credentials unchanged when using an existing database volume. No real credential belongs in Git.

Open **http://localhost:3000**. API port: **8002**. Model files are downloaded explicitly after license acceptance, verified against a manifest, and cached in a separate volume. The separate migration service applies forward migrations and provisions the restricted `trip_backend` database login before API startup. API/worker containers never receive the database owner's credentials.

Ports can be changed with `WEB_PORT`, `API_PORT`, `POSTGRES_PORT` and `REDIS_PORT`;
see DEPLOYMENT.md for matching origin/native settings. All Compose ports are local
loopback bindings. Read [the audit findings](docs/audit.md) and the current
[verification report](docs/verification.md) before deployment.

Configure the trip and enroll all eight participants:

```sh
docker compose exec -T api python -m app.cli init --title "Our trip" --folder-id DRIVE_FOLDER_ID
python scripts/enroll_local.py --slot 1 --name Alice --notice-version enrollment-v1 \
  --consent-received /private/alice-front.jpg /private/alice-angle.jpg /private/alice-outdoors.jpg
# Repeat slots 2–8 with each person's explicit informed consent and their own 3–5 images.
docker compose exec -T api python -m app.cli status
docker compose exec -T api python -m app.cli sync
```

`SIMILARITY_THRESHOLD` has no universal default. Set it after evaluating consenting samples using `python -m app.calibrate`; [the calibration guide](MODEL_LICENSES.md#threshold-calibration) explains the process. While it is unset, visitors see **Search is being prepared** before being asked for photos. After editing `.env`, run `docker compose up -d --force-recreate --wait api worker beat` to load the changed environment, re-enroll when the recognizer changes, and run `index --rebuild` after a pipeline change. The browser returns actual indexed matches, including empty results, not fixtures.

## Implemented behavior

- Argon2id shared-code verification, Redis rate limits, expiring high-entropy HttpOnly sessions, origin checks and session-owned search/media/export authorization.
- Private administrative CLI: initialization, eight enrollment slots, versioned consent records, enrollment, withdrawal, deletion, Drive sync, index/rebuild, status and retry.
- Real YuNet face detection with CPU **ArcFace ONNX** or **OpenCV SFace** recognition. No restricted weights are silently bundled. Multiple references, quality/no-face/multiple-face validation, normalized cosine matching, configurable threshold/ambiguity margin, model versions and whole-original results.
- Recursive, paginated Drive sync with page checkpoints, unique Drive IDs, source version/checksum/size/modified-time metadata, changed/deleted source detection, idempotent jobs and read-only server credentials.
- FFmpeg/OpenCV video processing at configurable presentation-timeline sampling (default **2 fps**), participant matches, every sampled detection, merged appearance intervals, protected original seeking and optional padded MP4 clips. Browser-compatible playback copies are generated where needed; originals remain unmodified.
- PostgreSQL job ledger, atomic claims, fencing tokens, heartbeats, bounded retry/backoff, lease recovery and broker reconciliation. Four Celery queue pools isolate interactive searches, discovery, media indexing and exports within the same worker deployment. Photo/video dispatch is interleaved. A lightweight reconciler handles dispatch/cleanup independently of long jobs.
- Private encrypted short-lived reference staging; shared Supabase Storage artifacts in production; persistent shared local volumes in development; bounded scratch space and crash-leftover cleanup. ZIP generation streams original bytes into bounded temporary archives instead of retaining whole trips in memory.
- Mobile/desktop interface: capture picker/upload fallback, previews, consent, real upload/search/export progress, search history, empty/error states, photo/video filtering, timestamps, whole-original viewer, individual downloads, select-all per media type, selected/all ZIPs and clips.

## Repository

```text
apps/api/app/
  api.py, auth.py, main.py       HTTP routes, session authorization, test-only regression app
  db.py                         production ORM models
  cli.py, calibrate.py           private administration and consented evaluation
  jobs.py, processing.py        durable execution and real processing handlers
  runtime.py, scheduler.py       process/queue supervision and independent reconciliation
  privacy.py, maintenance.py     withdrawal, invalidation, deletion and scratch cleanup
  services/                     local models, Drive, images, video and private storage
apps/api/tests/                 regression, production, real-model, PostgreSQL and live-service tests
apps/web/                      Next.js App Router, retained visual design and working visitor flow
database/migrations/           ordered, versioned forward SQL migrations and server-role policies
database/verify.sql            non-mutating verification, safe on a populated trip
scripts/                       private local setup/enrollment and smoke/integration utilities
compose.yaml                   local PostgreSQL, Redis, migration, API, worker, reconciler and web
```

## Checks

```sh
uv sync --project apps/api --frozen
cd apps/api
uv run ruff check app tests
uv run pytest -q                         # Explicitly reports unconfigured integrations as skipped.
TEST_MODEL_MANIFEST=/absolute/models/manifest.json uv run pytest -q tests/test_real_models.py
cd ../web
npm ci
npm run typecheck
npm run build
npx playwright install --with-deps chromium
npm test
```

For existing Chromium, set `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH`. Real PostgreSQL/Redis/worker tests and the opt-in live Drive/Supabase setup are documented in [DEPLOYMENT.md](DEPLOYMENT.md). Browser tests cover desktop/mobile Chromium; native Safari/Android device checks remain an explicit deployment acceptance step.

## Administrator commands

Run inside the local API container (`docker compose exec -T api python -m app.cli ...`) or locally with a private production environment for a cloud deployment:

```text
init --title "Our trip" --folder-id ID
status
sync
index --kind photo
index --kind video
index --rebuild
retry JOB_UUID
revoke 3
revoke 3 --delete-participant
clear-sessions
storage-init
```

`enroll` accepts 3–5 local paths. `enroll-stdin` is used by `scripts/enroll_local.py` to avoid host/container filesystem assumptions. Failed biometric jobs require fresh references because their temporary uploads are deleted. Rebuilds invalidate existing searches. Withdrawal immediately removes biometric rows and invalidates sessions/exports; object deletion is retried independently.

## Deploy

Use Vercel for `apps/web`, Render for the API, supervised worker and reconciler, Render Key Value/private Redis, and Supabase PostgreSQL/private Storage. Credentials, model acceptance/calibration, provider resources and DNS require your actions. The repository supplies migrations, restricted-role provisioning, CLI workflows, startup commands, health checks and smoke/integration tests. Follow [DEPLOYMENT.md](DEPLOYMENT.md) in order.

Google Drive stays private and is the source of original bytes. Database service keys, encryption keys, access-code hashes and Drive credentials are server-only. Only an optional **public API origin**, without credentials, can use `NEXT_PUBLIC_API_BASE`.
