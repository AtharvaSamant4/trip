# Implemented architecture

## Default direct flow

The default visitor is anonymous (`OPEN_ACCESS=true`, `RECOGNITION_MODE=direct`). The web client creates an expiring HttpOnly session automatically, requires explicit selfie consent and submits one image. The source is preindexed using real detection/recognition, storing unnamed `face_detections` (`participant_id=NULL`) after explicit group permission recorded on `trip`. A transient query vector uses exact pgvector cosine comparisons against published, current model/source/epoch rows. Group photos return whole originals, and matching sampled video times are stored in session-owned `search_results`. No enrollment reference, name, administrator review or code is required. Legacy tables/slots remain compatible.

Model/quality/sampling changes invalidate direct pipeline identity; threshold changes affect queries without requiring source reindexing. Direct query publication rechecks source versions under the trip lock. Durable job payloads record ready-file count/completeness at search time so a partial search stays labeled after indexing completes. Features are published in token-owned batches, stale batches are cleaned, and withdrawal purges the entire unnamed index with epoch/token fencing. Anonymous sessions retain the existing search/media/export authorization boundaries and origin/rate limits.

Current preprocessing unions detector outputs at bounded 1600/1280 edges and suppresses duplicate boxes before validating single-person references. Original-pixel face size/alignment preserve large group-photo detail; blur variance uses a face crop normalized to at most 256px to avoid rejecting sharp high-resolution faces purely because of scale. Video frames retain detail up to edge 4096. The direct pipeline identity changed, so old source features are automatically reprocessed. Gallery preparation counts exclude stale pipelines. A shared match-selection policy applies current cutoff/source/epoch constraints to results, originals, new exports and already-generated archive authorization.

`bootstrap.py` initializes one trip and eight empty legacy slots from server configuration, records explicit group permission once and schedules discovery. `scheduler.py` discovers missing index jobs every minute, alongside durable dispatch/lease recovery and cleanup. Revocation survives restarts. `public_drive.py` is an explicit optional anonymous adapter for already-public Google folders, with bounded parsing, recursive page checkpoints, fixed Google endpoints and source validators. It does not change sharing or use browser credentials. Authenticated read-only Drive remains available. Shared persistent local artifacts are supported; the optional distributed Render topology needs private shared storage.

The following diagram/enrollment discussion describes the **legacy private-code/provider topology**. Default direct flow and current startup commands are in [direct-flow.md](direct-flow.md).

Trip Memories is one private trip with exactly eight participant slots and temporary code-authorized visitor sessions. There are no tenants or permanent visitor accounts.

```mermaid
flowchart LR
    Friend[Phone or desktop] --> Web[Next.js / Vercel]
    Web -->|same-origin rewrite or same-site API domain| API[FastAPI / Render]
    API --> PG[Supabase PostgreSQL + pgvector]
    API --> Store[Private Supabase Storage artifacts]
    API --> Drive[Private Google Drive originals]
    Scheduler[Independent reconciler] --> PG
    Scheduler --> Redis[Redis / Celery job IDs]
    Scheduler --> Store
    Redis --> Interactive[Interactive queue pool]
    Redis --> Discovery[Discovery queue pool]
    Redis --> Media[Media queue pool]
    Redis --> Exports[Export queue pool]
    Interactive --> PG
    Media --> PG
    Exports --> PG
    Media --> Drive
    Exports --> Drive
```

Four queue pools are supervised within one background-worker deployment using the same application image, not separate application microservices. Discovery has its own pool so metadata scans cannot occupy inference slots. Media dispatch interleaves oldest photo/video jobs using per-kind row numbers within a bounded window; interactive and export windows remain independent. Under the trip lock, index admission additionally reserves photo capacity while photos wait, capping concurrent videos at half a multi-slot pool without consuming deferred jobs' retry budgets. When photos finish, videos may use all slots. A lightweight reconciler dispatches pending jobs, expires sessions and deletes artifacts independently of those CPU-heavy queues. `app.runtime beat` retains the service name for compatibility but starts this reconciler, not a second Celery Beat scheduler.

## Boundaries

- `api.py` / `auth.py`: authorization, upload validation/staging, durable job creation, persisted result/history metadata and protected delivery. HTTP requests never run face recognition or video indexing.
- `services/faces.py`: real offline CPU inference, model-manifest validation, detection/alignment, normalized embeddings and consent-scoped matching. ArcFace ONNX and SFace are separate real adapters; restricted weights are not bundled.
- `services/drive.py`: read-only service-account/authorized-user credentials, folder pages, metadata and streamed/ranged original bytes. No Drive credential or unrestricted Drive link reaches the browser.
- `processing.py`: enrollment, checkpointed Drive sync, photo/video indexing, search, ZIP and clip handlers. Only matches to active, model-compatible participant references persist.
- `jobs.py`: durable idempotent job ledger, atomic claim, lease/fencing, heartbeat, retry/backoff and reconciliation. Redis holds job IDs only; PostgreSQL remains authoritative if Redis or workers restart.
- `privacy.py`: consent withdrawal/deletion, transactionally invalidated sessions/results, derivative cleanup eligibility and reindexing.
- `storage.py`: private local shared development volume or production Supabase bucket, encrypted short-lived references, bounded byte/file streaming and object cleanup. Render services do not share a filesystem.
- `runtime.py`, `scheduler.py`, `maintenance.py`: service startup, pool supervision, independent reconciliation and private scratch cleanup.

