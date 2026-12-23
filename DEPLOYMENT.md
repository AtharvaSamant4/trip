# Run and deploy Trip Memories

**Use [docs/direct-flow.md](docs/direct-flow.md) for the default open, one-selfie flow.** Startup now initializes, imports and indexes automatically after explicit group consent. No visitor code, enrollment, or administrator approval is required. Direct SFace uses the application's stricter 0.5 cutoff when the threshold is empty; it is not a calibrated accuracy guarantee.

The enrollment/code/calibration sections below are retained for **legacy mode only** (`RECOGNITION_MODE=enrolled`, `OPEN_ACCESS=false`; setup helper `--legacy-enrollment`). Provider configuration, restricted roles, storage, HTTPS and integration-test details still apply. Production on a single persistent host may use shared local artifacts; distributed/ephemeral Render services require shared private Supabase Storage. The default Compose environment is development; override `APP_ENV`/secure cookies/origins for internet production.

This guide deploys the real application. Account creation, provider plans, your credentials, consent, model acceptance/calibration and DNS are manual operator actions. Database migrations, local restricted-role provisioning, model verification, background reconciliation, inference, source synchronization, searches, exports and cleanup are implemented in this repository.

## 1. Before using real trip media — manual

1. Read [PRIVACY.md](PRIVACY.md) and obtain explicit informed consent from all eight participants before enrollment/indexing.
2. Read [MODEL_LICENSES.md](MODEL_LICENSES.md). Choose the tested OpenCV SFace/YuNet combination or supply a compatible separately licensed ArcFace ONNX model. No model weights are included in the source archive.
3. Create a Google Cloud project, enable **Google Drive API**, create a service account and download its JSON key into a private location outside the repository. Share the existing private trip folder with the JSON file's `client_email` as **Viewer**. Copy the folder ID from its Drive URL. Shared Drive organizational policies may require administrator assistance.
4. Keep the folder private. The implementation uses read-only Drive scope, supports nested folders/pagination and never changes originals or their sharing. It can also load a standard private `authorized_user` credentials JSON if an administrator has separately completed the relevant OAuth authorization; service-account sharing is the primary documented setup.
5. Decide the actual retention/deletion contact and provider backup policy. Do not paste keys into this chat, commit them, or put them in `NEXT_PUBLIC_*` variables.

## 2. Fresh local Docker setup — automated commands plus private prompts

Install Docker Engine/Desktop with Compose v2, Python 3.12+ and uv. Allow approximately 15 GB of Docker/scratch disk; long videos/large exports need more. The application image includes FFmpeg. Node 22+ is needed only for native frontend development or browser tests.

```sh
# Clone the source repository, or extract the source archive instead.
git clone https://github.com/AtharvaSamant4/trip.git trip-memories
cd trip-memories
uv sync --project apps/api --frozen
uv run --project apps/api python scripts/configure_local.py \
  --backend sface --accept-model-license \
  --drive-credentials /private/path/google-drive-service-account.json
docker compose up --build --wait --wait-timeout 600
```

The private setup prompt creates `.env` with an Argon2id code hash, a staging encryption key and random database passwords. It imports the private Google JSON into a quoted server environment value without printing it. Single quotes preserve Argon2's dollar signs in Compose. The plaintext trip code is not stored. If credentials are not available yet, omit `--drive-credentials`; the application can start, but Drive configuration/import must wait for real credentials and cannot return fake trip results.

The threshold prompt may be left blank until calibration. HTTP service startup remains possible, but enrollment/index/search processing require a calibrated `SIMILARITY_THRESHOLD`. The configured model files download only after explicit license acceptance and are verified against a manifest.

Compose starts:

- PostgreSQL 16/pgvector on loopback 5432 with a persistent data volume.
- Private Redis on loopback 6379 with AOF; PostgreSQL still remains the durable job ledger.
- A one-shot migration service. Only this service receives the PostgreSQL owner password. It applies ordered SQL migrations and provisions a restricted `trip_backend` login.
- API on loopback **8002**, supervised Celery queue pools, an independent reconciler (service name `beat`), and frontend on **3000**.
- Shared private artifact/model/scratch volumes. None is public web storage.

Open **http://localhost:3000**. Use the code you chose. API reference: http://localhost:8002/docs (development only). Health: `/health/live` and `/health/ready`. Uploads/results remain unavailable until enrollment/indexing are ready.

