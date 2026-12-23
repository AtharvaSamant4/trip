# Known limitations and honest verification boundaries

The source contains real inference, enrollment, Drive synchronization/delivery, video processing, durable jobs, persisted searches, exports and deletion implementations. Production does not substitute synthetic gallery results for missing credentials.

## Requires operator credentials or configuration

- Live Google Drive and Supabase Storage integration tests require dedicated credentials/test resources and are skipped when absent. Controlled Drive-transport tests are not reported as live Google tests.
- The ArcFace ONNX adapter requires separately licensed, compatible operator-supplied weights. It is not validated against a restricted InsightFace pack that we do not have rights to redistribute. The OpenCV SFace/YuNet alternative is exercised with actual downloaded, license-reviewed models and fictional test faces.
- Recognition thresholds and ambiguity margins require evaluation with your eight consenting friends. There is no universal production threshold or accuracy guarantee.
- Vercel/Render/Supabase accounts, private Git repository access, service-account sharing, provider plans, TLS/custom DNS, service secrets and backup retention require dashboard/account actions. No successful cloud deployment is claimed without those actions.

## Operating limits

- Video sampling defaults to two frames per second. Very brief/occluded appearances, poor-quality faces and threshold decisions can cause missed or false matches. Every sampled accepted detection is retained; displayed appearances are merged intervals.
- Default worker limits: 2 GB per original, 64 MiB per photo for bounded decoding, 2-hour video duration and 4 GB per ZIP. Tune limits to worker RAM, disk and provider capacity. Multi-gigabyte exports require a Supabase plan/bucket limit that permits them; the free tier's file-size limits may be too small.
- A same-site frontend/API custom-domain setup is recommended for production large-file streaming. Cross-site `vercel.app`/`onrender.com` cookies are not a reliable direct-API configuration on privacy-restricting browsers. Without custom domains, use the same-origin rewrite and explicitly test your Vercel plan's streaming limits.
- Drive is not a CDN: quota, bandwidth and permissions affect original delivery. Re-sync resolves changed/deleted sources; originals that change during processing/export are rejected. Byte-range support must be verified on your actual test files.
- Browser automation covers desktop and mobile Chromium. Native iOS Safari and physical Android camera/device behavior require the documented manual acceptance checks. The implementation uses standard file capture, upload fallback and HTML video controls.
- SFace vectors are normalized and zero-padded from 128 to 512 dimensions to preserve cosine in the original schema. Different model versions are never compared; recognizer changes require re-enrollment and rebuilding.
- The shared code admits the private group. Recognition is discovery, not an anti-impersonation authentication mechanism.
- Provider outages can delay physical cleanup; database access and expired/deleted grants are denied immediately. Historical backup erasure follows provider retention. Reapply withdrawals before exposing a restored backup.

## Build/resource constraints

The development Cloud machine uses a small rootless Docker VFS filesystem. Full multi-image builds may exceed that machine's capacity even when native production builds and real PostgreSQL/Redis/worker checks succeed. The final verification report records the exact Compose/image checks completed and any resource-blocked ones. CI also defines a full fresh-runner Compose check. This is not marked as a passed full-container deployment unless it actually completed.

See docs/verification.md for the final exact counts and unexecuted integration checks.
