# Known limitations and honest verification boundaries

## Current default direct mode

- No visitor enrollment/review/login is required. The source must still be processed once before quick selfie queries. Large nested photo/video collections may take hours; partial searches stay labeled and need a fresh selfie to include later files because query vectors are not retained.
- SFace defaults to a stricter application cutoff of 0.5 cosine after a reported false match at 0.4293 passed the former 0.363 cutoff. This is not trip-specific calibration: it reduces marginal matches and may exclude valid ones. Video sampling, quality filters, occlusion and small faces prevent a promise of every appearance.
- DNG originals are discovered even with generic download MIME types and decoded with LibRaw. RAW decoding is bounded to 30 MP / the existing 64 MiB photo limit. Unsupported or oversized media must remain visible as failed preparation, not counted as searchable.
- Public-link Drive is supported without Google credentials, but originals remain accessible outside the app. Google quotas, HTML changes, restrictions and weaker HTTP source validators can interrupt this adapter. Authenticated private Drive and private Supabase integration tests still need dedicated credentials.
- Group withdrawal purges the complete unnamed index; identifying and deleting just one person's unnamed source embeddings is not implemented. Restart does not reverse withdrawal.
- ZIP/original/video limits and scratch space remain finite (defaults: 4 GB ZIP contents, 2 GB original, 2-hour video). Large selections need splitting or deliberate capacity/limit changes.
- Physical iOS Safari/Android camera acceptance, trip-specific accuracy, separately licensed ArcFace weights and internet deployment remain separate verification steps. See [the current guide](docs/direct-flow.md) and current verification report.

The older enrollment/code/calibration statements below apply only to legacy mode (`RECOGNITION_MODE=enrolled`, `OPEN_ACCESS=false`).

The source contains real inference, enrollment, Drive synchronization/delivery, video processing, durable jobs, persisted searches, exports and deletion implementations. Production does not substitute synthetic gallery results for missing credentials.

## Requires operator credentials or configuration

- Live Google Drive and Supabase Storage integration tests require dedicated credentials/test resources and are skipped when absent. Controlled Drive-transport tests are not reported as live Google tests.
- The ArcFace ONNX adapter requires separately licensed, compatible operator-supplied weights. It is not validated against a restricted InsightFace pack that we do not have rights to redistribute. The OpenCV SFace/YuNet alternative is exercised with actual downloaded, license-reviewed models and fictional test faces.
- Recognition thresholds and ambiguity margins require evaluation with your eight consenting friends. There is no universal production threshold or accuracy guarantee.
- Vercel/Render/Supabase accounts, private Git repository access, service-account sharing, provider plans, TLS/custom DNS, service secrets and backup retention require dashboard/account actions. No successful cloud deployment is claimed without those actions.

## Operating limits

- The dependency audit still reports Pillow ImageMath advisory
  [CVE-2026-137940](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9).
  The application does not use the affected ImageMath operations. The indicated
  13.1.0 fix was not published on PyPI at verification time; see docs/audit.md.

- Video sampling defaults to two frames per second. Very brief/occluded appearances, poor-quality faces and threshold decisions can cause missed or false matches. Every sampled accepted detection is retained; displayed appearances are merged intervals.
- Default worker limits: 2 GB per original, 64 MiB per photo for bounded decoding, 2-hour video duration and 4 GB per ZIP. Tune limits to worker RAM, disk and provider capacity. Multi-gigabyte exports require a Supabase plan/bucket limit that permits them; the free tier's file-size limits may be too small.
- A same-site frontend/API custom-domain setup is recommended for production large-file streaming. Cross-site `vercel.app`/`onrender.com` cookies are not a reliable direct-API configuration on privacy-restricting browsers. Without custom domains, use the same-origin rewrite and explicitly test your Vercel plan's streaming limits.
- Drive is not a CDN: quota, bandwidth and permissions affect original delivery. Re-sync resolves changed/deleted sources; originals that change during processing/export are rejected. Byte-range support must be verified on your actual test files.
- Browser automation covers desktop and mobile Chromium. Native iOS Safari and physical Android camera/device behavior require the documented manual acceptance checks. The implementation uses standard file capture, upload fallback and HTML video controls.
- SFace vectors are normalized and zero-padded from 128 to 512 dimensions to preserve cosine in the original schema. Different model versions are never compared; recognizer changes require re-enrollment and rebuilding.
- The shared code admits the private group. Recognition is discovery, not an anti-impersonation authentication mechanism.
- Provider outages can delay physical cleanup; database access and expired/deleted grants are denied immediately. Historical backup erasure follows provider retention. Reapply withdrawals before exposing a restored backup.

## Build/resource constraints

The previous Cloud machine's small rootless Docker VFS filesystem prevented a
complete image build. That is a historical result, not the current machine's
configuration. This audit runs on Windows with Docker Desktop's Linux engine;
other existing stacks can compete for CPU, memory, disk and default ports. Use
the configurable loopback ports without stopping unrelated projects. The current
verification report records the exact image/Compose checks completed and any
remaining limits. CI also defines a fresh-runner Compose check.

See docs/verification.md for the final exact counts and unexecuted integration checks.