If another project occupies these ports, set `WEB_PORT`, `API_PORT`, `POSTGRES_PORT`
and `REDIS_PORT` in the private root `.env`. Defaults remain 3000, 8002, 5432 and
6379. All published ports bind to loopback. Update `ALLOWED_ORIGINS` to the chosen
frontend origin; native development also needs matching `DATABASE_URL`, `REDIS_URL`
and frontend `BACKEND_URL`. Container-to-container addresses remain unchanged.
On machines with several Docker contexts, use the working Linux context explicitly,
for example `docker --context desktop-linux compose ...`.

`docker compose up --wait` now checks frontend HTTP delivery, worker-supervisor
freshness and successful reconciler cycles as well as API/database/Redis health.
These checks do not prove provider credentials, enrollment accuracy or a full visitor
journey. Use the integration and acceptance checks below for those boundaries.

If containers cannot reach the public model host but the laptop can, prefill the
shared cache explicitly after license review (no weights go into the image):

```sh
uv run --project apps/api python -m app.cli models --backend sface --directory ./models --accept-license
docker compose build api web
docker compose create api
docker compose cp models/. api:/models/
docker compose up -d --wait --wait-timeout 1200
```

On an existing stack, stop only its API before copying and restart afterward.
Preserve the license files and complete manifest. Startup verifies model digests
and the selected backend; copying a cache does not bypass license acceptance,
calibration or participant consent. For ArcFace use only your separately licensed
compatible model and matching manifest.

```sh
docker compose logs -f api worker beat
docker compose exec -T api python -m app.cli init --title "Our trip" --folder-id YOUR_DRIVE_FOLDER_ID
```

### Calibration before enrollment/indexing

Install the same licensed models on the laptop for evaluation; keep evaluation portraits private and outside Git:

```sh
uv run --project apps/api python -m app.cli models --backend sface --directory ./models --accept-license
# pairs.json is a private JSON array:
# [{"left":"/private/same-person-1.jpg","right":"/private/same-person-2.jpg","same":true}, ...]
uv run --project apps/api python -m app.calibrate /private/pairs.json \
  --consented --thresholds 0.3 0.4 0.5 0.6 --report /private/calibration.csv
```

Those numbers are evaluation candidates, not recommended universal thresholds. Include both `"same":true` and `"same":false` pairs, with exactly one clear face per reference image. Review same-person/different-person errors using held-out consenting trip examples, select your threshold and `IDENTITY_MARGIN`, then set them in `.env` and recreate the backend services so the changed environment is loaded:

```sh
docker compose up -d --force-recreate --wait api worker beat
```

If the browser reports that recognition calibration is unfinished (older builds
display `Calibrate and set SIMILARITY_THRESHOLD before processing`), the access
code was accepted. Re-entering it does not complete setup. With no consenting
calibration data, leave the threshold unset; the application now explains this
before requesting a selfie. After calibration, configure private Drive access,
enroll consenting participants and finish indexing as described below. A healthy
HTTP service alone does not mean the album is ready for face searches. Use
**Check again** in the browser after the administrator updates configuration.

### Enroll the eight participants — consent required

Use three to five clear references per person, each at most 4 MiB/20 MP. No-face, multiple-face, low-quality and inconsistent-person references fail with a visible job error.

```sh
python scripts/enroll_local.py --slot 1 --name Alice --notice-version enrollment-v1 \
  --consent-received /private/alice-front.jpg /private/alice-angle.jpg /private/alice-outdoors.jpg
# Repeat slots 2–8 with that person's own references and informed consent.
docker compose exec -T api python -m app.cli status
```

The helper sends a bounded ZIP over stdin to the container's private CLI. It does not bind-mount or copy private host folders into an image and does not extract untrusted filenames. Enrollment references are encrypted in the shared private artifact volume and deleted after processing. Wait until each participant is `ready`.

```sh
docker compose exec -T api python -m app.cli sync
docker compose exec -T api python -m app.cli status
# Explicit indexing controls:
docker compose exec -T api python -m app.cli index --kind photo
docker compose exec -T api python -m app.cli index --kind video
```

Sync automatically queues changed/new media. Repeated unchanged syncs do not duplicate media/index jobs. Sync checkpoints folder pages; failed/restarted jobs recover. A completed scan marks removed/unshared originals unavailable. Default sampling is two frames per second; video processing is asynchronous.

### Ongoing administration

```sh
docker compose exec -T api python -m app.cli retry JOB_UUID
docker compose exec -T api python -m app.cli index --rebuild
docker compose exec -T api python -m app.cli revoke 3
docker compose exec -T api python -m app.cli revoke 3 --delete-participant
docker compose exec -T api python -m app.cli clear-sessions
```

