# Start the open selfie-search app

The default flow is **open → consent → upload one selfie → view matching photographs/video appearances → download originals or a ZIP**. No account, code, enrollment, reference collection, or administrator approval is involved. One trip and exactly eight legacy participant slots remain; visitors do not fill these slots.

## Start

Install Docker/Compose v2, Python 3.12+ and uv. Read [model licenses](../MODEL_LICENSES.md) and [privacy](../PRIVACY.md), then obtain permission from everyone whose face features will be indexed, including bystanders. Allow at least 15 GB Docker/scratch space; large videos and ZIPs need more.

```sh
uv sync --project apps/api --frozen
uv run --project apps/api python scripts/configure_local.py \
  --backend sface --accept-model-license \
  --folder 'https://drive.google.com/drive/folders/YOUR_FOLDER_ID' \
  --public-drive --consent-confirmed
docker compose up --build --wait --wait-timeout 600
```

Use `--upgrade` for an existing `.env`, retaining database passwords/volumes. Preserve its private `.env.backup` outside source archives. For a private Drive folder omit `--public-drive`, pass `--drive-credentials /private/service-account.json`, enable the Drive API and share the folder with that service account as Viewer. No credentials go in chat, Git, browser code or ZIPs.

Open **http://localhost:3000**. This workspace instead uses **http://localhost:3300**, API **http://localhost:8302**, PostgreSQL **55432**, Redis **56379**. On this Windows machine use `docker --context desktop-linux compose …` if the default context is unavailable.

Startup applies five forward migrations, provisions the restricted backend database role, initializes the trip and eight empty legacy slots, records the explicitly configured group attestation, and queues recursive discovery/indexing. Keep API, worker and reconciler (`beat`) running. Participant enrollment is unnecessary. Only pass `--consent-confirmed` with actual permission; it does not fabricate eight individual consent records.

For an existing setup, the equivalent private configuration is:

```dotenv
OPEN_ACCESS=true
RECOGNITION_MODE=direct
SOURCE_FOLDER_ID=YOUR_FOLDER_ID
TRIP_TITLE=Our trip
DRIVE_ACCESS_MODE=public_link
TRIP_BIOMETRIC_CONSENT_CONFIRMED=true
MODEL_BACKEND=sface
MODEL_LICENSE_ACCEPTED=true
SIMILARITY_THRESHOLD=
```

Recreate API/worker/reconciler after changing their environment. SFace uses the application's **0.5 cosine cutoff** when the threshold is empty in direct mode. This stricter default replaces the 0.363 pair-verification baseline after a reported false match at 0.4293. It is not trip-calibrated, and stricter matching can miss valid appearances. ArcFace needs separately licensed compatible weights and an evaluated threshold. No restricted weights are silently fetched.

## Preparation and results

The source is indexed once using real YuNet/SFace or licensed ArcFace inference and FFmpeg. Qualifying detected faces are indexed without names, after group consent. Detection combines two bounded scales with duplicate suppression; face size/alignment use original pixels and blur is measured on a normalized face crop. Video sampling retains ordinary 4K detail (maximum edge 4096), with bounded detector input separately. One temporary selfie is compared directly with the prepared features using exact pgvector cosine queries. Whole group photographs are returned, never face crops. Video matches have sampled timestamps; browser-compatible playback copies and optional clips supplement unchanged original downloads.

An unprocessed folder with thousands of files cannot produce all face matches in seconds. The page polls discovered/ready/failed counts. Once files are ready, visitors can search those files; the preparation banner explicitly says results are partial. Upload the selfie again after more files are ready to include new matches. Query vectors are not retained for ongoing automatic re-search. Initial album/video processing may take hours. Warm query latency depends on index size and server resources.

The anonymous HttpOnly cookie is a temporary browser session, not a login. Search/media/export URLs remain session-owned. One visitor cannot read another's gallery by changing an ID. Open face search is not identity authentication: possession of a matching portrait is enough to query, and false matches/misses remain possible.

Phone images up to 64 MB are resized in the browser to a bounded JPEG before upload. JPEG/PNG/WebP work broadly; HEIC uploads depend on browser decoding support. Source HEIC and DNG RAW files are decoded on the backend and viewed through whole-image JPEG previews; original bytes remain downloadable. DNG decoding uses LibRaw with a 30 MP bound. Large-photo face quality/alignment now use original pixels after bounded detector resizing, improving eligibility of smaller faces in group shots. This changes pipeline identity and automatically queues reprocessing. Native Safari/Android camera handling still needs physical-device checks.

## Public or private Drive

`public_link` is explicit opt-in for a source already shared with **Anyone with the link**. It uses anonymous Google embedded-folder/download endpoints, with no API key or browser cookies. Recursive folders and folders exceeding 50 entries are supported. It never changes sharing. Google quotas, download restrictions or HTML changes can interrupt imports. Last-Modified/length or ETag validators are weaker than authenticated Drive revision metadata.

Public Drive originals remain accessible outside this application; session protection cannot make them private. The privacy dialog discloses this. For private originals use `DRIVE_ACCESS_MODE=private` and server-only read-only Google credentials. The backend never changes original files.