## Data and role strategy

Migrations are explicit forward SQL, recorded in `schema_migrations` under an owner/migration connection. Existing Milestone 1 data is extended safely; synthetic sessions are invalidated. The application ORM describes active production tables. SQLite is confined to lightweight regression/unit tests.

The `trip_app` group is non-login, non-superuser and has no RLS bypass or schema-create rights. Dedicated backend logins inherit that group. Every application table has explicit server policies and DML grants; the migration ledger grants read only. Supabase anon/authenticated roles have no application-table access. RLS separates server access from browser/database APIs; FastAPI's session-owned search/result joins enforce visitor isolation. The browser receives no database key.

Participants have versioned consent records, multiple model-versioned reference vectors, a normalized centroid and eight unique numbered slots. Media is unique by Drive file ID, with source/model/index epochs. Face detections and appearances belong only to consenting enrolled participants. A unique participant/media match returns a whole original once even when several faces match. A unique search/media result preserves session-owned history. Exact reference comparison is appropriate for at most forty vectors; a speculative approximate pgvector index would add no value here. B-tree/FK indexes support media/result/appearance/job access.

## Jobs and crash recovery

1. Create a unique PostgreSQL job in the same transaction as its owning search/export/source metadata.
2. A reconciler marks dispatch time then publishes its ID to the correct queue. Stale pending dispatches are republished after broker loss.
3. A worker atomically claims a token and lease. A heartbeat renews it while network/CPU work runs outside a long database transaction.
4. Periodic checks stop work when the session, source or consent changes. Final writes take the trip/consent lock and verify the current lease token, epoch and source version.
5. Accepted video detections are staged in bounded database batches; unmatched embeddings are discarded. Final index publication replaces prior rows transactionally. Stale batches are cleaned by their own token.
6. Retryable provider errors use bounded exponential backoff. Expired leases recover; exhausted/terminal jobs expose stable safe errors. Enrollment/search references expire and must be resubmitted after terminal failure.

Consent withdrawal takes the same lock as publication, removes biometric rows, invalidates all visitor sessions/results and makes their artifacts deletion-eligible. A stale worker therefore cannot publish after withdrawal. Filesystem cleanup uses job/token ownership and excludes active leases. Independent cleanup continues while media jobs run.

Enrollment reserves an upload generation before staging and revalidates it under
the trip lock afterward. Withdrawal or another enrollment cannot be overwritten
by a late uploader. Search admission similarly rechecks the current session,
consent epoch and pending-search limit after staging. Publication fences recheck
session expiry and source version under the lock, independently of throttled
in-flight checks. Session deletion and expiry cleanup use this same lock.

Reconciliation recognizes already committed search/enrollment/index/export results
after a crash before the final ledger acknowledgement, including on the final
permitted attempt. It preserves completed results instead of marking them failed.

## Media and storage

Drive files remain unmodified. Recursive sync checkpoints every page and detects complete-scan removals. File versions and pipeline/consent epochs prevent duplicate unchanged indexing. Protected original streams support byte ranges and recheck session validity during long delivery. ZIP creation writes chunks directly into a bounded disk archive; archives then stream from private storage after ownership/expiry checks. Unsafe path components and duplicate archive names are prevented.

FFmpeg samples normalized presentation time (default 2 fps, including variable-rate and rotation metadata); OpenCV/real face inference handles sampled images. Each accepted sampled face is persisted, and nearby observations merge into displayed intervals. Timestamp clicks seek the original or its compatible playback copy. Optional clips re-encode bounded padded intervals without replacing originals. HEIC/AVIF images are decoded server-side; original bytes remain downloadable even if a browser cannot render their format.

Playback suitability checks container MIME, video codec, pixel format and audio
codecs. Incompatible files get H.264/yuv420p/AAC MP4 copies. Small thumbnail bytes
stay in memory until indexing/transcoding finishes, avoiding expiration during
long video processing. Artifact delivery supports single byte ranges and HEAD
and rechecks session/artifact validity between 1 MiB chunks for both local and
Supabase storage. The photo viewer uses a whole-image JPEG preview for formats
such as HEIC/TIFF while retaining the original download.

Reference staging and generated artifacts survive service restarts through private shared storage. Raw reference uploads are encrypted with the server-only staging key. Scratch originals/frames are temporary and recoverable from Drive. Model caches can be rebuilt only from explicitly accepted, verified sources. See PRIVACY.md for retention and backup caveats.
