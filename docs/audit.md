# Implementation audit — 23 December 2026

This revision extends the extracted implementation in place. No production
provider, participant consent or recognition result was fabricated. Local test
fixtures depict fictional identities; controlled Drive transport is not a live
Google integration.

## Defects corrected

| Area | Finding and correction |
| --- | --- |
| Privacy/concurrency | Enrollment staging committed outside the consent lock and could enqueue after withdrawal. Reserve and recheck the upload generation, retire superseded uploads and refuse stale consent. |
| Privacy/concurrency | Search admission checked session/epoch/pending count before independently committed staging. Recheck all three atomically before creating the search. |
| Publication | A throttled in-flight check could be stale at publication. Recheck current source/session state under the trip lock; serialize session deletion and expiration with publication. |
| Delivery | Private derivative streams only checked authorization at request start. Recheck session and artifact validity per 1 MiB chunk, including local ranged delivery and HEAD support. Bound range integer parsing and reject ranges on empty files. |
| Restart recovery | A crash after committing results but before acknowledging the ledger could exhaust attempts and downgrade completed results. Reconcile durable completion and preserve it on error/restart. |
| Lease correctness | Native SQLite tests failed when ORM synchronization compared naive loaded timestamps with aware UTC values. Atomic claims now rely on the database update result without Python predicate evaluation; progress also rejects expired leases. |
| Long videos | A thumbnail published on the first frame could expire during a long job. Publish the small JPEG after processing finishes. |
| Playback | H.264 MP4 alone did not establish browser compatibility. Inspect pixel format/audio too; generate compatible copies when needed and bump the pipeline version. |
| Photo viewer | HEIC/TIFF originals can be downloadable but unrenderable in a browser. Display the whole-image preview for those formats and preserve original downloads. |
| Model startup | An existing manifest could silently disagree with the requested backend. Fail with an explicit installation/re-enrollment instruction. |
| Model portability | IDs hashed raw JSON bytes, so Windows CRLF and Linux LF assigned different IDs to identical weights and could break laptop-queued indexing. Derive IDs canonically from backend and weight digests; add a portability regression. A one-time re-enrollment/rebuild is required for old IDs. |
| Deployment | Add worker/reconciler/frontend health checks, configurable loopback ports, and libpq password fields so special password characters do not break runtime/migration URIs. API/worker receive only the restricted password. |
| Health under load/restart | Container checks exposed slow third-party imports exceeding the probe timeout and shared PID-1 heartbeat files falsely blessing cold restarts. Keep probes lightweight, bind them to the process creation marker, and allow cold-start grace. Native Windows uses process creation times instead of signals. |
| Native development | Use solo Celery pools and supported termination on Windows; production Linux retains prefork pools. |
| Verification | Refuse occupied browser-test ports, allow a dedicated port and freeze the rate-test window to avoid wall-clock-boundary flakes. |
| Dependencies | Replace Pillow 12.3.0 and cryptography 47.0.0 with Pillow 13.0.0 and cryptography 51.0.1 in the reproducible lockfile after advisory scanning. See the remaining upstream advisory below. |

## Dependency advisory still reported

The Pillow maintainers list
[GHSA-rr9w-vmjp-9cg9 / CVE-2026-137940](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9)
as affecting versions through 13.0.0, with a fix in 13.1.0. The PyPI 13.1.0 JSON
endpoint returned 404 during this audit; 13.0.0 was the available stable release.
The advisory concerns explicit ImageMath integer division/modulo operations.
Trip Memories does not import or invoke ImageMath; its image path decodes,
transposes, converts to RGB and resizes. This is a source-based reachability
assessment, not a claim that the upstream package is vulnerability-free.
No advisory is suppressed in the scan. Upgrade the lockfile and re-run inference,
image-decoding and delivery checks when the patched release is available.

## Checks and remaining acceptance

See [verification.md](verification.md) for exact current results and commands.
Live Drive, private Supabase Storage, licensed ArcFace inference, group threshold
calibration, production hosting and native device checks remain distinct operator
acceptance steps. See [../DEPLOYMENT.md](../DEPLOYMENT.md) for configuration.