## Deletion and recovery

Selfie consent is required for each search. Uploads are encrypted in temporary storage, retired on completion/failure and expire by default within 30 minutes if unfinished. Query vectors are never saved. Session deletion immediately removes its search/results/export authorization; the reconciler deletes artifact bytes. Downloads already saved cannot be recalled.

Group withdrawal purges the entire unnamed face index and invalidates sessions/exports. An unnamed index cannot safely attribute a removal to one participant slot. Private maintenance command `python -m app.cli revoke SLOT` performs this conservative purge in direct mode. A restart never reverses withdrawal, even with the old environment attestation still true. Renewed processing after withdrawal requires a deliberate operator consent update after renewed permission. This is maintenance, not visitor review.

```sh
docker compose ps
docker compose logs --tail 100 api worker beat
docker compose exec -T api python -m app.cli status
docker compose exec -T api python -m app.cli sync
docker compose exec -T api python -m app.cli audit-source
docker compose exec -T api python -m app.cli retry JOB_UUID
docker compose exec -T api python -m app.cli index --rebuild
```

The PostgreSQL job ledger survives restarts. Leases, fencing tokens, epoch locks and source-version checks prevent stale workers from publishing after deletion/withdrawal/replacement. Redis/Celery has separate interactive, indexing and export pools; a reconciler dispatches/reclaims work. Missing index jobs are discovered every minute. Default rescanning is every 900 seconds; `DRIVE_SYNC_INTERVAL_SECONDS=0` disables periodic scans. Failed provider work uses bounded backoff; exhausted failures require a maintenance retry.

Queue dispatch is bounded per pool so a large import cannot consume the search dispatch window. The oldest photo and video jobs are interleaved; videos no longer wait for every photo. With multiple media slots, video admission is capped at half the pool (at least one) while runnable photos wait, so long videos cannot occupy every slot. Once photos finish, videos can use the full pool. Deferred claims do not consume retries. A dedicated discovery pool inside the same worker service prevents slow metadata scans from occupying an inference slot. `MEDIA_WORKER_CONCURRENCY` controls indexing independently of interactive/export/discovery concurrency; start at 1 and increase only within available CPU/memory/scratch capacity (this local 4-CPU/10-GB Docker runtime uses 3 for this network-bound album). The page reports prepared photos and videos separately, using the current pipeline. For explicit group withdrawal use `python -m app.cli withdraw-album`; legacy `revoke SLOT` also purges the whole index in direct mode.

`audit-source` independently walks every accessible nested folder and every authenticated listing page, compares unique source media IDs with the database inventory and reports missing/stale inventory, nonmedia types and errors. It does not download originals or print portraits/credentials. Public-link audits list each complete embedded folder without thousands of metadata requests. A nonzero exit means coverage is incomplete or could not be verified; run `sync` to reconcile, then audit again. Inventory completeness is separate from face-processing readiness.

ZIPs run asynchronously, contain original bytes, support ZIP64 and expire. Defaults: originals up to 2 GB, ZIP contents up to 4 GB, videos up to 2 hours; selections exceeding limits must be split or limits/storage increased deliberately. Video sampling is 2 fps and can miss brief/small/blurred/occluded faces. Face scores are not probabilities and no system can promise every appearance.

## Phones, deployment and checks

For the same Wi-Fi set `WEB_BIND_HOST=0.0.0.0`, add `http://YOUR_LAN_IP:WEB_PORT` to `ALLOWED_ORIGINS`, recreate services and open that LAN URL on the phone. Its localhost is not the laptop. Host firewall/network isolation may need operator configuration. Database, Redis and API remain loopback-bound. Internet deployment requires HTTPS, exact HTTPS origins, `COOKIE_SECURE=true` and production settings; Compose defaults to development.

Single-host Compose needs persistent shared artifact/model/scratch volumes and secure database backups. The existing Vercel/Render/Supabase topology is optional; ephemeral API/worker disks require shared private Supabase Storage. Local shared storage is also supported in production. Never expose owner/Drive/storage/encryption credentials through `NEXT_PUBLIC_*`; only an optional credential-free API origin belongs there. See the provider details in [DEPLOYMENT.md](../DEPLOYMENT.md), whose enrollment instructions apply only to legacy mode.

```sh
uv sync --project apps/api --frozen
uv run --project apps/api ruff check apps/api/app apps/api/tests
uv run --project apps/api pytest -q -rs apps/api/tests
cd apps/web
npm ci
npm run typecheck
npm run build
npx playwright install chromium
npm test
```

Set `TEST_MODEL_MANIFEST` to explicitly installed licensed models. PostgreSQL/worker checks require `TEST_PRODUCT_DATABASE_URL` (restricted login), matching `TEST_POSTGRES_OWNER_URL`, and isolated `TEST_REDIS_URL` (e.g. /15), using a dedicated database ending `_test`. Tests truncate that test database; never configure the trip DB. Apply migrations first. `database/verify.sql` is a non-mutating role/schema audit. Live private Drive/Supabase tests and licensed ArcFace tests remain opt-in; skipped tests are not passed tests. See [verification](verification.md) for actual results and boundaries.