Rebuild changes the whole index epoch and invalidates old searches. A recognizer/model change also requires fresh enrollment references; vectors from different models are never compared. Failed search/enrollment jobs require resubmission because raw uploads are removed. Superseded/expired-session jobs are not reusable.

This audit revision changes the processing pipeline version to `trip-pipeline-2`
for stricter browser playback checks and makes model IDs independent of JSON line
endings and formatting. Existing byte-hashed model IDs need a one-time fresh
enrollment and `index --rebuild` after upgrading. Thereafter identical weights and
backend have the same ID on Windows/Linux, including a laptop administrator CLI.
Changing only the configured backend cannot silently reuse a different installed
manifest: explicitly install the selected licensed model, re-enroll and rebuild.

```sh
docker compose exec -T db psql -U trip -d trip -v ON_ERROR_STOP=1 -f - < database/verify.sql
docker compose down             # Preserve all volumes.
```

Only use `docker compose down -v` for an intentional destructive local reset. It deletes local database and artifact volumes.

## 3. Upgrading Milestone 1 — preserve data/credentials

1. Back up the existing database and private `.env` first. Do not replace existing `POSTGRES_*` credentials with example values; PostgreSQL does not change them merely because environment variables change.
2. Stop application workers/API while applying migrations.
3. Run `scripts/configure_local.py --upgrade --backend sface --accept-model-license ...`. It retains local database credentials and writes a private `.env.backup`; it replaces the plaintext visitor code with a new hash. Preserve the backup securely until the upgrade is verified.
4. Run `docker compose up --build --wait --wait-timeout 600`. The migration ledger skips already applied SQL. Migration 002 extends the original schema and invalidates synthetic sessions; original Drive metadata is not discarded.
5. Install/accept models, calibrate, initialize/enroll the eight slots and synchronize the real source. Milestone 1 never performed real biometric enrollment, so no real model installation should be assumed.

Migrations are forward-only and run separately from HTTP/worker startup. Do not run ORM `create_all` against production or rerun an already recorded migration manually.

## 4. Native development/hot reload

Generate the private root `.env` as above. Run all Python API/worker/CLI commands from the repository root so their configured relative model/artifact paths agree.

```sh
docker compose up -d --wait db redis
# Supply a private owner URI and apply/provision locally; the API uses the restricted URI from .env.
# Alternatively build/run only the migration image:
docker compose build api
docker compose run --rm migrate
uv run --project apps/api python -m app.cli models --backend sface --directory ./models --accept-license
uv run --project apps/api python -m app.runtime api
# Separate terminals, also from the repository root:
uv run --project apps/api python -m app.runtime worker
uv run --project apps/api python -m app.runtime beat
```

Native API/worker tests require FFmpeg and ffprobe on PATH. Install with your OS package manager if not using the image. For native administration, use `uv run --project apps/api python -m app.cli enroll SLOT NAME /private/ref1.jpg /private/ref2.jpg /private/ref3.jpg --notice-version enrollment-v1 --consent-received` instead of the container helper.

```sh
cd apps/web
cp .env.example .env.local
npm ci
npm run dev
```

The web development origin is localhost:3000 and its API rewrite points to 127.0.0.1:8002. Python dependency versions are in `uv.lock`, Node versions in `package-lock.json`.

## 5. Production resources — manual dashboards

The source repository is [AtharvaSamant4/trip](https://github.com/AtharvaSamant4/trip). Its `main` branch contains the audited implementation and preserved baseline history. Keep runtime credentials, models and private trip data outside Git. To obtain the source:

```sh
git clone https://github.com/AtharvaSamant4/trip.git trip-memories
cd trip-memories
```

### Supabase PostgreSQL

1. Create a project in a region near Render. Use a separate owner/migration connection and restricted runtime login.
2. Set the owner's standard `postgresql://` URI in a private shell as `MIGRATION_DATABASE_URL`; use direct/session-pooler details supplied by Supabase and TLS.
3. Apply migrations and create the backend login:

   ```sh
   cd apps/api
   uv run python -m app.cli migrate --directory ../../database/migrations
   uv run python -m app.cli create-db-login --name trip_backend
   psql "$MIGRATION_DATABASE_URL" -v ON_ERROR_STOP=1 -f ../../database/verify.sql
   ```

   The login command prompts privately for its password. The runtime SQLAlchemy URL begins `postgresql+psycopg://`, uses the restricted login and `?sslmode=require` (or verified TLS), and percent-encodes special characters. For Supabase poolers use the exact project-qualified username the dashboard specifies. Prefer a direct/session-pooler connection; transaction pooling needs explicit prepared-statement compatibility evaluation.
4. `trip_app` has explicit server DML policies/grants and no schema-create/RLS-bypass rights. Browser anon/authenticated roles have none. Do not use an owner or Supabase service key as a browser database client.

### Supabase Storage

1. Create a bucket named `trip-private` with **Public disabled**, or run `python -m app.cli storage-init` after setting production server storage credentials.
2. Set bucket/project maximum file-size limits to accommodate your chosen `MAX_EXPORT_BYTES` and playback artifacts. The free tier's limits may be too small for a video ZIP; choose an adequate plan or lower application limits. Do not make the bucket public to work around delivery.
3. Give only backend services the server `service_role` JWT key (or compatible server secret). Do not add public object-read policies. The application verifies the bucket is private before writes/reads.
4. Original media is never permanently uploaded here. Only encrypted short-lived references, thumbnails, compatible playback copies and expiring ZIPs/clips use this private bucket. No signed/unrestricted storage links are returned to browsers.

### Render

Create these services from the same private repository and region:

| Service | Type | Docker configuration / command |
| --- | --- | --- |
| API | Web Service | Build context repository root; Dockerfile `apps/api/Dockerfile`; command `python -m app.runtime api`; port uses Render `$PORT`, fallback 8002; health `/health/ready` |
| Worker | Background Worker | Same context/image; `python -m app.runtime worker`; supervises separate interactive/media/export Celery queue pools |
| Reconciler | Background Worker | Same image; `python -m app.runtime beat`; exactly one instance; independently dispatches/expires/deletes |
| Redis | Render Key Value | Internal Redis URL; private network; no-eviction policy and persistence where available |

Allow model bootstrap/download time in initial health checks. Start with approximately 1 GB API RAM and 2–4 GB worker RAM, measure the trip, and keep per-pool concurrency at one initially. Large exports/long videos also need adequate ephemeral scratch disk. The worker cleans its own expired-lease scratch directories; permanent data is not kept on a Render local filesystem.

Configure the API, worker and reconciler environment consistently:

```dotenv
APP_ENV=production
DEMO_MODE=false
TRIP_ACCESS_CODE_HASH=<Argon2id hash from private hash-code command>
ARTIFACT_ENCRYPTION_KEY=<same generated Fernet key on all services>
DATABASE_URL=<restricted postgresql+psycopg URL with TLS>
REDIS_URL=<private/internal Redis URL; rediss:// for public TLS endpoints>
ARTIFACT_BACKEND=supabase
SUPABASE_URL=https://<project>.supabase.co
SUPABASE_SERVICE_KEY=<server-only service_role key>
SUPABASE_BUCKET=trip-private
DRIVE_CREDENTIALS_FILE=/etc/secrets/google-drive.json
MODEL_BACKEND=sface
MODEL_MANIFEST=/models/manifest.json
MODEL_LICENSE_ACCEPTED=true
SIMILARITY_THRESHOLD=<your calibrated value>
IDENTITY_MARGIN=<your evaluated ambiguity margin>
ALLOWED_ORIGINS=https://trip.example.com
COOKIE_SECURE=true
SESSION_TTL_MINUTES=60
VIDEO_FPS=2
WORKER_CONCURRENCY=1
PRIVACY_CONTACT=<how your friends contact the administrator>
```

Create a Render **Secret File** named `google-drive.json` containing the private service-account JSON. Alternatively set the server-only `DRIVE_CREDENTIALS_JSON` value; do not use both unnecessarily. For ArcFace, set `MODEL_BACKEND=arcface` plus the privately configured `ARCFACE_MODEL_URL` and expected digest after obtaining permission. No restricted weights are supplied.

Do not pass `MIGRATION_DATABASE_URL`/owner credentials to normal API/worker/reconciler services. Apply production migrations through the private owner CLI/SQL editor before deploying a schema-dependent revision. The startup role prepares only explicitly accepted model caches; it does not assume local files survive a restart.

### Vercel, HTTPS and API domain

1. Import the private repository, **Root Directory `apps/web`**, Next.js preset, Node 22+, install `npm ci`, build `npm run build`.
2. Set build-time `BACKEND_URL=https://<render-api-host>` for the same-origin `/api` rewrite.
3. For reliable large video/ZIP delivery, configure custom same-site domains: frontend `https://trip.example.com` on Vercel and API `https://api.trip.example.com` on Render. Add the DNS records the dashboards provide and wait for HTTPS certificates.
4. Set frontend build variable `NEXT_PUBLIC_API_BASE=https://api.trip.example.com`. It is a public origin only, **never credentials or an unrestricted media URL**. Rebuild after changing it. Keep `BACKEND_URL` configured for ordinary rewrite use as well.
5. Set API `ALLOWED_ORIGINS` to the exact frontend HTTPS origin; no wildcards. CORS allows credentials and Range requests. Cookies stay host-only on the API, HttpOnly/Secure/SameSite=Strict; same-site custom domains avoid third-party-cookie restrictions. Do not use unrelated Vercel/Render default domains for a direct-API cookie flow.
6. Without custom domains, leave `NEXT_PUBLIC_API_BASE` empty and use the same-origin rewrite. Reference images are prepared to under 1 MB each (under 3 MB aggregate) for proxy compatibility. Explicitly test large responses/seeking/timeouts on your selected Vercel plan; external proxy delivery is not assumed to be a CDN.

No dashboard services or domains were silently provisioned by the repository. Provider account/resource and secret configuration is your manual step.

## 6. Production administrator workflow

The admin surface is a private CLI, not a visitor-code-protected web panel. Keep a private production environment file on a trusted laptop (ignored by Git), with the same restricted database URL, private storage credentials, model manifest/backend/threshold and encryption key as the deployed workers.

```sh
# Install exactly the configured permitted model locally first.
uv run --project apps/api python -m app.cli models --backend sface --directory ./models --accept-license
uv run --project apps/api --env-file .env.production python -m app.cli storage-init
uv run --project apps/api --env-file .env.production python -m app.cli init --title "Our trip" --folder-id DRIVE_FOLDER_ID
uv run --project apps/api --env-file .env.production python -m app.cli enroll 1 Alice \
  /private/alice1.jpg /private/alice2.jpg /private/alice3.jpg --notice-version enrollment-v1 --consent-received
# Repeat slots 2–8.
uv run --project apps/api --env-file .env.production python -m app.cli sync
uv run --project apps/api --env-file .env.production python -m app.cli status
```

In the laptop production environment use its local `MODEL_MANIFEST=./models/manifest.json` path and the identical threshold/backend, not the Render container path. Supabase staging is shared, so local CLI enrollment does not assume remote disk sharing. The deployed interactive worker validates/enrolls the uploaded references asynchronously.

Revoke/delete with the same CLI prefix, rotate the code hash through server secrets and run `clear-sessions` when revoking all access. Rebuild after pipeline changes. Never use the visitor code to authorize administration.

## 7. Automated checks and external tests

### Unit, real models, frontend

```sh
uv sync --project apps/api --frozen
cd apps/api
uv run ruff check app tests
uv run pytest -q
TEST_MODEL_MANIFEST=/absolute/path/models/manifest.json uv run pytest -q tests/test_real_models.py
cd ../web
npm ci
npm run typecheck
npm run build
npx playwright install --with-deps chromium
npm test
```

If port 3000 is occupied, run browser checks with `PLAYWRIGHT_PORT=3301 npm test`
(PowerShell: `$env:PLAYWRIGHT_PORT='3301'; npm test`). The test runner starts its
own server and refuses an occupied port so an unrelated application cannot be
mistaken for Trip Memories. Use `-- --workers=1` on a busy laptop.

Real-model tests use generated fictional faces and actual ONNX/OpenCV/FFmpeg execution. They are skipped, not called passed, unless model paths are supplied. ArcFace has a separate optional operator-weight test. Browser tests cover actual browser actions with controlled API responses and real video/download transport; backend pipeline tests exercise actual inference, media decoding, persistence and archives separately.

### PostgreSQL, Redis and worker integration

Use a **dedicated migrated database whose name ends `_test`**. Never point these tests at your real trip database; the product test fixture truncates application rows only after verifying that dedicated name. Apply migrations with its owner connection, then create a separate restricted test login through `create-db-login`.

```sh
export TEST_POSTGRES_OWNER_URL='<owner postgresql:// URI for trip_product_test>'
export TEST_PRODUCT_DATABASE_URL='<restricted postgresql+psycopg:// URI for the same *_test DB>'
export TEST_REDIS_URL='redis://127.0.0.1:6379/15' # Dedicated Redis test DB.
export TEST_MODEL_MANIFEST='/absolute/models/manifest.json'
cd apps/api
uv run pytest -q tests/test_product.py tests/test_postgres.py
```

These include actual PostgreSQL vector persistence, non-owner RLS/grant/DDL checks, concurrent claims/lease recovery, actual Redis/Celery delivery and encrypted-reference deletion. The worker test launches its own dedicated consumer and does not use real trip photos. A controlled Drive transport supports deterministic whole-pipeline tests; it is not reported as a live Google API check.

### Live Google Drive and Supabase — manual credentials required

Create a dedicated Drive test folder. Upload the generated fixture from `apps/api/tests/fixtures` under a name beginning `trip-test-`; give the service account Viewer access. Use a dedicated **private** Supabase integration bucket. Then:

```sh
export LIVE_DRIVE_CREDENTIALS_FILE='/private/test-service-account.json'
export LIVE_DRIVE_TEST_FOLDER_ID='<dedicated folder ID>'
export LIVE_DRIVE_TEST_FILE_ID='<trip-test- fixture file ID directly in that folder>'
export LIVE_SUPABASE_URL='https://<test-project>.supabase.co'
export LIVE_SUPABASE_SERVICE_KEY='<server-only test key>'
export LIVE_SUPABASE_TEST_BUCKET='trip-integration-private'
cd apps/api
uv run pytest -q tests/test_external.py
```

The Drive test checks real folder listing/metadata/range delivery. The Storage test verifies privacy and writes/reads/deletes an opaque test object. Missing credentials produce explicit skips. Do not mark them passed merely because controlled/unit transports passed.

### Production smoke and device acceptance

After real enrollment/indexing, run the smoke script with an explicitly consented participant selfie known to match an indexed original:

```sh
python scripts/production_smoke.py --base-url https://api.trip.example.com \
  --origin https://trip.example.com --reference /private/my-selfie.jpg --consented
```

It prompts privately for the trip code, polls the real worker, checks original/range access, creates/downloads a small selected ZIP, tests a second authorized session cannot read the first search, and deletes its temporary sessions. It does not destroy enrollment data. Run native iOS Safari and Android Chrome acceptance manually: capture and upload fallback, consent, progress, complete photo viewer, video seeks, individual and ZIP downloads, expiry and withdrawal. Do not use real participant media in automated tests without explicit consent.

## 8. Backups, recovery and operation

- Enable Supabase backups/PITR appropriate to the chosen plan and disclose its real retention. Take a database backup before migrations. Keep migration-owner credentials, runtime credentials and encryption keys in a secret manager; do not log or export them with source.
- Original recovery comes from Drive. Generated ZIPs/clips can be regenerated. Private reference staging needs the same encryption key on API/worker, but expired uploads should be resubmitted rather than resurrected indefinitely.
- Restarting Redis or workers does not lose PostgreSQL pending jobs. The reconciler republishes stale dispatches and recovers expired leases; fencing rejects late results. Worker pools isolate short searches from long indexing/exports.
- After restoring a database snapshot, keep visitors offline, reconcile consent withdrawals since that backup, reapply revocations, run `clear-sessions`, verify migrations/role policies and rebuild as needed before reopening. Historical backups may contain pre-withdrawal data until provider retention expires.
- Monitor job failures/progress, queue depth, worker RAM/scratch capacity, Drive quota and artifact cleanup. Increase storage/plan capacity or reduce configured limits when large jobs fail; never publish private originals as a workaround.
- Run only one reconciler. Model/license/configuration changes require consistent API/worker/reconciler secrets and a restart. Use `index --rebuild` after pipeline changes and re-enroll after recognizer changes.

## 9. Deployment acceptance checklist

- [ ] Private repository, no secrets/weights/caches in source.
- [ ] Migrations 001–003 applied; `database/verify.sql` passes; runtime login is not owner/superuser/RLS-bypass.
- [ ] Code is Argon2id-hashed; HTTPS/Secure cookies/exact origins configured.
- [ ] Private Drive folder and private Storage bucket verified; provider upload/export limits adequate.
- [ ] Model licenses acknowledged, model digests verified, threshold evaluated on consenting examples.
- [ ] Eight slots initialized and explicit participant consent/enrollment recorded.
- [ ] Real photo/video indexing succeeds; worker/reconciler survive restart.
- [ ] Phone/desktop search, originals, timestamps, clips and selected/all ZIPs work.
- [ ] Cross-session requests denied; withdrawal/deletion invalidates grants and clears biometric rows/artifacts.
- [ ] Live provider tests, production smoke and physical-device checks executed with your credentials.
- [ ] Backup retention/recovery and deletion contact communicated to all eight friends.
